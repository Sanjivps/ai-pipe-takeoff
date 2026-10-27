"""Change history (audit trail): who changed what, when, in plain sentences.

Every service that changes a project calls :func:`record` in the same session as the
change, so the event commits (or rolls back) together with it. Recording never breaks the
estimator's edit: building an event that fails is logged and skipped.

The actor comes from the request (``request.state.user``, set by the sign-in layer: it has
``id``, ``name``, ``email``, ``role``); the API's session dependency binds the request to
the session (:func:`bind_request`). Without a signed-in user the actor is
"Unknown user"; background analysis jobs record as "System" (or as the person who asked
for a re-analysis).

Summaries are written for estimators: ``Changed 2" Vent pipe to 3"``, ``Deleted 4
fittings``, ``Set scale of P1.0A to 1/4" = 1'-0"``. ``before`` / ``after`` hold compact
field diffs (changed fields only).
"""
from __future__ import annotations

import json
import logging
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Optional

from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app import systems
from app.models import Fitting, Fixture, Pipe, Sheet
from app.models_audit import AuditEvent, AuditEventItem
from app.sheet_labels import unnumbered_sheet_label

log = logging.getLogger(__name__)

REQUEST_KEY = "audit_request"
ACTOR_KEY = "audit_actor"
#: Per-item before values kept on a bulk event (the item links themselves are never capped).
MAX_ITEM_DETAILS = 200


# --------------------------------------------------------------------------- actor

@dataclass(frozen=True)
class Actor:
    id: Optional[str]
    name: str
    role: Optional[str] = None


SYSTEM = Actor(None, "System")
UNKNOWN = Actor(None, "Unknown user")


def actor_from_user(user: Any) -> Actor:
    """The actor for a signed-in user object (``None`` -> "Unknown user")."""
    if user is None:
        return UNKNOWN
    uid = getattr(user, "id", None)
    name = (getattr(user, "name", None) or "").strip() or (getattr(user, "email", None) or "").strip()
    return Actor(
        id=None if uid is None else str(uid)[:64],
        name=(name or UNKNOWN.name)[:200],
        role=getattr(user, "role", None),
    )


def request_user(request: Any) -> Any:
    state = getattr(request, "state", None)
    return getattr(state, "user", None) if state is not None else None


def bind_request(session: Session, request: Any) -> None:
    """Attribute this session's events to the request's user (read lazily at record time)."""
    session.info[REQUEST_KEY] = request


def bind_actor(session: Session, actor: Actor) -> None:
    session.info[ACTOR_KEY] = actor


def current_actor(session: Session) -> Actor:
    actor = session.info.get(ACTOR_KEY)
    if isinstance(actor, Actor):
        return actor
    request = session.info.get(REQUEST_KEY)
    if request is not None:
        return actor_from_user(request_user(request))
    return UNKNOWN


# -------------------------------------------------------------------------- record

def _jsonable(value: Any) -> Any:
    if value is None:
        return None
    return json.loads(json.dumps(value, default=str, allow_nan=False))


def sheet_label(sheet: Optional[Sheet]) -> Optional[str]:
    if sheet is None:
        return None
    number = (sheet.sheet_number or "").strip()
    return number or unnumbered_sheet_label(sheet.page_index)


#: database URL -> whether ``audit_events.project_id`` takes NULL (install-wide events).
_install_wide_ok: dict[str, bool] = {}


def _install_wide_events_supported(session: Session) -> bool:
    """A database created before account events existed has ``project_id NOT NULL``: such
    events are then skipped (logged) rather than failing the admin's change at commit."""
    bind = session.get_bind()
    key = str(getattr(bind, "url", bind))
    if key not in _install_wide_ok:
        try:
            cols = {c["name"]: c for c in inspect(bind).get_columns("audit_events")}
            _install_wide_ok[key] = bool(cols.get("project_id", {}).get("nullable", True))
        except Exception:
            _install_wide_ok[key] = False
        if not _install_wide_ok[key]:
            log.warning(
                "Account changes are not recorded in the history: this database's audit_events.project_id "
                "does not accept NULL (created by an older version). Upgrade the database to record them."
            )
    return _install_wide_ok[key]


def record(
    session: Session,
    *,
    project_id: Optional[str],
    entity_type: str,
    action: str,
    summary: str,
    sheet: Optional[Sheet] = None,
    sheet_id: Optional[str] = None,
    entity_id: Optional[str] = None,
    before: Optional[Mapping[str, Any]] = None,
    after: Optional[Mapping[str, Any]] = None,
    items: Iterable[tuple[str, str, Optional[str]]] = (),
    actor: Optional[Actor] = None,
) -> Optional[AuditEvent]:
    """Add one history event to ``session`` (committed with the caller's change).

    ``project_id`` is ``None`` only for install-wide events (user accounts).
    ``items`` are ``(kind, id, sheet_id)`` of every item a multi-item action touched.
    Returns the event, or ``None`` when it could not be built (logged, never raised).
    """
    try:
        if project_id is None and not _install_wide_events_supported(session):
            return None
        who = actor or current_actor(session)
        refs = list(dict.fromkeys((str(k), str(i), s) for k, i, s in items))
        event = AuditEvent(
            project_id=project_id,
            sheet_id=sheet.id if sheet is not None else sheet_id,
            sheet_label=(sheet_label(sheet) or None) if sheet is not None else None,
            entity_type=entity_type,
            entity_id=entity_id,
            action=action,
            summary=str(summary)[:2000],
            before=_jsonable(dict(before)) if before else None,
            after=_jsonable(dict(after)) if after else None,
            item_count=len(refs),
            actor_id=who.id,
            actor_name=who.name or UNKNOWN.name,
        )
        seen: set[str] = set()
        for kind, item_id, item_sheet in refs:
            if item_id in seen:
                continue
            seen.add(item_id)
            event.items.append(AuditEventItem(entity_id=item_id, sheet_id=item_sheet, kind=kind))
        session.add(event)
        return event
    except Exception:  # history must never break the estimator's edit
        log.warning("Could not record history event (%s %s)", entity_type, action, exc_info=True)
        return None


# ----------------------------------------------------------------------- snapshots

def _round(v: Any, digits: int = 2) -> Any:
    if isinstance(v, float):
        return round(v, digits) if math.isfinite(v) else None
    return v


def _points(pts: Any) -> list[list[float]]:
    return [[_round(float(c)) for c in p] for p in (pts or [])]


def pipe_state(p: Pipe) -> dict[str, Any]:
    return {
        "system": p.system,
        "size_in": p.size_in,
        "existing": bool(p.existing),
        "material": p.material,
        "notes": p.notes,
        "status": p.status,
        "length_ft": _round(p.length_ft),
        "points": _points(p.points),
    }


def fitting_state(f: Fitting) -> dict[str, Any]:
    return {
        "type": f.type,
        "system": f.system,
        "size_in": f.size_in,
        "size2_in": f.size2_in,
        "existing": bool(f.existing),
        "status": f.status,
        "x": _round(f.x),
        "y": _round(f.y),
        # component tag / riser facts (only when set, so older events compare cleanly)
        **{k: v for k, v in (("tag", (getattr(f, "meta", None) or {}).get("tag")),
                             ("riser", (getattr(f, "meta", None) or {}).get("riser"))) if v},
    }


def fixture_state(fx: Fixture) -> dict[str, Any]:
    return {
        "type": fx.type,
        "tag": fx.tag,
        "status": fx.status,
        "bbox": [_round(float(c)) for c in (fx.bbox or [])],
    }


STATE = {"pipe": pipe_state, "fitting": fitting_state, "fixture": fixture_state}


def state_of(kind: str, item: Any) -> dict[str, Any]:
    return STATE[kind](item)


def diff(before: Mapping[str, Any], after: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The fields that changed: (old values, new values)."""
    keys = [k for k in after if before.get(k) != after.get(k)]
    return {k: before.get(k) for k in keys}, {k: after.get(k) for k in keys}


# ---------------------------------------------------------------------- sentences

def plural(n: int, word: str, many: Optional[str] = None) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {many or word + 's'}"


def join_words(parts: Sequence[str]) -> str:
    parts = [p for p in parts if p]
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def counts_phrase(counts: Mapping[str, int]) -> str:
    """'3 pipes and 2 fittings'."""
    words = {"pipe": "pipe", "fitting": "fitting", "fixture": "fixture"}
    return join_words([plural(n, words[k]) for k, n in counts.items() if n])


def system_name(code: Optional[str]) -> Optional[str]:
    code = (code or "").strip().upper()
    if not code or code == "UNKNOWN":
        return None
    s = systems.SYSTEMS.get(code)
    return s.name if s else code


def size_text(size: Any) -> Optional[str]:
    try:
        return systems.size_label(None if size is None else float(size))
    except (TypeError, ValueError):
        return None


def fitting_type_name(code: Optional[str]) -> str:
    name = systems.FITTING_TYPES.get(code or "") or (code or "fitting").replace("_", " ")
    return name[0].lower() + name[1:] if name and not name[0].isdigit() else name


def fixture_type_name(code: Optional[str]) -> str:
    f = systems.FIXTURE_TYPES.get(code or "")
    name = f.name if f else (code or "fixture").replace("_", " ")
    return name.lower()


def feet(v: Any) -> Optional[str]:
    return None if v is None else f"{float(v):,.1f} LF"


def pipe_phrase(d: Mapping[str, Any]) -> str:
    """'2" Vent pipe', 'existing 4" Sanitary / Waste pipe', 'unsized pipe'."""
    words = []
    if d.get("existing"):
        words.append("existing")
    size = size_text(d.get("size_in"))
    words.append(size or "unsized")
    sys_ = system_name(d.get("system"))
    if sys_:
        words.append(sys_)
    words.append("pipe")
    return " ".join(words)


def _sizes(d: Mapping[str, Any]) -> str:
    return " x ".join(s for s in (size_text(d.get("size_in")), size_text(d.get("size2_in"))) if s)


def fitting_phrase(d: Mapping[str, Any]) -> str:
    """'4" x 2" Sanitary / Waste tee'."""
    words = []
    if d.get("existing"):
        words.append("existing")
    sizes = _sizes(d)
    if sizes:
        words.append(sizes)
    sys_ = system_name(d.get("system"))
    if sys_:
        words.append(sys_)
    words.append(fitting_type_name(d.get("type")))
    return " ".join(words)


def fixture_phrase(d: Mapping[str, Any]) -> str:
    """'water closet (WC-1)'."""
    name = fixture_type_name(d.get("type"))
    tag = (d.get("tag") or "").strip()
    return f"{name} ({tag})" if tag else name


PHRASE = {"pipe": pipe_phrase, "fitting": fitting_phrase, "fixture": fixture_phrase}


def item_phrase(kind: str, d: Mapping[str, Any]) -> str:
    return PHRASE[kind](d)


def created_summary(kind: str, d: Mapping[str, Any]) -> str:
    if kind == "pipe":
        length = feet(d.get("length_ft"))
        return f"Drew {pipe_phrase(d)}" + (f" ({length})" if length else "")
    return f"Added {item_phrase(kind, d)}"


def deleted_summary(kind: str, d: Mapping[str, Any]) -> str:
    if kind == "pipe":
        length = feet(d.get("length_ft"))
        return f"Deleted {pipe_phrase(d)}" + (f" ({length})" if length else "")
    return f"Deleted {item_phrase(kind, d)}"


def restored_summary(kind: str, d: Mapping[str, Any]) -> str:
    if kind == "pipe":
        length = feet(d.get("length_ft"))
        return f"Restored {pipe_phrase(d)}" + (f" ({length})" if length else "")
    return f"Restored {item_phrase(kind, d)}"


_DESCRIPTIVE = {
    "pipe": {"size_in", "system"},
    "fitting": {"type", "system", "size_in", "size2_in"},
    "fixture": {"type", "tag"},
}
_GEOMETRY = {"pipe": {"points"}, "fitting": {"x", "y"}, "fixture": {"bbox"}}


def _clause(kind: str, key: str, b: Mapping[str, Any], a: Mapping[str, Any]) -> Optional[str]:
    old, new = b.get(key), a.get(key)
    if key in ("size_in", "size2_in"):
        label = "size" if key == "size_in" else "branch size"
        return f"{label} {size_text(old) or 'none'} → {size_text(new) or 'none'}"
    if key == "system":
        return f"system {system_name(old) or 'none'} → {system_name(new) or 'none'}"
    if key == "type":
        name = fitting_type_name if kind == "fitting" else fixture_type_name
        return f"type {name(old)} → {name(new)}"
    if key == "tag":
        return f"tag {old or 'none'} → {new or 'none'}"
    if key == "existing":
        return "marked existing" if new else "marked new work"
    if key == "material":
        return f"material → {new}" if new else "material override cleared"
    if key == "notes":
        return "note edited"
    if key == "points":
        lengths = (feet(b.get("length_ft")), feet(a.get("length_ft")))
        return f"redrawn ({lengths[0]} → {lengths[1]})" if all(lengths) and lengths[0] != lengths[1] else "redrawn"
    if key in ("x", "y", "bbox"):
        return "moved"
    if key == "status":
        return "verified" if new == "verified" else None
    if key == "riser":
        return ", ".join(riser_changes(old, new)) or None
    return None


# The detail row's words (ITEM_STATUS in frontend/src/lib/systems.ts), never the raw status code.
_STATUS_WORD = {"auto": "detected", "edited": "edited", "verified": "verified"}


def _riser_value(key: str, v: Any) -> str:
    if key == "length_ft":
        return "the job's heights" if v is None else f"{float(v):g} ft"
    if key in ("bottom_level", "top_level"):
        return v or "automatic"
    if key == "direction":
        return {"up": "up", "down": "down", "both": "up and down"}.get(v, "not stated")
    if key == "roof":
        return "to the roof" if v else "not to the roof"
    return v or "not set"


#: The riser facts an estimator edits (frontend RiserFields / DropFields), in sentence order.
_RISER_WORDS = {"length_ft": "vertical length", "direction": "direction", "level": "level of this plan",
                "bottom_level": "from level", "top_level": "to level", "roof": "roof", "material": "material"}


def riser_changes(b: Any, a: Any) -> list[str]:
    """The riser facts that changed: ['vertical length → 9 ft', 'direction → up']."""
    rb = b if isinstance(b, Mapping) else {}
    ra = a if isinstance(a, Mapping) else {}
    return [f"{word} → {_riser_value(k, ra.get(k))}" for k, word in _RISER_WORDS.items() if rb.get(k) != ra.get(k)]


def _riser_summary(subject: str, b: Any, a: Any) -> str:
    """'Set the vertical length of 3/4" Condensate Drain riser (vertical pipe) to 9 ft', and so on."""
    rb = b if isinstance(b, Mapping) else {}
    ra = a if isinstance(a, Mapping) else {}
    changed = {k for k in _RISER_WORDS if rb.get(k) != ra.get(k)}
    if changed == {"length_ft"}:
        if ra.get("length_ft") is None:
            return f"Cleared the vertical length of {subject}: it uses the job's heights and levels again"
        return f"Set the vertical length of {subject} to {_riser_value('length_ft', ra.get('length_ft'))}"
    if changed and changed <= {"bottom_level", "top_level"}:
        return (f"Changed the levels of {subject} to {_riser_value('bottom_level', ra.get('bottom_level'))} → "
                f"{_riser_value('top_level', ra.get('top_level'))}")
    if changed == {"level"}:
        return f"Set the level of the plan for {subject} to {_riser_value('level', ra.get('level'))}"
    if changed == {"direction"}:
        return f"Set the direction of {subject} to {_riser_value('direction', ra.get('direction'))}"
    parts = riser_changes(rb, ra)
    return f"Edited {subject}: {', '.join(parts)}" if parts else f"Edited the riser facts of {subject}"


def updated_summary(kind: str, b: Mapping[str, Any], a: Mapping[str, Any]) -> str:
    """One sentence for a single-item edit; ``b`` / ``a`` are full states before / after."""
    _, changed = diff(b, a)
    keys = set(changed) - {"status", "length_ft"}
    subject = item_phrase(kind, b)
    if not keys:
        new, old = a.get("status"), b.get("status")
        if new == "verified":
            return f"Verified {subject}"
        if old == "verified":
            return f"Undid verification of {subject}"
        return f"Marked {subject} as {_STATUS_WORD.get(new, 'edited')}"
    if kind == "pipe" and keys <= {"size_in", "system"}:
        if "size_in" in keys and a.get("size_in") is None and keys == {"size_in"}:
            return f"Cleared the size of {subject}"
        target = " ".join(
            t for t in (
                size_text(a.get("size_in")) if "size_in" in keys else None,
                (system_name(a.get("system")) or "no system") if "system" in keys else None,
            ) if t
        )
        return f"Changed {subject} to {target}"
    if keys <= _DESCRIPTIVE[kind]:
        return f"Changed {subject} to {item_phrase(kind, a)}"
    if keys == {"existing"}:
        return f"Marked {subject} as {'existing' if a.get('existing') else 'new work'}"
    if keys <= _GEOMETRY[kind]:
        if kind == "pipe":
            old, new = feet(b.get("length_ft")), feet(a.get("length_ft"))
            return f"Redrew {subject}" + (f" ({old} → {new})" if old and new and old != new else "")
        return f"Moved {subject}"
    if kind == "pipe" and keys == {"material"}:
        if a.get("material"):
            return f"Set the material of {subject} to {a.get('material')}"
        return f"Cleared the material override of {subject}"
    if kind == "pipe" and keys == {"notes"}:
        return f"Edited the note on {subject}"
    if kind == "fitting" and keys == {"riser"}:
        return _riser_summary(subject, b.get("riser"), a.get("riser"))
    order = ["size_in", "size2_in", "system", "type", "tag", "riser", "existing", "material", "notes", "points", "bbox",
             "x", "y"]
    clauses = list(dict.fromkeys(c for k in order if k in keys and (c := _clause(kind, k, b, a))))
    return f"Edited {subject}: {', '.join(clauses)}" if clauses else f"Edited {subject}"


def followed_suffix(n: int) -> str:
    """Appended when detected fittings were re-derived from an edited pipe, as a clause of
    its own: 'Drew 2" Sanitary / Waste pipe (49.5 LF); 1 fitting updated to match' (the
    summary may already end in brackets)."""
    if n <= 0:
        return ""
    return f"; {plural(n, 'fitting')} updated to match"


__all__ = [
    "Actor",
    "SYSTEM",
    "UNKNOWN",
    "actor_from_user",
    "bind_actor",
    "bind_request",
    "counts_phrase",
    "created_summary",
    "current_actor",
    "deleted_summary",
    "diff",
    "record",
    "sheet_label",
    "state_of",
    "updated_summary",
]
