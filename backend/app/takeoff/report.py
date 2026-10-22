"""Report helpers shared by every export: the approval stamp and hiding pricing.

* :func:`approval_stamp` turns ``Takeoff.approval`` (``ApprovalInfo``: ``approved``, ``stale``,
  ``approved_by``, ``approved_at``, ``note``) into the line every export prints:
  ``APPROVED by Dana on 2026-10-21``, ``DRAFT — not approved`` or
  ``CHANGED SINCE APPROVAL — approved by Dana on 2026-10-21``. An approval given with review
  work open says so, in the app's words and the changed stamp's amber (``tone``):
  ``APPROVED, REVIEW OPEN by Dana on 2026-10-21 — open at approval: 38 items to review,
  3 sheets not reviewed`` (``open_work``). The approval is read with
  ``getattr`` so a takeoff without the field (older server, tests) is simply a draft.
* :func:`without_pricing` blanks every cost field. Pricing is outside the takeoff scope, so
  it is hidden unless the project turns it on (``ProjectSettings.show_pricing``).

Pure functions over schema objects; no I/O.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Optional

from app import timefmt
from app.schemas import Takeoff

__all__ = ["ApprovalStamp", "approval_stamp", "is_priced", "without_pricing"]

StampState = Literal["approved", "changed", "draft"]


@dataclass(frozen=True)
class ApprovalStamp:
    state: StampState
    text: str  # the one-line stamp
    approved_by: Optional[str] = None
    approved_at: Optional[datetime] = None
    note: Optional[str] = None
    #: "open at approval: 38 items to review, 3 sheets not reviewed" (already in ``text``).
    open_work: Optional[str] = None

    @property
    def date_text(self) -> Optional[str]:
        return _day(self.approved_at)

    @property
    def headline(self) -> str:
        """``text`` without the open-work qualifier (for a short stamp with it on its own line)."""
        return self.text.removesuffix(f" — {self.open_work}") if self.open_work else self.text

    @property
    def tone(self) -> StampState:
        """The stamp's colour: an approval given with review work open draws in the changed
        stamp's amber, not the clean approval's green (``state`` stays "approved")."""
        if self.state == "approved" and self.open_work:
            return "changed"
        return self.state


def _get(obj: Any, name: str) -> Any:
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def _clean(text: Any) -> Optional[str]:
    if not isinstance(text, str):
        return None
    value = " ".join(text.split())  # no newlines / control whitespace in one-line stamps
    return value or None


def _day(when: Optional[datetime]) -> Optional[str]:
    """The day in the site's time zone (``DISPLAY_TIMEZONE``): an evening approval in the US is
    dated that day, not the next UTC day."""
    if not isinstance(when, datetime):
        return None
    return timefmt.day_text(when)


def approval_stamp(approval: Any) -> ApprovalStamp:
    """Stamp for an ``ApprovalInfo`` (object or dict); ``None`` or not approved -> draft."""
    if approval is None or not bool(_get(approval, "approved")):
        return ApprovalStamp("draft", "DRAFT — not approved")
    by = _clean(_get(approval, "approved_by"))
    at = _get(approval, "approved_at")
    if isinstance(at, str):
        try:
            at = datetime.fromisoformat(at)
        except ValueError:
            at = None
    at = at if isinstance(at, datetime) else None
    note = _clean(_get(approval, "note"))
    who = f" by {by}" if by else ""
    when = f" on {_day(at)}" if at else ""
    if bool(_get(approval, "stale")):
        return ApprovalStamp("changed", f"CHANGED SINCE APPROVAL — approved{who}{when}", by, at, note)
    open_work = _open_work(approval)
    text = f"APPROVED, REVIEW OPEN{who}{when} — {open_work}" if open_work else f"APPROVED{who}{when}"
    return ApprovalStamp("approved", text, by, at, note, open_work)


def _count(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _open_work(approval: Any) -> Optional[str]:
    items, sheets = _count(_get(approval, "open_items")), _count(_get(approval, "open_sheets"))
    parts = []
    if items:
        parts.append(f"{items:,} {'item' if items == 1 else 'items'} to review")
    if sheets:
        parts.append(f"{sheets:,} {'sheet' if sheets == 1 else 'sheets'} not reviewed")
    return f"open at approval: {', '.join(parts)}" if parts else None


def takeoff_approval(t: Takeoff) -> Any:
    """``t.approval`` when the takeoff carries one (read defensively)."""
    return getattr(t, "approval", None)


def is_priced(t: Takeoff) -> bool:
    """True when any line or the summary carries a cost."""
    return t.summary.total_cost is not None or any(
        line.unit_cost is not None or line.extended_cost is not None for line in t.lines
    )


def without_pricing(t: Takeoff) -> Takeoff:
    """Copy of ``t`` with every cost field set to ``None`` (fields kept, values blanked)."""
    if not is_priced(t):
        return t
    lines = [line.model_copy(update={"unit_cost": None, "extended_cost": None}) for line in t.lines]
    return t.model_copy(update={"lines": lines, "summary": t.summary.model_copy(update={"total_cost": None})})
