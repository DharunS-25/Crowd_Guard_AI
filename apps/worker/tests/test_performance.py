from datetime import datetime, timezone

from crowdguard_worker.control import CheckGate
from crowdguard_platform.repositories.workers import WorkerStatusRepository


def test_gate_reduces_checks_and_checks_on_time_or_call_bound():
    now = [0.0]
    gate = CheckGate(clock=lambda: now[0])
    assert gate.due()
    assert sum(gate.due() for _ in range(300)) == 30
    now[0] = .251
    assert gate.due()
    assert gate.due(force=True)


def test_validation_claim_skips_analysis_without_consuming_attempt(worker_context):
    c = worker_context
    for name, kind in [('a', 'analyze'), ('b', 'validate_upload')]:
        c['analyses'].create(owner_id='owner-a', analysis_id=name, status='queued')
        c['jobs'].enqueue(owner_id='owner-a', analysis_id=name, job_id=name, job_type=kind,
                          created_at=datetime.now(timezone.utc))
    job = c['jobs'].claim_next(owner_id='owner-a', worker_id='worker', lease_seconds=60,
                                job_types=('validate_upload',))
    assert job['job_id'] == 'b'
    assert c['jobs'].get(owner_id='owner-a', job_id='a')['attempts'] == 0
    assert c['jobs'].claim_next(owner_id='owner-a', worker_id='worker', lease_seconds=60,
                               job_types=()) is None


def test_worker_status_is_owner_scoped_and_expires(worker_context, monkeypatch):
    import crowdguard_platform.repositories.workers as module
    now = [100.0]
    monkeypatch.setattr(module.time, 'time', lambda: now[0])
    repo = WorkerStatusRepository(worker_context['database'])
    repo.report('a', 'private-id', validation_ready=True, analysis_ready=False)
    assert repo.status('a') == dict(online=True, validation_ready=True, analysis_ready=False)
    assert repo.status('b')['online'] is False
    now[0] += 21
    assert repo.status('a')['online'] is False


def test_missing_weights_disables_analysis_only(monkeypatch):
    from crowdguard_worker.preflight import capabilities
    monkeypatch.setattr('crowdguard_worker.preflight.importlib.util.find_spec', lambda name: object())
    monkeypatch.delenv('CROWDGUARD_YOLO_WEIGHTS', raising=False)
    result = capabilities()
    assert result['validation_ready'] is True
    assert result['analysis_ready'] is False
