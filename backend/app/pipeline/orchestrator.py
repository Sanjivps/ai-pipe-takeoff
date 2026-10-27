"""Analysis orchestration — the only pipeline module that touches the database.

``analyze_document`` runs the data flow from docs/ARCHITECTURE.md for one uploaded PDF::

    extract pages ─► create sheet rows (pending, thumbnails visible right away)
                 ─► sheet metadata (title block; vision LLM for image-only / unclear sheets)
                 ─► project legend (legend + schedule sheets; LLM only where the vector
                    parser found nothing) ─► legend symbol library (once per document)
                 ─► per analyzable sheet: views/scale, labels, fixture tags, pipes, fixtures
                 ─► persist rows (sheet by sheet, so the UI fills in progressively)

Each detector step is guarded: a failure on one sheet (or in one detector) degrades to a
warning on that sheet; only a failure to read the document at all fails the job.

The pipeline modules are plain imports: a missing or broken module is a loud import error
(tests substitute fakes by patching this module's attributes, see tests/api_helpers.py).

Vision-LLM assists run only when ``llm.is_available()`` and the project's ``use_llm``
setting allow it, inside ``llm.document_budget(document_id)``, and only where geometry
cannot answer: title blocks of image-only / unreadable sheets, and legend / schedule
sheets the vector parser could not read.
"""
from __future__ import annotations

import gc
import json
import logging
import sys
import time
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import replace
from pathlib import Path
from typing import Any, Optional, TypeVar

from sqlalchemy import delete, func, select

from app import db, sandbox, storage
from app.config import get_settings
from app.sheet_labels import sheet_label as labels_sheet_label
from app.models import Document, Fitting, Fixture, Pipe, Project, Sheet
from app.schemas import ANALYZE_STEP_STARTS
from app.pipeline import (
    components,
    dxf_extract,
    fixtures,
    iso_risers,
    labels,
    llm,
    materials,
    notes,
    ocr_text,
    pdf_extract,
    pipe_network,
    raster_extract,
    reconcile,
    risers,
    scale_views,
    schedule_check,
    sheet_meta,
)
from app.pipeline import legend as legend_parser
from app.pipeline import sheet_render
from app.pipeline.pdf_extract import ReaderLimits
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
from app.services import persistence, project_settings, spec_materials, validation
from app.services import risers as riser_service
from app.services import history_events, label_check, stats

log = logging.getLogger(__name__)

Progress = Callable[[float, Optional[str]], None]
T = TypeVar("T")

# Sheet warnings and job messages are read by the estimator: plain sentences that say what
# to do next. Technical detail (exception types, stack traces) goes to the server log only.
# The frontend recognizes the scanned-sheet notice by "image-only": keep that phrase.
RASTER_WARNING = ("This is an image-only (scanned) sheet, so it can’t be analyzed automatically. "
                  "Calibrate the scale and take it off with the manual tools.")
NO_VECTOR_WARNING = ("This sheet has too little drawn linework to analyze automatically. "
                     "Take it off with the manual tools.")
#: A riser diagram with no plan linework is skipped on purpose, not left for a manual takeoff: its
#: vertical pipe is measured from the plans' riser marks and the floor elevations it prints.
#: Starts with history_events.NOT_PIPING_NOTE so the job and Activity count it as "not piping"
#: ("7 sheets (3 with piping)", not "3 of 7 sheets analyzed").
RISER_NOTE = (f"{history_events.NOT_PIPING_NOTE} this is a riser diagram. "
              "Vertical pipe is counted from the plans’ riser notes and floor elevations.")
NO_SCALE_WARNING = "No drawing scale was found on this sheet. Calibrate it to measure pipe lengths."
MEASURED_SCALE_WARNING = ("No scale note was found, so the scale ({scale}) was measured from the dimensions. "
                          "Check it by calibrating a known dimension.")
SHEET_FAILED_WARNING = ("Automatic analysis failed on this sheet. You can still take it off manually "
                        "or re-analyze it from More actions.")
INVALID_SCALE_WARNING = "The drawing scale could not be read. Calibrate the sheet to measure pipe lengths."
#: A sheet stamped or noted as not in this contract (sheet_meta.reference_scope): analysed for
#: display, left out of the takeoff. ``{evidence}`` quotes what was read.
REFERENCE_SHEET_WARNING = ("Not in the takeoff: {evidence}, so its work is by others. Its drawing and detected "
                           "items are still shown. If the work is in your scope, turn on In takeoff on the "
                           "Sheets tab.")
#: The same stamp on most sheets of the set reads as the set's issue status (set_scope_guard).
SCOPE_GUARD_WARNING = ("Kept in the takeoff: {evidence}, like most sheets of this set, so it reads as the set’s "
                       "issue status rather than this sheet’s scope. If this sheet’s work is by others, turn off "
                       "In takeoff on the Sheets tab.")
INVALID_PIPES_WARNING = ("Pipes could not be traced automatically on this sheet. Draw them with the manual "
                         "tools or re-analyze it from More actions.")
NO_PAGES_MESSAGE = "No sheets could be read from this PDF. Check that it opens in a PDF viewer, then upload it again."
#: Below this title-block confidence we ask the vision LLM (when enabled) to classify the sheet.
LLM_META_CONFIDENCE = 0.5

# Progress budget (fractions of the whole job).
# The three steps the UI shows ("Step 2 of 3") start at ANALYZE_STEP_STARTS.
_P_EXTRACT = (0.02, ANALYZE_STEP_STARTS[1])
_P_META = (ANALYZE_STEP_STARTS[1], 0.42)
_P_LEGEND = (0.42, ANALYZE_STEP_STARTS[2])
_P_DETECT = (ANALYZE_STEP_STARTS[2], 0.99)


#: analyze_page's progress milestones -> the stage that starts there (per-sheet timings).
_PAGE_STAGES = {0.05: "views_scale", 0.2: "labels", 0.35: "pipes", 0.85: "fixtures", 0.92: "valves_risers"}


class StageClock:
    """Seconds spent per stage: ``lap(name)`` closes the running stage and starts ``name``
    (``None`` just closes it). Repeated stages add up."""

    def __init__(self) -> None:
        self.seconds: dict[str, float] = {}
        self._name: Optional[str] = None
        self._t0 = time.perf_counter()

    def lap(self, name: Optional[str]) -> None:
        now = time.perf_counter()
        if self._name is not None:
            self.seconds[self._name] = round(self.seconds.get(self._name, 0.0) + now - self._t0, 3)
        self._name, self._t0 = name, now

    def reporting(self, progress: Progress, stages: dict[float, str]) -> Progress:
        """``progress`` that also starts the stage its milestone fraction names."""

        def report(fraction: float, message: Optional[str] = None) -> None:
            name = stages.get(fraction)
            if name is not None:
                self.lap(name)
            progress(fraction, message)

        return report


def _publish_timings(progress: Progress, timings: dict[str, Any]) -> None:
    """Hand the run's timings to the job (``jobs._ProgressWriter.set_timings``), if it takes them."""
    setter = getattr(progress, "set_timings", None)
    if callable(setter):
        try:
            setter(timings)
        except Exception:  # noqa: BLE001 - timings are diagnostics only
            log.warning("Could not record the analysis timings", exc_info=True)


def _span(progress: Progress, start: float, end: float) -> Progress:
    """Map a sub-task's 0..1 progress into ``[start, end]`` of the job."""

    def sub(fraction: float, message: Optional[str] = None) -> None:
        try:
            f = min(1.0, max(0.0, float(fraction)))
        except (TypeError, ValueError):
            f = 0.0
        progress(start + (end - start) * f, message)

    return sub


def step_failed_warning(what: str) -> str:
    """The sheet warning for a detector step that failed (``what``: 'reading the pipe labels')."""
    return (f"Automatic analysis could not finish {what} on this sheet, so some items may be missing. "
            "Check the drawing, or re-analyze it from More actions.")


def _guard(warnings: list[str], what: str, fn: Callable[[], T], default: T) -> T:
    """Run one detector step; on failure log the details, record a plain warning and use ``default``.

    ``what`` names the step for the estimator, e.g. "reading the pipe labels".
    """
    try:
        result = fn()
    except Exception:  # noqa: BLE001 - detectors must never sink the whole sheet
        log.warning("Step failed: %s", what, exc_info=True)
        warnings.append(step_failed_warning(what))
        return default
    return default if result is None else result


def llm_enabled(use_llm_setting: bool) -> bool:
    """Whether vision-LLM assists may run: project setting on AND the helpers configured."""
    if not use_llm_setting:
        return False
    try:
        return bool(llm.is_available())
    except Exception:  # noqa: BLE001 - a broken LLM config must not stop the analysis
        log.warning("LLM availability check failed", exc_info=True)
        return False


def sheet_label(meta: SheetMeta, page_index: int) -> str:
    return labels_sheet_label(meta.sheet_number, page_index)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


# ----------------------------------------------------------------- per-sheet analysis

def _measured_fallback(page: PageData, views: list[View], scale: ScaleInfo, warnings: list[str]) -> ScaleInfo:
    """No scale note anywhere: measure the scale from dimension strings (largest plan view)."""
    if scale.pts_per_ft or scale.nts or any(v.scale.pts_per_ft for v in views):
        return scale
    plans = [v for v in views if v.kind == "plan"]
    region = max(plans, key=lambda v: (v.bbox[2] - v.bbox[0]) * (v.bbox[3] - v.bbox[1])).bbox if plans else None
    measured = _guard(
        warnings,
        "measuring the scale from the dimensions",
        lambda: scale_views.infer_scale_from_dimensions(page, region),
        None,
    )
    if not measured or measured <= 0:
        return scale
    text = scale_views.describe_scale(measured)
    return ScaleInfo(
        pts_per_ft=float(measured), text=text, source="measured", confidence=0.7,
        warning=MEASURED_SCALE_WARNING.format(scale=text),
    )


def analyze_page(
    page: PageData,
    meta: SheetMeta,
    legend: Optional[Legend],
    settings: PipelineSettings,
    *,
    symbol_library: Optional[Sequence[Any]] = None,
    progress: Optional[Progress] = None,
) -> SheetAnalysis:
    """Run every detector on one vector page. Pure (no DB); never raises for detector bugs."""
    warnings: list[str] = [str(w) for w in (getattr(page, "warnings", None) or [])]
    clock = StageClock()
    report = clock.reporting(progress or (lambda _f, _m=None: None), _PAGE_STAGES)
    label = sheet_label(meta, page.index)

    report(0.05, f"Finding the views and scale on {label}")
    views: list[View] = _guard(warnings, "finding the drawing views", lambda: list(scale_views.detect_views(page)), [])
    if getattr(page, "cad_views", None):  # CAD viewports: exact scales (DXF / DWG)
        views = _guard(warnings, "reading the CAD viewports", lambda: dxf_extract.with_cad_views(page.cad_views, views),
                       views)
    scale = _guard(warnings, "reading the drawing scale", lambda: scale_views.primary_scale(views, page), ScaleInfo())
    if not isinstance(scale, ScaleInfo):
        warnings.append(INVALID_SCALE_WARNING)
        scale = ScaleInfo()
    scale = _measured_fallback(page, views, scale, warnings)

    report(0.2, f"Reading pipe labels and tags on {label}")
    found_labels = _guard(warnings, "reading the pipe labels", lambda: list(labels.find_pipe_labels(page, legend)), [])
    tags = _guard(warnings, "reading the fixture tags", lambda: list(fixtures.find_fixture_tags(page, legend)), [])

    report(0.35, f"Tracing pipes on {label}")
    detection = _guard(
        warnings,
        "tracing the pipes",
        lambda: pipe_network.detect_pipes(page, found_labels, views, legend, settings),
        PipeDetectionResult(),
    )
    if not isinstance(detection, PipeDetectionResult):
        warnings.append(INVALID_PIPES_WARNING)
        detection = PipeDetectionResult()

    report(0.85, f"Counting fixtures on {label}")
    found_fixtures = _guard(
        warnings,
        "counting the fixtures",
        lambda: list(fixtures.detect_fixtures(page, tags, legend, views, symbol_library=symbol_library)),
        [],
    )
    # pipe materials named in labels
    _guard(warnings, "reading the pipe materials", lambda: materials.annotate_pipes(detection.pipes or [], page), 0)
    # runs drawn in the legend's below-floor line type (material and hangers follow the location)
    _guard(warnings, "reading the below-floor pipe",
           lambda: materials.mark_below_floor(detection.pipes or [], page, legend), 0)
    # riser marks before the schedule check: a pipe turning up / down at one is a stack, not a
    # fixture branch (fixture schedule tags and riser notes often sit side by side)
    report(0.92, f"Finding valves and risers on {label}")
    riser_marks = _guard(warnings, "reading the riser marks",
                         lambda: risers.find_riser_marks(page, views, detection.pipes or [], meta), [])
    # fixture schedule vs drawn branch sizes (review flags only)
    checks = _guard(warnings, "checking the fixture schedule", lambda: schedule_check.check_connections(
        detection.pipes or [], found_fixtures, legend, views, page=page, risers=riser_marks), [])
    if flag := schedule_check.warning_for(schedule_check.flag_pipes(detection.pipes or [], checks)):
        warnings.append(flag)

    # valves / in-line components on the pipes (a valve fixture becomes one), floor levels
    extra_fittings: list[Any] = []
    found = _guard(warnings, "finding the valves on the pipes", lambda: components.detect_components(
        page, detection.pipes or [], found_fixtures, views, legend, symbol_library), None)
    if isinstance(found, components.ComponentResult):
        found_fixtures, extra_fittings = list(found.fixtures), list(found.components)
        # the valves' own strokes traced as pipe are neither fittings nor pipe
        detection.fittings, detection.pipes = components.reconcile_with_valves(
            detection.fittings or [], detection.pipes or [], found, page)
        # ... and a cleanout's or floor drain's strokes are that fixture, not fittings
        detection.fittings = components.reconcile_with_symbols(detection.fittings, found_fixtures, page)
    extra_fittings += riser_marks
    # single-storey isometric riser diagrams: their vertical pieces (heights come from data)
    extra_fittings += _guard(warnings, "reading the riser diagrams", lambda: iso_risers.find_iso_drops(
        page, views, detection.pipes or [], tags, detection.fittings or []), [])
    extra_fittings += _guard(warnings, "reading the notes on vertical drops",
                             lambda: iso_risers.find_note_drops(page, views, tags), [])
    levels = _guard(warnings, "reading the floor levels", lambda: risers.find_levels(page), [])

    if not scale.pts_per_ft and not scale.nts and not any(getattr(v.scale, "pts_per_ft", None) for v in views):
        warnings.append(NO_SCALE_WARNING)
    clock.lap(None)
    return SheetAnalysis(
        meta=meta,
        views=views,
        scale=scale,
        pipes=list(detection.pipes or []),
        fittings=[*(detection.fittings or []), *extra_fittings],
        fixtures=found_fixtures,
        style_stats=list(detection.style_stats or []),
        warnings=[*warnings, *(str(w) for w in detection.warnings or [])],
        levels=list(levels),
        label_digest=_label_digest(page, views, found_labels, meta),
        timings=clock.seconds,
    )


def _label_digest(page: PageData, views: Sequence[View], found_labels: Sequence[Any], meta: SheetMeta
                  ) -> dict[str, Any]:
    """The sheet's labels as compared across the set (``reconcile.sheet_digest``); empty when
    they cannot be read (the cross-sheet check then leaves the sheet alone)."""
    try:
        return reconcile.sheet_digest(page, views, found_labels, meta)
    except Exception:  # noqa: BLE001 - a cross-check must never fail the sheet
        log.warning("Could not digest the labels of page %s", getattr(page, "index", "?"), exc_info=True)
        return {}


def _store_digest(sheet: Sheet, analysis: SheetAnalysis) -> None:
    stored = dict(sheet.meta or {})
    stored[reconcile.DIGEST_KEY] = dict(getattr(analysis, "label_digest", None) or {})
    sheet.meta = stored


def _reconcile(document_id: str, only: Optional[Sequence[str]] = None) -> None:
    """Labels repeated across the sheets of the set (``label_check.apply_document``): a sheet that
    copies existing work starts out of the takeoff, repeated runs go to review."""
    try:
        label_check.apply_document(document_id, only=only)
    except Exception:  # noqa: BLE001 - a cross-check must never fail the job
        log.warning("Cross-sheet label check failed on %s", document_id, exc_info=True)


def _detect_meta(page: PageData, image_path: Path, use_llm: bool, warnings: list[str]) -> SheetMeta:
    """Title-block reading; the vision LLM only for image-only or unreadable title blocks."""
    meta: SheetMeta = _guard(
        warnings, "reading the title block", lambda: sheet_meta.analyze_sheet_meta(page), SheetMeta()
    )
    if page.is_raster and not meta.sheet_number:
        meta = replace(meta, confidence=0.0)
    if use_llm and (page.is_raster or meta.confidence < LLM_META_CONFIDENCE):
        llm_meta = _guard(
            warnings, "reading the title block with AI", lambda: llm.classify_sheet(str(image_path)), None
        )
        if isinstance(llm_meta, SheetMeta) and llm_meta.confidence >= meta.confidence:
            meta = replace(
                llm_meta,
                sheet_number=llm_meta.sheet_number or meta.sheet_number,
                title=llm_meta.title or meta.title,
                reference=meta.reference,  # read from the drawing's own text, not the AI's
            )
    if page.is_raster:
        # A scan stays in the takeoff (traced automatically when its linework could be
        # recovered, else for manual takeoff) unless it is known to be a non-piping sheet.
        meta = replace(meta, analyze=_raster_takeoff_default(meta))
    return meta


_NON_TAKEOFF_SHEET_TYPES = frozenset({"cover", "legend", "schedule", "specs"})
_NON_PIPING_DISCIPLINES = frozenset({"architectural", "electrical", "fire", "civil", "structural"})


def _raster_takeoff_default(meta: SheetMeta) -> bool:
    if meta.sheet_type in _NON_TAKEOFF_SHEET_TYPES or meta.discipline in _NON_PIPING_DISCIPLINES:
        return False
    return True


def _has_legend_content(part: Legend) -> bool:
    return bool(part.line_types or part.symbols or part.abbreviations)


def build_project_legend(
    pages: Sequence[PageData],
    metas: Sequence[SheetMeta],
    doc_dir: Path,
    use_llm: bool,
    progress: Optional[Progress] = None,
) -> Legend:
    """Project legend: vector parse of every page, then the LLM for unread legend/schedule sheets.

    Vector-parsed entries always win (``merge_legends`` keeps the first side's entries;
    LLM schedule rows only fill tags the drawings' own schedule did not define). The LLM is
    asked only about sheets classified ``legend`` / ``schedule`` (or ``cover`` when the set
    has no legend sheet) on which the vector parser found nothing — on a clean vector set
    it is never called.
    """
    warnings: list[str] = []
    legend = Legend()
    parts: list[Legend] = []
    for page, meta in zip(pages, metas):
        part = _vector_legend_part(page, meta, warnings)
        parts.append(part)
        legend = _guard(warnings, "merging the legends", lambda: legend_parser.merge_legends(legend, part), legend)
    for w in warnings:
        log.warning("Legend: %s", w)
    return _llm_legend(legend, pages, metas, parts, doc_dir, use_llm, progress)


def _vector_legend_part(page: PageData, meta: SheetMeta, warnings: list[str]) -> Legend:
    """The vector legend parse of one page (needs the page's full geometry)."""
    return _guard(warnings, "reading the legend", lambda: legend_parser.build_legend([page], [meta]), Legend())


def _llm_legend(
    legend: Legend,
    pages: Sequence[PageData],
    metas: Sequence[SheetMeta],
    parts: Sequence[Legend],
    doc_dir: Path,
    use_llm: bool,
    progress: Optional[Progress] = None,
) -> Legend:
    """Second legend step: the vision LLM for legend / schedule sheets the vector parse
    could not read. ``pages`` may be geometry-free stubs (only index, size and image are
    used); ``parts`` are the per-page vector parses."""
    report = progress or (lambda _f, _m=None: None)
    warnings: list[str] = []
    if use_llm:
        has_legend_sheet = any(m.sheet_type == "legend" for m in metas)
        todo: list[tuple[PageData, bool, bool]] = []
        for page, meta, part in zip(pages, metas, parts):
            wants_legend = meta.sheet_type == "legend" or (meta.sheet_type == "cover" and not has_legend_sheet)
            wants_schedule = meta.sheet_type == "schedule"
            need_legend = wants_legend and not _has_legend_content(part)
            # a paragraph tag list does not make the schedule read: only rows with sizes do
            need_schedule = wants_schedule and not any(t.connections for t in part.fixture_tags.values())
            if need_legend or need_schedule:
                todo.append((page, need_legend, need_schedule))
        for k, (page, need_legend, need_schedule) in enumerate(todo):
            report(k / max(1, len(todo)), f"Reading legend and schedules with AI ({k + 1} of {len(todo)})")
            image = str(doc_dir / page.image)
            if need_legend:
                size = (page.width, page.height)
                extra = _guard(
                    warnings, "reading the legend with AI", lambda: llm.read_legend(image, page_size=size), None
                )
                if isinstance(extra, Legend):
                    legend = _guard(
                        warnings, "merging the legends", lambda: legend_parser.merge_legends(legend, extra), legend
                    )
            if need_schedule:
                rows = _guard(warnings, "reading the schedule with AI", lambda: llm.read_schedule(image), {})
                if isinstance(rows, dict):
                    for tag, info in rows.items():  # the drawings' own schedule rows take precedence
                        key = str(tag).upper()
                        if key in legend.fixture_tags:
                            legend_parser._merge_tag_info(legend.fixture_tags[key], info)
                        else:
                            legend.fixture_tags[key] = info
    for w in warnings:
        log.warning("Legend: %s", w)
    return legend


def _save_legend(legend: Legend, doc_dir: Path) -> None:
    try:
        path = doc_dir / storage.CACHE_DIR / storage.LEGEND_JSON
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(to_json(legend), encoding="utf-8")
    except Exception:  # noqa: BLE001
        log.warning("Could not cache legend", exc_info=True)


def load_legend(project_id: str, document_id: str) -> Optional[Legend]:
    path = storage.legend_path(project_id, document_id)
    try:
        return legend_from_dict(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return None
    except Exception:  # noqa: BLE001
        log.warning("Ignoring unreadable legend cache %s", path, exc_info=True)
        return None


def _symbol_library(legend: Optional[Legend], pages: Sequence[PageData]) -> list[Any]:
    """Legend symbol templates for untagged-fixture matching (built once per document)."""
    if legend is None or not legend.symbols:
        return []
    warnings: list[str] = []
    library = _guard(
        warnings, "building the legend symbol library", lambda: list(fixtures.build_symbol_library(legend, pages)), []
    )
    for w in warnings:
        log.warning("Legend: %s", w)
    return library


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
    return llm.document_budget(document_id) if use_llm else nullcontext()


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


def _extract_progress(progress: Progress) -> Callable[[float, str], None]:
    """pdf_extract's per-page progress, reworded for the estimator."""
    sub = _span(progress, *_P_EXTRACT)
    state = {"n": 0}

    def report(fraction: float, message: str) -> None:
        if fraction <= 0.0:
            n = 0
            for tok in str(message).replace("(", " ").split():
                if tok.isdigit():
                    n = int(tok)
                    break
            state["n"] = n
            sub(0.0, f"Opening the drawing set ({_plural(n, 'sheet')})" if n else "Opening the drawing set")
            return
        n = state["n"]
        done = round(fraction * n) if n else 0
        sub(fraction, f"Reading sheet {done} of {n}" if n else "Reading the sheets")

    return report


def _read_options(doc_dir: Optional[Path] = None) -> "ocr_text.ReadOptions":
    settings = get_settings()
    return ocr_text.ReadOptions(
        ocr_enabled=bool(settings.OCR_ENABLED), ocr_dpi=int(settings.OCR_DPI),
        scan_enabled=bool(getattr(settings, "SCAN_DETECTION", True)),
        cache_dir=str(storage.data_dir() / "ocr_cache"), workdir=str(doc_dir) if doc_dir else None,
        image_regions=bool(getattr(settings, "OCR_IMAGE_REGIONS", False)),
        page_timeout_s=float(getattr(settings, "OCR_PAGE_TIMEOUT_S", 1800)),
        memory_mb=int(getattr(settings, "reader_memory_mb", getattr(settings, "READER_MEMORY_MB", 6144))),
        address_space_mb=int(getattr(settings, "READER_ADDRESS_SPACE_MB", 24576)),
    )


def _reader_limits() -> ReaderLimits:
    """Limits of the process that reads a document's pages (pdf_extract.extract_document)."""
    settings = get_settings()
    return ReaderLimits(page_timeout_s=float(settings.PAGE_TIMEOUT_S), memory_mb=int(settings.reader_memory_mb),
                        address_space_mb=int(settings.READER_ADDRESS_SPACE_MB),
                        max_failed_pages=int(settings.MAX_FAILED_PAGES))


def _page_reader(pdf_path: Path, doc_dir: Path, progress: Progress) -> "ocr_text.PageReader":
    """pdf_extract page hook: OCR the pages whose text is drawn as shapes and trace scanned
    pages (ocr_text / raster_extract), several pages at a time on worker processes."""
    sub = _span(progress, *_P_EXTRACT)
    flush = getattr(progress, "flush", None)  # the job writer throttles; OCR takes a while
    state = {"done": 0, "started": 0}

    def started(index: int, n_pages: int, work: str) -> None:
        state["started"] += 1
        what = "Tracing scanned sheet" if work == ocr_text.WORK_SCAN else "Reading the text on sheet"
        sub(index / max(1, n_pages), f"{what} {index + 1} of {n_pages}")
        if callable(flush):
            flush()

    def done(index: int, n_pages: int, work: str) -> None:
        state["done"] += 1
        # Present tense, like the other progress lines ("Reading sheet 3 of 7").
        sub(index / max(1, n_pages), f"Reading the text, {state['done']} of {_plural(state['started'], 'sheet')} done")

    workers = int(getattr(get_settings(), "OCR_WORKERS", 0) or 0) or None
    return ocr_text.PageReader(str(pdf_path), str(doc_dir), _read_options(doc_dir), workers=workers,
                               on_start=started, on_done=done)


def _analyze_document(document_id: str, progress: Progress, use_llm: bool) -> None:
    with db.session_scope() as s:
        doc = s.get(Document, document_id)
        if doc is None:
            return
        settings = project_settings.load(doc.project)
        project_id = doc.project_id
        source_format = getattr(doc, "source_format", None) or "pdf"
        doc.status = "processing"
        doc.error = None

    doc_dir = storage.ensure_document_dir(project_id, document_id)
    pdf_path = storage.source_pdf_path(project_id, document_id)
    extract = pdf_extract.extract_document
    # PDF pages whose text is drawn as shapes get it back by OCR, scanned pages are traced
    # (on worker processes, while extraction goes on); see ocr_text.PageReader.
    reader: Optional[ocr_text.PageReader] = _page_reader(pdf_path, doc_dir, progress)
    hook: dict[str, Any] = {"page_hook": reader.hook, "page_work": reader.classify, "limits": _reader_limits()}
    if source_format in ("dxf", "dwg"):  # CAD upload: same PageData + artifacts (incl. source.pdf), real text
        extract, pdf_path = dxf_extract.extract_document, dxf_extract.cad_source_path(doc_dir, source_format)
        hook, reader = {}, None

    # 1. Extraction + rendering --------------------------------------------------------
    # Pages come back as geometry-free stubs; each step below loads one page's geometry
    # from the page cache at a time, so memory does not grow with the number of sheets.
    progress(_P_EXTRACT[0], "Opening the drawing set")
    clock = StageClock()
    clock.lap("extract")  # pages, renders, OCR of outlined text and scans
    timings: dict[str, Any] = {"stages": clock.seconds, "sheets": []}
    try:
        stubs: list[PageData] = list(
            extract(
                str(pdf_path),
                str(doc_dir),
                render_dpi=get_settings().RENDER_DPI,
                progress=_extract_progress(progress),
                keep_geometry=False,
                **hook,
            )
            or []
        )
        if reader is not None:
            reader.finish(stubs)
        if not stubs:
            raise RuntimeError(NO_PAGES_MESSAGE)
        stubs.sort(key=lambda p: p.index)
        _analyze_pages(project_id, document_id, doc_dir, stubs, settings, use_llm, progress, clock, timings)
        clock.lap(None)
        timings["seconds"] = round(sum(clock.seconds.values()), 3)
        _publish_timings(progress, timings)
    finally:
        if reader is not None:
            reader.close()
        _release_memory()


def _analyze_pages(
    project_id: str,
    document_id: str,
    doc_dir: Path,
    stubs: list[PageData],
    settings: Any,
    use_llm: bool,
    progress: Progress,
    clock: Optional[StageClock] = None,
    timings: Optional[dict[str, Any]] = None,
) -> None:
    """Steps 2-6 of a document analysis; ``clock`` / ``timings`` (when given) record the
    seconds per step and per analysed sheet (per detection stage)."""
    clock = clock or StageClock()
    timings = timings if timings is not None else {"sheets": []}
    n = len(stubs)
    clock.lap("title_blocks")

    # 2. Sheet rows right away so thumbnails show while we analyze --------------------
    with db.session_scope() as s:
        doc = s.get(Document, document_id)
        if doc is None:
            storage.delete_document_dir(project_id, document_id)
            return
        s.execute(delete(Sheet).where(Sheet.document_id == document_id))  # re-run: start clean
        rows = [persistence.new_sheet_from_page(project_id, document_id, p) for p in stubs]
        s.add_all(rows)
        s.flush()
        sheet_ids = [r.id for r in rows]
        doc.page_count = n
        doc.kind = _doc_kind(stubs)

    # 3. Sheet metadata + the vector legend parse (one page's geometry at a time) --------
    metas: list[SheetMeta] = []
    parts: list[Legend] = []
    legend_warnings: list[str] = []
    vector_legend = Legend()
    meta_progress = _span(progress, *_P_META)
    for i, (stub, sheet_id) in enumerate(zip(stubs, sheet_ids)):
        ai = use_llm and stub.is_raster
        meta_progress(i / n, f"Reading the title block on sheet {i + 1} of {n}{' with AI assist' if ai else ''}")
        warnings: list[str] = []
        page = _load_page_data(project_id, document_id, stub.index)
        meta = _detect_meta(page, doc_dir / stub.image, use_llm, warnings)
        metas.append(meta)
        sheet_text = _guard(warnings, "reading the notes and specifications", lambda: notes.read_sheet_text(
            page, meta.sheet_number, meta.sheet_type, use_llm=use_llm), None)
        part = _vector_legend_part(page, meta, legend_warnings)
        parts.append(part)
        vector_legend = _guard(legend_warnings, "merging the legends",
                               lambda: legend_parser.merge_legends(vector_legend, part), vector_legend)
        # floor elevations (riser diagrams are often not analyzed: read them on every sheet)
        levels = _guard(warnings, "reading the floor levels", lambda: risers.find_levels(page), [])
        riser_labels = _guard(warnings, "reading the riser diagram", lambda: risers.find_diagram_labels(page, levels), {})
        del page
        with db.session_scope() as s:
            sheet = s.get(Sheet, sheet_id)
            if sheet is not None:
                persistence.apply_meta(sheet, meta)
                riser_service.store_levels(sheet, levels, riser_labels)
                spec_materials.store_sheet_text(sheet, sheet_text)
                sheet.warnings = persistence.dedupe([*(sheet.warnings or []), *warnings])
    for w in legend_warnings:
        log.warning("Legend: %s", w)
    _apply_scope(sheet_ids, metas)

    # 4. Project legend (LLM only where the vector parse found nothing) + symbol library --
    clock.lap("legend")
    legend_progress = _span(progress, *_P_LEGEND)
    legend_progress(0.0, "Reading legends and schedules")
    legend: Optional[Legend]
    try:
        legend = _llm_legend(vector_legend, stubs, metas, parts, doc_dir, use_llm, progress=legend_progress)
        _save_legend(legend, doc_dir)
    except Exception:  # noqa: BLE001
        log.warning("Legend assembly failed; analyzing without a legend", exc_info=True)
        legend = None
    analyzable = [p for p, m in zip(stubs, metas) if _skip_reason(p, m) is None]
    library = _symbol_library(legend, _legend_pages(project_id, document_id, legend)) if analyzable else []

    # 5. Detection per sheet -------------------------------------------------------------
    clock.lap("detect")
    base = PipelineSettings(style_overrides=dict(settings.style_overrides), use_llm=use_llm)
    detect_progress = _span(progress, *_P_DETECT)
    totals: dict[str, Any] = {"ready": 0, "pipes": 0, "fittings": 0, "fixtures": 0, "raster": 0}
    n_analyze = max(1, len(analyzable))
    k = 0
    for stub, meta, sheet_id in zip(stubs, metas, sheet_ids):
        label = sheet_label(meta, stub.index)
        will_analyze = _skip_reason(stub, meta) is None
        step = _span(detect_progress, k / n_analyze, (k + 1) / n_analyze)
        if will_analyze:
            k += 1
            step(0.0, f"Analyzing {label} ({k} of {_plural(len(analyzable), 'sheet')})")
        t0 = time.perf_counter()
        try:
            page = _load_page_data(project_id, document_id, stub.index) if will_analyze else stub
            stages = _analyze_one(sheet_id, page, meta, legend, library, base, step, totals)
            if will_analyze:
                timings.setdefault("sheets", []).append({"sheet": label, "page": stub.index,
                                                         "seconds": round(time.perf_counter() - t0, 3),
                                                         "stages": stages or {}})
        except Exception as exc:  # noqa: BLE001 - one bad sheet must not fail the set
            log.exception("Analysis of %s failed (%s)", label, type(exc).__name__)
            _mark_sheet_error(sheet_id, SHEET_FAILED_WARNING)
        finally:
            page = None  # noqa: F841 - drop this sheet's geometry before loading the next

    # 6. Done ----------------------------------------------------------------------------
    clock.lap(None)
    if _cleanup_if_deleted(project_id, document_id):
        return
    _reconcile(document_id)
    with db.session_scope() as s:
        doc = s.get(Document, document_id)
        if doc is not None:
            doc.status = "ready"
            doc.error = None
    totals["pipe_ft"], totals["fittings"], totals["fixtures"] = _counted_items(
        project_id, sheet_ids, (totals["fittings"], totals["fixtures"]))
    progress(1.0, _summary_message(n, totals))


def reference_evidence(reference: dict) -> str:
    """How a sheet's scope evidence reads in a sentence: 'this sheet is stamped “FOR
    REFERENCE ONLY”' or 'a note on this sheet says “ALL … BY THE LANDLORD”'."""
    text = str(reference.get("text") or "").strip()
    if len(text) > 120:
        text = text[:117].rstrip() + "…"
    if reference.get("trigger") == "note":
        return f"a note on this sheet says “{text}”"
    return f"this sheet is stamped “{text}”"


def _apply_scope(sheet_ids: Sequence[str], metas: list[SheetMeta]) -> None:
    """Sheets stamped or noted as not in this contract start out of the takeoff (apply_meta
    already left them out) and say why; the set-level guard puts back a trigger that fires on
    most of the set (its issue status). Detection still runs on them, for display."""
    refs, _guard_key = sheet_meta.set_scope_guard([m.reference for m in metas], [m.analyze for m in metas])
    for i, (sheet_id, meta, ref) in enumerate(zip(sheet_ids, metas, refs)):
        if meta.reference is None or not meta.analyze:
            continue  # nothing read, or a sheet that is not analysed anyway
        cleared = ref is None
        if cleared:
            metas[i] = replace(meta, reference=None)
        message = (SCOPE_GUARD_WARNING if cleared else REFERENCE_SHEET_WARNING).format(
            evidence=reference_evidence(meta.reference))
        try:
            with db.session_scope() as s:
                sheet = s.get(Sheet, sheet_id)
                if sheet is None:
                    continue
                if cleared:
                    persistence.apply_meta(sheet, metas[i])
                sheet.warnings = persistence.dedupe([*(sheet.warnings or []), message])
        except Exception:  # noqa: BLE001 - a scope note must never fail the job
            log.warning("Could not record the sheet scope on %s", sheet_id, exc_info=True)


def _release_memory() -> None:
    """After a job: drop cached page indexes and hand freed memory back to the OS."""
    try:
        clear = getattr(fixtures, "clear_index_cache", None)
        if clear is not None:
            clear()
        gc.collect()
        if sys.platform.startswith("linux"):
            import ctypes

            ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:  # noqa: BLE001 - best effort only
        log.debug("Memory release after analysis failed", exc_info=True)


def _counted_items(project_id: str, sheet_ids: Sequence[str], fallback: tuple[int, int] = (0, 0)
                   ) -> tuple[float, int, int]:
    """(measured pipe LF, fittings, fixtures) the project's default takeoff counts on these
    sheets: plan + vertical pipe (existing work as the project's setting says), counted
    fittings (computed couplings apart) and fixtures. The same figures as the project header
    and the Takeoff tab when the sheets are the whole project. Falls back to the new plan pipe
    on the sheets (the project stats' plan rule) and the ``fallback`` raw counts."""
    try:
        from app.services import approval  # noqa: PLC0415 - the takeoff service imports the pipeline

        with db.session_scope() as s:
            project = s.get(Project, project_id)
            if project is not None:
                return approval.counted_items(s, project, sheet_ids)
    except Exception:  # noqa: BLE001 - the closing message must never fail the job
        log.warning("Could not total the takeoff for the job message", exc_info=True)
    try:
        with db.session_scope() as s:
            pipe_ft = sum(f.new_ft for f in stats.pipe_footage(s, sheet_ids).values())
    except Exception:  # noqa: BLE001
        log.warning("Could not total the pipe for the job message", exc_info=True)
        pipe_ft = 0.0
    return pipe_ft, int(fallback[0]), int(fallback[1])


def _items_text(pipe_ft: float, fittings: int, fixtures: int) -> str:
    """"1,445 LF of pipe, 120 fittings and 34 fixtures"."""
    def count(n: int, word: str) -> str:
        return f"{n:,} {word}" if n == 1 else f"{n:,} {word}s"

    return f"{pipe_ft:,.0f} LF of pipe, {count(fittings, 'fitting')} and {count(fixtures, 'fixture')}"


def _summary_message(n: int, totals: dict[str, Any]) -> str:
    """The job's closing message, shown as is under the "analyzed" toast: short sentences,
    "Analysis finished: 7 sheets (4 with piping), 1,445 LF of pipe, 124 fittings and 47 fixtures.".
    The figures are the takeoff's (the project header's), not the raw detections; "4 of 7 sheets
    analyzed" when a sheet failed or needs a manual takeoff."""
    ready = int(totals.get("ready") or 0)
    not_piping = int(totals.get("not_piping") or 0)  # cover, legend, spec sheets: skipped on purpose
    sheets = history_events.sheets_phrase(n, ready, not_piping)  # the Activity entry's words too
    if ready:
        text = (f"Analysis finished: {sheets}, "
                f"{_items_text(float(totals.get('pipe_ft') or 0.0), int(totals.get('fittings') or 0), int(totals.get('fixtures') or 0))}.")
    else:
        text = f"Analysis finished: none of the {_plural(n, 'sheet')} could be analyzed automatically." if n != 1 else \
            "Analysis finished: the sheet could not be analyzed automatically."
    traced = int(totals.get("traced") or 0)
    if traced:
        text += (f" {_plural(traced, 'scanned sheet')} {'was' if traced == 1 else 'were'} traced from the image. "
                 "Check the pipe sizes and lengths.")
    raster = int(totals.get("raster") or 0)
    if raster:
        text += f" {_plural(raster, 'scanned sheet')} {'needs' if raster == 1 else 'need'} a manual takeoff."
    failed = list(totals.get("failed_reasons") or [])
    if failed:
        reason = failed[0] if len(set(failed)) == 1 else f"{failed[0]}, and more"
        text += (f" {_plural(len(failed), 'sheet')} couldn’t be read ({reason}): re-analyze "
                 f"{'it' if len(failed) == 1 else 'them'} from the Sheets tab, or take "
                 f"{'it' if len(failed) == 1 else 'them'} off by hand.")
    return text


#: How a classifier label reads in a sentence (shown on the Sheets tab and in the Excel notes).
_KIND_WORDS = {"mep": "MEP", "fire": "fire protection", "specs": "specifications", "enlarged_plan": "enlarged plan"}


def skipped_warning(meta: SheetMeta) -> str:
    """Why a sheet the classifier ruled out was not analyzed, and how to analyze it anyway."""
    kind = " ".join(_KIND_WORDS.get(x, x) for x in (meta.discipline, meta.sheet_type)
                    if x and x not in ("unknown", "other"))
    kind = kind.replace("_", " ")
    what = f"a {kind} sheet" if kind else "a sheet without piping plans"
    if kind[:1] in ("a", "e", "i", "o", "u") or kind.startswith("MEP"):
        what = f"an {kind} sheet"
    return f"Not analyzed automatically: this looks like {what}. If it has piping to take off, list it under Plumbing or Mechanical on the Sheets tab."


#: How the warnings of a page whose reading failed on a reader begin (taken when this module
#: loads: the constants of the reader modules themselves).
_READ_FAILURE_PREFIXES: tuple[str, ...] = (ocr_text.WARN_TRACE_STOPPED.split("{reason}")[0],
                                           pdf_extract.WARN_READER_FAILED.split("{reason}")[0])


def _read_failure(page: PageData) -> Optional[str]:
    """The warning of a page whose reading failed on the reader (a scan that couldn't be traced,
    a page that couldn't be read at all: timeout, memory limit, crash), when nothing of it can be
    analyzed. Such a sheet is shown as failed (re-analyze it), not as a sheet left for a manual
    takeoff. A vector page whose text OCR failed is still analyzed (its warning says why)."""
    if page.has_vector or raster_extract.is_traced(page):
        return None
    return next((w for w in (page.warnings or []) if str(w).startswith(_READ_FAILURE_PREFIXES)), None)


def _failure_reason(warning: str) -> str:
    """'it took longer than 1 second' out of a reader-failure warning."""
    start, end = warning.find("("), warning.find(")")
    return warning[start + 1:end] if 0 <= start < end else "the reader failed"


def _skip_reason(page: PageData, meta: SheetMeta) -> Optional[str]:
    # A sheet ruled out (a cover, index or legend) says so first, scanned or not: "take it off
    # by hand" is wrong advice there. (Re-analyzing a scanned sheet still says it's a scan.)
    if not meta.analyze:
        return skipped_warning(meta)
    if page.is_raster and not raster_extract.is_traced(page):
        return RASTER_WARNING
    if not page.has_vector:
        too_complex = getattr(pdf_extract, "WARN_TOO_COMPLEX", None)
        if too_complex and too_complex in (page.warnings or []):
            return too_complex  # extraction already said why (and kept no geometry)
        if meta.sheet_type == "riser":
            return RISER_NOTE
        return NO_VECTOR_WARNING
    return None


def _analyze_one(
    sheet_id: str,
    page: PageData,
    meta: SheetMeta,
    legend: Optional[Legend],
    library: Sequence[Any],
    base: PipelineSettings,
    progress: Progress,
    totals: dict[str, Any],
) -> Optional[dict[str, float]]:
    """Analyze one sheet and save it; returns its seconds per detection stage (None when
    skipped)."""
    with db.session_scope() as s:
        sheet = s.get(Sheet, sheet_id)
        if sheet is None:
            return None
        failure = _read_failure(page)
        if failure is not None:
            # Nothing could be read (the title block neither): failed, not a sheet to skip.
            sheet.status = "error"
            sheet.warnings = persistence.dedupe([*(sheet.warnings or []), failure])
            totals.setdefault("failed_reasons", []).append(_failure_reason(failure))
            return None
        reason = _skip_reason(page, meta)
        if reason is not None:
            sheet.status = "skipped"
            sheet.warnings = persistence.dedupe([*(sheet.warnings or []), reason])
            # scans left for manual takeoff (a scanned cover or legend sheet is not one)
            totals["raster"] += int(page.is_raster and reason == RASTER_WARNING and meta.analyze)
            # ruled out on purpose (cover, legend, specs, a riser diagram): not a manual takeoff
            totals["not_piping"] = totals.get("not_piping", 0) + int(reason.startswith(history_events.NOT_PIPING_NOTE))
            return None
        sheet.status = "analyzing"
        sheet_overrides = dict(sheet.style_overrides or {})
        image = storage.document_dir(sheet.project_id, sheet.document_id) / page.image if page.image else None

    settings = replace(base, style_overrides={**base.style_overrides, **sheet_overrides})
    analysis = _analyze_any_page(page, meta, legend, settings, library, progress, image_path=image)

    t0 = time.perf_counter()
    with db.session_scope() as s:
        sheet = s.get(Sheet, sheet_id)
        if sheet is None:
            return None
        previous = list(sheet.warnings or [])
        result = persistence.apply_analysis(s, sheet, analysis, keep_reviewed=True)
        _store_digest(sheet, analysis)
        sheet.warnings = persistence.dedupe([*previous, *(sheet.warnings or [])])
        sheet.status = "ready"
    totals["ready"] += 1
    totals["traced"] = totals.get("traced", 0) + int(raster_extract.is_traced(page))
    totals["pipes"] += result.pipes
    totals["fittings"] += result.fittings
    totals["fixtures"] += result.fixtures
    return {**dict(getattr(analysis, "timings", None) or {}), "save": round(time.perf_counter() - t0, 3)}


def _analyze_any_page(page: PageData, meta: SheetMeta, legend: Optional[Legend], settings: PipelineSettings,
                      library: Sequence[Any], progress: Progress, image_path: Optional[Path] = None) -> SheetAnalysis:
    """``analyze_page`` for vector pages and traced scans (see raster_extract)."""
    if not raster_extract.is_traced(page):
        return analyze_page(page, meta, legend, settings, symbol_library=library, progress=progress)
    analysis = analyze_page(raster_extract.as_vector(page), meta, legend, replace(settings or PipelineSettings(), traced=True),
                            symbol_library=library, progress=progress)
    if image_path is not None:  # a trained symbol detector, when one is installed
        # its finds are review suggestions (not counted until accepted) unless DETECTOR_AUTO_COUNT
        suggest = not bool(getattr(get_settings(), "DETECTOR_AUTO_COUNT", False))
        _guard(analysis.warnings, "looking for symbols",
               lambda: raster_extract.add_detected_symbols(analysis, str(image_path), page, suggest=suggest), None)
    return raster_extract.adjust_analysis(analysis)


def _mark_sheet_error(sheet_id: str, message: str) -> None:
    try:
        with db.session_scope() as s:
            sheet = s.get(Sheet, sheet_id)
            if sheet is not None:
                sheet.status = "error"
                sheet.warnings = persistence.dedupe([*(sheet.warnings or []), message])
    except Exception:  # noqa: BLE001
        log.exception("Could not record error on sheet %s", sheet_id)


# ------------------------------------------------------------------- reanalyze_sheet

def _load_page_data(project_id: str, document_id: str, page_index: int) -> PageData:
    """Cached PageData, falling back to re-extracting the page from the source PDF."""
    doc_dir = storage.document_dir(project_id, document_id)
    try:
        return pdf_extract.load_page(str(doc_dir), page_index)
    except Exception:  # noqa: BLE001
        log.warning("Page cache unusable for %s/%d; re-extracting", document_id, page_index, exc_info=True)
    pdf_path = str(storage.source_pdf_path(project_id, document_id))
    # The drawing is read again in a child process (app.sandbox), never in the server's.
    settings = get_settings()
    options = _read_options()
    try:
        return sandbox.run_isolated(ocr_text.read_page_from_pdf, pdf_path, page_index, options,
                                    timeout=float(settings.PAGE_TIMEOUT_S + settings.OCR_PAGE_TIMEOUT_S),
                                    limits=sandbox.Limits(memory_mb=int(settings.reader_memory_mb),
                                                          address_space_mb=int(settings.READER_ADDRESS_SPACE_MB)),
                                    name="pdf-reader")
    except sandbox.SandboxError as exc:
        raise RuntimeError(f"This sheet couldn’t be read from the drawing set again ({exc.reason})") from exc


def _without_read_failures(warnings: Any) -> list[str]:
    return [w for w in (warnings or []) if not str(w).startswith((*_READ_FAILURE_PREFIXES, RASTER_WARNING))]


def _retrace_page(project_id: str, document_id: str, page_index: int, is_raster: bool = True) -> Optional[str]:
    """Extract (and trace or OCR) one page again on a reader process (the reader limits) and
    save it to the page cache. Returns the failure warning, or None when it was read."""
    doc_dir = storage.document_dir(project_id, document_id)
    pdf_path = str(storage.source_pdf_path(project_id, document_id))
    settings = get_settings()
    options = _read_options(doc_dir)
    try:
        cached = pdf_extract.load_page(str(doc_dir), page_index)
    except Exception:  # noqa: BLE001 - the image names are filled in below when it can be read
        cached = None
    try:
        page = sandbox.run_isolated(ocr_text.read_page_from_pdf, pdf_path, page_index, options,
                                    timeout=float(settings.PAGE_TIMEOUT_S + settings.OCR_PAGE_TIMEOUT_S),
                                    limits=sandbox.Limits(memory_mb=int(settings.reader_memory_mb),
                                                          address_space_mb=int(settings.READER_ADDRESS_SPACE_MB)),
                                    name="pdf-reader")
    except sandbox.SandboxError as exc:
        log.warning("page %d: reading again failed (%s; %s)", page_index, exc.reason, exc.detail)
        return (ocr_text.WARN_TRACE_STOPPED if is_raster else pdf_extract.WARN_READER_FAILED).format(reason=exc.reason)
    if cached is not None:  # the sheet image and thumbnail were rendered by the first analysis
        page.image, page.thumb, page.image_dpi = cached.image, cached.thumb, cached.image_dpi
    blank = cached is None or any(str(w).startswith(_READ_FAILURE_PREFIXES[1]) for w in cached.warnings or [])
    if blank and page.image and page.thumb:  # the first reading left a blank placeholder: draw it now
        try:
            page.image_dpi = sandbox.run_isolated(
                sheet_render.render_sheet_images, pdf_path, page_index, str(doc_dir / page.image),
                str(doc_dir / page.thumb), int(settings.RENDER_DPI), timeout=float(settings.PAGE_TIMEOUT_S),
                limits=sandbox.Limits(memory_mb=int(settings.reader_memory_mb),
                                      address_space_mb=int(settings.READER_ADDRESS_SPACE_MB)),
                name="pdf-reader")
        except sandbox.SandboxError as exc:
            log.warning("page %d: drawing the sheet again failed (%s)", page_index, exc.reason)
    failure = _read_failure(page)
    if failure is None and page.is_raster and not raster_extract.is_traced(page):
        failure = RASTER_WARNING  # nothing could be traced from the image
    ocr_text.save_page_cache(str(doc_dir), page)
    return failure


def _legend_pages(project_id: str, document_id: str, legend: Optional[Legend]) -> list[PageData]:
    """Cached pages holding legend symbols (for the symbol library on re-analysis)."""
    if legend is None or not legend.symbols:
        return []
    wanted = {s.page for s in legend.symbols if s.page is not None} | set(legend.source_pages)
    doc_dir = str(storage.document_dir(project_id, document_id))
    out = []
    for index in sorted(wanted):
        try:
            out.append(pdf_extract.load_page(doc_dir, index))
        except Exception:  # noqa: BLE001
            log.warning("Legend page %d cache unusable for %s", index, document_id, exc_info=True)
    return out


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
        is_raster, has_vector = sheet.is_raster, sheet.has_vector
        # the page's reading failed on the reader (timeout, memory, crash): read it again first
        read_failed = any(str(w).startswith(_READ_FAILURE_PREFIXES) for w in (sheet.warnings or []))
        # An explicit re-analysis always runs detection, whatever the classifier said.
        meta = persistence.stored_meta(sheet)
        if sheet.sheet_number:
            meta = replace(meta, sheet_number=sheet.sheet_number)

    label = sheet_label(meta, page_index)
    progress(0.05, f"Loading {label}")
    if read_failed or (is_raster and not has_vector):
        if is_raster and not _read_options().scan_enabled:
            with db.session_scope() as s:
                sheet = s.get(Sheet, sheet_id)
                if sheet is not None:
                    sheet.status = "skipped"
                    sheet.warnings = persistence.dedupe([*(sheet.warnings or []), RASTER_WARNING])
            progress(1.0, f"{label} is a scanned sheet. Take it off with the manual tools.")
            return
        # A page whose reading failed, or a scan never traced: read it again, one page on a reader.
        progress(0.1, f"Tracing {label} from the scan" if is_raster else f"Reading {label} again")
        failure = _retrace_page(project_id, document_id, page_index, is_raster)
        if failure is not None:
            untraceable = failure == RASTER_WARNING  # read, but no linework in the image
            with db.session_scope() as s:
                sheet = s.get(Sheet, sheet_id)
                if sheet is not None:
                    sheet.status = "skipped" if untraceable else "error"
                    sheet.warnings = persistence.dedupe([*_without_read_failures(sheet.warnings), failure])
            progress(1.0, f"{label} is a scanned sheet. Take it off with the manual tools." if untraceable else
                     f"{label} couldn’t be read again ({_failure_reason(failure)}). Take it off with the manual tools.")
            return
        page = _load_page_data(project_id, document_id, page_index)
        with db.session_scope() as s:
            sheet = s.get(Sheet, sheet_id)
            if sheet is None:
                return
            sheet.has_vector = bool(page.has_vector)
            if page.image_dpi:
                sheet.image_dpi = int(page.image_dpi)
            sheet.warnings = _without_read_failures(sheet.warnings)
            if not sheet.sheet_number:  # the title block could not be read the first time
                found: list[str] = []
                meta = _detect_meta(page, storage.document_dir(project_id, document_id) / page.image,
                                    llm_enabled(settings.use_llm), found)
                persistence.apply_meta(sheet, meta)
                meta = replace(meta, sheet_number=sheet.sheet_number) if sheet.sheet_number else meta
        del page
        label = sheet_label(meta, page_index)

    try:
        page = _load_page_data(project_id, document_id, page_index)
        legend = load_legend(project_id, document_id)
        library = _symbol_library(legend, _legend_pages(project_id, document_id, legend))
        use_llm = llm_enabled(settings.use_llm)
        pipeline_settings = PipelineSettings(style_overrides={**settings.style_overrides, **merged}, use_llm=use_llm)
        analysis = _analyze_any_page(page, meta, legend, pipeline_settings, library, _span(progress, 0.1, 0.9),
                                     image_path=storage.document_dir(project_id, document_id) / page.image)
        sheet_text = _guard(analysis.warnings, "reading the notes and specifications",
                            lambda: notes.read_sheet_text(page, meta.sheet_number, meta.sheet_type), None)
        del page, library
    finally:
        _release_memory()

    progress(0.92, f"Saving results for {label}")
    with db.session_scope() as s:
        sheet = s.get(Sheet, sheet_id)
        if sheet is None:
            return
        persistence.apply_analysis(s, sheet, analysis, keep_reviewed=keep_reviewed)
        _store_digest(sheet, analysis)
        spec_materials.store_sheet_text(sheet, sheet_text)
        sheet.status = "ready"
        # Sessions run with autoflush=False: flush so the COUNTs see the new detections
        # (the message reports the sheet's real totals, kept reviewed items included).
        s.flush()
        counts = {
            name: s.scalar(select(func.count()).select_from(model).where(model.sheet_id == sheet_id)) or 0
            for name, model in (("pipes", Pipe), ("fittings", Fitting), ("fixtures", Fixture))
        }
    _reconcile(document_id, only=[sheet_id])
    try:  # what the viewer's tabs list once the reconcile is done
        with db.session_scope() as s:
            counts.update({
                name: s.scalar(select(func.count()).select_from(model).where(model.sheet_id == sheet_id)) or 0
                for name, model in (("fittings", Fitting), ("fixtures", Fixture))
            })
    except Exception:  # noqa: BLE001 - the closing message must never fail the job
        log.warning("Could not count the sheet's items for the job message", exc_info=True)
    pipe_ft, n_fittings, n_fixtures = _counted_items(project_id, [sheet_id], (counts["fittings"], counts["fixtures"]))
    progress(1.0, f"Re-analyzed {label}: "
                  f"{_sheet_items_text(pipe_ft, (counts['fittings'], n_fittings), (counts['fixtures'], n_fixtures))}.")


def _sheet_items_text(pipe_ft: float, fittings: tuple[int, int], fixtures: tuple[int, int]) -> str:
    """One sheet's items as its tabs in the viewer count them (everything on the sheet), with
    the takeoff's count beside a figure that differs: riser marks, existing work and items
    counted on another sheet are on the sheet but not in the takeoff. "530 LF of pipe,
    67 fittings (64 in the takeoff) and 20 fixtures"."""
    def count(pair: tuple[int, int], word: str) -> str:
        shown, counted = pair
        text = f"{shown:,} {word}" if shown == 1 else f"{shown:,} {word}s"
        return text if shown == counted else f"{text} ({counted:,} in the takeoff)"

    return f"{pipe_ft:,.0f} LF of pipe, {count(fittings, 'fitting')} and {count(fixtures, 'fixture')}"


__all__ = ["analyze_document", "reanalyze_sheet", "analyze_page", "build_project_legend", "RASTER_WARNING"]
