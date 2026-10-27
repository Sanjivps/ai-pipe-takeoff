"""Text recovery (local OCR) for vector sheets whose text is drawn as shapes.

Some drawing sets are crisp vector drawings without a text layer: printing a CAD set
through "Microsoft Print to PDF" (and similar drivers) turns every glyph into a small
filled outline. The linework extracts fine, but every pipe label, fixture tag, title
block and scale note is invisible to the text-based detectors (``labels``,
``sheet_meta``, ``scale_views``, ``fixtures``, ``pipe_network``). This module reads that
text back from a render of the page and returns ordinary
:class:`~app.pipeline.types.TextSpan` objects in display space, so nothing downstream
needs to know the text was recovered (``TextSpan.font == "OCR"`` marks them).

OCR is local: RapidOCR (PP-OCR detection, 180° classification and recognition models,
bundled in the ``rapidocr`` wheel) on onnxruntime. Nothing leaves the machine.

When it runs (:func:`needs_ocr`)
--------------------------------
The page is not a scan and most of its characters are drawn as shapes: at least
:data:`MIN_GLYPHS` glyph-sized fill-only paths (no side above :data:`GLYPH_MAX_PT`) and
more than :data:`GLYPHS_PER_TEXT_CHAR` of them per character of real text. Sets with a
text layer never pay for OCR (filled arrowheads and symbols stay well below the ratio).

How (:func:`recover_page_text`)
-------------------------------
1. The page is rendered from its vectors at ``OCR_DPI`` (300 by default: 3/32" CAD text
   printed half size is ~15 px high) through ``pdf_extract.render_page``, grayscale.
2. Two detection passes: the page as is, and rotated 90° clockwise so text reading
   bottom-to-top is upright for the detector (it finds vertical labels the first pass
   misses, and the first pass finds tags in ovals the second misses). Each pass is cut
   into full-width strips :data:`STRIP_PX` high with :data:`STRIP_OVERLAP_PX` overlap, so
   a line of text is never cut along its length and memory stays bounded.
3. For every detected box the crop orientation plus the 180° classifier give the
   reading direction (0, 90, -90 or skewed isometric text; a crop the classifier wants
   flipped is read both ways). The ink blobs inside the box give the cap height (hence
   the font size, :data:`CAP_HEIGHT_EM`) and the exact extent along the text; ovals,
   pipe and leader lines running into the box do not count.
4. Glyph outlines the detector found no text on (a label inlaid in a dashed line, where
   the dashes hide it; ``-T-`` on a trap primer line) are grouped into lines straight
   from the vector geometry and recognized without detection (:func:`glyph_lines`).
5. Cleanup (:func:`clean_text`): characters a drawing does not use are dropped, leader
   dashes at the ends are stripped, and unambiguous OCR confusions in inch sizes are
   fixed (``3/4°CW`` -> ``3/4"CW``, ``11/2"CW`` -> ``1 1/2"CW``, ``314"HW`` -> ``3/4"HW``).
6. Duplicates (strip overlaps, both passes) are removed by non-maximum suppression that
   prefers complete reads from the pass in which the text is upright, then confidence.
7. Glyph accounting (:func:`second_read`): a read that unread glyph outlines continue
   (a leading '1' a pipe runs into, the rest of a vertical '1"ID' read as 'D'), or that
   covers more outlines than characters ('2V' over '2"V'), is re-read over all of them;
   the new read must keep the old characters, explain more outlines and have no more
   characters than outlines. An inch mark the outlines show after a whole number is
   restored. With ``OCR_IMAGE_REGIONS`` (off by default), raster images pasted on the
   sheet are also read again at their own resolution (:func:`read_image_regions`).
8. The glyph outlines covered by the new spans are removed from the page geometry
   (:func:`strip_text_outlines`): the page then looks like a PDF with a text layer, and
   letters no longer pass for fixture symbols or legend samples.

Spans mimic PDF text spans: the box is centered on the ink across the text and
:data:`BOX_HEIGHT_EM` font sizes high, like an ascender..descender span box.

Cost: ~15 s for a 11x17 sheet on a laptop CPU (more for spec sheets full of text). The
OCR engine is created once per process and serialized by a lock (onnxruntime already
uses every core).
"""
from __future__ import annotations

import logging
import math
import re
import tempfile
import threading
import time
import unicodedata
import weakref
from dataclasses import dataclass
from dataclasses import fields as dataclass_fields
from pathlib import Path
from typing import Any, Iterator, Optional, Sequence

import cv2
import numpy as np
import shapely

from app import sandbox

from .types import BBox, PageData, TextSpan

log = logging.getLogger(__name__)

# ----------------------------------------------------------------------------- tunables

#: Fill-only paths no larger than this (pt, both sides) count as glyph outlines.
GLYPH_MAX_PT = 20.0
#: A page needs at least this many glyph outlines ...
MIN_GLYPHS = 100
#: ... and more than this many per character of real (extractable) text.
GLYPHS_PER_TEXT_CHAR = 4.0
#: Strip height and overlap (px). The overlap bounds the tallest text line read whole.
STRIP_PX = 1280
STRIP_OVERLAP_PX = 160
#: Strips longer than this (px) are split, with :data:`SEGMENT_OVERLAP_PX` overlap.
MAX_STRIP_LEN_PX = 6400
SEGMENT_OVERLAP_PX = 1200
#: Gray level (0..255) below which a pixel is ink.
INK_LEVEL = 160
#: A box this close (px) to an inner strip edge was cut by the strip.
EDGE_PX = 3
#: Recognition confidence needed to keep a read (single characters need more).
MIN_SCORE = 0.6
MIN_SCORE_SINGLE = 0.8
#: Measured glyph height / font size: Arial / Helvetica caps are 0.72 em, and the median
#: glyph blob is a little taller (round overshoot, slashes, antialiasing).
CAP_HEIGHT_EM = 0.74
#: Height of the produced span box across the text, in font sizes.
BOX_HEIGHT_EM = 1.2
#: Angles within this many degrees of a multiple of 90 are snapped to it (isometric riser
#: text sits at 30 / 60 degrees).
ANGLE_SNAP_DEG = 8.0
#: Priority bonus of a read in the pass where its text is upright, and penalty of an
#: upside-down read (CAD text is never drawn upside down; such reads are misclassified).
UPRIGHT_BONUS = 0.15
UPSIDE_DOWN_PENALTY = 0.3
#: An upside-down read is kept only with at least this confidence.
UPSIDE_DOWN_MIN_SCORE = 0.95
#: Two reads overlapping by this share of the smaller box are the same text.
DUPLICATE_OVERLAP = 0.5
#: A column of ink is part of a glyph (not a dash or a line running into the text) when it
#: spans at least this share of the cap height.
GLYPH_COLUMN_SHARE = 0.3
#: Extra length (font sizes) added at each end of a span, like a glyph's side bearing.
SIDE_BEARING_EM = 0.05
FONT = "OCR"

# Page warnings (``PageData.warnings``) — shown to the estimator on the sheet.
WARN_OCR_USED = ("The text on this sheet is drawn as shapes, not real text, so it was read from the image. "
                 "Check the pipe sizes and tags against the drawing.")
WARN_OCR_FAILED = ("The text on this sheet is drawn as shapes and could not be read, so pipe sizes, tags and "
                   "the scale may be missing.")
WARN_OCR_OFF = ("The text on this sheet is drawn as shapes, not real text, and text reading is turned off, "
                "so pipe sizes, tags and the scale could not be read.")
#: The page-reading process failed on this sheet (crash, time limit, memory; see app.sandbox).
WARN_READ_STOPPED = ("The text drawn on this sheet couldn’t be read ({reason}), so pipe sizes, tags and the scale "
                     "may be missing. Check them against the drawing.")
WARN_TRACE_STOPPED = ("This scanned sheet couldn’t be traced ({reason}). Take it off with the manual tools.")

# --------------------------------------------------------------------------- detection


def glyph_outlines(page: PageData) -> list[int]:
    """Indices of the fill-only paths of glyph size (no side above :data:`GLYPH_MAX_PT`)."""
    out = []
    for i, p in enumerate(page.paths):
        if p.style or not p.fill or p.fill == "#ffffff":
            continue
        x0, y0, x1, y1 = p.bbox
        if max(x1 - x0, y1 - y0) <= GLYPH_MAX_PT:
            out.append(i)
    return out


def glyph_outline_count(page: PageData) -> int:
    return len(glyph_outlines(page))


def needs_ocr(page: PageData) -> bool:
    """Whether most of the page's text is drawn as shapes (see module docstring)."""
    if page.is_raster:
        return False
    glyphs = glyph_outline_count(page)
    if glyphs < MIN_GLYPHS:
        return False
    chars = sum(len("".join(t.text.split())) for t in page.texts)
    return glyphs > GLYPHS_PER_TEXT_CHAR * chars


# ------------------------------------------------------------------------- page entry


def recover_drawn_text(
    pdf_path: str, page: PageData, *, enabled: bool = True, dpi: int = 300, workdir: Optional[str] = None,
    cache_dir: Optional[str] = None, image_regions: bool = False,
) -> Optional[int]:
    """Extraction hook: read the text of ``page`` in place if :func:`needs_ocr`.

    Returns the number of spans added, or ``None`` if the page was left alone. Never
    raises: with OCR turned off or failing, the page gets a warning instead.
    """
    if not needs_ocr(page):
        return None
    if not enabled:
        if WARN_OCR_OFF not in page.warnings:
            page.warnings.append(WARN_OCR_OFF)
        return None
    try:
        return recover_page_text(pdf_path, page, dpi, workdir, cache_dir, image_regions=image_regions)
    except Exception:  # noqa: BLE001 - a failed OCR must not fail the page
        log.warning("page %d: reading the drawn text failed", page.index, exc_info=True)
        if WARN_OCR_FAILED not in page.warnings:
            page.warnings.append(WARN_OCR_FAILED)
        return None


def recover_page_text(pdf_path: str, page: PageData, dpi: int = 300, workdir: Optional[str] = None,
                      cache_dir: Optional[str] = None, *, image_regions: bool = False) -> int:
    """Read the drawn text of ``page`` (page ``page.index`` of ``pdf_path``) and add it.

    New spans are appended to ``page.texts`` (ids continue after the existing ones; reads
    overlapping real text are dropped), the glyph outlines they replace leave the
    geometry (:func:`strip_text_outlines`) and :data:`WARN_OCR_USED` is added to
    ``page.warnings``. The render goes to a temporary folder in ``workdir`` (default: the
    system's) and is deleted. With ``cache_dir`` the reading is remembered there
    (:func:`read_page_image_cached`). Returns the number of spans added. Raises if
    rendering or the OCR engine fails (the caller decides how to degrade).
    """
    from . import pdf_extract  # the renderer; imported here so this module stays light

    with tempfile.TemporaryDirectory(prefix="ocr-", dir=workdir) as tmp:
        png = Path(tmp) / "page.png"
        used_dpi = pdf_extract.render_page(pdf_path, page.index, str(png), dpi)
        gray = cv2.imread(str(png), cv2.IMREAD_GRAYSCALE)
    if gray is None:
        raise ValueError(f"page {page.index}: the OCR render could not be read")
    glyphs = np.asarray([(*page.paths[i].bbox, len(page.paths[i].seg_ids)) for i in glyph_outlines(page)],
                        dtype=float).reshape(-1, 5)
    spans = read_page_image_cached(gray, used_dpi / 72.0, glyphs, cache_dir)
    spans = second_read_cached(gray, used_dpi / 72.0, glyphs, spans, cache_dir)
    if image_regions:
        spans = read_image_regions(pdf_path, page, spans, used_dpi, cache_dir)
    added = merge_spans(page, spans)
    strip_text_outlines(page)
    if WARN_OCR_USED not in page.warnings:
        page.warnings.append(WARN_OCR_USED)
    log.info("page %d: read %d text spans by OCR at %d dpi", page.index, added, used_dpi)
    return added


#: Raster images pasted on an outline page (a schedule exported as a picture) are read again
#: at their own resolution: at most :data:`IMAGE_OCR_MAX_DPI`, only when that is at least
#: :data:`IMAGE_OCR_MIN_GAIN` x the page render's, within :data:`IMAGE_OCR_MAX_PX` pixels per
#: page; regions smaller than :data:`IMAGE_MIN_SIDE_PT` on a side (logos) or covering most of
#: the page (a scan, traced by ``raster_extract``) are left to the page read.
IMAGE_OCR_MAX_DPI = 600
IMAGE_OCR_MIN_GAIN = 1.25
IMAGE_OCR_MAX_PX = 12_000_000
IMAGE_MIN_SIDE_PT = 72.0
IMAGE_MAX_PAGE_SHARE = 0.6


def _merge_boxes(boxes: list[BBox], gap: float = 1.0) -> list[BBox]:
    """Union of touching boxes (an image split into tiles is one region)."""
    out = [tuple(b) for b in boxes]
    merged = True
    while merged:
        merged = False
        for i in range(len(out)):
            for j in range(i + 1, len(out)):
                a, b = out[i], out[j]
                if a[0] - gap <= b[2] and b[0] - gap <= a[2] and a[1] - gap <= b[3] and b[1] - gap <= a[3]:
                    out[i] = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
                    del out[j]
                    merged = True
                    break
            if merged:
                break
    return out  # type: ignore[return-value]


def image_regions(pdf_path: str, page: PageData, render_dpi: float) -> list[tuple[BBox, float]]:
    """``[(display box, dpi)]``: the raster image regions of an outline page worth reading at
    their own resolution (see :data:`IMAGE_OCR_MAX_DPI`)."""
    from . import pdf_engine as eng
    from . import raster_extract

    with eng.PDF_LOCK, eng.PdfFile(pdf_path) as pdf:
        pg = pdf.load_page(page.index)
        try:
            m = pg.rotation_matrix
            boxes = [eng.transform_rect(b, m) for b in eng.image_boxes(pg) if b[2] - b[0] > 1 and b[3] - b[1] > 1]
        finally:
            pg.close()
    if not boxes:
        return []
    native = raster_extract.native_dpi(pdf_path, page.index) or 0.0
    dpi = min(float(IMAGE_OCR_MAX_DPI), native)
    if dpi < IMAGE_OCR_MIN_GAIN * render_dpi:
        return []
    page_area = max(page.width * page.height, 1.0)
    regions = [b for b in _merge_boxes(boxes)
               if min(b[2] - b[0], b[3] - b[1]) >= IMAGE_MIN_SIDE_PT and _area(b) <= IMAGE_MAX_PAGE_SHARE * page_area]
    if not regions:
        return []
    area_in2 = sum(_area(b) for b in regions) / 72.0 ** 2
    dpi = min(dpi, math.sqrt(IMAGE_OCR_MAX_PX / max(area_in2, 1e-9)))
    if dpi < IMAGE_OCR_MIN_GAIN * render_dpi:
        return []
    return [(b, dpi) for b in regions]


def read_image_regions(pdf_path: str, page: PageData, spans: Sequence[TextSpan], render_dpi: float,
                       cache_dir: Optional[str] = None) -> list[TextSpan]:
    """``spans`` with the reads inside raster image regions replaced by a read of each region
    rendered at the image's own resolution (:func:`image_regions`). Never raises."""
    try:
        regions = image_regions(pdf_path, page, render_dpi)
    except Exception:  # noqa: BLE001 - the page read stands
        log.debug("page %d: image regions unreadable", page.index, exc_info=True)
        return list(spans)
    if not regions:
        return list(spans)
    from . import pdf_engine as eng

    out = list(spans)
    for box, dpi in regions:
        try:
            with eng.PDF_LOCK, eng.PdfFile(pdf_path) as pdf:
                pg = pdf.load_page(page.index)
                try:
                    gray = pg.render(dpi, gray=True, clip=box)
                finally:
                    pg.close()
            local = read_page_image_cached(np.ascontiguousarray(gray), dpi / 72.0, None, cache_dir)
        except Exception:  # noqa: BLE001
            log.debug("page %d: reading an image region failed", page.index, exc_info=True)
            continue
        x0, y0 = math.floor(box[0] * dpi / 72.0) * 72.0 / dpi, math.floor(box[1] * dpi / 72.0) * 72.0 / dpi
        inside = lambda b: box[0] <= (b[0] + b[2]) / 2 <= box[2] and box[1] <= (b[1] + b[3]) / 2 <= box[3]  # noqa: E731
        moved = [TextSpan(id=0, text=t.text, bbox=(_r(t.bbox[0] + x0), _r(t.bbox[1] + y0), _r(t.bbox[2] + x0),
                                                     _r(t.bbox[3] + y0)), size=t.size, angle=t.angle, font=t.font)
                 for t in local]
        moved = [t for t in moved if inside(t.bbox)]
        if not moved:
            continue  # nothing read: keep the page read
        out = [t for t in out if not inside(t.bbox)] + moved
    return out


def merge_spans(page: PageData, spans: Sequence[TextSpan]) -> int:
    """Append ``spans`` to ``page.texts`` with fresh ids, skipping reads of existing text."""
    existing = [t.bbox for t in page.texts]
    tree = shapely.STRtree(shapely.box(*np.asarray(existing, dtype=float).T)) if existing else None
    next_id = max((t.id for t in page.texts), default=-1) + 1
    added = 0
    for s in spans:
        if tree is not None:
            hits = tree.query(shapely.box(*s.bbox), predicate="intersects")
            if any(_overlap_share(s.bbox, existing[int(h)]) >= DUPLICATE_OVERLAP for h in hits):
                continue
        page.texts.append(TextSpan(id=next_id, text=s.text, bbox=s.bbox, size=s.size, angle=s.angle, font=s.font))
        next_id += 1
        added += 1
    return added


# ------------------------------------------------------------------------ image -> spans


@dataclass
class _Read:
    text: str
    score: float
    bbox: BBox
    size: float
    angle: float
    cut: bool  # touched an inner strip edge: probably incomplete
    upright: bool  # read in the pass where the text is (nearly) horizontal
    lone: bool = False  # a single glyph read on its own (glyph pass)

    @property
    def priority(self) -> float:
        bonus = UPRIGHT_BONUS if self.upright else 0.0
        return self.score + bonus - (UPSIDE_DOWN_PENALTY if self.angle == 180.0 else 0.0)


def read_page_image(gray: np.ndarray, px_per_pt: float, glyphs: Optional[np.ndarray] = None) -> list[TextSpan]:
    """OCR a grayscale render of a page (display space, ``px_per_pt`` pixels per point).

    ``glyphs`` (optional, n x 5: bbox in pt and segment count) are the page's glyph
    outlines: lines of glyphs the detector found no text on (labels inlaid in dashed
    lines, where the dashes hide the text from it) are cut out and recognized directly,
    and so are lone letter-sized glyphs (``-T-`` on a trap primer line).
    Returns spans in display-space points (ids 0..n-1, reading order).
    """
    if gray.ndim != 2:
        raise ValueError("expected a grayscale image")
    h = gray.shape[0]
    reads: list[_Read] = []
    with _ENGINE_LOCK:
        engine = _engine()
        reads += _read_frame(engine, gray, px_per_pt, lambda p: p)
        rotated = np.ascontiguousarray(np.rot90(gray, k=-1))  # clockwise: bottom-to-top text upright
        # rotated[i, j] == gray[h - 1 - j, i]  ->  page (x, y) = (i, h - j) for a frame point (j, i)
        reads += _read_frame(engine, rotated, px_per_pt, lambda p: np.stack([p[..., 1], h - p[..., 0]], axis=-1))
        kept = _suppress_duplicates(reads)
        if glyphs is not None and len(glyphs):
            missed = glyphs[~_covered(glyphs[:, :4], [r.bbox for r in kept])]
            cap = float(np.median([r.size for r in kept])) * CAP_HEIGHT_EM if kept else 0.0
            extra = _read_glyph_lines(engine, gray, px_per_pt, missed, cap)
            kept = _suppress_duplicates(kept + [r for r in extra if not r.lone])
            kept += _absorb_lone_glyphs(kept, [r for r in extra if r.lone])
    kept.sort(key=lambda r: (round(r.bbox[1], 1), r.bbox[0]))
    return [TextSpan(id=i, text=r.text, bbox=r.bbox, size=r.size, angle=r.angle, font=FONT)
            for i, r in enumerate(kept)]


def _strips(width: int, height: int) -> Iterator[tuple[int, int, int, int]]:
    """Full-width strips (split when very wide) covering a ``width`` x ``height`` image."""
    for y0, y1 in _cover(height, STRIP_PX, STRIP_OVERLAP_PX):
        for x0, x1 in _cover(width, MAX_STRIP_LEN_PX, SEGMENT_OVERLAP_PX):
            yield x0, y0, x1, y1


def _cover(length: int, size: int, overlap: int) -> list[tuple[int, int]]:
    """Evenly spaced windows of at most ``size`` covering ``0..length`` with >= ``overlap``."""
    if length <= size:
        return [(0, length)]
    n = math.ceil((length - overlap) / (size - overlap))
    step = (length - size) / (n - 1)
    return [(round(k * step), round(k * step) + size) for k in range(n)]


def _read_frame(engine: Any, frame: np.ndarray, px_per_pt: float, to_page: Any) -> list[_Read]:
    """OCR one orientation of the page; ``to_page`` maps frame px to page px."""
    fh, fw = frame.shape
    upright_axis = to_page(np.array([[0.0, 0.0], [1.0, 0.0]]))
    upright_dir = upright_axis[1] - upright_axis[0]  # page direction of the frame's +x
    out: list[_Read] = []
    for x0, y0, x1, y1 in _strips(fw, fh):
        tile = frame[y0:y1, x0:x1]
        if not (tile < INK_LEVEL).any():
            continue
        inner = (x0 > 0, y0 > 0, x1 < fw, y1 < fh)  # left, top, right, bottom edges inside the page
        for box, raw, score, flipped in _ocr_tile(engine, tile):
            read = _make_read(tile, box, raw, score, flipped, (x0, y0), inner, px_per_pt, to_page, upright_dir)
            if read is not None:
                out.append(read)
    return out


def _make_read(
    tile: np.ndarray,
    box: np.ndarray,
    raw: str,
    score: float,
    flipped: bool,
    origin: tuple[int, int],
    inner: tuple[bool, bool, bool, bool],
    px_per_pt: float,
    to_page: Any,
    upright_dir: np.ndarray,
) -> Optional[_Read]:
    text = clean_text(raw)
    if not text or score < (MIN_SCORE_SINGLE if len(text) == 1 else MIN_SCORE):
        return None
    ink = _ink_frame(tile, box)
    if ink is None:
        return None
    start, end, top, bottom = (to_page(p + np.asarray(origin, dtype=float)) / px_per_pt for p in ink)
    direction = end - start
    length = float(np.hypot(*direction))
    cap = float(np.hypot(*(bottom - top)))
    if length <= 0 or cap <= 0:
        return None
    u = direction / length
    if flipped:
        u = -u
    center = (start + end) / 2.0
    if len(text) == 1:  # one character has no reading direction: take it as upright
        if abs(u[1]) > abs(u[0]):
            length, cap = cap, length
        u = np.array([1.0, 0.0])
    size = cap / CAP_HEIGHT_EM
    angle = _snap_angle(math.degrees(math.atan2(-u[1], u[0])))
    if angle == 180.0 and score < UPSIDE_DOWN_MIN_SCORE:
        return None  # drawings are not lettered upside down: a symbol read as text
    a = math.radians(angle)
    u = np.array([math.cos(a), -math.sin(a)])
    n = np.array([-u[1], u[0]])
    half_len = length / 2.0 + SIDE_BEARING_EM * size
    half_h = BOX_HEIGHT_EM * size / 2.0
    corners = [center + su * half_len * u + sn * half_h * n for su in (-1, 1) for sn in (-1, 1)]
    xs, ys = [c[0] for c in corners], [c[1] for c in corners]
    bbox = (_r(min(xs)), _r(min(ys)), _r(max(xs)), _r(max(ys)))
    left, top_edge, right, bottom_edge = inner
    th, tw = tile.shape
    cut = bool(
        (left and box[:, 0].min() <= EDGE_PX)
        or (top_edge and box[:, 1].min() <= EDGE_PX)
        or (right and box[:, 0].max() >= tw - EDGE_PX)
        or (bottom_edge and box[:, 1].max() >= th - EDGE_PX)
    )
    upright = abs(float(np.dot(u, upright_dir))) > 0.9  # read along the frame's x axis
    return _Read(text, score, bbox, round(size, 3), angle, cut, upright)


def _ink_frame(tile: np.ndarray, box: np.ndarray) -> Optional[tuple[np.ndarray, ...]]:
    """Ink of the glyphs inside a detected box, as four tile points.

    Returns (start, end, top, bottom): the ends of the text along its reading axis
    (crop orientation, before any 180° flip) at mid-height, and the cap-height extremes
    across it at mid-length. The cap height comes from the ink blobs lying wholly inside
    the box (the glyphs; ovals, pipe and leader lines run out of it); the ends from the
    columns where that ink is glyph-thick, so a line running into the label or a dash
    does not count.
    """
    p = box.astype(np.float32)
    # Same crop geometry as rapidocr's get_rotate_crop_image (the reading direction depends on it).
    w = int(max(np.linalg.norm(p[0] - p[1]), np.linalg.norm(p[2] - p[3])))
    h = int(max(np.linalg.norm(p[0] - p[3]), np.linalg.norm(p[1] - p[2])))
    if w < 2 or h < 2:
        return None
    std = np.array([[0, 0], [w, 0], [w, h], [0, h]], dtype=np.float32)
    m = cv2.getPerspectiveTransform(p, std)
    crop = cv2.warpPerspective(tile, m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    ink = crop < INK_LEVEL
    tall = h / w >= 1.5  # rapidocr reads such crops turned 90° ccw: the text runs along the crop's y
    if tall:
        ink = np.ascontiguousarray(ink.T)  # rows: across the text, columns: along it
    extent = _glyph_extent(ink)
    if extent is None:
        return None
    a0, a1, c0, c1 = extent
    am, cm = (a0 + a1) / 2.0, (c0 + c1) / 2.0
    local = np.array([[a0, cm], [a1, cm], [am, c0], [am, c1]], dtype=np.float32)  # (along, across)
    xy = np.ascontiguousarray(local[:, ::-1]) if tall else local  # crop (x, y); tall: along = y
    pts = cv2.perspectiveTransform(xy.reshape(-1, 1, 2), np.linalg.inv(m)).reshape(-1, 2)
    return pts[0].astype(float), pts[1].astype(float), pts[2].astype(float), pts[3].astype(float)


def _glyph_extent(ink: np.ndarray) -> Optional[tuple[float, float, float, float]]:
    """(a0, a1, c0, c1): the text's extent along (columns) and its cap height across (rows)
    in an ink mask whose rows run across the text.

    Glyphs are the ink blobs lying wholly inside the mask; the cap height is their median
    top and bottom (quotes, dashes and dots aside). Along the text the extent covers those
    glyphs except dashes, plus the glyph-thick columns of blobs that run out of the mask
    but are no taller than the text (a glyph joined to a leader line).
    """
    n, labels, stats, _ = cv2.connectedComponentsWithStats(ink.astype(np.uint8), connectivity=8)
    if n <= 1:
        return None
    x, y, w, h = (stats[1:, k].astype(float) for k in range(4))
    rows, cols = ink.shape
    inner = (x > 0) & (y > 0) & (x + w < cols) & (y + h < rows)
    if not inner.any():
        return _column_extent(ink)  # every blob touches the edge: text cut tight by the box
    tall = inner & (h >= 0.5 * h[inner].max())  # glyphs, not quotes, dashes or dots
    c0, c1 = float(np.median(y[tall])), float(np.median(y[tall] + h[tall]))
    band = c1 - c0
    dash = (h <= 0.3 * band) & (w >= 2.0 * h)
    body = inner & ~dash
    a0, a1 = float(x[body].min()), float((x + w)[body].max())
    joined = np.flatnonzero(~inner & (h <= 1.5 * band))
    if joined.size:
        mask = np.isin(labels, joined + 1)[int(c0):int(math.ceil(c1))]
        present = np.flatnonzero(mask.any(axis=0))
        if present.size:
            sub = mask[:, present]
            thick = sub.shape[0] - sub[::-1].argmax(axis=0) - sub.argmax(axis=0) >= GLYPH_COLUMN_SHARE * band
            if thick.any():
                a0, a1 = min(a0, float(present[thick].min())), max(a1, float(present[thick].max() + 1))
    return a0, a1, c0, c1


def _column_extent(ink: np.ndarray) -> Optional[tuple[float, float, float, float]]:
    present = np.flatnonzero(ink.any(axis=0))
    sub = ink[:, present]
    first = sub.argmax(axis=0)
    last = sub.shape[0] - 1 - sub[::-1].argmax(axis=0)
    extent = last - first + 1
    glyph = extent >= GLYPH_COLUMN_SHARE * float(np.percentile(extent, 90))
    cols = present[glyph]
    return (float(cols.min()), float(cols.max() + 1), float(np.median(first[glyph])),
            float(np.median(last[glyph]) + 1))


def _snap_angle(angle: float) -> float:
    a = ((angle + 180.0) % 360.0) - 180.0
    q = round(a / 90.0) * 90.0
    if abs(a - q) <= ANGLE_SNAP_DEG:
        a = q
    a = ((a + 180.0) % 360.0) - 180.0
    return 180.0 if a == -180.0 else round(a + 0.0, 1)


def _r(v: float) -> float:
    return round(float(v), 3)


def _area(b: BBox) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _overlap_share(a: BBox, b: BBox) -> float:
    """Intersection area over the smaller box's area."""
    ix = min(a[2], b[2]) - max(a[0], b[0])
    iy = min(a[3], b[3]) - max(a[1], b[1])
    if ix <= 0 or iy <= 0:
        return 0.0
    small = min(_area(a), _area(b))
    return ix * iy / small if small > 0 else 0.0


def _suppress_duplicates(reads: list[_Read]) -> list[_Read]:
    """Keep the best read of every piece of text (complete > upright > confident)."""
    if not reads:
        return []
    order = sorted(range(len(reads)), key=lambda i: (reads[i].cut, -reads[i].priority, -len(reads[i].text), i))
    boxes = shapely.box(*np.asarray([r.bbox for r in reads], dtype=float).T)
    tree = shapely.STRtree(boxes)
    taken = np.zeros(len(reads), dtype=bool)
    kept: list[_Read] = []
    for i in order:
        hits = tree.query(boxes[i], predicate="intersects")
        if any(taken[j] and _overlap_share(reads[i].bbox, reads[j].bbox) >= DUPLICATE_OVERLAP for j in hits):
            continue
        taken[i] = True
        kept.append(reads[i])
    return kept


# ------------------------------------------------------------------ glyph-guided reads

#: Glyphs on one text line: centers within this share of the line height across it, and
#: gaps along it up to :data:`GLYPH_GAP_EM` line heights (a word space is ~0.4).
GLYPH_ALIGN_SHARE = 0.5
GLYPH_GAP_EM = 0.6
#: Margin around a glyph line when it is cut out, in line heights.
GLYPH_MARGIN_EM = 0.3
#: A lone glyph is read when its outline has at least this many segments (a filled
#: triangle or bar has 3-4) and kept as a letter or digit (not O / 0, which round dots
#: read as) recognized with at least this confidence.
SINGLE_GLYPH_MIN_SEGMENTS = 6
SINGLE_GLYPH_MIN_SCORE = 0.9
#: Widest lone glyph read, in cap heights: W and M are wider than they are tall (Arial W is
#: 0.94 em wide on 0.72 em caps, 1.3 cap heights) - a lone 'W' heads a waste column.
SINGLE_GLYPH_MAX_WIDTH = 1.5
_SINGLE_GLYPH_RE = re.compile(r"[A-NP-Z1-9]")


def _covered(boxes: np.ndarray, spans: Sequence[BBox]) -> np.ndarray:
    """Which ``boxes`` have their center inside one of ``spans``."""
    covered = np.zeros(len(boxes), dtype=bool)
    if not len(boxes) or not spans:
        return covered
    tree = shapely.STRtree(shapely.box(*np.asarray(spans, dtype=float).T))
    centers = shapely.points((boxes[:, 0] + boxes[:, 2]) / 2.0, (boxes[:, 1] + boxes[:, 3]) / 2.0)
    hit, _ = tree.query(centers, predicate="within")
    covered[hit] = True
    return covered


def glyph_lines(boxes: np.ndarray, max_ratio: Optional[float] = None) -> list[tuple[np.ndarray, bool]]:
    """Group glyph boxes (n x 4, pt) into text lines: ``[(indices, vertical)]``.

    Two glyphs are on one horizontal line when their vertical centers are within
    :data:`GLYPH_ALIGN_SHARE` of the taller one's height and the horizontal gap is at
    most :data:`GLYPH_GAP_EM` of it (vertical lines: the same with x and y swapped). A
    glyph linked both ways goes with the longer line. Lines need two glyphs or more.
    With ``max_ratio``, two glyphs whose sizes (longer box side) differ by more than that
    factor are not linked (a symbol next to a label is not one of its letters).
    """
    n = len(boxes)
    if n < 2:
        return []
    w, h = boxes[:, 2] - boxes[:, 0], boxes[:, 3] - boxes[:, 1]
    cx, cy = (boxes[:, 0] + boxes[:, 2]) / 2.0, (boxes[:, 1] + boxes[:, 3]) / 2.0
    pad = GLYPH_GAP_EM * np.maximum(w, h)
    tree = shapely.STRtree(shapely.box(boxes[:, 0], boxes[:, 1], boxes[:, 2], boxes[:, 3]))
    i, j = tree.query(shapely.box(boxes[:, 0] - pad, boxes[:, 1] - pad, boxes[:, 2] + pad, boxes[:, 3] + pad),
                      predicate="intersects")
    keep = i < j
    i, j = i[keep], j[keep]
    if not len(i):
        return []
    hh, ww = np.maximum(h[i], h[j]), np.maximum(w[i], w[j])
    gap_x = np.maximum(boxes[j, 0] - boxes[i, 2], boxes[i, 0] - boxes[j, 2])
    gap_y = np.maximum(boxes[j, 1] - boxes[i, 3], boxes[i, 1] - boxes[j, 3])
    horiz = (np.abs(cy[i] - cy[j]) <= GLYPH_ALIGN_SHARE * hh) & (gap_x <= GLYPH_GAP_EM * hh)
    vert = (np.abs(cx[i] - cx[j]) <= GLYPH_ALIGN_SHARE * ww) & (gap_y <= GLYPH_GAP_EM * ww)
    if max_ratio is not None:
        size = np.maximum(w, h)
        similar = np.maximum(size[i], size[j]) <= max_ratio * np.maximum(np.minimum(size[i], size[j]), 1e-9)
        horiz &= similar
        vert &= similar
    comp_h = _components(n, i[horiz], j[horiz])
    comp_v = _components(n, i[vert], j[vert])
    size_h = np.bincount(comp_h, minlength=n)[comp_h]
    size_v = np.bincount(comp_v, minlength=n)[comp_v]
    is_v = size_v > size_h
    keep_h = horiz & ~is_v[i] & ~is_v[j]
    keep_v = vert & is_v[i] & is_v[j]
    comp = _components(n, np.concatenate([i[keep_h], i[keep_v]]), np.concatenate([j[keep_h], j[keep_v]]))
    out = []
    for c in np.unique(comp):
        idx = np.flatnonzero(comp == c)
        if len(idx) >= 2:
            out.append((idx, bool(is_v[idx[0]])))
    return out


def _components(n: int, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    graph = coo_matrix((np.ones(len(a)), (a, b)), shape=(n, n))
    return connected_components(graph, directed=False)[1]


def _read_glyph_lines(engine: Any, gray: np.ndarray, px_per_pt: float, glyphs: np.ndarray,
                      cap: float = 0.0) -> list[_Read]:
    """Recognize lines of glyphs directly (no detection): see :func:`read_page_image`.

    ``cap`` is the page's typical cap height (pt): lone glyphs of that height with a
    letter-like outline (:data:`SINGLE_GLYPH_MIN_SEGMENTS`) are read too, and kept only as
    a confident letter or digit (arrowheads and dots are not text).
    """
    from rapidocr.utils.process_img import get_rotate_crop_image

    ph, pw = gray.shape
    lines = [(idx, vertical, False) for idx, vertical in glyph_lines(glyphs[:, :4])]
    if cap > 0 and glyphs.shape[1] >= 5:
        grouped = np.zeros(len(glyphs), dtype=bool)
        for idx, _v, _s in lines:
            grouped[idx] = True
        gw, gh = glyphs[:, 2] - glyphs[:, 0], glyphs[:, 3] - glyphs[:, 1]
        lone = (~grouped & (glyphs[:, 4] >= SINGLE_GLYPH_MIN_SEGMENTS) & (np.abs(gh / cap - 1.0) <= 0.3)
                & (gw <= SINGLE_GLYPH_MAX_WIDTH * cap))
        lines += [(np.array([i]), False, True) for i in np.flatnonzero(lone)]
    jobs = []
    for idx, vertical, single in lines:
        x0, y0 = glyphs[idx, 0].min(), glyphs[idx, 1].min()
        x1, y1 = glyphs[idx, 2].max(), glyphs[idx, 3].max()
        m = GLYPH_MARGIN_EM * ((x1 - x0) if vertical else (y1 - y0))
        x0, y0, x1, y1 = (np.array([x0 - m, y0 - m, x1 + m, y1 + m]) * px_per_pt).tolist()
        wx0, wy0 = max(0, int(x0) - 2), max(0, int(y0) - 2)
        wx1, wy1 = min(pw, int(math.ceil(x1)) + 2), min(ph, int(math.ceil(y1)) + 2)
        if wx1 - wx0 < 4 or wy1 - wy0 < 4:
            continue
        window = gray[wy0:wy1, wx0:wx1]
        bx0, by0, bx1, by1 = x0 - wx0, y0 - wy0, x1 - wx0, y1 - wy0
        # corners in reading order (top-left, top-right, bottom-right, bottom-left of the
        # upright text); vertical lines are taken as reading bottom-to-top
        corners = ([[bx0, by1], [bx0, by0], [bx1, by0], [bx1, by1]] if vertical
                   else [[bx0, by0], [bx1, by0], [bx1, by1], [bx0, by1]])
        box = np.array(corners, dtype=np.float32)
        crop = get_rotate_crop_image(cv2.cvtColor(window, cv2.COLOR_GRAY2BGR), box.copy())
        jobs.append((window, box, (wx0, wy0), crop, single))
    if not jobs:
        return []
    out = []
    for (window, box, origin, _crop, single), (raw, score, flipped) in zip(
            jobs, _recognize(engine, [j[3] for j in jobs])):
        read = _make_read(window, box, raw, score, flipped, origin, (False,) * 4, px_per_pt,
                          lambda p: p, np.array([1.0, 0.0]))
        if read is None or (single and not (_SINGLE_GLYPH_RE.fullmatch(read.text)
                                            and score >= SINGLE_GLYPH_MIN_SCORE)):
            continue
        read.lone = single
        out.append(read)
    return out


def _absorb_lone_glyphs(reads: list[_Read], lone: list[_Read]) -> list[_Read]:
    """Lone glyph reads that stand on their own; the others are dropped.

    A lone glyph right before or after a horizontal read on the same baseline is a
    character the detector's box left out: when it is that read's first / last
    character the read's box is extended over it, otherwise it is dropped (it is part of
    that text either way).
    """
    out = []
    for g in lone:
        gx0, gy0, gx1, gy1 = g.bbox
        absorbed = False
        for r in reads:
            if r.angle != 0.0 or r.lone:
                continue
            x0, y0, x1, y1 = r.bbox
            overlap = min(y1, gy1) - max(y0, gy0)
            reach = GLYPH_GAP_EM * r.size
            if overlap < 0.5 * min(y1 - y0, gy1 - gy0):
                continue
            if -reach <= x0 - gx1 <= reach:  # glyph just left of the read
                if r.text.startswith(g.text):
                    r.bbox = (min(x0, gx0), y0, x1, y1)
                absorbed = True
            elif -reach <= gx0 - x1 <= reach:  # just right of it
                if r.text.endswith(g.text):
                    r.bbox = (x0, y0, max(x1, gx1), y1)
                absorbed = True
            if absorbed:
                break
        if not absorbed:
            out.append(g)
    return out


# ------------------------------------------------------------------ glyph accounting

#: Second read (:func:`second_read`): glyph outlines continuing a read's line within this
#: many font sizes of its ends are part of it when they are no larger than
#: :data:`SECOND_GLYPH_MAX_CAP` cap heights; the read is then recognized again over all of
#: its outlines at each of :data:`SECOND_SCALES`.
SECOND_REACH_EM = 1.0
SECOND_GLYPH_MAX_CAP = 1.4
SECOND_SCALES = (1.0, 1.5, 2.0)
SECOND_MIN_SCORE = 0.75
SECOND_SINGLE_MIN_SCORE = 0.9  # a one-character read grown into a word
SECOND_MAX_ADDED = 6
SECOND_MAX_MISSED = 2  # outlines a read may have skipped inside its own box
#: An inch mark between a whole number and its system ('2"V' read '2V'): an outline no
#: larger than this share of the cap height, in the upper half of the line.
INCH_MARK_MAX_CAP = 0.6
_NO_MARK_WHOLE_RE = re.compile(r"^(?P<pre>\((?:E|EX|N)\))?(?P<num>\d{1,2})(?P<sys>[A-Z]{1,4})$")
_QUOTE_CHARS = "\"'"


def _letters(text: str) -> str:
    """The characters a read commits to (no spaces, no quote marks)."""
    return "".join(ch for ch in text if not ch.isspace() and ch not in _QUOTE_CHARS)


def _n_chars(text: str) -> int:
    return sum(1 for ch in text if not ch.isspace())


#: Characters usually drawn with more than one outline (an inch mark may be two ticks).
_MULTI_OUTLINE = {'"': 2, ":": 2, ";": 2, "=": 2, "%": 3, "i": 2, "j": 2, "!": 2, "?": 2, "Ø": 2}


def _outlines_expected(text: str) -> int:
    """The most outlines ``text`` explains: its characters, several for ':', '%', '"' ..."""
    return sum(_MULTI_OUTLINE.get(ch, 1) for ch in text if not ch.isspace())


def _subsequence(a: str, b: str) -> bool:
    it = iter(b)
    return all(ch in it for ch in a)


#: Characters a second read may add (OCR noise such as '$' or '|' never comes in this way).
_SECOND_ADDABLE = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 \"'-/.(),:#&@")


def _keeps_numbers(old: str, new: str) -> bool:
    """``old``'s characters appear in ``new`` in order, nothing is inserted inside a number
    of ``old`` ('1356' never becomes "135'-6\""), and only plain characters are added."""
    a, b = _letters(old), _letters(new)
    pos, j = [], 0
    for ch in a:
        while j < len(b) and b[j] != ch:
            j += 1
        if j == len(b):
            return False
        pos.append(j)
        j += 1
    for k in range(len(a) - 1):
        if a[k].isdigit() and a[k + 1].isdigit() and pos[k + 1] != pos[k] + 1:
            return False
    if any(ch not in _SECOND_ADDABLE for ch in new if ch not in old):
        return False
    return new.count("(") - new.count(")") == old.count("(") - old.count(")") or new.count("(") == new.count(")")


def _axis(angle: float) -> Optional[str]:
    if angle in (0.0, 180.0):
        return "h"
    if angle in (90.0, -90.0):
        return "v"
    return None


def _owners(glyphs: np.ndarray, spans: Sequence[TextSpan]) -> np.ndarray:
    """For every glyph outline, the index of the (smallest) span whose box, grown like
    :func:`strip_text_outlines` grows it, holds the outline's center; -1 for none."""
    owner = np.full(len(glyphs), -1, dtype=np.int64)
    if not len(glyphs) or not spans:
        return owner
    boxes = [_grow(s.bbox, STRIP_MARGIN_EM * s.size) for s in spans]
    tree = shapely.STRtree(shapely.box(*np.asarray(boxes, dtype=float).T))
    centers = shapely.points((glyphs[:, 0] + glyphs[:, 2]) / 2.0, (glyphs[:, 1] + glyphs[:, 3]) / 2.0)
    gi, si = tree.query(centers, predicate="within")
    area = np.array([_area(b) for b in boxes])
    best = np.full(len(glyphs), np.inf)
    for g, s in zip(gi.tolist(), si.tolist()):
        if area[s] < best[g]:
            best[g], owner[g] = area[s], s
    return owner


def _continuation(glyphs: np.ndarray, free: np.ndarray, extent: tuple[float, float], band: tuple[float, float],
                  axis: str, size: float, cap: float) -> list[int]:
    """Uncovered glyph outlines continuing a line (along ``axis``) beyond ``extent``."""
    a0, a1 = (0, 2) if axis == "h" else (1, 3)
    c0, c1 = (1, 3) if axis == "h" else (0, 2)
    lo, hi = extent
    mid, half = (band[0] + band[1]) / 2.0, max((band[1] - band[0]) / 2.0, 0.5 * cap)
    added: list[int] = []
    grew = True
    while grew and len(added) < SECOND_MAX_ADDED:
        grew = False
        for g in np.flatnonzero(free):
            if g in added:
                continue
            gx0, gx1 = glyphs[g, a0], glyphs[g, a1]
            gc = (glyphs[g, c0] + glyphs[g, c1]) / 2.0
            big = max(glyphs[g, 2] - glyphs[g, 0], glyphs[g, 3] - glyphs[g, 1])
            if big > SECOND_GLYPH_MAX_CAP * cap or abs(gc - mid) > half:
                continue
            if -SECOND_REACH_EM * size <= lo - gx1 <= SECOND_REACH_EM * size or \
                    -SECOND_REACH_EM * size <= gx0 - hi <= SECOND_REACH_EM * size:
                added.append(int(g))
                lo, hi = min(lo, gx0), max(hi, gx1)
                grew = True
    return added


def _crop(gray: np.ndarray, px_per_pt: float, box: BBox, margin: float, turn: int, scale: float) -> Optional[np.ndarray]:
    """A BGR crop of ``box`` (pt) turned upright (``turn`` quarter turns, np.rot90 sense)."""
    ph, pw = gray.shape
    x0, y0 = max(0, int((box[0] - margin) * px_per_pt)), max(0, int((box[1] - margin) * px_per_pt))
    x1, y1 = min(pw, int(math.ceil((box[2] + margin) * px_per_pt))), min(ph, int(math.ceil((box[3] + margin) * px_per_pt)))
    if x1 - x0 < 4 or y1 - y0 < 4:
        return None
    img = np.ascontiguousarray(np.rot90(gray[y0:y1, x0:x1], k=turn))
    if scale != 1.0:
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)


#: Two reads on one line are one word cut in two by the detector when their outlines are
#: closer than this many font sizes (a word space is ~0.28; letters ~0.05-0.1 apart).
SAME_WORD_GAP_EM = 0.2


def _same_word_reads(spans: Sequence[TextSpan], owner: np.ndarray, glyphs: np.ndarray, si: int, axis: str) -> list[int]:
    """Other reads continuing read ``si``'s line with no word space between their outlines
    (')3/4"CD' and the '(E)' read separately before it)."""
    s = spans[si]
    mine = glyphs[owner == si]
    if not len(mine):
        return []
    a0, a1 = (0, 2) if axis == "h" else (1, 3)
    c0, c1 = (1, 3) if axis == "h" else (0, 2)
    lo, hi = mine[:, a0].min(), mine[:, a1].max()
    b0, b1 = mine[:, c0].min(), mine[:, c1].max()
    out = []
    for oi, o in enumerate(spans):
        if oi == si or o.font != FONT or o.angle != s.angle or abs(o.size - s.size) > 0.25 * s.size:
            continue
        theirs = glyphs[owner == oi]
        if not len(theirs):
            continue
        across = min(b1, theirs[:, c1].max()) - max(b0, theirs[:, c0].min())
        if across < 0.5 * min(b1 - b0, theirs[:, c1].max() - theirs[:, c0].min()):
            continue
        gap = max(theirs[:, a0].min() - hi, lo - theirs[:, a1].max())
        if gap <= SAME_WORD_GAP_EM * s.size:
            out.append(oi)
    return out


def _reading_order(spans: Sequence[TextSpan], idx: list[int], glyphs: np.ndarray, owner: np.ndarray,
                   angle: float) -> list[str]:
    """The texts of reads ``idx`` in reading order along their line."""
    def key(i: int) -> float:
        g = glyphs[owner == i]
        if angle in (0.0, 180.0):
            v = float(g[:, 0].min())
            return v if angle == 0.0 else -v
        v = float(g[:, 3].max())
        return -v if angle == 90.0 else float(g[:, 1].min())
    return [spans[i].text for i in sorted(idx, key=key)]


def _keeps_parts(parts: list[str], new: str) -> bool:
    """:func:`_keeps_numbers` for reads merged into one: their texts in order, where two
    neighbours may have read the same character at their seam (')3/4"CD' after '(E)')."""
    joined = parts[0]
    for p in parts[1:]:
        options = [joined + p, joined[:-1] + p, joined + p[1:]]
        hit = next((o for o in options if _keeps_numbers(o, new)), None)
        if hit is None:
            return False
        joined = hit
    return True


def _inch_mark_evidence(text: str, angle: float, inside: np.ndarray, cap: float) -> Optional[str]:
    """'2V' -> '2"V' when the read's outlines show the mark: one or two outlines more than the
    read has characters, right after the number, each small and in the upper half of the line."""
    m = _NO_MARK_WHOLE_RE.match(text)
    axis = _axis(angle)
    extra = len(inside) - _n_chars(text)
    if m is None or axis is None or extra not in (1, 2):
        return None
    if axis == "h":
        order = np.argsort((inside[:, 0] + inside[:, 2]) * (1 if angle == 0.0 else -1))
    else:  # 90: reads bottom to top
        order = np.argsort((inside[:, 1] + inside[:, 3]) * (-1 if angle == 90.0 else 1))
    k = len(m.group("pre") or "") + len(m.group("num"))
    lx0, ly0, lx1, ly1 = inside[:, 0].min(), inside[:, 1].min(), inside[:, 2].max(), inside[:, 3].max()
    across = (ly1 - ly0) if axis == "h" else (lx1 - lx0)
    for g in inside[order[k:k + extra]]:
        if max(g[2] - g[0], g[3] - g[1]) > INCH_MARK_MAX_CAP * cap:
            return None
        cx, cy = (g[0] + g[2]) / 2.0, (g[1] + g[3]) / 2.0
        # distance of its center from the top of the letters ('up' is -y at 0, -x at 90 ...)
        depth = {0.0: cy - ly0, 180.0: ly1 - cy, 90.0: cx - lx0, -90.0: lx1 - cx}[angle]
        if depth > 0.5 * across:
            return None
    return f'{m.group("pre") or ""}{m.group("num")}"{m.group("sys")}'


def second_read(gray: np.ndarray, px_per_pt: float, glyphs: Optional[np.ndarray],
                spans: Sequence[TextSpan]) -> list[TextSpan]:
    """Glyph accounting on the page's reads (vector pages with text drawn as outlines).

    A read is looked at again when glyph outlines nobody read continue its line within
    :data:`SECOND_REACH_EM` font sizes (a leading '1' of '1 1/2"CW' the pipe line runs into,
    the '1"I' of a vertical '1"ID' read as 'D') or when it covers more outlines than it has
    characters ('2V' over the outlines of '2"V'). It is re-cropped along its axis over all
    of those outlines and recognized at 1x, 1.5x and 2x; a candidate replaces it only when
    it passes :func:`clean_text` and the score bar, keeps the old characters in order (no
    digit already read is changed), explains strictly more outlines and has no more
    characters than outlines. Otherwise, an inch mark the outlines show between a whole
    number and its system is restored ('2V' -> '2"V'); nothing else changes.
    Returns the spans (new list; ids kept)."""
    out = list(spans)
    if glyphs is None or not len(glyphs) or not out:
        return out
    # text drawn twice (a bold or shadowed copy) is one set of outlines
    _u, first = np.unique(np.round(glyphs[:, :4] / 0.05), axis=0, return_index=True)
    glyphs = glyphs[np.sort(first)]
    owner = _owners(glyphs, out)
    jobs: list[tuple[int, list[tuple[float, BBox, int, float]], np.ndarray, list[int]]] = []
    old_texts: dict[tuple[int, str], list[str]] = {}  # reads merged into one: their texts in reading order
    job_axis: list[str] = []
    for si, s in enumerate(out):
        axis = _axis(s.angle)
        if s.font != FONT or axis is None or not any(ch.isalnum() for ch in s.text) or s.size <= 0:
            continue
        cap = s.size * CAP_HEIGHT_EM
        inside = np.flatnonzero(owner == si)
        axes: tuple[str, ...] = (axis,)
        if _n_chars(s.text) == 1 and len(inside) == 1:
            # a lone character has no reading direction of its own: its outline tells
            # (capitals are taller than wide; a wider one lies on its side)
            gw = glyphs[inside[0], 2] - glyphs[inside[0], 0]
            gh = glyphs[inside[0], 3] - glyphs[inside[0], 1]
            axes = ("v",) if gw > 1.05 * gh else ("h",) if gh > 1.05 * gw else ("h", "v")
        elif _n_chars(s.text) == 1:
            axes = ("h", "v")
        for ax in axes:
            a0, a1 = (0, 2) if ax == "h" else (1, 3)
            c0, c1 = (1, 3) if ax == "h" else (0, 2)
            own = glyphs[inside] if len(inside) else None
            extent = ((min(s.bbox[a0], own[:, a0].min()), max(s.bbox[a1], own[:, a1].max())) if own is not None
                      else (s.bbox[a0], s.bbox[a1]))
            band = ((own[:, c0].min(), own[:, c1].max()) if own is not None else (s.bbox[c0], s.bbox[c1]))
            added = _continuation(glyphs, owner < 0, extent, band, ax, s.size, cap)
            mates = _same_word_reads(out, owner, glyphs, si, ax) if len(axes) == 1 else []
            missing = len(inside) - _outlines_expected(s.text)
            if not added and not mates and not 0 < missing <= SECOND_MAX_MISSED:
                continue  # all explained, or a box over other text (not a few lost characters)
            group = np.r_[inside, np.asarray(added, dtype=np.int64)].astype(np.int64)
            if mates:
                group = np.r_[group, np.flatnonzero(np.isin(owner, mates))].astype(np.int64)
                old_texts[(si, ax)] = _reading_order(out, [si, *mates], glyphs, owner, s.angle)
            gb = glyphs[group]
            box = (float(gb[:, 0].min()), float(gb[:, 1].min()), float(gb[:, 2].max()), float(gb[:, 3].max()))
            if ax == "h":
                turns = [(0, 0.0)] if s.angle != 180.0 else [(2, 180.0)]
            elif _n_chars(s.text) == 1:
                turns = [(-1, 90.0), (1, -90.0)]
            else:
                turns = [(-1, 90.0)] if s.angle == 90.0 else [(1, -90.0)]
            jobs.append((si, [(sc, box, t, ang) for t, ang in turns for sc in SECOND_SCALES], group, added))
            job_axis.append(ax)
    if not jobs:
        return out
    best: dict[int, tuple[tuple[int, float], str, float]] = {}
    for scale in SECOND_SCALES:  # larger renders only for the reads not yet explained
        crops, index = [], []
        for j, (si, tries, _g, _a) in enumerate(jobs):
            if j in best:
                continue
            cap = out[si].size * CAP_HEIGHT_EM
            for k, (sc, box, turn, _ang) in enumerate(tries):
                if sc != scale:
                    continue
                c = _crop(gray, px_per_pt, box, GLYPH_MARGIN_EM * 2.0 * cap, turn, sc)
                if c is not None:
                    crops.append(c)
                    index.append((j, k))
        if not crops:
            continue
        with _ENGINE_LOCK:
            reads = _recognize(_engine(), crops)
        for (j, k), (raw, score, flipped) in zip(index, reads):
            si, tries, group, _added = jobs[j]
            s = out[si]
            text = clean_text(raw)
            if not text or score < SECOND_MIN_SCORE:
                continue
            angle = tries[k][3]
            if flipped:
                angle = _snap_angle(angle + 180.0)
                if angle == 180.0:
                    continue  # drawings are not lettered upside down
            n_new, n_old, n_out = _n_chars(text), _n_chars(s.text), len(group)
            n_inside = int(np.sum(owner == si))
            parts = old_texts.get((si, job_axis[j]))
            if n_new > n_out or not (_keeps_parts(parts, text) if parts else _keeps_numbers(s.text, text)):
                continue
            if n_old == 1 and score < SECOND_SINGLE_MIN_SCORE:
                continue
            explained = min(n_new, n_out)
            if explained <= min(n_old, n_inside):
                continue
            key = (explained, score)
            if j not in best or key > best[j][0]:
                best[j] = (key, text, angle)
    used = np.zeros(len(glyphs), dtype=bool)
    replaced: dict[int, TextSpan] = {}
    for j, (si, tries, group, added) in enumerate(jobs):
        s = out[si]
        if si in replaced:
            continue
        if j in best and not used[group].any():
            _key, text, angle = best[j]
            text = _inch_mark_evidence(text, angle, glyphs[group], s.size * CAP_HEIGHT_EM) or text
            box = tries[0][1]
            replaced[si] = _span_over(s, text, angle, box)
            used[group] = True
            continue
        fixed = _inch_mark_evidence(s.text, s.angle, glyphs[np.flatnonzero(owner == si)], s.size * CAP_HEIGHT_EM)
        if fixed is not None:
            replaced[si] = TextSpan(id=s.id, text=fixed, bbox=s.bbox, size=s.size, angle=s.angle, font=s.font)
    if not replaced:
        return out
    for si, span in replaced.items():
        out[si] = span
    # reads now inside a grown read (a lone '1' read on its own) are part of it
    keep = []
    for i, s in enumerate(out):
        if i not in replaced and any(_overlap_share(s.bbox, r.bbox) >= DUPLICATE_OVERLAP
                                     and _subsequence(_letters(s.text), _letters(r.text))
                                     and _n_chars(s.text) < _n_chars(r.text) for r in replaced.values()):
            continue
        keep.append(s)
    return keep


def _span_over(s: TextSpan, text: str, angle: float, box: BBox) -> TextSpan:
    """``s`` re-read as ``text`` over the outlines in ``box`` (span box like :func:`_make_read`)."""
    size = s.size
    half_h = BOX_HEIGHT_EM * size / 2.0
    pad = SIDE_BEARING_EM * size
    cx, cy = (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0
    if angle in (0.0, 180.0):
        bbox = (box[0] - pad, cy - half_h, box[2] + pad, cy + half_h)
    else:
        bbox = (cx - half_h, box[1] - pad, cx + half_h, box[3] + pad)
    return TextSpan(id=s.id, text=text, bbox=tuple(_r(v) for v in bbox), size=size, angle=angle, font=s.font)


#: A glyph outline belongs to a read span when its center is inside the span box grown by
#: this many font sizes (punctuation and thin letter ends right at the box edge).
STRIP_MARGIN_EM = 0.15


def _grow(b: BBox, d: float) -> BBox:
    return (b[0] - d, b[1] - d, b[2] + d, b[3] + d)


def strip_text_outlines(page: PageData) -> int:
    """Remove the glyph outlines that OCR turned into text spans from the page geometry.

    The page then looks like a PDF with a text layer: glyph shapes no longer pass for
    fixture symbols or short pipe pieces, and the page cache shrinks. Path and segment
    ids are renumbered (they stay list indices). Returns the number of paths removed.
    """
    spans = [_grow(t.bbox, STRIP_MARGIN_EM * t.size) for t in page.texts if t.font == FONT]
    glyphs = glyph_outlines(page)
    if not spans or not glyphs:
        return 0
    boxes = np.asarray([page.paths[i].bbox for i in glyphs], dtype=float)
    drop = {glyphs[k] for k in np.flatnonzero(_covered(boxes, spans)).tolist()}
    if not drop:
        return 0
    paths, segments = [], []
    for i, p in enumerate(page.paths):
        if i in drop:
            continue
        start = len(segments)
        for sid in p.seg_ids:
            sg = page.segments[sid]
            sg.id, sg.path_id = len(segments), len(paths)
            segments.append(sg)
        p.id, p.seg_ids = len(paths), list(range(start, len(segments)))
        paths.append(p)
    page.paths, page.segments = paths, segments
    used = {sg.style for sg in segments}
    page.styles = {k: v for k, v in page.styles.items() if k in used}
    return len(drop)

# ------------------------------------------------------------------------- text cleanup

#: Characters a drawing's text uses (after NFKC); anything else is OCR noise.
_ALLOWED = set(chr(c) for c in range(0x20, 0x7F)) | set("°±Øø½¼¾⌀")
_QUOTES = str.maketrans({"“": '"', "”": '"', "″": '"', "‘": "'", "’": "'", "′": "'", "—": "-", "–": "-",
                         "−": "-", "×": "x", "·": ".", "。": "."})
#: Leader / pipe line pieces read as characters at the ends of a label.
_END_JUNK = "-_~=+| "
_CASELESS = set("cosvwxz")
#: In sans-serif CAD fonts a capital I and a lowercase l are the same stroke: an 'l' inside a
#: word of capitals is an I ('4"ST Cl' is '4"ST CI', cast iron).
_L_FOR_I_RE = re.compile(r"(?<=[A-Z])l|l(?=[A-Z])")
#: Doubled inch / foot marks after a number (``2"''V``) are one inch mark.
_QUOTE_RUN_RE = re.compile(r"(?<=\d)[\"']{2,}")
_DEGREE_INCH_RE = re.compile(r"(?<=\d)°(?=\s?[A-Z(])")
#: ... and in scale notes: ``1/4° = 1'-0°`` or ``1/2* = 1'-0*`` -> ``1/4" = 1'-0"`` (before '=',
#: after feet-inches).
_DEGREE_SCALE_RE = re.compile(r"(?<=\d)[°*](?=\s?=)|(?<=\d'-\d)[°*]|(?<=\d' -\d)[°*]|(?<=\d'-\d\d)[°*]")
#: An improper fraction before an inch mark is a mixed number with its space lost:
#: 11/2" -> 1 1/2", 21/2" -> 2 1/2", 15/8" -> 1 5/8".
_MIXED_RE = re.compile(r"(?<![\d/.])(\d)(\d)/(\d{1,2})(?=\")")
#: A slash read as "1" in a fraction size before a system: 314"HW -> 3/4"HW.
_SLASH_ONE_RE = re.compile(r"(?<![\d/.])([1357])1(2|4|8)(?=\"\s?[A-Z])")


def clean_text(raw: str) -> str:
    """Normalize one OCR read; ``""`` if nothing usable is left (see module docstring)."""
    s = unicodedata.normalize("NFKC", raw or "").translate(_QUOTES)
    bad = sum(1 for ch in s if ch not in _ALLOWED)
    if bad and bad * 3 > len(s):
        return ""
    s = "".join(ch for ch in s if ch in _ALLOWED)
    s = " ".join(s.split())
    s = s.strip(_END_JUNK)
    if not any(ch.islower() for ch in s if ch not in _CASELESS | {"l"}):
        s = _L_FOR_I_RE.sub("I", s)
    if not any(ch.islower() for ch in s if ch not in _CASELESS):
        s = s.upper()  # c o s v w x z look the same in both cases: 'wC' is 'WC'
    s = _QUOTE_RUN_RE.sub('"', s)
    s = _DEGREE_INCH_RE.sub('"', s)
    s = _DEGREE_SCALE_RE.sub('"', s)
    s = _MIXED_RE.sub(_split_mixed, s)
    s = _SLASH_ONE_RE.sub(r"\1/\2", s)
    if not any(ch.isalnum() for ch in s):
        return ""
    return s


def _split_mixed(m: re.Match[str]) -> str:
    whole, num, den = m.group(1), int(m.group(2)), int(m.group(3))
    if den in (2, 4, 8, 16) and 0 < num < den <= int(whole + m.group(2)):  # 13/16" stays
        return f"{whole} {num}/{den}"
    return m.group(0)


# ------------------------------------------------------------------------------ engine

_ENGINE: Any = None
_ENGINE_LOCK = threading.Lock()
#: onnxruntime threads per engine (None: onnxruntime's default, every core). Page worker
#: processes set it so the pool does not oversubscribe the CPU.
_ENGINE_THREADS: Optional[int] = None


def _engine() -> Any:
    """The process-wide RapidOCR engine (created on first use; call under the lock)."""
    global _ENGINE
    if _ENGINE is None:
        from rapidocr import RapidOCR

        params: dict[str, Any] = {
            "Global.log_level": "error",
            "Global.max_side_len": 2 * MAX_STRIP_LEN_PX,  # never downscale a strip
            "Det.max_candidates": 4000,
        }
        if _ENGINE_THREADS:
            params["EngineConfig.onnxruntime.intra_op_num_threads"] = int(_ENGINE_THREADS)
            params["EngineConfig.onnxruntime.inter_op_num_threads"] = 1
        _ENGINE = RapidOCR(params=params)
    return _ENGINE


def _ocr_tile(engine: Any, tile: np.ndarray) -> list[tuple[np.ndarray, str, float, bool]]:
    """Detect and recognize one strip: [(box (4x2 px), text, score, flipped)]."""
    from rapidocr.main import RapidOCRError
    from rapidocr.utils.process_img import map_boxes_to_original

    img, ops = engine.preprocess_img(cv2.cvtColor(tile, cv2.COLOR_GRAY2BGR))
    try:
        crops, det = engine.detect_and_crop(img, ops)
    except RapidOCRError:  # nothing detected
        return []
    if det.boxes is None or not len(det.boxes):
        return []
    boxes = map_boxes_to_original(np.array(det.boxes, dtype=np.float32), ops, *tile.shape[:2])
    return [(box, *read) for box, read in zip(boxes, _recognize(engine, crops))]


def _recognize(engine: Any, crops: list[np.ndarray]) -> list[tuple[str, float, bool]]:
    """Classify (0 / 180°) and recognize crops: [(text, score, flipped)].

    The classifier squeezes a crop to 192 x 48 px, so it misjudges long lines now and
    then; a crop it wants flipped is read both ways and the better read wins.
    """
    cls = engine.cls_and_rotate(crops)
    rec = engine.recognize_txt(cls[0])
    thresh = float(engine.cfg.Cls.cls_thresh)
    reads = [
        [str(txt), float(score), "180" in str(label) and float(cs) > thresh]
        for txt, score, (label, cs) in zip(rec.txts, rec.scores, cls[1].cls_res)
    ]
    flipped = [k for k, r in enumerate(reads) if r[2]]
    if flipped:
        alt = engine.recognize_txt([crops[k] for k in flipped])
        for k, txt, score in zip(flipped, alt.txts, alt.scores):
            if float(score) > reads[k][1]:
                reads[k] = [str(txt), float(score), False]
    return [(t, sc, f) for t, sc, f in reads]


# ------------------------------------------------------------------- result cache

#: Bump when anything that changes the spans read from an image changes (cache key).
OCR_CACHE_VERSION = "1"


def _cache_key(gray: np.ndarray, px_per_pt: float, glyphs: Optional[np.ndarray], kind: str = "page",
               extra: bytes = b"") -> str:
    import hashlib

    try:
        from importlib.metadata import version

        engine_version = version("rapidocr")
    except Exception:  # noqa: BLE001
        engine_version = "?"
    h = hashlib.sha256()
    h.update(f"{OCR_CACHE_VERSION}|{kind}|{engine_version}|{gray.shape}|{px_per_pt:.6f}|".encode())
    h.update(np.ascontiguousarray(gray).data)
    if glyphs is not None and len(glyphs):
        h.update(np.ascontiguousarray(glyphs, dtype=np.float64).data)
    h.update(extra)
    return h.hexdigest()


def _cached_spans(kind: str, gray: np.ndarray, px_per_pt: float, glyphs: Optional[np.ndarray],
                  cache_dir: Optional[str], compute: Any, extra: bytes = b"") -> list[TextSpan]:
    """``compute()`` remembered on disk under ``cache_dir`` (see :func:`read_page_image_cached`)."""
    if not cache_dir:
        return list(compute())
    import gzip
    import json
    import os

    key = _cache_key(gray, px_per_pt, glyphs, kind, extra)
    path = Path(cache_dir) / key[:2] / f"{key}.json.gz"
    try:
        if path.is_file():
            rows = json.loads(gzip.decompress(path.read_bytes()).decode("utf-8"))
            return [TextSpan(id=i, text=r[0], bbox=tuple(r[1]), size=r[2], angle=r[3], font=r[4])
                    for i, r in enumerate(rows)]
    except Exception:  # noqa: BLE001 - a broken entry is read again
        log.debug("OCR cache entry %s unreadable", path, exc_info=True)
    spans = list(compute())
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        rows = [[s.text, list(s.bbox), s.size, s.angle, s.font] for s in spans]
        tmp.write_bytes(gzip.compress(json.dumps(rows).encode("utf-8"), 3))
        os.replace(tmp, path)
    except OSError:
        log.debug("OCR cache entry %s not written", path, exc_info=True)
    return spans


def read_page_image_cached(gray: np.ndarray, px_per_pt: float, glyphs: Optional[np.ndarray] = None,
                           cache_dir: Optional[str] = None) -> list[TextSpan]:
    """:func:`read_page_image`, remembered on disk under ``cache_dir`` (when given).

    The key is the image itself (plus the glyph boxes, the scale and the OCR version), so
    the same sheet uploaded again, or re-read after its page cache was lost, costs a
    render instead of an OCR run. A broken cache entry is ignored (read again).
    """
    return _cached_spans("page", gray, px_per_pt, glyphs, cache_dir,
                         lambda: read_page_image(gray, px_per_pt, glyphs))


#: Bump when :func:`second_read` changes what it returns (its cache entries are keyed on it).
SECOND_READ_VERSION = "4"


def second_read_cached(gray: np.ndarray, px_per_pt: float, glyphs: Optional[np.ndarray], spans: Sequence[TextSpan],
                       cache_dir: Optional[str] = None) -> list[TextSpan]:
    """:func:`second_read`, remembered on disk under ``cache_dir`` (keyed on the image, the
    glyph outlines and the first reads)."""
    import json

    extra = (SECOND_READ_VERSION + json.dumps([[s.text, list(s.bbox), s.size, s.angle, s.font] for s in spans])).encode()
    return _cached_spans("second", gray, px_per_pt, glyphs, cache_dir,
                         lambda: second_read(gray, px_per_pt, glyphs, spans), extra)


def read_glyph_lines(gray: np.ndarray, px_per_pt: float, boxes: np.ndarray, cap: float = 0.0,
                     cache_dir: Optional[str] = None) -> list[TextSpan]:
    """Recognize lines of glyph-sized ink blobs directly (no detection), like the glyph pass
    of :func:`read_page_image`: ``boxes`` (n x 4, pt) are the blobs, grouped into text lines
    by :func:`glyph_lines`. For scans, where dashes running into a label hide it from the
    detector. Lone blobs are not read. Remembered under ``cache_dir`` when given.
    """
    boxes = np.asarray(boxes, dtype=float).reshape(-1, 4)
    glyphs = np.hstack([boxes, np.zeros((len(boxes), 1))])

    def compute() -> list[TextSpan]:
        if not len(glyphs):
            return []
        with _ENGINE_LOCK:
            reads = _read_glyph_lines(_engine(), gray, px_per_pt, glyphs, cap)
        reads = _suppress_duplicates([r for r in reads if not r.lone])
        reads.sort(key=lambda r: (round(r.bbox[1], 1), r.bbox[0]))
        return [TextSpan(id=i, text=r.text, bbox=r.bbox, size=r.size, angle=r.angle, font=FONT)
                for i, r in enumerate(reads)]

    return _cached_spans("glyphs", gray, px_per_pt, glyphs, cache_dir, compute)


# ------------------------------------------------------------- parallel page reading

#: Kinds of page work done by :class:`PageReader`.
WORK_OCR = "ocr"  # vector page whose text is drawn as shapes (this module) or strokes (stroke_text)
WORK_SCAN = "scan"  # scanned page traced into linework + text (``raster_extract``)


def _cgroup_cpu_quota(root: str = "/sys/fs/cgroup") -> Optional[float]:
    """The CPU quota of this process's cgroup in CPUs (``docker run --cpus=4`` -> 4.0), or
    None without one. Reads cgroup v2 ``cpu.max``, else v1 ``cpu.cfs_quota_us`` / ``cpu.cfs_period_us``."""
    from pathlib import Path

    base = Path(root)
    try:
        quota, period = (base / "cpu.max").read_text().split()[:2]
        return None if quota == "max" else max(0.0, float(quota) / float(period)) or None
    except (OSError, ValueError):
        pass
    for sub in ("cpu", "cpu,cpuacct", "cpuacct,cpu"):
        try:
            quota_us = float((base / sub / "cpu.cfs_quota_us").read_text().strip())
            period_us = float((base / sub / "cpu.cfs_period_us").read_text().strip())
        except (OSError, ValueError):
            continue
        return quota_us / period_us if quota_us > 0 and period_us > 0 else None
    return None


def cpu_budget() -> int:
    """CPUs this process may use, at least 1: ``os.cpu_count()`` narrowed by the CPU
    affinity mask and the cgroup CPU quota (a container's ``--cpus`` / ``APP_CPUS``), which
    ``os.cpu_count()`` alone ignores."""
    import os

    n = os.cpu_count() or 1
    try:
        n = min(n, len(os.sched_getaffinity(0)))  # type: ignore[attr-defined]  # Linux only
    except (AttributeError, OSError):
        pass
    quota = _cgroup_cpu_quota()
    if quota is not None:
        n = min(n, max(1, int(quota)))
    return max(1, n)


def default_workers() -> int:
    """Worker processes for page reading: ``OCR_WORKERS`` or min(4, CPUs - 2), at least 1
    (CPUs = :func:`cpu_budget`, so a container's CPU limit counts)."""
    import os

    raw = os.environ.get("OCR_WORKERS", "").strip()
    if raw:
        try:
            n = int(raw)
        except ValueError:
            n = 0
        if n > 0:
            return n
    return max(1, min(4, cpu_budget() - 2))


@dataclass
class ReadOptions:
    """How :class:`PageReader` completes pages (picklable: sent to worker processes)."""

    ocr_enabled: bool = True
    ocr_dpi: int = 300
    scan_enabled: bool = True
    cache_dir: Optional[str] = None
    workdir: Optional[str] = None
    image_regions: bool = False  # see read_image_regions (setting OCR_IMAGE_REGIONS)
    page_timeout_s: float = 1800.0  # one page's reading on a worker (setting OCR_PAGE_TIMEOUT_S)
    memory_mb: int = 6144  # each worker process (setting READER_MEMORY_MB)
    address_space_mb: int = 24576  # each worker process, Linux (setting READER_ADDRESS_SPACE_MB)


def page_work(page: PageData, options: ReadOptions) -> Optional[str]:
    """What ``page`` needs: :data:`WORK_OCR`, :data:`WORK_SCAN` or ``None``."""
    if page.is_raster:
        return WORK_SCAN if options.scan_enabled else None
    if needs_ocr(page):
        return WORK_OCR  # also with OCR off: recover_drawn_text adds the warning
    from . import stroke_text

    if stroke_text.needs_stroke_ocr(page):
        return WORK_OCR  # text drawn as single strokes (SHX): stroke_text
    return None


def complete_page(pdf_path: str, page: PageData, options: ReadOptions) -> PageData:
    """Do the page's work in place (see :func:`page_work`) and return it. Never raises."""
    work = page_work(page, options)
    if work == WORK_OCR and needs_ocr(page):
        recover_drawn_text(pdf_path, page, enabled=options.ocr_enabled, dpi=options.ocr_dpi,
                           workdir=options.workdir, cache_dir=options.cache_dir, image_regions=options.image_regions)
    elif work == WORK_OCR:
        from . import stroke_text

        stroke_text.recover_stroked_text(page, enabled=options.ocr_enabled, cache_dir=options.cache_dir)
    elif work == WORK_SCAN:
        from . import raster_extract

        def ocr(img: np.ndarray, px_per_pt: float) -> list[TextSpan]:
            return read_page_image_cached(img, px_per_pt, None, options.cache_dir) if options.ocr_enabled else []

        def glyph_ocr(img: np.ndarray, px_per_pt: float, boxes: np.ndarray, cap: float) -> list[TextSpan]:
            return read_glyph_lines(img, px_per_pt, boxes, cap, options.cache_dir) if options.ocr_enabled else []

        raster_extract.trace_raster_page(pdf_path, page, ocr=ocr, glyph_ocr=glyph_ocr)
    return page


def read_page_from_pdf(pdf_path: str, index: int, options: ReadOptions) -> PageData:
    """Extract page ``index`` of ``pdf_path`` and do its reading work (:func:`complete_page`):
    the page as the page cache would hold it. For a child process (``app.sandbox``)."""
    from . import pdf_extract

    return complete_page(pdf_path, pdf_extract.extract_page_from_file(pdf_path, index), options)


def _worker_init(threads: int, parent_pid: Optional[int] = None) -> None:
    global _ENGINE_THREADS
    _ENGINE_THREADS = max(1, int(threads))
    logging.basicConfig(level=logging.WARNING)
    if parent_pid:
        _watch_parent(parent_pid)


#: Seconds between a worker's checks that the process that started it is still alive.
PARENT_CHECK_S = sandbox.PARENT_CHECK_S
_watch_parent = sandbox._watch_parent


def _worker_run(pdf_path: str, page: PageData, options: ReadOptions) -> tuple[PageData, float]:
    import time

    t0 = time.perf_counter()
    page = complete_page(pdf_path, page, options)
    return page, round(time.perf_counter() - t0, 2)


def _worker_run_cached(pdf_path: str, out_dir: str, index: int, options: ReadOptions) -> tuple[PageData, float]:
    """Read page ``index`` from the page cache, complete it and save it back; returns its
    flags (geometry-free) and the seconds taken. Only small data crosses processes."""
    import time

    from . import pdf_extract

    t0 = time.perf_counter()
    page = complete_page(pdf_path, pdf_extract.load_page(out_dir, index), options)
    save_page_cache(out_dir, page)
    return _flags(page), round(time.perf_counter() - t0, 2)


class PageReader:
    """``pdf_extract.extract_document`` page hook that reads pages on worker processes.

    Pages that need OCR (:func:`needs_ocr`) or tracing (scans) are sent to a pool of
    :func:`default_workers` processes (``app.sandbox``: spawned, each with its own OCR
    engine reused for every page it reads, ``cores / workers`` onnxruntime threads, and a
    memory limit) while extraction goes on; at most ``workers`` pages are in flight, so
    memory stays bounded. A finished page is written back to the page cache
    (``cache/page_NNN.json.gz``) inside a later hook call or in :meth:`finish`, i.e. always
    after extraction wrote that page's first version.

    Reading never runs in this (the server's) process: a page whose worker crashes, takes
    longer than ``options.page_timeout_s`` or runs out of memory keeps its extracted
    geometry with :data:`WARN_READ_STOPPED` / :data:`WARN_TRACE_STOPPED` (the worker
    restarts for the next page). A stopped job (``app.sandbox.check_stop``) stops waiting.

    Use ``reader = PageReader(...)``, pass ``reader.hook`` as ``page_hook``, then call
    ``reader.finish(stubs)`` (updates the stubs' flags and warnings) and, always,
    ``reader.close()`` (which also kills this reader's pages still being read).
    """

    def __init__(self, pdf_path: str, out_dir: str, options: ReadOptions, *, workers: Optional[int] = None,
                 on_start: Optional[Any] = None, on_done: Optional[Any] = None) -> None:
        self.pdf_path, self.out_dir, self.options = str(pdf_path), str(out_dir), options
        self.workers = max(1, int(workers or default_workers()))
        self.on_start, self.on_done = on_start, on_done  # (page index, page count, work) callbacks
        self.done: dict[int, PageData] = {}  # completed pages (geometry dropped once saved)
        self.seconds: dict[int, float] = {}
        self._pool: Any = None
        self._tag = object()  # this reader's tasks in the shared pool
        self._inflight: dict[int, Any] = {}
        self._started: dict[int, float] = {}
        self._cached: set[int] = set()  # in-flight pages the worker saves itself
        self._n_pages = 0

    @property
    def classify(self) -> Any:
        """``page_work`` for ``pdf_extract.extract_document`` (picklable: runs in its reader)."""
        import functools

        return functools.partial(page_work, options=self.options)

    # ------------------------------------------------------------ hook
    def hook(self, page: PageData, n_pages: int, work: Any = "?") -> None:
        """A page from extraction: the full page (``work`` not given; cached by the caller
        afterwards), or (``work`` given, from :attr:`classify`) a stub of a page already in
        the page cache, which the worker then reads and writes back itself."""
        import time

        self._n_pages = n_pages
        self._collect(block=False)
        cached = work != "?"
        if not cached:
            work = page_work(page, self.options)
        if work is None:
            return
        if self.on_start is not None:
            self.on_start(page.index, n_pages, work)
        while len(self._inflight) >= self.workers:
            self._collect(block=True)
        if self._pool is None:
            self._pool = _SHARED_POOL.acquire(self.workers, self.options)
        try:
            self._started[page.index] = time.perf_counter()
            timeout = float(self.options.page_timeout_s) or None
            if cached:
                future = self._pool.submit(_worker_run_cached, self.pdf_path, self.out_dir, page.index, self.options,
                                           timeout=timeout, tag=self._tag)
            else:
                future = self._pool.submit(_worker_run, self.pdf_path, page, self.options, timeout=timeout,
                                           tag=self._tag)
        except sandbox.PoolStopped:
            raise ReaderStopped() from None
        if cached:
            self._cached.add(page.index)
        self._inflight[page.index] = (future, page, work)
        if self.workers <= 1 or n_pages <= 1:
            # serial: the page is complete (in place) before extraction caches it
            while not future.done():
                self._wait([future])
            self._settle(page.index, in_place=True)

    def _wait(self, futures: list[Any]) -> None:
        from concurrent.futures import FIRST_COMPLETED, wait

        sandbox.check_stop()
        wait(futures, timeout=0.5, return_when=FIRST_COMPLETED)

    def _collect(self, block: bool) -> None:
        """Save finished pages (one at least when ``block``)."""
        if not self._inflight:
            return
        futures = {f: i for i, (f, _p, _w) in self._inflight.items()}
        # wait() alone can miss a future cancelled by the pool's shutdown (left CANCELLED,
        # never "notified"), so poll: Future.done() counts it.
        while block and not any(f.done() for f in futures):
            self._wait(list(futures))
        for f, index in futures.items():
            if f.done():
                self._settle(index)

    def _settle(self, index: int, in_place: bool = False) -> None:
        """Take the finished page ``index`` off the in-flight list: save it to the page
        cache, or (``in_place``) copy it onto the extracted page, which is cached next."""
        f, original, work = self._inflight.pop(index)
        self._started.pop(index, None)
        was_cached = saved = index in self._cached  # the worker read and saves the page cache itself
        self._cached.discard(index)
        try:
            page, seconds = f.result()
        except BaseException as exc:  # noqa: BLE001 - never read again in this process
            if _SHARED_POOL.stopped(self._pool) or isinstance(exc, sandbox.PoolStopped):
                self._inflight.clear()
                raise ReaderStopped() from None
            if isinstance(exc, sandbox.SandboxError):
                reason = exc.reason
                log.warning("page %d: reading on a worker failed (%s; %s)", index, reason, exc.detail)
            else:
                reason = "an unexpected error"
                log.error("page %d: reading on a worker failed", index, exc_info=exc)
            if saved:  # the cached page keeps its extraction, with the warning
                from . import pdf_extract

                original, saved = pdf_extract.load_page(self.out_dir, index), False
            page, seconds = original, 0.0
            message = (WARN_TRACE_STOPPED if work == WORK_SCAN else WARN_READ_STOPPED).format(reason=reason)
            if message not in page.warnings:
                page.warnings.append(message)
        self.seconds[index] = seconds  # reading time of the page itself (not the wait for a worker)
        if saved:
            pass
        elif in_place and not was_cached:
            if page is not original:
                for name in [f.name for f in dataclass_fields(PageData)]:
                    setattr(original, name, getattr(page, name))
        else:
            save_page_cache(self.out_dir, page)
        self.done[index] = _flags(page)
        if self.on_done is not None:
            self.on_done(index, self._n_pages, work)

    # ------------------------------------------------------------ end
    def finish(self, stubs: Sequence[PageData] = ()) -> None:
        """Wait for every page, save them and copy flags / warnings onto ``stubs``."""
        while self._inflight:
            self._collect(block=True)
        self._shutdown()
        by_index = {s.index: s for s in stubs}
        for index, flags in self.done.items():
            stub = by_index.get(index)
            if stub is not None:
                stub.has_vector, stub.is_raster = flags.has_vector, flags.is_raster
                stub.warnings = list(flags.warnings)

    def close(self) -> None:
        """Stop this reader's pages (queued ones are dropped, running ones killed). Safe to
        call twice."""
        if self._inflight and self._pool is not None:
            self._pool.cancel(self._tag)
        for f, _p, _w in self._inflight.values():
            f.cancel()
        self._inflight.clear()
        self._shutdown()

    def _shutdown(self) -> None:
        if self._pool is not None:
            pool, self._pool = self._pool, None
            _SHARED_POOL.release(pool)


def _worker_threads(workers: int) -> int:
    """onnxruntime threads per worker: ``OCR_THREADS``, else CPUs / workers (CPUs =
    :func:`cpu_budget`: in a container with ``--cpus=4`` and 2 workers, 2 threads each)."""
    import os

    try:
        n = int(os.environ.get("OCR_THREADS", "0") or 0)
    except ValueError:
        n = 0
    cores = cpu_budget()
    return max(1, min(cores, n)) if n > 0 else max(1, cores // max(1, workers))


class ReaderStopped(RuntimeError):
    """The page-reading workers were stopped (server shutdown) while a document was read."""

    def __init__(self) -> None:
        super().__init__("The server stopped while the drawing set was being read. Run the analysis again.")


class _SharedPool:
    """One pool of page-reading processes per server process, shared by concurrent jobs.

    Two documents analyzed at once (``WORKERS`` > 1) share the same ``workers`` processes
    instead of starting a pool each, so the CPU and memory used for reading stay bounded.
    The pool (an ``app.sandbox.WorkerPool``) starts with its first user and stops when the
    last one is done; a worker that crashes is replaced without affecting the others.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pool: Any = None
        self._users = 0
        self._stopped: "weakref.WeakSet[Any]" = weakref.WeakSet()  # pools ended by :meth:`stop`

    def stopped(self, pool: Any) -> bool:
        """``pool`` was ended by :meth:`stop` (its users give up)."""
        return pool is not None and pool in self._stopped

    def stop(self, timeout: float = 5.0) -> int:
        """End the running pool now (server shutdown): cancel queued pages and kill the
        worker processes. Returns how many processes were stopped. A later
        :meth:`acquire` starts a fresh pool."""
        with self._lock:
            pool, self._pool, self._users = self._pool, None, 0
            if pool is None:
                return 0
            self._stopped.add(pool)
        return pool.shutdown(wait=True, kill=True, timeout=timeout)

    def acquire(self, workers: int, options: Optional[ReadOptions] = None) -> Any:
        """The pool (started with ``workers`` processes when none runs); pair with :meth:`release`."""
        options = options or ReadOptions()
        with self._lock:
            if self._pool is None:
                threads = _worker_threads(workers)
                self._pool = sandbox.WorkerPool(workers, sandbox.Limits(memory_mb=int(options.memory_mb),
                                                               address_space_mb=int(options.address_space_mb)),
                                                initializer=_worker_init, initargs=(threads,), name="page-reader")
            self._users += 1
            return self._pool

    def release(self, pool: Any) -> None:
        with self._lock:
            if pool is not self._pool:
                return  # a pool already stopped: nothing to count
            self._users = max(0, self._users - 1)
            if self._users:
                return
            self._pool = None
        pool.shutdown(wait=True, cancel_futures=True)


_SHARED_POOL = _SharedPool()


def shutdown_workers(timeout: float = 5.0) -> int:
    """Terminate the page-reading worker processes (call on server shutdown). Documents
    being read stop with :class:`ReaderStopped`. Returns how many processes were stopped."""
    return _SHARED_POOL.stop(timeout)


_main_module_hidden = sandbox.main_module_hidden


def _flags(page: PageData) -> PageData:
    """``page`` without its geometry (what :meth:`PageReader.finish` copies onto stubs)."""
    import dataclasses

    return dataclasses.replace(page, styles={}, paths=[], segments=[], texts=[], layers=[])


def save_page_cache(out_dir: str, page: PageData) -> None:
    """Write ``page`` to the page cache exactly like ``pdf_extract.extract_document``."""
    import gzip

    from . import pdf_extract

    out = Path(out_dir)
    data = gzip.compress(pdf_extract._page_to_json(page).encode("utf-8"), pdf_extract._CACHE_GZ_LEVEL)
    pdf_extract._write_atomic(pdf_extract._cache_path(out, page.index), data)


def self_check() -> str:
    """Read a generated label in both orientations (Docker build check). Returns the text."""
    img = np.full((160, 480), 255, np.uint8)
    cv2.putText(img, "WC 2 SAN", (20, 100), cv2.FONT_HERSHEY_SIMPLEX, 1.4, 0, 3, cv2.LINE_AA)
    vertical = np.ascontiguousarray(np.rot90(img))  # counter-clockwise: reads bottom-to-top
    spans = read_page_image(img, 1.0) + read_page_image(vertical, 1.0)
    text = " | ".join(f"{s.text}@{s.angle:g}" for s in spans)
    if "WC 2 SAN" not in text or "@90" not in text:
        raise RuntimeError(f"OCR self-check failed: {text!r}")
    return text


if __name__ == "__main__":  # python -m app.pipeline.ocr_text  (models present and working)
    print(self_check())
