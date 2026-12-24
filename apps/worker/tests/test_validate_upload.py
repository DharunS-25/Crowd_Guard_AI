from crowdguard_contracts.analysis import AnalysisStatus
from crowdguard_worker.probe import ProbeSettings
from crowdguard_worker.validate_upload import run_validate_upload
from tests.fixtures.synthetic import Scenario, write_synthetic_video


def test_validation_caches_draft_polygons_without_another_download(tmp_path, worker_context, seed_upload):
    class Detector:
        def detect(self, frame):
            return [[x, 100, x + 10, 140] for x in range(60, 160, 10)]

    video = write_synthetic_video(tmp_path / "valid.mp4", Scenario(n_frames=12, fps=10.0))
    seed_upload(worker_context, source_bytes=video.read_bytes())
    result = run_validate_upload(
        owner_id="owner-a", upload_id="upload-a", scene_detector_factory=Detector,
        sessions=worker_context["uploads"], analyses=worker_context["analyses"],
        object_store=worker_context["object_store"], temp_root=worker_context["temp_root"],
    )
    assert result.accepted
    record = worker_context["analyses"].get(owner_id="owner-a", analysis_id="analysis-a")
    suggestions = record["source"]["zone_suggestions"]
    assert record["source"]["camera_quality"]["sampled_frames"] == 7
    assert suggestions["sampled_frames"] == 7
    assert suggestions["zones"][0]["zone_id"] == "auto-1"
    assert list(worker_context["temp_root"].rglob("*")) == []


def test_validate_upload_stores_preview_and_marks_analysis_ready(tmp_path, worker_context, seed_upload):
    video = write_synthetic_video(tmp_path / "valid.mp4", Scenario(n_frames=12, fps=10.0))
    source = video.read_bytes()
    seed_upload(worker_context, source_bytes=source)

    result = run_validate_upload(
        owner_id="owner-a", upload_id="upload-a",
        sessions=worker_context["uploads"], analyses=worker_context["analyses"],
        object_store=worker_context["object_store"], temp_root=worker_context["temp_root"],
        probe_settings=ProbeSettings(max_duration_s=5, max_width=640, max_height=480),
    )

    assert result.accepted is True
    analysis = worker_context["analyses"].get(owner_id="owner-a", analysis_id="analysis-a")
    assert analysis["status"] == AnalysisStatus.READY.value
    assert analysis["source"]["camera_quality"]["width"] == result.probe.width
    assert analysis["source"]["camera_quality"]["sampled_frames"] == 7
    assert analysis["source"]["frame_count"] == 12
    assert "analyses/analysis-a/preview.jpg" in worker_context["object_store"].objects
    assert list(worker_context["temp_root"].rglob("*")) == []


def test_camera_check_failure_still_allows_manual_review(tmp_path, worker_context, seed_upload, monkeypatch):
    def unavailable(*args, **kwargs):
        raise RuntimeError("simulated failure")

    monkeypatch.setattr("crowdguard.camera_quality.assess_camera", unavailable)
    video = write_synthetic_video(tmp_path / "valid.mp4", Scenario(n_frames=12, fps=10.0))
    seed_upload(worker_context, source_bytes=video.read_bytes())
    result = run_validate_upload(
        owner_id="owner-a", upload_id="upload-a", sessions=worker_context["uploads"],
        analyses=worker_context["analyses"], object_store=worker_context["object_store"],
        temp_root=worker_context["temp_root"],
    )
    assert result.accepted
    record = worker_context["analyses"].get(owner_id="owner-a", analysis_id="analysis-a")
    assert record["source"]["camera_quality"]["flags"] == ["unavailable"]


def test_rejected_corrupt_upload_deletes_source_and_records_safe_error(tmp_path, worker_context, seed_upload):
    seed_upload(worker_context, source_bytes=b"corrupt")

    result = run_validate_upload(
        owner_id="owner-a", upload_id="upload-a",
        sessions=worker_context["uploads"], analyses=worker_context["analyses"],
        object_store=worker_context["object_store"], temp_root=worker_context["temp_root"],
    )

    assert result.accepted is False
    assert result.error_code == "UPLOAD_REJECTED_CORRUPT"
    assert "uploads/analysis-a/source" not in worker_context["object_store"].objects
    analysis = worker_context["analyses"].get(owner_id="owner-a", analysis_id="analysis-a")
    assert analysis["status"] == AnalysisStatus.FAILED.value
    assert analysis["error"]["code"] == "UPLOAD_REJECTED_CORRUPT"
    assert list(worker_context["temp_root"].rglob("*")) == []


def test_checksum_mismatch_is_rejected_before_media_probe(tmp_path, worker_context, seed_upload, monkeypatch):
    seed_upload(worker_context, source_bytes=b"not the expected source")
    worker_context["uploads"].transition(
        owner_id="owner-a", upload_id="upload-a", expected_state="uploaded", new_state="uploaded",
        expected_source_sha256="0" * 64,
    )

    result = run_validate_upload(
        owner_id="owner-a", upload_id="upload-a",
        sessions=worker_context["uploads"], analyses=worker_context["analyses"],
        object_store=worker_context["object_store"], temp_root=worker_context["temp_root"],
    )

    assert result.accepted is False and result.error_code == "UPLOAD_REJECTED_CORRUPT"
    assert "uploads/analysis-a/source" not in worker_context["object_store"].objects


def test_validation_publishes_stage_updates_during_preparation(tmp_path, worker_context, seed_upload, monkeypatch):
    video = write_synthetic_video(tmp_path / "progress.mp4", Scenario(n_frames=12, fps=10))
    seed_upload(worker_context, source_bytes=video.read_bytes())
    repository = worker_context["analyses"]
    original = repository.transition
    updates = []

    def transition(**kwargs):
        updates.append((kwargs.get("stage"), kwargs.get("progress")))
        return original(**kwargs)

    monkeypatch.setattr(repository, "transition", transition)
    run_validate_upload(
        owner_id="owner-a", upload_id="upload-a",
        sessions=worker_context["uploads"], analyses=repository,
        object_store=worker_context["object_store"], temp_root=worker_context["temp_root"],
    )
    stages = [stage for stage, _ in updates if stage]
    assert stages[0:2] == ["download", "checksum"]
    assert stages.count("probe") >= 2
    assert stages[-1] == "preview"
    assert updates[-1][1] == 1.0
