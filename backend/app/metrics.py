"""Prometheus metrics (``GET /api/metrics``), for trends and alerting next to the health check.

The page is the Prometheus text format (version 0.0.4), read by Prometheus, Grafana Agent /
Alloy, VictoriaMetrics, Datadog's OpenMetrics check and the like. It is protected like the
deep health check's details: an admin session, a caller on the server itself, or the
``HEALTH_TOKEN`` (header ``X-Health-Token``, or ``Authorization: Bearer <token>``, which is
what Prometheus' ``authorization`` setting sends). See docs/OPERATIONS.md › Metrics.

Two kinds of numbers:

* counted in this process since it started (counters reset on a restart, which Prometheus'
  ``rate()`` handles): HTTP requests by method and status class, and their duration
  (``/api`` requests only, so the web app's files don't drown the numbers);
* read at each scrape from the database and the health checks (gauges): the analysis queue,
  analyses finished and their duration over the last 24 hours, projects and accounts, the
  data disk, the newest backup, AI calls today and every health check's status.

The app runs as one process (one uvicorn worker, analyses in its threads), so the counters
cover every request. Nothing here names a project, a user or a file.
"""
from __future__ import annotations

import logging
import math
import threading
import time
from bisect import bisect_left
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from starlette.types import ASGIApp, Message, Receive, Scope, Send

log = logging.getLogger(__name__)

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
#: Request duration histogram buckets (seconds): API calls are mostly fast; uploads,
#: takeoffs of big sets and exports take seconds to minutes.
BUCKETS = (0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 300.0)
_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
_STATUS_VALUE = {"ok": 0, "warn": 1, "fail": 2}


# ------------------------------------------------------------------ request counters


class _Requests:
    """Request counters of this process (thread-safe)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self.total: dict[tuple[str, str], int] = {}
            self.buckets = [0] * (len(BUCKETS) + 1)
            self.duration_sum = 0.0
            self.duration_count = 0
            self.in_flight = 0

    def started(self) -> None:
        with self._lock:
            self.in_flight += 1

    def finished(self, method: str, status: int, seconds: Optional[float]) -> None:
        method = method if method in _METHODS else "other"
        code = f"{status // 100}xx" if 100 <= status < 600 else "other"
        with self._lock:
            self.in_flight -= 1
            self.total[(method, code)] = self.total.get((method, code), 0) + 1
            if seconds is not None:
                self.buckets[bisect_left(BUCKETS, seconds)] += 1
                self.duration_sum += seconds
                self.duration_count += 1

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {"total": dict(self.total), "buckets": list(self.buckets), "sum": self.duration_sum,
                    "count": self.duration_count, "in_flight": self.in_flight}


REQUESTS = _Requests()


class RequestMetricsMiddleware:
    """Counts every HTTP request (pure ASGI, a few counter updates per request)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        status = 500
        started = time.perf_counter()

        async def send_status(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
            await send(message)

        REQUESTS.started()
        try:
            await self.app(scope, receive, send_status)
        finally:
            path = scope.get("path", "")
            timed = path == "/api" or path.startswith("/api/")
            REQUESTS.finished(str(scope.get("method", "")).upper(), status,
                              time.perf_counter() - started if timed else None)


# ------------------------------------------------------------------------ the page


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _number(value: float) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "+Inf" if value > 0 else "-Inf"
        return repr(round(value, 6))
    return str(value)


class _Page:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def metric(self, name: str, kind: str, help_: str,
               samples: Iterable[tuple[dict[str, str], float]] | float | None) -> None:
        if samples is None:
            return
        rows = [({}, samples)] if isinstance(samples, (int, float)) else list(samples)
        if not rows:
            return
        self.lines.append(f"# HELP {name} {help_}")
        self.lines.append(f"# TYPE {name} {kind}")
        for labels, value in rows:
            self.sample(name, labels, value)

    def sample(self, name: str, labels: dict[str, str], value: float) -> None:
        text = ",".join(f'{k}="{_escape(str(v))}"' for k, v in labels.items())
        self.lines.append(f"{name}{{{text}}} {_number(value)}" if text else f"{name} {_number(value)}")

    def text(self) -> str:
        return "\n".join(self.lines) + "\n"


def _utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _quantile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, math.ceil(q * len(ordered)) - 1))]


def _database_numbers() -> dict[str, Any]:
    """Jobs over the last 24 hours, projects and accounts."""
    from sqlalchemy import func, select

    from app import db
    from app.models import Job, Project

    now = datetime.now(timezone.utc)
    since = now - timedelta(hours=24)
    out: dict[str, Any] = {}
    with db.session_scope() as s:
        finished = s.execute(
            select(Job.status, Job.started_at, Job.finished_at).where(Job.finished_at >= since)
        ).all()
        out["finished"] = {status: 0 for status in ("done", "error")}
        durations: list[float] = []
        for status, started, ended in finished:
            out["finished"][status] = out["finished"].get(status, 0) + 1
            if status == "done" and started is not None and ended is not None:
                durations.append(max(0.0, (_utc(ended) - _utc(started)).total_seconds()))  # type: ignore[operator]
        out["durations"] = durations
        out["projects"] = int(s.scalar(select(func.count(Project.id))) or 0)
        try:
            from app.auth.models import User

            rows = s.execute(select(User.role, User.active, func.count(User.id)).group_by(User.role, User.active)).all()
            out["users"] = {(role, bool(active)): int(n) for role, active, n in rows}
        except Exception:  # noqa: BLE001 - accounts table missing on an old database
            log.debug("account counts unavailable", exc_info=True)
            out["users"] = {}
    return out


def render() -> str:
    """The metrics page (Prometheus text format). Each block is guarded: a failing source
    leaves its metrics out and sets ``estimator_metrics_errors``."""
    from app.config import APP_VERSION
    from app.observability import STARTED
    from app.services import health as health_service

    page = _Page()
    errors = 0
    page.metric("estimator_build_info", "gauge", "The running version (always 1).", [({"version": APP_VERSION}, 1)])
    page.metric("estimator_uptime_seconds", "gauge", "Seconds since this server process started.",
                round(time.monotonic() - STARTED, 1))

    req = REQUESTS.snapshot()
    page.metric("estimator_http_requests_total", "counter", "HTTP requests answered, by method and status class.",
                [({"method": m, "code": c}, n) for (m, c), n in sorted(req["total"].items())])
    page.metric("estimator_http_requests_in_flight", "gauge", "HTTP requests being answered now.",
                max(0, req["in_flight"] - 1))  # not counting this scrape
    page.lines.append("# HELP estimator_http_request_duration_seconds Time to answer an /api request.")
    page.lines.append("# TYPE estimator_http_request_duration_seconds histogram")
    cumulative = 0
    for bound, n in zip([*BUCKETS, math.inf], req["buckets"]):
        cumulative += n
        page.sample("estimator_http_request_duration_seconds_bucket", {"le": _number(float(bound))}, cumulative)
    page.sample("estimator_http_request_duration_seconds_sum", {}, round(req["sum"], 6))
    page.sample("estimator_http_request_duration_seconds_count", {}, req["count"])

    try:
        report = health_service.report(details=True)
        page.metric("estimator_health_status", "gauge", "Overall health: 0 ok, 1 warn, 2 fail (as /api/health?deep=1).",
                    _STATUS_VALUE[report.status])
        page.metric("estimator_health_check_status", "gauge", "Each health check: 0 ok, 1 warn, 2 fail.",
                    [({"check": name}, _STATUS_VALUE[c.status]) for name, c in report.checks.items()])
        data = {name: c.data or {} for name, c in report.checks.items()}
        jobs = data.get("jobs", {})
        if "queued" in jobs:
            page.metric("estimator_jobs", "gauge", "Analysis jobs waiting for a worker or running.",
                        [({"state": "queued"}, jobs.get("queued", 0)), ({"state": "running"}, jobs.get("running", 0))])
            page.metric("estimator_job_workers", "gauge", "Analyses that can run at once (WORKERS).", jobs.get("workers", 0))
            page.metric("estimator_job_oldest_queued_seconds", "gauge", "How long the oldest queued job has waited.",
                        round(60.0 * float(jobs.get("oldest_queued_min", 0.0)), 1))
            page.metric("estimator_job_longest_running_seconds", "gauge", "How long the longest running job has run.",
                        round(60.0 * float(jobs.get("longest_running_min", 0.0)), 1))
        database = data.get("database", {})
        if "latency_ms" in database:
            page.metric("estimator_database_latency_seconds", "gauge", "Time of a database round trip (SELECT 1).",
                        round(float(database["latency_ms"]) / 1000.0, 4))
        disk = data.get("disk", {})
        if "free_gb" in disk:
            page.metric("estimator_disk_free_bytes", "gauge", "Free space on the data disk.",
                        round(float(disk["free_gb"]) * 1024**3))
            page.metric("estimator_disk_size_bytes", "gauge", "Size of the data disk.",
                        round(float(disk["total_gb"]) * 1024**3))
        backups = data.get("backups", {})
        if backups.get("monitored"):
            page.metric("estimator_backups", "gauge", "Backup archives kept on the server.", backups.get("count", 0))
            if "age_h" in backups:
                page.metric("estimator_backup_age_seconds", "gauge", "Age of the newest backup archive.",
                            round(float(backups["age_h"]) * 3600))
        ai = data.get("ai", {})
        page.metric("estimator_ai_available", "gauge", "Whether the AI assists are on (1) or off (0).",
                    1 if ai.get("available") else 0)
        if "calls_today" in ai:
            page.metric("estimator_ai_calls_today", "gauge", "AI calls made today (UTC).", ai["calls_today"])
            page.metric("estimator_ai_daily_cap", "gauge", "Daily AI call cap (-1: none).", ai.get("daily_cap", -1))
    except Exception:  # noqa: BLE001 - the page still answers
        log.warning("metrics: health checks failed", exc_info=True)
        errors += 1

    try:
        numbers = _database_numbers()
        page.metric("estimator_jobs_finished_24h", "gauge", "Analysis jobs finished in the last 24 hours, by result.",
                    [({"status": k}, v) for k, v in sorted(numbers["finished"].items())])
        durations = numbers["durations"]
        page.metric("estimator_job_duration_24h_seconds", "gauge",
                    "Run time of analyses that finished in the last 24 hours (median, 90th percentile, longest).",
                    [({"quantile": q}, round(_quantile(durations, float(q)), 1)) for q in ("0.5", "0.9", "1")]
                    if durations else None)
        page.metric("estimator_projects", "gauge", "Projects.", numbers["projects"])
        if numbers["users"]:
            page.metric("estimator_accounts", "gauge", "User accounts by role and whether they are active.",
                        [({"role": role, "active": "true" if active else "false"}, n)
                         for (role, active), n in sorted(numbers["users"].items())])
    except Exception:  # noqa: BLE001
        log.warning("metrics: database numbers failed", exc_info=True)
        errors += 1

    page.metric("estimator_metrics_errors", "gauge", "Metric sources that failed on this scrape (see the log).", errors)
    return page.text()
