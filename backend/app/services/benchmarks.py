"""Manual-takeoff benchmarks: upload, column mapping, comparison, report and workbook.

Loads rows from the DB and calls the pure library in :mod:`app.benchmark`. The uploaded
file is kept under ``projects/{project_id}/benchmarks/{benchmark_id}/`` and re-read when the
estimator changes the column mapping. The comparison is always computed against the
project's current takeoff, so corrections on the drawings show up at once.

Correction effort comes from the change history (``audit_events``) when that table exists,
and from the items' own status (manual / edited / verified) otherwise.
"""
from __future__ import annotations

import hashlib
import json
import logging
import shutil
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, Optional

from sqlalchemy import MetaData, Table, inspect, select
from sqlalchemy.orm import Session

from app import storage
from app.benchmark import compare as compare_lib
from app.benchmark import parse
from app.benchmark import report as report_lib
from app.benchmark import workbook
from app.models import Document, Project, utcnow
from app.models_benchmark import Benchmark
from app.schemas_benchmark import (
    BenchmarkDetail,
    BenchmarkOut,
    BenchmarkSettings,
    BenchmarkStats,
    BenchmarkUpdate,
    Comparison,
    CorrectionEffort,
    ManualLine,
    SheetEffort,
    WorksheetMapping,
)
from app.pipeline import pdf_extract
from app.schemas import SheetOut, Takeoff
from app.services import history_admin, project_settings
from app.services import takeoff as takeoff_service
from app.services.errors import InvalidInput, ServiceError
from app.services.serializers import document_out
from app.takeoff import compute

log = logging.getLogger(__name__)

#: Upload limit for a manual takeoff (a spreadsheet, not a drawing set).
MAX_BENCHMARK_BYTES = 20 * 1024 * 1024
_CHUNK = 1024 * 1024
#: Gaps longer than this between two recorded changes count as a break, not review time.
IDLE_CAP_MINUTES = 5.0
#: Item kinds in the change history.
_ITEM_KINDS = frozenset({"pipe", "fitting", "fixture"})
#: Per-page text statistics for the report (drawing characteristics), cached in the project.
TEXT_STATS_FILE = "sheet_text.json"
MAX_TEXT_STAT_SHEETS = 400


class PayloadTooLarge(ServiceError):
    status_code = 413


class UnsupportedMedia(ServiceError):
    status_code = 415


# ----------------------------------------------------------------------- storage

def benchmark_dir(project_id: str, benchmark_id: str) -> Path:
    return storage.resolve_inside(storage.project_dir(project_id) / "benchmarks", benchmark_id)


def source_path(bm: Benchmark) -> Path:
    return storage.resolve_inside(benchmark_dir(bm.project_id, bm.id), bm.stored_name)


def _read_upload(fileobj: BinaryIO) -> bytes:
    chunks: list[bytes] = []
    size = 0
    while chunk := fileobj.read(_CHUNK):
        size += len(chunk)
        if size > MAX_BENCHMARK_BYTES:
            raise PayloadTooLarge(f"The file is larger than {MAX_BENCHMARK_BYTES // (1024 * 1024)} MB; a takeoff spreadsheet should be much smaller.")
        chunks.append(chunk)
    return b"".join(chunks)


def _stored_name(filename: str, data: bytes) -> str:
    lower = filename.lower()
    if lower.endswith(".xlsm"):
        return "source.xlsm"
    if lower.endswith(".xlsx") or data[:4] == b"PK\x03\x04":
        return "source.xlsx"
    return "source.csv"


def _check_type(filename: str, data: bytes) -> None:
    lower = filename.lower()
    if lower.endswith(".xls"):
        raise UnsupportedMedia("Old Excel .xls files can't be read. Save the file as .xlsx (File > Save As) and upload it again.")
    if not lower.endswith(parse.ACCEPTED_SUFFIXES) and data[:4] != b"PK\x03\x04":
        raise UnsupportedMedia("Upload the manual takeoff as an Excel (.xlsx) or CSV file.")
    if data[:5] == b"%PDF-":
        raise UnsupportedMedia("This is a PDF. Upload the manual takeoff as an Excel (.xlsx) or CSV file.")


# -------------------------------------------------------------------- read / parse

def _grids(bm: Benchmark) -> tuple[list[parse.Grid], list[str]]:
    path = source_path(bm)
    if not path.is_file():
        return [], ["The uploaded file is no longer on the server; upload it again to change the columns."]
    try:
        return parse.read_file(path.read_bytes(), bm.filename)
    except parse.ParseError as exc:
        return [], [str(exc)]


def _mappings(bm: Benchmark) -> list[WorksheetMapping]:
    out = []
    for raw in bm.mapping or []:
        try:
            out.append(WorksheetMapping.model_validate(raw))
        except Exception:  # pragma: no cover - stored by us
            log.warning("benchmark %s: unreadable mapping entry dropped", bm.id)
    return out


def lines_of(bm: Benchmark) -> list[ManualLine]:
    out = []
    for raw in bm.lines or []:
        try:
            out.append(ManualLine.model_validate(raw))
        except Exception:  # pragma: no cover - stored by us
            log.warning("benchmark %s: unreadable line dropped", bm.id)
    return out


def settings_of(bm: Benchmark) -> BenchmarkSettings:
    try:
        return BenchmarkSettings.model_validate(bm.settings or {})
    except Exception:
        return BenchmarkSettings()


def _apply_parse(bm: Benchmark, grids: list[parse.Grid], mappings: list[WorksheetMapping], warnings: list[str]) -> None:
    lines = parse.read_lines(grids, mappings)
    bm.mapping = [m.model_dump(mode="json") for m in mappings]
    bm.lines = [line.model_dump(mode="json") for line in lines]
    bm.stats = parse.stats(lines, parse.rows_read(grids, mappings))
    notes = list(warnings)
    if not any(m.included for m in mappings):
        notes.append("No worksheet with a quantity column was found. Check the columns.")
    elif not any(line.compared for line in lines):
        notes.append("No line could be compared. Check that the right columns are selected.")
    bm.warnings = notes


# --------------------------------------------------------------------- serializers

def benchmark_out(bm: Benchmark) -> BenchmarkOut:
    return BenchmarkOut(
        id=bm.id,
        project_id=bm.project_id,
        name=bm.name,
        filename=bm.filename,
        size_bytes=bm.size_bytes or 0,
        created_at=bm.created_at,
        updated_at=bm.updated_at,
        stats=BenchmarkStats.model_validate(bm.stats or {}),
        warnings=list(bm.warnings or []),
    )


def benchmark_detail(bm: Benchmark) -> BenchmarkDetail:
    grids, problems = _grids(bm)
    mappings = _mappings(bm)
    base = benchmark_out(bm)
    return BenchmarkDetail(
        **base.model_dump(exclude={"warnings"}),
        warnings=list(base.warnings) + [p for p in problems if p not in base.warnings],
        mapping=mappings,
        settings=settings_of(bm),
        lines=lines_of(bm),
        previews=parse.previews(grids, mappings),
    )


def list_benchmarks(session: Session, project: Project) -> list[BenchmarkOut]:
    rows = session.scalars(
        select(Benchmark).where(Benchmark.project_id == project.id).order_by(Benchmark.created_at.desc(), Benchmark.id)
    )
    return [benchmark_out(b) for b in rows]


# --------------------------------------------------------------------------- CRUD

def create(session: Session, project: Project, fileobj: BinaryIO, filename: Optional[str], name: Optional[str]) -> Benchmark:
    filename = storage.safe_filename(filename, default="manual-takeoff.xlsx")
    data = _read_upload(fileobj)
    if not data:
        raise InvalidInput("The file is empty.")
    _check_type(filename, data)
    try:
        grids, warnings = parse.read_file(data, filename)
    except parse.ParseError as exc:
        raise InvalidInput(str(exc)) from exc
    mappings = parse.detect_mappings(grids)
    stem = filename.rsplit(".", 1)[0] if "." in filename else filename
    bm = Benchmark(
        project_id=project.id,
        name=((name or "").strip() or stem)[:300],
        filename=filename,
        stored_name=_stored_name(filename, data),
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        settings={},
    )
    _apply_parse(bm, grids, mappings, warnings)
    session.add(bm)
    session.flush()
    history_admin.record_benchmark_upload(session, bm)
    directory = benchmark_dir(project.id, bm.id)
    directory.mkdir(parents=True, exist_ok=True)
    try:
        (directory / bm.stored_name).write_bytes(data)
        session.commit()
    except BaseException:
        session.rollback()
        shutil.rmtree(directory, ignore_errors=True)
        raise
    session.refresh(bm)
    return bm


def update(session: Session, bm: Benchmark, body: BenchmarkUpdate) -> Benchmark:
    before = history_admin.benchmark_state(bm)
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise InvalidInput("The name can't be empty.")
        bm.name = name[:300]
    if body.settings is not None:
        bm.settings = body.settings.model_dump(mode="json")
    if body.redetect or body.mapping is not None:
        grids, problems = _grids(bm)
        if not grids:
            raise InvalidInput(problems[0] if problems else "The uploaded file can't be read again.")
        if body.redetect:
            mappings = parse.detect_mappings(grids)
        else:
            mappings = _validated_mapping(body.mapping or [], grids, _mappings(bm))
        _apply_parse(bm, grids, mappings, [w for w in (bm.warnings or []) if w.startswith("Only the first")])
    bm.updated_at = utcnow()
    history_admin.record_benchmark_update(session, bm, before, redetect=body.redetect)
    session.commit()
    session.refresh(bm)
    return bm


def _validated_mapping(
    given: list[WorksheetMapping], grids: list[parse.Grid], stored: list[WorksheetMapping]
) -> list[WorksheetMapping]:
    by_name = {g.name: g for g in grids}
    previous = {m.name: m for m in stored}
    seen: set[str] = set()
    out: list[WorksheetMapping] = []
    for m in given:
        grid = by_name.get(m.name)
        if grid is None:
            raise InvalidInput(f"The file has no worksheet named “{m.name}”.")
        if m.name in seen:
            raise InvalidInput(f"Worksheet “{m.name}” is listed twice.")
        seen.add(m.name)
        n_cols = max(grid.n_cols, 1)
        for role, col in m.columns.items():
            if not 0 <= col < n_cols:
                raise InvalidInput(f"Column {col + 1} does not exist in “{m.name}” (it has {n_cols} columns).")
        if m.header_row is not None and m.header_row > max(len(grid.rows), 1):
            raise InvalidInput(f"Row {m.header_row} does not exist in “{m.name}”.")
        old = previous.get(m.name)
        changed = old is None or (old.included, old.header_row, old.columns) != (m.included, m.header_row, m.columns)
        out.append(m.model_copy(update={"detected": (old.detected if old and not changed else False), "note": (old.note if old and not changed else None)}))
    for g in grids:  # worksheets left out of the request keep their stored mapping
        if g.name not in seen:
            out.append(previous.get(g.name) or parse.detect_mapping(g))
    order = {g.name: i for i, g in enumerate(grids)}
    out.sort(key=lambda m: order.get(m.name, 1_000))
    return out


def delete(session: Session, bm: Benchmark) -> None:
    project_id, bid = bm.project_id, bm.id
    history_admin.record_benchmark_delete(session, bm)
    session.delete(bm)
    session.commit()
    try:
        directory = benchmark_dir(project_id, bid)
        if directory.exists():
            shutil.rmtree(directory, ignore_errors=True)
    except storage.UnsafePathError:  # pragma: no cover - ids are ours
        pass


# ---------------------------------------------------------------------- comparison

@dataclass
class ComparisonRun:
    """A comparison and what it was computed from (for the report and the workbook)."""

    benchmark: Benchmark
    project: Project
    comparison: Comparison
    takeoff: Takeoff
    items: takeoff_service.ProjectItems
    labels: dict[str, str]
    lines: list[ManualLine]


def comparison(session: Session, bm: Benchmark) -> ComparisonRun:
    project = session.get(Project, bm.project_id)
    if project is None:  # pragma: no cover - cascade deletes benchmarks with the project
        raise InvalidInput("The project of this manual takeoff no longer exists.")
    settings = settings_of(bm)
    lines = lines_of(bm)
    include_existing = compare_lib.effective_include_existing(
        lines, settings, project_settings.load_effective(project).include_existing
    )
    takeoff, items = takeoff_service.build(session, project, include_existing, None)
    result = compare_lib.compare(
        lines, takeoff, settings, include_existing=include_existing, benchmark_id=bm.id, project_id=project.id
    )
    labels = compute.sheet_labels([s for s in items.sheets if s.included], items.filenames)
    result.correction = correction_effort(session, project, items, labels)
    result.acceptance = compare_lib.acceptance(result, settings, result.correction, flagged_items(items, include_existing))
    return ComparisonRun(bm, project, result, takeoff, items, labels, lines)


def comparison_xlsx(run: ComparisonRun) -> bytes:
    return workbook.to_xlsx(run.comparison, run.lines, run.project.name, run.benchmark.name)


def report(session: Session, run: ComparisonRun, fmt: str) -> str:
    """The feasibility report as Markdown (``fmt="md"``) or a standalone HTML page."""
    docs = [
        document_out(d)
        for d in session.scalars(
            select(Document).where(Document.project_id == run.project.id).order_by(Document.created_at, Document.id)
        )
    ]
    title, blocks = report_lib.build(report_lib.ReportInput(
        project_name=run.project.name,
        benchmark_name=run.benchmark.name,
        benchmark_filename=run.benchmark.filename,
        comparison=run.comparison,
        takeoff=run.takeoff,
        sheets=run.items.sheets,
        documents=docs,
        labels=run.labels,
        lines=run.lines,
        sheet_text=sheet_text_stats(run.project.id, run.items.sheets),
    ))
    return report_lib.to_markdown(title, blocks) if fmt == "md" else report_lib.to_html(title, blocks)


def sheet_text_stats(project_id: str, sheets: list[SheetOut]) -> dict[str, Optional[report_lib.SheetText]]:
    """Text spans per sheet (and how many came from SHX comments), cached per page on disk."""
    cache_file = storage.project_dir(project_id) / "benchmarks" / TEXT_STATS_FILE
    try:
        cache: dict[str, list[int]] = json.loads(cache_file.read_text()) if cache_file.is_file() else {}
    except (OSError, ValueError):
        cache = {}
    out: dict[str, Optional[report_lib.SheetText]] = {}
    changed = False
    for i, sheet in enumerate(sheets):
        key = f"{sheet.document_id}:{sheet.page_index}"
        if key in cache and len(cache[key]) == 2:
            out[sheet.id] = report_lib.SheetText(spans=cache[key][0], shx=cache[key][1])
            continue
        if (sheet.is_raster and not sheet.has_vector) or i >= MAX_TEXT_STAT_SHEETS:
            out[sheet.id] = None
            continue
        try:
            page = pdf_extract.load_page(str(storage.document_dir(project_id, sheet.document_id)), sheet.page_index)
            texts = list(page.texts or [])
            stat = [len(texts), sum(1 for t in texts if (getattr(t, "font", "") or "").upper() == "SHX")]
        except Exception:  # cache missing or written by another version: unknown
            log.debug("No text statistics for sheet %s", sheet.id, exc_info=True)
            out[sheet.id] = None
            continue
        cache[key] = stat
        changed = True
        out[sheet.id] = report_lib.SheetText(spans=stat[0], shx=stat[1])
    if changed:
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps(cache))
        except OSError:  # pragma: no cover - read-only data dir: recompute next time
            pass
    return out


def flagged_items(items: takeoff_service.ProjectItems, include_existing: bool) -> int:
    """Items the review queue still flags, counted like the takeoff counts them.

    Included sheets only; detected items in riser / detail views are skipped (they repeat
    the plans), so are existing items when existing work is left out and unmeasured pipe.
    """
    sheets = {s.id: s for s in items.sheets if s.included}
    repeat = {sid: {v.id for v in s.views if v.kind in ("riser", "detail")} for sid, s in sheets.items()}

    def counted(item) -> bool:
        if item.sheet_id not in sheets:
            return False
        if item.source != "manual" and item.view_id is not None and item.view_id in repeat[item.sheet_id]:
            return False
        return include_existing or not getattr(item, "existing", False)

    n = sum(1 for p in items.pipes if counted(p) and (p.length_ft or 0) > 0 and compute.needs_review("pipe", p))
    n += sum(1 for f in items.fittings if counted(f) and compute.needs_review("fitting", f))
    n += sum(1 for f in items.fixtures if counted(f) and compute.needs_review("fixture", f))
    return n


def correction_effort(
    session: Session, project: Project, items: takeoff_service.ProjectItems, labels: dict[str, str]
) -> CorrectionEffort:
    history = None
    try:
        history = _history_effort(session, project.id, labels)
    except Exception:  # the history is optional: never fail the comparison over it
        log.warning("Could not read the change history of project %s", project.id, exc_info=True)
    return history if history is not None else _item_effort(items, labels)


def _item_effort(items: takeoff_service.ProjectItems, labels: dict[str, str]) -> CorrectionEffort:
    per: dict[str, SheetEffort] = {}
    for kind_rows in (items.pipes, items.fittings, items.fixtures):
        for item in kind_rows:
            if item.sheet_id not in labels:
                continue
            e = per.setdefault(item.sheet_id, SheetEffort(sheet_id=item.sheet_id, sheet=labels[item.sheet_id]))
            if item.source == "manual":
                e.additions += 1
            elif item.status == "edited":
                e.edits += 1
            if item.status == "verified":
                e.verified += 1
    sheets = sorted(
        (e for e in per.values() if e.additions or e.edits or e.verified),
        key=lambda e: compute.natural_sort_key(e.sheet),
    )
    return CorrectionEffort(
        source="items",
        note=(
            "From the items as they are now: added by hand, edited, verified. Deletions are not known "
            "without the change history."
        ),
        sheets=sheets,
        additions=sum(e.additions for e in sheets),
        edits=sum(e.edits for e in sheets),
        deletions=None,
        verified=sum(e.verified for e in sheets),
    )


def _history_effort(session: Session, project_id: str, labels: dict[str, str]) -> Optional[CorrectionEffort]:
    bind = session.get_bind()
    insp = inspect(bind)
    if not insp.has_table("audit_events"):
        return None
    cols = {c["name"] for c in insp.get_columns("audit_events")}
    if not {"project_id", "action", "created_at"} <= cols:
        return None
    table = Table("audit_events", MetaData(), autoload_with=bind)
    wanted = [table.c[name] for name in ("action", "created_at", "entity_type", "sheet_id", "sheet_label", "item_count", "actor_name") if name in cols]
    rows = session.execute(select(*wanted).where(table.c.project_id == project_id).order_by(table.c.created_at)).mappings().all()
    if not rows:
        return None

    per: dict[str, SheetEffort] = {}
    times: dict[str, list[datetime]] = defaultdict(list)
    events = 0
    for row in rows:
        if (row.get("actor_name") or "") == "System":
            continue  # automatic analysis, not the estimator
        action = str(row.get("action") or "")
        entity = str(row.get("entity_type") or "")
        if action in ("upload", "analyze") or entity in ("project", "settings", "approval", "document", "benchmark"):
            continue
        sheet_id = row.get("sheet_id")
        label = labels.get(sheet_id or "") or (row.get("sheet_label") or "") or "Project-wide"
        key = sheet_id or label
        e = per.setdefault(key, SheetEffort(sheet_id=sheet_id, sheet=label))
        n = max(int(row.get("item_count") or 0), 1)
        is_items = entity in _ITEM_KINDS or int(row.get("item_count") or 0) > 0
        if is_items and action in ("create", "find_similar"):
            e.additions += n
        elif is_items and action == "delete":
            e.deletions += n
        elif is_items and action == "restore":  # undo of a delete: the deletion is cancelled
            e.deletions = max(0, e.deletions - n)
        elif is_items and action == "update":
            e.edits += n
        elif action == "verify":
            e.verified += n
        else:
            e.other += 1
        events += 1
        at = row.get("created_at")
        if isinstance(at, datetime):
            times[key].append(at)
    if not events:
        return None
    for key, stamps in times.items():
        per[key].active_minutes = _active_minutes(stamps)
    sheets = sorted(per.values(), key=lambda e: (e.sheet == "Project-wide", compute.natural_sort_key(e.sheet)))
    total_minutes = sum(e.active_minutes or 0 for e in sheets)
    return CorrectionEffort(
        source="history",
        note=(
            "From the change history: items the estimator added, edited, deleted and verified, per sheet. "
            f"Review time counts the time between recorded changes, with breaks over {IDLE_CAP_MINUTES:g} minutes left out."
        ),
        sheets=sheets,
        additions=sum(e.additions for e in sheets),
        edits=sum(e.edits for e in sheets),
        deletions=sum(e.deletions for e in sheets),
        verified=sum(e.verified for e in sheets),
        active_minutes=round(total_minutes, 1) if total_minutes else None,
        events=events,
    )


def _active_minutes(stamps: list[datetime]) -> Optional[float]:
    if not stamps:
        return None
    norm = sorted(s.replace(tzinfo=None) if s.tzinfo else s for s in stamps)
    total = 1.0  # the first change took some looking
    for a, b in zip(norm, norm[1:]):
        total += min((b - a).total_seconds() / 60.0, IDLE_CAP_MINUTES)
    return round(total, 1)
