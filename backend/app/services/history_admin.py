"""History events for the client Excel template, manual takeoffs and user accounts.

Each helper adds exactly one event with :func:`app.services.audit.record`, in the caller's
session, so it commits (or rolls back) with the change it describes. Like the other history
helpers they never raise: a failure to describe an event is logged and the change goes on.

* Excel export template (``entity_type="settings"``): ``upload`` (new or replaced),
  ``update`` (worksheet, rows, columns, what is written), ``delete``.
* Manual takeoffs uploaded on the Compare tab (``entity_type="benchmark"``): ``upload``,
  ``update`` (name, how the columns are read, tolerances and thresholds), ``delete``.
* User accounts (``entity_type="user"``, no project): ``create``, ``update`` (name, role,
  password reset), ``deactivate``, ``reactivate``; and sign-in activity: ``sign_in``,
  ``sign_out``, ``sign_in_failed`` (wrong password for an existing account, or a deactivated
  one), ``lock`` (locked after repeated failures). Attempts on unknown emails and attempts
  refused while an account or address is already locked are not recorded (only logged), so a
  password-guessing run cannot flood the history. Passwords and password hashes are never
  written to the history.
* Deleted projects (``entity_type="project"``, ``action="delete"``, no project): who deleted
  which project and what it held. Kept after the project and its own history are gone.

Install-wide events (no project) are listed for admins by ``GET /users/history``.
"""
from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.schemas_benchmark import BenchmarkSettings
from app.services import audit

log = logging.getLogger(__name__)


def _safe(fn):
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception:  # history must never break the change it describes
            log.warning("Could not record history (%s)", fn.__name__, exc_info=True)
            return None

    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


def _quoted(text: Any) -> str:
    return f"“{str(text or '').strip()}”"


# ------------------------------------------------------------------ Excel template

#: Fields of ``ExportTemplate`` worth a line in the history (``uploaded_at`` is not).
TEMPLATE_KEYS = ("filename", "sheet", "header_row", "start_row", "columns", "categories", "add_items_sheet")
_CATEGORY_WORDS = {"pipe": "pipe", "fitting": "fittings", "fixture": "fixtures", "hanger": "hangers"}


def template_state(tpl: Any) -> Optional[dict[str, Any]]:
    """The parts of an ``ExportTemplate`` the history shows (``None`` when there is none)."""
    if tpl is None:
        return None
    data = tpl.model_dump(mode="json") if hasattr(tpl, "model_dump") else dict(tpl)
    out = {k: data.get(k) for k in TEMPLATE_KEYS}
    out["columns"] = dict(sorted((out.get("columns") or {}).items()))
    out["columns_mapped"] = len(out["columns"])
    return out


@_safe
def record_template_upload(session: Session, project_id: str, previous: Any, tpl: Any,
                           source: Optional[str] = None) -> None:
    """An uploaded template, or (``source``: the other project's name) one reused from another project."""
    after = template_state(tpl) or {}
    n = int(after.get("columns_mapped") or 0)
    matched = (
        f"{audit.plural(n, 'column')} matched" if n
        else "no columns recognized, to be matched by hand"
    )
    old = template_state(previous)
    origin = f" from {_quoted(source)}" if source else ""
    if old:
        summary = (f"Replaced the Excel export template {_quoted(old.get('filename'))} with "
                   f"{_quoted(after.get('filename'))}{origin} ({matched})")
    elif source:
        summary = f"Used the Excel export template {_quoted(after.get('filename'))}{origin} ({matched})"
    else:
        summary = f"Uploaded the Excel export template {_quoted(after.get('filename'))} ({matched})"
    audit.record(
        session, project_id=project_id, entity_type="settings", entity_id=project_id, action="upload",
        summary=summary,
        before={"filename": old.get("filename")} if old else None,
        after={k: after.get(k) for k in ("filename", "sheet", "header_row", "start_row", "columns_mapped")},
    )


def _template_clauses(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[str]:
    parts: list[str] = []
    if old.get("sheet") != new.get("sheet"):
        parts.append(f"worksheet → {_quoted(new.get('sheet'))}")
    if old.get("header_row") != new.get("header_row"):
        parts.append(f"header row {old.get('header_row')} → {new.get('header_row')}")
    if old.get("start_row") != new.get("start_row"):
        parts.append(f"first data row {old.get('start_row')} → {new.get('start_row')}")
    if old.get("columns") != new.get("columns"):
        parts.append(f"column matching changed ({audit.plural(int(new.get('columns_mapped') or 0), 'column')} matched)")
    if old.get("categories") != new.get("categories"):
        words = [_CATEGORY_WORDS.get(c, str(c)) for c in (new.get("categories") or [])]
        parts.append(f"writes {audit.join_words(words) or 'nothing'}")
    if old.get("add_items_sheet") != new.get("add_items_sheet"):
        parts.append("Items tab added" if new.get("add_items_sheet") else "Items tab left out")
    return parts


@_safe
def record_template_update(session: Session, project_id: str, previous: Any, tpl: Any) -> None:
    old, new = template_state(previous) or {}, template_state(tpl) or {}
    before, after = audit.diff(old, new)
    if not after:
        return
    parts = _template_clauses(old, new)
    summary = "Changed the Excel export template" + (f": {', '.join(parts)}" if parts else "")
    audit.record(
        session, project_id=project_id, entity_type="settings", entity_id=project_id, action="update",
        summary=summary, before=before, after=after,
    )


@_safe
def record_template_delete(session: Session, project_id: str, previous: Any) -> None:
    old = template_state(previous)
    name = old.get("filename") if old else None
    summary = f"Removed the Excel export template {_quoted(name)}" if name else "Removed the Excel export template"
    audit.record(
        session, project_id=project_id, entity_type="settings", entity_id=project_id, action="delete",
        summary=summary, before={"filename": name} if name else None,
    )


# ------------------------------------------------------------------ manual takeoffs

def _stats(bm: Any) -> dict[str, Any]:
    return dict(getattr(bm, "stats", None) or {})


@_safe
def record_benchmark_upload(session: Session, bm: Any) -> None:
    stats = _stats(bm)
    compared, not_compared = int(stats.get("compared") or 0), int(stats.get("not_compared") or 0)
    detail = f"{audit.plural(compared, 'spreadsheet row')} compared"
    if not_compared:
        detail += f", {not_compared} left out"
    summary = f"Uploaded the manual takeoff {_quoted(bm.name)} ({bm.filename}): {detail}"
    audit.record(
        session, project_id=bm.project_id, entity_type="benchmark", entity_id=bm.id, action="upload",
        summary=summary,
        after={"name": bm.name, "filename": bm.filename, "lines_compared": compared, "lines_not_compared": not_compared},
    )


def _effective_settings(raw: Any) -> dict[str, Any]:
    """Stored settings hold explicit values only: compare them with the defaults filled in."""
    try:
        return BenchmarkSettings.model_validate(raw or {}).model_dump(mode="json")
    except Exception:
        return dict(raw or {})


def benchmark_state(bm: Any) -> dict[str, Any]:
    """Snapshot taken before an edit (for :func:`record_benchmark_update`)."""
    stats = _stats(bm)
    return {
        "name": bm.name,
        "mapping": list(bm.mapping or []),
        "settings": _effective_settings(bm.settings),
        "lines_compared": int(stats.get("compared") or 0),
    }


_TOLERANCE_KEYS = frozenset({
    "pipe_tolerance_pct", "pipe_tolerance_lf", "fitting_tolerance_pct", "valve_tolerance_pct",
    "fixture_tolerance_pct", "include_existing",
})


@_safe
def record_benchmark_update(session: Session, bm: Any, before: Mapping[str, Any], *, redetect: bool = False) -> None:
    after = benchmark_state(bm)
    parts: list[str] = []
    old_vals: dict[str, Any] = {}
    new_vals: dict[str, Any] = {}
    if before.get("name") != after["name"]:
        parts.append(f"renamed to {_quoted(after['name'])}")
        old_vals["name"], new_vals["name"] = before.get("name"), after["name"]
    if redetect:
        parts.append("columns detected again")
    elif before.get("mapping") != after["mapping"]:
        parts.append("column reading changed")
    if before.get("lines_compared") != after["lines_compared"]:
        old_vals["lines_compared"], new_vals["lines_compared"] = before.get("lines_compared"), after["lines_compared"]
        if redetect or before.get("mapping") != after["mapping"]:
            parts[-1] += f" ({before.get('lines_compared')} → {after['lines_compared']} spreadsheet rows compared)"
    old_settings, new_settings = dict(before.get("settings") or {}), after["settings"]
    if old_settings != new_settings:
        changed = {k for k in set(old_settings) | set(new_settings) if old_settings.get(k) != new_settings.get(k)}
        if changed & _TOLERANCE_KEYS:
            parts.append("tolerances changed")
        if changed - _TOLERANCE_KEYS:
            parts.append("acceptance thresholds changed")
        old_vals["settings"] = {k: old_settings.get(k) for k in sorted(changed)}
        new_vals["settings"] = {k: new_settings.get(k) for k in sorted(changed)}
    if not parts:
        return
    subject = f"the manual takeoff {_quoted(before.get('name') or bm.name)}"
    if parts == [f"renamed to {_quoted(after['name'])}"]:
        summary = f"Renamed {subject} to {_quoted(after['name'])}"
    else:
        summary = f"Changed {subject}: {', '.join(parts)}"
    audit.record(
        session, project_id=bm.project_id, entity_type="benchmark", entity_id=bm.id, action="update",
        summary=summary, before=old_vals or None, after=new_vals or None,
    )


@_safe
def record_benchmark_delete(session: Session, bm: Any) -> None:
    audit.record(
        session, project_id=bm.project_id, entity_type="benchmark", entity_id=bm.id, action="delete",
        summary=f"Deleted the manual takeoff {_quoted(bm.name)} ({bm.filename})",
        before={"name": bm.name, "filename": bm.filename},
    )


# ------------------------------------------------------------------ user accounts

#: How a role reads in a history sentence (the UI labels the viewer role "View only").
ROLE_WORDS = {"admin": "an admin", "estimator": "an estimator", "viewer": "a view-only user"}
ROLE_NAMES = {"admin": "admin", "estimator": "estimator", "viewer": "view-only"}


def user_state(user: Any) -> dict[str, Any]:
    """What the history keeps of an account (never its password)."""
    return {"name": user.name, "email": user.email, "role": user.role, "active": bool(user.active)}


#: Who made an account change done on the server, not in the app.
SERVER_SETTINGS = audit.Actor(None, "Server (ADMIN_EMAIL)")
SERVER_COMMAND_LINE = audit.Actor(None, "Server command line")


@_safe
def record_user_create(session: Session, user: Any, *, temporary: bool, actor: Optional[audit.Actor] = None,
                       how: Optional[str] = None) -> None:
    how = how or ("a temporary password" if temporary else "a password set by the admin")
    audit.record(
        session, project_id=None, entity_type="user", entity_id=user.id, action="create",
        summary=f"Added {user.name} ({user.email}) as {ROLE_WORDS.get(user.role, user.role)}, with {how}",
        after=user_state(user), actor=actor,
    )


@_safe
def record_first_admin(session: Session, user: Any, *, source: str) -> None:
    """The first admin account: made on the first-run page (``source="setup"``, by the person
    themselves) or from ``ADMIN_EMAIL`` / ``ADMIN_PASSWORD`` when the server started ("env")."""
    if source == "setup":
        summary, actor = f"{user.name} created the first admin account ({user.email}) on the first-run page", _self(user)
    else:
        summary = (f"Created the first admin account for {user.name} ({user.email}) from ADMIN_EMAIL / "
                   "ADMIN_PASSWORD in the server settings")
        actor = SERVER_SETTINGS
    audit.record(
        session, project_id=None, entity_type="user", entity_id=user.id, action="create",
        summary=summary, after=user_state(user), actor=actor,
    )


@_safe
def record_password_change(session: Session, user: Any, *, chosen_after_reset: bool) -> None:
    """A user changed their own password (Change password…, or the new one asked for after a
    temporary or too-weak password)."""
    summary = (f"{user.name} chose a new password" if chosen_after_reset
               else f"{user.name} changed their password; other devices signed out")
    audit.record(
        session, project_id=None, entity_type="user", entity_id=user.id, action="update",
        summary=summary, after={"password_changed": True}, actor=_self(user),
    )


@_safe
def record_user_update(
    session: Session, user: Any, before: Mapping[str, Any], *, password_reset: bool = False, temporary: bool = False,
    actor: Optional[audit.Actor] = None,
) -> None:
    after = user_state(user)
    old, new = audit.diff(before, after)
    name = before.get("name") or user.name
    if "active" in new and len(new) == 1 and not password_reset:
        action = "reactivate" if new["active"] else "deactivate"
        summary = (
            f"Reactivated {name}'s account" if new["active"]
            else f"Deactivated {name}'s account (signed out everywhere; kept for the history)"
        )
        audit.record(
            session, project_id=None, entity_type="user", entity_id=user.id, action=action,
            summary=summary, before=old, after=new, actor=actor,
        )
        return
    parts: list[str] = []
    if "name" in new:
        parts.append(f"renamed to {new['name']}")
    if "role" in new:
        parts.append(f"role {ROLE_NAMES.get(old.get('role'), old.get('role'))} → {ROLE_NAMES.get(new['role'], new['role'])}")
    if "active" in new:
        parts.append("reactivated" if new["active"] else "deactivated")
    if password_reset:
        parts.append(
            "password reset to a temporary one" if temporary else "password reset by the admin"
        )
        new = {**new, "password_reset": True}
    if not parts:
        return
    if len(parts) == 1 and "role" in new:
        summary = f"Changed {name}'s role from {ROLE_NAMES.get(old.get('role'))} to {ROLE_NAMES.get(new['role'])}"
    elif len(parts) == 1 and "name" in new:
        summary = f"Renamed {name} to {new['name']}"
    elif len(parts) == 1 and password_reset:
        summary = f"Reset {name}'s password (signed out everywhere; a new password must be chosen at the next sign-in)"
    else:
        summary = f"Updated {name}'s account: {', '.join(parts)}"
    audit.record(
        session, project_id=None, entity_type="user", entity_id=user.id, action="update",
        summary=summary, before=old or None, after=new or None, actor=actor,
    )


# ------------------------------------------------------------------ sign-in activity

#: Actions of sign-in activity (``entity_type="user"``); the other user actions are account changes.
SIGN_IN_ACTIONS: tuple[str, ...] = ("sign_in", "sign_out", "sign_in_failed", "lock")


def _client(ip: Optional[str], user_agent: Optional[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if ip:
        out["ip"] = str(ip)[:64]
    if user_agent:
        out["user_agent"] = str(user_agent)[:300]
    return out


def _self(user: Any) -> audit.Actor:
    return audit.actor_from_user(user)


@_safe
def record_sign_in(session: Session, user: Any, *, ip: Optional[str], user_agent: Optional[str]) -> None:
    audit.record(
        session, project_id=None, entity_type="user", entity_id=user.id, action="sign_in",
        summary=f"{user.name} signed in", after=_client(ip, user_agent) or None, actor=_self(user),
    )


@_safe
def record_sign_out(session: Session, user: Any) -> None:
    audit.record(
        session, project_id=None, entity_type="user", entity_id=user.id, action="sign_out",
        summary=f"{user.name} signed out", actor=_self(user),
    )


#: A deactivated account's right password gets one *Failed sign-in* line per this many minutes:
#: those attempts never lock the account, so each one would otherwise add a line.
DEACTIVATED_REPEAT_MINUTES = 15


def _deactivated_failure_recorded_since(session: Session, user_id: str, minutes: int) -> bool:
    from datetime import timedelta

    from sqlalchemy import select

    from app.models import utcnow
    from app.models_audit import AuditEvent

    since = utcnow() - timedelta(minutes=minutes)
    rows = session.scalars(
        select(AuditEvent.after).where(
            AuditEvent.entity_type == "user", AuditEvent.entity_id == user_id,
            AuditEvent.action == "sign_in_failed", AuditEvent.created_at >= since,
        )
    ).all()
    return any((after or {}).get("reason") == "deactivated" for after in rows)


@_safe
def record_sign_in_failed(session: Session, user: Any, *, ip: Optional[str], user_agent: Optional[str],
                          deactivated: bool = False) -> None:
    """A failed sign-in to an existing account. For a deactivated account (the right password:
    a wrong one counts toward the lockout as usual) at most one line per
    :data:`DEACTIVATED_REPEAT_MINUTES`, so repeated tries cannot pad the Activity log."""
    if deactivated and _deactivated_failure_recorded_since(session, user.id, DEACTIVATED_REPEAT_MINUTES):
        log.info("Repeated sign-in to deactivated account %s not recorded again", user.id)
        return
    why = "the account is deactivated" if deactivated else "wrong password"
    audit.record(
        session, project_id=None, entity_type="user", entity_id=user.id, action="sign_in_failed",
        summary=f"Failed sign-in to {user.name}'s account ({why})",
        after={**_client(ip, user_agent), "reason": "deactivated" if deactivated else "wrong_password"},
        actor=audit.UNKNOWN,
    )


@_safe
def record_lockout(session: Session, user: Any, *, ip: Optional[str], user_agent: Optional[str], minutes: int) -> None:
    audit.record(
        session, project_id=None, entity_type="user", entity_id=user.id, action="lock",
        summary=f"Locked {user.name}'s account for {audit.plural(minutes, 'minute')} after repeated failed sign-ins",
        after={**_client(ip, user_agent), "locked_minutes": minutes}, actor=audit.UNKNOWN,
    )


# ------------------------------------------------------------------ deleted projects

def project_contents(session: Session, project_id: str) -> dict[str, int]:
    """What a project holds, counted before it is deleted (for its deletion event)."""
    from sqlalchemy import func, select

    from app.models import Document, Fitting, Fixture, Pipe, Sheet
    from app.models_audit import AuditEvent
    from app.models_benchmark import Benchmark

    def count(model: Any, *where: Any) -> int:
        return int(session.scalar(select(func.count()).select_from(model).where(*where)) or 0)

    in_project = Sheet.project_id == project_id
    return {
        "drawing_sets": count(Document, Document.project_id == project_id),
        "sheets": count(Sheet, in_project),
        "pipes": count(Pipe, Pipe.sheet_id.in_(select(Sheet.id).where(in_project))),
        "fittings": count(Fitting, Fitting.sheet_id.in_(select(Sheet.id).where(in_project))),
        "fixtures": count(Fixture, Fixture.sheet_id.in_(select(Sheet.id).where(in_project))),
        "manual_takeoffs": count(Benchmark, Benchmark.project_id == project_id),
        "history_events": count(AuditEvent, AuditEvent.project_id == project_id),
    }


_CONTENT_WORDS = (
    ("drawing_sets", "drawing set"), ("sheets", "sheet"), ("pipes", "pipe"), ("fittings", "fitting"),
    ("fixtures", "fixture"), ("manual_takeoffs", "manual takeoff"),
)


@_safe
def record_project_delete(session: Session, project: Any, contents: Mapping[str, int]) -> None:
    """Install-wide (no ``project_id``), so it survives the project's own history."""
    held = [audit.plural(int(contents.get(key) or 0), word) for key, word in _CONTENT_WORDS if contents.get(key)]
    client = f" (client {_quoted(project.client)})" if project.client else ""
    summary = f"Deleted the project {_quoted(project.name)}{client}"
    summary += f" with {audit.join_words(held)}" if held else " (it was empty)"
    created = getattr(project, "created_at", None)
    audit.record(
        session, project_id=None, entity_type="project", entity_id=project.id, action="delete",
        summary=summary,
        before={
            "name": project.name, "client": project.client,
            "created_at": created.isoformat() if created is not None else None,
            **{k: int(v) for k, v in contents.items()},
        },
    )
