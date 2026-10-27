"""app.sandbox: work on untrusted files runs in child processes; a crash, a hang or a
runaway allocation there raises in the caller (and only for that call), never takes the
calling process down."""
from __future__ import annotations

import os
import threading
import time

import pytest

import sandbox_faults as F
from app import sandbox


def _gone(pid: int, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def test_run_isolated_returns_plain_data_from_a_child_that_is_then_gone():
    pid = sandbox.run_isolated(F.getpid, timeout=60)
    assert pid != os.getpid()
    assert _gone(pid)
    assert sandbox.run_isolated(F.echo, 1, "a", x=[2], timeout=60) == ((1, "a"), {"x": [2]})


def test_the_functions_own_errors_come_back_as_they_are():
    with pytest.raises(ValueError, match="this file is odd"):
        sandbox.run_isolated(F.fail, "this file is odd", timeout=60)


def test_a_segfault_fails_the_call_and_the_worker_starts_a_fresh_child():
    with sandbox.Worker(name="test") as w:
        first = w.call(F.getpid, timeout=60)
        with pytest.raises(sandbox.ChildCrashed) as info:
            w.call(F.segfault, timeout=60)
        assert "SIGSEGV" in info.value.detail or "signal" in info.value.detail
        assert info.value.reason == "the reader crashed"
        second = w.call(F.getpid, timeout=60)
        assert second != first and w.started == 2


def test_a_hang_is_stopped_at_the_timeout():
    with sandbox.Worker(name="test") as w:
        pid = w.call(F.getpid, timeout=60)
        t0 = time.monotonic()
        with pytest.raises(sandbox.ChildTimedOut) as info:
            w.call(F.hang, timeout=1.0)
        assert time.monotonic() - t0 < 10
        assert "longer than 1 second" in info.value.reason
        assert _gone(pid)
        assert w.call(F.echo, 3, timeout=60) == ((3,), {})


def test_one_shot_children_have_a_cpu_limit():
    t0 = time.monotonic()
    with pytest.raises((sandbox.ChildTimedOut,)):
        sandbox.run_isolated(F.hang, timeout=2.0)
    assert time.monotonic() - t0 < 15


def test_a_runaway_allocation_is_stopped_at_the_memory_limit():
    limits = sandbox.Limits(memory_mb=400)
    with sandbox.Worker(limits, name="test") as w:
        t0 = time.monotonic()
        with pytest.raises(sandbox.ChildOutOfMemory) as info:
            w.call(F.hog, timeout=120)
        assert time.monotonic() - t0 < 60
        assert "400 MB" in info.value.reason
        assert w.call(F.echo, "next", timeout=60) == (("next",), {})


def test_pool_failures_stay_with_their_task():
    pool = sandbox.WorkerPool(2, name="test")
    try:
        slow = pool.submit(F.sleep, 1.5)
        crash = pool.submit(F.segfault)
        assert slow.result(timeout=60) == 1.5
        with pytest.raises(sandbox.ChildCrashed):
            crash.result(timeout=60)
        hung = pool.submit(F.hang, timeout=1.0)
        ok = pool.submit(F.echo, "fine")
        with pytest.raises(sandbox.ChildTimedOut):
            hung.result(timeout=60)
        assert ok.result(timeout=60) == (("fine",), {})
        assert pool.submit(F.echo, 1).result(timeout=60) == ((1,), {})  # recovered
    finally:
        pool.shutdown(kill=True)


def test_pool_cancel_kills_only_that_callers_tasks():
    pool = sandbox.WorkerPool(2, name="test")
    try:
        mine = pool.submit(F.sleep, 30, tag="job-a")
        other = pool.submit(F.sleep, 1.0, tag="job-b")
        queued = pool.submit(F.sleep, 30, tag="job-a")
        time.sleep(1.0)  # both started
        assert pool.cancel("job-a") == 1
        with pytest.raises(sandbox.TaskCancelled):
            mine.result(timeout=10)
        assert queued.cancelled() or isinstance(queued.exception(timeout=10), sandbox.TaskCancelled)
        assert other.result(timeout=30) == 1.0
    finally:
        pool.shutdown(kill=True)


def test_pool_shutdown_kills_busy_children():
    pool = sandbox.WorkerPool(1, name="test")
    pid = pool.submit(F.getpid).result(timeout=60)
    busy = pool.submit(F.sleep, 60)
    time.sleep(0.5)
    assert pool.shutdown(wait=True, kill=True) == 1
    assert _gone(pid)
    with pytest.raises(sandbox.PoolStopped):
        busy.result(timeout=10)
    with pytest.raises(sandbox.PoolStopped):
        pool.submit(F.echo)


def test_a_cancelled_job_stops_waiting_and_kills_its_child():
    token = sandbox.StopToken()
    w = sandbox.Worker(name="test")
    pid = w.call(F.getpid, timeout=60)
    threading.Timer(0.5, token.cancel, args=("Stopped by Pat.",)).start()
    t0 = time.monotonic()
    with sandbox.stop_scope(token), pytest.raises(sandbox.JobCancelled, match="Stopped by Pat."):
        w.call(F.hang, timeout=60)
    assert time.monotonic() - t0 < 5
    assert _gone(pid)
    w.close()


def test_a_job_past_its_deadline_stops():
    token = sandbox.StopToken(deadline_s=0.5)
    with sandbox.Worker(name="test") as w, sandbox.stop_scope(token):
        with pytest.raises(sandbox.JobTimedOut, match="took longer than"):
            w.call(F.hang, timeout=60)
        with pytest.raises(sandbox.JobTimedOut):
            sandbox.check_stop()
    sandbox.check_stop()  # outside the scope: no token


def test_stop_is_not_an_exception_the_pipeline_guards_swallow():
    assert not issubclass(sandbox.Stopped, Exception)
    assert issubclass(sandbox.ChildCrashed, RuntimeError)


def test_child_hooks_run_in_every_new_child(tmp_path, monkeypatch):
    marks = tmp_path / "marks.txt"
    monkeypatch.setattr(sandbox, "CHILD_HOOKS", [(F.mark_child, (str(marks),))])
    pid = sandbox.run_isolated(F.getpid, timeout=60)
    assert marks.read_text().split() == [str(pid)]


def test_duration_text():
    assert sandbox.duration_text(1) == "1 second"
    assert sandbox.duration_text(45) == "45 seconds"
    assert sandbox.duration_text(300) == "5 minutes"
    assert sandbox.duration_text(7200) == "2 hours"
    assert sandbox.duration_text(5400) == "1.5 hours"


def test_a_child_killed_from_outside_is_retried_once_in_a_fresh_child(tmp_path):
    """The kernel's OOM killer (container out of memory) may take a reader that was not the
    cause: its call runs once more. A crash of its own (SIGSEGV) is not retried."""
    marker = tmp_path / "killed"
    with sandbox.Worker(name="test") as w:
        assert w.call(F.killed_once, str(marker), timeout=60) == "read"
        assert marker.exists() and w.started == 2
    marker.unlink()
    pool = sandbox.WorkerPool(1, name="test")
    try:
        assert pool.submit(F.killed_once, str(marker)).result(timeout=60) == "read"
    finally:
        pool.shutdown(kill=True)
    with sandbox.Worker(name="test") as w:
        with pytest.raises(sandbox.ChildCrashed):
            w.call(F.segfault, timeout=60)
        assert w.started == 1


def test_pool_cancel_never_kills_another_callers_task(monkeypatch):
    """A task of the cancelled caller that ends while ``cancel`` runs: the worker has moved on
    to another caller's task, which must not be killed."""
    pool = sandbox.WorkerPool(1, name="test")
    try:
        assert pool.submit(F.echo, 0).result(timeout=60) == ((0,), {})  # child started
        slot = pool._slots[0]
        real_kill = slot.kill

        def slow_kill(reason=None):
            time.sleep(1.0)  # the pool thread runs on meanwhile
            return real_kill(reason)

        monkeypatch.setattr(slot, "kill", slow_kill)
        mine = pool.submit(F.sleep, 0.3, tag="job-a")
        other = pool.submit(F.sleep, 2.0, tag="job-b")
        time.sleep(0.1)
        pool.cancel("job-a")
        try:
            mine.result(timeout=30)
        except sandbox.TaskCancelled:
            pass
        assert other.result(timeout=30) == 2.0
    finally:
        pool.shutdown(kill=True)


def test_one_shot_cpu_limit_allows_every_core_for_the_whole_timeout():
    """OCR in a one-shot child runs several threads: the processor-time limit must not stop
    it before its wall-clock timeout."""
    assert sandbox.run_isolated(F.cpu_limit, timeout=10) >= 10 * (os.cpu_count() or 1)


def test_container_memory_limit_is_read_from_the_cgroup(tmp_path, monkeypatch):
    v2 = tmp_path / "memory.max"
    v1 = tmp_path / "memory.limit_in_bytes"
    monkeypatch.setattr(sandbox, "CGROUP_MEMORY_FILES", (str(v2), str(v1)))
    assert sandbox.container_memory_mb() is None  # no cgroup files
    v2.write_text("max\n")
    assert sandbox.container_memory_mb() is None
    v2.write_text(f"{6 * 1024**3}\n")
    assert sandbox.container_memory_mb() == 6144
    v2.unlink()
    v1.write_text("9223372036854771712\n")  # cgroup v1 "no limit"
    assert sandbox.container_memory_mb() is None
    v1.write_text(f"{2 * 1024**3}\n")
    assert sandbox.container_memory_mb() == 2048


def test_reader_memory_limit_stays_below_the_container(monkeypatch):
    from app.config import Settings

    monkeypatch.setattr(sandbox, "container_memory_mb", lambda: 6144)
    assert Settings(READER_MEMORY_MB=6144).reader_memory_mb == 4608
    assert Settings(READER_MEMORY_MB=3000).reader_memory_mb == 3000
    assert Settings(READER_MEMORY_MB=0).reader_memory_mb == 0  # no limit, as set
    monkeypatch.setattr(sandbox, "container_memory_mb", lambda: None)
    assert Settings(READER_MEMORY_MB=6144).reader_memory_mb == 6144


# ------------------------------------------------------------- prestarted children


def _spare_ready(runner: sandbox.Prestarted, timeout: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        spare = runner._spare
        if spare is not None and spare[0].pid is not None:
            return True
        time.sleep(0.05)
    return False


def test_prestarted_runs_each_call_in_a_fresh_child_started_ahead_with_its_imports():
    runner = sandbox.Prestarted(name="test", initializer=sandbox.import_modules, initargs=("json.tool",))
    try:
        first = runner.run(F.getpid, timeout=60)
        assert first != os.getpid() and runner.used_spares == 0  # the first call starts its own child
        assert _gone(first)
        assert _spare_ready(runner)
        spare_pid = runner._spare[0].pid
        assert runner.run(F.imported, "json.tool", timeout=60) is True  # imported before the call
        assert runner.used_spares == 1 and _gone(spare_pid)  # one call, then gone
        assert _spare_ready(runner)
        with pytest.raises(ValueError, match="odd"):  # the function's own errors come back
            runner.run(F.fail, "odd", timeout=60)
        assert _spare_ready(runner)
        with pytest.raises(sandbox.ChildCrashed):
            runner.run(F.segfault, timeout=60)
        assert _spare_ready(runner)
        assert runner.run(F.echo, 1, x=2, timeout=60) == ((1,), {"x": 2})
    finally:
        runner.close()


def test_prestarted_spare_with_other_limits_or_hooks_is_not_used(tmp_path, monkeypatch):
    runner = sandbox.Prestarted(name="test")
    try:
        runner.run(F.getpid, timeout=60)
        assert _spare_ready(runner)
        old = runner._spare[0].pid
        runner.run(F.getpid, timeout=30)  # other limits (the CPU budget follows the timeout)
        assert runner.used_spares == 0 and _gone(old)
        assert _spare_ready(runner)
        marks = tmp_path / "marks.txt"
        monkeypatch.setattr(sandbox, "CHILD_HOOKS", [(F.mark_child, (str(marks),))])
        pid = runner.run(F.getpid, timeout=30)  # a test hook added since the spare started
        assert runner.used_spares == 0 and marks.read_text().split() == [str(pid)]
        assert _spare_ready(runner)
        pid = runner.run(F.getpid, timeout=30)
        assert runner.used_spares == 1 and str(pid) in marks.read_text().split()
    finally:
        runner.close()
        if runner._prestart is not None:  # no spare carrying the hook outlives tmp_path
            runner._prestart.join(30)
        runner.close()
        assert runner._spare is None


def test_prestarted_close_stops_the_spare():
    runner = sandbox.Prestarted(name="test")
    runner.run(F.getpid, timeout=60)
    assert _spare_ready(runner)
    pid = runner._spare[0].pid
    runner.close()
    assert runner._spare is None and _gone(pid)


def _children(name: str) -> list:
    import multiprocessing as mp

    return [p for p in mp.active_children() if p.name == f"{name}-child" and p.is_alive()]


def test_prestarted_close_right_after_a_call_leaves_no_spare_starting_behind():
    for _ in range(2):
        runner = sandbox.Prestarted(name="closing")
        runner.run(F.getpid, timeout=60)
        runner.close()  # the refill thread is (usually) still starting the spare
        thread = runner._prestart
        if thread is not None:
            thread.join(15)
            assert not thread.is_alive()
        assert runner._spare is None
        deadline = time.monotonic() + 5
        while _children("closing") and time.monotonic() < deadline:
            time.sleep(0.05)
        assert _children("closing") == []
        runner.run(F.getpid, timeout=60)  # a closed runner still runs calls, without a spare
        assert runner._prestart is thread and runner._spare is None
    runner.reopen()  # an app started again in the same process keeps spares again
    try:
        runner.run(F.getpid, timeout=60)
        assert _spare_ready(runner)
    finally:
        runner.close()
        if runner._prestart is not None:
            runner._prestart.join(15)
