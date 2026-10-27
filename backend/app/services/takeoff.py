"""Takeoff & export assembly: query rows, convert to schema objects, call ``app.takeoff``.

``app.takeoff`` is a pure library (no DB access) built against the signatures in
docs/ARCHITECTURE.md.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import sandbox, storage
from app.config import get_settings
from app.models import Document, Fitting, Fixture, Pipe, Project, Sheet
from app.schemas import FittingOut, FixtureOut, PipeOut, SheetOut, Takeoff
from app.services import project_settings, spec_materials
from app.schemas_views import uncounted_pipe_view_ids
from app.services.errors import InvalidInput
from app.services.serializers import fitting_out, fixture_out, pipe_out, sheet_out, sheets_out
from app.takeoff import compute, export, report

log = logging.getLogger(__name__)

#: The marked-up PDF export's child processes, each started ahead of its export (EXPORT_PDF_PRESTART).
PDF_EXPORT_CHILDREN = sandbox.Prestarted(name="pdf-export", initializer=sandbox.import_modules,
                                         initargs=("app.takeoff.export",))


def parse_sheet_ids(raw: Optional[str]) -> Optional[list[str]]:
    if raw is None or not raw.strip():
        return None
    ids = [s.strip() for s in raw.split(",") if s.strip()]
    if any(not re.fullmatch(r"[0-9a-f]{32}", s) for s in ids):
        raise InvalidInput("sheet_ids must be a comma-separated list of sheet ids")
    return ids


@dataclass
class ProjectItems:
    sheets: list[SheetOut]
    pipes: list[PipeOut]
    fittings: list[FittingOut]
    fixtures: list[FixtureOut]
    sheet_rows: list[Sheet]
    filenames: dict[str, str]  # document id -> file name (tells apart sheets that share a number)


def load_items(session: Session, project: Project, sheet_ids: Optional[list[str]]) -> ProjectItems:
    q = (
        select(Sheet)
        .join(Document, Sheet.document_id == Document.id)
        .where(Sheet.project_id == project.id)
        .order_by(Document.created_at, Document.id, Sheet.page_index)
    )
    if sheet_ids is not None:
        q = q.where(Sheet.id.in_(sheet_ids))
    rows = list(session.scalars(q))
    ids = [s.id for s in rows]
    pipes: list[PipeOut] = []
    fittings: list[FittingOut] = []
    fixtures: list[FixtureOut] = []
    for i in range(0, len(ids), 500):
        chunk = ids[i : i + 500]
        pipes += [pipe_out(p) for p in session.scalars(select(Pipe).where(Pipe.sheet_id.in_(chunk)))]
        fittings += [fitting_out(f) for f in session.scalars(select(Fitting).where(Fitting.sheet_id.in_(chunk)))]
        fixtures += [fixture_out(f) for f in session.scalars(select(Fixture).where(Fixture.sheet_id.in_(chunk)))]
    filenames = {
        doc_id: name
        for doc_id, name in session.execute(select(Document.id, Document.filename).where(Document.project_id == project.id))
    }
    return ProjectItems(sheets_out(session, rows), pipes, fittings, fixtures, rows, filenames)


def _project_sheets(session: Session, project: Project) -> list[SheetOut]:
    """Every sheet of the project (no items): the project-wide context of a sheet-filtered takeoff."""
    rows = session.scalars(
        select(Sheet).join(Document, Sheet.document_id == Document.id).where(Sheet.project_id == project.id)
        .order_by(Document.created_at, Document.id, Sheet.page_index)
    )
    return [sheet_out(s) for s in rows]


def build(session: Session, project: Project, include_existing: Optional[bool], sheet_ids: Optional[list[str]]) -> tuple[Takeoff, ProjectItems]:
    """The takeoff of the project, or of the items on ``sheet_ids`` only. Project-level facts
    still come from every sheet: the lowest floor (below / above grade materials), the floor
    elevations and the riser diagram's labels for the vertical pipe."""
    items = load_items(session, project, sheet_ids)
    project_sheets = items.sheets if sheet_ids is None else _project_sheets(session, project)
    settings = project_settings.load_effective(project)
    # drawing-derived materials (pipe labels, specification rules) with their basis
    settings, items.pipes = spec_materials.prepare_takeoff(session, project, settings, items.pipes, items.sheets,
                                                           context_sheets=project_sheets)
    takeoff = compute.build_takeoff(
        project.id, items.sheets, items.pipes, items.fittings, items.fixtures, settings,
        include_existing=include_existing, filenames=items.filenames, context_sheets=project_sheets,
        fixture_descriptions=fixture_descriptions(project, project_sheets),
    )
    if not settings.show_pricing:  # pricing is outside the takeoff scope unless the project turns it on
        takeoff = report.without_pricing(takeoff)
    return takeoff, items


def fixture_descriptions(project: Project, sheets: list[SheetOut]) -> dict[str, str]:
    """Fixture tag -> its schedule description, from the legends of the project's documents
    (the first document that describes a tag wins). Never raises."""
    from app.pipeline import orchestrator  # heavy pipeline imports stay out of the API's import path

    out: dict[str, str] = {}
    for doc_id in dict.fromkeys(s.document_id for s in sheets):
        try:
            legend = orchestrator.load_legend(project.id, doc_id)
        except Exception:  # noqa: BLE001 - a missing legend only loses the names
            continue
        for tag, info in (legend.fixture_tags.items() if legend is not None else ()):
            if getattr(info, "description", None):
                out.setdefault(str(tag).upper(), str(info.description))
    return out


def export_csv(session: Session, project: Project, include_existing: Optional[bool], sheet_ids: Optional[list[str]]) -> bytes:
    from app.services import exports  # exports builds on this module

    return exports.export_csv(session, project, include_existing, sheet_ids)


def export_xlsx(session: Session, project: Project, include_existing: Optional[bool], sheet_ids: Optional[list[str]]) -> bytes:
    from app.services import exports

    return exports.export_xlsx(session, project, include_existing, sheet_ids)


def export_pdf(session: Session, project: Project, include_existing: Optional[bool], sheet_ids: Optional[list[str]]) -> bytes:
    """Marked-up drawings: every included sheet that carries at least one takeoff item."""
    from app.services import exports

    takeoff, items = build(session, project, include_existing, sheet_ids)
    takeoff = exports.attach_approval(session, project, takeoff, include_existing, sheet_ids)  # summary-page stamp
    effective_existing = (
        include_existing if include_existing is not None else project_settings.load_effective(project).include_existing
    )
    labels = compute.sheet_labels([s for s in items.sheets if s.included], items.filenames)
    numbers = [s.sheet_number for s in items.sheets if s.included and s.sheet_number]
    by_sheet: dict[str, tuple[list[PipeOut], list[FittingOut], list[FixtureOut]]] = {s.id: ([], [], []) for s in items.sheets}
    for p in items.pipes:
        by_sheet[p.sheet_id][0].append(p)
    for f in items.fittings:
        by_sheet[f.sheet_id][1].append(f)
    for fx in items.fixtures:
        by_sheet[fx.sheet_id][2].append(fx)

    pages = []
    for sheet in items.sheets:
        pipes, fittings, fixtures = by_sheet[sheet.id]
        if not sheet.included or not (pipes or fittings or fixtures):
            continue
        pdf_path = storage.source_pdf_path(sheet.project_id, sheet.document_id)
        if not pdf_path.is_file():
            continue
        pages.append(
            export.MarkedPage(
                pdf_path=str(pdf_path),
                page_index=sheet.page_index,
                sheet=sheet,
                pipes=pipes,
                fittings=fittings,
                fixtures=fixtures,
                label=labels.get(sheet.id),
                uncounted_views=uncounted_pipe_view_ids(sheet.views, sheet.sheet_number, numbers),
            )
        )
    if not pages:  # summary only: no uploaded drawing is opened
        return export.to_marked_pdf(pages, takeoff, project.name, include_existing=effective_existing)
    # The uploaded drawings are opened (pikepdf, PDFium) in a short-lived child process with a
    # time and memory limit (app.sandbox): a file that crashes or hangs them fails this export
    # with a message, never the server.
    settings = get_settings()
    limits = sandbox.Limits(memory_mb=int(settings.reader_memory_mb), address_space_mb=int(settings.READER_ADDRESS_SPACE_MB))
    try:
        if settings.EXPORT_PDF_PRESTART:
            return PDF_EXPORT_CHILDREN.run(export.to_marked_pdf, pages, takeoff, project.name,
                                           include_existing=effective_existing,
                                           timeout=float(settings.EXPORT_PDF_TIMEOUT_S), limits=limits)
        return sandbox.run_isolated(
            export.to_marked_pdf, pages, takeoff, project.name, include_existing=effective_existing,
            timeout=float(settings.EXPORT_PDF_TIMEOUT_S), limits=limits, name="pdf-export")
    except sandbox.SandboxError as exc:
        log.warning("Marked-up PDF export failed: %s (%s)", exc.reason, exc.detail)
        raise InvalidInput(f"The marked-up PDF couldn’t be made ({exc.reason}). A drawing set in this project may be "
                           "damaged: upload a new copy of it, or export the takeoff to Excel or CSV.") from exc


def slug(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower()
    return (s or "project")[:60]
