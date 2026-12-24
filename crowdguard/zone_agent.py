"""Draft editable polygons from recurring ground-contact points in a fixed view."""

from __future__ import annotations

from time import monotonic

import cv2
import numpy as np

from crowdguard_contracts.analysis import ZoneDefinition, ZoneSuggestions


def propose_zones(frames, detector_factory) -> ZoneSuggestions:
    """Use independent detections, never a track across widely spaced frames."""
    if len(frames) < 2:
        return ZoneSuggestions(sampled_frames=len(frames), zones=[])
    deadline = monotonic() + 10
    detector = detector_factory()
    samples = []
    for frame in frames[:7]:
        if monotonic() >= deadline:
            raise TimeoutError("Scene sampling budget exhausted")
        samples.append(detector.detect(frame))
    h, w = frames[0].shape[:2]
    polygons = suggest_polygons(samples, w, h, frames[:len(samples)])
    return ZoneSuggestions(
        sampled_frames=len(samples),
        zones=[ZoneDefinition(zone_id=f"auto-{i}", points=p) for i, p in enumerate(polygons, 1)],
    )


# All geometric tolerances refer to a 512-pixel working mask, never venue units.
def _disk(radius):
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (radius * 2 + 1,) * 2)


def _cut_fixed_edges(mask, frames, scale):
    """Long, persistent edges such as railings can separate adjacent crowds."""
    h, w = frames[0].shape[:2]
    edges = [cv2.Canny(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), 58, 135) for f in frames]
    fixed = (np.mean(edges, axis=0) >= 160).astype(np.uint8)
    lines = cv2.HoughLinesP(fixed, 1, np.pi / 360, max(10, int(max(w, h) * .09)),
                            minLineLength=max(w, h) * .15, maxLineGap=12)
    if lines is None:
        return
    for line in lines.reshape(-1, 4)[:256]:
        a, b, c, d = line
        length = max(1, int(np.hypot(c - a, d - b)))
        ys = np.linspace(b, d, length).round().astype(int)
        xs = np.linspace(a, c, length).round().astype(int)
        if fixed[ys, xs].mean() >= .42:
            x, y, u, v = np.rint(line * scale).astype(int)
            cv2.line(mask, (x, y), (u, v), 0, 4)


def _regions(mask):
    # Split broad groups joined only by thin bridges. Keep isolated narrow lanes.
    distance = cv2.distanceTransform(np.pad(mask, 1), cv2.DIST_L2, 5)[1:-1, 1:-1]
    cores = cv2.morphologyEx((distance > 21).astype(np.uint8), cv2.MORPH_OPEN, _disk(3))
    _, components = cv2.connectedComponents(mask)
    narrow = ~np.isin(components, components[cores > 0])
    cores[narrow] = mask[narrow]
    _, labels = cv2.distanceTransformWithLabels(
        1 - cores, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_CCOMP,
    )
    for label in np.unique(labels):
        part = cv2.erode((labels == label).astype(np.uint8), _disk(2)) & mask
        part = cv2.morphologyEx(part, cv2.MORPH_OPEN, _disk(9))
        choices = cv2.findContours(part, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
        if choices:
            yield max(choices, key=cv2.contourArea)


def suggest_polygons(samples, width: int, height: int, frames=()):
    """Count each occupied location at most once per frame. Rank by repeated support."""
    if len(samples) < 2:
        return []
    scale = 512 / max(width, height)
    w, h = max(2, round(width * scale)), max(2, round(height * scale))
    votes = np.zeros((h, w), np.uint8)
    detections = []
    for index, sample in enumerate(samples):
        occupied = np.zeros_like(votes)
        for x1, y1, x2, y2, *_ in sample:
            if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
                continue
            x = round(float(x1 + x2) * .5 * (w - 1) / width)
            y = round(float(y2) * (h - 1) / height)
            radius = int(np.clip((y2 - y1) * scale * .42, 6, 15))
            cv2.circle(occupied, (x, y), radius, 1, -1)
            detections.append((x, y, index))
        votes += occupied
    if not np.any(votes >= 2):
        return []

    mask = cv2.morphologyEx((votes >= 2).astype(np.uint8), cv2.MORPH_CLOSE, _disk(9))
    mask = cv2.dilate(mask, _disk(6))
    if len(frames):
        _cut_fixed_edges(mask, frames, scale)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, _disk(8))

    candidates = []
    for contour in _regions(mask):
        area = cv2.contourArea(contour)
        if area < w * h * .003:
            continue
        # Smooth small notches but preserve substantial bends in a queue.
        hull = cv2.convexHull(contour)
        shape = hull if area >= .84 * cv2.contourArea(hull) else contour
        polygon = cv2.approxPolyDP(shape, 5, True).reshape(-1, 2)
        if not 3 <= len(polygon) <= 64:
            continue
        support = np.bincount([
            i for x, y, i in detections if cv2.pointPolygonTest(polygon, (x, y), False) >= 0
        ], minlength=len(samples))
        if (support >= 3).sum() >= 2:
            candidates.append((int(support.sum()), polygon))

    # Simplification can bridge small gaps. Do not give two zones the same people.
    claimed = np.zeros_like(mask)
    drafts = []
    for _, polygon in sorted(candidates, key=lambda item: -item[0]):
        pixels = cv2.fillPoly(np.zeros_like(mask), [polygon], 1)
        if np.any(pixels & claimed):
            pixels &= 1 - cv2.dilate(claimed, _disk(5))
            parts = cv2.findContours(pixels, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
            if not parts or max(map(cv2.contourArea, parts)) < .8 * cv2.contourArea(polygon):
                continue
            polygon = cv2.approxPolyDP(max(parts, key=cv2.contourArea), 3, True).reshape(-1, 2)
            pixels = cv2.fillPoly(np.zeros_like(mask), [polygon], 1)
            if not 3 <= len(polygon) <= 64 or np.any(pixels & claimed):
                continue
        points = (polygon / [w - 1, h - 1]).round(6).tolist()
        drafts.append(points)
        claimed |= pixels
        if len(drafts) == 6:
            break
    return drafts
