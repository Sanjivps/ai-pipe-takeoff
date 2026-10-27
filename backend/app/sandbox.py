"""Child processes for work on untrusted files (uploaded drawings).

PDFium (C++), qpdf and the OCR stack parse whatever a user uploads. A crafted or damaged
file can crash such a library (segfault), hang it or make it allocate without bound; run
inside the API process, any of these takes the whole server and every other user's job
down. This module runs that work in spawned child processes with limits, so a crash, a
hang or a runaway allocation fails only the page or the document being read, with a
reason the estimator can read (:attr:`SandboxError.reason`):

* :func:`run_isolated` -- one call in a fresh, short-lived child (upload checks).
* :class:`Prestarted` -- the same one-call children, each started ahead of its call with the
  modules it needs already imported (the marked-up PDF export: about 1.5 s saved per export).
* :class:`Worker` -- one long-lived child running calls one at a time (a document's page
  extraction). A call that crashes, times out or runs out of memory kills the child and
  raises; the next call starts a fresh child.
* :func:`run_program` -- an external program (the DWG converter) with the same limits,
  watched by the parent like a worker call.
* :class:`WorkerPool` -- several workers fed from one queue (page reading / OCR, shared by
  concurrent jobs); ``submit`` returns a ``concurrent.futures.Future``. A failure is pinned
  to the one task that caused it; the other workers carry on.

Only plain data crosses the process boundary (pickled arguments and results).

Limits (:class:`Limits`), applied in the child before it runs anything:

* memory: the parent watches the child's resident memory and kills it past
  ``memory_mb`` (:class:`ChildOutOfMemory`); on Linux ``RLIMIT_AS`` also caps its address
  space at ``address_space_mb``, so a single absurd allocation fails at once
  (``MemoryError`` or a C++ ``bad_alloc``). The address-space cap must stay well above the
  resident budget: onnxruntime and the thread pools reserve far more address space than
  they touch (an OCR worker with 1.5 GB resident maps about 4 GB);
* CPU seconds (``RLIMIT_CPU``; one-shot children only, a long-lived worker relies on the
  per-call wall-clock timeout);
* no core dumps, a cap on the size of any file written;
* on Linux the child volunteers as the first victim of the kernel's OOM killer
  (``oom_score_adj``), so a container that runs out of memory loses a reader, not the API.

Stopping a job: a job thread runs inside :func:`stop_scope` with a :class:`StopToken`.
Waits on children check it (and so does the job's progress callback), so a cancelled job,
or one past its deadline, stops within a fraction of a second and the child it waits on is
killed. :class:`Stopped` derives from ``BaseException`` so that the pipeline's
``except Exception`` guards (one bad sheet must not fail the set) do not swallow it.

Children are started with ``spawn`` (no copy of the server's threads, locks or open
database connections) and exit on their own when the server process goes away.
"""
from __future__ import annotations

import contextlib
import dataclasses
import contextvars
import logging
import math
import os
import pickle
import queue
import signal
import subprocess
import sys
import threading
import time
import traceback
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Optional

log = logging.getLogger(__name__)

#: Seconds between the parent's checks of a running child (reply, death, memory, stop).
POLL_S = 0.2
#: Seconds between a child's checks that the process that started it is still alive.
PARENT_CHECK_S = 2.0
#: Seconds between resident-memory samples of a busy child.
RSS_CHECK_S = 0.25
#: Test hook: ``[(callable, args), ...]`` run in every child started from now on, after
#: its limits (callables must be importable by reference). Never set in production.
CHILD_HOOKS: list[tuple[Callable[..., Any], tuple]] = []

IS_LINUX = sys.platform.startswith("linux")


# ============================================================================ errors


class SandboxError(RuntimeError):
    """Work in a child failed. ``reason`` is a short phrase for a sentence shown to the
    estimator ("the reader crashed"); ``str()`` is a complete sentence."""

    reason = "the reader stopped unexpectedly"
    #: The child was killed from outside (the kernel's OOM killer when the container ran out
    #: of memory), maybe for another process's memory: the call is worth running once more.
    transient = False

    def __init__(self, reason: Optional[str] = None, detail: str = "") -> None:
        if reason:
            self.reason = reason
        self.detail = detail  # technical (exit status / signal), for the log only
        super().__init__(f"The file could not be read: {self.reason}.")


class ChildCrashed(SandboxError):
    reason = "the reader crashed"


class ChildTimedOut(SandboxError):
    reason = "it took too long"


class ChildOutOfMemory(SandboxError):
    reason = "it needed too much memory"


class PoolStopped(SandboxError):
    """The worker was stopped from outside (server shutdown, pool closed)."""

    reason = "the server stopped the reader"


class TaskCancelled(SandboxError):
    """The task's owner (a cancelled job) gave it up."""

    reason = "the analysis was stopped"


class Stopped(BaseException):
    """The job was stopped (cancelled or past its deadline). ``str()`` is the sentence the
    job and its document show."""


class JobCancelled(Stopped):
    pass


class JobTimedOut(Stopped):
    pass


def duration_text(seconds: float) -> str:
    """'45 seconds', '5 minutes', '2 hours' (for messages)."""
    s = max(0.0, float(seconds))
    if s < 90:
        n, unit = max(1, round(s)), "second"
    elif s < 90 * 60:
        n, unit = round(s / 60), "minute"
    else:
        n, unit = round(s / 3600, 1), "hour"
        n = int(n) if float(n).is_integer() else n
    return f"{n} {unit}{'' if n == 1 else 's'}"


def timed_out(seconds: Optional[float], detail: str = "") -> ChildTimedOut:
    return ChildTimedOut(f"it took longer than {duration_text(seconds)}" if seconds else None, detail)


def out_of_memory(memory_mb: int, detail: str = "") -> ChildOutOfMemory:
    return ChildOutOfMemory(f"it needed more than {memory_mb:,} MB of memory" if memory_mb else None, detail)


# ============================================================================ limits


@dataclass(frozen=True)
class Limits:
    """Resource limits of a child process (0 = no limit)."""

    memory_mb: int = 0  # resident memory (watched by the parent)
    address_space_mb: int = 0  # RLIMIT_AS (Linux)
    cpu_seconds: int = 0
    file_mb: int = 4096


def _set_limit(resource: Any, which: int, value: int) -> None:
    try:
        _soft, hard = resource.getrlimit(which)
        if hard != resource.RLIM_INFINITY:
            value = min(value, hard)
        resource.setrlimit(which, (value, hard))
    except (ValueError, OSError):
        logging.getLogger(__name__).debug("could not set resource limit %s", which, exc_info=True)


def _apply_limits(limits: Limits) -> None:
    """Called in the child, before any untrusted input is touched."""
    try:
        import resource
    except ImportError:  # pragma: no cover - not POSIX
        return
    _set_limit(resource, resource.RLIMIT_CORE, 0)
    if limits.file_mb:
        _set_limit(resource, resource.RLIMIT_FSIZE, limits.file_mb * 1024 * 1024)
    if limits.cpu_seconds:
        _set_limit(resource, resource.RLIMIT_CPU, int(limits.cpu_seconds))
    if limits.address_space_mb and IS_LINUX:
        _set_limit(resource, resource.RLIMIT_AS, limits.address_space_mb * 1024 * 1024)
    if IS_LINUX:
        try:
            with open("/proc/self/oom_score_adj", "w") as fh:  # raising it needs no privilege
                fh.write("1000")
        except OSError:
            pass


#: cgroup v2, then v1: the memory limit of the container this process runs in.
CGROUP_MEMORY_FILES = ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes")


def container_memory_mb() -> Optional[int]:
    """The memory limit of this process's container (cgroup) in MB, or None (no limit / not
    in a container / not Linux)."""
    for path in CGROUP_MEMORY_FILES:
        try:
            with open(path) as fh:
                raw = fh.read().strip()
        except OSError:
            continue
        if not raw or raw == "max":
            return None
        try:
            value = int(raw)
        except ValueError:
            return None
        return value // 2**20 if 0 < value < 2**60 else None  # v1 reports "no limit" as ~2**63
    return None


def _rss_mb(pid: int) -> Optional[float]:
    """Resident memory of ``pid`` in MB, or None if unknown."""
    try:
        with open(f"/proc/{pid}/statm") as fh:
            return int(fh.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 2**20
    except (OSError, ValueError, IndexError):
        pass
    try:  # optional (not a dependency); cheaper than starting ps
        import psutil  # type: ignore[import-untyped]

        return float(psutil.Process(pid).memory_info().rss) / 2**20
    except ImportError:
        pass
    except Exception:  # noqa: BLE001 - gone / no access
        return None
    try:
        out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, timeout=5)
        return int(out.stdout.strip()) / 1024 if out.stdout.strip() else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


# ===================================================================== stop tokens


class StopToken:
    """Cancel flag + optional deadline of one job (see :func:`stop_scope`)."""

    def __init__(self, deadline_s: Optional[float] = None) -> None:
        self._event = threading.Event()
        self._message = ""
        self.limit_s = deadline_s
        self.deadline = time.monotonic() + deadline_s if deadline_s else None

    def set_deadline(self, limit_s: Optional[float]) -> None:
        """Start the clock: the job may run ``limit_s`` seconds from now (None/0 = no limit)."""
        self.limit_s = limit_s
        self.deadline = time.monotonic() + limit_s if limit_s else None

    def cancel(self, message: str) -> None:
        self._message = message
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def stop_reason(self) -> Optional[Stopped]:
        if self._event.is_set():
            return JobCancelled(self._message)
        if self.deadline is not None and time.monotonic() > self.deadline:
            return JobTimedOut(
                f"The analysis took longer than the {duration_text(self.limit_s or 0)} limit and was stopped. "
                "Split the set into smaller PDFs and upload them separately.")
        return None

    def check(self) -> None:
        exc = self.stop_reason()
        if exc is not None:
            raise exc


_TOKEN: contextvars.ContextVar[Optional[StopToken]] = contextvars.ContextVar("sandbox_stop_token", default=None)


@contextlib.contextmanager
def stop_scope(token: Optional[StopToken]) -> Iterator[Optional[StopToken]]:
    """Make ``token`` the current thread's stop token (checked by :func:`check_stop`)."""
    reset = _TOKEN.set(token)
    try:
        yield token
    finally:
        _TOKEN.reset(reset)


def current_token() -> Optional[StopToken]:
    return _TOKEN.get()


def check_stop() -> None:
    """Raise :class:`Stopped` if the current job was cancelled or is past its deadline."""
    token = _TOKEN.get()
    if token is not None:
        token.check()


# ===================================================================== child side


def _watch_parent(parent_pid: int, interval: float = PARENT_CHECK_S) -> threading.Thread:
    """Exit this child when its parent is gone (re-parented: ``os.getppid()`` changes),
    even while it is busy (an idle child also sees end-of-file on its pipe)."""

    def watch() -> None:
        while True:
            time.sleep(interval)
            if os.getppid() != parent_pid:
                os._exit(0)

    t = threading.Thread(target=watch, name="sandbox-parent-watch", daemon=True)
    t.start()
    return t


def _portable(exc: BaseException) -> BaseException:
    """``exc`` if it survives pickling, else a RuntimeError with its text."""
    try:
        pickle.loads(pickle.dumps(exc))
        return exc
    except Exception:  # noqa: BLE001
        return RuntimeError(f"{type(exc).__name__}: {exc}")


def _child_main(conn: Any, limits: Limits, parent_pid: int, initializer: Optional[Callable[..., Any]],
                initargs: tuple, hooks: list[tuple[Callable[..., Any], tuple]]) -> None:
    _apply_limits(limits)
    logging.basicConfig(level=logging.WARNING)
    _watch_parent(parent_pid)
    for fn, args in hooks:
        fn(*args)
    if initializer is not None:
        initializer(*initargs)
    while True:
        try:
            msg = conn.recv()
        except (EOFError, OSError):
            return
        if msg is None:
            return
        fn, args, kwargs = msg
        try:
            reply: tuple = ("ok", fn(*args, **kwargs), "")
        except MemoryError:
            reply = ("oom", None, "")
        except BaseException as exc:  # noqa: BLE001 - everything goes back to the caller
            reply = ("err", _portable(exc), traceback.format_exc())
        del msg, fn, args, kwargs
        try:
            conn.send(reply)
        except MemoryError:
            conn.send(("oom", None, ""))
        except Exception as exc:  # noqa: BLE001 - e.g. an unpicklable result
            conn.send(("err", RuntimeError(f"the result could not be sent back: {exc}"), traceback.format_exc()))
        del reply


# ===================================================================== parent side


_MAIN_LOCK = threading.Lock()


class main_module_hidden:
    """While child processes are spawned, hide the parent's ``__main__`` from them.

    A spawned child normally re-imports the parent's main script (as ``__mp_main__``); a
    script without the ``if __name__ == "__main__"`` guard would then run again in every
    child. The children only need this package, so they start as if the parent had no
    main script.
    """

    def __enter__(self) -> None:
        _MAIN_LOCK.acquire()
        self.main = sys.modules.get("__main__")
        self.saved: dict[str, Any] = {}
        if self.main is not None:
            for attr in ("__spec__", "__file__"):
                if attr in vars(self.main):
                    self.saved[attr] = vars(self.main)[attr]
            if "__spec__" in self.saved:
                self.main.__spec__ = None
            if "__file__" in self.saved:
                del self.main.__file__

    def __exit__(self, *exc: Any) -> None:
        try:
            for attr, value in self.saved.items():
                setattr(self.main, attr, value)
        finally:
            _MAIN_LOCK.release()


def _exit_detail(exitcode: Optional[int]) -> str:
    if exitcode is None:
        return "exit status unknown"
    if exitcode < 0:
        try:
            return f"killed by {signal.Signals(-exitcode).name}"
        except ValueError:
            return f"killed by signal {-exitcode}"
    return f"exit status {exitcode}"


class Worker:
    """One child process that runs calls one at a time (see the module docstring).

    ``call`` is serialised (one caller at a time); ``kill`` may be called from any thread
    and makes the running call raise ``reason`` (default :class:`PoolStopped`).
    """

    def __init__(self, limits: Limits = Limits(), *, initializer: Optional[Callable[..., Any]] = None,
                 initargs: tuple = (), name: str = "reader") -> None:
        self.limits, self.initializer, self.initargs, self.name = limits, initializer, initargs, name
        self._call_lock = threading.Lock()
        self._proc: Any = None
        self._conn: Any = None
        self._kill_reason: Optional[SandboxError] = None
        self._killed_by_us = False
        self.started = 0  # children started so far (tests, diagnostics)

    # ------------------------------------------------------------------ lifecycle
    @property
    def pid(self) -> Optional[int]:
        p = self._proc
        return p.pid if p is not None else None

    def start(self) -> None:
        """Start the child now (its initializer runs at once) instead of at the first call."""
        with self._call_lock:
            if self._proc is None:
                self._start()

    def _start(self) -> None:
        import multiprocessing as mp

        ctx = mp.get_context("spawn")
        parent_conn, child_conn = ctx.Pipe(duplex=True)
        proc = ctx.Process(target=_child_main, name=f"{self.name}-child", daemon=True,
                           args=(child_conn, self.limits, os.getpid(), self.initializer, self.initargs,
                                 list(CHILD_HOOKS)))
        with main_module_hidden():
            proc.start()
        child_conn.close()
        self._proc, self._conn = proc, parent_conn
        self._kill_reason, self._killed_by_us = None, False
        self.started += 1

    def _reap(self) -> Optional[int]:
        """Forget the current child (after it died or was killed); returns its exit code."""
        proc, conn = self._proc, self._conn
        self._proc = self._conn = None
        if conn is not None:
            with contextlib.suppress(Exception):
                conn.close()
        if proc is None:
            return None
        if proc.is_alive():
            with contextlib.suppress(Exception):
                proc.kill()
        proc.join(5)
        code = proc.exitcode
        with contextlib.suppress(Exception):
            proc.close()
        return code

    def kill(self, reason: Optional[SandboxError] = None) -> bool:
        """Kill the child now (thread-safe). A running call raises ``reason``. True if a
        child was running."""
        proc = self._proc
        if proc is None:
            return False
        self._kill_reason = reason or PoolStopped()
        self._killed_by_us = True
        try:
            if proc.is_alive():
                proc.kill()
                return True
        except Exception:  # noqa: BLE001 - already gone / closed
            pass
        return False

    def close(self, timeout: float = 2.0) -> None:
        """Ask the child to exit (kill it if it does not), safe to call twice."""
        proc, conn = self._proc, self._conn
        if proc is None:
            return
        with contextlib.suppress(Exception):
            conn.send(None)
        with contextlib.suppress(Exception):
            proc.join(timeout)
        self._killed_by_us = True
        self._reap()

    def __enter__(self) -> "Worker":
        return self

    def __exit__(self, *exc: Any) -> None:
        if exc and exc[0] is not None:
            self.kill()  # an error / stop in the caller: don't wait for a busy child
        self.close()

    # ---------------------------------------------------------------------- calls
    def call(self, fn: Callable[..., Any], *args: Any, timeout: Optional[float] = None,
             watch_stop: bool = True, **kwargs: Any) -> Any:
        """Run ``fn(*args, **kwargs)`` in the child and return its result.

        Raises the function's own exception (re-raised here), or :class:`ChildCrashed`,
        :class:`ChildTimedOut` (after ``timeout`` seconds), :class:`ChildOutOfMemory`,
        :class:`PoolStopped` / the ``kill`` reason; with ``watch_stop`` also
        :class:`Stopped` when the calling thread's job is stopped (the child is killed).
        A child killed from outside (:attr:`SandboxError.transient`: the kernel's OOM killer)
        runs the call once more in a fresh child before the error is raised.
        """
        with self._call_lock:
            try:
                return self._call(fn, args, kwargs, timeout, watch_stop)
            except SandboxError as exc:
                if not exc.transient:
                    raise
                log.warning("%s child process was killed from outside (%s); running the call once more",
                            self.name, exc.detail)
            return self._call(fn, args, kwargs, timeout, watch_stop)

    def _call(self, fn: Callable[..., Any], args: tuple, kwargs: dict, timeout: Optional[float],
              watch_stop: bool) -> Any:
        if watch_stop:
            check_stop()
        for attempt in (1, 2):
            # a child we killed (kill() between calls) may not be dead yet: never reuse it
            if self._proc is None or self._killed_by_us or not self._proc.is_alive():
                if self._proc is not None:
                    self._reap()
                self._start()
            try:
                self._conn.send((fn, args, kwargs))
                break
            except (BrokenPipeError, ConnectionResetError, EOFError, OSError):
                self._reap()  # died while idle: start a fresh one once
                if attempt == 2:
                    raise ChildCrashed(detail="could not start the reader") from None
        return self._wait(timeout, watch_stop)

    def _wait(self, timeout: Optional[float], watch_stop: bool) -> Any:
        t0 = time.monotonic()
        deadline = t0 + timeout if timeout else None
        next_rss = t0 + RSS_CHECK_S
        watch_rss = bool(self.limits.memory_mb)
        token = current_token() if watch_stop else None
        proc, conn = self._proc, self._conn
        while True:
            try:
                ready = conn.poll(POLL_S)
            except (EOFError, OSError):
                ready = False
            if ready:
                try:
                    status, value, tb = conn.recv()
                except (EOFError, OSError, pickle.UnpicklingError):
                    raise self._died() from None
                if status == "ok":
                    return value
                if status == "oom":
                    self._reap()  # the heap may be in a bad state: start fresh next time
                    raise out_of_memory(self.limits.memory_mb or self.limits.address_space_mb,
                                        "MemoryError in the child")
                if tb and isinstance(value, BaseException):
                    with contextlib.suppress(Exception):
                        value.add_note(f"In the {self.name} child process:\n{tb}")
                raise value
            if not proc.is_alive():
                # the reply may have arrived just before it exited
                with contextlib.suppress(Exception):
                    if conn.poll(0):
                        continue
                raise self._died()
            if token is not None:
                stop = token.stop_reason()
                if stop is not None:
                    self.kill(TaskCancelled())
                    self._reap()
                    raise stop
            now = time.monotonic()
            if deadline is not None and now > deadline:
                self.kill(timed_out(timeout))
                self._reap()
                raise timed_out(timeout, f"no reply after {timeout:.0f} s")
            if watch_rss and now >= next_rss:
                next_rss = now + RSS_CHECK_S
                rss = _rss_mb(proc.pid)
                if rss is not None and rss > self.limits.memory_mb:
                    self.kill(out_of_memory(self.limits.memory_mb))
                    self._reap()
                    raise out_of_memory(self.limits.memory_mb, f"resident memory {rss:.0f} MB")

    def _died(self) -> SandboxError:
        reason, by_us = self._kill_reason, self._killed_by_us
        code = self._reap()
        detail = _exit_detail(code)
        if by_us and reason is not None:
            reason.detail = reason.detail or detail
            return reason
        if code is not None and code < 0:
            sig = -code
            if sig == getattr(signal, "SIGXCPU", None):  # the CPU-time limit (one-shot children)
                return timed_out(self.limits.cpu_seconds, f"{detail} (processor time limit)")
            if sig == signal.SIGKILL:  # not sent by us: the kernel's OOM killer (container memory limit)
                exc = ChildOutOfMemory("the server ran out of memory", detail)
                exc.transient = True
                return exc
        log.warning("%s child process died (%s)", self.name, detail)
        return ChildCrashed(detail=detail)


def run_isolated(fn: Callable[..., Any], *args: Any, timeout: float, limits: Limits = Limits(),
                 name: str = "reader", **kwargs: Any) -> Any:
    """``fn(*args, **kwargs)`` in a fresh child process that is gone when this returns.

    ``limits.cpu_seconds`` defaults to the timeout (rounded up) times the CPUs (processor time
    of all threads counts: OCR runs several). Raises like :meth:`Worker.call`.
    """
    worker = Worker(_one_call_limits(limits, timeout), name=name)
    try:
        return worker.call(fn, *args, timeout=timeout, **kwargs)
    finally:
        worker.kill()
        worker.close(timeout=0.5)


def _one_call_limits(limits: Limits, timeout: float) -> Limits:
    if limits.cpu_seconds:
        return limits
    return dataclasses.replace(limits, cpu_seconds=max(1, math.ceil(timeout)) * max(1, os.cpu_count() or 1))


def import_modules(*names: str) -> None:
    """Initializer for :class:`Prestarted`: import ``names`` in the child ahead of its call."""
    import importlib

    for name in names:
        importlib.import_module(name)


class Prestarted:
    """:func:`run_isolated` with the child started ahead of the call.

    Each call still gets a fresh child that is gone when it returns (same limits, same
    errors), but the child was started, with ``initializer`` run (heavy imports), right after
    the previous call: the next call skips that wait. The first call starts its own child; a
    spare that was started with other limits or test hooks (:data:`CHILD_HOOKS`) is replaced.
    One spare at a time: calls that overlap start their own child. The spare is an idle
    process with the modules imported (about 150 MB for the PDF export).
    """

    def __init__(self, *, name: str = "reader", initializer: Optional[Callable[..., Any]] = None,
                 initargs: tuple = ()) -> None:
        self.name, self.initializer, self.initargs = name, initializer, initargs
        self._lock = threading.Lock()
        self._spare: Optional[tuple[Worker, Limits, list]] = None
        self._closed = False  # set by close(): no new spares after that
        self._prestart: Optional[threading.Thread] = None  # the latest refill thread (tests)
        self.used_spares = 0  # calls that ran in a spare (tests, diagnostics)

    def _new(self, limits: Limits) -> Worker:
        return Worker(limits, initializer=self.initializer, initargs=self.initargs, name=self.name)

    def _take(self, limits: Limits) -> Optional[Worker]:
        with self._lock:
            spare, self._spare = self._spare, None
        if spare is None:
            return None
        worker, spare_limits, hooks = spare
        if spare_limits == limits and hooks == list(CHILD_HOOKS) and worker.pid is not None:
            return worker
        worker.close(timeout=0.5)
        return None

    def _refill(self, limits: Limits) -> None:
        def start() -> None:
            with self._lock:
                if self._closed:
                    return
            worker = self._new(limits)
            hooks = list(CHILD_HOOKS)
            try:
                worker.start()
            except Exception:  # noqa: BLE001 - the next call starts its own child
                log.warning("%s: could not start a spare child process", self.name, exc_info=True)
                worker.kill()
                return
            with self._lock:
                if self._closed:  # close() ran while the child was starting: do not keep it
                    old = (worker, limits, hooks)
                else:
                    old, self._spare = self._spare, (worker, limits, hooks)
            if old is not None:
                old[0].close(timeout=0.5)

        with self._lock:
            if self._closed:
                return
            thread = threading.Thread(target=start, name=f"{self.name}-prestart", daemon=True)
            self._prestart = thread
        thread.start()

    def run(self, fn: Callable[..., Any], *args: Any, timeout: float, limits: Limits = Limits(),
            **kwargs: Any) -> Any:
        """``fn(*args, **kwargs)`` in a fresh child (the spare when there is one); raises like
        :func:`run_isolated`."""
        limits = _one_call_limits(limits, timeout)
        worker = self._take(limits)
        if worker is None:
            worker = self._new(limits)
        else:
            self.used_spares += 1
        try:
            return worker.call(fn, *args, timeout=timeout, **kwargs)
        finally:
            worker.kill()
            worker.close(timeout=0.5)
            self._refill(limits)

    def reopen(self) -> None:
        """Keep spares again after :meth:`close` (an app started again in the same process)."""
        with self._lock:
            self._closed = False

    def close(self) -> None:
        """Stop the spare and start no more (a spare exits by itself when the server process
        goes away). A spare still starting is stopped as soon as it is up. Safe to call twice."""
        with self._lock:
            self._closed = True
            spare, self._spare = self._spare, None
        if spare is not None:
            spare[0].close(timeout=0.5)


# ================================================================ external programs

#: Applies the limits (argv[1], JSON) in a tiny launcher, then replaces itself with the
#: program (argv[2:]). A launcher instead of ``preexec_fn``, which is unsafe in a process
#: with threads (the server's job threads).
_LAUNCHER = r"""
import json, os, sys
lim = json.loads(sys.argv[1])
try:
    import resource
    def cap(which, value):
        try:
            soft, hard = resource.getrlimit(which)
            if hard != resource.RLIM_INFINITY:
                value = min(value, hard)
            resource.setrlimit(which, (value, hard))
        except (ValueError, OSError):
            pass
    cap(resource.RLIMIT_CORE, 0)
    if lim["file_mb"]:
        cap(resource.RLIMIT_FSIZE, lim["file_mb"] * 1048576)
    if lim["cpu_seconds"]:
        cap(resource.RLIMIT_CPU, lim["cpu_seconds"])
    if lim["address_space_mb"] and sys.platform.startswith("linux"):
        cap(resource.RLIMIT_AS, lim["address_space_mb"] * 1048576)
except ImportError:
    pass
if sys.platform.startswith("linux"):
    try:
        with open("/proc/self/oom_score_adj", "w") as fh:
            fh.write("1000")
    except OSError:
        pass
    try:  # killed with the server (PR_SET_PDEATHSIG survives the exec below)
        import ctypes
        ctypes.CDLL(None).prctl(1, 9)
    except Exception:
        pass
    if os.getppid() != lim["parent"]:
        sys.exit(70)
os.execv(sys.argv[2], sys.argv[2:])
"""

#: Bytes of the program's stderr kept for the log.
STDERR_TAIL = 4096


@dataclass
class ProgramResult:
    returncode: int
    stderr: str  # the last STDERR_TAIL bytes, decoded


def run_program(cmd: list[str], *, timeout: float, limits: Limits = Limits(), env: Optional[dict[str, str]] = None,
                cwd: Optional[str] = None, name: str = "converter") -> ProgramResult:
    """Run an external program on an untrusted file with the readers' limits.

    The program (``cmd[0]``, an executable path) starts in its own process group with the
    :class:`Limits` applied before it runs (no core dumps, file size, CPU seconds -- the
    timeout times the CPUs when not given --, on Linux ``RLIMIT_AS``, the OOM-killer
    preference and death with the server process). The parent watches it like a :class:`Worker` call: past ``timeout`` seconds
    (:class:`ChildTimedOut`), above ``limits.memory_mb`` resident (:class:`ChildOutOfMemory`)
    or when the current job is stopped (:class:`Stopped`) the whole group is killed. A
    program that exits, with any status, returns a :class:`ProgramResult`; one killed by a
    signal it did not get from here raises :class:`ChildCrashed` (or :class:`ChildOutOfMemory`
    for the kernel's SIGKILL, as for readers).
    """
    import json
    import tempfile

    limits = _one_call_limits(limits, timeout)
    spec = json.dumps({"file_mb": limits.file_mb, "cpu_seconds": limits.cpu_seconds,
                       "address_space_mb": limits.address_space_mb, "parent": os.getpid()})
    launcher = [sys.executable, "-I", "-S", "-c", _LAUNCHER, spec]
    token = current_token()
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(launcher + list(cmd), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err,
                                env=env, cwd=cwd, start_new_session=True, close_fds=True)

        def kill() -> None:
            with contextlib.suppress(OSError):
                os.killpg(proc.pid, signal.SIGKILL)
            with contextlib.suppress(OSError):
                proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=5)

        def tail() -> str:
            err.seek(0, os.SEEK_END)
            err.seek(max(0, err.tell() - STDERR_TAIL))
            return err.read().decode("utf-8", "replace")

        t0 = time.monotonic()
        next_rss = t0 + RSS_CHECK_S
        try:
            while True:
                try:
                    code = proc.wait(timeout=POLL_S)
                    break
                except subprocess.TimeoutExpired:
                    pass
                if token is not None:
                    stop = token.stop_reason()
                    if stop is not None:
                        kill()
                        raise stop
                now = time.monotonic()
                if now - t0 > timeout:
                    kill()
                    raise timed_out(timeout, f"{name}: no result after {timeout:.0f} s")
                if limits.memory_mb and now >= next_rss:
                    next_rss = now + RSS_CHECK_S
                    rss = _rss_mb(proc.pid)
                    if rss is not None and rss > limits.memory_mb:
                        kill()
                        raise out_of_memory(limits.memory_mb, f"{name}: resident memory {rss:.0f} MB")
        except BaseException:
            if proc.poll() is None:
                kill()
            raise
        with contextlib.suppress(OSError):  # helpers the program left behind
            os.killpg(proc.pid, signal.SIGKILL)
        if code < 0:
            detail = f"{name}: {_exit_detail(code)}; {tail().strip()[-300:]}"
            if -code == getattr(signal, "SIGXCPU", None):
                raise timed_out(limits.cpu_seconds, f"{detail} (processor time limit)")
            if -code == signal.SIGKILL:
                exc = ChildOutOfMemory("the server ran out of memory", detail)
                exc.transient = True
                raise exc
            log.warning("%s died (%s)", name, detail)
            raise ChildCrashed(detail=detail)
        return ProgramResult(code, tail())


# ======================================================================= the pool


@dataclass
class _Task:
    fn: Callable[..., Any]
    args: tuple
    kwargs: dict
    timeout: Optional[float]
    tag: Any
    future: Future


class WorkerPool:
    """``workers`` :class:`Worker` children fed from one queue (see the module docstring).

    ``submit(fn, *args, timeout=, tag=)`` returns a Future that fails with the task's own
    exception or a :class:`SandboxError` (crash / timeout / memory of *that* task only).
    ``cancel(tag)`` drops a caller's queued tasks and kills the workers running its tasks;
    ``shutdown(kill=True)`` stops everything (the futures fail with :class:`PoolStopped`).
    """

    def __init__(self, workers: int, limits: Limits = Limits(), *, initializer: Optional[Callable[..., Any]] = None,
                 initargs: tuple = (), name: str = "reader") -> None:
        self.workers = max(1, int(workers))
        self._queue: "queue.Queue[Optional[_Task]]" = queue.Queue()
        self._slots = [Worker(limits, initializer=initializer, initargs=initargs, name=name)
                       for _ in range(self.workers)]
        self._running: dict[int, _Task] = {}
        self._lock = threading.Lock()
        self._closed = False
        self._threads = [threading.Thread(target=self._serve, args=(i,), name=f"{name}-pool-{i}", daemon=True)
                         for i in range(self.workers)]
        for t in self._threads:
            t.start()

    def submit(self, fn: Callable[..., Any], *args: Any, timeout: Optional[float] = None, tag: Any = None,
               **kwargs: Any) -> Future:
        if self._closed:
            raise PoolStopped()
        fut: Future = Future()
        self._queue.put(_Task(fn, args, kwargs, timeout, tag, fut))
        return fut

    def _serve(self, i: int) -> None:
        worker = self._slots[i]
        while True:
            task = self._queue.get()
            if task is None:
                break
            if not task.future.set_running_or_notify_cancel():
                continue
            with self._lock:
                self._running[i] = task
            try:
                result = worker.call(task.fn, *task.args, timeout=task.timeout, watch_stop=False, **task.kwargs)
            except BaseException as exc:  # noqa: BLE001 - delivered to the submitter
                task.future.set_exception(exc)
            else:
                task.future.set_result(result)
            finally:
                with self._lock:
                    self._running.pop(i, None)
                del task
        worker.close()

    def cancel(self, tag: Any) -> int:
        """Drop the queued tasks of ``tag`` and kill the workers running its tasks (they
        restart for the next task). Returns how many running tasks were stopped."""
        if tag is None:
            return 0
        kept: list[Optional[_Task]] = []
        while True:
            try:
                t = self._queue.get_nowait()
            except queue.Empty:
                break
            if t is not None and t.tag == tag:
                t.future.cancel()
            else:
                kept.append(t)
        for t in kept:
            self._queue.put(t)
        n = 0
        with self._lock:  # held while killing: the worker cannot move on to another caller's task
            for i, t in list(self._running.items()):
                if t.tag == tag and self._slots[i].kill(TaskCancelled()):
                    n += 1
        return n

    def pids(self) -> list[int]:
        return [p for p in (w.pid for w in self._slots) if p is not None]

    def shutdown(self, wait: bool = True, cancel_futures: bool = False, kill: bool = False,
                 timeout: Optional[float] = None) -> int:
        """Stop the pool. ``cancel_futures`` drops queued tasks; ``kill`` also kills the
        children now (running tasks fail with :class:`PoolStopped`); ``wait`` waits (up to
        ``timeout`` seconds) for the children to exit. Returns how many child processes
        were alive when it was called."""
        self._closed = True
        alive = len(self.pids())
        if cancel_futures or kill:
            while True:
                try:
                    t = self._queue.get_nowait()
                except queue.Empty:
                    break
                if t is not None:
                    t.future.cancel()
        if kill:
            for w in self._slots:
                w.kill(PoolStopped())
        for _ in self._threads:
            self._queue.put(None)
        if wait:
            deadline = None if timeout is None else time.monotonic() + timeout
            for t in self._threads:
                t.join(None if deadline is None else max(0.0, deadline - time.monotonic()))
        return alive


__all__ = [
    "Limits", "Worker", "WorkerPool", "run_isolated", "run_program", "ProgramResult", "Prestarted", "import_modules",
    "SandboxError", "ChildCrashed", "ChildTimedOut", "ChildOutOfMemory", "PoolStopped", "TaskCancelled", "Stopped",
    "JobCancelled", "JobTimedOut", "StopToken", "stop_scope", "check_stop", "current_token", "duration_text",
    "main_module_hidden", "container_memory_mb",
]
