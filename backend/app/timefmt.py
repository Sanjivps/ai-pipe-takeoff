"""Dates and times as people at the client read them (``DISPLAY_TIMEZONE``).

Timestamps are stored in UTC; exports (CSV, Excel, PDF, the client template), approval
stamps and messages show them in the site's time zone, so an approval given at 7:32 PM in
Fargo is dated that day, not the next. An unknown zone name (or a system without time-zone
data) falls back to UTC, never an error.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone, tzinfo
from functools import lru_cache

log = logging.getLogger(__name__)

DEFAULT_TIMEZONE = "America/Chicago"


@lru_cache(maxsize=8)
def _zone(name: str) -> tzinfo:
    if not name or name.upper() == "UTC":
        return timezone.utc
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 - ZoneInfoNotFoundError, a bad key, no tz database
        log.warning("DISPLAY_TIMEZONE %r is not a known time zone; showing times in UTC", name)
        return timezone.utc


def display_zone() -> tzinfo:
    from app.config import get_settings

    return _zone((getattr(get_settings(), "DISPLAY_TIMEZONE", "") or DEFAULT_TIMEZONE).strip())


def local(dt: datetime) -> datetime:
    """``dt`` in the display time zone (a naive ``dt`` is UTC, as stored)."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(display_zone())


def local_day(dt: datetime) -> date:
    return local(dt).date()


def day_text(dt: datetime) -> str:
    """'2026-10-21' in the display time zone."""
    return local(dt).strftime("%Y-%m-%d")


def stamp_text(dt: datetime) -> str:
    """'2026-10-21 19:32 CDT' in the display time zone."""
    when = local(dt)
    return f"{when.strftime('%Y-%m-%d %H:%M')} {when.tzname() or 'UTC'}"


def long_day_text(dt: datetime) -> str:
    """'Oct 21, 2026' in the display time zone."""
    return local(dt).strftime("%b %d, %Y").replace(" 0", " ")
