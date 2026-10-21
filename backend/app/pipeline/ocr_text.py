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
7. The glyph outlines covered by the new spans are removed from the page geometry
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
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Optional, Sequence

import cv2
import numpy as np
import shapely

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
    pdf_path: str, page: PageData, *, enabled: bool = True, dpi: int = 300, workdir: Optional[str] = None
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
        return recover_page_text(pdf_path, page, dpi, workdir)
    except Exception:  # noqa: BLE001 - a failed OCR must not fail the page
        log.warning("page %d: reading the drawn text failed", page.index, exc_info=True)
        if WARN_OCR_FAILED not in page.warnings:
            page.warnings.append(WARN_OCR_FAILED)
        return None


def recover_page_text(pdf_path: str, page: PageData, dpi: int = 300, workdir: Optional[str] = None) -> int:
    """Read the drawn text of ``page`` (page ``page.index`` of ``pdf_path``) and add it.

    New spans are appended to ``page.texts`` (ids continue after the existing ones; reads
    overlapping real text are dropped), the glyph outlines they replace leave the
    geometry (:func:`strip_text_outlines`) and :data:`WARN_OCR_USED` is added to
    ``page.warnings``. The render goes to a temporary folder in ``workdir`` (default: the
    system's) and is deleted. Returns the number of spans added. Raises if rendering or
    the OCR engine fails (the caller decides how to degrade).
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
    spans = read_page_image(gray, used_dpi / 72.0, glyphs)
    added = merge_spans(page, spans)
    strip_text_outlines(page)
    if WARN_OCR_USED not in page.warnings:
        page.warnings.append(WARN_OCR_USED)
    log.info("page %d: read %d text spans by OCR at %d dpi", page.index, added, used_dpi)
    return added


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


def glyph_lines(boxes: np.ndarray) -> list[tuple[np.ndarray, bool]]:
    """Group glyph boxes (n x 4, pt) into text lines: ``[(indices, vertical)]``.

    Two glyphs are on one horizontal line when their vertical centers are within
    :data:`GLYPH_ALIGN_SHARE` of the taller one's height and the horizontal gap is at
    most :data:`GLYPH_GAP_EM` of it (vertical lines: the same with x and y swapped). A
    glyph linked both ways goes with the longer line. Lines need two glyphs or more.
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
                & (gw <= 1.2 * cap))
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
#: Doubled inch / foot marks after a number (``2"''V``) are one inch mark.
_QUOTE_RUN_RE = re.compile(r"(?<=\d)[\"']{2,}")
_DEGREE_INCH_RE = re.compile(r"(?<=\d)°(?=\s?[A-Z(])")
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
    if not any(ch.islower() for ch in s if ch not in _CASELESS):
        s = s.upper()  # c o s v w x z look the same in both cases: 'wC' is 'WC'
    s = _QUOTE_RUN_RE.sub('"', s)
    s = _DEGREE_INCH_RE.sub('"', s)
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


def _engine() -> Any:
    """The process-wide RapidOCR engine (created on first use; call under the lock)."""
    global _ENGINE
    if _ENGINE is None:
        from rapidocr import RapidOCR

        _ENGINE = RapidOCR(params={
            "Global.log_level": "error",
            "Global.max_side_len": 2 * MAX_STRIP_LEN_PX,  # never downscale a strip
            "Det.max_candidates": 4000,
        })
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
