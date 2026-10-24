"""In-process background jobs.

Long-running work (document analysis, sheet re-analysis) runs on a small
``ThreadPoolExecutor``. Each job has a row in ``jobs`` that the UI polls; the worker
function receives a ``progress(fraction, message)`` callback that writes to that row
(throttled, monotonic, never raises into the caller).

Crash safety:
* an exception in the worker marks the job ``error`` and puts the affected document /
  sheets into an ``error`` state with a readable message;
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

from app import db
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
    """Throttled, monotonic job-progress writer."""

    def __init__(self, job_id: str) -> None:
        self.job_id = job_id
        self._lock = threading.Lock()
        self._last_write = 0.0
        self._fraction = 0.0
        self._message: str | None = None
        self._dirty = False

    def __call__(self, fraction: float, message: str | None = None) -> None:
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


def _fail_job(job_id: str, error: str) -> None:
    """Mark a job failed and propagate the failure to its document / sheet."""
    with db.session_scope() as s:
        job = s.get(Job, job_id)
        if job is None:
            return
        job.status = "error"
        job.error = error
        job.message = "Failed"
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


class JobRunner:
    def __init__(self, workers: int) -> None:
        self._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="takeoff-job")
        self._futures: dict[str, Future[None]] = {}
        self._lock = threading.Lock()

    def submit(self, job_id: str, fn: JobFn) -> Future[None]:
        fut = self._executor.submit(self._run, job_id, fn)
        with self._lock:
            self._futures = {k: f for k, f in self._futures.items() if not f.done()}
            self._futures[job_id] = fut
        return fut

    def wait(self, timeout: float | None = None) -> bool:
        """Block until all submitted jobs finished (tests / shutdown). True if all done."""
        with self._lock:
            futures = list(self._futures.values())
        done, pending = wait_futures(futures, timeout=timeout)
        return not pending

    def shutdown(self, wait: bool = False) -> None:
        self._executor.shutdown(wait=wait, cancel_futures=True)

    @staticmethod
    def _run(job_id: str, fn: JobFn) -> None:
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

        writer = _ProgressWriter(job_id)
        try:
            fn(writer)
        except BaseException as exc:  # noqa: BLE001 - worker boundary: record everything
            log.exception("Job %s failed", job_id,
                          extra={**fields, "event": "job_failed", "duration_s": round(time.monotonic() - t0, 2)})
            try:
                _fail_job(job_id, _describe(exc))
            except Exception:
                log.exception("Could not record failure of job %s", job_id)
            _prepare_takeoff(fields["project_id"])
            if not isinstance(exc, Exception):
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
