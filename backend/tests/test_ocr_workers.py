"""Page-reading worker processes (app.pipeline.ocr_text): CPU budget and lifetime.

* The CPU budget follows a container's CPU quota (cgroup), not the host's core count, so
  ``OCR_WORKERS`` x onnxruntime threads stay within ``APP_CPUS``.
* Workers never outlive the server: :func:`ocr_text.shutdown_workers` (server shutdown)
  terminates them, and a worker whose parent died without that exits on its own.
"""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from app.pipeline import ocr_text

BACKEND = Path(__file__).resolve().parents[1]


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A zombie still answers kill(0); ask ps for its state.
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(out) and not out.startswith("Z")


def _submit(pool, fn, *args):
    with ocr_text._main_module_hidden():  # workers spawn here: keep pytest's __main__ out of them
        return pool.submit(fn, *args)


def _wait_gone(pid: int, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _alive(pid):
            return True
        time.sleep(0.2)
    return not _alive(pid)


# ----------------------------------------------------------------------------- CPU budget

def test_cgroup_v2_quota(tmp_path):
    (tmp_path / "cpu.max").write_text("400000 100000\n")
    assert ocr_text._cgroup_cpu_quota(str(tmp_path)) == 4.0
    (tmp_path / "cpu.max").write_text("max 100000\n")
    assert ocr_text._cgroup_cpu_quota(str(tmp_path)) is None


def test_cgroup_v1_quota(tmp_path):
    d = tmp_path / "cpu,cpuacct"
    d.mkdir()
    (d / "cpu.cfs_quota_us").write_text("250000\n")
    (d / "cpu.cfs_period_us").write_text("100000\n")
    assert ocr_text._cgroup_cpu_quota(str(tmp_path)) == 2.5
    (d / "cpu.cfs_quota_us").write_text("-1\n")
    assert ocr_text._cgroup_cpu_quota(str(tmp_path)) is None
    assert ocr_text._cgroup_cpu_quota(str(tmp_path / "missing")) is None


def test_container_cpu_limit_bounds_workers_and_threads(monkeypatch):
    """docker run --cpus=4 on a 12-core host: 2 workers x 2 threads, not 2 x 6."""
    monkeypatch.setattr(os, "cpu_count", lambda: 12)
    monkeypatch.setattr(ocr_text, "_cgroup_cpu_quota", lambda root="": 4.0)
    if hasattr(os, "sched_getaffinity"):
        monkeypatch.setattr(os, "sched_getaffinity", lambda _pid: set(range(12)))
    monkeypatch.delenv("OCR_THREADS", raising=False)
    monkeypatch.delenv("OCR_WORKERS", raising=False)
    assert ocr_text.cpu_budget() == 4
    assert ocr_text.default_workers() == 2
    assert ocr_text._worker_threads(2) == 2
    monkeypatch.setenv("OCR_THREADS", "8")
    assert ocr_text._worker_threads(2) == 4  # an explicit setting is still capped at the budget
    monkeypatch.setattr(ocr_text, "_cgroup_cpu_quota", lambda root="": 0.5)
    assert ocr_text.cpu_budget() == 1
    monkeypatch.setattr(ocr_text, "_cgroup_cpu_quota", lambda root="": None)
    assert ocr_text.cpu_budget() == 12


# ----------------------------------------------------------------------------- lifetime

def test_shutdown_workers_terminates_busy_workers_and_stops_the_reader(tmp_path):
    pool = ocr_text._SHARED_POOL.acquire(1)
    released = False
    try:
        pid = _submit(pool, os.getpid).result(timeout=120)
        busy = _submit(pool, time.sleep, 60)
        reader = ocr_text.PageReader(str(tmp_path / "x.pdf"), str(tmp_path), ocr_text.ReadOptions(), workers=2)
        reader._pool = pool
        reader._inflight[0] = (busy, None, ocr_text.WORK_OCR)
        assert ocr_text.shutdown_workers(timeout=5.0) == 1
        released = True
        assert _wait_gone(pid, 5.0)
        with pytest.raises(ocr_text.ReaderStopped):
            reader._collect(block=True)  # the page is not read again in the server process
        reader.close()
        assert ocr_text.shutdown_workers() == 0  # nothing left to stop
    finally:
        if not released:
            ocr_text._SHARED_POOL.release(pool)
    # A later document gets a fresh pool.
    pool2 = ocr_text._SHARED_POOL.acquire(1)
    try:
        assert pool2 is not pool and _submit(pool2, os.getpid).result(timeout=120) != pid
    finally:
        ocr_text._SHARED_POOL.release(pool2)


def test_workers_exit_when_the_server_dies_without_shutting_them_down():
    """A server killed mid-analysis (no lifespan shutdown) leaves no idle workers behind."""
    script = textwrap.dedent("""
        import os
        from app.pipeline import ocr_text
        pool = ocr_text._SHARED_POOL.acquire(1)
        print(pool.submit(os.getpid).result(timeout=120), flush=True)
        os._exit(0)  # die like a killed server: no pool shutdown, no atexit
    """)
    env = {**os.environ, "OCR_THREADS": "1", "LLM_DISABLED": "1"}
    out = subprocess.run([sys.executable, "-c", script], cwd=BACKEND, env=env, capture_output=True, text=True,
                         timeout=180)
    assert out.returncode == 0, out.stderr
    worker = int(out.stdout.strip().splitlines()[-1])
    try:
        assert _wait_gone(worker, ocr_text.PARENT_CHECK_S * 5 + 5)
    finally:
        if _alive(worker):
            os.kill(worker, 9)


def test_server_shutdown_stops_the_workers(data_dir, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import create_app

    calls: list[float] = []
    monkeypatch.setattr(ocr_text, "shutdown_workers", lambda timeout=5.0: calls.append(timeout) or 0)
    with TestClient(create_app()) as c:
        c.get("/api/health")
        assert calls == []
    assert len(calls) == 1
