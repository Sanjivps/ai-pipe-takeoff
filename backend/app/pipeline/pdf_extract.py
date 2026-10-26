"""PDF extraction: the pipeline's only contact with raw PDF content.

Turns every page of an uploaded drawing set into a :class:`~app.pipeline.types.PageData`
(stroked linework as straight segments, drawing paths, text spans, style signatures and
CAD layers), renders the sheet image and thumbnail the UI draws its overlay on, and
caches the geometry as JSON so later stages (and re-analysis) never re-parse the PDF.

Public API (fixed by ``docs/ARCHITECTURE.md``)::

    extract_document(pdf_path, out_dir, render_dpi=150, thumb_width=480, progress=None)
        -> list[PageData]
    extract_page(page, index) -> PageData            # geometry only, no rendering
    open_pdf(pdf_path) -> PdfFile                    # pages for extract_page (UI-friendly errors)
    load_page(out_dir, index) -> PageData            # read the page cache
    render_page(pdf_path, index, out_path, dpi)      # (re-)render one sheet PNG

Coordinate convention
---------------------
The PDF engine (:mod:`app.pipeline.pdf_engine`, PDFium + pikepdf) reports drawings,
text and image placements in *unrotated* page space (origin at the top-left of the
visible page box -- CropBox clipped to MediaBox -- y down). Everything this module
returns is in *display* space -- the page as shown, after ``/Rotate`` -- obtained by
multiplying every point with ``page.rotation_matrix``. Display space is exactly the
space of the rendered sheet image scaled by ``72 / dpi``, so overlays line up with the
PNG. All coordinates are rounded to 1/1000 pt, which keeps the JSON cache compact and
makes ``load_page`` return values identical to what ``extract_document`` returned.

Segments
--------
* ``l`` lines -> 1 segment; ``re`` rectangles and ``qu`` quads -> 4 segments;
  ``c`` cubic beziers -> adaptively flattened (max chord deviation
  :data:`BEZIER_TOLERANCE_PT`) into short segments flagged ``curve=True``.
* Linework is clipped to the bbox of its active clip path ("scissor"), so model-space
  geometry hidden outside a CAD viewport / crop region does not leak into detection
  (non-rectangular clips are approximated by their bbox). Text gets the same treatment:
  glyphs entirely outside their clip box (or the page) are dropped.
* Content on optional-content layers that are off in the default view is not extracted
  (it is not rendered either).
* Zero-length segments, non-finite coordinates and segments lying entirely outside the
  visible page are dropped.
* Exact and reversed duplicates *within one path* are removed (``closePath`` on a single
  line yields A->B plus B->A; CAD exports also double-stroke entities).
* Segments keep their original drawing order; the segments of one path are contiguous
  and ``VPath.seg_ids`` lists them in order.

Style keys (format relied on by every downstream module)
--------------------------------------------------------
* stroked paths (``s`` and ``fs``): ``f"w{width:.2f}|{color}|{dashes}|{layer}"`` with the
  width rounded to 0.05 pt (missing/zero -> ``0.00``, a hairline), color ``#rrggbb`` or
  ``none`` and dashes normalized by :func:`normalize_dashes` (``"[ 6 3 ] 0"`` -> ``"6 3"``,
  solid -> ``""``); a ``fs`` path keeps its fill color in ``VPath.fill``.
* fill-only paths (``f``): segments carry ``f"fill|{fill}|{layer}"``; the path itself has
  ``VPath.style == ""`` and ``VPath.fill`` set (see ``types.VPath``).
* A ``|`` inside a layer name is replaced by ``/`` so keys always split into 4 fields.
* Invisible paints (stroke/fill opacity 0) are ignored.

Text
----
Spans are runs of characters with the same font, size and paint on one text line (the
engine groups characters into lines, inserts a space where glyphs are a little apart, and
starts a new line where they are far apart or off the baseline; whitespace is preserved).
Each character box spans the font's ascender..descender over the glyph's advance.
Nothing is merged (``labels.py`` does that), but a span is split where CAD padded separate
labels into one string: at a run of :data:`TEXT_SPLIT_MIN_SPACES` or more blanks, or where
the gap between two glyphs exceeds :data:`TEXT_SPLIT_GAP_EM` x font size (the same padding
expressed by glyph positioning instead of space characters). Split pieces get exact bboxes
from the character boxes.

AutoCAD exports SHX-font text as plain linework and (``PDFSHX=1``, the default) keeps the
strings as invisible "AutoCAD SHX Text" comment annotations. Those are read back as
spans too (``font == "SHX"``): bbox from the annotation's vertices / rect, angle from the
vertex baseline (or the box aspect), size = text height. Duplicates of real text are skipped.

Page classification
-------------------
* ``has_vector``: at least :data:`VECTOR_MIN_LINEWORK` stroked line elements (straight
  segments + original curves), not counting a page-border rectangle.
* ``is_raster``: images cover >= :data:`RASTER_MIN_COVERAGE` of the page and the page has
  no meaningful linework (i.e. a scan or a flattened export). Raster pages are still
  rendered so the manual takeoff tools work on them.

Robustness
----------
Missing file -> ``FileNotFoundError``; unreadable / non-PDF / password-protected / empty
documents -> ``ValueError`` with a message suitable for the UI. Anything that goes wrong
*inside* a page (broken content stream, failing text extraction, failing render) is
logged and degraded per page: the page still gets a ``PageData`` (possibly with empty
geometry) and a rendered or placeholder image, so a single bad sheet never fails a job.

Isolation
---------
:func:`extract_document` parses and draws the PDF in a separate reader process
(``app.sandbox``) with a per-page time limit and a memory limit, because PDFium is C++
reading untrusted uploads: a page that crashes, hangs or floods the reader comes back
blank with :data:`WARN_READER_FAILED`, the reader restarts, and the server process is
never affected. Too many such pages give the file up (``ValueError``). The upload check
(``upload_check.inspect_pdf``) runs in a short-lived child the same way.

Threading
---------
PDFium is not thread-safe. Every PDF engine call in this module runs under
:data:`PDF_LOCK` (re-entrant); other modules that open PDFs from worker threads must
take the same lock.
"""
from __future__ import annotations

import dataclasses
import gzip
import json
import logging
import math
import os
import re
import threading
import unicodedata
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Callable, Iterable, NamedTuple, Optional, Sequence

import cv2
import numpy as np

from . import pdf_engine as eng
from .pdf_engine import PDF_LOCK
from .types import BBox, PageData, Segment, Style, TextSpan, VPath, page_from_json

log = logging.getLogger(__name__)

ProgressFn = Callable[[float, str], None]

# ----------------------------------------------------------------------------- tunables

#: Decimal places kept for every coordinate (1e-3 pt ~ 0.35 micron on paper).
COORD_DECIMALS = 3
_COORD_SCALE = 10**COORD_DECIMALS
#: Coordinates beyond this (pt) are treated as garbage (the largest legal page is 14400 pt).
_MAX_ABS_COORD = 1e9
#: Max distance (pt) between a flattened bezier and its chords.
BEZIER_TOLERANCE_PT = 0.2
#: Upper bound on pieces per bezier (guards against absurd control points).
BEZIER_MAX_PIECES = 64
#: Stroke widths are quantized to this step (pt) in style keys.
WIDTH_STEP = 0.05
#: Segments entirely further than this outside the visible page are dropped (pt).
OFFPAGE_MARGIN_PT = 2.0
#: Clip rectangles are grown by this much (pt) so edge-aligned linework survives float noise.
CLIP_EPS_PT = 0.01
#: Clip and path coordinates reach unrotated space through different float32
#: transforms, so linework exactly on a clip edge can land this far (pt) outside it; it
#: still counts as inside for trimming.
CLIP_NOISE_PT = 1e-4
#: Minimum stroked line elements for a page to count as vector linework.
VECTOR_MIN_LINEWORK = 150
#: A path whose bbox spans this fraction of both page dimensions and has at most
#: :data:`BORDER_MAX_SEGMENTS` segments is treated as the sheet border.
BORDER_MIN_SPAN = 0.9
BORDER_MAX_SEGMENTS = 8
#: Image coverage (fraction of page area) from which a linework-free page is raster.
RASTER_MIN_COVERAGE = 0.70
#: Resolution (cells along the longer page side) of the image-coverage grid.
_COVERAGE_GRID = 512
#: Split a span at a run of at least this many blanks ...
TEXT_SPLIT_MIN_SPACES = 3
#: ... or where the gap between two glyphs exceeds this many font sizes.
TEXT_SPLIT_GAP_EM = 1.5
#: Rendering limits: huge sheets are rendered at a lower DPI (recorded in PageData.image_dpi).
MAX_RENDER_PIXELS = 64_000_000
MAX_RENDER_SIDE = 12_000
MIN_RENDER_DPI = 9
#: Page size used when a broken page does not even report its size (US letter).
_FALLBACK_SIZE = (612.0, 792.0)
#: Complexity guard: a page with more drawing items / segments than this is not kept as
#: geometry (memory and cache size stay bounded); it goes down the manual-tools path.
MAX_DRAWINGS_PER_PAGE = 300_000
MAX_SEGMENTS_PER_PAGE = 1_500_000
#: Text spans kept per page (a real sheet has a few thousand); the rest are dropped with a
#: warning so a page stuffed with text cannot exhaust memory or the page cache.
MAX_TEXTS_PER_PAGE = 100_000
#: Page cache: gzip-compressed, column-by-column JSON (``format`` 2). Legacy row-by-row
#: ``page_NNN.json`` files are still read.
CACHE_FORMAT = 2
_CACHE_GZ_LEVEL = 1

_NUMBER_RE = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")

# Page warnings (``PageData.warnings``) — shown to the estimator on the sheet.
WARN_NO_LINEWORK = ("The linework on this sheet couldn’t be read (the drawing set may be damaged). "
                    "Take it off with the manual tools.")
WARN_NO_TEXT = "The text on this sheet couldn’t be read (the drawing set may be damaged)."
WARN_UNREADABLE_PAGE = "This sheet couldn’t be read from the drawing set, so it’s shown blank."
WARN_RENDER_FAILED = "The sheet image could not be drawn, so a blank placeholder is shown."
WARN_TOO_COMPLEX = ("This sheet has too much linework to analyze automatically. "
                    "Take it off with the manual tools.")
WARN_READER_FAILED = ("This sheet couldn’t be read ({reason}), so it’s shown blank. The drawing set may be "
                      "damaged: export it again, or print it to a new PDF, and upload that copy.")
#: Job errors when the reader process fails on the file itself.
DOC_READER_FAILED = ("The drawing set couldn’t be opened ({reason}). The file may be damaged: check that it "
                     "opens in a PDF viewer, or print it to a new PDF, and upload that copy.")
DOC_PAGES_FAILED = ("{n} sheets of this drawing set couldn’t be read (the last: {reason}), so the analysis "
                    "stopped. The file may be damaged: export it again, or print it to a new PDF, and upload "
                    "that copy.")
DOC_NO_PAGE_READ = ("No sheet of this drawing set could be read ({reason}). The file may be damaged: export it "
                    "again, or print it to a new PDF, and upload that copy.")
WARN_TOO_MUCH_TEXT = ("This sheet has more text than can be read automatically, so some labels may be "
                      "missing. Check the pipe sizes and tags on the drawing.")


# ======================================================================= public API


@dataclass(frozen=True)
class ReaderLimits:
    """Limits of the process that reads a document's pages (see :func:`extract_document`)."""

    page_timeout_s: float = 300.0  # opening the file, then each page (extract + render)
    memory_mb: int = 6144  # resident memory of the reader process
    address_space_mb: int = 24576  # its address space (Linux)
    max_failed_pages: int = 5  # pages that may fail before the whole file is given up


def extract_document(
    pdf_path: str,
    out_dir: str,
    render_dpi: int = 150,
    thumb_width: int = 480,
    progress: Optional[ProgressFn] = None,
    *,
    keep_geometry: bool = True,
    page_hook: Optional[Callable[..., None]] = None,
    page_work: Optional[Callable[[PageData], Any]] = None,
    limits: Optional[ReaderLimits] = None,
) -> list[PageData]:
    """Extract, render and cache every page of ``pdf_path`` under ``out_dir``.

    Writes ``pages/page_{i:03d}.png`` (at ``render_dpi``, possibly lower for huge
    sheets), ``pages/thumb_{i:03d}.png`` (``thumb_width`` px wide) and
    ``cache/page_{i:03d}.json.gz`` (the page, read back by :func:`load_page`).
    ``PageData.image`` / ``.thumb`` are relative to ``out_dir``.

    The PDF is parsed and drawn in a separate reader process (``app.sandbox``) with the
    ``limits``: a page that crashes the reader, takes longer than ``page_timeout_s`` or
    needs more than ``memory_mb`` comes back blank with :data:`WARN_READER_FAILED` (the
    reader restarts for the next page); after ``max_failed_pages`` such pages, or when
    every page failed, the file is given up with a ``ValueError``. Only plain page data
    crosses back to this process, which never runs PDFium here.

    ``keep_geometry=False`` returns light *stubs* instead (no styles / paths / segments /
    texts / layers; index, size, flags, images and warnings kept) so a caller that
    processes one page at a time never holds the whole set's geometry; it reloads each
    page with :func:`load_page`.

    ``progress(fraction, message)`` is called once before the first page (0.0) and
    after every page; exceptions raised by the callback propagate (that is how a
    caller can abort). A stopped job (``app.sandbox.check_stop``) also aborts, and kills
    the reader.

    ``page_hook(page, page_count)`` sees every extracted and rendered page before it is
    cached and may complete it in place -- the orchestrator adds OCR text for pages whose
    text is drawn as shapes (``ocr_text``). Its exceptions propagate too.

    With ``keep_geometry=False`` and either no hook or a ``page_work`` (a picklable
    ``page_work(page) -> work``, e.g. ``ocr_text.PageReader.classify``), the reader process
    writes the page cache itself and only a stub crosses back (no page geometry is
    pickled between processes); the hook is then called ``page_hook(stub, page_count,
    work)`` with the page already cached.

    Raises:
        FileNotFoundError: ``pdf_path`` does not exist.
        ValueError: the file is not a readable PDF, is password protected, has no pages,
            or the reader failed on it (see above).
    """
    from app import sandbox

    out = Path(out_dir)
    (out / "pages").mkdir(parents=True, exist_ok=True)
    (out / "cache").mkdir(parents=True, exist_ok=True)
    render_dpi = max(1, int(render_dpi))
    thumb_width = max(1, int(thumb_width))
    limits = limits or ReaderLimits()
    pdf_path = str(pdf_path)

    with sandbox.Worker(sandbox.Limits(memory_mb=int(limits.memory_mb),
                                       address_space_mb=int(limits.address_space_mb)), name="pdf-reader") as reader:
        try:
            n_pages = reader.call(_reader_open, pdf_path, timeout=limits.page_timeout_s)
        except sandbox.SandboxError as exc:
            log.warning("%s: the reader failed opening the file (%s; %s)", Path(pdf_path).name, exc.reason, exc.detail)
            raise ValueError(DOC_READER_FAILED.format(reason=exc.reason)) from exc
        _report(progress, 0.0, f"Opened PDF ({n_pages} page{'s' if n_pages != 1 else ''})")
        pages: list[PageData] = []
        failed = 0
        cached = not keep_geometry and (page_hook is None or page_work is not None)
        for i in range(n_pages):
            sandbox.check_stop()
            try:
                if cached:  # the reader writes the page cache; a stub comes back
                    stub, work, kind = reader.call(_reader_page_cached, pdf_path, str(out), i, render_dpi,
                                                   thumb_width, page_work, timeout=limits.page_timeout_s)
                    if page_hook is not None:
                        page_hook(stub, n_pages, work)
                    pages.append(stub)
                    _report(progress, (i + 1) / n_pages, f"Extracted page {i + 1}/{n_pages} ({kind})")
                    continue
                data = reader.call(_reader_page, pdf_path, str(out), i, render_dpi, thumb_width,
                                   timeout=limits.page_timeout_s)
            except sandbox.SandboxError as exc:
                failed += 1
                log.warning("page %d: the reader failed (%s; %s)", i, exc.reason, exc.detail)
                if failed == n_pages == i + 1:
                    raise ValueError(DOC_NO_PAGE_READ.format(reason=exc.reason)) from exc
                if failed >= max(1, int(limits.max_failed_pages)):
                    raise ValueError(DOC_PAGES_FAILED.format(n=failed, reason=exc.reason)) from exc
                data = _failed_page(i, out, render_dpi, thumb_width, exc.reason)
                if cached:
                    _write_atomic(_cache_path(out, i), gzip.compress(_page_to_json(data).encode("utf-8"),
                                                                     _CACHE_GZ_LEVEL))
                    pages.append(page_stub(data))
                    _report(progress, (i + 1) / n_pages, f"Extracted page {i + 1}/{n_pages} (unreadable)")
                    continue
            if page_hook is not None:
                page_hook(data, n_pages)
            _write_atomic(_cache_path(out, i), gzip.compress(_page_to_json(data).encode("utf-8"), _CACHE_GZ_LEVEL))
            kind = _page_kind(data)
            pages.append(data if keep_geometry else page_stub(data))
            del data  # with keep_geometry=False only one page's geometry is alive at a time
            _report(progress, (i + 1) / n_pages, f"Extracted page {i + 1}/{n_pages} ({kind})")
        return pages


def extract_page_from_file(pdf_path: str, index: int) -> PageData:
    """:func:`extract_page` of page ``index`` of ``pdf_path`` (opens and closes the file;
    for a child process, see ``ocr_text.read_page_from_pdf``)."""
    with PDF_LOCK:
        doc = open_pdf(pdf_path)
        try:
            page = doc.load_page(index)
            try:
                return extract_page(page, index)
            finally:
                page.close()
        finally:
            doc.close()


# ------------------------------------------------------------- the reader process
# These run in the reader child process started by extract_document (never in the API
# process): the document stays open there between pages.

_READER_DOC: dict[str, eng.PdfFile] = {}


def _reader_doc(pdf_path: str) -> eng.PdfFile:
    doc = _READER_DOC.get(pdf_path)
    if doc is None:
        for other in _READER_DOC.values():
            other.close()
        _READER_DOC.clear()
        with PDF_LOCK:
            doc = open_pdf(pdf_path)
        _READER_DOC[pdf_path] = doc
    return doc


def _reader_open(pdf_path: str) -> int:
    return int(_reader_doc(pdf_path).page_count)


def _reader_page(pdf_path: str, out_dir: str, index: int, render_dpi: int, thumb_width: int) -> PageData:
    """Extract and render page ``index`` (writes its PNG + thumbnail; returns the page)."""
    doc = _reader_doc(pdf_path)
    out = Path(out_dir)
    with PDF_LOCK:
        page = _load_page_safely(doc, index)
        try:
            data = _extract_page_safely(page, index)
            data.image, data.thumb = f"pages/page_{index:03d}.png", f"pages/thumb_{index:03d}.png"
            data.image_dpi = _render_outputs(page, data, out / data.image, out / data.thumb, render_dpi, thumb_width)
        finally:
            if page is not None:
                page.close()
    return data


def _reader_page_cached(pdf_path: str, out_dir: str, index: int, render_dpi: int, thumb_width: int,
                        page_work: Optional[Callable[[PageData], Any]]) -> tuple[PageData, Any, str]:
    """:func:`_reader_page`, then write the page cache here: returns (stub, page_work(page), kind)."""
    data = _reader_page(pdf_path, out_dir, index, render_dpi, thumb_width)
    work = page_work(data) if page_work is not None else None
    _write_atomic(_cache_path(Path(out_dir), index), gzip.compress(_page_to_json(data).encode("utf-8"), _CACHE_GZ_LEVEL))
    return page_stub(data), work, _page_kind(data)


def _failed_page(index: int, out: Path, render_dpi: int, thumb_width: int, reason: str) -> PageData:
    """A blank page (letter size, white placeholder images) for a page the reader failed on."""
    data = _extract_page_safely(None, index)
    data.warnings = [WARN_READER_FAILED.format(reason=reason)]
    data.image, data.thumb = f"pages/page_{index:03d}.png", f"pages/thumb_{index:03d}.png"
    data.image_dpi = _render_outputs(None, data, out / data.image, out / data.thumb, render_dpi, thumb_width)
    return data


def extract_page(page: eng.Page, index: int) -> PageData:
    """Extract display-space geometry and text of one page (no rendering).

    ``page`` comes from :func:`open_pdf` (or ``pdf_engine.PdfFile``). ``image`` /
    ``thumb`` are left empty and ``image_dpi`` is 0; ``extract_document`` fills them.
    Failures of the drawing, text or image sub-steps are logged and leave the
    corresponding part empty instead of raising.
    """
    warnings: list[str] = []
    with PDF_LOCK:
        width, height, rotation = _page_size(page)
        matrix = page.rotation_matrix

        scan: Optional[eng.PageScan] = None
        try:
            scan = eng.scan_page(page, max_drawings=MAX_DRAWINGS_PER_PAGE)  # one walk for everything
            art = scan.line_art
            if art.n_drawings > MAX_DRAWINGS_PER_PAGE:
                log.warning("page %d: more than %d drawing items; too complex for automatic detection", index,
                            MAX_DRAWINGS_PER_PAGE)
                del art
                geometry = _Geometry()
                warnings.append(WARN_TOO_COMPLEX)
            else:
                geometry = _geometry_from_line_art(art, matrix, width, height)
                del art
                if len(geometry.segments) > MAX_SEGMENTS_PER_PAGE:
                    log.warning("page %d: %d segments; too complex for automatic detection", index,
                                len(geometry.segments))
                    geometry = _Geometry()
                    warnings.append(WARN_TOO_COMPLEX)
        except Exception:  # noqa: BLE001 - one broken content stream must not kill the job
            log.warning("page %d: drawing extraction failed; no linework extracted", index, exc_info=True)
            geometry = _Geometry()
            warnings.append(WARN_NO_LINEWORK)

        try:
            texts = _extract_texts(page, matrix, width, height, scan.text_objects if scan else None)
        except Exception:  # noqa: BLE001
            log.warning("page %d: text extraction failed; no text extracted", index, exc_info=True)
            texts = []
            warnings.append(WARN_NO_TEXT)

        try:
            texts += _shx_annotation_texts(page, matrix, width, height, texts)
        except Exception:  # noqa: BLE001
            log.warning("page %d: reading SHX text comments failed", index, exc_info=True)
        if len(texts) > MAX_TEXTS_PER_PAGE:
            log.warning("page %d: %d text spans; keeping the first %d", index, len(texts), MAX_TEXTS_PER_PAGE)
            del texts[MAX_TEXTS_PER_PAGE:]
            warnings.append(WARN_TOO_MUCH_TEXT)

        try:
            coverage = _image_coverage(page, matrix, width, height, scan.images if scan else None)
        except Exception:  # noqa: BLE001
            log.warning("page %d: image inspection failed; assuming no images", index, exc_info=True)
            coverage = 0.0

    has_vector = geometry.linework >= VECTOR_MIN_LINEWORK
    is_raster = coverage >= RASTER_MIN_COVERAGE and not has_vector
    return PageData(
        index=index,
        width=width,
        height=height,
        rotation=rotation,
        has_vector=has_vector,
        is_raster=is_raster,
        image="",
        image_dpi=0,
        thumb="",
        styles=geometry.styles,
        paths=geometry.paths,
        segments=geometry.segments,
        texts=texts,
        layers=geometry.layers,
        warnings=warnings,
    )


def load_page(out_dir: str, index: int) -> PageData:
    """Load the cached ``PageData`` of page ``index`` written by :func:`extract_document`.

    Reads ``cache/page_NNN.json.gz`` (columnar format 2), else a legacy
    ``cache/page_NNN.json`` written by earlier versions. Raises ``FileNotFoundError`` if
    the page was never extracted into ``out_dir``.
    """
    path = _cache_path(Path(out_dir), index)
    if path.exists():
        return page_from_json(gzip.decompress(path.read_bytes()).decode("utf-8"))
    legacy = Path(out_dir) / "cache" / f"page_{index:03d}.json"
    return page_from_json(legacy.read_text(encoding="utf-8"))


def page_stub(data: PageData) -> PageData:
    """``data`` without its geometry (styles, paths, segments, texts, layers)."""
    return dataclasses.replace(data, styles={}, paths=[], segments=[], texts=[], layers=[])


def _cache_path(out: Path, index: int) -> Path:
    return out / "cache" / f"page_{index:03d}.json.gz"


def render_page(pdf_path: str, index: int, out_path: str, dpi: int) -> int:
    """Render page ``index`` of ``pdf_path`` to a PNG at ``out_path`` (display space).

    Returns the DPI actually used: normally ``dpi``, lower for sheets so large that the
    image would exceed :data:`MAX_RENDER_PIXELS` / :data:`MAX_RENDER_SIDE`.

    Raises:
        FileNotFoundError / ValueError: as :func:`extract_document`.
        IndexError: ``index`` is not a page of the document.
    """
    with PDF_LOCK:
        doc = open_pdf(pdf_path)
        try:
            if not 0 <= index < doc.page_count:
                raise IndexError(f"page index {index} out of range (document has {doc.page_count} pages)")
            page = doc.load_page(index)
            try:
                img, used_dpi = _render_image(page, max(1, int(dpi)))
            finally:
                page.close()
            Path(out_path).parent.mkdir(parents=True, exist_ok=True)
            _write_atomic(Path(out_path), _png_bytes(img))
            return used_dpi
        finally:
            doc.close()


# ============================================================================ styles


def normalize_dashes(dashes: Any) -> str:
    """Normalize a PDF dash specification to the style-key form.

    ``"[ 6 3 ] 0"`` -> ``"6 3"``; ``"[] 0"`` / ``None`` -> ``""`` (solid). The phase is
    dropped and every length is printed with at most two decimals (``3.9999998`` -> ``4``,
    ``0.5`` -> ``0.5``). Invalid arrays (negative, non-finite or all-zero lengths) render
    solid in PDF viewers and therefore normalize to ``""``. Accepts the string form
    above or a plain sequence of numbers (what the PDF engine reports).
    """
    if dashes is None:
        return ""
    if isinstance(dashes, str):
        text = dashes
        if "[" in text:
            start = text.index("[") + 1
            end = text.find("]", start)
            text = text[start:] if end < 0 else text[start:end]
        try:
            values = [float(v) for v in _NUMBER_RE.findall(text)]
        except ValueError:
            return ""
    else:
        try:
            values = [float(v) for v in dashes]
        except (TypeError, ValueError):
            return ""
    if not values or any(not math.isfinite(v) or v < 0 for v in values) or sum(values) <= 0:
        return ""
    return " ".join(_format_number(v) for v in values)


def color_to_hex(color: Any) -> Optional[str]:
    """Convert a color (gray / RGB / CMYK tuple of 0..1 floats) to ``#rrggbb``.

    Returns ``None`` for a missing or unrecognized color.
    """
    if color is None:
        return None
    if isinstance(color, (int, float)):
        color = (color,)
    try:
        comps = [float(c) for c in color]
    except (TypeError, ValueError):
        return None
    if not comps or any(not math.isfinite(c) for c in comps):
        return None
    # Snap to 1/1000 first: ICC color conversion adds ~1e-4 noise (gray 0.5 can come back
    # as (0.49996, 0.50004, 0.49993)), which would otherwise straddle a rounding boundary
    # and split one pen into two style keys.
    comps = [min(1.0, max(0.0, round(c, 3))) for c in comps]
    if len(comps) == 1:
        r = g = b = comps[0]
    elif len(comps) == 3:
        r, g, b = comps
    elif len(comps) == 4:
        c, m, y, k = comps
        r, g, b = (1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k)
    else:
        return None
    return "#{:02x}{:02x}{:02x}".format(*(int(v * 255 + 0.5) for v in (r, g, b)))


def stroke_style_key(width: Any, color: Optional[str], dashes: str, layer: str) -> str:
    """Build the style key of a stroked path (see module docstring)."""
    return f"w{_quantize_width(width):.2f}|{color or 'none'}|{dashes}|{layer}"


def fill_style_key(fill: Optional[str], layer: str) -> str:
    """Build the style key carried by the outline segments of a fill-only path."""
    return f"fill|{fill or 'none'}|{layer}"


def _quantize_width(width: Any) -> float:
    try:
        w = abs(float(width))
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(w):
        return 0.0
    return round(round(w / WIDTH_STEP) * WIDTH_STEP, 2)


def _format_number(v: float) -> str:
    s = f"{round(v, 2):.2f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def _clean_layer(layer: Any) -> str:
    return str(layer).replace("|", "/") if layer else ""


@dataclass(frozen=True)
class _PathStyle:
    """Resolved paint of one drawing."""

    segment_style: str  # key carried by the path's segments
    path_style: str  # VPath.style ("" for fill-only paths)
    fill: Optional[str]  # VPath.fill
    stroked: bool
    style: Style  # PageData.styles entry for ``segment_style``
    layer: str


def _resolve_style(d: dict, cache: dict[tuple, Optional[_PathStyle]]) -> Optional[_PathStyle]:
    """Map a drawing dict to its style; ``None`` for invisible paints. Memoized."""
    raw = (
        d.get("type"),
        d.get("width"),
        d.get("color"),
        d.get("dashes"),
        d.get("layer"),
        d.get("fill"),
        d.get("stroke_opacity"),
        d.get("fill_opacity"),
    )
    return _resolve_style_raw(raw, cache)


def _resolve_style_raw(raw: tuple, cache: dict[tuple, Optional[_PathStyle]]) -> Optional[_PathStyle]:
    """``_resolve_style`` for a ``(type, width, color, dashes, layer, fill, stroke_opacity,
    fill_opacity)`` tuple."""
    try:
        return cache[raw]
    except KeyError:
        pass
    except TypeError:  # unhashable junk in the dict: resolve without caching
        return _compute_style(*raw)
    resolved = cache[raw] = _compute_style(*raw)
    return resolved


def _compute_style(
    typ: Any, width: Any, color: Any, dashes: Any, layer: Any, fill: Any, s_opacity: Any, f_opacity: Any
) -> Optional[_PathStyle]:
    typ = typ or "s"
    layer_name = _clean_layer(layer)
    stroked = typ in ("s", "fs") and not _is_zero(s_opacity)
    filled = typ in ("f", "fs") and not _is_zero(f_opacity)
    fill_hex = color_to_hex(fill) if filled else None
    if stroked:
        color_hex = color_to_hex(color)
        dash = normalize_dashes(dashes)
        key = stroke_style_key(width, color_hex, dash, layer_name)
        style = Style(key=key, width=_quantize_width(width), color=color_hex or "none", dashes=dash, layer=layer_name)
        return _PathStyle(key, key, fill_hex, True, style, layer_name)
    if filled:
        key = fill_style_key(fill_hex, layer_name)
        style = Style(key=key, width=0.0, color=fill_hex or "none", dashes="", layer=layer_name)
        return _PathStyle(key, "", fill_hex, False, style, layer_name)
    return None


def _is_zero(v: Any) -> bool:
    try:
        return v is not None and float(v) <= 0.0
    except (TypeError, ValueError):
        return False


# ========================================================================== geometry


@dataclass
class _Geometry:
    styles: dict[str, Style] = field(default_factory=dict)
    paths: list[VPath] = field(default_factory=list)
    segments: list[Segment] = field(default_factory=list)
    layers: list[str] = field(default_factory=list)
    linework: int = 0  # stroked straight segments + stroked beziers, sheet border excluded


class _PathInfo(NamedTuple):
    style: _PathStyle
    close_path: bool
    n_curves: int
    seqno: int
    rect_only: bool  # every item was a rectangle / quad (implicitly closed)
    scissor: Optional[BBox]  # active clip bbox (unrotated space), None = unclipped


_ClipStack = list[tuple[int, Optional[BBox]]]  # (nesting level, effective clip bbox)


def _update_clip_stack(d: dict, stack: _ClipStack) -> bool:
    """Track clip nesting from an extended drawing entry; True if ``d`` is not a path.

    A ``clip`` (or transparency ``group``) entry sits at nesting level L;
    the paths it applies to follow at levels > L, and the first entry at a level <= L
    ends it. The effective clip of a path is the intersection of all enclosing clip
    bboxes ("scissors"); groups do not clip but occupy a level.
    """
    level = d.get("level")
    if level is not None:
        while stack and stack[-1][0] >= level:
            stack.pop()
    typ = d.get("type")
    if typ not in ("clip", "group"):
        return False
    if level is not None:
        rect = stack[-1][1] if stack else None
        if typ == "clip":
            scissor = _finite_rect(d.get("scissor"))
            if scissor is not None:
                rect = scissor if rect is None else _intersect(rect, scissor)
        stack.append((level, rect))
    return True


def _finite_rect(r: Any) -> Optional[BBox]:
    """A clip rect as a tuple; None if missing, malformed or effectively unbounded."""
    try:
        x0, y0, x1, y1 = (float(v) for v in r)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) and abs(v) < _MAX_ABS_COORD for v in (x0, y0, x1, y1)):
        return None
    return (x0, y0, x1, y1)


def _intersect(a: BBox, b: BBox) -> BBox:
    return (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))


def clip_segments(segs: np.ndarray, rects: np.ndarray, eps: float = CLIP_EPS_PT) -> tuple[np.ndarray, np.ndarray]:
    """Clip segments ``(n, 4)`` to per-segment rectangles ``(n, 4)`` (Liang-Barsky).

    Visibility is decided against the rectangles grown by ``eps`` (linework drawn exactly
    on a viewport edge must survive float noise); trimming uses the exact rectangles, or
    for linework only noise-close to one (within :data:`CLIP_NOISE_PT`) rectangles grown
    by that much.
    Unbounded sides may be +-inf. Returns ``(clipped, visible)``: endpoints of untouched
    segments are bit-identical to the input; segments with no part inside their
    rectangle have ``visible == False``.
    """
    x1, y1, dx, dy = segs[:, 0], segs[:, 1], segs[:, 2] - segs[:, 0], segs[:, 3] - segs[:, 1]

    def parameters(grow: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        t0, t1 = np.zeros(len(segs)), np.ones(len(segs))
        ok = np.ones(len(segs), dtype=bool)
        for p, q in (
            (-dx, x1 - (rects[:, 0] - grow)),
            (dx, (rects[:, 2] + grow) - x1),
            (-dy, y1 - (rects[:, 1] - grow)),
            (dy, (rects[:, 3] + grow) - y1),
        ):
            r = q / p
            ok &= ~((p == 0) & (q < 0))
            t0 = np.where(p < 0, np.maximum(t0, r), t0)
            t1 = np.where(p > 0, np.minimum(t1, r), t1)
        return t0, t1, ok & (t0 <= t1)

    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        t0, t1, exact_ok = parameters(0.0)
        t0_noise, t1_noise, noise_ok = parameters(min(CLIP_NOISE_PT, eps))
        t0_eps, t1_eps, visible = parameters(eps)
        # visible only thanks to the tolerance (edge-aligned, float noise): trim with the grown rect
        t0 = np.where(exact_ok, t0, np.where(noise_ok, t0_noise, t0_eps))
        t1 = np.where(exact_ok, t1, np.where(noise_ok, t1_noise, t1_eps))
        out = segs.copy()
        start, end = visible & (t0 > 0), visible & (t1 < 1)
        out[start, 0] = (x1 + t0 * dx)[start]
        out[start, 1] = (y1 + t0 * dy)[start]
        out[end, 2] = (x1 + t1 * dx)[end]
        out[end, 3] = (y1 + t1 * dy)[end]
    return out, visible


def _build_geometry(
    drawings: Iterable[dict],
    matrix: Sequence[float],
    width: float,
    height: float,
) -> _Geometry:
    """Convert drawing dicts (unrotated space) to display-space segments and paths.

    ``drawings`` use the extended drawing-dict vocabulary (paths with
    ``l`` / ``re`` / ``qu`` / ``c`` items, plus ``clip`` / ``group`` entries carrying
    nesting levels); points may be tuples or objects with ``x`` / ``y``. ``matrix``
    is the page's rotation matrix ``(a, b, c, d, e, f)``. The PDF engine itself feeds
    :func:`_geometry_from_line_art`; this entry point serves tests and tooling.
    """
    # ---- 1. walk the drawings once, collecting primitives in flat lists ---------------
    line_xy: list[float] = []  # x1, y1, x2, y2 per straight segment
    line_path: list[int] = []
    line_order: list[int] = []
    curve_xy: list[float] = []  # P0..P3 (8 floats) per cubic bezier
    curve_path: list[int] = []
    curve_order: list[int] = []
    infos: list[_PathInfo] = []
    style_cache: dict[tuple, Optional[_PathStyle]] = {}
    order = 0
    n_bad = 0

    lp_append, lo_append = line_path.append, line_order.append
    cp_append, co_append = curve_path.append, curve_order.append
    clip_stack: _ClipStack = []

    for d in drawings:
        try:
            if _update_clip_stack(d, clip_stack):
                continue
            style = _resolve_style(d, style_cache)
            items = d.get("items")
            if style is None or not items:
                continue
            pidx = len(infos)
            n_curves = 0
            rect_only = True
            first_order = order
            for it in items:
                op = it[0]
                if op == "l":
                    p, q = _xy(it[1]), _xy(it[2])
                    line_xy += (p[0], p[1], q[0], q[1])
                    lp_append(pidx)
                    lo_append(order)
                    order += 1
                    rect_only = False
                elif op == "re":
                    r = it[1]
                    x0, y0, x1, y1 = (r.x0, r.y0, r.x1, r.y1) if hasattr(r, "x0") else (r[0], r[1], r[2], r[3])
                    line_xy += (x0, y0, x1, y0, x1, y0, x1, y1, x1, y1, x0, y1, x0, y1, x0, y0)
                    line_path += (pidx, pidx, pidx, pidx)
                    line_order += (order, order + 1, order + 2, order + 3)
                    order += 4
                elif op == "qu":
                    ul, ur, ll, lr = (_xy(p) for p in _quad_points(it[1]))
                    line_xy += (
                        ul[0], ul[1], ur[0], ur[1],
                        ur[0], ur[1], lr[0], lr[1],
                        lr[0], lr[1], ll[0], ll[1],
                        ll[0], ll[1], ul[0], ul[1],
                    )  # fmt: skip
                    line_path += (pidx, pidx, pidx, pidx)
                    line_order += (order, order + 1, order + 2, order + 3)
                    order += 4
                elif op == "c":
                    p0, p1, p2, p3 = _xy(it[1]), _xy(it[2]), _xy(it[3]), _xy(it[4])
                    curve_xy += (p0[0], p0[1], p1[0], p1[1], p2[0], p2[1], p3[0], p3[1])
                    cp_append(pidx)
                    co_append(order)
                    order += 1
                    n_curves += 1
                    rect_only = False
                # anything else (unknown operator) is ignored
            if order == first_order:
                continue
            scissor = clip_stack[-1][1] if clip_stack else None
            infos.append(
                _PathInfo(style, bool(d.get("closePath")), n_curves, int(d.get("seqno") or 0), rect_only, scissor)
            )
        except Exception:  # noqa: BLE001 - malformed drawing: drop it, keep the page
            n_bad += 1
            # roll back anything this drawing appended
            pidx = len(infos)
            _truncate_from_path(pidx, line_xy, line_path, line_order, 4)
            _truncate_from_path(pidx, curve_xy, curve_path, curve_order, 8)
    if n_bad:
        log.warning("skipped %d malformed drawing(s)", n_bad)
    if not infos:
        return _Geometry()
    return _geometry_from_primitives(
        np.asarray(line_xy, dtype=np.float64).reshape(-1, 4),
        np.asarray(line_path, dtype=np.int64),
        np.asarray(line_order, dtype=np.int64),
        np.asarray(curve_xy, dtype=np.float64).reshape(-1, 8),
        np.asarray(curve_path, dtype=np.int64),
        np.asarray(curve_order, dtype=np.int64),
        infos,
        matrix,
        width,
        height,
    )


def _xy(p: Any) -> tuple[float, float]:
    return (p.x, p.y) if hasattr(p, "x") else (p[0], p[1])


def _geometry_from_line_art(art: eng.LineArt, matrix: Sequence[float], width: float, height: float) -> _Geometry:
    """Display-space geometry from the engine's line art (invisible paints dropped)."""
    if art.n_bad:
        log.warning("skipped %d unreadable path(s)", art.n_bad)
    style_cache: dict[tuple, Optional[_PathStyle]] = {}
    styles = [_resolve_style_raw(p.style_raw, style_cache) for p in art.paths]
    keep = np.fromiter((st is not None for st in styles), dtype=bool, count=len(styles))
    if not keep.any():
        return _Geometry()
    infos = [_PathInfo(st, p.close_path, p.n_curves, p.seqno, p.rect_only, p.scissor)
             for st, p in zip(styles, art.paths) if st is not None]
    new_index = np.cumsum(keep) - 1
    lk = keep[art.line_path] if len(art.line_path) else np.zeros(0, dtype=bool)
    ck = keep[art.curve_path] if len(art.curve_path) else np.zeros(0, dtype=bool)
    return _geometry_from_primitives(
        art.lines[lk], new_index[art.line_path[lk]], art.line_order[lk],
        art.curves[ck], new_index[art.curve_path[ck]], art.curve_order[ck],
        infos, matrix, width, height,
    )


def _geometry_from_primitives(
    lines: np.ndarray,
    seg_path: np.ndarray,
    seg_major: np.ndarray,
    curves: np.ndarray,
    curve_path: np.ndarray,
    curve_order: np.ndarray,
    infos: list[_PathInfo],
    matrix: Sequence[float],
    width: float,
    height: float,
) -> _Geometry:
    """Steps 2-5 of the geometry build: flatten, clip, transform, dedupe, group."""
    # ---- 2. numpy: flatten curves, merge with lines in drawing order -----------------
    seg_minor = np.zeros(len(lines), dtype=np.int64)
    seg_curve = np.zeros(len(lines), dtype=bool)
    if len(curve_path):
        csegs, cidx, piece = flatten_beziers(curves, BEZIER_TOLERANCE_PT, BEZIER_MAX_PIECES)
        lines = np.vstack([lines, csegs])
        seg_path = np.concatenate([seg_path, curve_path[cidx]])
        seg_major = np.concatenate([seg_major, curve_order[cidx]])
        seg_minor = np.concatenate([seg_minor, piece])
        seg_curve = np.concatenate([seg_curve, np.ones(len(csegs), dtype=bool)])
        sort = np.lexsort((seg_minor, seg_major))
        lines, seg_path, seg_curve = lines[sort], seg_path[sort], seg_curve[sort]

    # ---- 3. clip to the active clip paths (viewports, crop regions) -------------------
    clipped_path = np.zeros(len(infos), dtype=bool)
    if any(info.scissor is not None for info in infos):
        unbounded = (-np.inf, -np.inf, np.inf, np.inf)
        rects = np.array([info.scissor or unbounded for info in infos], dtype=np.float64)[seg_path]
        clipped, visible = clip_segments(lines, rects)
        touched = ~visible | (clipped != lines).any(axis=1)
        clipped_path[seg_path[touched]] = True
        lines = np.where(visible[:, None], clipped, np.nan)  # NaN rows are dropped below

    # ---- 4. to display space, quantize, filter, dedupe --------------------------------
    a, b, c, d_, e, f = (float(v) for v in matrix)
    xs, ys = lines[:, 0::2], lines[:, 1::2]
    disp = np.empty_like(lines)
    with np.errstate(invalid="ignore", over="ignore"):  # inf/NaN rows are dropped below
        disp[:, 0::2] = a * xs + c * ys + e
        disp[:, 1::2] = b * xs + d_ * ys + f
        # NaN/inf, and coordinates so far out that quantizing would overflow int64
        keep = (np.abs(disp) < _MAX_ABS_COORD).all(axis=1)
    disp = np.where(keep[:, None], disp, 0.0)
    q = np.rint(disp * _COORD_SCALE).astype(np.int64)
    keep &= (q[:, 0] != q[:, 2]) | (q[:, 1] != q[:, 3])  # zero length
    m = OFFPAGE_MARGIN_PT
    keep &= ~(
        (np.maximum(disp[:, 0], disp[:, 2]) < -m)
        | (np.minimum(disp[:, 0], disp[:, 2]) > width + m)
        | (np.maximum(disp[:, 1], disp[:, 3]) < -m)
        | (np.minimum(disp[:, 1], disp[:, 3]) > height + m)
    )
    idx = np.nonzero(keep)[0]
    idx = idx[_first_unique_within_path(q[idx], seg_path[idx])]
    q, seg_path, seg_curve = q[idx], seg_path[idx], seg_curve[idx]
    if len(q) == 0:
        return _Geometry()

    # ---- 5. group into paths (segments of a path are contiguous, paths in order) ------
    old_ids, starts, counts = np.unique(seg_path, return_index=True, return_counts=True)
    new_path_of_seg = np.repeat(np.arange(len(old_ids)), counts)
    coords = q / _COORD_SCALE
    minx = np.minimum(coords[:, 0], coords[:, 2])
    maxx = np.maximum(coords[:, 0], coords[:, 2])
    miny = np.minimum(coords[:, 1], coords[:, 3])
    maxy = np.maximum(coords[:, 1], coords[:, 3])
    bx0 = np.minimum.reduceat(minx, starts).tolist()
    by0 = np.minimum.reduceat(miny, starts).tolist()
    bx1 = np.maximum.reduceat(maxx, starts).tolist()
    by1 = np.maximum.reduceat(maxy, starts).tolist()
    ends = starts + counts - 1
    geom_closed = (q[starts, 0] == q[ends, 2]) & (q[starts, 1] == q[ends, 3]) & (counts >= 2)
    # a path cut by a clip is only closed if what remains still closes geometrically
    implicit_ok = (~clipped_path[old_ids]).tolist()
    geom_closed = geom_closed.tolist()

    segments_out = _make_segments(coords, seg_path, new_path_of_seg, seg_curve, infos)

    kept_infos = [infos[o] for o in old_ids.tolist()]
    paths_out = [
        VPath(
            id=new_id,
            bbox=(x0, y0, x1, y1),
            style=info.style.path_style,
            fill=info.style.fill,
            closed=closed or ((info.close_path or info.rect_only) and implicit),
            seg_ids=list(range(start, start + count)),
            n_curves=info.n_curves,
            seqno=info.seqno,
        )
        for new_id, (info, x0, y0, x1, y1, closed, implicit, start, count) in enumerate(
            zip(kept_infos, bx0, by0, bx1, by1, geom_closed, implicit_ok, starts.tolist(), counts.tolist())
        )
    ]

    unique_styles = {id(info.style): info.style for info in kept_infos}.values()
    styles = {st.segment_style: st.style for st in unique_styles}
    layers = sorted({st.layer for st in unique_styles if st.layer})

    # Linework measure for has_vector: stroked straight segments + original beziers,
    # ignoring a sheet-border rectangle.
    stroked = np.fromiter((info.style.stroked for info in kept_infos), dtype=bool, count=len(kept_infos))
    n_beziers = np.fromiter((info.n_curves for info in kept_infos), dtype=np.int64, count=len(kept_infos))
    n_curve_pieces = np.bincount(new_path_of_seg, weights=seg_curve, minlength=len(old_ids)).astype(np.int64)
    border = (
        (counts <= BORDER_MAX_SEGMENTS)
        & (np.asarray(bx1) - np.asarray(bx0) >= BORDER_MIN_SPAN * width)
        & (np.asarray(by1) - np.asarray(by0) >= BORDER_MIN_SPAN * height)
    )
    linework = int(((counts - n_curve_pieces + n_beziers) * (stroked & ~border)).sum())

    return _Geometry(styles=styles, paths=paths_out, segments=segments_out, layers=layers, linework=linework)


def _make_segments(
    coords: np.ndarray,
    seg_path: np.ndarray,
    new_path_of_seg: np.ndarray,
    seg_curve: np.ndarray,
    infos: list[_PathInfo],
) -> list[Segment]:
    style_of_old = [info.style.segment_style for info in infos]
    styles = [style_of_old[p] for p in seg_path.tolist()]
    x1, y1, x2, y2 = (coords[:, k].tolist() for k in range(4))
    return [
        Segment(i, a, b, c, d, s, p, cv)
        for i, (a, b, c, d, s, p, cv) in enumerate(
            zip(x1, y1, x2, y2, styles, new_path_of_seg.tolist(), seg_curve.tolist())
        )
    ]


def _first_unique_within_path(q: np.ndarray, path: np.ndarray) -> np.ndarray:
    """Indices (ascending) of the first occurrence of each segment within its path.

    Two segments are duplicates when they join the same two (quantized) endpoints in
    either direction.
    """
    n = len(q)
    if n < 2:
        return np.arange(n)
    # Only segments of multi-segment paths can have duplicates ("path" is sorted).
    same_prev = np.zeros(n, dtype=bool)
    same_prev[1:] = path[1:] == path[:-1]
    multi = same_prev.copy()
    multi[:-1] |= same_prev[1:]
    cand = np.nonzero(multi)[0]
    keep = ~multi
    if len(cand):
        qc = q[cand]
        swap = (qc[:, 0] > qc[:, 2]) | ((qc[:, 0] == qc[:, 2]) & (qc[:, 1] > qc[:, 3]))
        canon = np.where(swap[:, None], qc[:, [2, 3, 0, 1]], qc)
        keys = np.column_stack([path[cand], canon])
        # lexsort is stable: within a group of equal rows the earliest index comes first.
        order = np.lexsort(keys.T[::-1])
        sk = keys[order]
        first = np.ones(len(order), dtype=bool)
        first[1:] = (sk[1:] != sk[:-1]).any(axis=1)
        keep[cand[order[first]]] = True
    return np.nonzero(keep)[0]


def flatten_beziers(
    ctrl: np.ndarray, tolerance: float = BEZIER_TOLERANCE_PT, max_pieces: int = BEZIER_MAX_PIECES
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Flatten cubic beziers into chords whose deviation from the curve is <= ``tolerance``.

    ``ctrl`` is ``(m, 8)``: ``P0x P0y P1x P1y P2x P2y P3x P3y`` per curve. Uses the
    standard bound ``max|B - chord| <= 3/4 * max|P_i - 2P_{i+1} + P_{i+2}| / n^2`` to pick
    the number of uniform pieces ``n`` per curve. Returns ``(segments (k, 4),
    curve_index (k,), piece_index (k,))``; consecutive pieces share endpoints exactly and
    the first/last pieces start/end exactly at ``P0`` / ``P3``.
    """
    ctrl = np.asarray(ctrl, dtype=np.float64).reshape(-1, 8)
    m = len(ctrl)
    if m == 0:
        return np.zeros((0, 4)), np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64)
    P = ctrl.reshape(m, 4, 2)
    with np.errstate(invalid="ignore", over="ignore"):
        d1 = np.hypot(*(P[:, 0] - 2 * P[:, 1] + P[:, 2]).T)
        d2 = np.hypot(*(P[:, 1] - 2 * P[:, 2] + P[:, 3]).T)
        dd = np.maximum(d1, d2)
        n = np.ceil(np.sqrt(0.75 * dd / max(tolerance, 1e-9)))
    n = np.where(np.isfinite(n), n, 1.0)
    n = np.clip(n, 1, max_pieces).astype(np.int64)

    npts = n + 1
    cid = np.repeat(np.arange(m), npts)
    first = np.cumsum(npts) - npts
    k = np.arange(int(npts.sum())) - np.repeat(first, npts)
    t = (k / n[cid])[:, None]
    u = 1.0 - t
    Q = P[cid]
    with np.errstate(invalid="ignore", over="ignore"):  # non-finite curves are dropped later
        pts = (u * u * u) * Q[:, 0] + (3.0 * u * u * t) * Q[:, 1] + (3.0 * u * t * t) * Q[:, 2] + (t * t * t) * Q[:, 3]
    starts = np.nonzero(k < n[cid])[0]
    segs = np.hstack([pts[starts], pts[starts + 1]])
    return segs, cid[starts], k[starts]


def _quad_points(quad: Any) -> tuple[Any, Any, Any, Any]:
    """(ul, ur, ll, lr) of a quad object (``ul`` / ``ur`` / ``ll`` / ``lr``) or a 4-point sequence."""
    if hasattr(quad, "ul"):
        return quad.ul, quad.ur, quad.ll, quad.lr
    return quad[0], quad[1], quad[2], quad[3]


def _truncate_from_path(pidx: int, xy: list[float], paths: list[int], orders: list[int], width: int) -> None:
    """Roll back the primitives of path ``pidx`` (and any later ones) after a bad drawing.

    The three parallel lists are cut to the same primitive count, which also repairs a
    primitive whose fields were only partially appended when the error struck.
    """
    n = min(len(paths), len(orders), len(xy) // width)
    while n and paths[n - 1] >= pidx:
        n -= 1
    del paths[n:]
    del orders[n:]
    del xy[n * width :]


# ============================================================================== text


def _extract_texts(page: eng.Page, matrix: Sequence[float], width: float, height: float,
                   text_objects: Optional[dict] = None) -> list[TextSpan]:
    a, b, c, d, e, f = (float(v) for v in matrix)
    out: list[TextSpan] = []
    n_bad = 0
    lines = eng.text_lines(page) if text_objects is None else eng.text_lines(page, text_objects)
    for line in lines:
        for span in line.get("spans", ()):
            try:
                _append_span_pieces(out, line, span, (a, b, c, d, e, f), width, height)
            except Exception:  # noqa: BLE001 - one odd span must not cost the page its text
                n_bad += 1
    if n_bad:
        log.warning("skipped %d malformed text span(s)", n_bad)
    return out


def _append_span_pieces(
    out: list[TextSpan],
    line: dict,
    span: dict,
    matrix: tuple[float, float, float, float, float, float],
    width: float,
    height: float,
) -> None:
    """Split one engine span into labels and append them to ``out`` (display space)."""
    chars = span.get("chars") or ()
    if not chars:
        return
    a, b, c, d, e, f = matrix
    ux, uy = (float(v) for v in line.get("dir") or (1.0, 0.0))
    angle = _display_angle(ux, uy, (a, b, c, d))
    size = float(span.get("size") or 0.0)
    font = str(span.get("font") or "")
    for i0, i1 in split_span_chars(chars, ux, uy, size):
        text = "".join(" " if _is_blank(ch.get("c", "")) else ch["c"] for ch in chars[i0 : i1 + 1])
        bbox = _chars_bbox(chars, i0, i1)
        if bbox is None:
            continue
        dbox = _transform_bbox(bbox, a, b, c, d, e, f)
        if dbox[2] < 0 or dbox[3] < 0 or dbox[0] > width or dbox[1] > height:
            continue  # outside the visible (cropped) page
        out.append(TextSpan(id=len(out), text=text, bbox=dbox, size=round(size, 2), angle=angle, font=font))


def _shx_annotation_texts(
    page: eng.Page, matrix: Sequence[float], width: float, height: float, existing: Sequence[TextSpan]
) -> list[TextSpan]:
    """Text spans for AutoCAD "SHX Text" comment annotations (see module docstring).

    Reads the annotation dictionaries directly (SHX sheets carry thousands of them).
    """
    entries = eng.annotations(page.file, page.index)
    if not entries:
        return []
    a, b, c, d, e, f = (float(v) for v in matrix)
    # PDF user space -> unrotated page space (origin top-left of the visible box, y down)
    pa, pb, pc, pd, ox, oy = page.page_matrix
    real: dict[str, list[BBox]] = {}
    for t in existing:
        real.setdefault(" ".join(t.text.upper().split()), []).append(t.bbox)
    out: list[TextSpan] = []
    for annot in entries:
        try:
            tag = f"{eng.pdf_text(annot.get('/T'))} {eng.pdf_text(annot.get('/Subj'))}".upper()
            if "SHX" not in tag:
                continue
            text = " ".join(eng.pdf_text(annot.get("/Contents")).split())
            if not text:
                continue
            verts = eng.pdf_numbers(annot.get("/Vertices"))
            if len(verts) >= 4 and len(verts) % 2 == 0:
                xs = [v + ox for v in verts[0::2]]
                ys = [oy - v for v in verts[1::2]]
                bbox: BBox = (min(xs), min(ys), max(xs), max(ys))
                ux, uy = xs[1] - xs[0], ys[1] - ys[0]  # first edge = baseline direction
            else:
                r = eng.pdf_numbers(annot.get("/Rect"))
                if len(r) != 4:
                    continue
                x0, x1 = sorted((r[0] + ox, r[2] + ox))
                y0, y1 = sorted((oy - r[1], oy - r[3]))
                left, top, right, bottom = _annot_insets(annot)
                if x1 - x0 > left + right and y1 - y0 > top + bottom:
                    x0, y0, x1, y1 = x0 + left, y0 + top, x1 - right, y1 - bottom
                bbox = (x0, y0, x1, y1)
                ux, uy = (1.0, 0.0) if x1 - x0 >= y1 - y0 else (0.0, -1.0)
            if not all(math.isfinite(v) for v in bbox):
                continue
            dbox = _transform_bbox(bbox, a, b, c, d, e, f)
            if dbox[2] < 0 or dbox[3] < 0 or dbox[0] > width or dbox[1] > height:
                continue
            if any(_boxes_overlap(dbox, bb) for bb in real.get(text.upper(), ())):
                continue  # the same string exists as real text
            angle = _display_angle(ux, uy, (a, b, c, d))
            along_x = abs(math.cos(math.radians(angle))) >= abs(math.sin(math.radians(angle)))
            size = (dbox[3] - dbox[1]) if along_x else (dbox[2] - dbox[0])
            out.append(
                TextSpan(id=len(existing) + len(out), text=text, bbox=dbox, size=round(size, 2), angle=angle, font="SHX")
            )
        except Exception:  # noqa: BLE001 - one odd annotation must not cost the others
            log.debug("skipping unreadable annotation", exc_info=True)
    return out


def _annot_insets(annot: Any) -> tuple[float, float, float, float]:
    """(left, top, right, bottom) distance from an annotation's /Rect to its drawn box.

    Uses /RD (rectangle differences) when present, else half the border width.
    """
    rd = eng.pdf_numbers(annot.get("/RD"))
    if len(rd) == 4 and all(math.isfinite(v) and v >= 0 for v in rd):
        return rd[0], rd[1], rd[2], rd[3]
    bs = annot.get("/BS")
    w = eng.pdf_numbers(bs.get("/W")) if hasattr(bs, "get") else []
    if not w:
        w = eng.pdf_numbers(annot.get("/Border"))[2:3]
    half = max(0.0, w[0]) / 2 if w and math.isfinite(w[0]) else 0.0
    return half, half, half, half


def _boxes_overlap(p: BBox, q: BBox) -> bool:
    return p[0] < q[2] and q[0] < p[2] and p[1] < q[3] and q[1] < p[3]


def _is_blank(c: str) -> bool:
    """Whitespace, an empty glyph, or a control character (e.g. CID 3 used as space)."""
    return not c or c.isspace() or unicodedata.category(c[0]) == "Cc"


def split_span_chars(chars: Sequence[dict], ux: float, uy: float, size: float) -> list[tuple[int, int]]:
    """Split a rawdict span into label pieces; returns inclusive ``(first, last)`` char indices.

    Pieces start and end on non-blank characters. A new piece starts where the blank run
    between two glyphs has :data:`TEXT_SPLIT_MIN_SPACES`+ characters, or where the gap
    between the glyph boxes along the writing direction ``(ux, uy)`` exceeds
    :data:`TEXT_SPLIT_GAP_EM` x ``size``. Overlapping / backwards glyphs never split.
    """
    pieces: list[tuple[int, int]] = []
    gap_limit = TEXT_SPLIT_GAP_EM * size if size > 0 else math.inf
    start = prev = -1
    prev_end = 0.0
    blanks = 0
    for i, ch in enumerate(chars):
        if _is_blank(ch.get("c", "")):
            blanks += 1
            continue
        lo, hi = _project(ch.get("bbox"), ux, uy)
        if prev < 0:
            start = i
        elif blanks >= TEXT_SPLIT_MIN_SPACES or lo - prev_end > gap_limit:
            pieces.append((start, prev))
            start = i
        prev, prev_end, blanks = i, hi, 0
    if prev >= 0:
        pieces.append((start, prev))
    return pieces


def _project(bbox: Any, ux: float, uy: float) -> tuple[float, float]:
    """Extent of an axis-aligned bbox projected on the direction ``(ux, uy)``."""
    if not bbox:
        return 0.0, 0.0
    x0, y0, x1, y1 = bbox
    lo = ux * (x0 if ux >= 0 else x1) + uy * (y0 if uy >= 0 else y1)
    hi = ux * (x1 if ux >= 0 else x0) + uy * (y1 if uy >= 0 else y0)
    return lo, hi


def _chars_bbox(chars: Sequence[dict], i0: int, i1: int) -> Optional[BBox]:
    x0 = y0 = math.inf
    x1 = y1 = -math.inf
    for ch in chars[i0 : i1 + 1]:
        bb = ch.get("bbox")
        if not bb or _is_blank(ch.get("c", "")):
            continue
        x0, y0 = min(x0, bb[0]), min(y0, bb[1])
        x1, y1 = max(x1, bb[2]), max(y1, bb[3])
    if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
        return None
    return (x0, y0, x1, y1)


def _display_angle(ux: float, uy: float, linear: tuple[float, float, float, float]) -> float:
    """Text angle in display space: degrees CCW on screen (0 = left-to-right, 90 = upwards)."""
    a, b, c, d = linear
    dx, dy = a * ux + c * uy, b * ux + d * uy
    if dx == 0 and dy == 0:
        return 0.0
    ang = round(math.degrees(math.atan2(-dy, dx)), 2)
    if ang <= -180.0:
        ang += 360.0
    return ang + 0.0  # normalizes -0.0


def _transform_bbox(bbox: Sequence[float], a: float, b: float, c: float, d: float, e: float, f: float) -> BBox:
    """Map an axis-aligned bbox through an affine matrix (exact for 90-degree rotations)."""
    x0, y0, x1, y1 = bbox
    xs = (a * x0 + c * y0 + e, a * x1 + c * y0 + e, a * x0 + c * y1 + e, a * x1 + c * y1 + e)
    ys = (b * x0 + d * y0 + f, b * x1 + d * y0 + f, b * x0 + d * y1 + f, b * x1 + d * y1 + f)
    return (_r(min(xs)), _r(min(ys)), _r(max(xs)), _r(max(ys)))


def _r(v: float) -> float:
    return round(v, COORD_DECIMALS) + 0.0


# ============================================================================ images


def _image_coverage(page: eng.Page, matrix: Sequence[float], width: float, height: float,
                    images: Optional[Sequence[BBox]] = None) -> float:
    """Fraction of the visible page covered by the union of placed images (unrotated
    ``images`` boxes, default: read from the page)."""
    if width <= 0 or height <= 0:
        return 0.0
    a, b, c, d, e, f = (float(v) for v in matrix)
    boxes: list[BBox] = []
    for bb in eng.image_boxes(page) if images is None else images:
        if not all(math.isfinite(float(v)) for v in bb):
            continue
        x0, y0, x1, y1 = _transform_bbox(bb, a, b, c, d, e, f)
        x0, y0, x1, y1 = max(0.0, x0), max(0.0, y0), min(width, x1), min(height, y1)
        if x1 > x0 and y1 > y0:
            boxes.append((x0, y0, x1, y1))
    if not boxes:
        return 0.0
    if len(boxes) == 1:
        x0, y0, x1, y1 = boxes[0]
        return (x1 - x0) * (y1 - y0) / (width * height)
    # union area on a coarse grid (images may overlap or tile the page)
    scale = _COVERAGE_GRID / max(width, height)
    gw, gh = max(1, math.ceil(width * scale)), max(1, math.ceil(height * scale))
    mask = np.zeros((gh, gw), dtype=bool)
    for x0, y0, x1, y1 in boxes:
        mask[int(round(y0 * scale)) : int(round(y1 * scale)), int(round(x0 * scale)) : int(round(x1 * scale))] = True
    return float(mask.mean())


# ========================================================================= rendering


def _render_dpi_for(width: float, height: float, dpi: int) -> int:
    """Largest DPI <= ``dpi`` keeping the render within the pixel / side limits."""
    if width <= 0 or height <= 0:
        return dpi
    limit = min(
        math.sqrt(MAX_RENDER_PIXELS / (width * height)) * 72.0,
        MAX_RENDER_SIDE * 72.0 / max(width, height),
    )
    return int(max(MIN_RENDER_DPI, min(dpi, math.floor(limit))))


def _render_image(page: eng.Page, dpi: int) -> tuple[np.ndarray, int]:
    """Render ``page`` as RGB at ``dpi`` (lower for huge sheets); returns (image, DPI used)."""
    width, height, _ = _page_size(page)
    used = _render_dpi_for(width, height, dpi)
    if used < dpi:
        log.info("page %d is %.0fx%.0f pt; rendering at %d dpi instead of %d", page.index, width, height, used, dpi)
    return page.render(used), used


def _png_bytes(img: np.ndarray) -> bytes:
    """PNG encoding of an RGB (h, w, 3) or gray (h, w) uint8 image."""
    if img.ndim == 3:
        img = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise RuntimeError("PNG encoding failed")
    return buf.tobytes()


def _render_outputs(
    page: Optional[eng.Page],
    data: PageData,
    image_path: Path,
    thumb_path: Path,
    dpi: int,
    thumb_width: int,
) -> int:
    """Render the sheet PNG + thumbnail; on failure write white placeholders. Returns DPI."""
    img: Optional[np.ndarray] = None
    used = _render_dpi_for(data.width, data.height, dpi)
    if page is not None:
        try:
            img, used = _render_image(page, dpi)
            _write_atomic(image_path, _png_bytes(img))
        except Exception:  # noqa: BLE001
            log.warning("page %d: rendering failed; writing a blank placeholder", data.index, exc_info=True)
            img = None
            if WARN_RENDER_FAILED not in data.warnings:
                data.warnings.append(WARN_RENDER_FAILED)
    if img is None:
        w = max(1, round(data.width * used / 72.0))
        h = max(1, round(data.height * used / 72.0))
        img = np.full((h, w, 3), 255, dtype=np.uint8)
        _write_atomic(image_path, _png_bytes(img))
    _save_thumbnail(img, thumb_path, thumb_width)
    return used


def _save_thumbnail(img: np.ndarray, path: Path, thumb_width: int) -> None:
    """Area-averaged downscale of an RGB image to exactly ``thumb_width`` pixels wide."""
    h, w = img.shape[:2]
    th = max(1, round(h * thumb_width / w))
    interp = cv2.INTER_AREA if thumb_width < w else cv2.INTER_LINEAR
    small = cv2.resize(img, (thumb_width, th), interpolation=interp)
    _write_atomic(path, _png_bytes(small))


# ========================================================================== helpers


def open_pdf(pdf_path: str) -> eng.PdfFile:
    """Open a PDF for reading, with UI-friendly errors (caller holds PDF_LOCK).

    Raises:
        FileNotFoundError: ``pdf_path`` does not exist.
        ValueError: not a PDF, unreadable, password protected or without pages.
    """
    path = Path(pdf_path)
    if not path.is_file():
        raise FileNotFoundError(f"PDF not found: {pdf_path}")
    name = path.name
    try:
        doc = eng.PdfFile(path)
    except eng.PdfPasswordError as exc:
        raise ValueError("This PDF is password protected. Remove the password and upload it again.") from exc
    except Exception as exc:  # PdfOpenError, OSError, ...
        log.warning("%s: PDFium could not open the file: %s", name, exc)
        if not _looks_like_pdf(path):
            raise ValueError("This file is not a PDF. Upload the drawing set as a PDF.") from exc
        raise ValueError("The PDF could not be read (the file may be empty or damaged). "
                         "Export it again and upload the new copy.") from exc
    try:
        if doc.page_count < 1:
            raise ValueError("This PDF has no pages.")
    except ValueError:
        doc.close()
        raise
    except Exception as exc:  # noqa: BLE001
        doc.close()
        log.warning("%s: reading the PDF failed: %s", name, exc)
        raise ValueError("The PDF could not be read (the file may be damaged). "
                         "Export it again and upload the new copy.") from exc
    return doc


def _looks_like_pdf(path: Path) -> bool:
    """True if the file has a PDF header near its start (or is empty / unreadable)."""
    try:
        with path.open("rb") as fh:
            head = fh.read(1024)
    except OSError:
        return True
    return not head or b"%PDF" in head


def _load_page_safely(doc: eng.PdfFile, index: int) -> Optional[eng.Page]:
    try:
        return doc.load_page(index)
    except Exception:  # noqa: BLE001
        log.warning("page %d could not be loaded; it will be blank", index, exc_info=True)
        return None


def _extract_page_safely(page: Optional[eng.Page], index: int) -> PageData:
    if page is not None:
        try:
            return extract_page(page, index)
        except Exception:  # noqa: BLE001
            log.warning("page %d: extraction failed; continuing with empty geometry", index, exc_info=True)
    width, height, rotation = _FALLBACK_SIZE[0], _FALLBACK_SIZE[1], 0
    if page is not None:
        try:
            width, height, rotation = _page_size(page)
        except Exception:  # noqa: BLE001
            pass
    return PageData(
        index=index,
        width=width,
        height=height,
        rotation=rotation,
        has_vector=False,
        is_raster=False,
        image="",
        image_dpi=0,
        thumb="",
        warnings=[WARN_UNREADABLE_PAGE],
    )


def _page_size(page: eng.Page) -> tuple[float, float, int]:
    """Display-space (width, height) in pt and the /Rotate value; letter size if degenerate."""
    width, height = float(page.width), float(page.height)
    if not (math.isfinite(width) and math.isfinite(height)) or width <= 0 or height <= 0:
        width, height = _FALLBACK_SIZE
    return _r(width), _r(height), int(page.rotation) % 360


def _page_kind(data: PageData) -> str:
    if data.has_vector:
        return f"vector, {len(data.segments)} segments, {len(data.texts)} texts"
    if data.is_raster:
        return "raster"
    return f"no linework, {len(data.texts)} texts"


def _report(progress: Optional[ProgressFn], fraction: float, message: str) -> None:
    if progress is not None:
        progress(min(1.0, max(0.0, fraction)), message)


def _page_to_json(data: PageData) -> str:
    """The page cache document (format 2): ``types.to_json`` layout, except that paths,
    segments and texts are stored column by column (one list per dataclass field) - about
    half the size and much faster to load. ``types.page_from_json`` reads both layouts."""
    d = {f.name: getattr(data, f.name) for f in fields(PageData)}
    d["styles"] = {k: dataclasses.asdict(v) for k, v in data.styles.items()}
    for name, cls, items in (("paths", VPath, data.paths), ("segments", Segment, data.segments),
                             ("texts", TextSpan, data.texts)):
        d[name] = {f.name: [getattr(x, f.name) for x in items] for f in fields(cls)}
    d["format"] = CACHE_FORMAT
    return json.dumps(d, separators=(",", ":"))


def _write_atomic(path: Path, data: bytes) -> None:
    """Write via a unique temp file + rename, so readers never see a partial file."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


# ============================================================================== CLI


def _main(argv: Optional[list[str]] = None) -> int:
    """``python -m app.pipeline.pdf_extract FILE.pdf OUT_DIR [DPI]`` - debug summary."""
    import argparse
    import time

    parser = argparse.ArgumentParser(description="Extract + render a drawing PDF and print a per-page summary.")
    parser.add_argument("pdf")
    parser.add_argument("out_dir")
    parser.add_argument("--dpi", type=int, default=150)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    t0 = time.perf_counter()
    pages = extract_document(args.pdf, args.out_dir, render_dpi=args.dpi)
    for p in pages:
        print(
            f"page {p.index:3d}  {p.width:7.1f}x{p.height:<7.1f} rot={p.rotation:3d}  "
            f"vector={p.has_vector!s:5}  raster={p.is_raster!s:5}  segs={len(p.segments):7d}  "
            f"paths={len(p.paths):6d}  texts={len(p.texts):5d}  styles={len(p.styles):4d}  layers={len(p.layers)}"
        )
    print(f"{len(pages)} pages in {time.perf_counter() - t0:.1f}s")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_main())
