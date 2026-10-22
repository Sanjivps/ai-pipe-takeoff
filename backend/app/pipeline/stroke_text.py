"""Text recovery (local OCR) for vector sheets whose text is drawn as single-stroke lines.

AutoCAD writes text set in its own SHX fonts (romans.shx, simplex.shx, txt.shx ...) to a
PDF as plain linework when the exporter does not keep it as text (``PDFSHX`` off, older
plotters, many "plot to PDF" drivers). Every letter becomes a few short strokes in the
text's pen; title block, scale notes, dimensions and fixture tags are then invisible to
the text-based detectors, exactly like the filled glyph outlines of a "Print to PDF" set
(:mod:`app.pipeline.ocr_text`). This module reads such text back and returns ordinary
:class:`~app.pipeline.types.TextSpan` objects in display space (``font == "OCR"``).

When it runs (:func:`needs_stroke_ocr`)
---------------------------------------
The page is a vector page (not a scan, not an outlined-glyph page: that one is read by
``ocr_text``) and most of its characters are strokes: at least
``ocr_text.MIN_GLYPHS`` stroke glyphs standing in text lines, and more than
``ocr_text.GLYPHS_PER_TEXT_CHAR`` of them per character of real text. A sheet with a text
layer (including one whose SHX strings were kept as "AutoCAD SHX Text" comments, read by
``pdf_extract``) never pays for it.

How (:func:`read_stroked_text`)
-------------------------------
1. **Strokes** (:func:`stroke_glyphs`): solid, unfilled segments joined end to end
   into chains (one pen-down stroke of a letter); chains no larger than
   :data:`CHAIN_MAX_PT` are candidates. A chain drawn around others without touching
   them is a frame (tag oval, bubble, hexagon, box) and a chain with a Bezier curve is a
   symbol (SHX lettering is plotted as straight strokes, arcs included): neither is a
   letter. Chains that touch form a glyph (the three strokes of an ``H``). Glyphs of
   similar size in rows or columns with letter-sized gaps are text lines
   (``ocr_text.glyph_lines``); rows of single straight strokes are hatching, dashes or
   ticks, not text. A lone glyph near the page's lettering height is kept too (a grid
   bubble's letter, a keyed-note number).
2. **Regions**: text lines of similar height close to each other form one region (a
   paragraph, a title block cell, a scale note with its wide spaces), so a line is read
   whole. Glyphs in no line (punctuation, quote marks, a dash, the digit after a decimal
   point) join the region next to them of the closest lettering height.
3. **Render**: every region's own strokes are drawn into an image at the scale that
   gives its lettering :data:`TARGET_CAP_PX` pixels of cap height, with a stroke
   thickened to :data:`STROKE_EM` of it (OCR models are trained on printed fonts, not
   hairlines), and the regions are packed into one mosaic, :data:`MOSAIC_GAP_EM` cap
   heights apart. Only text-like strokes are drawn, so pipes, walls and symbols do not
   disturb the reading, and the mosaic is a small fraction of the page.
4. **Read** the mosaic with ``ocr_text.read_page_image_cached`` (both orientations, the
   glyph-line pass for text the detector misses, the same cleanup and the same on-disk
   cache); a read with fewer letters than the letter-sized glyphs under it is recognized
   again straight from those glyphs (the detector boxes short tags badly). Every span is
   mapped back to its region: box, size and angle like a span of the vector text layer.
5. **Consume**: the strokes a span covers (center inside the span box, no larger than
   :data:`CONSUME_SIZE_EM` of its cap height: tag ovals, boxes and symbols around the text
   stay) leave the page geometry (:func:`strip_text_strokes`), so letters no longer pass
   for pipe pieces or fixture symbols. Single characters are added as text (letters and
   digits other than O / 0, no taller than :data:`LONE_SIZE_RANGE` allows) but their
   strokes are kept: a one-letter read of a symbol or a pipe tee must not erase it. So are
   the strokes under a short read at a lettering height no longer read on the sheet has
   (:data:`COMMON_HEIGHT_CHARS`) or drawn with pens no other read uses: symbols in a row
   can read as "88", "TI" or "XXXX".
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Optional, Sequence

import cv2
import numpy as np
import shapely

from . import ocr_text
from .types import BBox, PageData, TextSpan

log = logging.getLogger(__name__)

# ----------------------------------------------------------------------------- tunables

#: Stroke ends closer than this (pt) are joined into one chain.
CHAIN_JOIN_PT = 0.05
#: Chains whose box has a side above this (pt) are linework, not letters (0.5" lettering
#: with a slash or parenthesis still fits).
CHAIN_MAX_PT = 48.0
#: A chain at least this many times larger than a chain inside its box, and further from
#: it than :data:`FRAME_TOUCH_PT` or :data:`FRAME_TOUCH_EM`, is a frame around text (tag
#: oval, bubble, box), not a letter.
FRAME_RATIO = 1.5
FRAME_TOUCH_PT = 0.05
FRAME_TOUCH_EM = 0.1  # ... or this share of the held chain's size (a crossbar stopping short)
#: Chains closer than this (pt, or share of the smaller one's size) are strokes of one glyph.
GLYPH_TOUCH_PT = 0.05
GLYPH_TOUCH_EM = 0.05
#: Glyphs of one text line differ in size by at most this factor (punctuation, smaller
#: than that, joins the line's region afterwards).
LINE_SIZE_RATIO = 1.8
#: A lone glyph (in no text line) is read when its size is within this factor of the
#: page's lettering height and it has at least :data:`LONE_MIN_SEGMENTS` segments.
LONE_SIZE_RANGE = (0.6, 2.5)
LONE_MIN_SEGMENTS = 2
#: Text lines of heights within this ratio and this many cap heights apart are one region.
REGION_LINK_EM = 4.0
REGION_HEIGHT_RATIO = 1.6
#: Glyphs in no text line join a region up to this many of its cap heights outside its
#: box, in this many rounds.
FREE_REACH_EM = 1.0
FREE_ROUNDS = 2
#: Margin around a region in the mosaic (cap heights).
REGION_PAD_EM = 0.6
#: Cap height of the lettering in the rendered mosaic (px) and the scale bounds (px / pt).
TARGET_CAP_PX = 20.0
MIN_PX_PER_PT = 0.5
MAX_PX_PER_PT = 8.0
#: Rendered stroke thickness, in cap heights (a printed sans-serif stem is ~0.12).
STROKE_EM = 0.11
#: Gap between regions in the mosaic (cap heights) and the mosaic's width (px).
MOSAIC_GAP_EM = 3.0
#: ... and between regions side by side in a row: the text detector joins words on one
#: baseline across several character widths, so neighbours stand much further apart.
MOSAIC_ROW_GAP_EM = 12.0
MOSAIC_WIDTH_PX = 4096
#: A stroke chain belongs to a read span when its center is inside the span box grown by
#: :data:`STRIP_MARGIN_EM` font sizes and its box is no larger than this many cap heights.
CONSUME_SIZE_EM = 1.5
STRIP_MARGIN_EM = 0.15
#: A read of fewer letters / digits than this consumes its strokes only when longer reads
#: of the sheet, :data:`COMMON_HEIGHT_CHARS` characters at least, are lettered at its height
#: (within :data:`COMMON_HEIGHT_RATIO`): drawings use a few lettering heights, symbols come
#: in any size.
SHORT_READ_CHARS = 3
COMMON_HEIGHT_CHARS = 12
COMMON_HEIGHT_RATIO = 1.25
#: Single characters read from a lone glyph: letters and digits only, not O / 0 (circles).
_LONE_TEXT = set("ABCDEFGHIJKLMNPQRSTUVWXYZ123456789")


# --------------------------------------------------------------------------- strokes


@dataclass
class StrokeGlyphs:
    """Text-like stroke structure of a page (see :func:`stroke_glyphs`)."""

    seg_ids: np.ndarray  # candidate segment ids (page.segments indices)
    seg_xy: np.ndarray  # their end points, n x 4 (pt)
    seg_chain: np.ndarray  # chain of each candidate segment
    chain_boxes: np.ndarray  # n_chains x 4 (pt)
    chain_glyph: np.ndarray  # glyph of each chain (-1: a frame around text or a curved chain)
    glyph_boxes: np.ndarray  # n_glyphs x 4 (pt)
    glyph_segs: np.ndarray  # segments per glyph
    lines: list[tuple[np.ndarray, bool]] = field(default_factory=list)  # (glyph indices, vertical)
    lone: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=int))  # lone glyph indices
    cap: float = 0.0  # typical lettering height (pt): median size of the glyphs in lines
    rendered: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=int))  # glyphs drawn for OCR

    @property
    def line_glyphs(self) -> int:
        return int(sum(len(idx) for idx, _v in self.lines))


def _size(boxes: np.ndarray) -> np.ndarray:
    return np.maximum(boxes[:, 2] - boxes[:, 0], boxes[:, 3] - boxes[:, 1])


def _components(n: int, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    graph = coo_matrix((np.ones(len(a)), (a, b)), shape=(n, n))
    return connected_components(graph, directed=False)[1]


def _candidate_segments(page: PageData) -> np.ndarray:
    """Ids of solid, unfilled segments short enough to be part of a letter."""
    if not page.segments:
        return np.zeros(0, dtype=int)
    filled = {p.id for p in page.paths if p.fill}
    dashed = {k for k, st in page.styles.items() if st.dashes}
    xy = np.asarray([(s.x1, s.y1, s.x2, s.y2) for s in page.segments], dtype=float)
    ok = np.asarray([s.style not in dashed and s.path_id not in filled for s in page.segments], dtype=bool)
    ok &= np.hypot(xy[:, 2] - xy[:, 0], xy[:, 3] - xy[:, 1]) <= CHAIN_MAX_PT
    return np.flatnonzero(ok)


def _chain_geoms(xy: np.ndarray, chain: np.ndarray, n: int) -> np.ndarray:
    """One MultiLineString per chain."""
    order = np.argsort(chain, kind="stable")
    lines = shapely.linestrings(xy[order].reshape(-1, 2, 2))
    out = np.empty(n, dtype=object)
    out[:] = shapely.multilinestrings(lines, indices=chain[order])
    return out


def _frames(geoms: np.ndarray, boxes: np.ndarray) -> np.ndarray:
    """Chains drawn around other chains (tag ovals, bubbles, hexagons, boxes): a chain at
    least :data:`FRAME_RATIO` times larger than one inside its box that it does not touch.
    Letters never hold another stroke that way: a crossbar or a slash touches its letter."""
    frame = np.zeros(len(boxes), dtype=bool)
    sizes = _size(boxes)
    shells = shapely.box(*boxes.T)
    outer, held = shapely.STRtree(shells).query(shells, predicate="contains")  # outer contains held
    keep = (outer != held) & (sizes[outer] >= FRAME_RATIO * np.maximum(sizes[held], 1e-6))
    outer, held = outer[keep], held[keep]
    if not len(outer):
        return frame
    apart = shapely.distance(geoms[outer], geoms[held]) > np.maximum(FRAME_TOUCH_PT, FRAME_TOUCH_EM * sizes[held])
    frame[outer[apart]] = True
    return frame


def stroke_glyphs(page: PageData, seg_ids: Optional[np.ndarray] = None) -> Optional[StrokeGlyphs]:
    """Chains, glyphs and text lines of the page's short strokes (module docstring, 1)."""
    from scipy.spatial import cKDTree

    ids = _candidate_segments(page) if seg_ids is None else np.asarray(seg_ids, dtype=int)
    if len(ids) < 2:
        return None
    xy = np.asarray([(page.segments[i].x1, page.segments[i].y1, page.segments[i].x2, page.segments[i].y2)
                     for i in ids], dtype=float)
    curved = np.asarray([page.segments[i].curve for i in ids], dtype=bool)
    n = len(ids)
    ends = np.vstack([xy[:, :2], xy[:, 2:]])
    pairs = cKDTree(ends).query_pairs(CHAIN_JOIN_PT, output_type="ndarray")
    a = np.concatenate([np.arange(n), pairs[:, 0] % n]) if len(pairs) else np.arange(n)
    b = np.concatenate([np.arange(n), pairs[:, 1] % n]) if len(pairs) else np.arange(n)
    chain = _components(n, a, b)
    n_chains = int(chain.max()) + 1
    boxes = np.empty((n_chains, 4))
    boxes[:, 0] = np.full(n_chains, np.inf)
    boxes[:, 1] = np.full(n_chains, np.inf)
    boxes[:, 2] = np.full(n_chains, -np.inf)
    boxes[:, 3] = np.full(n_chains, -np.inf)
    np.minimum.at(boxes[:, 0], chain, np.minimum(xy[:, 0], xy[:, 2]))
    np.minimum.at(boxes[:, 1], chain, np.minimum(xy[:, 1], xy[:, 3]))
    np.maximum.at(boxes[:, 2], chain, np.maximum(xy[:, 0], xy[:, 2]))
    np.maximum.at(boxes[:, 3], chain, np.maximum(xy[:, 1], xy[:, 3]))
    small = _size(boxes) <= CHAIN_MAX_PT
    keep = small[chain]
    if keep.sum() < 2:
        return None
    # renumber: only the small chains
    ids, xy, chain, curved = ids[keep], xy[keep], chain[keep], curved[keep]
    old = np.flatnonzero(small)
    remap = np.full(n_chains, -1)
    remap[old] = np.arange(len(old))
    chain, boxes = remap[chain], boxes[old]
    geoms = _chain_geoms(xy, chain, len(boxes))
    frame = _frames(geoms, boxes)
    # SHX lettering is plotted as straight strokes (its arcs too): a chain with a Bezier
    # curve in it is a symbol, a bubble or a TrueType outline, not a stroked letter
    has_curve = np.zeros(len(boxes), dtype=bool)
    has_curve[chain[curved]] = True
    # glyphs: chains that touch (the strokes of one letter meet; neighbouring letters of
    # condensed text may overlap in their boxes but do not touch). Frames around text and
    # curved chains are not letters.
    inner = np.flatnonzero(~frame & ~has_curve)
    if len(inner) < 2:
        return None
    ib = shapely.box(*boxes[inner].T)
    i, j = shapely.STRtree(ib).query(ib, predicate="intersects")
    pair = i < j
    i, j = i[pair], j[pair]
    if len(i):
        sizes = _size(boxes)
        reach = np.maximum(GLYPH_TOUCH_PT, GLYPH_TOUCH_EM * np.minimum(sizes[inner[i]], sizes[inner[j]]))
        touch = shapely.distance(geoms[inner[i]], geoms[inner[j]]) <= reach
        i, j = i[touch], j[touch]
    i = np.concatenate([np.arange(len(inner)), i])
    j = np.concatenate([np.arange(len(inner)), j])
    glyph = np.full(len(boxes), -1)
    glyph[inner] = _components(len(inner), i, j)
    n_glyphs = int(glyph.max()) + 1
    gboxes = np.empty((n_glyphs, 4))
    for k, fn in enumerate((np.minimum, np.minimum, np.maximum, np.maximum)):
        gboxes[:, k] = np.inf if fn is np.minimum else -np.inf
        fn.at(gboxes[:, k], glyph[inner], boxes[inner, k])
    seg_glyph = glyph[chain]
    gsegs = np.bincount(seg_glyph[seg_glyph >= 0], minlength=n_glyphs)
    out = StrokeGlyphs(ids, xy, chain, boxes, glyph, gboxes, gsegs)
    lines = []
    for idx, vertical in ocr_text.glyph_lines(gboxes, max_ratio=LINE_SIZE_RATIO):
        if (gsegs[idx] >= 2).any():  # rows of single straight strokes: hatching, dashes, ticks
            lines.append((idx, vertical))
    out.lines = lines
    if not lines:
        return out
    in_line = np.concatenate([idx for idx, _v in lines])
    sizes = _size(gboxes)
    out.cap = float(np.median(sizes[in_line]))
    grouped = np.zeros(n_glyphs, dtype=bool)
    grouped[in_line] = True
    lo, hi = LONE_SIZE_RANGE
    out.lone = np.flatnonzero(~grouped & (sizes >= lo * out.cap) & (sizes <= hi * out.cap)
                              & (gsegs >= LONE_MIN_SEGMENTS))
    return out


def _real_chars(page: PageData) -> int:
    return sum(len("".join(t.text.split())) for t in page.texts)


def needs_stroke_ocr(page: PageData, glyphs: Optional[StrokeGlyphs] = None) -> bool:
    """Whether most of the page's text is drawn as strokes (see module docstring)."""
    if page.is_raster or ocr_text.needs_ocr(page):
        return False
    threshold = max(ocr_text.MIN_GLYPHS, ocr_text.GLYPHS_PER_TEXT_CHAR * _real_chars(page))
    if glyphs is None:
        cand = _candidate_segments(page)
        if len(cand) <= threshold:  # every glyph has a segment at least: cheap rejection
            return False
        glyphs = stroke_glyphs(page, cand)
    return glyphs is not None and glyphs.line_glyphs > threshold


# ------------------------------------------------------------------------- page entry


def recover_stroked_text(page: PageData, *, enabled: bool = True, cache_dir: Optional[str] = None) -> Optional[int]:
    """Extraction hook: read the stroked text of ``page`` in place if :func:`needs_stroke_ocr`.

    Returns the number of spans added, or ``None`` if the page was left alone. Never
    raises: with OCR turned off or failing, the page gets the same warnings as an
    outlined-text page (``ocr_text.WARN_OCR_OFF`` / ``WARN_OCR_FAILED``).
    """
    cand = _candidate_segments(page)
    threshold = max(ocr_text.MIN_GLYPHS, ocr_text.GLYPHS_PER_TEXT_CHAR * _real_chars(page))
    if page.is_raster or ocr_text.needs_ocr(page) or len(cand) <= threshold:
        return None
    try:
        glyphs = stroke_glyphs(page, cand)
    except Exception:  # noqa: BLE001 - geometry trouble must not fail the page
        log.warning("page %d: grouping the stroked text failed", page.index, exc_info=True)
        return None
    if not needs_stroke_ocr(page, glyphs):
        return None
    if not enabled:
        if ocr_text.WARN_OCR_OFF not in page.warnings:
            page.warnings.append(ocr_text.WARN_OCR_OFF)
        return None
    try:
        return recover_page_strokes(page, glyphs, cache_dir)
    except Exception:  # noqa: BLE001 - a failed OCR must not fail the page
        log.warning("page %d: reading the stroked text failed", page.index, exc_info=True)
        if ocr_text.WARN_OCR_FAILED not in page.warnings:
            page.warnings.append(ocr_text.WARN_OCR_FAILED)
        return None


def recover_page_strokes(page: PageData, glyphs: Optional[StrokeGlyphs] = None,
                         cache_dir: Optional[str] = None) -> int:
    """Read the stroked text of ``page`` and add it (spans appended with fresh ids, reads
    overlapping real text dropped), remove the strokes it replaces and add
    ``ocr_text.WARN_OCR_USED``. Returns the number of spans added."""
    import time

    t0 = time.perf_counter()
    if glyphs is None:
        glyphs = stroke_glyphs(page)
    if glyphs is None:
        return 0
    spans, consumes = read_stroked_text(glyphs, cache_dir)
    before = len(page.texts)
    added = ocr_text.merge_spans(page, spans)
    new = page.texts[before:]
    kept = {(s.text, s.bbox) for s, c in zip(spans, consumes) if c}
    letters = {id(page.segments[i]) for i in _lettering_segments(glyphs).tolist()}  # after the reading
    removed = strip_text_strokes(page, glyphs, [t for t in new if (t.text, t.bbox) in kept])
    if removed and page.has_vector:
        # the letters counted as linework at extraction: a sheet with little else on it (a
        # riser diagram, a cover, a legend) is no vector drawing once they are text; the
        # lettering left unread (single characters) is not linework either
        from . import pdf_extract

        unread = sum(1 for sg in page.segments if id(sg) in letters)
        page.has_vector = linework(page) - unread >= pdf_extract.VECTOR_MIN_LINEWORK
    if ocr_text.WARN_OCR_USED not in page.warnings:
        page.warnings.append(ocr_text.WARN_OCR_USED)
    log.info("page %d: read %d stroked text spans by OCR (%d strokes removed) in %.1f s", page.index, added,
             removed, time.perf_counter() - t0)
    return added


# ------------------------------------------------------------------------ regions / mosaic


@dataclass
class _Region:
    box: BBox  # page pt, padded
    cap: float  # lettering height (pt)
    glyphs: np.ndarray  # glyph indices read in it
    chains: np.ndarray  # their chains (drawn in it)
    lone: bool  # only lone glyphs
    scale: float = 1.0  # px per pt
    origin: tuple[int, int] = (0, 0)  # placement in the mosaic (px)
    shape: tuple[int, int] = (0, 0)  # (h, w) px


def _regions(g: StrokeGlyphs) -> list[_Region]:
    """Text lines (and lone glyphs) of similar height near each other, as regions.

    Every glyph is read in one region: the glyphs of its lines, plus the glyphs in no line
    (punctuation, quote marks, a dash, letters the line grouping left out) whose center
    falls in a region's box, in the region of the closest lettering height.
    """
    sizes = _size(g.glyph_boxes)
    items: list[tuple[np.ndarray, bool]] = [(idx, False) for idx, _v in g.lines]
    items += [(np.array([k]), True) for k in g.lone.tolist()]
    if not items:
        return []
    boxes = np.asarray([(g.glyph_boxes[idx, 0].min(), g.glyph_boxes[idx, 1].min(),
                         g.glyph_boxes[idx, 2].max(), g.glyph_boxes[idx, 3].max()) for idx, _l in items])
    caps = np.asarray([_line_cap(sizes[idx]) for idx, _l in items])
    pad = REGION_LINK_EM * caps / 2.0
    grown = shapely.box(boxes[:, 0] - pad, boxes[:, 1] - pad, boxes[:, 2] + pad, boxes[:, 3] + pad)
    i, j = shapely.STRtree(grown).query(grown, predicate="intersects")
    ratio = np.maximum(caps[i], caps[j]) / np.maximum(1e-6, np.minimum(caps[i], caps[j]))
    keep = ratio <= REGION_HEIGHT_RATIO
    comp = _components(len(items), i[keep], j[keep])
    owner = np.full(len(g.glyph_boxes), -1)
    regions: list[_Region] = []
    for c in np.unique(comp):
        members = np.flatnonzero(comp == c)
        cap = float(np.median(caps[members]))
        m = REGION_PAD_EM * cap
        box = (float(boxes[members, 0].min() - m), float(boxes[members, 1].min() - m),
               float(boxes[members, 2].max() + m), float(boxes[members, 3].max() + m))
        owner[np.concatenate([items[k][0] for k in members])] = len(regions)
        regions.append(_Region(box, cap, np.zeros(0, dtype=int), np.zeros(0, dtype=int),
                               all(items[k][1] for k in members)))
    # glyphs in no line or lone item (punctuation, quote marks, a dash, the last digit of
    # "G0.0" after its point): to the region next to them of the closest lettering height,
    # whose box then grows over them; twice, so a glyph beyond a point is reached too
    rcaps = np.asarray([r.cap for r in regions])
    for _round in range(FREE_ROUNDS):
        free = np.flatnonzero((owner < 0) & (sizes <= CONSUME_SIZE_EM * rcaps.max()))
        if not len(free):
            break
        reach = FREE_REACH_EM * rcaps
        rb = np.asarray([r.box for r in regions], dtype=float)
        rboxes = shapely.box(rb[:, 0] - reach, rb[:, 1] - reach, rb[:, 2] + reach, rb[:, 3] + reach)
        gb = g.glyph_boxes[free]
        centers = shapely.points((gb[:, 0] + gb[:, 2]) / 2.0, (gb[:, 1] + gb[:, 3]) / 2.0)
        gi, ri = shapely.STRtree(rboxes).query(centers, predicate="within")
        fits = sizes[free[gi]] <= CONSUME_SIZE_EM * rcaps[ri]
        gi, ri = gi[fits], ri[fits]
        if not len(gi):
            break
        best: dict[int, int] = {}
        for a_, r_ in zip(gi.tolist(), ri.tolist()):
            gl = int(free[a_])
            if gl not in best or abs(math.log(rcaps[r_] / max(sizes[gl], 1e-6))) < \
                    abs(math.log(rcaps[best[gl]] / max(sizes[gl], 1e-6))):
                best[gl] = r_
        for gl, r_ in best.items():
            owner[gl] = r_
            r = regions[r_]
            m = REGION_PAD_EM * r.cap
            x0, y0, x1, y1 = g.glyph_boxes[gl]
            r.box = (min(r.box[0], x0 - m), min(r.box[1], y0 - m), max(r.box[2], x1 + m), max(r.box[3], y1 + m))
    chain_owner = np.where(g.chain_glyph >= 0, owner[np.maximum(g.chain_glyph, 0)], -1)
    for k, r in enumerate(regions):
        r.glyphs = np.flatnonzero(owner == k)
        r.chains = np.flatnonzero(chain_owner == k)
        if not r.lone:
            continue
        r.lone = len(r.glyphs) == 1  # a lone glyph with punctuation around it is no longer alone
    return regions


def _line_cap(sizes: np.ndarray) -> float:
    """Lettering height of a line: the median size of its tall glyphs (not - . ' ")."""
    tall = sizes[sizes >= 0.6 * sizes.max()]
    return float(np.median(tall))


def _layout(regions: list[_Region]) -> tuple[int, int]:
    """Scale every region and shelf-pack them into the mosaic; returns its (h, w)."""
    gap = int(math.ceil(MOSAIC_GAP_EM * TARGET_CAP_PX))
    side = int(math.ceil(MOSAIC_ROW_GAP_EM * TARGET_CAP_PX))
    for r in regions:
        r.scale = min(MAX_PX_PER_PT, max(MIN_PX_PER_PT, TARGET_CAP_PX / max(r.cap, 1e-6)))
        r.shape = (int(math.ceil((r.box[3] - r.box[1]) * r.scale)), int(math.ceil((r.box[2] - r.box[0]) * r.scale)))
    width = max([MOSAIC_WIDTH_PX] + [r.shape[1] + 2 * gap for r in regions])
    order = sorted(range(len(regions)), key=lambda k: (-regions[k].shape[0], regions[k].box[1], regions[k].box[0]))
    x = y = gap
    shelf = 0
    for k in order:
        r = regions[k]
        h, w = r.shape
        if x + w + gap > width:
            x, y, shelf = gap, y + shelf + gap, 0
        r.origin = (x, y)
        x += w + side
        shelf = max(shelf, h)
    return y + shelf + gap, width


def _render(g: StrokeGlyphs, regions: list[_Region], shape: tuple[int, int]) -> np.ndarray:
    """The mosaic: every region's strokes, thickened, black on white."""
    img = np.full(shape, 255, np.uint8)
    shift = 4
    k = 1 << shift
    by_chain = np.argsort(g.seg_chain, kind="stable")
    starts = np.searchsorted(g.seg_chain[by_chain], np.arange(len(g.chain_boxes) + 1))
    for r in regions:
        segs = np.concatenate([by_chain[starts[c]:starts[c + 1]] for c in r.chains]) if len(r.chains) else []
        if not len(segs):
            continue
        thick = _thickness(r)
        ox, oy = r.origin
        p = g.seg_xy[segs]
        q = np.empty_like(p)
        q[:, [0, 2]] = (p[:, [0, 2]] - r.box[0]) * r.scale + ox
        q[:, [1, 3]] = (p[:, [1, 3]] - r.box[1]) * r.scale + oy
        q = np.round(q * k).astype(np.int64)
        for x1, y1, x2, y2 in q.tolist():
            cv2.line(img, (x1, y1), (x2, y2), 0, thick, cv2.LINE_AA, shift)
    return img


def read_stroked_text(g: StrokeGlyphs, cache_dir: Optional[str] = None) -> tuple[list[TextSpan], list[bool]]:
    """OCR the text-like strokes (module docstring, 2-4): (spans in page space, whether
    each span may consume the strokes under it)."""
    regions = _regions(g)
    if not regions:
        return [], []
    shape = _layout(regions)
    img = _render(g, regions, shape)
    g.rendered = np.concatenate([r.glyphs for r in regions])
    # glyph boxes in mosaic px for the glyph-line pass (a lone glyph may be read alone)
    rows = []
    for r in regions:
        for gl in r.glyphs.tolist():
            b = g.glyph_boxes[gl]
            x0, y0 = (b[0] - r.box[0]) * r.scale + r.origin[0], (b[1] - r.box[1]) * r.scale + r.origin[1]
            x1, y1 = (b[2] - r.box[0]) * r.scale + r.origin[0], (b[3] - r.box[1]) * r.scale + r.origin[1]
            rows.append((x0, y0, x1, y1, ocr_text.SINGLE_GLYPH_MIN_SEGMENTS if r.lone else 0))
    glyph_px = np.asarray(rows, dtype=float).reshape(-1, 5)
    spans = ocr_text.read_page_image_cached(img, 1.0, glyph_px, cache_dir)
    spans = _reread_short(img, glyph_px, spans, cache_dir)
    rects = shapely.box(*np.asarray([(r.origin[0], r.origin[1], r.origin[0] + r.shape[1], r.origin[1] + r.shape[0])
                                     for r in regions], dtype=float).T)
    tree = shapely.STRtree(rects)
    out: list[TextSpan] = []
    consumes: list[bool] = []
    for s in spans:
        cx, cy = (s.bbox[0] + s.bbox[2]) / 2.0, (s.bbox[1] + s.bbox[3]) / 2.0
        hit = tree.query(shapely.points(cx, cy), predicate="within")
        if not len(hit):
            continue
        r = regions[int(hit[0])]
        single = len(s.text.replace(" ", "")) == 1
        if single and (s.text not in _LONE_TEXT or r.cap > LONE_SIZE_RANGE[1] * g.cap):
            continue  # one "letter" read off a symbol or a piece of linework
        if r.lone and not single:
            continue
        out.append(_measured(_to_page(s, r, len(out)), g, r))
        consumes.append(not single)  # a one-letter read is too weak to erase linework with
    # ... and so is a weak read (short, or one character repeated) at a height no other
    # text on the sheet is lettered at (a row of valve symbols read as "88" or "XXXX"):
    # drawings use a few lettering heights, symbols come in any size
    chars = np.asarray([sum(ch.isalnum() for ch in t.text) for t in out])
    sizes = np.asarray([t.size for t in out], dtype=float)
    long_ = ~np.asarray([weak_read(t.text) for t in out], dtype=bool)
    for k in np.flatnonzero(~long_ & np.asarray(consumes, dtype=bool)):
        near = long_ & (sizes >= sizes[k] / COMMON_HEIGHT_RATIO) & (sizes <= sizes[k] * COMMON_HEIGHT_RATIO)
        if chars[near].sum() < COMMON_HEIGHT_CHARS:
            consumes[k] = False
    return out, consumes


def weak_read(text: str) -> bool:
    """A read too weak to take linework on its own: fewer than :data:`SHORT_READ_CHARS`
    letters / digits, or one character repeated (a column of valve symbols reads "XXXX")."""
    alnum = [ch for ch in text if ch.isalnum()]
    return len(alnum) < SHORT_READ_CHARS or len(set(alnum)) == 1


def _reread_short(img: np.ndarray, glyph_px: np.ndarray, spans: list[TextSpan],
                  cache_dir: Optional[str]) -> list[TextSpan]:
    """Read again, without the text detector, the reads that have fewer letters than the
    letter-sized glyphs under them.

    The detector boxes short words badly (``CO`` in a tag read as ``8``), while the glyphs
    under a read are known from the geometry: such a read is replaced by a direct
    recognition of its glyphs as a line (``ocr_text.read_glyph_lines``) when that one
    has more letters.
    """
    if not spans or not len(glyph_px):
        return spans
    sizes = np.maximum(glyph_px[:, 2] - glyph_px[:, 0], glyph_px[:, 3] - glyph_px[:, 1])
    tall = sizes >= 0.6 * TARGET_CAP_PX
    centers = shapely.points((glyph_px[:, 0] + glyph_px[:, 2]) / 2.0, (glyph_px[:, 1] + glyph_px[:, 3]) / 2.0)
    boxes = shapely.box(*np.asarray([s.bbox for s in spans], dtype=float).T)
    gi, si = shapely.STRtree(boxes).query(centers, predicate="within")
    keep = tall[gi]
    gi, si = gi[keep], si[keep]
    out, redo = list(spans), []
    for k, s in enumerate(spans):
        under = gi[si == k]
        if 0 < sum(ch.isalnum() for ch in s.text) < len(under):
            redo.append((k, under))
    if not redo:
        return spans
    sel = np.unique(np.concatenate([u for _k, u in redo]))
    again = ocr_text.read_glyph_lines(img, 1.0, glyph_px[sel, :4], cache_dir=cache_dir)
    if not again:
        return spans
    abox = shapely.box(*np.asarray([a.bbox for a in again], dtype=float).T)
    for k, under in redo:
        hit = shapely.STRtree(abox).query(boxes[k], predicate="intersects")
        best = max((again[int(h)] for h in hit), key=lambda a: sum(ch.isalnum() for ch in a.text), default=None)
        if best is not None and sum(ch.isalnum() for ch in best.text) > sum(ch.isalnum() for ch in spans[k].text):
            out[k] = best
    return out


def _to_page(s: TextSpan, r: _Region, index: int) -> TextSpan:
    """A span read in the mosaic, in page space. The rendered stroke is thicker than the
    drawn one: half of it on each side of the letters is taken off the size and length."""
    thick = _thickness(r)
    cap = max(1.0, s.size * ocr_text.CAP_HEIGHT_EM - thick)
    size = cap / ocr_text.CAP_HEIGHT_EM
    cx, cy = (s.bbox[0] + s.bbox[2]) / 2.0, (s.bbox[1] + s.bbox[3]) / 2.0
    hw, hh = (s.bbox[2] - s.bbox[0]) / 2.0, (s.bbox[3] - s.bbox[1]) / 2.0
    across = (s.size - size) * ocr_text.BOX_HEIGHT_EM / 2.0
    a = math.radians(s.angle)
    ca, sa = abs(math.cos(a)), abs(math.sin(a))
    hw = max(0.5, hw - ca * thick / 2.0 - sa * across)
    hh = max(0.5, hh - sa * thick / 2.0 - ca * across)
    ox, oy = r.origin
    x0, y0 = (cx - hw - ox) / r.scale + r.box[0], (cy - hh - oy) / r.scale + r.box[1]
    x1, y1 = (cx + hw - ox) / r.scale + r.box[0], (cy + hh - oy) / r.scale + r.box[1]
    return TextSpan(id=index, text=s.text, bbox=(round(x0, 3), round(y0, 3), round(x1, 3), round(y1, 3)),
                    size=round(size / r.scale, 3), angle=s.angle, font=ocr_text.FONT)


def _measured(t: TextSpan, g: StrokeGlyphs, r: _Region) -> TextSpan:
    """``t`` with its size taken from the drawn letters under it (their height is the cap
    height; the OCR measures the thickened, anti-aliased render) and its box made
    :data:`ocr_text.BOX_HEIGHT_EM` sizes high across the text around the same center."""
    if not len(r.glyphs):
        return t
    gb = g.glyph_boxes[r.glyphs]
    cx, cy = (gb[:, 0] + gb[:, 2]) / 2.0, (gb[:, 1] + gb[:, 3]) / 2.0
    x0, y0, x1, y1 = t.bbox
    inside = (cx >= x0) & (cx <= x1) & (cy >= y0) & (cy <= y1)
    if not inside.any():
        return t
    sizes = _size(gb[inside])
    cap = float(np.median(sizes[sizes >= 0.6 * sizes.max()]))
    size = cap / ocr_text.CAP_HEIGHT_EM
    half = ocr_text.BOX_HEIGHT_EM * size / 2.0
    a = math.radians(t.angle)
    ca, sa = abs(math.cos(a)), abs(math.sin(a))
    mx, my = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    if ca >= sa:  # reads along x: the box's height is across the text
        hw, hh = (x1 - x0) / 2.0, half if sa < 1e-6 else max(half, (y1 - y0) / 2.0)
    else:
        hw, hh = half if ca < 1e-6 else max(half, (x1 - x0) / 2.0), (y1 - y0) / 2.0
    return TextSpan(id=t.id, text=t.text, bbox=(round(mx - hw, 3), round(my - hh, 3), round(mx + hw, 3),
                                                 round(my + hh, 3)), size=round(size, 3), angle=t.angle, font=t.font)


def _thickness(r: _Region) -> int:
    return max(1, int(round(STROKE_EM * r.cap * r.scale)))


# ------------------------------------------------------------------------ consume strokes


def strip_text_strokes(page: PageData, g: StrokeGlyphs, spans: Sequence[TextSpan]) -> int:
    """Remove the stroke chains that ``spans`` were read from (module docstring, 5).

    A weak read (:func:`weak_read`: a tag, a room number) takes its strokes only when they
    are drawn with the pens of the sheet's other reads: a sheet letters with a few pens, and a symbol misread as "IX" is drawn with its
    own. Returns the number of segments removed. Path and segment ids are renumbered (they
    stay list indices); a path keeps its other segments and its box shrinks to them."""
    if not spans or not len(g.chain_boxes):
        return 0
    boxes = g.chain_boxes
    centers = shapely.points((boxes[:, 0] + boxes[:, 2]) / 2.0, (boxes[:, 1] + boxes[:, 3]) / 2.0)
    grown = [ocr_text._grow(t.bbox, STRIP_MARGIN_EM * t.size) for t in spans]
    tree = shapely.STRtree(shapely.box(*np.asarray(grown, dtype=float).T))
    chain_i, span_i = tree.query(centers, predicate="within")
    caps = np.asarray([t.size * ocr_text.CAP_HEIGHT_EM for t in spans], dtype=float)
    ok = (_size(boxes[chain_i]) <= CONSUME_SIZE_EM * caps[span_i]) & (g.chain_glyph[chain_i] >= 0)  # frames stay
    chain_i, span_i = chain_i[ok], span_i[ok]
    if not len(chain_i):
        return 0
    # pens of each chain (the styles of its segments)
    order = np.argsort(g.seg_chain, kind="stable")
    starts = np.searchsorted(g.seg_chain[order], np.arange(len(boxes) + 1))

    def pens(c: int) -> set[str]:
        return {page.segments[int(g.seg_ids[k])].style for k in order[starts[c]:starts[c + 1]]}

    short = np.asarray([weak_read(t.text) for t in spans], dtype=bool)
    lettering: set[str] = set()
    for c in np.unique(chain_i[~short[span_i]]).tolist():
        lettering |= pens(c)
    by_span: dict[int, list[int]] = {}
    for c, k in zip(chain_i.tolist(), span_i.tolist()):
        by_span.setdefault(k, []).append(c)
    drop_chains: list[int] = []
    for k, chains in by_span.items():
        if short[k] and not all(pens(c) <= lettering for c in chains):
            continue
        drop_chains += chains
    if not drop_chains:
        return 0
    drop = set(g.seg_ids[np.isin(g.seg_chain, np.unique(drop_chains))].tolist())
    return drop_segments(page, drop)


def _lettering_segments(g: StrokeGlyphs) -> np.ndarray:
    """Page segment ids of the glyphs drawn for the OCR (the sheet's lettering)."""
    letters = np.zeros(len(g.glyph_boxes), dtype=bool)
    letters[g.rendered] = True
    seg_glyph = g.chain_glyph[g.seg_chain]
    return g.seg_ids[(seg_glyph >= 0) & letters[np.maximum(seg_glyph, 0)]]


def linework(page: PageData) -> int:
    """``pdf_extract``'s measure of a page's linework, recomputed from its geometry: stroked
    straight segments plus original Bezier curves, a sheet-border rectangle left out."""
    from . import pdf_extract

    total = 0
    for p in page.paths:
        if not p.style or p.style.startswith("fill|") or not p.seg_ids:
            continue
        n = len(p.seg_ids)
        x0, y0, x1, y1 = p.bbox
        if (n <= pdf_extract.BORDER_MAX_SEGMENTS and x1 - x0 >= pdf_extract.BORDER_MIN_SPAN * page.width
                and y1 - y0 >= pdf_extract.BORDER_MIN_SPAN * page.height):
            continue
        pieces = sum(1 for i in p.seg_ids if page.segments[i].curve)
        total += n - pieces + p.n_curves
    return total


def drop_segments(page: PageData, drop: set[int]) -> int:
    """Remove segments ``drop`` from the page geometry; paths left empty go too."""
    if not drop:
        return 0
    paths, segments = [], []
    for p in page.paths:
        keep = [sid for sid in p.seg_ids if sid not in drop]
        if p.seg_ids and not keep:
            continue
        start = len(segments)
        for sid in keep:
            sg = page.segments[sid]
            sg.id, sg.path_id = len(segments), len(paths)
            segments.append(sg)
        if len(keep) != len(p.seg_ids):
            xs = [v for sg in segments[start:] for v in (sg.x1, sg.x2)]
            ys = [v for sg in segments[start:] for v in (sg.y1, sg.y2)]
            p.bbox = (min(xs), min(ys), max(xs), max(ys))
        p.id, p.seg_ids = len(paths), list(range(start, len(segments)))
        paths.append(p)
    removed = len(page.segments) - len(segments)
    page.paths, page.segments = paths, segments
    used = {sg.style for sg in segments} | {p.style for p in paths if p.style}
    page.styles = {k: v for k, v in page.styles.items() if k in used}
    return removed
