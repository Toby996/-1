from __future__ import annotations

import threading
import time


class RateLimiter:
    def __init__(self, bytes_per_second: float) -> None:
        self._rate = max(0.0, float(bytes_per_second))
        self._lock = threading.Lock()
        self._next_slot = 0.0

    def acquire(self, size: int) -> None:
        if self._rate <= 0 or size <= 0:
            return
        duration = float(size) / self._rate
        with self._lock:
            now = time.monotonic()
            if self._next_slot < now:
                self._next_slot = now
            sleep_for = self._next_slot - now
            self._next_slot += duration
        if sleep_for > 0:
            time.sleep(sleep_for)
