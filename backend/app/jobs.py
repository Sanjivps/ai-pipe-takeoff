"""In-process background jobs.

Long-running work (document analysis, sheet re-analysis) runs on a small
``ThreadPoolExecutor``. Each job has a row in ``jobs`` that the UI polls; the worker
function receives a ``progress(fraction, message)`` callback that writes to that row
(throttled, monotonic, never raises into the caller).

Crash safety:
* an exception in the worker marks the job ``error`` and puts the affected document /
  sheets into an ``error`` state with a readable message;
* uploaded files are read in child processes (``app.sandbox``), so a file that crashes or
  hangs a reader fails its sheet or its job, not this process;
* each job has a :class:`~app.sandbox.StopToken`: :func:`cancel` stops it (an estimator
  stopped it: the child processes it waits on are killed) and ``JOB_TIMEOUT_MIN`` bounds
  its run time. The job sees the stop at its next progress report or wait on a child;
* on startup ``recover_interrupted_jobs()`` marks jobs left ``queued``/``running`` by a
  previous process as failed (:data:`INTERRUPTED_MESSAGE`).

Every worker thread uses its own SQLAlchemy session (``db.session_scope``).
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import wait as wait_futures
from typing import Literal, Optional

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import db, sandbox, schemas
from app.config import get_settings
from app.models import Document, Job, Sheet, utcnow

log = logging.getLogger(__name__)

ProgressFn = Callable[[float, Optional[str]], None]
JobFn = Callable[[ProgressFn], None]
JobKind = Literal["analyze_document", "reanalyze_sheet"]

INTERRUPTED_MESSAGE = "The server restarted before the analysis finished."
ACTIVE_STATUSES = ("queued", "running")
_PROGRESS_MIN_INTERVAL_S = 0.25


def create_job(
    session: Session,
    kind: JobKind,
    project_id: str,
    *,
    document_id: str | None = None,
    sheet_id: str | None = None,
    params: dict | None = None,
    message: str | None = "Queued",
) -> Job:
    """Add a queued job row (caller commits, then calls ``submit``)."""
    job = Job(
        kind=kind,
        project_id=project_id,
        document_id=document_id,
        sheet_id=sheet_id,
        params=params or {},
        status="queued",
        progress=0.0,
        message=message,
    )
    session.add(job)
    session.flush()
    return job


class _ProgressWriter:
    """Throttled, monotonic job-progress writer. Raises :class:`~app.sandbox.Stopped`
    when the job was cancelled or is past its deadline (``token``)."""

    def __init__(self, job_id: str, token: Optional[sandbox.StopToken] = None) -> None:
        self.job_id = job_id
        self.token = token
        self._lock = threading.Lock()
        self._last_write = 0.0
        self._fraction = 0.0
        self._message: str | None = None
        self._dirty = False

    def __call__(self, fraction: float, message: str | None = None) -> None:
        if self.token is not None:
            self.token.check()
        try:
            f = float(fraction)
        except (TypeError, ValueError):
            f = self._fraction
        if f != f:  # NaN
            f = self._fraction
        with self._lock:
            self._fraction = max(self._fraction, min(1.0, max(0.0, f)))
            if message:
                self._message = str(message)[:500]
            self._dirty = True
            now = time.monotonic()
            if now - self._last_write < _PROGRESS_MIN_INTERVAL_S:
                return
            self._last_write = now
            self._flush_locked()

    def flush(self) -> None:
        with self._lock:
            if self._dirty:
                self._flush_locked()

    def set_timings(self, timings: dict) -> None:
        """Keep the run's seconds per step and per sheet on the job (``params["timings"]``,
        read back as ``JobOut.timings``)."""
        try:
            with db.session_scope() as s:
                job = s.get(Job, self.job_id)
                if job is not None:
                    job.params = {**(job.params or {}), "timings": timings}
        except Exception:  # diagnostics must never break the job itself
            log.warning("Could not write timings for job %s", self.job_id, exc_info=True)

    def _flush_locked(self) -> None:
        values: dict = {"progress": self._fraction}
        if self._message is not None:
            values["message"] = self._message
        try:
            with db.session_scope() as s:
                s.execute(update(Job).where(Job.id == self.job_id).values(**values))
            self._dirty = False
        except Exception:  # progress must never break the job itself
            log.warning("Could not write progress for job %s", self.job_id, exc_info=True)


def _fail_job(job_id: str, error: str, message: str = "Failed") -> None:
    """Mark a job failed and propagate the failure to its document / sheet. A job that has
    already ended (e.g. it finished just before a late Stop) is left as it is."""
    with db.session_scope() as s:
        job = s.get(Job, job_id)
        if job is None or job.status not in ACTIVE_STATUSES:
            return
        job.status = "error"
        job.error = error
        job.message = message
        job.finished_at = utcnow()
        _propagate_failure(s, job, error)


def _propagate_failure(s: Session, job: Job, error: str) -> None:
    if job.kind == "analyze_document" and job.document_id:
        doc = s.get(Document, job.document_id)
        if doc is not None:
            doc.status = "error"
            doc.error = error
        for sheet in s.scalars(
            select(Sheet).where(Sheet.document_id == job.document_id, Sheet.status.in_(("pending", "analyzing")))
        ):
            sheet.status = "error"
            sheet.warnings = [*(sheet.warnings or []), f"This sheet was not analyzed. {error}"]
    elif job.kind == "reanalyze_sheet" and job.sheet_id:
        sheet = s.get(Sheet, job.sheet_id)
        if sheet is not None and sheet.status in ("pending", "analyzing"):
            sheet.status = "error"
            sheet.warnings = [*(sheet.warnings or []), f"The re-analysis did not finish. {error} Re-analyze it from More actions to try again."]


#: Shown when a worker fails in a way that has no message meant for the estimator.
UNEXPECTED_MESSAGE = ("The analysis stopped because of an unexpected error. Try again, and if it keeps failing, "
                      "contact your administrator.")


def _describe(exc: BaseException) -> str:
    """A sentence the estimator can read (the technical details go to the server log)."""
    if isinstance(exc, (sandbox.Stopped, sandbox.SandboxError)) and str(exc).strip():
        return str(exc).strip()  # written for people (app.sandbox)
    if isinstance(exc, MemoryError):
        return ("The server ran out of memory while analyzing this file. Split the set into smaller PDFs and "
                "upload them separately.")
    text = str(exc).strip()
    # Our own failures (e.g. "No sheets could be read from this PDF") are written for people;
    # anything else (KeyError: 'x', ...) is not.
    if text and type(exc) in (RuntimeError, ValueError) and len(text) <= 300 and "\n" not in text:
        text = text[0].upper() + text[1:]
        return text if text.endswith((".", "!", "?")) else f"{text}."
    return UNEXPECTED_MESSAGE


def _seconds_between(a: object, b: object) -> float | None:
    """``b - a`` in seconds for the job log (never raises: naive/aware mixes give None)."""
    try:
        return round((b - a).total_seconds(), 2)  # type: ignore[operator]
    except Exception:
        return None


def _prepare_takeoff(project_id: object) -> None:
    """Rebuild the project's cached takeoff in the background once its analysis ended (the
    project list then shows the new figures without waiting for a build)."""
    try:
        from app.services import takeoff_cache

        if isinstance(project_id, str):
            takeoff_cache.schedule([project_id], delay=0.0)
    except Exception:  # noqa: BLE001 - only an optimisation
        log.debug("could not schedule the takeoff of project %s", project_id, exc_info=True)


#: Shown when a job is stopped without a name to credit.
CANCELLED_MESSAGE = schemas.CANCELLED_MESSAGE


class JobRunner:
    def __init__(self, workers: int) -> None:
        self._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="takeoff-job")
        self._futures: dict[str, Future[None]] = {}
        self._tokens: dict[str, sandbox.StopToken] = {}
        self._lock = threading.Lock()

    def submit(self, job_id: str, fn: JobFn) -> Future[None]:
        token = sandbox.StopToken()
        with self._lock:
            self._tokens[job_id] = token
        fut = self._executor.submit(self._run, job_id, fn, token)
        with self._lock:
            self._futures = {k: f for k, f in self._futures.items() if not f.done()}
            self._tokens = {k: t for k, t in self._tokens.items() if k in self._futures or k == job_id}
            self._futures[job_id] = fut
        return fut

    def cancel(self, job_id: str, message: str = CANCELLED_MESSAGE) -> Literal["queued", "running", "unknown"]:
        """Stop a job of this process: a queued one never starts (it is failed with
        ``message`` here); a running one fails with ``message`` at its next progress report
        or wait on a child process (which is killed). "unknown": not a job of this runner."""
        with self._lock:
            token, fut = self._tokens.get(job_id), self._futures.get(job_id)
        if token is None or fut is None or fut.done():
            return "unknown"
        token.cancel(message)
        if fut.cancel():  # never started
            try:
                _fail_job(job_id, message, "Stopped")
            except Exception:
                log.exception("Could not record the cancellation of job %s", job_id)
            return "queued"
        return "running"

    def wait_job(self, job_id: str, timeout: float) -> bool:
        """Wait up to ``timeout`` s for one job to end. True if it ended (or is unknown)."""
        with self._lock:
            fut = self._futures.get(job_id)
        if fut is None:
            return True
        done, _pending = wait_futures([fut], timeout=timeout)
        return bool(done)

    def wait(self, timeout: float | None = None) -> bool:
        """Block until all submitted jobs finished (tests / shutdown). True if all done."""
        with self._lock:
            futures = list(self._futures.values())
        done, pending = wait_futures(futures, timeout=timeout)
        return not pending

    def shutdown(self, wait: bool = False) -> None:
        self._executor.shutdown(wait=wait, cancel_futures=True)

    @staticmethod
    def _run(job_id: str, fn: JobFn, token: Optional[sandbox.StopToken] = None) -> None:
        token = token or sandbox.StopToken()
        try:
            with db.session_scope() as s:
                job = s.get(Job, job_id)
                if job is None:  # deleted before it started (e.g. project removed)
                    return
                job.status = "running"
                job.started_at = utcnow()
                if not job.message or job.message == "Queued":
                    job.message = "Starting"
                fields = {"job_id": job_id, "job_kind": job.kind, "project_id": job.project_id}
                waited = _seconds_between(job.created_at, job.started_at)
        except Exception:
            log.exception("Could not start job %s", job_id)
            return
        log.info("Job %s started (%s)", job_id, fields["job_kind"],
                 extra={**fields, "event": "job_started", "queued_s": waited})
        t0 = time.monotonic()
        token.set_deadline(_job_limit_s())

        writer = _ProgressWriter(job_id, token)
        try:
            with sandbox.stop_scope(token):
                fn(writer)
        except BaseException as exc:  # noqa: BLE001 - worker boundary: record everything
            stopped = isinstance(exc, sandbox.Stopped)
            if stopped:
                log.warning("Job %s stopped: %s", job_id, exc,
                            extra={**fields, "event": "job_stopped", "duration_s": round(time.monotonic() - t0, 2)})
            else:
                log.exception("Job %s failed", job_id,
                              extra={**fields, "event": "job_failed", "duration_s": round(time.monotonic() - t0, 2)})
            # "Stopped" is kept for a Stop by a person (the app shows it as stopped, not failed);
            # a job past JOB_TIMEOUT_MIN failed.
            cancelled = isinstance(exc, sandbox.JobCancelled)
            try:
                _fail_job(job_id, _describe(exc), "Stopped" if cancelled else "Timed out" if stopped else "Failed")
            except Exception:
                log.exception("Could not record failure of job %s", job_id)
            _prepare_takeoff(fields["project_id"])
            if not isinstance(exc, Exception) and not stopped:
                raise
            return

        writer.flush()
        try:
            with db.session_scope() as s:
                job = s.get(Job, job_id)
                if job is not None:
                    job.status = "done"
                    job.progress = 1.0
                    job.finished_at = utcnow()
                    if not job.message or job.message in ("Queued", "Starting"):
                        job.message = "Done"
        except Exception:
            log.exception("Could not mark job %s done", job_id)
            return
        _prepare_takeoff(fields["project_id"])
        log.info("Job %s done in %.1fs", job_id, time.monotonic() - t0,
                 extra={**fields, "event": "job_done", "duration_s": round(time.monotonic() - t0, 2)})


def _job_limit_s() -> Optional[float]:
    minutes = int(getattr(get_settings(), "JOB_TIMEOUT_MIN", 0) or 0)
    return minutes * 60.0 if minutes > 0 else None


_runner: JobRunner | None = None
_runner_lock = threading.Lock()


def get_runner() -> JobRunner:
    global _runner
    with _runner_lock:
        if _runner is None:
            _runner = JobRunner(get_settings().WORKERS)
        return _runner


def submit(job_id: str, fn: JobFn) -> Future[None]:
    """Run ``fn(progress)`` in the background for the (committed) job row ``job_id``."""
    return get_runner().submit(job_id, fn)


def wait_all(timeout: float | None = None) -> bool:
    return get_runner().wait(timeout)


def cancel(job_id: str, message: str = CANCELLED_MESSAGE) -> Literal["queued", "running", "unknown"]:
    """Stop a queued or running job of this process (see :meth:`JobRunner.cancel`)."""
    return get_runner().cancel(job_id, message)


def wait_job(job_id: str, timeout: float) -> bool:
    return get_runner().wait_job(job_id, timeout)


def fail_job(job_id: str, error: str, message: str = "Failed") -> None:
    """Mark a job (and its document / sheet) failed with ``error`` (a sentence)."""
    _fail_job(job_id, error, message)


def shutdown(wait: bool = False) -> None:
    global _runner
    with _runner_lock:
        if _runner is not None:
            _runner.shutdown(wait=wait)
            _runner = None


def recover_interrupted_jobs() -> int:
    """Fail jobs a previous process left queued/running. Returns how many were recovered."""
    with db.session_scope() as s:
        jobs = list(s.scalars(select(Job).where(Job.status.in_(ACTIVE_STATUSES))))
        for job in jobs:
            job.status = "error"
            job.error = INTERRUPTED_MESSAGE
            job.message = "Interrupted"
            job.finished_at = utcnow()
            _propagate_failure(s, job, INTERRUPTED_MESSAGE)
        # Documents stuck mid-processing without a job row (shouldn't happen, but be safe).
        for doc in s.scalars(select(Document).where(Document.status.in_(("queued", "processing")))):
            doc.status = "error"
            doc.error = doc.error or INTERRUPTED_MESSAGE
        if jobs:
            log.warning("Marked %d interrupted job(s) as failed", len(jobs))
        return len(jobs)
