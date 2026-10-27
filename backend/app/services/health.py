"""Deep health check for operators and uptime monitors (``GET /api/health?deep=1``).

Each check answers ``ok``, ``warn`` or ``fail`` with a sentence and a few numbers:

* **database**: a round trip (``SELECT 1``) and its latency;
* **disk**: free space where the data lives (uploads, renders, the SQLite file);
* **ocr**: the local OCR engine and its bundled models are installed (outlined-text sets);
* **jobs**: background analysis queue: how long the oldest job has waited / run, and
  failures in the last 24 hours;
* **backups**: age of the newest archive in ``BACKUP_DIR`` and the off-site copy status the
  backup container writes next to it (``last-run.json``);
* **ai**: whether the vision-AI assists are on, and today's calls against the daily cap;
* **auth**: how people sign in; warns while a hosted install (``AUTH_REQUIRED``) has no
  account yet, because its first-run setup page is then open to anyone.

The overall status is the worst check; ``fail`` answers HTTP 503 so any external pinger
(Uptime Kuma, UptimeRobot, Healthchecks, a load balancer) alerts on it. ``warn`` stays 200
and lists the problem under ``alerts``. See docs/OPERATIONS.md.
"""
from __future__ import annotations

import json
import logging
import shutil
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from sqlalchemy import func, select, text

from app import db
from app.config import APP_VERSION, get_settings
from app.models import Job
from app.observability import STARTED, OpsSettings, ops_settings
from app.schemas_ops import CheckStatus, HealthCheck, HealthReport

log = logging.getLogger(__name__)

_STARTED = STARTED
_RANK = {"ok": 0, "warn": 1, "fail": 2}
#: Plain and age-encrypted archives (deploy/backup/backup-loop.sh, scripts/backup.py).
BACKUP_GLOBS = ("estimator-backup-*.tar.gz", "estimator-backup-*.tar.gz.age")
BACKUP_STATUS_FILE = "last-run.json"
_last_alerts: list[str] = []


def _worst(statuses: list[CheckStatus]) -> CheckStatus:
    return max(statuses, key=lambda s: _RANK[s], default="ok")


def _utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _minutes(delta: timedelta) -> float:
    return round(delta.total_seconds() / 60.0, 1)


# ---------------------------------------------------------------------------- checks

def check_database(_: OpsSettings) -> HealthCheck:
    t0 = time.perf_counter()
    with db.session_scope() as s:
        s.execute(text("SELECT 1"))
    ms = round((time.perf_counter() - t0) * 1000, 1)
    backend = get_settings().database_url.split(":", 1)[0].split("+", 1)[0]
    status: CheckStatus = "warn" if ms > 1000 else "ok"
    detail = f"{backend} answered in {ms:g} ms" + (" (slow)" if status == "warn" else "")
    return HealthCheck(status=status, detail=detail, data={"backend": backend, "latency_ms": ms})


def check_disk(s: OpsSettings) -> HealthCheck:
    data_dir = get_settings().DATA_DIR
    usage = shutil.disk_usage(data_dir if data_dir.exists() else data_dir.parent)
    free_gb = usage.free / 1024**3
    free_pct = 100.0 * usage.free / usage.total if usage.total else 0.0
    data = {"free_gb": round(free_gb, 2), "free_pct": round(free_pct, 1), "total_gb": round(usage.total / 1024**3, 1)}
    text_ = f"{free_gb:.1f} GB free ({free_pct:.0f}%) on the data disk"
    # Absolute space decides on big disks (2 % of 1 TB is plenty); the share on small ones.
    if free_gb < s.DISK_FAIL_FREE_GB or (free_pct < s.DISK_FAIL_FREE_PCT and free_gb < s.DISK_WARN_FREE_GB):
        return HealthCheck(status="fail", detail=f"Data disk almost full: {text_}. Uploads and analysis will fail.", data=data)
    if free_gb < s.DISK_WARN_FREE_GB or (free_pct < s.DISK_WARN_FREE_PCT and free_gb < 4 * s.DISK_WARN_FREE_GB):
        return HealthCheck(status="warn", detail=f"Data disk getting full: {text_}.", data=data)
    return HealthCheck(status="ok", detail=text_, data=data)


def check_ocr(_: OpsSettings) -> HealthCheck:
    if not get_settings().OCR_ENABLED:
        return HealthCheck(status="ok", detail="OCR turned off (OCR_ENABLED=false)", data={"enabled": False})
    try:
        import onnxruntime  # noqa: F401
        import rapidocr
    except Exception as exc:  # ImportError, or a broken native library
        return HealthCheck(status="fail", detail=f"OCR engine not installed: {exc}", data={"enabled": True})
    models = sorted(p for p in (Path(rapidocr.__file__).parent / "models").glob("*.onnx") if p.stat().st_size > 0)
    data = {"enabled": True, "models": [p.name for p in models]}
    if len(models) < 3:  # detection, recognition, orientation
        return HealthCheck(status="fail", detail=f"OCR models missing ({len(models)} of 3 found)", data=data)
    return HealthCheck(status="ok", detail=f"OCR engine and {len(models)} models present", data=data)


def check_jobs(s: OpsSettings) -> HealthCheck:
    now = datetime.now(timezone.utc)
    with db.session_scope() as session:
        rows = session.execute(
            select(Job.status, func.count(Job.id), func.min(Job.created_at), func.min(Job.started_at))
            .where(Job.status.in_(("queued", "running"))).group_by(Job.status)
        ).all()
        failed = session.scalar(
            select(func.count(Job.id)).where(Job.status == "error", Job.finished_at >= now - timedelta(hours=24))
        ) or 0
    counts = {"queued": 0, "running": 0}
    oldest_wait = longest_run = 0.0
    for status, n, created, started in rows:
        counts[status] = int(n)
        if status == "queued" and created is not None:
            oldest_wait = _minutes(now - _utc(created))
        if status == "running" and started is not None:
            longest_run = _minutes(now - _utc(started))
    data = {**counts, "oldest_queued_min": oldest_wait, "longest_running_min": longest_run,
            "failed_24h": int(failed), "workers": get_settings().WORKERS}
    problems = []
    if counts["queued"] and oldest_wait > s.QUEUE_WAIT_WARN_MINUTES:
        problems.append(f"a job has waited {oldest_wait:g} min for a free worker")
    if counts["running"] and longest_run > s.JOB_STUCK_MINUTES:
        problems.append(f"a job has been running for {longest_run:g} min")
    summary = f"{counts['running']} running, {counts['queued']} queued, {failed} failed in the last 24 h"
    if problems:
        return HealthCheck(status="warn", detail=f"Analysis queue: {'; '.join(problems)} ({summary}).", data=data)
    return HealthCheck(status="ok", detail=summary, data=data)


def _read_status(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def check_backups(s: OpsSettings) -> HealthCheck:
    if not s.BACKUP_DIR.strip():
        return HealthCheck(status="ok", detail="Backups not monitored (BACKUP_DIR not set)", data={"monitored": False})
    folder = Path(s.BACKUP_DIR).expanduser()
    if not folder.is_dir():
        return HealthCheck(status="fail", detail=f"Backup folder {folder} is missing", data={"monitored": True})
    archives = sorted((p for g in BACKUP_GLOBS for p in folder.glob(g)), key=lambda p: p.stat().st_mtime, reverse=True)
    status_file = _read_status(folder / BACKUP_STATUS_FILE)
    data: dict[str, Any] = {"monitored": True, "count": len(archives), "max_age_h": s.BACKUP_MAX_AGE_HOURS}
    if status_file:
        data["last_run"] = {k: status_file.get(k) for k in ("finished_at", "ok", "offsite", "error", "archive")}
    uptime_h = (time.monotonic() - _STARTED) / 3600
    if not archives:
        status: CheckStatus = "warn" if uptime_h < s.BACKUP_MAX_AGE_HOURS else "fail"
        return HealthCheck(status=status, detail="No backup has been made yet", data=data)
    newest = archives[0]
    age_h = (time.time() - newest.stat().st_mtime) / 3600
    encrypted = newest.name.endswith(".age")
    data.update(newest=newest.name, age_h=round(age_h, 1), size_mb=round(newest.stat().st_size / 1024**2, 1),
                encrypted=encrypted)
    problems: list[tuple[CheckStatus, str]] = []
    if age_h > 3 * s.BACKUP_MAX_AGE_HOURS:
        problems.append(("fail", f"the newest backup is {age_h:.0f} h old"))
    elif age_h > s.BACKUP_MAX_AGE_HOURS:
        problems.append(("warn", f"the newest backup is {age_h:.0f} h old"))
    if status_file.get("ok") is False:
        problems.append(("warn", f"the last backup run failed: {status_file.get('error') or 'see the backup log'}"))
    if status_file.get("offsite") == "failed":
        problems.append(("warn", "the off-site copy of the last backup failed"))
    if problems:
        return HealthCheck(status=_worst([p[0] for p in problems]),
                           detail="Backups: " + "; ".join(p[1] for p in problems) + ".", data=data)
    offsite = status_file.get("offsite")
    where = {"ok": ", copied off-site", "skipped": ", no off-site copy configured",
             "empty": ", not copied off-site: nothing in the install yet"}.get(str(offsite), "")
    sealed = "encrypted" if encrypted else "not encrypted"
    return HealthCheck(status="ok", detail=f"Newest backup {age_h:.1f} h old, {sealed} ({len(archives)} kept{where})",
                       data=data)


def check_ai(_: OpsSettings) -> HealthCheck:
    from app.api.meta import llm_available, llm_reason

    if llm_available():
        data: dict[str, Any] = {"available": True}
        try:
            from app.pipeline import llm

            cfg = llm.get_config()
            used, cap = llm.daily_calls_used(cfg), cfg.max_calls_per_day
            data.update(calls_today=used, daily_cap=cap)
            if cap >= 0 and used >= cap:
                return HealthCheck(status="warn", detail=f"Daily AI call cap reached ({used}/{cap}); assists are off until midnight UTC", data=data)
            return HealthCheck(status="ok", detail=f"AI assists on ({used} of {cap} calls today)" if cap >= 0 else "AI assists on", data=data)
        except Exception:
            log.debug("AI usage unavailable", exc_info=True)
            return HealthCheck(status="ok", detail="AI assists on", data=data)
    reason = llm_reason() or "disabled_by_server"
    if reason == "key_rejected":
        return HealthCheck(status="warn", detail="The Anthropic API key was rejected; AI assists are off", data={"available": False, "reason": reason})
    return HealthCheck(status="ok", detail=f"AI assists off ({reason})", data={"available": False, "reason": reason})


def check_auth(_: OpsSettings) -> HealthCheck:
    from app.auth import service as auth_service

    settings = get_settings()
    mode = auth_service.auth_mode(settings)
    data = {"mode": mode, "auth_required": bool(settings.AUTH_REQUIRED)}
    if mode == "setup":
        return HealthCheck(status="warn", detail="No account yet: the first-run setup page is open to anyone. Create "
                                                 "the admin account now.", data=data)
    words = {"accounts": "Sign-in with user accounts", "password": "Shared password (APP_PASSWORD)",
             "open": "No sign-in (open install)"}
    return HealthCheck(status="ok", detail=words.get(mode, mode), data=data)


CHECKS: dict[str, Callable[[OpsSettings], HealthCheck]] = {
    "database": check_database,
    "disk": check_disk,
    "ocr": check_ocr,
    "jobs": check_jobs,
    "backups": check_backups,
    "ai": check_ai,
    "auth": check_auth,
}


def report(*, details: bool = True) -> HealthReport:
    """Run every check (each guarded: a crashing check is a ``fail`` with its error)."""
    s = ops_settings()
    checks: dict[str, HealthCheck] = {}
    for name, fn in CHECKS.items():
        try:
            checks[name] = fn(s)
        except Exception as exc:
            log.warning("Health check %s failed", name, exc_info=True)
            checks[name] = HealthCheck(status="fail", detail=f"{name} check failed: {type(exc).__name__}: {exc}")
    overall = _worst([c.status for c in checks.values()])
    alerts = [f"{name}: {c.detail}" for name, c in checks.items() if c.status != "ok" and c.detail]
    llm_on = bool(checks.get("ai") and checks["ai"].data.get("available"))
    out = HealthReport(status=overall, version=APP_VERSION, llm_available=llm_on,
                       uptime_s=round(time.monotonic() - _STARTED, 1), checks=checks, alerts=alerts)
    global _last_alerts
    if alerts != _last_alerts:  # log changes only (an uptime monitor calls this every minute)
        level = logging.WARNING if overall != "ok" else logging.INFO
        log.log(level, "Health %s%s", overall, (": " + " | ".join(alerts)) if alerts else "", extra={"health": overall})
        _last_alerts = alerts
    if not details:  # anonymous caller: statuses only
        out.checks = {k: HealthCheck(status=v.status) for k, v in checks.items()}
        out.alerts = []
    return out
