"""Per-account quotas: API request rate and upload volume.

They limit what a runaway script or a stolen session can do; people working normally never
reach them (the defaults are far above what the web app sends).

* **Request rate** (``API_READS_PER_MINUTE``, ``API_WRITES_PER_MINUTE``): counted per signed-in
  account in one-minute windows, in memory, per server process (a restart forgets them). Over
  the limit the API answers 429 with ``Retry-After`` until the minute ends. Sign-in endpoints
  and the health check are not counted (sign-in has its own limits, ``app.auth.service``).
* **Uploads** (``UPLOADS_PER_USER_PER_DAY``, ``UPLOAD_MB_PER_USER_PER_DAY``): files and
  megabytes one account uploaded in the last 24 hours, read from the project history (the
  ``upload`` events record who uploaded what size), so they survive restarts. Checked before an
  upload is received and again once its size is known.

0 turns a limit off. Installs without accounts (local single-user use) have no quotas.
"""
from __future__ import annotations

import math
import threading
import time
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.services.errors import ServiceError

WINDOW_S = 60.0


class QuotaExceeded(ServiceError):
    status_code = 429

    def __init__(self, detail: str, retry_after_s: float) -> None:
        super().__init__(detail)
        self.retry_after_s = int(max(1, math.ceil(retry_after_s)))


class MinuteCounter:
    """Requests per key in fixed one-minute windows (cheap: one int per active key)."""

    def __init__(self, window_s: float = WINDOW_S) -> None:
        self.window_s = window_s
        self._counts: dict[str, tuple[int, int]] = {}  # key -> (window number, count)
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int) -> float:
        """Count one request; seconds until ``key`` may send again when it is over ``limit``
        (0 when the request may go ahead)."""
        if limit <= 0:
            return 0.0
        now = time.monotonic()
        window = int(now // self.window_s)
        with self._lock:
            current, count = self._counts.get(key, (window, 0))
            if current != window:
                count = 0
            count += 1
            self._counts[key] = (window, count)
            if len(self._counts) > 10_000:
                for stale in [k for k, (w, _) in self._counts.items() if w != window]:
                    del self._counts[stale]
        if count <= limit:
            return 0.0
        return max(1.0, (window + 1) * self.window_s - now)

    def clear(self) -> None:
        with self._lock:
            self._counts.clear()


reads = MinuteCounter()
writes = MinuteCounter()

RATE_DETAIL = "Too many requests from your account. Wait {wait} and try again."


def wait_text(seconds: float) -> str:
    s = int(max(1, math.ceil(seconds)))
    return "1 second" if s == 1 else f"{s} seconds"


def request_wait(user_id: str, *, write: bool) -> float:
    """Count one API request of ``user_id``; seconds to wait when over the limit, else 0."""
    settings = get_settings()
    if write:
        return writes.hit(user_id, settings.API_WRITES_PER_MINUTE)
    return reads.hit(user_id, settings.API_READS_PER_MINUTE)


def uploads_last_day(session: Session, user_id: str) -> tuple[int, int]:
    """(files, bytes) ``user_id`` uploaded in the last 24 hours, from the upload history."""
    from app.auth.service import now_utc
    from app.models_audit import AuditEvent

    since = now_utc() - timedelta(days=1)
    rows = session.scalars(
        select(AuditEvent.after).where(
            AuditEvent.entity_type == "document", AuditEvent.action == "upload",
            AuditEvent.actor_id == user_id, AuditEvent.created_at >= since,
        )
    ).all()
    total = 0
    for after in rows:
        try:
            total += int((after or {}).get("size_bytes") or 0)
        except (TypeError, ValueError, AttributeError):
            continue
    return len(rows), total


def check_upload(session: Session, user_id: str | None, incoming_bytes: int = 0) -> None:
    """Raise ``QuotaExceeded`` when one more upload of ``incoming_bytes`` would pass the
    account's daily limits. ``user_id`` None (no accounts): no limit."""
    if not user_id:
        return
    settings = get_settings()
    max_files, max_mb = settings.UPLOADS_PER_USER_PER_DAY, settings.UPLOAD_MB_PER_USER_PER_DAY
    if max_files <= 0 and max_mb <= 0:
        return
    files, used = uploads_last_day(session, user_id)
    later = "Try again later, or ask an admin to raise the limit."
    if max_files > 0 and files >= max_files:
        raise QuotaExceeded(f"Upload limit reached: {files} files in the last 24 hours (the limit is {max_files}). {later}",
                            3600)
    if max_mb > 0 and used + incoming_bytes > max_mb * 1024 * 1024:
        used_mb = used / (1024 * 1024)
        raise QuotaExceeded(
            f"Upload limit reached: {used_mb:,.0f} MB uploaded in the last 24 hours"
            + (f", and this file is {incoming_bytes / (1024 * 1024):,.0f} MB" if incoming_bytes else "")
            + f" (the limit is {max_mb:,} MB a day). {later}",
            3600,
        )
