from crowdguard_contracts.analysis import AnalysisStatus
from crowdguard_worker.probe import ProbeSettings
from crowdguard_worker.validate_upload import run_validate_upload
from tests.fixtures.synthetic import Scenario, write_synthetic_video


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
    assert analysis["source"]["frame_count"] == 12
    assert "analyses/analysis-a/preview.jpg" in worker_context["object_store"].objects
    assert list(worker_context["temp_root"].rglob("*")) == []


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
