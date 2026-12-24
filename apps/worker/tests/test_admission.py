from types import SimpleNamespace
import sys

import pytest
from crowdguard_worker import resources
from crowdguard_worker.runner import WorkerRunner
from scripts.dev import worker_environments


def test_pairing_preserves_job_budget_and_requires_indoor_directml():
    config = dict(CROWDGUARD_WORKER_COUNT="3", CROWDGUARD_GPU_BATCH_SIZE="2",
                  CROWDGUARD_DETECTOR_MODE="indoor", CROWDGUARD_INDOOR_BACKEND="directml")
    workers = list(worker_environments(config, 8))
    assert [(env["CROWDGUARD_WORKER_SLOT"], env["CROWDGUARD_WORKER_SLOTS"])
            for _, env in workers] == [("0", "2"), ("2", "1")]
    config["CROWDGUARD_INDOOR_BACKEND"] = "opencv"
    assert len(list(worker_environments(config, 8))) == 3
    with pytest.raises(ValueError):
        list(worker_environments({"CROWDGUARD_GPU_BATCH_SIZE": "3"}, 8))


def test_pressure_signals(monkeypatch):
    host = SimpleNamespace(cpu_percent=lambda interval: 91,
                           virtual_memory=lambda: SimpleNamespace(available=2**30, percent=80))
    gpu = SimpleNamespace(nvmlInit=lambda: None, nvmlShutdown=lambda: None, nvmlDeviceGetCount=lambda: 1,
                          nvmlDeviceGetHandleByIndex=lambda i: i,
                          nvmlDeviceGetMemoryInfo=lambda i: SimpleNamespace(free=1),
                          nvmlDeviceGetUtilizationRates=lambda i: SimpleNamespace(gpu=99))
    monkeypatch.setitem(sys.modules, "psutil", host)
    monkeypatch.setitem(sys.modules, "pynvml", gpu)
    assert resources.pressure(1) == "CPU"
    host.cpu_percent = lambda interval: 0
    assert resources.pressure(1) == "RAM"
    host.virtual_memory = lambda: SimpleNamespace(available=2**34, percent=40)
    assert resources.pressure(1) == "VRAM"
    gpu.nvmlDeviceGetMemoryInfo = lambda i: SimpleNamespace(free=2**33)
    assert resources.pressure(1) == "GPU"
    monkeypatch.setitem(sys.modules, "pynvml", None)
    assert resources.pressure(1) is None


def test_shared_slot_reserves_less_ram_but_still_defers_when_host_is_full(monkeypatch):
    memory = SimpleNamespace(available=1792 * 1024**2, percent=89)
    host = SimpleNamespace(cpu_percent=lambda interval: 25, virtual_memory=lambda: memory)
    monkeypatch.setitem(sys.modules, "psutil", host)
    monkeypatch.setitem(sys.modules, "pynvml", None)
    monkeypatch.setenv("CROWDGUARD_WORKER_SLOTS", "1")
    assert resources.pressure(1) == "RAM"
    monkeypatch.setenv("CROWDGUARD_WORKER_SLOTS", "2")
    assert resources.pressure(1) is None
    memory.percent = 90
    assert resources.pressure(1) == "RAM"
    memory.percent = 80
    memory.available = 1400 * 1024**2
    assert resources.pressure(1) == "RAM"


def test_admission_cools_down_before_claim_and_keeps_validation(monkeypatch):
    claims = []
    runner = WorkerRunner(jobs=SimpleNamespace(claim_next=lambda **kwargs: claims.append(kwargs)),
                          handlers={}, job_types=("validate_upload", "analyze"))
    monkeypatch.setenv("CROWDGUARD_RESOURCE_SCHEDULING", "1")
    monkeypatch.setattr(resources, "pressure", lambda slot: next(readings))
    monkeypatch.setattr(resources, "time", SimpleNamespace(monotonic=lambda: now))
    readings = iter(["GPU", None])
    assert resources.Admission(0).allow_analysis()
    gate = resources.Admission(1)
    for now in (1, 4, 7):
        runner.run_once(owner_id="user", worker_id="extra", allow_analysis=gate.allow_analysis())
    assert [claim["job_types"] for claim in claims] == [("validate_upload",)] * 2 + [runner.job_types]
    runner.job_types = ("analyze",)
    assert not runner.run_once(owner_id="user", worker_id="extra", allow_analysis=False)
    assert len(claims) == 3
