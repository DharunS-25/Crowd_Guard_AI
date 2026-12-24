"""Admission control for extra local worker slots. Existing leases always drain."""
import logging
import os
import time

logger = logging.getLogger(__name__)


def pressure(slot):
    try:
        import psutil
        if psutil.cpu_percent(interval=.1) >= 90:
            return "CPU"
        memory = psutil.virtual_memory()
        # A companion reuses the host runtime and model loaded by its primary.
        # Keep a 1 GiB reserve plus 512 MiB per shared slot, while retaining
        # the host-wide 90% guard even when the paired model is already warm.
        shared = os.getenv("CROWDGUARD_WORKER_SLOTS") == "2" and slot % 2 == 1
        reserve_gib = 1 + slot * (0.5 if shared else 1)
        if memory.available < reserve_gib * 1024**3 or memory.percent >= 90:
            return "RAM"
    except (ImportError, OSError):
        return "host metrics unavailable"
    try:
        import pynvml as nv
    except ImportError:
        return None
    try:
        nv.nvmlInit()
        try:
            # DirectML adapter indices are unrelated to NVML indices. Use
            # conservative host-wide pressure instead of guessing the mapping.
            for index in range(nv.nvmlDeviceGetCount()):
                handle = nv.nvmlDeviceGetHandleByIndex(index)
                if nv.nvmlDeviceGetMemoryInfo(handle).free < slot * 1024**3:
                    return "VRAM"
                if nv.nvmlDeviceGetUtilizationRates(handle).gpu >= 95:
                    return "GPU"
        finally:
            nv.nvmlShutdown()
    except nv.NVMLError:
        pass  # Non-NVIDIA or unavailable counters. Retain CPU/RAM checks.
    return None


class Admission:
    def __init__(self, slot):
        self.slot = slot
        self.resume_at = 0
        self.reason = None

    def allow_analysis(self):
        if not self.slot or os.getenv("CROWDGUARD_RESOURCE_SCHEDULING", "1") == "0":
            return True
        now = time.monotonic()
        if now < self.resume_at:
            return False
        reason = pressure(self.slot)
        if reason:
            self.resume_at = now + 5
        if reason != self.reason:
            logger.info("Analysis slot %d admission: %s", self.slot, reason or "resumed")
            self.reason = reason
        return not reason
