"""Time budgets for the performance tests.

The budgets are for a developer machine. Shared CI runners (2 CPUs, other jobs on the host) are
slower, so CI sets PERF_SLACK=2; the tests still catch an algorithm that turns quadratic.
"""
from __future__ import annotations

import os


def budget(seconds: float) -> float:
    """``seconds`` scaled by the PERF_SLACK environment variable (default 1)."""
    return seconds * float(os.environ.get("PERF_SLACK", "1"))
