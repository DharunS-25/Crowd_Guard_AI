"""Lease-based job dispatch for the single-process worker deployment."""

from __future__ import annotations

import hashlib
import logging
import os
import socket
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Mapping

logger = logging.getLogger(__name__)


class TerminalWorkerError(RuntimeError):
    """A permanent job failure that should not consume the retry budget."""

    terminal_status = "failed"

    def __init__(self, code: str, message: str = "Worker job cannot be completed"):
        super().__init__(message)
        self.code = code


class WorkerRunner:
    def __init__(
        self,
        *,
        jobs,
        handlers: Mapping[str, Callable[[dict], object]],
        object_store=None,
        lease_seconds: float = 60.0,
        retry_delay_s: float = 1.0,
        job_types: tuple[str, ...] | None = None,
        is_published: Callable[[dict], bool] | None = None,
    ):
        if lease_seconds <= 0 or retry_delay_s < 0:
            raise ValueError("lease_seconds must be positive and retry_delay_s cannot be negative")
        self.jobs = jobs
        self.handlers = dict(handlers)
        self.object_store = object_store
        self.lease_seconds = lease_seconds
        self.retry_delay_s = retry_delay_s
        self.job_types = job_types
        self.is_published = is_published

    def run_once(self, *, owner_id: str, worker_id: str, allow_analysis: bool = True) -> bool:
        kinds = self.job_types
        if not allow_analysis:
            kinds = ("validate_upload",) if kinds is None else tuple(k for k in kinds if k != "analyze")
        if kinds == ():
            return False
        job = self.jobs.claim_next(
            owner_id=owner_id,
            worker_id=worker_id,
            lease_seconds=self.lease_seconds,
            **({'job_types': kinds} if kinds is not None else {}),
        )
        if job is None:
            return False

        stop_heartbeat = threading.Event()
        lease_lost = threading.Event()
        heartbeat = threading.Thread(
            target=self._heartbeat,
            args=(job, worker_id, stop_heartbeat, lease_lost),
            name=f"crowdguard-heartbeat-{job['job_id']}",
            daemon=True,
        )
        heartbeat.start()
        error = None
        cancelled = False
        terminal_failure = False
        try:
            if job["job_type"] == "analyze":
                if self.object_store is None:
                    raise RuntimeError("An object store is required for analysis retries")
                job["run_id"] = _run_id_for_attempt(job["job_id"], job["attempts"])
                attempts = () if self.is_published and self.is_published(job) else range(1, job["attempts"])
                for old_attempt in attempts:
                    old_run_id = _run_id_for_attempt(job["job_id"], old_attempt)
                    self.object_store.delete_prefix(
                        f"analyses/{job['analysis_id']}/runs/{old_run_id}/"
                    )
            handler = self.handlers.get(job["job_type"])
            if handler is None:
                raise RuntimeError("No worker handler is configured for this job type")
            handler(job)
        except Exception as exc:
            if getattr(exc, "terminal_status", None) == "cancelled":
                cancelled = True
            else:
                code = getattr(exc, "code", "PROCESSING_FAILED")
                error = {"code": getattr(code, "value", code)}
                terminal_failure = getattr(exc, "terminal_status", None) == "failed"
                logger.exception("Worker job failed (job_id=%s, job_type=%s)", job["job_id"], job["job_type"])
        finally:
            stop_heartbeat.set()
            heartbeat.join(timeout=min(1.0, self.lease_seconds / 3.0))

        # A worker that lost its lease must not release a job now owned by a peer.
        if lease_lost.is_set():
            return True

        now = datetime.now(timezone.utc)
        if cancelled:
            self.jobs.release(
                owner_id=owner_id,
                job_id=job["job_id"],
                worker_id=worker_id,
                retry=False,
                now=now,
                error=None,
                terminal_status="cancelled",
            )
            return True

        if error is None:
            self.jobs.release(
                owner_id=owner_id,
                job_id=job["job_id"],
                worker_id=worker_id,
                retry=False,
                now=now,
                terminal_status="completed",
            )
            return True

        retry = not terminal_failure and job["attempts"] < job["max_attempts"]
        delay = self.retry_delay_s * (2 ** max(0, job["attempts"] - 1))
        self.jobs.release(
            owner_id=owner_id,
            job_id=job["job_id"],
            worker_id=worker_id,
            retry=retry,
            now=now,
            available_at=now + timedelta(seconds=delay),
            error=error,
            terminal_status="failed",
        )
        return True

    def _heartbeat(self, job: dict, worker_id: str, stop: threading.Event, lease_lost: threading.Event) -> None:
        interval = max(0.05, self.lease_seconds / 3.0)
        while not stop.wait(interval):
            try:
                extended = self.jobs.heartbeat(
                    owner_id=job["owner_id"],
                    job_id=job["job_id"],
                    worker_id=worker_id,
                    lease_seconds=self.lease_seconds,
                )
            except Exception:
                # A transient SQLite write failure is not proof that the lease
                # was lost. Retry promptly while the repository can still fence it.
                if stop.wait(min(0.5, interval)):
                    return
                try:
                    extended = self.jobs.heartbeat(
                        owner_id=job["owner_id"], job_id=job["job_id"],
                        worker_id=worker_id, lease_seconds=self.lease_seconds,
                    )
                except Exception:
                    logger.exception("Worker could not renew job lease (job_id=%s)", job["job_id"])
                    extended = False
            if not extended:
                lease_lost.set()
                return


def _run_id_for_attempt(job_id: str, attempt: int) -> str:
    """Derive a unique, path-safe run ID so a later lease owner can reap it."""

    job_digest = hashlib.sha256(job_id.encode("utf-8")).hexdigest()[:20]
    return f"run-{job_digest}-{attempt}"


def build_worker_runner(
    *,
    database=None,
    object_store=None,
    detector_factory: Callable[[], object] | None = None,
    temp_root: str | Path = "var/worker-tmp",
    lease_seconds: float | None = None,
    retry_delay_s: float | None = None,
) -> WorkerRunner:
    """Wire the upload-validation and analysis handlers to the durable queue.

    Dependencies can be injected for tests. The default object store uses the
    same environment settings as the API and boto3's standard credential chain.
    """

    from crowdguard_contracts.analysis import AnalysisStatus
    from crowdguard_contracts.errors import ErrorCode
    from crowdguard_platform.db import Database
    from crowdguard_platform.repositories import (
        AnalysisRepository,
        ArtifactRepository,
        JobRepository,
        UploadSessionRepository,
        ZoneConfigRepository,
    )
    from crowdguard_platform.settings import Settings
    from crowdguard_platform.storage.s3 import S3ObjectStore

    if database is None:
        database = Database(Settings.from_env())
    database.initialize()

    if object_store is None:
        region = os.getenv("CROWDGUARD_S3_REGION") or os.getenv("AWS_REGION", "us-east-1")
        custom_endpoint = os.getenv("CROWDGUARD_S3_ENDPOINT_URL") or None
        object_store = S3ObjectStore(
            bucket=os.getenv("CROWDGUARD_S3_BUCKET", "crowdguard-local"),
            endpoint_url=custom_endpoint or f"https://s3.{region}.amazonaws.com",
            region_name=region,
            addressing_style="auto" if custom_endpoint else "virtual",
        )

    from crowdguard_platform.repositories.monitor import MonitorRepository
    monitor = MonitorRepository(database)
    analyses = AnalysisRepository(database)
    artifacts = ArtifactRepository(database)
    jobs = JobRepository(database)
    sessions = UploadSessionRepository(database)
    zones = ZoneConfigRepository(database)
    work_dir = Path(temp_root)

    def validate_upload(job: dict):
        from .validate_upload import run_validate_upload

        upload_id = (job.get("payload") or {}).get("upload_id")
        if not upload_id:
            raise TerminalWorkerError(ErrorCode.INVALID_STATE.value)
        record = analyses.get(owner_id=job["owner_id"], analysis_id=job["analysis_id"])
        if record and record["status"] == AnalysisStatus.READY.value:
            return
        result = run_validate_upload(
            owner_id=job["owner_id"],
            upload_id=upload_id,
            sessions=sessions,
            analyses=analyses,
            object_store=object_store,
            temp_root=work_dir,
            scene_detector_factory=detector_factory or _configured_detector_factory,
        )
        if not result.accepted:
            raise TerminalWorkerError(result.error_code or ErrorCode.UPLOAD_REJECTED_CORRUPT.value)
        return result

    def analyze(job: dict):
        from . import analyze as analysis_module
        from .analyze import AnalysisCancelled

        owner_id = job["owner_id"]
        analysis_id = job["analysis_id"]
        record = analyses.get(owner_id=owner_id, analysis_id=analysis_id)
        if record is None:
            raise TerminalWorkerError(ErrorCode.NOT_FOUND.value)
        current_status = record["status"]
        if current_status == AnalysisStatus.CANCELLED.value:
            raise AnalysisCancelled("analysis was cancelled")
        if current_status == AnalysisStatus.COMPLETED.value:
            return
        if current_status not in {
            AnalysisStatus.QUEUED.value,
            AnalysisStatus.PROCESSING.value,
            AnalysisStatus.FAILED.value,
        }:
            raise TerminalWorkerError(ErrorCode.INVALID_STATE.value)

        try:
            detector = (detector_factory or _configured_detector_factory)()
        except Exception as exc:
            analyses.transition(
                owner_id=owner_id,
                analysis_id=analysis_id,
                expected_status=current_status,
                new_status=AnalysisStatus.FAILED,
                stage="failed",
                error={"code": ErrorCode.PROCESSING_FAILED.value},
            )
            raise TerminalWorkerError(ErrorCode.PROCESSING_FAILED.value) from exc

        if current_status != AnalysisStatus.PROCESSING.value:
            if not analyses.transition(
                owner_id=owner_id,
                analysis_id=analysis_id,
                expected_status=current_status,
                new_status=AnalysisStatus.PROCESSING,
                stage="download",
                progress=0.02,
                error={},
            ):
                raise TerminalWorkerError(ErrorCode.INVALID_STATE.value)

        payload = job.get("payload") or {}
        return analysis_module.run_analysis(
            owner_id=owner_id,
            analysis_id=analysis_id,
            run_id=job["run_id"],
            analyses=analyses,
            zones=zones,
            artifacts=artifacts,
            object_store=object_store,
            temp_root=work_dir,
            detector=detector,
            publish_preview=lambda snapshot: monitor.publish(job, snapshot),
            policy_path=os.getenv("CROWDGUARD_RISK_POLICY_PATH") or None,
            zone_config_id=payload.get("zone_config_id"),
            zone_config_version=payload.get("zone_config_version"),
        )

    return WorkerRunner(
        jobs=jobs,
        handlers={"validate_upload": validate_upload, "analyze": analyze},
        object_store=object_store,
        is_published=lambda job: _analysis_published(analyses, job),
        lease_seconds=lease_seconds or float(os.getenv("CROWDGUARD_WORKER_LEASE_SECONDS", "60")),
        retry_delay_s=retry_delay_s if retry_delay_s is not None else float(os.getenv("CROWDGUARD_WORKER_RETRY_DELAY_S", "1")),
    )


def _analysis_published(analyses, job):
    record = analyses.get(owner_id=job["owner_id"], analysis_id=job["analysis_id"])
    return record is not None and record["status"] == "completed"


def _configured_detector_factory():
    """Load an explicitly configured YOLO model; never trigger a weight download."""

    mode = os.getenv("CROWDGUARD_DETECTOR_MODE", "standard")
    if mode == "indoor":
        import cv2
        from crowdguard.indoor_detection import IndoorDetector
        threads = int(os.getenv("CROWDGUARD_TORCH_THREADS", "2"))
        confidence = float(os.getenv("CROWDGUARD_YOLO_CONF", "0.25"))
        if threads < 1 or not 0 < confidence < 1:
            raise ValueError("Invalid indoor detector threads or confidence")
        cv2.setNumThreads(threads)
        detector = IndoorDetector(
            os.environ["CROWDGUARD_INDOOR_WEIGHTS"], confidence,
            backend=os.getenv("CROWDGUARD_INDOOR_BACKEND", "opencv"),
            device=int(os.getenv("CROWDGUARD_DIRECTML_DEVICE", "0")),
        )
        if _paired_slots():
            detector.enable_batching(os.environ["CROWDGUARD_INDOOR_WEIGHTS"],
                                     int(os.getenv("CROWDGUARD_DIRECTML_DEVICE", "0")))
        return detector

    model_path = os.getenv("CROWDGUARD_YOLO_WEIGHTS")
    if not model_path or not Path(model_path).is_file():
        raise FileNotFoundError("CROWDGUARD_YOLO_WEIGHTS must point to an existing model file")
    from crowdguard.processing import UltralyticsDetector

    size = int(os.getenv('CROWDGUARD_YOLO_IMGSZ', '640'))
    confidence = float(os.getenv('CROWDGUARD_YOLO_CONF', '0.25'))
    if size < 320 or size > 2048 or size % 32 or not 0 < confidence < 1:
        raise ValueError('Detector size must be 320–2048 in multiples of 32 and confidence between 0 and 1')
    if mode == 'tiled':
        import torch
        from crowdguard.tiled_detection import TiledUltralyticsDetector
        tile_size = int(os.getenv("CROWDGUARD_TILE_IMGSZ", "").strip() or size)
        if not 320 <= tile_size <= 2048 or tile_size % 32:
            raise ValueError("CROWDGUARD_TILE_IMGSZ must be 320–2048 in multiples of 32")
        if not torch.cuda.is_available():
            cpu_threads = int(os.getenv("CROWDGUARD_TORCH_THREADS", "2"))
            if cpu_threads < 1:
                raise ValueError("CROWDGUARD_TORCH_THREADS must be positive")
            torch.set_num_threads(cpu_threads)
        return TiledUltralyticsDetector(model_path=model_path, imgsz=size, conf=confidence, tile_imgsz=tile_size)
    if mode != 'standard':
        raise ValueError('CROWDGUARD_DETECTOR_MODE must be standard, tiled or indoor')
    return UltralyticsDetector(model_path=model_path, imgsz=size, conf=confidence)


def _paired_slots():
    return (os.getenv("CROWDGUARD_WORKER_SLOTS") == "2"
            and os.getenv("CROWDGUARD_GPU_BATCH_SIZE") == "2"
            and os.getenv("CROWDGUARD_DETECTOR_MODE") == "indoor"
            and os.getenv("CROWDGUARD_INDOOR_BACKEND") == "directml")


def main() -> None:
    """Run the single-process polling worker until interrupted."""

    try:
        from dotenv import load_dotenv
    except ImportError:
        pass
    else:
        load_dotenv()
    logging.basicConfig(
        level=os.getenv("CROWDGUARD_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    runner = build_worker_runner()
    owner_id = os.getenv("CROWDGUARD_OWNER_ID", "local-operator")
    owner_id = os.getenv("CROWDGUARD_OPERATOR_OWNER_ID", owner_id)
    worker_id = os.getenv("CROWDGUARD_WORKER_ID") or f"{socket.gethostname()}-{os.getpid()}"
    poll_interval = float(os.getenv("CROWDGUARD_WORKER_POLL_INTERVAL_S", "1"))
    if poll_interval <= 0:
        raise ValueError("CROWDGUARD_WORKER_POLL_INTERVAL_S must be positive")
    logger.info("Worker started (owner_id=%s, worker_id=%s)", owner_id, worker_id)
    from .preflight import capabilities
    from crowdguard_platform.repositories.workers import WorkerStatusRepository
    from crowdguard_platform.db import Database
    from crowdguard_platform.settings import Settings
    status_database = Database(Settings.from_env())
    status_database.initialize()
    status_repository = WorkerStatusRepository(status_database)
    status_stop = threading.Event()
    # Model imports and loading belong to the polling thread. The heartbeat
    # thread reports a snapshot and can still run during model startup.
    ready = {"validation_ready": False, "analysis_ready": False}

    def report_status():
        while not status_stop.is_set():
            try:
                state = ready
                status_repository.report(owner_id, worker_id, validation_ready=state['validation_ready'], analysis_ready=state['analysis_ready'])
            except Exception:
                logger.warning('Worker status report failed')
            status_stop.wait(5)

    threading.Thread(target=report_status, daemon=True).start()
    from .resources import Admission
    slot = int(os.getenv("CROWDGUARD_WORKER_SLOT", "0"))
    admission = Admission(slot)

    def poll(identity, gate):
        try:
            processed = runner.run_once(owner_id=owner_id, worker_id=identity,
                                        allow_analysis=gate.allow_analysis())
        except Exception:
            logger.exception("Worker queue iteration failed")
            processed = False
        if not processed:
            status_stop.wait(poll_interval)

    def companion():
        gate = Admission(slot + 1)
        while not status_stop.is_set():
            poll(worker_id + "-peer", gate)

    peer = None
    next_check = 0.0
    try:
        while True:
            if time.monotonic() >= next_check:
                ready = capabilities()
                runner.job_types = tuple(kind for kind, enabled in (
                    ('validate_upload', ready['validation_ready']), ('analyze', ready['analysis_ready'])) if enabled)
                logger.info('Worker capabilities validation=%s analysis=%s', ready['validation_ready'], ready['analysis_ready'])
                next_check = time.monotonic() + 30
                if peer is None and _paired_slots() and ready["analysis_ready"]:
                    # Older Ultralytics releases share a global track counter.
                    # Only run concurrent trackers with private ID allocators.
                    detector = _configured_detector_factory()
                    if hasattr(detector.tracker, "_ids"):
                        peer = threading.Thread(target=companion, name="analysis-peer", daemon=True)
                        peer.start()
                    else:
                        logger.warning("Per-tracker IDs unavailable, using one slot")
                    del detector
            poll(worker_id, admission)
    except KeyboardInterrupt:
        logger.info("Worker stopped")
    finally:
        status_stop.set()


if __name__ == "__main__":
    main()
