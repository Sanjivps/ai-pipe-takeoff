"""Create / update / delete takeoff items (pipes, fittings, fixtures) from estimator input."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import systems
from app.models import Fitting, Fixture, Pipe, Sheet
from app.schemas import (
    BulkItems,
    FittingCreate,
    FittingUpdate,
    FixtureCreate,
    FixtureUpdate,
    PipeCreate,
    PipeUpdate,
)
from app.services import fitting_sync, validation
from app.services.errors import InvalidInput
from app.services.geometry import view_for_bbox, view_for_points
from app.services.scales import ScaleResolver

MANUAL_STATUS = "edited"  # items the estimator created by hand count as reviewed


def _text(v: Any, limit: int) -> Any:
    return None if v is None else validation.clean_text(str(v))[:limit]


def _page(sheet: Sheet) -> tuple[float, float]:
    return (float(sheet.width or 0.0), float(sheet.height or 0.0))


# -------------------------------------------------------------------------- pipes

def create_pipe(session: Session, sheet: Sheet, body: PipeCreate) -> Pipe:
    pts = validation.points(body.points, page=_page(sheet))
    view_id = view_for_points(pts, sheet.views or [])
    pipe = Pipe(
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
    fitting_sync.resync_fittings(session, sheet, [pipe.points])
    return pipe


def delete_pipe(session: Session, pipe: Pipe) -> None:
    """Delete a pipe; the auto fittings it joined are re-derived from the remaining pipes."""
    sheet, points = pipe.sheet, list(pipe.points or [])
    session.delete(pipe)
    fitting_sync.resync_fittings(session, sheet, [points])


def update_pipe(session: Session, pipe: Pipe, body: PipeUpdate) -> Pipe:
    data = body.model_dump(exclude_unset=True)
    old_points = list(pipe.points or [])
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
    pipe.status = data.get("status") or "edited"
    if any(k in data for k in ("points", "system", "size_in", "existing")):
        # Untouched auto fittings on this pipe follow the correction (old and new geometry).
        fitting_sync.resync_fittings(session, pipe.sheet, [old_points, pipe.points])
    return pipe


# ----------------------------------------------------------------------- fittings

def create_fitting(session: Session, sheet: Sheet, body: FittingCreate) -> Fitting:
    validation.points([(body.x, body.y)], min_points=1, page=_page(sheet))
    fitting = Fitting(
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
    )
    session.add(fitting)
    return fitting


def update_fitting(session: Session, fitting: Fitting, body: FittingUpdate) -> Fitting:
    data = body.model_dump(exclude_unset=True)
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
    fitting.status = data.get("status") or "edited"
    return fitting


# ----------------------------------------------------------------------- fixtures

def _fixture_tag(tag: Any) -> Any:
    text = None if tag is None else validation.clean_text(str(tag)).strip()
    return text.upper()[:50] if text else None


def create_fixture(session: Session, sheet: Sheet, body: FixtureCreate, *, confidence: float = 1.0) -> Fixture:
    bbox = validation.bbox(body.bbox, page=_page(sheet))
    ftype = validation.fixture_type(body.type)
    fixture = Fixture(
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
    return fixture


def update_fixture(session: Session, fixture: Fixture, body: FixtureUpdate) -> Fixture:
    data = body.model_dump(exclude_unset=True)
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
    return fixture


# --------------------------------------------------------------------------- bulk

def apply_bulk(session: Session, sheet: Sheet, body: BulkItems) -> None:
    """Apply a bulk operation to the selected items of ``sheet`` (ids elsewhere are ignored)."""
    pipes = _select(session, Pipe, sheet.id, body.pipe_ids)
    fittings = _select(session, Fitting, sheet.id, body.fitting_ids)
    fixtures = _select(session, Fixture, sheet.id, body.fixture_ids)

    if body.op == "delete":
        for item in (*pipes, *fittings, *fixtures):
            session.delete(item)
        if pipes:
            fitting_sync.resync_fittings(session, sheet, [p.points for p in pipes], skip_ids=[f.id for f in fittings])
        return
    if body.op == "verify":
        for item in (*pipes, *fittings, *fixtures):
            item.status = "verified"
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

    for p in pipes:
        if system is not None:
            p.system = system
        if size is not None:
            p.size_in = size
        if body.existing is not None:
            p.existing = body.existing
        p.status = "edited"
    for f in fittings:
        if system is not None:
            f.system = system
        if size is not None:
            f.size_in = size
        if fitting_type is not None:
            f.type = fitting_type
        if body.existing is not None:
            f.existing = body.existing
        f.status = "edited"
    for fx in fixtures:
        if fixture_type is not None:
            fx.type = fixture_type
        fx.status = "edited"
    if pipes and (system is not None or size is not None or body.existing is not None):
        # Fittings selected with the pipes were set explicitly; the others follow the pipes.
        fitting_sync.resync_fittings(session, sheet, [p.points for p in pipes], skip_ids=[f.id for f in fittings])


def _select(session: Session, model, sheet_id: str, ids: list[str]) -> list:
    if not ids:
        return []
    unique = list(dict.fromkeys(ids))
    out = []
    for i in range(0, len(unique), 500):  # stay below SQLite's bound-parameter limit
        chunk = unique[i : i + 500]
        out.extend(session.scalars(select(model).where(model.sheet_id == sheet_id, model.id.in_(chunk))))
    return out
