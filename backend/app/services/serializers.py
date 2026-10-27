"""ORM rows -> API schema objects (``app.schemas``)."""
from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Sequence
from types import SimpleNamespace
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import systems
from app.models import Document, Fitting, Fixture, Job, Pipe, Project, Sheet
from app.schemas import (
    DocumentOut,
    FittingOut,
    FixtureOut,
    JobOut,
    PipeOut,
    ProjectOut,
    ProjectStats,
    SheetCounts,
    SheetDetail,
    SheetOut,
    StyleStatOut,
    ViewOut,
)
from app.services import project_settings
from app.services import risers as riser_store
from app.services.scales import coerce_scale
from app.services.stats import PipeFootage, pipe_footage, split_pipe, uncounted_views
from app.takeoff import vertical_drops
from app.takeoff.compute import ReviewScope, flagged_in_takeoff, review_scope


def project_out(project: Project, stats: Optional[ProjectStats] = None) -> ProjectOut:
    return ProjectOut(
        id=project.id,
        name=project.name,
        client=project.client,
        notes=project.notes,
        created_at=project.created_at,
        updated_at=project.updated_at,
        stats=stats or ProjectStats(),
    )


def document_out(doc: Document) -> DocumentOut:
    return DocumentOut.model_validate(doc)


def job_out(job: Job) -> JobOut:
    return JobOut.model_validate(job)


# ------------------------------------------------------------------------- sheets

def _views_out(raw: Any) -> list[ViewOut]:
    out: list[ViewOut] = []
    for v in raw or []:
        if not isinstance(v, dict):
            continue
        try:
            out.append(ViewOut.model_validate({**v, "scale": coerce_scale(v.get("scale"))}))
        except Exception:  # a malformed stored view must not break the sheet endpoint
            continue
    return out


def _apply_footage(counts: SheetCounts, footage: PipeFootage) -> None:
    counts.pipe_ft = round(footage.new_ft, 2)
    counts.existing_pipe_ft = round(footage.existing_ft, 2)
    counts.reference_pipe_ft = round(footage.reference_ft, 2)


def sheet_counts(session: Session, sheet_ids: Sequence[str]) -> dict[str, SheetCounts]:
    """Item counts and measured pipe footage per sheet (grouped queries, no N+1).

    ``pipe_ft`` is the NEW pipe the takeoff counts; auto-detected pipe in reference-only,
    riser and detail views is in ``reference_pipe_ft`` (:func:`app.services.stats.pipe_footage`,
    the takeoff's rule); counted existing "(E)" pipe is in ``existing_pipe_ft``.
    """
    counts: dict[str, SheetCounts] = {sid: SheetCounts() for sid in sheet_ids}
    if not sheet_ids:
        return counts
    ids = list(sheet_ids)
    for sid, n in session.execute(
        select(Pipe.sheet_id, func.count(Pipe.id)).where(Pipe.sheet_id.in_(ids)).group_by(Pipe.sheet_id)
    ):
        counts[sid].pipes = int(n)
    for sid, footage in pipe_footage(session, ids).items():
        _apply_footage(counts[sid], footage)
    for model, attr in ((Fitting, "fittings"), (Fixture, "fixtures")):
        for sid, n in session.execute(
            select(model.sheet_id, func.count(model.id)).where(model.sheet_id.in_(ids)).group_by(model.sheet_id)
        ):
            setattr(counts[sid], attr, int(n))
    # Items to review: flagged items the takeoff counts (the takeoff's per-sheet number), with
    # only the columns the rule reads, one query per kind.
    scopes = review_scopes(session, ids)
    for kind, query in _REVIEW_QUERIES:
        for row in session.execute(query.where(query.selected_columns[0].in_(ids))):
            if flagged_in_takeoff(kind, row, scopes[row.sheet_id]):
                counts[row.sheet_id].needs_review += 1
            if kind == "fixture" and _reference_fixture(row, scopes[row.sheet_id]):
                counts[row.sheet_id].reference_fixtures += 1
    return counts


def _reference_fixture(f: Any, scope: ReviewScope) -> bool:
    """A fixture shown in a reference-only view and counted on another sheet (the takeoff's rule)."""
    return scope.in_repeat_view(f.view_id, f.source, fixture=True, tag=f.tag)


#: The columns :func:`app.takeoff.compute.flagged_in_takeoff` reads, per kind (sheet id first).
_REVIEW_QUERIES = (
    ("pipe", select(Pipe.sheet_id, Pipe.status, Pipe.source, Pipe.confidence, Pipe.system, Pipe.size_in, Pipe.notes,
                    Pipe.view_id, Pipe.existing, Pipe.length_ft)),
    ("fitting", select(Fitting.sheet_id, Fitting.id, Fitting.status, Fitting.source, Fitting.confidence,
                       Fitting.system, Fitting.size_in, Fitting.size2_in, Fitting.view_id, Fitting.existing,
                       Fitting.type)),
    ("fixture", select(Fixture.sheet_id, Fixture.status, Fixture.source, Fixture.confidence, Fixture.type,
                       Fixture.view_id, Fixture.tag)),
)


def review_scopes(session: Session, sheet_ids: Sequence[str]) -> dict[str, ReviewScope]:
    """Sheet id -> its :class:`~app.takeoff.compute.ReviewScope` in the project's default
    takeoff (the included sheet numbers and the project's existing-work setting). A sheet
    left out of the takeoff gets the scope it would have once included."""
    if not sheet_ids:
        return {}
    rows = session.execute(
        select(Sheet.id, Sheet.project_id, Sheet.sheet_number, Sheet.views).where(Sheet.id.in_(list(sheet_ids)))
    ).all()
    pids = {r.project_id for r in rows}
    numbers: dict[str, list[str]] = defaultdict(list)
    for pid, number in session.execute(
        select(Sheet.project_id, Sheet.sheet_number).where(
            Sheet.project_id.in_(pids), Sheet.included.is_(True), Sheet.sheet_number.is_not(None)
        )
    ):
        numbers[pid].append(number)
    projects = {p.id: p for p in session.scalars(select(Project).where(Project.id.in_(pids)))}
    existing = {pid: project_settings.load(p).include_existing for pid, p in projects.items()}
    diagram = diagram_review_items(session, [r.id for r in rows], projects, existing)
    return {
        r.id: review_scope(r.views or [], r.sheet_number, numbers[r.project_id], existing.get(r.project_id, False),
                           diagram.get(r.id, ()))
        for r in rows
    }


def diagram_review_items(session: Session, sheet_ids: Sequence[str], projects: dict[str, Project],
                         include_existing: dict[str, bool]) -> dict[str, frozenset[str]]:
    """Sheet id -> the riser-diagram items the takeoff counts on it (``ReviewScope.diagram_items``:
    on a single-storey job the drop marks behind its vertical pipe and the riser-only fittings,
    :func:`app.takeoff.vertical_drops.review_items`), by the rule the takeoff uses. Only sheets
    with drop marks have any; the project-wide floor levels decide whether the job is single-storey."""
    marks = session.execute(
        select(Fitting.sheet_id, Fitting.meta).where(Fitting.sheet_id.in_(list(sheet_ids)),
                                                     Fitting.type == systems.RISER_TYPE)
    ).all()
    with_drops = {sid for sid, meta in marks
                  if isinstance(meta, dict) and isinstance(meta.get("riser"), dict) and meta["riser"].get("kind") == "drop"}
    if not with_drops:
        return {}
    sheet_project = dict(session.execute(select(Sheet.id, Sheet.project_id).where(Sheet.id.in_(list(with_drops)))).all())
    out: dict[str, frozenset[str]] = {}
    for pid in {sheet_project[sid] for sid in with_drops}:
        project = projects.get(pid) or session.get(Project, pid)
        if project is None:
            continue
        all_sheets = list(session.scalars(select(Sheet).where(Sheet.project_id == pid)))
        context = [SimpleNamespace(id=sh.id, levels=riser_store.levels_out(sh)) for sh in all_sheets]
        risers = [fitting_out(f) for f in session.scalars(
            select(Fitting).where(Fitting.sheet_id.in_([sh.id for sh in all_sheets]), Fitting.type == systems.RISER_TYPE))]
        settings = project_settings.load_effective(project)
        if not vertical_drops.single_storey(context, risers, settings):  # type: ignore[arg-type]
            continue
        mine = [sid for sid in with_drops if sheet_project[sid] == pid]
        fittings = [fitting_out(f) for f in session.scalars(select(Fitting).where(Fitting.sheet_id.in_(mine)))]
        out.update(vertical_drops.review_items_by_sheet(context, fittings, settings, set(mine),  # type: ignore[arg-type]
                                                        include_existing.get(pid, False)))
    return out


def _needs_review_count(scope: ReviewScope, pipes: Iterable[Pipe], fittings: Iterable[Fitting],
                        fixtures: Iterable[Fixture]) -> int:
    return (
        sum(1 for p in pipes if flagged_in_takeoff("pipe", p, scope))
        + sum(1 for f in fittings if flagged_in_takeoff("fitting", f, scope))
        + sum(1 for f in fixtures if flagged_in_takeoff("fixture", f, scope))
    )


def sheet_out(sheet: Sheet, counts: Optional[SheetCounts] = None) -> SheetOut:
    return SheetOut(
        id=sheet.id,
        project_id=sheet.project_id,
        document_id=sheet.document_id,
        page_index=sheet.page_index,
        sheet_number=sheet.sheet_number,
        title=sheet.title,
        discipline=sheet.discipline or "unknown",
        sheet_type=sheet.sheet_type or "other",
        width=sheet.width,
        height=sheet.height,
        rotation=sheet.rotation or 0,
        image_url=f"/api/sheets/{sheet.id}/image",
        thumb_url=f"/api/sheets/{sheet.id}/thumb",
        image_dpi=sheet.image_dpi,
        has_vector=sheet.has_vector,
        is_raster=sheet.is_raster,
        status=sheet.status,  # type: ignore[arg-type]
        included=sheet.included,
        reviewed=sheet.reviewed,
        scale=coerce_scale(sheet.scale),  # type: ignore[arg-type]
        views=_views_out(sheet.views),
        warnings=[str(w) for w in (sheet.warnings or [])],
        counts=counts or SheetCounts(),
        levels=riser_store.levels_out(sheet),  # floor elevations printed on the sheet
        riser_labels=riser_store.riser_labels_out(sheet),
        reference_note=reference_note(sheet),
    )


def reference_note(sheet: Sheet) -> Optional[str]:
    """The scope evidence detected on the sheet (sheet_meta.reference_scope), or None."""
    ref = ((sheet.meta or {}).get("detected") or {}).get("reference")
    if not isinstance(ref, dict) or not ref.get("text"):
        return None
    return str(ref["text"])[:200]


def sheets_out(session: Session, sheets: Sequence[Sheet]) -> list[SheetOut]:
    counts = sheet_counts(session, [s.id for s in sheets])
    return [sheet_out(s, counts[s.id]) for s in sheets]


# -------------------------------------------------------------------------- items

def fitting_size_label(size_in: Optional[float], size2_in: Optional[float]) -> Optional[str]:
    a = systems.size_label(size_in)
    b = systems.size_label(size2_in)
    if a and b and size2_in != size_in:
        return f"{a} x {b}"
    return a or b


def pipe_out(p: Pipe) -> PipeOut:
    return PipeOut(
        id=p.id,
        sheet_id=p.sheet_id,
        points=[(float(x), float(y)) for x, y in (p.points or [])],
        system=p.system,
        size_in=p.size_in,
        size_label=systems.size_label(p.size_in),
        existing=p.existing,
        material=p.material,
        length_ft=p.length_ft,
        view_id=p.view_id,
        style=p.style,
        confidence=p.confidence,
        source=p.source,  # type: ignore[arg-type]
        status=p.status,  # type: ignore[arg-type]
        notes=p.notes,
        # drawing-derived material: the label as written (resolved in the takeoff, app.services.materials)
        material_label=(p.meta or {}).get("material_text") if isinstance(p.meta, dict) else None,
        material_source="Estimator" if p.material else None,
        # drawn in the legend's below-floor line type (app.pipeline.materials.mark_below_floor)
        location="below_grade" if isinstance(p.meta, dict) and p.meta.get("below_floor") else None,
    )


def fitting_out(f: Fitting) -> FittingOut:
    return FittingOut(
        id=f.id,
        sheet_id=f.sheet_id,
        x=f.x,
        y=f.y,
        type=f.type,
        system=f.system,
        size_in=f.size_in,
        size2_in=f.size2_in,
        size_label=fitting_size_label(f.size_in, f.size2_in),
        existing=bool(f.existing),
        view_id=f.view_id,
        confidence=f.confidence,
        source=f.source,  # type: ignore[arg-type]
        status=f.status,  # type: ignore[arg-type]
        tag=riser_store.fitting_tag(f),  # in-line component / riser tag (app.services.risers)
        riser=riser_store.fitting_riser(f),
    )


def fixture_out(f: Fixture) -> FixtureOut:
    b = f.bbox or [0.0, 0.0, 0.0, 0.0]
    return FixtureOut(
        id=f.id,
        sheet_id=f.sheet_id,
        bbox=(float(b[0]), float(b[1]), float(b[2]), float(b[3])),
        type=f.type,
        tag=f.tag,
        system=f.system,
        view_id=f.view_id,
        confidence=f.confidence,
        source=f.source,  # type: ignore[arg-type]
        status=f.status,  # type: ignore[arg-type]
        size_in=_meta_size(f.meta),
        size_code=_meta_code(f.meta),
    )


def _meta_size(meta: Any) -> Optional[float]:
    v = meta.get("size_in") if isinstance(meta, dict) else None
    return float(v) if isinstance(v, (int, float)) and math.isfinite(v) and v > 0 else None


def _meta_code(meta: Any) -> Optional[str]:
    v = meta.get("size_code") if isinstance(meta, dict) else None
    return str(v)[:4] if isinstance(v, str) and v.strip() else None


def _style_stats_out(raw: Iterable[Any], sheet_overrides: Any = None,
                     project_overrides: Any = None) -> list[StyleStatOut]:
    on_sheet = sheet_overrides if isinstance(sheet_overrides, dict) else {}
    on_project = project_overrides if isinstance(project_overrides, dict) else {}
    out: list[StyleStatOut] = []
    for s in raw or []:
        try:
            stat = StyleStatOut.model_validate(s)
        except Exception:
            continue
        if stat.style in on_sheet:
            stat.overridden = "sheet"
        elif stat.style in on_project:
            stat.overridden = "project"
        out.append(stat)
    return out


def _project_style_overrides(session: Session, sheet: Sheet) -> dict[str, Any]:
    project = session.get(Project, sheet.project_id)
    try:
        return dict(project_settings.load(project).style_overrides) if project is not None else {}
    except Exception:  # noqa: BLE001 - a broken settings row must not hide the sheet
        return {}


def sheet_detail(session: Session, sheet: Sheet) -> SheetDetail:
    pipes = list(session.scalars(select(Pipe).where(Pipe.sheet_id == sheet.id).order_by(Pipe.created_at, Pipe.id)))
    fittings = list(
        session.scalars(select(Fitting).where(Fitting.sheet_id == sheet.id).order_by(Fitting.created_at, Fitting.id))
    )
    fixtures = list(
        session.scalars(select(Fixture).where(Fixture.sheet_id == sheet.id).order_by(Fixture.created_at, Fixture.id))
    )
    scope = review_scopes(session, [sheet.id])[sheet.id]
    counts = SheetCounts(
        pipes=len(pipes),
        fittings=len(fittings),
        fixtures=len(fixtures),
        reference_fixtures=sum(1 for f in fixtures if _reference_fixture(f, scope)),
        needs_review=_needs_review_count(scope, pipes, fittings, fixtures),
    )
    skip = uncounted_views(session, [sheet.id]).get(sheet.id, frozenset())
    footage = PipeFootage()
    for p in pipes:
        split_pipe(footage, skip, p.view_id, p.source, p.existing, p.length_ft)
    _apply_footage(counts, footage)
    return SheetDetail(
        sheet=sheet_out(sheet, counts),
        # each pipe with the material the takeoff gives it (label, specification, default)
        pipes=_with_materials(session, sheet, [pipe_out(p) for p in pipes]),
        fittings=[fitting_out(f) for f in fittings],
        fixtures=[fixture_out(f) for f in fixtures],
        style_stats=_style_stats_out(sheet.style_stats, sheet.style_overrides, _project_style_overrides(session, sheet)),
        diagram_items=sorted(scope.diagram_items),
    )


def _with_materials(session: Session, sheet: Sheet, pipes: list[PipeOut]) -> list[PipeOut]:
    from app.services import spec_materials  # noqa: PLC0415 - spec_materials imports this module

    return spec_materials.sheet_pipe_materials(session, sheet, pipes)
