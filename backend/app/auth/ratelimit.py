"""In-memory sliding-window counter of failed sign-ins (per client address, per unknown email).

Per process: enough to slow down password guessing against one server. Account lockout
(``users.failed_logins`` / ``locked_until``) is stored in the database and is the real guard.
"""
from __future__ import annotations

import threading
import time
from collections import deque


class FailureWindow:
    def __init__(self, limit: int, window_s: float) -> None:
        self.limit = limit
        self.window_s = window_s
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque[float]:
        hits = self._hits.get(key)
        if hits is None:
            return deque()
        while hits and now - hits[0] > self.window_s:
            hits.popleft()
        if not hits:
            del self._hits[key]
        return hits

    def blocked_for(self, key: str) -> float:
        """Seconds until ``key`` may try again (0 when it may try now)."""
        now = time.monotonic()
        with self._lock:
            hits = self._prune(key, now)
            if len(hits) < self.limit:
                return 0.0
            return max(1.0, self.window_s - (now - hits[0]))

    def add(self, key: str) -> int:
        """Record one failure; returns the failures within the window."""
        now = time.monotonic()
        with self._lock:
            hits = self._prune(key, now)
            hits.append(now)
            self._hits[key] = hits
            if len(self._hits) > 10_000:  # bound memory under a spray of addresses
                for stale in [k for k, v in self._hits.items() if not v or now - v[-1] > self.window_s]:
                    del self._hits[stale]
            return len(hits)

    def clear(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._hits.clear()
            else:
                self._hits.pop(key, None)
