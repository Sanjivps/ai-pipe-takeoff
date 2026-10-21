"""Analysis orchestration — the only pipeline module that touches the database.

``analyze_document`` runs the data flow from docs/ARCHITECTURE.md for one uploaded PDF::

    extract pages ─► create sheet rows (pending, thumbnails visible right away)
                 ─► sheet metadata (title block; vision LLM for image-only / unclear sheets)
                 ─► project legend (legend + schedule sheets, LLM-assisted when enabled)
                 ─► per analyzable sheet: views/scale, labels, fixture tags, pipes, fixtures
                 ─► persist rows (sheet by sheet, so the UI fills in progressively)

Each step is guarded: a failure on one sheet (or in one detector) degrades to a warning on
that sheet; only a failure to read the document at all fails the job.

The pipeline modules are imported lazily through ``importlib`` (``_mod``) so this module
works while they are being developed, and tests can substitute fakes via ``sys.modules``.
"""
from __future__ import annotations

import importlib
import json
import logging
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import replace
from pathlib import Path
from types import ModuleType
from typing import Optional, TypeVar

from sqlalchemy import delete, func, select

from app import db, storage
from app.config import get_settings
from app.models import Document, Fitting, Fixture, Pipe, Project, Sheet
from app.pipeline.types import (
    Legend,
    PageData,
    PipeDetectionResult,
    PipelineSettings,
    ScaleInfo,
    SheetAnalysis,
    SheetMeta,
    View,
    legend_from_dict,
    to_json,
)
from app.services import persistence, project_settings, validation

log = logging.getLogger(__name__)

Progress = Callable[[float, Optional[str]], None]
T = TypeVar("T")

RASTER_WARNING = "Image-only sheet — automatic detection requires a vector PDF; use manual tools."
NO_VECTOR_WARNING = "Not enough vector linework on this sheet for automatic detection; use manual tools."
#: Below this title-block confidence we ask the vision LLM (when enabled) to classify the sheet.
LLM_META_CONFIDENCE = 0.5
_LEGEND_SHEET_TYPES = ("legend", "schedule", "cover")

# Progress budget (fractions of the whole job).
_P_EXTRACT = (0.02, 0.40)
_P_META = (0.40, 0.50)
_P_LEGEND = (0.50, 0.55)
_P_DETECT = (0.55, 0.99)


def _mod(name: str) -> ModuleType:
    return importlib.import_module(f"app.pipeline.{name}")


def _span(progress: Progress, start: float, end: float) -> Progress:
    """Map a sub-task's 0..1 progress into ``[start, end]`` of the job."""

    def sub(fraction: float, message: Optional[str] = None) -> None:
        try:
            f = min(1.0, max(0.0, float(fraction)))
        except (TypeError, ValueError):
            f = 0.0
        progress(start + (end - start) * f, message)

    return sub


def _guard(warnings: list[str], what: str, fn: Callable[[], T], default: T) -> T:
    """Run one detector step; on failure log, record a readable warning and use ``default``."""
    try:
        result = fn()
    except Exception as exc:  # noqa: BLE001 - detectors must never sink the whole sheet
        log.warning("%s failed", what, exc_info=True)
        warnings.append(f"{what} failed ({type(exc).__name__}: {str(exc)[:200]})")
        return default
    return default if result is None else result


def llm_enabled(use_llm_setting: bool) -> bool:
    if not use_llm_setting:
        return False
    try:
        return bool(_mod("llm").is_available())
    except Exception:
        return False


def sheet_label(meta: SheetMeta, page_index: int) -> str:
    return meta.sheet_number or f"page {page_index + 1}"


# ----------------------------------------------------------------- per-sheet analysis

def analyze_page(
    page: PageData,
    meta: SheetMeta,
    legend: Optional[Legend],
    settings: PipelineSettings,
    *,
    progress: Optional[Progress] = None,
) -> SheetAnalysis:
    """Run every detector on one vector page. Pure (no DB); never raises for detector bugs.

    Each detector (and its module import) is guarded separately, so a missing or broken
    detector costs only its own output plus a warning on the sheet.
    """
    warnings: list[str] = []
    report = progress or (lambda _f, _m=None: None)
    label = sheet_label(meta, page.index)

    report(0.05, f"Finding views and scale on {label}")
    views: list[View] = _guard(warnings, "View detection", lambda: list(_mod("scale_views").detect_views(page)), [])
    scale = _guard(warnings, "Scale detection", lambda: _mod("scale_views").primary_scale(views, page), ScaleInfo())
    if not isinstance(scale, ScaleInfo):
        warnings.append("Scale detection returned an invalid result")
        scale = ScaleInfo()

    report(0.2, f"Reading pipe labels on {label}")
    labels = _guard(warnings, "Pipe label reading", lambda: list(_mod("labels").find_pipe_labels(page, legend)), [])
    tags = _guard(warnings, "Fixture tag reading", lambda: list(_mod("fixtures").find_fixture_tags(page, legend)), [])

    report(0.35, f"Detecting pipes on {label}")
    detection = _guard(
        warnings,
        "Pipe detection",
        lambda: _mod("pipe_network").detect_pipes(page, labels, views, legend, settings),
        PipeDetectionResult(),
    )
    if not isinstance(detection, PipeDetectionResult):
        warnings.append("Pipe detection returned an invalid result")
        detection = PipeDetectionResult()

    report(0.85, f"Counting fixtures on {label}")
    fixtures = _guard(
        warnings, "Fixture detection", lambda: list(_mod("fixtures").detect_fixtures(page, tags, legend, views)), []
    )

    if not scale.pts_per_ft and not scale.nts and not any(getattr(v.scale, "pts_per_ft", None) for v in views):
        warnings.append("No drawing scale found — calibrate the sheet to measure pipe lengths.")
    return SheetAnalysis(
        meta=meta,
        views=views,
        scale=scale,
        pipes=list(detection.pipes or []),
        fittings=list(detection.fittings or []),
        fixtures=fixtures,
        style_stats=list(detection.style_stats or []),
        warnings=[*(str(w) for w in detection.warnings or []), *warnings],
    )


def _detect_meta(page: PageData, image_path: Path, use_llm: bool, warnings: list[str]) -> SheetMeta:
    meta: SheetMeta = SheetMeta()
    if not page.is_raster:
        meta = _guard(warnings, "Title block reading", lambda: _mod("sheet_meta").analyze_sheet_meta(page), SheetMeta())
    if use_llm and (page.is_raster or meta.confidence < LLM_META_CONFIDENCE):
        llm_meta = _guard(warnings, "AI sheet classification", lambda: _mod("llm").classify_sheet(str(image_path)), None)
        if llm_meta is not None and llm_meta.confidence >= meta.confidence:
            meta = replace(
                llm_meta,
                sheet_number=llm_meta.sheet_number or meta.sheet_number,
                title=llm_meta.title or meta.title,
            )
    return meta


def _build_legend(pages: list[PageData], metas: list[SheetMeta], doc_dir: Path, use_llm: bool) -> Optional[Legend]:
    warnings: list[str] = []
    legend: Legend = _guard(warnings, "Legend reading", lambda: _mod("legend").build_legend(pages, metas), Legend())
    if use_llm:
        llm = _mod("llm")
        for page, meta in zip(pages, metas):
            if meta.sheet_type not in _LEGEND_SHEET_TYPES:
                continue
            image = str(doc_dir / page.image)
            size = (page.width, page.height)
            extra = _guard(warnings, "AI legend reading", lambda: llm.read_legend(image, page_size=size), None)
            if extra is not None:
                legend = _guard(warnings, "Legend merge", lambda: _mod("legend").merge_legends(legend, extra), legend)
            if meta.sheet_type == "schedule":
                tags = _guard(warnings, "AI schedule reading", lambda: llm.read_schedule(image), {})
                if isinstance(tags, dict):
                    for tag, info in tags.items():  # vector-parsed schedule rows take precedence
                        legend.fixture_tags.setdefault(str(tag).upper(), info)
    for w in warnings:
        log.warning("Legend: %s", w)
    try:
        path = doc_dir / storage.CACHE_DIR / storage.LEGEND_JSON
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(to_json(legend), encoding="utf-8")
    except Exception:
        log.warning("Could not cache legend", exc_info=True)
    return legend


def load_legend(project_id: str, document_id: str) -> Optional[Legend]:
    path = storage.legend_path(project_id, document_id)
    try:
        return legend_from_dict(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return None
    except Exception:
        log.warning("Ignoring unreadable legend cache %s", path, exc_info=True)
        return None


# ------------------------------------------------------------------ analyze_document

def _doc_kind(pages: list[PageData]) -> str:
    raster = sum(1 for p in pages if p.is_raster)
    return "raster" if raster == len(pages) else "vector" if raster == 0 else "mixed"


def _cleanup_if_deleted(project_id: str, document_id: str) -> bool:
    """If the document was deleted while we worked, remove files we (re)created."""
    with db.session_scope() as s:
        exists = s.get(Document, document_id) is not None
    if not exists:
        storage.delete_document_dir(project_id, document_id)
    return not exists


def _llm_budget(document_id: str, use_llm: bool) -> AbstractContextManager[object]:
    """Scope the vision-LLM call budget to this document's run (no-op when LLM is off)."""
    if use_llm:
        try:
            return _mod("llm").document_budget(document_id)
        except Exception:
            log.debug("LLM budget scope unavailable", exc_info=True)
    return nullcontext()


def analyze_document(document_id: str, progress: Progress) -> None:
    """Analyze an uploaded document end to end (job entry point; see module docstring)."""
    with db.session_scope() as s:
        doc = s.get(Document, document_id)
        if doc is None:
            return
        project_id = doc.project_id
        use_llm = llm_enabled(project_settings.load(doc.project).use_llm)
    try:
        with _llm_budget(document_id, use_llm):
            _analyze_document(document_id, progress, use_llm)
    except Exception:
        if _cleanup_if_deleted(project_id, document_id):
            return  # deleted mid-run: the failure is moot, nothing left to report on
        raise


def _analyze_document(document_id: str, progress: Progress, use_llm: bool) -> None:
    with db.session_scope() as s:
        doc = s.get(Document, document_id)
        if doc is None:
            return
        settings = project_settings.load(doc.project)
        project_id = doc.project_id
        doc.status = "processing"
        doc.error = None

    doc_dir = storage.ensure_document_dir(project_id, document_id)
    pdf_path = storage.source_pdf_path(project_id, document_id)

    # 1. Extraction + rendering --------------------------------------------------------
    progress(_P_EXTRACT[0], "Reading drawing set")
    pages: list[PageData] = list(
        _mod("pdf_extract").extract_document(
            str(pdf_path),
            str(doc_dir),
            render_dpi=get_settings().RENDER_DPI,
            progress=_span(progress, *_P_EXTRACT),
        )
        or []
    )
    if not pages:
        raise RuntimeError("No pages could be read from the PDF")
    pages.sort(key=lambda p: p.index)
    n = len(pages)

    # 2. Sheet rows right away so thumbnails show while we analyze --------------------
    with db.session_scope() as s:
        doc = s.get(Document, document_id)
        if doc is None:
            storage.delete_document_dir(project_id, document_id)
            return
        s.execute(delete(Sheet).where(Sheet.document_id == document_id))  # re-run: start clean
        rows = [persistence.new_sheet_from_page(project_id, document_id, p) for p in pages]
        s.add_all(rows)
        s.flush()
        sheet_ids = [r.id for r in rows]
        doc.page_count = n
        doc.kind = _doc_kind(pages)

    # 3. Sheet metadata ------------------------------------------------------------------
    metas: list[SheetMeta] = []
    meta_progress = _span(progress, *_P_META)
    for i, (page, sheet_id) in enumerate(zip(pages, sheet_ids)):
        meta_progress(i / n, f"Reading sheet {i + 1} of {n}")
        warnings: list[str] = []
        meta = _detect_meta(page, doc_dir / page.image, use_llm, warnings)
        metas.append(meta)
        with db.session_scope() as s:
            sheet = s.get(Sheet, sheet_id)
            if sheet is not None:
                persistence.apply_meta(sheet, meta)
                sheet.warnings = persistence.dedupe([*(sheet.warnings or []), *warnings])

    # 4. Project legend ------------------------------------------------------------------
    _span(progress, *_P_LEGEND)(0.0, "Reading legend and schedules")
    try:
        legend = _build_legend(pages, metas, doc_dir, use_llm)
    except Exception:
        log.warning("Legend assembly failed; analyzing without a legend", exc_info=True)
        legend = None

    # 5. Detection per sheet -------------------------------------------------------------
    base = PipelineSettings(style_overrides=dict(settings.style_overrides), use_llm=use_llm)
    detect_progress = _span(progress, *_P_DETECT)
    totals = {"ready": 0, "pipes": 0, "fittings": 0, "fixtures": 0}
    for i, (page, meta, sheet_id) in enumerate(zip(pages, metas, sheet_ids)):
        label = sheet_label(meta, page.index)
        step = _span(detect_progress, i / n, (i + 1) / n)
        step(0.0, f"Analyzing {label} ({i + 1} of {n})")
        try:
            _analyze_one(sheet_id, page, meta, legend, base, step, totals)
        except Exception as exc:  # noqa: BLE001 - one bad sheet must not fail the set
            log.exception("Analysis of %s failed", label)
            _mark_sheet_error(sheet_id, f"Automatic analysis failed: {type(exc).__name__}: {str(exc)[:300]}")

    # 6. Done ----------------------------------------------------------------------------
    if _cleanup_if_deleted(project_id, document_id):
        return
    with db.session_scope() as s:
        doc = s.get(Document, document_id)
        if doc is not None:
            doc.status = "ready"
            doc.error = None
    progress(
        1.0,
        f"Analyzed {totals['ready']} of {n} sheets — {totals['pipes']} pipes, "
        f"{totals['fittings']} fittings, {totals['fixtures']} fixtures",
    )


def _skip_reason(page: PageData, meta: SheetMeta) -> Optional[str]:
    if page.is_raster:
        return RASTER_WARNING
    if not meta.analyze:
        kind = " ".join(x for x in (meta.discipline, meta.sheet_type) if x and x not in ("unknown", "other"))
        return f"Automatic detection skipped ({kind or 'not a piping plan'}) — use Re-analyze to force it."
    if not page.has_vector:
        return NO_VECTOR_WARNING
    return None


def _analyze_one(
    sheet_id: str,
    page: PageData,
    meta: SheetMeta,
    legend: Optional[Legend],
    base: PipelineSettings,
    progress: Progress,
    totals: dict[str, int],
) -> None:
    with db.session_scope() as s:
        sheet = s.get(Sheet, sheet_id)
        if sheet is None:
            return
        reason = _skip_reason(page, meta)
        if reason is not None:
            sheet.status = "skipped"
            sheet.warnings = persistence.dedupe([*(sheet.warnings or []), reason])
            return
        sheet.status = "analyzing"
        sheet_overrides = dict(sheet.style_overrides or {})

    settings = replace(base, style_overrides={**base.style_overrides, **sheet_overrides})
    analysis = analyze_page(page, meta, legend, settings, progress=progress)

    with db.session_scope() as s:
        sheet = s.get(Sheet, sheet_id)
        if sheet is None:
            return
        previous = list(sheet.warnings or [])
        result = persistence.apply_analysis(s, sheet, analysis, keep_reviewed=True)
        sheet.warnings = persistence.dedupe([*previous, *(sheet.warnings or [])])
        sheet.status = "ready"
    totals["ready"] += 1
    totals["pipes"] += result.pipes
    totals["fittings"] += result.fittings
    totals["fixtures"] += result.fixtures


def _mark_sheet_error(sheet_id: str, message: str) -> None:
    try:
        with db.session_scope() as s:
            sheet = s.get(Sheet, sheet_id)
            if sheet is not None:
                sheet.status = "error"
                sheet.warnings = persistence.dedupe([*(sheet.warnings or []), message])
    except Exception:
        log.exception("Could not record error on sheet %s", sheet_id)


# ------------------------------------------------------------------- reanalyze_sheet

def _load_page_data(project_id: str, document_id: str, page_index: int) -> PageData:
    """Cached PageData, falling back to re-extracting the page from the source PDF."""
    pdf_extract = _mod("pdf_extract")
    doc_dir = storage.document_dir(project_id, document_id)
    try:
        return pdf_extract.load_page(str(doc_dir), page_index)
    except Exception:
        log.warning("Page cache unusable for %s/%d; re-extracting", document_id, page_index, exc_info=True)
    import pymupdf

    with pymupdf.open(str(storage.source_pdf_path(project_id, document_id))) as pdf:
        return pdf_extract.extract_page(pdf[page_index], page_index)


def reanalyze_sheet(sheet_id: str, overrides: dict, keep_reviewed: bool, progress: Progress) -> None:
    """Re-run detection on one sheet with merged style overrides.

    ``overrides`` (style key -> system code | None = not a pipe | "" = clear) is merged
    into the sheet's stored overrides; project-level overrides apply underneath. Auto items
    are replaced; with ``keep_reviewed`` manual / verified / edited items survive and new
    detections duplicating them are dropped.
    """
    with db.session_scope() as s:
        sheet = s.get(Sheet, sheet_id)
        if sheet is None:
            return
        project = s.get(Project, sheet.project_id)
        assert project is not None
        settings = project_settings.load(project)
        merged = validation.merge_style_overrides(dict(sheet.style_overrides or {}), dict(overrides or {}))
        sheet.style_overrides = merged
        sheet.status = "analyzing"
        project_id, document_id, page_index = sheet.project_id, sheet.document_id, sheet.page_index
        is_raster = sheet.is_raster
        # An explicit re-analysis always runs detection, whatever the classifier said.
        meta = persistence.stored_meta(sheet)

    label = sheet_label(meta, page_index)
    progress(0.05, f"Loading {label}")
    if is_raster:
        with db.session_scope() as s:
            sheet = s.get(Sheet, sheet_id)
            if sheet is not None:
                sheet.status = "skipped"
                sheet.warnings = persistence.dedupe([*(sheet.warnings or []), RASTER_WARNING])
        progress(1.0, f"{label} is image-only — nothing to detect automatically")
        return

    page = _load_page_data(project_id, document_id, page_index)
    legend = load_legend(project_id, document_id)
    use_llm = llm_enabled(settings.use_llm)
    pipeline_settings = PipelineSettings(style_overrides={**settings.style_overrides, **merged}, use_llm=use_llm)
    analysis = analyze_page(page, meta, legend, pipeline_settings, progress=_span(progress, 0.1, 0.9))

    progress(0.92, f"Saving results for {label}")
    with db.session_scope() as s:
        sheet = s.get(Sheet, sheet_id)
        if sheet is None:
            return
        persistence.apply_analysis(s, sheet, analysis, keep_reviewed=keep_reviewed)
        sheet.status = "ready"
        counts = {
            name: s.scalar(select(func.count()).select_from(model).where(model.sheet_id == sheet_id)) or 0
            for name, model in (("pipes", Pipe), ("fittings", Fitting), ("fixtures", Fixture))
        }
    progress(1.0, f"Re-analyzed {label} — {counts['pipes']} pipes, {counts['fittings']} fittings, {counts['fixtures']} fixtures")


__all__ = ["analyze_document", "reanalyze_sheet", "analyze_page", "RASTER_WARNING"]
