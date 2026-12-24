"""Provisional previews from the existing pass, with no extra inference."""
import base64
from collections import defaultdict, deque
import logging
import time

import cv2
import numpy as np

from crowdguard.capacity import CapacityTracker
from crowdguard_contracts.monitor import LiveEvent, LiveSnapshot, LiveZone

COLORS = {"LOW": (94, 180, 26), "MEDIUM": (45, 216, 252),
          "HIGH": (15, 132, 250), "CRITICAL": (65, 50, 230)}
RANK = {"MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}


class PreviewPublisher:
    def __init__(self, run_id, policy, zones, publish):
        self.run_id, self.policy, self.publish = run_id, policy, publish
        self.zones = zones
        lookback = max((r.window_count - 1 for r in policy.rule_definitions), default=0)
        self.history = defaultdict(lambda: deque(maxlen=lookback))
        self.latest = {}
        self.capacity = CapacityTracker()
        self.events = deque(maxlen=32)
        self.sequence = 0
        self.end = None
        self.next_frame = 0

    def __call__(self, frame, timestamp, windows):
        now = time.monotonic()
        if not windows and now < self.next_frame:
            return
        try:
            for window in windows:
                self.update(window)
            self.next_frame = now + 1
            self.publish(LiveSnapshot(
                run_id=self.run_id, policy=f"{self.policy.ref.id}@{self.policy.ref.version} / {self.policy.assessment_status.value}",
                frame_s=timestamp, window_end_s=self.end, jpeg=self.image(frame),
                zones=list(self.latest.values()), events=list(self.events)))
        except Exception:
            # Preview transport must never abort processing or publish a partial result.
            self.next_frame = now + 5
            logging.getLogger(__name__).exception("Could not publish provisional preview")

    def update(self, window):
        key = window.zone_id
        history = self.history[key]
        decision = self.policy.assess(window, [], history=tuple(history))
        assessment = decision.assessment
        history.append(window)
        previous = self.latest.get(key)
        values = window.values
        self.end = window.window.end_s
        self.latest[key] = LiveZone(
            zone_id=key, level=assessment.level, reasons=[*assessment.reason_codes, *(w for w in window.data_quality.warnings if w == "NO_DETECTIONS")],
            people=values["people_count_end"], capacity=values.get("configured_capacity"),
            density=values.get("density_people_per_m2"), capacity_outlook=self.capacity.observe(window))
        if RANK.get(assessment.level, 0) > (RANK.get(previous.level, 0) if previous else 0):
            self.sequence += 1
            reading = self.latest[key]
            self.events.append(LiveEvent(
                sequence=self.sequence, zone_id=key, end_s=self.end,
                level=assessment.level, previous_level=previous.level if previous else None,
                people=reading.people, density=reading.density, capacity=reading.capacity,
                matched_signals=[rule.signal_id for rule in decision.rule_signals
                                 if rule.status == "OK" and rule.finding == assessment.level],
                emitted_at_ms=time.time_ns() // 1_000_000,
            ))

    def image(self, frame):
        h, w = frame.shape[:2]
        scale = min(1, 640 / max(w, h))
        size = (max(1, round(w * scale)), max(1, round(h * scale)))
        image = cv2.resize(frame, size, interpolation=cv2.INTER_AREA)
        tint = image.copy()
        for zone in self.zones:
            row = self.latest.get(zone.zone_id)
            color = COLORS.get(row.level if row else None, (158, 150, 145))
            points = np.rint(np.asarray(zone.points) * (np.asarray(size) - 1)).astype(np.int32)
            cv2.fillPoly(tint, [points], color)
            cv2.polylines(image, [points], True, color, 2)
            x, y = points.mean(axis=0).astype(int)
            label = zone.zone_id
            origin = (max(0, x - 4 * len(label)), max(14, y))
            for ink, width in [((0, 0, 0), 3), ((255, 255, 255), 1)]:
                cv2.putText(image, label, origin, cv2.FONT_HERSHEY_SIMPLEX, .45, ink, width, cv2.LINE_AA)
        ok, data = cv2.imencode(".jpg", cv2.addWeighted(image, .8, tint, .2, 0),
                                [cv2.IMWRITE_JPEG_QUALITY, 70])
        if not ok:
            raise ValueError("preview encoding failed")
        return base64.b64encode(data).decode("ascii")
