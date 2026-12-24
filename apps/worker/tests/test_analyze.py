import csv
import hashlib
import io
import json
import time
import zipfile
from pathlib import Path

import pytest

from crowdguard_contracts.analysis import AnalysisStatus, ZoneConfigCreate, ZoneDefinition
from crowdguard_contracts.assessment import ReasonCode, RiskLevel
from crowdguard_contracts.errors import ErrorCode
from crowdguard_worker.analyze import AnalysisCancelled, AnalysisFailure, AnalysisLimits, run_analysis
from crowdguard_worker.probe import ProbeSettings, probe_video
from tests.fixtures.models.fakes import COUNTS_PRODUCER, FakeVenueRiskAdapter
from tests.fixtures.models.windows import make_windows
from tests.fixtures.synthetic import Scenario, FakeDetector, write_synthetic_video


POLICIES = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "policies"


def test_worker_publishes_temporal_assessments(tmp_path, worker_context):
    scenario, _, config = _seed_analysis(tmp_path, worker_context)
    result = run_analysis(
        owner_id="owner-a", analysis_id="analysis-a", run_id="run-temporal",
        analyses=worker_context["analyses"], zones=worker_context["zones"],
        artifacts=worker_context["artifacts"], object_store=worker_context["object_store"],
        temp_root=worker_context["temp_root"], detector=FakeDetector(scenario),
        policy_path=POLICIES / "demo_temporal.yaml",
        zone_config_id=config.id, zone_config_version=config.version,
    )
    rows = [row for row in result.results.windows if row.zone_id == "A"]
    assert rows[0].assessment.level is RiskLevel.INSUFFICIENT_DATA
    assert ReasonCode.WARMUP_INCOMPLETE in rows[0].assessment.reason_codes
    assert rows[1].assessment.level is RiskLevel.HIGH
    assert rows[1].rule_signals[0].value == 1.0
    assert any(entry.zone_id == "A" and entry.window_index == 1 and entry.level is RiskLevel.HIGH
               for entry in result.overlay_manifest.entries)


def _seed_analysis(tmp_path, context, *, frames=30, scenario=None, config=None):
    scenario = scenario or Scenario(
        n_frames=frames,
        fps=10.0,
        width=320,
        height=240,
        blank_frames=(frames + 1, frames + 1),
        tracks={1: lambda _frame: (0.25, 0.55), 2: lambda _frame: (0.75, 0.8)},
    )
    video = write_synthetic_video(tmp_path / "analysis.mp4", scenario)
    raw = video.read_bytes()
    probe = probe_video(video)
    config = config or ZoneConfigCreate(
        name="Test venue",
        camera_id="cam-test",
        zones=[
            ZoneDefinition(zone_id="A", points=[(0.0, 0.0), (0.49, 0.0), (0.49, 1.0), (0.0, 1.0)]),
            ZoneDefinition(zone_id="B", points=[(0.51, 0.0), (1.0, 0.0), (1.0, 1.0), (0.51, 1.0)]),
        ],
    )
    zone_config = context["zones"].create(owner_id="owner-a", config_id="zones-a", config=config)
    context["analyses"].create(
        owner_id="owner-a", analysis_id="analysis-a", status=AnalysisStatus.PROCESSING,
        source={
            "display_name": "analysis.mp4", "size_bytes": len(raw), "content_type": "video/mp4",
            "duration_s": probe.duration_s, "fps": probe.fps, "width": probe.width,
            "height": probe.height, "codec": probe.codec, "frame_count": probe.frame_count,
        },
        zone_config_id=zone_config.id,
        zone_config_version=zone_config.version,
    )
    context["object_store"].objects["uploads/analysis-a/source"] = raw
    return scenario, config, zone_config


@pytest.mark.parametrize("enabled", [False, True])
def test_dense_refinement_is_opt_in_and_versioned_at_analysis_time(
    tmp_path, worker_context, monkeypatch, enabled,
):
    class IndoorFixture(FakeDetector):
        version = "fixture"

        def enable_dense_detection(self, polygons):
            assert self.calls == 0
            assert [list(points) for points in polygons] == [zone.points for zone in config.zones]
            self.version += "+dense-v1"

    if enabled:
        monkeypatch.setenv("CROWDGUARD_DENSE_DETECTION", "1")
    else:
        monkeypatch.delenv("CROWDGUARD_DENSE_DETECTION", raising=False)
    scenario, config, _ = _seed_analysis(tmp_path, worker_context, frames=12)
    detector = IndoorFixture(scenario)
    result = run_analysis(
        owner_id="owner-a", analysis_id="analysis-a", run_id="run-dense",
        analyses=worker_context["analyses"], zones=worker_context["zones"],
        artifacts=worker_context["artifacts"], object_store=worker_context["object_store"],
        temp_root=worker_context["temp_root"], detector=detector,
    )
    manifest = json.loads(worker_context["object_store"].objects[
        "analyses/analysis-a/runs/run-dense/manifest.json"
    ])
    assert manifest["schema_versions"]["detector"] == ("fixture+dense-v1" if enabled else "fixture")
    assert detector.calls == 12
    # More detailed boxes cannot substitute for a missing physical area.
    assert result.results.windows
    assert all(row.assessment.level is RiskLevel.INSUFFICIENT_DATA for row in result.results.windows)


def test_extra_confirmed_body_crosses_critical_boundary_in_live_and_final_results(
    tmp_path, worker_context, monkeypatch,
):
    # Exactly five per m² remains High. The sixth body enters at one second.
    tracks = {i: lambda frame, i=i: (.12 * i, .6) for i in range(1, 6)}
    tracks[6] = lambda frame: (.85, .6) if frame >= 10 else None
    scenario = Scenario(n_frames=30, width=480, height=270, fps=10., tracks=tracks, blank_frames=(31, 31))
    zone = ZoneDefinition(zone_id="test-zone", points=[(0., 0.), (1., 0.), (1., 1.), (0., 1.)],
                          floor_area_m2=1., area_source="Synthetic boundary test")
    _seed_analysis(tmp_path, worker_context, scenario=scenario,
                   config=ZoneConfigCreate(name="Test", zones=[zone]))

    class DenseFixture(FakeDetector):
        enabled = False

        def enable_dense_detection(self, polygons):
            self.enabled = True

        def track(self, frame):
            boxes = super().track(frame)
            return boxes if self.enabled else boxes[:5]

    monkeypatch.setenv("CROWDGUARD_DENSE_DETECTION", "1")
    previews = []
    result = run_analysis(
        owner_id="owner-a", analysis_id="analysis-a", run_id="run-boundary",
        analyses=worker_context["analyses"], zones=worker_context["zones"],
        artifacts=worker_context["artifacts"], object_store=worker_context["object_store"],
        temp_root=worker_context["temp_root"], detector=DenseFixture(scenario),
        publish_preview=previews.append,
    )
    levels = ["HIGH", "CRITICAL", "CRITICAL"]
    assert [w.assessment.level.value for w in result.results.windows] == levels
    assert [entry.level for entry in result.overlay_manifest.entries] == levels
    assert [(e.zone_id, e.level, e.end_s) for e in previews[-1].events] == [
        ("test-zone", "HIGH", 1), ("test-zone", "CRITICAL", 2),
    ]


def test_default_worker_publishes_forecasts_without_promoting_them_to_risk(tmp_path, worker_context):
    scenario, _, config = _seed_analysis(tmp_path, worker_context, frames=80)
    result = run_analysis(
        owner_id="owner-a", analysis_id="analysis-a", run_id="run-trend",
        analyses=worker_context["analyses"], zones=worker_context["zones"],
        artifacts=worker_context["artifacts"], object_store=worker_context["object_store"],
        temp_root=worker_context["temp_root"], detector=FakeDetector(scenario),
        zone_config_id=config.id, zone_config_version=config.version,
    )
    descriptor, = result.results.models
    assert descriptor.label_space == "count_direction_v1"
    assert not descriptor.eligible_for_severity
    rows = [row for row in result.results.windows if row.zone_id == "A"]
    assert rows[0].model_evidence[0].reason == "WARMUP_INCOMPLETE"
    assert rows[6].model_evidence[0].probabilities["UNCHANGED"] == 0.95
    assert all(row.assessment.level is RiskLevel.INSUFFICIENT_DATA for row in rows)
    assert all(ReasonCode.WARMUP_INCOMPLETE not in row.assessment.reason_codes for row in rows)
    objects = worker_context["object_store"].objects
    prefix = "analyses/analysis-a/runs/run-trend/"
    assert b"count_direction_v1" in objects[prefix + "zone_risk.csv"]
    assert b"crowdguard-count-trend" in objects[prefix + "results.json"]


def test_measured_zones_publish_four_risk_bands(tmp_path, worker_context):
    # One synthetic track per strip. Distinct known areas put each strip in
    # a different band, independently of image resolution or apparent size.
    areas = [1.0, 0.4, 0.25, 0.16]
    levels = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    colors = ["risk-low", "risk-caution", "risk-high-orange", "risk-critical"]
    definitions = []
    tracks = {}
    for i, area in enumerate(areas):
        left, right = i / 4, (i + 1) / 4
        definitions.append(ZoneDefinition(
            zone_id=f"zone-{i+1}", points=[(left,0.), (right,0.), (right,1.), (left,1.)],
            floor_area_m2=area, area_source="Synthetic fixture dimensions", expected_direction="E",
        ))
        tracks[i+1] = lambda frame, center=(left+right)/2: (center, .6 + frame/1000)
    scenario = Scenario(n_frames=24, width=960, height=540, fps=8.,
                        tracks=tracks, blank_frames=(25,25))
    _, _, stored = _seed_analysis(tmp_path, worker_context, scenario=scenario,
                                  config=ZoneConfigCreate(name="Synthetic zone measurements", zones=definitions))
    previews = []
    run = run_analysis(
        publish_preview=previews.append,
        owner_id="owner-a", analysis_id="analysis-a", run_id="run-bands",
        analyses=worker_context["analyses"], zones=worker_context["zones"],
        artifacts=worker_context["artifacts"], object_store=worker_context["object_store"],
        temp_root=worker_context["temp_root"], detector=FakeDetector(scenario),
        zone_config_id=stored.id, zone_config_version=stored.version,
    )
    assert previews[0].zones == [] and previews[0].jpeg.startswith("/9j")
    assert [z.level for z in previews[-1].zones] == levels
    assert all(z.capacity_outlook.state == "missing_limit" for z in previews[-1].zones)
    assert all(w.capacity_outlook.state == "missing_limit" for w in run.results.windows)
    assert [e.level for e in previews[-1].events] == levels[1:]
    assert previews[-1].window_end_s == 3
    prefix = "analyses/analysis-a/runs/run-bands/"
    objects = worker_context["object_store"].objects
    manifest = json.loads(objects[prefix+"overlay_manifest.json"])
    rows = list(csv.DictReader(objects[prefix+"features.csv"].decode().splitlines()))
    for zone, level, color, area in zip(definitions, levels, colors, areas):
        item = next(w for w in run.results.windows if w.zone_id == zone.zone_id and w.window.index == 1)
        assert item.assessment.level.value == level
        assert item.assessment.assessment_status.value == "EXPERIMENTAL"
        entry = next(e for e in manifest["entries"] if e["zone_id"] == zone.zone_id and e["window_index"] == 1)
        assert (entry["level"], entry["palette_token"]) == (level, color)
        row = next(r for r in rows if r["zone_id"] == zone.zone_id and r["window_index"] == "1")
        assert float(row["density_people_per_m2"]) == pytest.approx(1/area)
    annotated = tmp_path / "four-zone-example.mp4"
    annotated.write_bytes(objects[prefix+"annotated.mp4"])
    assert probe_video(annotated).frame_count == scenario.n_frames
    assert run.results.incident_clip_count == 1
    with zipfile.ZipFile(io.BytesIO(objects[prefix+"incident_clips.zip"])) as archive:
        index = json.loads(archive.read("incidents.json"))
        assert index["run_id"] == "run-bands"
        clip, = index["clips"]
        assert {event["level"] for event in clip["events"]} == set(levels[1:])
        assert {event["zone_id"] for event in clip["events"]} == {z.zone_id for z in definitions[1:]}
        assert all(event["assessment_status"] == "EXPERIMENTAL" for event in clip["events"])
        assert all(event["density_people_per_m2"] > 0 for event in clip["events"])
        assert clip["start_frame"] == 0 and clip["end_frame_exclusive"] == scenario.n_frames
        video = tmp_path / "incident.mp4"
        video.write_bytes(archive.read(clip["file"]))
        assert probe_video(video).frame_count == scenario.n_frames


def test_incidents_keep_context_across_clip_boundaries_and_recovery(tmp_path, worker_context):
    scenario, _, zones = _seed_analysis(tmp_path, worker_context, frames=400)
    changes = {6: "MEDIUM", 7: "MEDIUM", 8: "HIGH", 9: "MEDIUM",
               15: "HIGH", 21: "HIGH", 39: "MEDIUM"}
    model = FakeVenueRiskAdapter({}, per_window={("A", i): level for i, level in changes.items()})
    run = run_analysis(
        owner_id="owner-a", analysis_id="analysis-a", run_id="run-repeat",
        analyses=worker_context["analyses"], zones=worker_context["zones"],
        artifacts=worker_context["artifacts"], object_store=worker_context["object_store"],
        temp_root=worker_context["temp_root"], detector=FakeDetector(scenario),
        adapters=[model], producers=[COUNTS_PRODUCER], policy_path=POLICIES / "demo.yaml",
        zone_config_id=zones.id, zone_config_version=zones.version,
    )
    assert run.results.incident_clip_count == 3
    raw = worker_context["object_store"].objects["analyses/analysis-a/runs/run-repeat/incident_clips.zip"]
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        clips = json.loads(archive.read("incidents.json"))["clips"]
        assert [(c["start_s"], c["end_s"]) for c in clips] == [(2, 21), (17, 27), (35, 40)]
        assert [e["window"]["index"] for c in clips for e in c["events"]] == [6, 8, 15, 21, 39]
        for clip in clips:
            path = tmp_path / clip["file"]
            path.write_bytes(archive.read(clip["file"]))
            assert probe_video(path).frame_count == clip["end_frame_exclusive"] - clip["start_frame"]


def test_analysis_writes_consistent_results_csv_overlay_and_video(tmp_path, worker_context, monkeypatch):
    scenario, _config, zone_config = _seed_analysis(tmp_path, worker_context)
    transitions = []
    transition = worker_context["analyses"].transition

    def record_transition(**kwargs):
        transitions.append((kwargs.get("stage"), kwargs.get("progress")))
        return transition(**kwargs)

    monkeypatch.setattr(worker_context["analyses"], "transition", record_transition)

    result = run_analysis(
        owner_id="owner-a", analysis_id="analysis-a", run_id="run-a",
        analyses=worker_context["analyses"], zones=worker_context["zones"],
        artifacts=worker_context["artifacts"], object_store=worker_context["object_store"],
        temp_root=worker_context["temp_root"], detector=FakeDetector(scenario),
        adapters=[FakeVenueRiskAdapter({"A": "HIGH", "B": "LOW"})],
        producers=[COUNTS_PRODUCER], policy_path=POLICIES / "demo.yaml",
        zone_config_id=zone_config.id, zone_config_version=zone_config.version,
    )

    assert result.analysis_id == "analysis-a" and result.run_id == "run-a"
    analysis = worker_context["analyses"].get(owner_id="owner-a", analysis_id="analysis-a")
    assert analysis["status"] == AnalysisStatus.COMPLETED.value
    assert analysis["result_run_id"] == "run-a"
    for stage in ("decode_detect_track", "encode"):
        updates = [progress for name, progress in transitions if name == stage]
        assert updates == sorted(updates)
        assert any(updates[0] < progress < updates[-1] for progress in updates)
    artifacts = worker_context["artifacts"].list_for_analysis(
        owner_id="owner-a", analysis_id="analysis-a", run_id="run-a"
    )
    assert {item["name"] for item in artifacts} == {
        "results.json", "features.csv", "zone_risk.csv", "overlay_manifest.json", "annotated.mp4", "manifest.json",
        "incident_clips.zip",
    }
    result_doc = json.loads(worker_context["object_store"].objects[
        "analyses/analysis-a/runs/run-a/results.json"
    ])
    manifest_doc = json.loads(worker_context["object_store"].objects[
        "analyses/analysis-a/runs/run-a/manifest.json"
    ])
    overlay = json.loads(worker_context["object_store"].objects[
        "analyses/analysis-a/runs/run-a/overlay_manifest.json"
    ])
    assert result_doc["windows"] and overlay["frame_count"] == scenario.n_frames
    high_window = next(
        item for item in result_doc["windows"]
        if item["zone_id"] == "A" and item["window"]["index"] == 1
    )
    assert high_window["assessment"]["level"] == "HIGH"
    assert overlay["entries"]
    assert high_window["assessment"]["assessment_status"] == "DEMONSTRATION"
    assert high_window["assessment"]["level"] == "HIGH"
    feature_rows = list(csv.DictReader(
        worker_context["object_store"].objects[
            "analyses/analysis-a/runs/run-a/features.csv"
        ].decode("utf-8").splitlines()
    ))
    risk_rows = list(csv.DictReader(
        worker_context["object_store"].objects[
            "analyses/analysis-a/runs/run-a/zone_risk.csv"
        ].decode("utf-8").splitlines()
    ))
    assert len(feature_rows) == len(result_doc["windows"])
    assert len(risk_rows) == len(result_doc["windows"])
    assert feature_rows[0]["people_count_avg"] == str(result_doc["windows"][0]["features"]["values"]["people_count_avg"])
    assert risk_rows[0]["level"] == result_doc["windows"][0]["assessment"]["level"]
    manifest_items = {item["name"]: item for item in manifest_doc["artifacts"]}
    assert set(manifest_items) == {
        "results.json", "features.csv", "zone_risk.csv", "overlay_manifest.json", "annotated.mp4", "incident_clips.zip"
    }
    for name, metadata in manifest_items.items():
        contents = worker_context["object_store"].objects[f"analyses/analysis-a/runs/run-a/{name}"]
        assert metadata["size_bytes"] == len(contents)
        assert metadata["sha256"] == hashlib.sha256(contents).hexdigest()
    annotated_bytes = worker_context["object_store"].objects[
        "analyses/analysis-a/runs/run-a/annotated.mp4"
    ]
    annotated_path = tmp_path / "annotated.mp4"
    annotated_path.write_bytes(annotated_bytes)
    encoded_probe = probe_video(annotated_path, ProbeSettings(max_duration_s=5))
    assert encoded_probe.codec in {"avc1", "h264"}
    assert encoded_probe.frame_count == scenario.n_frames
    assert annotated_bytes.find(b"moov") < annotated_bytes.find(b"mdat")
    assert list(worker_context["temp_root"].rglob("*")) == []


def test_default_policy_finishes_with_insufficient_data_not_low(tmp_path, worker_context):
    scenario, _config, zone_config = _seed_analysis(tmp_path, worker_context, frames=20)
    result = run_analysis(
        owner_id="owner-a", analysis_id="analysis-a", run_id="run-default",
        analyses=worker_context["analyses"], zones=worker_context["zones"],
        artifacts=worker_context["artifacts"], object_store=worker_context["object_store"],
        temp_root=worker_context["temp_root"], detector=FakeDetector(scenario),
        adapters=[], producers=[], policy_path=None,
        zone_config_id=zone_config.id, zone_config_version=zone_config.version,
    )
    results = result.results
    assert all(item.assessment.level.value == "INSUFFICIENT_DATA" for item in results.windows)
    assert all(item.assessment.reason_codes for item in results.windows)
    assert results.incident_clip_count == 0
    assert not any(name.endswith(".zip") for name in worker_context["object_store"].objects)


def test_output_upload_failure_cleans_run_prefix_and_fails_analysis(tmp_path, worker_context):
    scenario, _config, zone_config = _seed_analysis(tmp_path, worker_context)
    original_put = worker_context["object_store"].put_file
    calls = {"count": 0}

    def fail_on_artifact(key, path, *, content_type):
        calls["count"] += 1
        if calls["count"] == 2:
            raise OSError("injected artifact upload failure")
        original_put(key, path, content_type=content_type)

    worker_context["object_store"].put_file = fail_on_artifact
    with pytest.raises(Exception):
        run_analysis(
            owner_id="owner-a", analysis_id="analysis-a", run_id="run-failed",
            analyses=worker_context["analyses"], zones=worker_context["zones"],
            artifacts=worker_context["artifacts"], object_store=worker_context["object_store"],
            temp_root=worker_context["temp_root"], detector=FakeDetector(scenario),
            adapters=[], producers=[], policy_path=None,
            zone_config_id=zone_config.id, zone_config_version=zone_config.version,
        )
    assert "analyses/analysis-a/runs/run-failed/" in worker_context["object_store"].deleted_prefixes
    assert worker_context["analyses"].get(owner_id="owner-a", analysis_id="analysis-a")["status"] == "failed"
    assert worker_context["artifacts"].list_for_analysis(owner_id="owner-a", analysis_id="analysis-a") == []
    assert list(worker_context["temp_root"].rglob("*")) == []


def test_job_timeout_fails_with_safe_code_and_cleans_run(tmp_path, worker_context):
    scenario, _config, zone_config = _seed_analysis(tmp_path, worker_context)
    delegate = FakeDetector(scenario)

    class SlowDetector:
        def track(self, frame):
            time.sleep(0.02)
            return delegate.track(frame)

    with pytest.raises(AnalysisFailure) as error:
        run_analysis(
            owner_id="owner-a", analysis_id="analysis-a", run_id="run-timeout",
            analyses=worker_context["analyses"], zones=worker_context["zones"],
            artifacts=worker_context["artifacts"], object_store=worker_context["object_store"],
            temp_root=worker_context["temp_root"], detector=SlowDetector(),
            adapters=[], producers=[], policy_path=None,
            zone_config_id=zone_config.id, zone_config_version=zone_config.version,
            limits=AnalysisLimits(job_timeout_s=0.01, stage_timeout_s=1.0, max_temp_bytes=10_000_000),
        )

    assert error.value.code.value == "JOB_TIMEOUT"
    assert worker_context["analyses"].get(owner_id="owner-a", analysis_id="analysis-a")["status"] == "failed"
    assert "analyses/analysis-a/runs/run-timeout/" in worker_context["object_store"].deleted_prefixes
    assert list(worker_context["temp_root"].rglob("*")) == []


def test_temp_disk_limit_rejects_before_inference_and_cleans_run(tmp_path, worker_context):
    scenario, _config, zone_config = _seed_analysis(tmp_path, worker_context)
    detector = FakeDetector(scenario)

    with pytest.raises(AnalysisFailure) as error:
        run_analysis(
            owner_id="owner-a", analysis_id="analysis-a", run_id="run-disk-limit",
            analyses=worker_context["analyses"], zones=worker_context["zones"],
            artifacts=worker_context["artifacts"], object_store=worker_context["object_store"],
            temp_root=worker_context["temp_root"], detector=detector,
            adapters=[], producers=[], policy_path=None,
            zone_config_id=zone_config.id, zone_config_version=zone_config.version,
            limits=AnalysisLimits(job_timeout_s=60, stage_timeout_s=30, max_temp_bytes=1),
        )

    assert error.value.code.value == "PROCESSING_FAILED"
    assert detector.calls == 0
    assert worker_context["analyses"].get(owner_id="owner-a", analysis_id="analysis-a")["status"] == "failed"
    assert list(worker_context["temp_root"].rglob("*")) == []


def test_cancellation_cleans_only_this_run_and_marks_analysis_cancelled(tmp_path, worker_context):
    scenario, _config, zone_config = _seed_analysis(tmp_path, worker_context)
    worker_context["object_store"].objects["analyses/other/runs/keep/results.json"] = b"keep"
    checks = {"count": 0}

    def cancel_after_startup():
        checks["count"] += 1
        return checks["count"] >= 5

    with pytest.raises(AnalysisCancelled):
        run_analysis(
            owner_id="owner-a", analysis_id="analysis-a", run_id="run-cancelled",
            analyses=worker_context["analyses"], zones=worker_context["zones"],
            artifacts=worker_context["artifacts"], object_store=worker_context["object_store"],
            temp_root=worker_context["temp_root"], detector=FakeDetector(scenario),
            adapters=[], producers=[], policy_path=None,
            zone_config_id=zone_config.id, zone_config_version=zone_config.version,
            is_cancelled=cancel_after_startup,
        )

    cancelled_analysis = worker_context["analyses"].get(owner_id="owner-a", analysis_id="analysis-a")
    assert cancelled_analysis["status"] == "cancelled"
    assert cancelled_analysis["error"] is None
    assert "analyses/other/runs/keep/results.json" in worker_context["object_store"].objects
    assert list(worker_context["temp_root"].rglob("*")) == []


def test_cancel_during_overlay_stops_before_next_frame(tmp_path, worker_context, monkeypatch):
    from crowdguard.overlay import OverlayRenderer

    scenario, _, _ = _seed_analysis(tmp_path, worker_context)
    drawn = []
    original = OverlayRenderer.render

    def render(self, frame, *, frame_index, tracks):
        result = original(self, frame, frame_index=frame_index, tracks=tracks)
        drawn.append(frame_index)
        return result

    monkeypatch.setattr(OverlayRenderer, "render", render)
    with pytest.raises(AnalysisCancelled):
        run_analysis(
            owner_id="owner-a", analysis_id="analysis-a", run_id="cancel-overlay",
            analyses=worker_context["analyses"], zones=worker_context["zones"],
            artifacts=worker_context["artifacts"], object_store=worker_context["object_store"],
            temp_root=worker_context["temp_root"], detector=FakeDetector(scenario),
            is_cancelled=lambda: len(drawn) >= 3,
        )
    assert drawn == [0, 1, 2]
    assert not any(k.startswith("analyses/analysis-a/") for k in worker_context["object_store"].objects)
    assert not list(worker_context["temp_root"].rglob("*"))


def test_encode_failure_cleans_run_and_persists_safe_error(tmp_path, worker_context, monkeypatch):
    scenario, _config, zone_config = _seed_analysis(tmp_path, worker_context)

    def fail_encoding(*_args, **_kwargs):
        raise AnalysisFailure(ErrorCode.ENCODE_FAILED, "fixture encoding failure")

    monkeypatch.setattr("crowdguard_worker.analyze._encode_overlay", fail_encoding)
    with pytest.raises(AnalysisFailure) as error:
        run_analysis(
            owner_id="owner-a", analysis_id="analysis-a", run_id="run-encode-failure",
            analyses=worker_context["analyses"], zones=worker_context["zones"],
            artifacts=worker_context["artifacts"], object_store=worker_context["object_store"],
            temp_root=worker_context["temp_root"], detector=FakeDetector(scenario),
            adapters=[], producers=[], policy_path=None,
            zone_config_id=zone_config.id, zone_config_version=zone_config.version,
        )

    assert error.value.code == ErrorCode.ENCODE_FAILED
    analysis = worker_context["analyses"].get(owner_id="owner-a", analysis_id="analysis-a")
    assert analysis["status"] == "failed"
    assert analysis["error"]["code"] == "ENCODE_FAILED"
    assert "analyses/analysis-a/runs/run-encode-failure/" in worker_context["object_store"].deleted_prefixes
    assert worker_context["artifacts"].list_for_analysis(owner_id="owner-a", analysis_id="analysis-a") == []
    assert list(worker_context["temp_root"].rglob("*")) == []


def test_temp_directory_setup_failure_marks_analysis_failed(tmp_path, worker_context):
    scenario, _config, zone_config = _seed_analysis(tmp_path, worker_context)
    blocked_root = tmp_path / "not-a-directory"
    blocked_root.write_text("file occupying worker temp root", encoding="utf-8")

    with pytest.raises(AnalysisFailure) as error:
        run_analysis(
            owner_id="owner-a", analysis_id="analysis-a", run_id="run-temp-setup-failure",
            analyses=worker_context["analyses"], zones=worker_context["zones"],
            artifacts=worker_context["artifacts"], object_store=worker_context["object_store"],
            temp_root=blocked_root, detector=FakeDetector(scenario),
            adapters=[], producers=[], policy_path=None,
            zone_config_id=zone_config.id, zone_config_version=zone_config.version,
        )

    assert error.value.code == ErrorCode.PROCESSING_FAILED
    assert worker_context["analyses"].get(owner_id="owner-a", analysis_id="analysis-a")["status"] == "failed"
    assert "analyses/analysis-a/runs/run-temp-setup-failure/" in worker_context["object_store"].deleted_prefixes


def test_parallel_workers_publish_separate_previews_before_completion(tmp_path, worker_context):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from crowdguard_platform.repositories.monitor import MonitorRepository
    from crowdguard_worker.runner import build_worker_runner

    ctx = worker_context
    monitor = MonitorRepository(ctx["database"])
    scenario = Scenario(n_frames=20, fps=10., width=320, height=240,
                        blank_frames=(21, 21), tracks={1: lambda frame: (.5, .6)})
    raw = write_synthetic_video(tmp_path / "monitor.mp4", scenario).read_bytes()
    for key, area in [("east", .4), ("west", 2.)]:
        config = ZoneConfigCreate(name=key, zones=[ZoneDefinition(
            zone_id=key, points=[(0.,0.), (1.,0.), (1.,1.), (0.,1.)],
            floor_area_m2=area, area_source="Synthetic test", capacity=5,
            capacity_source="Fixture manager revision 1")])
        zone = ctx["zones"].create(owner_id="owner-a", config_id="zones-"+key, config=config)
        ctx["analyses"].create(owner_id="owner-a", analysis_id=key, status="queued",
            source={"display_name": key+".mp4", "size_bytes": len(raw), "content_type": "video/mp4",
                    "duration_s": 2., "fps": 10., "height": 240, "width": 320, "frame_count": 20, "codec": "h264"},
            zone_config_id=zone.id, zone_config_version=zone.version)
        ctx["object_store"].objects[f"uploads/{key}/source"] = raw
        ctx["jobs"].enqueue(owner_id="owner-a", job_id=key, analysis_id=key, job_type="analyze")

    ready, resume = Barrier(3, timeout=20), Barrier(3, timeout=20)

    class Detector(FakeDetector):
        def track(self, frame):
            if self.calls == 10:
                ready.wait()
                resume.wait()
            return super().track(frame)

    def run(worker):
        runner = build_worker_runner(database=ctx["database"], object_store=ctx["object_store"],
                                     detector_factory=lambda: Detector(scenario), temp_root=ctx["temp_root"])
        return runner.run_once(owner_id="owner-a", worker_id=worker)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run, worker) for worker in ("one", "two")]
        ready.wait()
        data = monitor.read("owner-a")
        resume.wait()
        assert all(f.result() for f in futures)
    snapshots = {job["analysis_id"]: job["snapshot"] for job in data["jobs"]}
    assert snapshots["east"]["zones"][0]["level"] == "MEDIUM"
    assert snapshots["east"]["zones"][0]["capacity"] == 5
    assert snapshots["west"]["zones"][0]["level"] == "LOW"
    assert snapshots["west"]["events"] == []
    assert snapshots["east"]["events"][0]["zone_id"] == "east"
    event = snapshots["east"]["events"][0]
    assert event["people"] == 1 and event["capacity"] == 5
    assert event["density"] == pytest.approx(2.5)
    assert event["matched_signals"] == ["zone_density"]
    assert event["emitted_at_ms"] > 0
    assert monitor.read("owner-a")["jobs"] == []
    assert len({snap["run_id"] for snap in snapshots.values()}) == 2
    for key, snapshot in snapshots.items():
        analysis = ctx["analyses"].get(owner_id="owner-a", analysis_id=key)
        assert analysis["status"] == "completed"
        assert analysis["result_run_id"] == snapshot["run_id"]
        prefix = f"analyses/{key}/runs/{analysis['result_run_id']}/"
        objects = ctx["object_store"].objects
        result = json.loads(objects[prefix + "results.json"])
        assert result["analysis_id"] == key
        assert {row["zone_id"] for row in result["windows"]} == {key}
        assert {row["assessment"]["level"] for row in result["windows"]} == {snapshot["zones"][0]["level"]}
        assert bool(result["incident_clip_count"]) == bool(snapshot["events"])
        if snapshot["events"]:
            with zipfile.ZipFile(io.BytesIO(objects[prefix + "incident_clips.zip"])) as archive:
                clips = json.loads(archive.read("incidents.json"))["clips"]
                assert [(event["zone_id"], event["level"]) for clip in clips for event in clip["events"]] == [
                    (key, "MEDIUM")
                ]
        else:
            assert prefix + "incident_clips.zip" not in objects
    assert not list(ctx["temp_root"].iterdir())


def test_live_capacity_warning_does_not_raise_a_risk_alarm():
    from crowdguard.risk.policy import DEFAULT_POLICY_PATH, DecisionPolicy
    from crowdguard_worker.live import PreviewPublisher

    monitor = PreviewPublisher("test", DecisionPolicy.load(DEFAULT_POLICY_PATH).bind([]), [], None)
    for index, row in enumerate(make_windows(zones=("door",), n=4)):
        row.values.update(people_count_end=6 + index, configured_capacity=10, density_people_per_m2=1)
        monitor.update(row)
    assert monitor.latest["door"].capacity_outlook.state == "approaching"
    assert monitor.latest["door"].capacity_outlook.eta_s == 1
    assert monitor.latest["door"].level == "LOW"
    assert not monitor.events


def test_live_events_capture_the_original_window_and_only_repeat_after_recovery():
    from crowdguard.risk.policy import DEFAULT_POLICY_PATH, DecisionPolicy
    from crowdguard_worker.live import PreviewPublisher

    publisher = PreviewPublisher("test", DecisionPolicy.load(DEFAULT_POLICY_PATH).bind([]), [], None)
    for row, density in zip(make_windows(zones=("door",), n=7), [1, 2.1, 2.7, 4, 6, 1, 2.3]):
        row.values["density_people_per_m2"] = density
        row.values["people_count_end"] = int(density * 10)
        publisher.update(row)
    assert [(e.sequence, e.previous_level, e.level, e.end_s) for e in publisher.events] == [
        (1, "LOW", "MEDIUM", 2), (2, "MEDIUM", "HIGH", 4),
        (3, "HIGH", "CRITICAL", 5), (4, "LOW", "MEDIUM", 7),
    ]
    assert publisher.events[0].people == 21
    assert publisher.events[0].density == 2.1
