"""Bound expensive cooperative checks without slowing local cancellation."""
import time


class CheckGate:
    def __init__(self, *, clock=time.monotonic, seconds=.25, calls=10):
        self.clock, self.seconds, self.calls = clock, seconds, calls
        self.last = None
        self.count = 0

    def due(self, *, force=False):
        now = self.clock()
        self.count += 1
        if force or self.last is None or now - self.last >= self.seconds or self.count >= self.calls:
            self.last, self.count = now, 0
            return True
        return False
