"""Create / update / delete takeoff items (pipes, fittings, fixtures) from estimator input."""
from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import systems
from app.models import Fitting, Fixture, Pipe, Sheet, new_id
from app.models_audit import AuditEvent, AuditEventItem
from app.schemas import (
    BulkItems,
    ItemsRestore,
    FittingCreate,
    FittingUpdate,
    FixtureCreate,
    FixtureUpdate,
    PipeCreate,
    PipeUpdate,
)
from app.services import audit, fitting_sync, persistence, risers, validation
from app.services.errors import InvalidInput
from app.services.geometry import view_for_bbox, view_for_points
from app.services.scales import ScaleResolver
from app.takeoff.compute import blocking_review

MANUAL_STATUS = "edited"  # items the estimator created by hand count as reviewed


def _missing(kind: str, item: Any) -> list[str]:
    """What keeps an item from being verified (the viewer's rule, ``blockingReasons``): a
    pipe needs a size, a pipe or fitting a system."""
    if not blocking_review(kind, item):
        return []
    out = []
    system = getattr(item, "system", None)
    if not system or str(system).upper() == "UNKNOWN":
        out.append("system")
    if kind == "pipe" and getattr(item, "size_in", None) is None:
        out.append("size")
    return out


def _check_verifiable(kind: str, items: list[Any], *, single: bool = True) -> None:
    """Refuse to mark incomplete items verified, in the viewer's words: "Set a size before
    you verify this pipe." for one item (``single``), "2 pipes need a system first." for a
    selection. ("Verified" means complete: the takeoff would still flag them.)"""
    blocked = [m for m in (_missing(kind, i) for i in items) if m]
    if not blocked:
        return
    if single and len(blocked) == 1:
        what = "a system and a size" if len(blocked[0]) > 1 else f"a {blocked[0][0]}"
        raise InvalidInput(f"Set {what} before you verify this {kind}.")
    reasons = {r for m in blocked for r in m}
    need = "a system or size" if len(reasons) > 1 else f"a {next(iter(reasons))}"
    n = len(blocked)
    raise InvalidInput(f"{n} {kind}{'' if n == 1 else 's'} {'needs' if n == 1 else 'need'} {need} first.")


def _text(v: Any, limit: int) -> Any:
    return None if v is None else validation.clean_text(str(v))[:limit]


def _page(sheet: Sheet) -> tuple[float, float]:
    return (float(sheet.width or 0.0), float(sheet.height or 0.0))


# -------------------------------------------------------------------------- pipes

def create_pipe(session: Session, sheet: Sheet, body: PipeCreate) -> Pipe:
    pts = validation.points(body.points, page=_page(sheet))
    view_id = view_for_points(pts, sheet.views or [])
    pipe = Pipe(
        id=new_id(),  # known before the flush: the history event refers to it
        sheet_id=sheet.id,
        points=[list(p) for p in pts],
        system=validation.system_code(body.system),
        size_in=validation.snap_size(body.size_in),
        existing=body.existing,
        material=_text(body.material, 200),
        notes=body.notes,
        view_id=view_id,
        confidence=1.0,
        source="manual",
        status=MANUAL_STATUS,
        length_ft=ScaleResolver.for_sheet(sheet).length_ft(pts, view_id),
    )
    session.add(pipe)
    # A pipe drawn onto a detected joint (or re-created by undo) re-derives its fittings.
    followed = fitting_sync.resync_fittings(session, sheet, [pipe.points])
    _record_create(session, sheet, "pipe", pipe, followed)
    return pipe


def delete_pipe(session: Session, pipe: Pipe) -> None:
    """Delete a pipe; the auto fittings it joined are re-derived from the remaining pipes."""
    sheet, points = pipe.sheet, list(pipe.points or [])
    before = audit.state_of("pipe", pipe)
    session.delete(pipe)
    followed = fitting_sync.resync_fittings(session, sheet, [points])
    _record_delete(session, sheet, "pipe", pipe.id, before, followed)


def delete_fitting(session: Session, fitting: Fitting) -> None:
    sheet, before = fitting.sheet, audit.state_of("fitting", fitting)
    session.delete(fitting)
    _record_delete(session, sheet, "fitting", fitting.id, before)


def delete_fixture(session: Session, fixture: Fixture) -> None:
    sheet, before = fixture.sheet, audit.state_of("fixture", fixture)
    session.delete(fixture)
    _record_delete(session, sheet, "fixture", fixture.id, before)


def update_pipe(session: Session, pipe: Pipe, body: PipeUpdate) -> Pipe:
    data = body.model_dump(exclude_unset=True)
    old_points = list(pipe.points or [])
    before = audit.state_of("pipe", pipe)
    if "points" in data:
        if data["points"] is None:
            raise InvalidInput("points cannot be null")
        sheet = pipe.sheet
        pts = validation.points(data["points"], page=_page(sheet))
        pipe.points = [list(p) for p in pts]
        pipe.view_id = view_for_points(pts, sheet.views or []) if sheet.views else pipe.view_id
        pipe.length_ft = ScaleResolver.for_sheet(sheet).length_ft(pts, pipe.view_id)
    if "system" in data:
        pipe.system = validation.system_code(data["system"] or "UNKNOWN")
    if "size_in" in data:
        pipe.size_in = validation.snap_size(data["size_in"])
    if "existing" in data and data["existing"] is not None:
        pipe.existing = bool(data["existing"])
    if "material" in data:
        pipe.material = _text(data["material"], 200)
    if "notes" in data:
        pipe.notes = data["notes"]
    if data.get("status") == "verified":
        _check_verifiable("pipe", [pipe])
    pipe.status = data.get("status") or "edited"
    followed = 0
    if any(k in data for k in ("points", "system", "size_in", "existing")):
        # Untouched auto fittings on this pipe follow the correction (old and new geometry).
        followed = fitting_sync.resync_fittings(session, pipe.sheet, [old_points, pipe.points])
    _record_update(session, pipe.sheet, "pipe", pipe, before, followed)
    return pipe


# ----------------------------------------------------------------------- fittings

def create_fitting(session: Session, sheet: Sheet, body: FittingCreate) -> Fitting:
    validation.points([(body.x, body.y)], min_points=1, page=_page(sheet))
    fitting = Fitting(
        id=new_id(),  # known before the flush: the history event refers to it
        sheet_id=sheet.id,
        x=float(body.x),
        y=float(body.y),
        type=validation.fitting_type(body.type),
        system=validation.system_code(body.system),
        size_in=validation.snap_size(body.size_in),
        size2_in=validation.snap_size(body.size2_in),
        existing=bool(body.existing),
        view_id=view_for_points([(body.x, body.y)], sheet.views or []),
        confidence=1.0,
        source="manual",
        status=MANUAL_STATUS,
        meta={},
    )
    risers.apply_fitting_meta(fitting, body.model_dump(include={"tag", "riser"}, exclude_unset=True))
    session.add(fitting)
    _record_create(session, sheet, "fitting", fitting)
    return fitting


def update_fitting(session: Session, fitting: Fitting, body: FittingUpdate) -> Fitting:
    data = body.model_dump(exclude_unset=True)
    before = audit.state_of("fitting", fitting)
    if "x" in data or "y" in data:
        x = data.get("x", fitting.x)
        y = data.get("y", fitting.y)
        if x is None or y is None:
            raise InvalidInput("x / y cannot be null")
        validation.points([(x, y)], min_points=1, page=_page(fitting.sheet))
        fitting.x, fitting.y = float(x), float(y)
        views = fitting.sheet.views or []
        if views:
            fitting.view_id = view_for_points([(x, y)], views)
    if "type" in data:
        fitting.type = validation.fitting_type(data["type"] or "")
    if "system" in data:
        fitting.system = validation.system_code(data["system"] or "UNKNOWN")
    if "size_in" in data:
        fitting.size_in = validation.snap_size(data["size_in"])
    if "size2_in" in data:
        fitting.size2_in = validation.snap_size(data["size2_in"])
    if data.get("existing") is not None:
        fitting.existing = bool(data["existing"])
    if "tag" in data or "riser" in data:  # component tag / riser facts (app.services.risers)
        risers.apply_fitting_meta(fitting, {k: data[k] for k in ("tag", "riser") if k in data})
    if data.get("status") == "verified":
        _check_verifiable("fitting", [fitting])
    fitting.status = data.get("status") or "edited"
    _record_update(session, fitting.sheet, "fitting", fitting, before)
    return fitting


# ----------------------------------------------------------------------- fixtures

def _fixture_tag(tag: Any) -> Any:
    text = None if tag is None else validation.clean_text(str(tag)).strip()
    return text.upper()[:50] if text else None


def create_fixture(
    session: Session, sheet: Sheet, body: FixtureCreate, *, confidence: float = 1.0, record: bool = True
) -> Fixture:
    bbox = validation.bbox(body.bbox, page=_page(sheet))
    ftype = validation.fixture_type(body.type)
    fixture = Fixture(
        id=new_id(),  # known before the flush: the history event refers to it
        sheet_id=sheet.id,
        bbox=list(bbox),
        type=ftype,
        tag=_fixture_tag(body.tag),
        system=None,
        view_id=view_for_bbox(bbox, sheet.views or []),
        confidence=confidence,
        source="manual",
        status=MANUAL_STATUS,
        meta={},
    )
    session.add(fixture)
    if record:  # count-by-example records one event for all its matches
        _record_create(session, sheet, "fixture", fixture)
    return fixture


def update_fixture(session: Session, fixture: Fixture, body: FixtureUpdate) -> Fixture:
    data = body.model_dump(exclude_unset=True)
    before = audit.state_of("fixture", fixture)
    if "bbox" in data:
        if data["bbox"] is None:
            raise InvalidInput("bbox cannot be null")
        bbox = validation.bbox(data["bbox"], page=_page(fixture.sheet))
        fixture.bbox = list(bbox)
        views = fixture.sheet.views or []
        if views:
            fixture.view_id = view_for_bbox(bbox, views)
    if "type" in data:
        fixture.type = validation.fixture_type(data["type"] or "")
    if "tag" in data:
        fixture.tag = _fixture_tag(data["tag"])
    fixture.status = data.get("status") or "edited"
    _record_update(session, fixture.sheet, "fixture", fixture, before)
    return fixture


# ------------------------------------------------------------------------ history

def _record_create(session: Session, sheet: Sheet, kind: str, item: Any, followed: int = 0) -> None:
    state = audit.state_of(kind, item)
    audit.record(
        session, project_id=sheet.project_id, sheet=sheet, entity_type=kind, entity_id=item.id, action="create",
        summary=audit.created_summary(kind, state) + audit.followed_suffix(followed), after=state,
    )


def _record_delete(session: Session, sheet: Sheet, kind: str, item_id: str, before: dict, followed: int = 0) -> None:
    audit.record(
        session, project_id=sheet.project_id, sheet=sheet, entity_type=kind, entity_id=item_id, action="delete",
        summary=audit.deleted_summary(kind, before) + audit.followed_suffix(followed), before=before,
    )


def _record_update(session: Session, sheet: Sheet, kind: str, item: Any, before: dict, followed: int = 0) -> None:
    after = audit.state_of(kind, item)
    old, new = audit.diff(before, after)
    if not old:
        return  # nothing changed (e.g. the same value saved again)
    meaningful = set(new) - {"status"}
    action = "verify" if not meaningful and new.get("status") == "verified" else "update"
    audit.record(
        session, project_id=sheet.project_id, sheet=sheet, entity_type=kind, entity_id=item.id, action=action,
        summary=audit.updated_summary(kind, before, after) + audit.followed_suffix(followed), before=old, after=new,
    )


# --------------------------------------------------------------------------- bulk

def apply_bulk(session: Session, sheet: Sheet, body: BulkItems) -> None:
    """Apply a bulk operation to the selected items of ``sheet`` (ids elsewhere are ignored)."""
    pipes = _select(session, Pipe, sheet.id, body.pipe_ids)
    fittings = _select(session, Fitting, sheet.id, body.fitting_ids)
    fixtures = _select(session, Fixture, sheet.id, body.fixture_ids)

    selected = {"pipe": pipes, "fitting": fittings, "fixture": fixtures}
    if body.op == "delete":
        before = _bulk_states(selected)
        for item in (*pipes, *fittings, *fixtures):
            session.delete(item)
        followed = 0
        if pipes:
            followed = fitting_sync.resync_fittings(
                session, sheet, [p.points for p in pipes], skip_ids=[f.id for f in fittings]
            )
        _record_bulk(session, sheet, "delete", selected, f"Deleted {_counts(selected)}", before, None, followed)
        return
    if body.op == "verify":
        todo = {k: [i for i in v if i.status != "verified"] for k, v in selected.items()}
        single = sum(len(v) for v in todo.values()) == 1
        _check_verifiable("pipe", todo["pipe"], single=single)
        _check_verifiable("fitting", todo["fitting"], single=single)
        before = {i.id: {"status": i.status} for v in todo.values() for i in v[:MAX_BULK_DETAILS]}
        for item in (*pipes, *fittings, *fixtures):
            item.status = "verified"
        if any(todo.values()):
            _record_bulk(session, sheet, "verify", todo, f"Verified {_counts(todo)}", before, {"status": "verified"})
        return

    # op == "update"
    system = validation.system_code(body.system) if body.system is not None else None
    size = validation.snap_size(body.size_in) if body.size_in is not None else None
    fitting_type = fixture_type = None
    if body.type is not None:
        t = body.type.strip().lower()
        fitting_type = t if t in systems.FITTING_TYPES else None
        fixture_type = t if t in systems.FIXTURE_TYPES else None
        # The type must fit at least one selected category (fitting or fixture vocabulary).
        if not ((fittings and fitting_type) or (fixtures and fixture_type)):
            raise InvalidInput(f"'{body.type}' is not a valid type for the selected items")
    if all(v is None for v in (system, size, body.existing, body.type)):
        raise InvalidInput("Nothing to update: provide system, size_in, existing or type")
    before = _bulk_states(selected)

    for p in pipes:
        if _assign(p, system=system, size_in=size, existing=body.existing):
            _mark_edited(p)
    for f in fittings:
        if _assign(f, system=system, size_in=size, type=fitting_type, existing=body.existing):
            _mark_edited(f)
    for fx in fixtures:
        if _assign(fx, type=fixture_type):
            _mark_edited(fx)
    followed = 0
    if pipes and (system is not None or size is not None or body.existing is not None):
        # Fittings selected with the pipes were set explicitly; the others follow the pipes.
        followed = fitting_sync.resync_fittings(
            session, sheet, [p.points for p in pipes], skip_ids=[f.id for f in fittings]
        )
    applied = {
        k: v for k, v in (
            ("system", system), ("size_in", size), ("existing", body.existing),
            ("type", fitting_type or fixture_type),
        ) if v is not None
    }
    changed = _bulk_changes(selected, before)
    if any(changed.values()):
        summary = _bulk_update_summary(selected, applied)
        _record_bulk(session, sheet, "bulk", selected, summary, changed, applied, followed)


def _assign(item: Any, **values: Any) -> bool:
    """Set the given (non-None) fields on ``item``; True when any of them changed."""
    changed = False
    for name, value in values.items():
        if value is not None and getattr(item, name) != value:
            setattr(item, name, value)
            changed = True
    return changed


def _mark_edited(item: Any) -> None:
    """A bulk edit marks what it changed as edited, but never accepts a symbol-detector
    suggestion (source ``"detector"``, status ``"auto"``): that takes an explicit verify
    (bulk ``verify`` or a status PATCH)."""
    if not (item.source == persistence.DETECTOR_SOURCE and item.status == "auto"):
        item.status = "edited"


#: Per-item before values kept on one bulk event (every item is still linked to it).
MAX_BULK_DETAILS = audit.MAX_ITEM_DETAILS


def _bulk_states(selected: dict[str, list]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for kind, rows in selected.items():
        for item in rows:
            state = audit.state_of(kind, item)
            state.pop("points", None)  # geometry is not part of a bulk change
            state["kind"] = kind
            out[item.id] = state
    return out


def _bulk_changes(selected: dict[str, list], before: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per item: the old values of the fields the bulk edit changed (capped)."""
    out: dict[str, dict[str, Any]] = {}
    for kind, rows in selected.items():
        for item in rows:
            after = audit.state_of(kind, item)
            old, _ = audit.diff(before.get(item.id, {}), {k: v for k, v in after.items() if k != "points"})
            old.pop("kind", None)
            if old:
                out[item.id] = old
    return out if len(out) <= MAX_BULK_DETAILS else dict(list(out.items())[:MAX_BULK_DETAILS])


def _counts(selected: dict[str, list]) -> str:
    return audit.counts_phrase({k: len(v) for k, v in selected.items()})


def _bulk_update_summary(selected: dict[str, list], applied: dict[str, Any]) -> str:
    subject = _counts(selected)
    keys = set(applied)
    if keys <= {"system", "size_in"}:
        target = " ".join(
            t for t in (audit.size_text(applied.get("size_in")), audit.system_name(applied.get("system"))) if t
        )
        return f"Changed {subject} to {target}"
    if keys == {"existing"}:
        return f"Marked {subject} as {'existing' if applied['existing'] else 'new work'}"
    if keys == {"type"}:
        code = applied["type"]
        name = audit.fitting_type_name(code) if code in systems.FITTING_TYPES else audit.fixture_type_name(code)
        return f"Changed {subject} to {name}"
    parts = []
    if "size_in" in applied:
        parts.append(f"size → {audit.size_text(applied['size_in'])}")
    if "system" in applied:
        parts.append(f"system → {audit.system_name(applied['system']) or 'none'}")
    if "type" in applied:
        code = applied["type"]
        parts.append(f"type → {audit.fitting_type_name(code) if code in systems.FITTING_TYPES else audit.fixture_type_name(code)}")
    if "existing" in applied:
        parts.append("marked existing" if applied["existing"] else "marked new work")
    return f"Changed {subject}: {', '.join(parts)}"


def _record_bulk(
    session: Session,
    sheet: Sheet,
    action: str,
    selected: dict[str, list],
    summary: str,
    before: Optional[dict[str, Any]],
    after: Optional[dict[str, Any]],
    followed: int = 0,
) -> None:
    kinds = [k for k, v in selected.items() if v]
    if not kinds:
        return
    items = [(k, i.id, sheet.id) for k in kinds for i in selected[k]]
    if before is not None and len(before) > MAX_BULK_DETAILS:
        before = dict(list(before.items())[:MAX_BULK_DETAILS])
    audit.record(
        session,
        project_id=sheet.project_id,
        sheet=sheet,
        entity_type=kinds[0] if len(kinds) == 1 else "sheet",
        entity_id=items[0][1] if len(items) == 1 else None,
        action=action,
        summary=summary + audit.followed_suffix(followed),
        before=before,
        after=after,
        items=items,
    )


# ------------------------------------------------------------------------ restore

def _confidence(value: Any) -> float:
    try:
        c = float(value)
    except (TypeError, ValueError):
        return 1.0
    return min(max(c, 0.0), 1.0) if c == c else 1.0


def _deleted_here(session: Session, sheet: Sheet, ids: list[str]) -> set[str]:
    """The ``ids`` the change history shows deleted from ``sheet`` (single or bulk delete)."""
    out: set[str] = set()
    unique = list(dict.fromkeys(ids))
    for i in range(0, len(unique), 500):  # stay below SQLite's bound-parameter limit
        chunk = unique[i : i + 500]
        out.update(session.scalars(
            select(AuditEvent.entity_id).where(AuditEvent.sheet_id == sheet.id, AuditEvent.action == "delete",
                                               AuditEvent.entity_id.in_(chunk))
        ))
        out.update(session.scalars(
            select(AuditEventItem.entity_id)
            .join(AuditEvent, AuditEventItem.event_id == AuditEvent.id)
            .where(AuditEvent.sheet_id == sheet.id, AuditEvent.action == "delete", AuditEventItem.entity_id.in_(chunk))
        ))
    return out


def _taken(session: Session, ids: list[str]) -> set[str]:
    out: set[str] = set()
    for model in (Pipe, Fitting, Fixture):
        for i in range(0, len(ids), 500):
            out.update(session.scalars(select(model.id).where(model.id.in_(ids[i : i + 500]))))
    return out


def restore_items(session: Session, sheet: Sheet, body: ItemsRestore) -> dict[str, list]:
    """Undo of a delete: put the deleted items back as they were (same id, source,
    confidence, status, view), not as new hand-placed items. Items the history does not show
    deleted from this sheet, or whose id is in use again, are skipped (the caller recreates
    those). Pipe lengths are measured with the sheet's current scale; the auto fittings on a
    restored pipe follow it again. Returns the restored rows by kind."""
    ids = [i.id for i in (*body.pipes, *body.fittings, *body.fixtures)]
    allowed = _deleted_here(session, sheet, ids) - _taken(session, ids)
    page = _page(sheet)
    views = sheet.views or []
    resolver = ScaleResolver.for_sheet(sheet)
    restored: dict[str, list] = {"pipe": [], "fitting": [], "fixture": []}
    seen: set[str] = set()

    def wanted(item_id: str) -> bool:
        if item_id not in allowed or item_id in seen:
            return False
        seen.add(item_id)
        return True

    for p in body.pipes:
        if not wanted(p.id):
            continue
        pts = validation.points(p.points, page=page)
        view_id = p.view_id if p.view_id is not None else view_for_points(pts, views)
        pipe = Pipe(
            id=p.id, sheet_id=sheet.id, points=[list(x) for x in pts],
            system=validation.system_code(p.system), size_in=validation.snap_size(p.size_in),
            existing=bool(p.existing), material=_text(p.material, 200), notes=p.notes, view_id=view_id,
            style=_text(p.style, 300), confidence=_confidence(p.confidence), source=p.source, status=p.status,
            meta={"material_text": p.material_label} if p.material_label else {},
            length_ft=resolver.length_ft(pts, view_id),
        )
        session.add(pipe)
        restored["pipe"].append(pipe)
    for f in body.fittings:
        if not wanted(f.id):
            continue
        validation.points([(f.x, f.y)], min_points=1, page=page)
        fitting = Fitting(
            id=f.id, sheet_id=sheet.id, x=float(f.x), y=float(f.y), type=validation.fitting_type(f.type),
            system=validation.system_code(f.system), size_in=validation.snap_size(f.size_in),
            size2_in=validation.snap_size(f.size2_in), existing=bool(f.existing),
            view_id=f.view_id if f.view_id is not None else view_for_points([(f.x, f.y)], views),
            confidence=_confidence(f.confidence), source=f.source, status=f.status,
            meta={"suggestion": f.source} if f.source == persistence.DETECTOR_SOURCE else {},
        )
        risers.apply_fitting_meta(fitting, {"tag": f.tag, **({"riser": f.riser} if f.riser else {})})
        session.add(fitting)
        restored["fitting"].append(fitting)
    for x in body.fixtures:
        if not wanted(x.id):
            continue
        bbox = validation.bbox(x.bbox, page=page)
        fixture = Fixture(
            id=x.id, sheet_id=sheet.id, bbox=list(bbox), type=validation.fixture_type(x.type),
            tag=_fixture_tag(x.tag), system=x.system, view_id=x.view_id if x.view_id is not None
            else view_for_bbox(bbox, views), confidence=_confidence(x.confidence), source=x.source,
            status=x.status, meta={"suggestion": x.source} if x.source == persistence.DETECTOR_SOURCE else {},
        )
        session.add(fixture)
        restored["fixture"].append(fixture)

    if not seen:
        return restored
    followed = 0
    if restored["pipe"]:  # the auto fittings a restored pipe joined follow it again
        followed = fitting_sync.resync_fittings(session, sheet, [p.points for p in restored["pipe"]],
                                                skip_ids=[f.id for f in restored["fitting"]])
    rows = [(k, r) for k, v in restored.items() for r in v]
    if len(rows) == 1:
        kind, row = rows[0]
        state = audit.state_of(kind, row)
        audit.record(
            session, project_id=sheet.project_id, sheet=sheet, entity_type=kind, entity_id=row.id, action="restore",
            summary=audit.restored_summary(kind, state) + audit.followed_suffix(followed), after=state,
        )
    else:
        _record_bulk(session, sheet, "restore", restored, f"Restored {_counts(restored)}", None, None, followed)
    return restored


def _select(session: Session, model, sheet_id: str, ids: list[str]) -> list:
    if not ids:
        return []
    unique = list(dict.fromkeys(ids))
    out = []
    for i in range(0, len(unique), 500):  # stay below SQLite's bound-parameter limit
        chunk = unique[i : i + 500]
        out.extend(session.scalars(select(model).where(model.sheet_id == sheet_id, model.id.in_(chunk))))
    return out
