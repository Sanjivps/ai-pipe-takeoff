"""Raster front-end: scanned / image-only drawing pages -> the vector ``PageData`` contract.

A scanned set (or a set flattened to images) has no linework and no text layer, so the
vector detectors have nothing to read. This module traces the page image into the same
data a CAD export provides, so ``labels``, ``legend``, ``fixtures``, ``scale_views`` and
``pipe_network`` run on it unchanged:

* ``texts``    - local OCR (:func:`app.pipeline.ocr_text.read_page_image`), font "OCR";
* ``segments`` - straight strokes at 0 / 90 / 45 / 135 and the isometric 30 / 60 / 120 /
  150 degree directions, one :class:`VPath` per stroke;
* ``paths``    - small closed shapes (tag ovals, circles, hexagons) as closed curved
  paths, so fixture-tag enclosures and riser circles are found;
* ``styles``   - one pen per (measured stroke weight class, tone class, dash class),
  in the ``pdf_extract`` style-key format (``w0.70|#000000|6 3|``).

The orchestrator runs it as a page hook (``ocr_text.PageReader``, on worker processes)
for pages ``pdf_extract`` flags ``is_raster``; a traced page keeps ``is_raster`` and gets
``has_vector`` (:func:`is_traced`), is analyzed through :func:`as_vector`, and its
detections go through :func:`adjust_analysis` (and :func:`add_detected_symbols` when a
trained ``symbol_detector`` is installed).

Every coordinate is display space (PDF points, y down), like the rest of the pipeline.

How (:func:`trace_image`)
-------------------------
1. **Image.** The page is rendered at its native scan resolution (capped, so memory
   stays bounded); scans below :data:`OCR_MIN_DPI` are upsampled 2x for OCR only.
2. **Ink.** The background (paper tone, uneven scan lighting) is estimated with a large
   max filter and every pixel gets a *darkness* 0..1 relative to it (adaptive
   binarization): ink is darkness >= :data:`INK_DARKNESS`. Specks are dropped.
3. **Text.** OCR spans are read from the (upsampled) image and repaired where a
   low-resolution scan predictably loses marks (:func:`repair_label_text`: ``3W`` ->
   ``3"W``, ``34"CW`` -> ``3/4"CW``; :func:`repair_scale_text`: ``1/8" = 1-0°``); ink
   blobs lying inside a span box are erased, so letters do not become strokes. Labels
   touching a line keep that line. After tracing, the breaks between collinear dashed
   strokes are read directly (labels inlaid in vent lines, which the detector misses).
4. **Closed shapes.** Holes of the ink (``findContours`` with the two-level hierarchy)
   of symbol size that are convex and not axis-aligned rectangles become closed paths
   (ovals, circles, hexagons); their ring is erased from the stroke mask. Rectangles
   are left to the stroke tracer (their sides are ordinary strokes).
5. **Deskew.** The dominant angle of the long lines is found by a projection profile
   search and the stroke mask is straightened before tracing (coordinates are mapped
   back, so they match the page image the estimator sees).
6. **Strokes.** For every direction the mask is turned so that direction is horizontal,
   opened with a horizontal line kernel (morphological orientation filter), thinned to
   its centre line column by column, and each 8-connected centre line becomes one
   straight stroke (least-squares fit); a piece that slopes or bows across its own length
   (a stretch of a fixture bowl, a door swing, a shallow leader) is not one, judged in sheet
   units: a long piece bent gently by a wavy scan is kept, and a slanted piece starting at a
   pipe label is that label's leader (annotation). Every
   direction runs on the full mask (crossings
   and tees need both); the short horizontal / vertical steps of a thin diagonal's
   staircase are then dropped. The sheet border is dropped too.
7. **Merge + dashes.** Collinear pieces are merged across small breaks; regular chains of
   short pieces become one *dashed* stroke whose dash class (short / medium / long /
   dash-dot) goes into its style, like a vector PDF's dashed pen.
8. **Weight + tone.** Across every stroke the darkness profile is integrated: the
   integral is the stroke's *ink width* (width x darkness, in pt; anti-aliasing and JPEG
   blur do not change it) and the peak its tone. The page's pens are found from the
   length-weighted histogram of ink widths (:class:`PenClasses`: one class per peak,
   boundaries in the valleys), so walls, thin pipes and heavy mains separate as far as
   the scan resolves them; very faint strokes get a light gray tone (``pipe_styles``
   treats light gray as background).
9. **Background.** Strokes that are building or sheet linework rather than pipe get a
   non-pipe layer in their style key (:func:`tag_background`: grid lines leaving a grid
   bubble, wall double lines, duct sides with a size callout, closed outlines of fixtures /
   equipment / boxes, title bars under words; small closed shapes are symbols). At scan
   resolution these are drawn with pens that measure like thin pipe, so the pen classes
   alone take them for pipe (set_raster: +94 % LF before, about +0 % after). Strokes a pipe
   label annotates, and their collinear continuation, are never tagged: the nearest stroke
   beside the label, or for a label on a leader the stroke the leader lands on. A wall's two
   faces are each other's closest pen (a pipe along a wall is not its other face), a face
   under a grid line still partners the other face, strokes drawn to a tag are leaders,
   scalloped revision-cloud edges are not dashed pens (nor, unless labelled, dashed lines
   crowded by other linework), text centred inside a double line names neither face, and a
   heavy solid run on a grid axis is not the grid.
10. **Fragments.** After detection (:func:`adjust_analysis`), short unlabelled solid runs
   joined to nothing that is pipe (the pieces of a symbol, a letter, a leader) and stubs
   shorter than a fixture connection are dropped (:func:`drop_fragments`).

Confidence: everything traced from an image is less certain than vector geometry. The
page gets :data:`WARN_RASTER_TRACED` and :func:`adjust_analysis` caps the confidence of
the detections so the review screen flags every one of them.

Limits (honest): at ~170 dpi, 3/32" CAD text printed half size is ~5 px tall. Labels
are read well enough to size most runs, but pens that differ only by color (cold / hot
water, gas) collapse into one weight class, curved fixture outlines that do not close
still pass for pipe, short hot / cold branch pairs can be taken for wall stubs, and
dimension strings are rarely readable, so scales come from the notes (and a
half-size print's note must be checked by calibrating). Results are an AI draft that the
estimator checks; see docs/SCANNED.md for measured numbers.

Cost: OCR dominates (~15-25 s for a 11x17 sheet at 340 dpi on an idle laptop CPU);
tracing takes a few seconds. Memory: one page image at the scan resolution plus the 2x
OCR image (about 60 MB for 11x17 at 170 dpi), bounded by :data:`MAX_WORK_PIXELS`.
"""
from __future__ import annotations

import logging
import math
import re
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Optional, Sequence

import cv2
import numpy as np
import shapely

from .types import BBox, PageData, Segment, Style, TextSpan, VPath

log = logging.getLogger(__name__)

# ----------------------------------------------------------------------------- tunables

#: Strokes are traced at the scan's native resolution, but never above this (bounds memory).
LINE_DPI_MAX = 300
#: Resolution assumed when the native resolution of the page image cannot be read.
DEFAULT_DPI = 200
#: Scans below this resolution are upsampled 2x for OCR (170 dpi -> 340 dpi).
OCR_MIN_DPI = 250
#: Upper bound on the pixels of any working image (tracing or OCR).
MAX_WORK_PIXELS = 60_000_000
#: Darkness (0 = paper, 1 = black) from which a pixel is ink.
INK_DARKNESS = 0.25
#: Ink blobs smaller than this (px at the tracing resolution) are scan noise.
SPECK_PX = 3
#: Background window (pt): wider than any stroke or letter.
BACKGROUND_PT = 14.0
#: Minimum stroke length (pt) kept by the orientation filters: horizontal / vertical
#: (short enough for vent dashes), and the diagonal directions (longer: hatching,
#: letters and curves produce short diagonal pieces).
MIN_STROKE_PT = 1.6
MIN_DIAGONAL_PT = 4.0
#: Strokes thicker than this (pt, binary thickness) are fills / solid areas, not lines.
MAX_STROKE_PT = 3.0
#: Directions traced (degrees counter-clockwise from +x on screen), in two rounds.
AXIS_ANGLES = (0.0, 90.0)
DIAGONAL_ANGLES = (45.0, 135.0, 30.0, 150.0, 60.0, 120.0)
#: Collinear pieces: same line when their offsets differ by at most this (pt) ...
COLLINEAR_PT = 0.6
#: ... and one solid stroke across breaks up to this (pt).
SOLID_GAP_PT = 0.9
#: Dashed chains: pieces at most DASH_MAX_PT long, gaps between DASH_GAP_MIN_PT and
#: DASH_GAP_MAX_PT, at least DASH_MIN_PIECES of them.
DASH_MAX_PT = 14.0
DASH_GAP_MIN_PT = 0.6
DASH_GAP_MAX_PT = 6.0
DASH_MIN_PIECES = 3
#: A lone stroke shorter than this many text cap heights is a letter / tick remnant.
MIN_LONE_CAPS = 1.1
#: Ink-width classes (pt): (upper bound, class width). The class is the style width.
WIDTH_CLASSES: tuple[tuple[float, float], ...] = (
    (0.20, 0.15), (0.34, 0.25), (0.50, 0.35), (0.75, 0.50), (1.10, 0.70), (1.60, 1.00), (99.0, 1.40),
)
#: Tone classes from the peak darkness across a stroke: ink, and light gray (screened
#: background linework, which ``pipe_styles`` treats as background). Finer tone classes
#: split one pen at random on a scan: blur and JPEG move a thin line's peak a lot.
TONE_LIGHT = 0.3
TONE_COLORS = ("#000000", "#a0a0a0")
#: Adaptive width classes: the length-weighted histogram of log(ink width) in bins of this
#: size, smoothed; peaks holding at least PEN_MIN_SHARE of the linework are pens, and a
#: valley no higher than PEN_VALLEY x the lower neighbouring peak separates two pens.
PEN_BIN = 0.05
PEN_MIN_SHARE = 0.01
PEN_VALLEY = 0.5
#: Closed shapes (symbol size): sides between these (pt) ...
SHAPE_MIN_PT = 2.0
SHAPE_MAX_PT = 40.0
#: ... and at least this convex (area / hull area) ...
SHAPE_MIN_SOLIDITY = 0.88
#: ... with at most this many strokes leaving the ring (measured this far, pt, outside it).
SHAPE_MAX_EXITS = 2
#: Holes at most this many cap heights across and about as wide as high are circles.
SMALL_ROUND_CAPS = 1.6
SHAPE_EXIT_PT = 0.8
#: OCR span boxes are grown by this many font sizes when erasing their letters.
TEXT_ERASE_EM = 0.25
#: Detections on traced pages: confidence = min(cap, confidence x factor) (below the
#: review screen's low-confidence bar of 0.6, so every one is flagged for review).
CONFIDENCE_FACTOR = 0.8
CONFIDENCE_CAP = 0.55

# Page warning (``PageData.warnings``) - shown on the sheet. Keep the first sentence: the
# frontend and docs quote it.
WARN_RASTER_TRACED = ("Detected from a scanned image — check sizes and runs. Pipes, labels and tags were traced "
                      "from the picture, so every item is flagged for review.")
WARN_RASTER_FAILED = ("This scanned sheet could not be traced automatically. Calibrate the scale and take it "
                      "off with the manual tools.")
WARN_RASTER_EMPTY = ("Too little linework was found on this scanned sheet to trace it automatically. "
                     "Take it off with the manual tools.")

#: A traced page needs at least this many strokes to be analyzed (``has_vector``).
MIN_TRACED_SEGMENTS = 60

FONT = "OCR"

#: Text readers: ``ocr(image, px_per_pt)`` and ``glyph_ocr(image, px_per_pt, boxes, cap)``.
OcrFn = Optional[Callable[[np.ndarray, float], list[TextSpan]]]
GlyphOcrFn = Optional[Callable[[np.ndarray, float, np.ndarray, float], list[TextSpan]]]


@dataclass
class TraceStats:
    """What :func:`trace_image` found (logged; returned for tests and benchmarks)."""

    dpi: float = 0.0
    ocr_dpi: float = 0.0
    skew_deg: float = 0.0
    texts: int = 0
    segments: int = 0
    dashed: int = 0
    shapes: int = 0
    glyph_texts: int = 0
    background: dict[str, int] = field(default_factory=dict)  # strokes per background layer
    seconds: dict[str, float] = field(default_factory=dict)


@dataclass
class TraceResult:
    styles: dict[str, Style]
    paths: list[VPath]
    segments: list[Segment]
    texts: list[TextSpan]
    stats: TraceStats


# ------------------------------------------------------------------------- page entry


def is_traced(page: Any) -> bool:
    """Whether ``page`` is a scanned page this module traced (linework recovered)."""
    return bool(getattr(page, "is_raster", False) and getattr(page, "has_vector", False))


def as_vector(page: PageData) -> PageData:
    """A shallow view of a traced page that the vector detectors accept (``is_raster`` off)."""
    if not is_traced(page):
        return page
    from dataclasses import replace

    return replace(page, is_raster=False)


def trace_raster_page(
    pdf_path: str,
    page: PageData,
    *,
    enabled: bool = True,
    ocr: OcrFn = None,
    glyph_ocr: GlyphOcrFn = None,
) -> Optional[TraceStats]:
    """Extraction hook: trace scanned page ``page`` of ``pdf_path`` in place.

    Fills ``styles`` / ``paths`` / ``segments`` / ``texts``, sets ``has_vector`` when
    enough linework was found (``is_raster`` stays set: the sheet is still a scan) and
    adds :data:`WARN_RASTER_TRACED`. Returns the stats, or ``None`` when the page is not
    a scan (no placed image) or tracing is off. Never raises: a failure leaves the page a
    plain scan (with :data:`WARN_RASTER_FAILED`).
    """
    if not page.is_raster or not enabled:
        return None
    try:
        t0 = time.perf_counter()
        has_image, native = scan_info(pdf_path, page.index)
        if not has_image:
            return None  # flagged raster without an image to trace (nothing to do)
        dpi = line_dpi_for(native, page.width, page.height)
        gray, dpi = load_page_image(pdf_path, page, dpi=dpi)
        result = trace_image(gray, page.width, page.height, dpi=dpi, ocr=ocr, glyph_ocr=glyph_ocr)
        del gray
    except Exception:  # noqa: BLE001 - a failed trace must not fail the page
        log.warning("page %d: tracing the scanned image failed", page.index, exc_info=True)
        _warn(page, WARN_RASTER_FAILED)
        return None
    apply_trace(page, result)
    result.stats.seconds["total"] = round(time.perf_counter() - t0, 2)
    log.info("page %d: traced %d strokes (%d dashed), %d shapes, %d texts at %.0f dpi in %.1fs %s",
             page.index, result.stats.segments, result.stats.dashed, result.stats.shapes, result.stats.texts,
             result.stats.dpi, time.perf_counter() - t0, result.stats.seconds)
    return result.stats


def apply_trace(page: PageData, result: TraceResult) -> None:
    """Install a trace into ``page`` (in place) and set its flags / warning."""
    page.styles = result.styles
    page.paths = result.paths
    page.segments = result.segments
    next_id = max((t.id for t in page.texts), default=-1) + 1
    page.texts = [*page.texts, *(TextSpan(id=next_id + i, text=t.text, bbox=t.bbox, size=t.size, angle=t.angle,
                                          font=t.font) for i, t in enumerate(result.texts))]
    page.has_vector = len(result.segments) >= MIN_TRACED_SEGMENTS
    _warn(page, WARN_RASTER_TRACED if page.has_vector else WARN_RASTER_EMPTY)


def _warn(page: PageData, message: str) -> None:
    if message not in page.warnings:
        page.warnings.append(message)


def adjust_analysis(analysis: Any) -> Any:
    """Drop traced fragments (:func:`drop_fragments`) and lower the confidence of every
    detection on a traced sheet (in place; returns it)."""
    try:
        drop_fragments(analysis)
    except Exception:  # noqa: BLE001 - a cleanup step must not fail the sheet
        log.warning("dropping traced fragments failed", exc_info=True)
    for item in [*getattr(analysis, "pipes", []), *getattr(analysis, "fittings", []),
                 *getattr(analysis, "fixtures", [])]:
        try:
            item.confidence = round(min(CONFIDENCE_CAP, float(item.confidence) * CONFIDENCE_FACTOR), 3)
        except (AttributeError, TypeError, ValueError):
            continue
    warnings = getattr(analysis, "warnings", None)
    if isinstance(warnings, list) and WARN_RASTER_TRACED not in warnings:
        warnings.insert(0, WARN_RASTER_TRACED)
    return analysis


#: Fragments (:func:`drop_fragments`): an unlabelled solid run shorter than this (ft) with
#: neither end on another pipe, or shorter than the second value with one end on one.
FRAGMENT_FT = (3.0, 1.0)
#: An end within this distance (pt) of another pipe is joined to it.
FRAGMENT_JOIN_PT = 1.5


def drop_fragments(analysis: Any) -> int:
    """Remove the short pieces of traced linework that are not part of the piping (in place).

    On a scan, symbols, letters, leaders and fixture outlines leave short straight strokes
    behind that pass every pen test. A real pipe run is named by a label (or takes its size
    from the run it joins) and joins the piping network; a short solid run that has no size,
    joins nothing (or joins at one end and is shorter than a fixture connection), is such a
    fragment. Dashed runs are left alone (vent pieces between their labels). The fittings
    found at a removed run's points go with it. Returns the number of runs removed.
    """
    pipes = list(getattr(analysis, "pipes", None) or [])
    if len(pipes) < 2:
        return 0
    views = {v.id: v for v in getattr(analysis, "views", None) or []}
    default_ppf = getattr(getattr(analysis, "scale", None), "pts_per_ft", None)
    lines = [shapely.LineString(p.points) if len(p.points) >= 2 else None for p in pipes]
    tree = shapely.STRtree([g if g is not None else shapely.Point(0, 0) for g in lines])
    n = len(pipes)
    loose = np.zeros(n, dtype=bool)  # no size, no label, solid
    stub = np.zeros(n, dtype=bool)  # no label, solid
    length_ft = np.zeros(n)
    for k, p in enumerate(pipes):
        v = views.get(p.view_id)
        ppf = (v.scale.pts_per_ft if v is not None and v.scale.pts_per_ft else None) or default_ppf
        if lines[k] is None or not ppf:
            continue
        length_ft[k] = lines[k].length / ppf
        stub[k] = not p.label_ids and not _dashed(p.style)
        loose[k] = stub[k] and p.size_in is None
    # runs joined end to anything; a group of loose runs joined only to each other (the
    # pieces of one symbol) is judged as a whole
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    fixtures = [shapely.box(*f.bbox).buffer(2.0 * FRAGMENT_JOIN_PT) for f in getattr(analysis, "fixtures", None) or []
                if getattr(f, "bbox", None) and len(f.bbox) == 4]
    joined = np.zeros(n, dtype=int)
    for k, p in enumerate(pipes):
        if lines[k] is None:
            continue
        for end in (p.points[0], p.points[-1]):
            near = [j for j in tree.query(shapely.Point(end), predicate="dwithin", distance=FRAGMENT_JOIN_PT).tolist()
                    if j != k and lines[j] is not None]
            joined[k] += bool(near)
            for j in near:
                parent[find(k)] = find(j)
            if not near and p.size_in is not None and any(fx.contains(shapely.Point(end)) for fx in fixtures):
                stub[k] = False  # a sized branch ending at a fixture is its connection
        if p.size_in is not None and _orthogonal(p.points):
            stub[k] = False  # a sized square branch is a fixture connection (its fixture may be unread)
    groups: dict[int, list[int]] = {}
    for k in range(n):
        groups.setdefault(find(k), []).append(k)
    drop: list[int] = []
    for members in groups.values():
        if all(loose[members]) and length_ft[members].sum() < FRAGMENT_FT[0]:
            drop += members  # a group joined to nothing that is pipe
        else:
            # a stub off the network shorter than a fixture connection, named by no label of
            # its own (a size taken from the run it joins does not make it pipe)
            drop += [k for k in members if stub[k] and joined[k] == 1 and length_ft[k] < FRAGMENT_FT[1]
                     and len(members) > 1]
    if not drop:
        return 0
    from app.systems import COMPONENT_TYPES, RISER_TYPE

    gone = shapely.MultiPoint([pt for k in drop for pt in pipes[k].points])
    keep_types = {*COMPONENT_TYPES, RISER_TYPE}
    analysis.fittings = [f for f in analysis.fittings if f.type in keep_types
                         or shapely.distance(gone, shapely.Point(f.x, f.y)) > FRAGMENT_JOIN_PT]
    dropped = set(drop)
    analysis.pipes = [p for k, p in enumerate(pipes) if k not in dropped]
    return len(drop)


def _orthogonal(points: Sequence[Sequence[float]]) -> bool:
    """Every leg of the polyline is horizontal or vertical (within 2 degrees)."""
    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        a = math.degrees(math.atan2(abs(y2 - y1), abs(x2 - x1)))
        if 2.0 < a < 88.0:
            return False
    return True


def _dashed(style: Optional[str]) -> bool:
    parts = (style or "").split("|")
    return len(parts) > 2 and bool(parts[2])


# ------------------------------------------------------------------- symbol detector

#: Detections below this score are ignored; a detection overlapping an existing item by
#: this share of the smaller box is that item.
SYMBOL_MIN_SCORE = 0.5
SYMBOL_SAME_ITEM = 0.3


def _symbol_detector() -> Any:
    """The trained symbol detector module (``symbol_detector``), or None when not installed."""
    import importlib

    try:
        mod = importlib.import_module(f"{__package__}.symbol_detector")
    except ImportError:
        return None
    return mod if callable(getattr(mod, "detect_symbols", None)) else None


#: Meta marker of a detector suggestion (``meta["suggestion"]``): stored with source
#: ``"detector"``, flagged for review and left out of the takeoff until an estimator accepts it.
SUGGESTION = "detector"


def add_detected_symbols(analysis: Any, image_path: str, page: PageData, *, suggest: bool = True) -> int:
    """Add a trained detector's fixtures / inline components to a traced sheet's analysis.

    Calls ``symbol_detector.detect_symbols(image_path, page) -> [{bbox_pt, type, score}]``
    when that module exists (and has a model: it returns ``[]`` otherwise). Fixture types
    become :class:`~app.pipeline.types.DetectedFixture`; fitting / valve types become
    fittings on the nearest traced pipe, taking its system and size. Detections duplicating
    an item found from tags or the legend are skipped.

    With ``suggest`` (the default; ``DETECTOR_AUTO_COUNT`` off) every find is a *suggestion*:
    ``meta["suggestion"] = "detector"`` (persisted with source ``"detector"``), confidence
    at most :data:`CONFIDENCE_CAP`, flagged for review and not counted in the takeoff until
    an estimator accepts it. Without it the finds are ordinary (low-confidence) detections
    (fixtures ``source="symbol"``). Returns the number of items added; never raises for a
    missing or failing detector.
    """
    det = _symbol_detector()
    if det is None:
        return 0
    try:
        found = list(det.detect_symbols(image_path, page) or [])
    except Exception:  # noqa: BLE001 - an optional assist must not fail the sheet
        log.warning("page %d: the symbol detector failed", page.index, exc_info=True)
        return 0
    from app.systems import FITTING_TYPES, FIXTURE_TYPES

    from .types import DetectedFitting, DetectedFixture

    added = 0
    taken = [tuple(f.bbox) for f in analysis.fixtures]
    for d in found:
        try:
            bbox = tuple(float(v) for v in d["bbox_pt"])
            kind, score = str(d["type"]), float(d.get("score", 0.0))
        except (KeyError, TypeError, ValueError):
            continue
        if len(bbox) != 4 or score < SYMBOL_MIN_SCORE:
            continue
        if any(_overlap(bbox, t) >= SYMBOL_SAME_ITEM for t in taken):
            continue
        conf = round(min(score, CONFIDENCE_CAP) if suggest else score, 3)
        meta = {"suggestion": SUGGESTION, "score": round(score, 3)} if suggest else {"score": round(score, 3)}
        if kind in FIXTURE_TYPES:
            analysis.fixtures.append(DetectedFixture(bbox=bbox, type=kind, confidence=conf,
                                                     source="detector" if suggest else "symbol", meta=meta))
        elif kind in FITTING_TYPES:
            cx, cy = (bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0
            pipe = _nearest_pipe(analysis.pipes, cx, cy, max(bbox[2] - bbox[0], bbox[3] - bbox[1]))
            if pipe is None:
                continue  # an inline component off every traced pipe is not trusted
            analysis.fittings.append(DetectedFitting(x=cx, y=cy, type=kind, system=pipe.system, size_in=pipe.size_in,
                                                     view_id=pipe.view_id, confidence=conf,
                                                     meta={**meta, "detector": "symbol_detector"}))
        else:
            continue
        taken.append(bbox)
        added += 1
    return added


def _overlap(a: Sequence[float], b: Sequence[float]) -> float:
    ix = min(a[2], b[2]) - max(a[0], b[0])
    iy = min(a[3], b[3]) - max(a[1], b[1])
    if ix <= 0 or iy <= 0:
        return 0.0
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return ix * iy / small if small > 0 else 0.0


def _nearest_pipe(pipes: Sequence[Any], x: float, y: float, reach: float) -> Any:
    best, best_d = None, float(reach)
    for p in pipes:
        pts = list(getattr(p, "points", None) or [])
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            dx, dy = x2 - x1, y2 - y1
            L2 = dx * dx + dy * dy
            t = 0.0 if L2 <= 0 else max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / L2))
            d = math.hypot(x - (x1 + t * dx), y - (y1 + t * dy))
            if d <= best_d:
                best, best_d = p, d
    return best


# ------------------------------------------------------------------------------ image


def scan_info(pdf_path: str, index: int) -> tuple[bool, Optional[float]]:
    """``(has_image, dpi)`` of page ``index``: whether an image is placed on it, and the
    resolution (px per inch) of the largest one when its pixel size can be read."""
    from . import pdf_engine as eng

    with eng.PDF_LOCK:
        with eng.PdfFile(pdf_path) as pdf:
            page = pdf.load_page(index)
            try:
                boxes = [b for b in eng.image_boxes(page) if b[2] - b[0] > 1 and b[3] - b[1] > 1]
                sizes: list[tuple[int, int]] = []
                pike = pdf.pike
                if pike is not None and boxes:
                    try:
                        for _name, img in pike.pages[index].images.items():
                            w, h = int(img.get("/Width", 0)), int(img.get("/Height", 0))
                            if w > 0 and h > 0:
                                sizes.append((w, h))
                    except Exception:  # noqa: BLE001 - structure reads are best effort
                        log.debug("page %d: image sizes unreadable", index, exc_info=True)
            finally:
                page.close()
    if not boxes:
        return False, None
    if not sizes:
        return True, None
    box = max(boxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
    w_px, h_px = max(sizes, key=lambda s: s[0] * s[1])
    w_pt, h_pt = box[2] - box[0], box[3] - box[1]
    return True, max(w_px, h_px) / (max(w_pt, h_pt) / 72.0)


def native_dpi(pdf_path: str, index: int) -> Optional[float]:
    """Resolution (px per inch) of the largest image placed on page ``index``, if readable."""
    try:
        return scan_info(pdf_path, index)[1]
    except Exception:  # noqa: BLE001
        log.debug("native dpi of page %d unreadable", index, exc_info=True)
        return None


def line_dpi_for(native: Optional[float], width_pt: float, height_pt: float) -> float:
    """Tracing resolution: the scan's own (capped by :data:`LINE_DPI_MAX` and the pixel budget)."""
    dpi = float(native) if native and native > 0 else float(DEFAULT_DPI)
    dpi = min(dpi, float(LINE_DPI_MAX))
    if width_pt > 0 and height_pt > 0:
        dpi = min(dpi, math.sqrt(MAX_WORK_PIXELS / (width_pt * height_pt)) * 72.0)
    return max(72.0, dpi)


def load_page_image(pdf_path: str, page: PageData, *, dpi: Optional[float] = None) -> tuple[np.ndarray, float]:
    """Grayscale render (display space) of the page at its native scan resolution: ``(image, dpi)``."""
    from . import pdf_engine as eng

    if dpi is None:
        dpi = line_dpi_for(native_dpi(pdf_path, page.index), page.width, page.height)
    with eng.PDF_LOCK:
        with eng.PdfFile(pdf_path) as pdf:
            pg = pdf.load_page(page.index)
            try:
                gray = pg.render(float(dpi), gray=True)
            finally:
                pg.close()
    return np.ascontiguousarray(gray), float(dpi)


# ------------------------------------------------------------------------------ trace


def trace_image(
    gray: np.ndarray,
    width_pt: float,
    height_pt: float,
    *,
    dpi: Optional[float] = None,
    ocr: OcrFn = None,
    glyph_ocr: GlyphOcrFn = None,
    spans: Optional[Sequence[TextSpan]] = None,
) -> TraceResult:
    """Trace a grayscale page image (display space, covering ``width_pt`` x ``height_pt``).

    ``ocr(image, px_per_pt) -> spans`` reads the text (default: ``ocr_text.read_page_image``)
    and ``glyph_ocr(image, px_per_pt, boxes, cap) -> spans`` reads lines of glyph-sized ink
    blobs the first pass missed (default: ``ocr_text.read_glyph_lines`` when ``ocr`` is the
    default too; skipped when only ``ocr`` is given). Pass ``spans`` to skip OCR (tests).
    Returns the page geometry in points.
    """
    if gray.ndim != 2:
        raise ValueError("expected a grayscale image")
    stats = TraceStats()
    clock = _Clock(stats)
    h, w = gray.shape
    sx, sy = w / float(width_pt), h / float(height_pt)
    s = (sx + sy) / 2.0  # px per pt
    stats.dpi = round(s * 72.0, 1)

    dark = darkness(gray, s)
    ink = dark >= INK_DARKNESS
    ink = _drop_specks(ink, SPECK_PX)
    clock("ink")

    reader: Optional[tuple[np.ndarray, float, GlyphOcrFn]] = None
    if spans is None:
        spans, reader = _read_text(dark, s, ocr, glyph_ocr, stats)
    texts = [t for t in spans if t.text]
    stats.texts = len(texts)
    clock("ocr")
    cap = _typical_cap(texts) or 2.5  # pt

    strokes = ink.copy()
    _erase_text(strokes, texts, s)
    clock("text")

    shapes = _closed_shapes(strokes, dark, s, cap, texts)
    stats.shapes = len(shapes)
    clock("shapes")

    skew = estimate_skew(strokes)
    stats.skew_deg = round(skew, 3)
    # pipe labels: a stroke drawn from one is its leader, whatever its direction
    anchors = [_grow_box([v * s for v in tx.bbox], LEADER_START_CAPS * cap * s) for tx in texts
               if tx.text and len(tx.text) <= 40 and _is_pipe_label(tx.text)]
    pieces = _trace_strokes(strokes, s, skew, np.array(anchors, dtype=float).reshape(-1, 4))
    del strokes
    clock("strokes")

    lines = _merge_pieces(pieces, s, cap)
    lines = _measure(lines, dark, s)
    clock("merge")

    if reader is not None and reader[2] is not None:
        extra = _read_line_gaps(lines, texts, s, cap, *reader)
        stats.glyph_texts = len(extra)
        texts += extra
        clock("gaps")

    outline = _paper_outline(lines, w, h)
    lines = _drop_sheet_border(lines, w, h)
    lines = _join_along_shapes(lines, shapes, s)
    scalloped, crowded = _dirty_breaks(lines, ink, s)
    for i in np.flatnonzero(scalloped):
        lines[i].layer = LAYER_CLOUD
    stats.background = tag_background(lines, shapes, texts, s, cap, w, h, crowded=crowded)
    for ln in outline:  # kept for the scale (scale_views reads the print reduction from it), never pipe
        ln.layer = LAYER_FRAME
    lines = [*lines, *outline]
    clock("background")
    styles, paths, segments = _assemble(lines, shapes, sx, sy)
    stats.segments = sum(1 for p in paths if not p.closed)
    stats.dashed = sum(1 for ln in lines if ln.dash)
    out_texts = [TextSpan(id=i, text=t.text, bbox=t.bbox, size=t.size, angle=t.angle, font=t.font or FONT)
                 for i, t in enumerate(texts)]
    return TraceResult(styles, paths, segments, out_texts, stats)


class _Clock:
    def __init__(self, stats: TraceStats) -> None:
        self.stats, self.t = stats, time.perf_counter()

    def __call__(self, name: str) -> None:
        now = time.perf_counter()
        self.stats.seconds[name] = round(now - self.t, 2)
        self.t = now


def darkness(gray: np.ndarray, px_per_pt: float) -> np.ndarray:
    """Per-pixel darkness 0..1 relative to the local paper tone (float32).

    The background is a max filter wider than any stroke or letter (computed at a quarter
    resolution, then smoothed), so uneven scan lighting and a tinted paper do not count.
    """
    g = gray.astype(np.float32)
    f = 4
    small = cv2.resize(g, (max(1, g.shape[1] // f), max(1, g.shape[0] // f)), interpolation=cv2.INTER_AREA)
    k = max(3, int(round(BACKGROUND_PT * px_per_pt / f)) | 1)
    bg = cv2.dilate(small, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
    bg = cv2.GaussianBlur(bg, (0, 0), k / 2.0)
    bg = cv2.resize(bg, (g.shape[1], g.shape[0]), interpolation=cv2.INTER_LINEAR)
    bg = np.maximum(bg, g)
    np.maximum(bg, 32.0, out=bg)  # a black page area is not paper
    out = (bg - g) / bg
    np.clip(out, 0.0, 1.0, out=out)
    return out


def _drop_specks(mask: np.ndarray, min_px: int) -> np.ndarray:
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    if n <= 1:
        return mask
    keep = stats[:, cv2.CC_STAT_AREA] >= min_px
    keep[0] = False
    return keep[labels]


# ------------------------------------------------------------------------------- text


def _read_text(dark: np.ndarray, s: float, ocr: OcrFn, glyph_ocr: GlyphOcrFn,
               stats: TraceStats) -> tuple[list[TextSpan], tuple[np.ndarray, float, GlyphOcrFn]]:
    """OCR the page: a clean white-paper image, upsampled 2x for low-resolution scans.

    Every read goes through :func:`repair_label_text` (the inch mark and fraction slash a
    low-resolution scan loses). Returns the spans and ``(image, px_per_pt, glyph_ocr)`` for
    the gap pass (:func:`_read_line_gaps`).
    """
    clean = (255.0 - dark * 255.0).astype(np.uint8)
    f = 2.0 if s * 72.0 < OCR_MIN_DPI else 1.0
    if f > 1.0 and clean.size * f * f > MAX_WORK_PIXELS:
        f = max(1.0, math.sqrt(MAX_WORK_PIXELS / clean.size))
    if f > 1.0:
        clean = cv2.resize(clean, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC)
    stats.ocr_dpi = round(s * f * 72.0, 1)
    if ocr is None:
        from .ocr_text import read_glyph_lines, read_page_image

        ocr = read_page_image
        glyph_ocr = glyph_ocr or read_glyph_lines
    spans = [_repaired(t) for t in ocr(clean, s * f)]
    return spans, (clean, s * f, glyph_ocr)


#: Gap pass: a break between two collinear strokes (one of them dashed) this long, in cap
#: heights, may hold a label the detector missed (the dashes running into the text hide it).
GAP_CAPS = (1.8, 9.0)


def _read_line_gaps(lines: Sequence[_Line], texts: Sequence[TextSpan], s: float, cap: float, image: np.ndarray,
                    px_per_pt: float, glyph_ocr: GlyphOcrFn) -> list[TextSpan]:
    """Read labels inlaid in dashed lines: the breaks between collinear horizontal / vertical
    strokes are recognized directly (no detection); only pipe labels are kept."""
    if glyph_ocr is None or cap <= 0:
        return []
    boxes: list[tuple[float, float, float, float]] = []
    tol = max(1.0, COLLINEAR_PT * s)
    lo, hi = GAP_CAPS[0] * cap * s, GAP_CAPS[1] * cap * s
    for fam in AXIS_ANGLES:
        group = [ln for ln in lines if ln.angle == fam]
        vertical = fam == 90.0
        # (offset across, start along, end along, dashed)
        rows = sorted(((ln.x1 if vertical else ln.y1), min(ln.y1, ln.y2) if vertical else min(ln.x1, ln.x2),
                       max(ln.y1, ln.y2) if vertical else max(ln.x1, ln.x2), bool(ln.dash)) for ln in group)
        for i, (off, _a, end, dashed) in enumerate(rows):
            nxt = None
            for off2, a2, _e2, dashed2 in rows[i + 1:]:
                if off2 - off > tol:
                    break
                if a2 >= end - 1.0 and (nxt is None or a2 < nxt[0]):
                    nxt = (a2, dashed2)
            if nxt is None or not (dashed or nxt[1]):
                continue
            gap = nxt[0] - end
            if not lo <= gap <= hi:
                continue
            a, b, m = end / s, nxt[0] / s, (end + nxt[0]) / 2.0 / s
            o = off / s
            if vertical:  # two stacked 'glyphs' spanning the gap: read as one vertical line
                boxes += [(o - cap / 2, a, o + cap / 2, m), (o - cap / 2, m, o + cap / 2, b)]
            else:
                boxes += [(a, o - cap / 2, m, o + cap / 2), (m, o - cap / 2, b, o + cap / 2)]
    if not boxes:
        return []
    found = [_repaired(t) for t in glyph_ocr(image, px_per_pt, np.asarray(boxes, dtype=float), cap)]
    out: list[TextSpan] = []
    for t in found:
        if _is_pipe_label(t.text) and not _overlaps_any(t.bbox, [*texts, *out]):
            out.append(t)
    return out


def _overlaps_any(bbox: BBox, spans: Sequence[TextSpan]) -> bool:
    return any(_overlap(bbox, t.bbox) >= 0.5 for t in spans)


def _repaired(t: TextSpan) -> TextSpan:
    text = repair_scale_text(repair_label_text(t.text))
    return t if text == t.text else TextSpan(id=t.id, text=text, bbox=t.bbox, size=t.size, angle=t.angle, font=t.font)


def _is_pipe_label(text: str) -> bool:
    from .labels import parse_pipe_label

    label = parse_pipe_label(text)
    return label is not None and label.system is not None and label.size_in is not None


#: A pipe label as a low-resolution scan reads it: optional (E), a size, a lost / misread
#: inch mark, a system token, and anything after it (a load such as '(84.5 CFH)').
_SCAN_LABEL_RE = re.compile(
    r"^(?P<pre>\(E\)\s?)?(?P<size>\d{1,2} \d/\d{1,2}|\d{1,2}/\d{1,2}|\d{1,2}(?:\.\d)?)"
    r"(?P<mark>[\"'°]*)\s?(?P<sys>[A-Z]{1,4})(?P<sys2>/[A-Z]{1,4})?(?P<post>(?:\s.*)?)$")
#: A fraction whose slash was lost ('34"CW' is 3/4"): the digits -> the fraction.
_LOST_SLASH = {"14": "1/4", "34": "3/4", "38": "3/8", "18": "1/8", "58": "5/8", "78": "7/8", "12": "1/2"}
#: Systems whose pipe is small: '12"CW' read from a scan is 1/2" (12" water is not drawn so).
_SMALL_PIPE_SYSTEMS = frozenset({"CW", "HW", "HWR", "GAS", "CD", "RL", "ID", "NPW", "STEAMC"})


#: An architectural scale note as a scan reads it: marks lost or read as degree signs.
_SCAN_SCALE_RE = re.compile(
    r"^(?P<pre>SCALE\s*:?\s*)?(?P<paper>\d{1,2}/\d{1,2}|\d{1,2}(?: \d/\d)?)\s*[\"'°*]*\s*=\s*"
    r"(?P<ft>\d{1,3})\s*[\"'°*]*\s*-\s*(?P<inch>\d{1,2})\s*[\"'°*]*$")


def repair_scale_text(text: str) -> str:
    """``SCALE: 1/8" = 1-0°`` -> ``SCALE: 1/8" = 1'-0"`` (the marks a scan loses); else as is."""
    m = _SCAN_SCALE_RE.match(text.strip().upper())
    if m is None or not (m.group("pre") or ("/" in m.group("paper") and m.group("ft") == "1"
                                            and m.group("inch") == "0")):
        return text
    pre = "SCALE: " if m.group("pre") else ""
    return f'{pre}{m.group("paper")}" = {m.group("ft")}\'-{m.group("inch")}"'


def repair_label_text(text: str) -> str:
    """Restore what a low-resolution scan loses in a pipe label; other text is returned as is.

    ``3W`` -> ``3"W``, ``4'S`` -> ``4"S``, ``1 1/4"°CW`` -> ``1 1/4"CW``, ``2"V.`` -> ``2"V``,
    ``34"CW`` -> ``3/4"CW`` (and ``12"CW`` -> ``1/2"CW`` on small-pipe systems only),
    ``2VCl`` -> ``2"V CI`` (an I read as l, the space before a material lost). Only
    applied when the system token is a known abbreviation and the result parses as a label.
    """
    from app.systems import ALIAS_TO_SYSTEM

    raw = text.strip().rstrip(".,").replace('"°', '"').replace('°"', '"')
    if "l" in raw and not re.search(r"[a-km-z]", raw):
        raw = raw.replace("l", "I")  # a lowercase l in capitals is an I misread ('CI', cast iron)
    m = _SCAN_LABEL_RE.match(raw)
    if m is None:
        return text
    sys_tok, post = m.group("sys"), m.group("post") or ""
    if sys_tok not in ALIAS_TO_SYSTEM:
        # the space before a material was lost ('2VCI' is 2"V CI): a system, then a material
        cut = next((k for k in range(len(sys_tok) - 1, 0, -1) if sys_tok[:k] in ALIAS_TO_SYSTEM), 0)
        if not cut or m.group("sys2"):
            return text
        sys_tok, post = sys_tok[:cut], " " + sys_tok[cut:] + post
        from .labels import parse_pipe_label

        probe = parse_pipe_label(f'1"{sys_tok}{post}')
        if probe is None or not (probe.extra or {}).get("material"):
            return text
    size, mark, system = m.group("size"), m.group("mark"), ALIAS_TO_SYSTEM[sys_tok]
    if mark not in ('"', "''", '""', "'", "°", ""):
        return text
    if size in _LOST_SLASH and (size != "12" or system in _SMALL_PIPE_SYSTEMS):
        size = _LOST_SLASH[size]
    mixed = re.fullmatch(r"(\d)(\d)/(\d{1,2})", size)  # 11/2 -> 1 1/2 (the space lost)
    if mixed and int(mixed.group(2)) < int(mixed.group(3)) and mixed.group(3) in ("2", "4", "8"):
        size = f"{mixed.group(1)} {mixed.group(2)}/{mixed.group(3)}"
    out = (m.group("pre") or "") + size + '"' + sys_tok + (m.group("sys2") or "") + post
    return out if _is_pipe_label(out) else text


def _typical_cap(texts: Sequence[TextSpan]) -> float:
    sizes = [t.size for t in texts if t.size and t.size > 0]
    return float(np.median(sizes)) * 0.72 if sizes else 0.0


def _erase_text(mask: np.ndarray, texts: Sequence[TextSpan], s: float) -> None:
    """Erase the ink blobs lying inside OCR span boxes (in place)."""
    if not texts:
        return
    n, labels, st, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    if n <= 1:
        return
    boxes = []
    for t in texts:
        g = TEXT_ERASE_EM * float(t.size or 0.0)
        x0, y0, x1, y1 = t.bbox
        boxes.append(((x0 - g) * s, (y0 - g) * s, (x1 + g) * s, (y1 + g) * s))
    tree = shapely.STRtree(shapely.box(*np.asarray(boxes, dtype=float).T))
    x, y, w, h = (st[1:, k].astype(float) for k in range(4))
    cc = shapely.box(x, y, x + w, y + h)
    hit, _ = tree.query(cc, predicate="within")
    if not len(hit):
        return
    drop = np.zeros(n, dtype=bool)
    drop[np.unique(hit) + 1] = True
    mask[drop[labels]] = False


# ------------------------------------------------------------------------ closed shapes


@dataclass
class _Shape:
    pts: np.ndarray  # (k, 2) closed polygon, px (not repeated)
    curved: bool
    ink: float  # ink width (pt)
    tone: float


def _closed_shapes(mask: np.ndarray, dark: np.ndarray, s: float, cap: float = 0.0,
                   texts: Sequence[TextSpan] = ()) -> list[_Shape]:
    """Small convex closed shapes (ovals, circles, hexagons) found as holes in the ink.

    Their rings are erased from ``mask`` (in place). Axis-aligned rectangles are left
    alone: their sides are ordinary strokes. A hole with more than :data:`SHAPE_MAX_EXITS`
    strokes leaving it is a cell of linework, unless it is a tag (:func:`_tag_text`: on a
    real sheet a tag sits among fixture outlines, walls and leaders).
    """
    m8 = mask.astype(np.uint8)
    tags = _tag_text(texts, s)
    contours, hier = cv2.findContours(m8, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    if hier is None:
        return []
    hier = hier[0]
    lo, hi = SHAPE_MIN_PT * s, SHAPE_MAX_PT * s
    out: list[_Shape] = []
    erase = np.zeros_like(m8)
    for i, c in enumerate(contours):
        if hier[i][3] < 0 or len(c) < 8:  # outer contours: not holes
            continue
        x, y, w, h = cv2.boundingRect(c)
        if not (lo <= w <= hi and lo <= h <= hi) or max(w, h) > 3.0 * min(w, h):
            continue
        area = cv2.contourArea(c)
        hull = cv2.contourArea(cv2.convexHull(c))
        if hull <= 0 or area / hull < SHAPE_MIN_SOLIDITY:
            continue
        rough = cv2.approxPolyDP(c, max(1.0, 0.08 * min(w, h)), True).reshape(-1, 2)
        if len(rough) == 4 and _axis_aligned(rough):
            continue  # a rectangle: traced as strokes
        # ring thickness: ink around the hole, out to MAX_STROKE_PT
        pad = int(math.ceil(MAX_STROKE_PT * s)) + 2
        x0, y0 = max(0, x - pad), max(0, y - pad)
        x1, y1 = min(mask.shape[1], x + w + pad), min(mask.shape[0], y + h + pad)
        hole = np.zeros((y1 - y0, x1 - x0), np.uint8)
        cv2.drawContours(hole, [c - np.array([x0, y0])], -1, 1, thickness=cv2.FILLED)
        # a hole contour runs on the ring's own (ink) pixels: the hole proper is inside it
        hole = cv2.erode(hole, np.ones((3, 3), np.uint8))
        if not hole.any():
            continue
        ring_ink = m8[y0:y1, x0:x1].copy()
        ring_ink[hole > 0] = 0
        d = cv2.distanceTransform(1 - hole, cv2.DIST_L2, 3)
        band = (d <= pad - 2) & (ring_ink > 0)
        # the ring's own pixels: connected to the hole boundary, not lines leaving it
        perim = max(1.0, cv2.arcLength(c, True))
        near = band & (d <= 0.5 * MAX_STROKE_PT * s + 1)
        thick = float(near.sum()) / perim
        if thick <= 0.3:
            continue
        # a cell of linework (the space between pipes of a dense run, a rectangle formed by
        # crossing lines) is a hole too, but its sides go on past its corners: a symbol is a
        # ring on its own, or with a leader / pipe or two attached, or a tag (text inside it,
        # smaller than it: a tag is often drawn against other linework)
        tag = cap > 0 and max(w, h) <= TAG_MAX_CAPS * cap * s and tags(x, y, w, h)
        out_lo = thick + 2.5
        annulus = (d > out_lo) & (d <= out_lo + max(2.0, SHAPE_EXIT_PT * s)) & (m8[y0:y1, x0:x1] > 0)
        if not tag and annulus.any() and \
                cv2.connectedComponents(annulus.astype(np.uint8), connectivity=8)[0] - 1 > SHAPE_MAX_EXITS:
            continue
        r = max(0.5, 0.5 + thick / 2.0)  # the eroded hole lies 1 px inside the ring
        grown = (d <= r).astype(np.uint8)
        cs, _ = cv2.findContours(grown, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        if not cs:
            continue
        mid = max(cs, key=cv2.contourArea)
        poly = cv2.approxPolyDP(mid, max(0.5, 0.12 * s), True).reshape(-1, 2).astype(float)
        if len(poly) < 3:
            continue
        poly += np.array([x0, y0], dtype=float)
        curved = len(cv2.approxPolyDP(c, max(0.8, 0.04 * min(w, h)), True)) > 9  # hexagon: 6-8
        # a small round hole (a riser circle at scan resolution) has too few pixels for the
        # vertex count to tell a circle from a polygon; symbol tags are larger than this
        curved = curved or (0 < max(w, h) <= SMALL_ROUND_CAPS * cap * s and max(w, h) <= 1.25 * min(w, h))
        dd = dark[y0:y1, x0:x1][near]
        tone = float(np.percentile(dd, 90)) if dd.size else 1.0
        ink_w = float(dark[y0:y1, x0:x1][near].sum()) / perim / s
        out.append(_Shape(poly, curved, ink_w, tone))
        erase[y0:y1, x0:x1] |= (d <= thick + 1.5).astype(np.uint8) & (hole == 0)
    if out:
        mask[erase > 0] = False
    return out


#: A tag's text is centred in it (within this share of the tag's size) and at least this
#: tall for the tag (the hole's extent across the text line).
TAG_CENTRED = 0.15
TAG_TEXT_MIN_FILL = 0.4


def _tag_text(texts: Sequence[TextSpan], s: float) -> Callable[[float, float, float, float], bool]:
    """``inside(x, y, w, h)`` (px): text is written in that box the way a tag's is: centred,
    filling most of its height and fitting inside it (a room number or pipe label that happens
    to sit in a cell of linework is off centre, or small for it)."""
    rows = []
    for tx in texts:
        if not tx.text or not re.search(r"[A-Za-z0-9]", tx.text):
            continue
        x0, y0, x1, y1 = (v * s for v in tx.bbox)
        upright = abs(math.sin(math.radians(float(tx.angle or 0.0)))) > 0.7  # written along y
        rows.append(((x0 + x1) / 2.0, (y0 + y1) / 2.0, x1 - x0, y1 - y0, upright))
    if not rows:
        return lambda x, y, w, h: False
    a = np.array(rows, dtype=float)
    cx, cy, tw, th, up = a[:, 0], a[:, 1], a[:, 2], a[:, 3], a[:, 4] > 0

    def inside(x: float, y: float, w: float, h: float) -> bool:
        centred = (np.abs(cx - (x + w / 2.0)) <= TAG_CENTRED * w) & (np.abs(cy - (y + h / 2.0)) <= TAG_CENTRED * h)
        tall, across = np.where(up, tw, th), np.where(up, w, h)  # text height, tag extent across it
        fits = (tw <= w) & (th <= h) & (tall >= TAG_TEXT_MIN_FILL * across)
        return bool((centred & fits).any())

    return inside


def _axis_aligned(poly: np.ndarray) -> bool:
    d = np.diff(np.vstack([poly, poly[:1]]), axis=0).astype(float)
    ang = np.degrees(np.arctan2(d[:, 1], d[:, 0])) % 90.0
    return bool(np.all(np.minimum(ang, 90.0 - ang) <= 8.0))


# ------------------------------------------------------------------------------ skew


def estimate_skew(mask: np.ndarray, max_deg: float = 1.5) -> float:
    """Dominant small rotation (degrees, counter-clockwise on screen) of the linework.

    Projection-profile search on a reduced image: the angle that makes the long lines
    most horizontal maximizes the variance of the row sums. 0 for clean renders.
    """
    f = 2 if max(mask.shape) > 2000 else 1
    small = mask[::f, ::f].astype(np.float32)
    if small.sum() < 100:
        return 0.0
    h, w = small.shape
    center = (w / 2.0, h / 2.0)

    def score(a: float) -> float:
        m = cv2.getRotationMatrix2D(center, -a, 1.0)
        r = cv2.warpAffine(small, m, (w, h), flags=cv2.INTER_NEAREST)
        rows = r.sum(axis=1)
        return float((rows.astype(np.float64) ** 2).sum())

    base = score(0.0)
    best_a, best_s = 0.0, base
    for a in np.arange(-max_deg, max_deg + 1e-9, 0.1):
        sc = score(float(a))
        if sc > best_s:
            best_a, best_s = float(a), sc
    for a in np.arange(best_a - 0.09, best_a + 0.091, 0.02):
        sc = score(float(a))
        if sc > best_s:
            best_a, best_s = float(a), sc
    # a clean render: keep it untouched unless the gain is real
    if abs(best_a) < 0.03 or best_s < base * 1.02:
        return 0.0
    return round(best_a, 3)


# ---------------------------------------------------------------------------- strokes


@dataclass
class _Piece:
    """A straight piece of ink found by one orientation filter (px, unrotated image)."""

    x1: float
    y1: float
    x2: float
    y2: float
    angle: float  # family angle (deg, screen ccw)
    thick: float  # binary thickness (px)
    leader: bool = False  # a slanted piece kept as a pipe label's leader (annotation, never pipe)


def _rotation(angle: float, shape: tuple[int, int]) -> tuple[np.ndarray, tuple[int, int]]:
    """Affine map turning lines at ``angle`` (screen ccw) horizontal, on an expanded canvas."""
    h, w = shape
    m = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), -angle, 1.0)  # cv2: positive = ccw on screen
    cos, sin = abs(m[0, 0]), abs(m[0, 1])
    nw, nh = int(math.ceil(h * sin + w * cos)), int(math.ceil(h * cos + w * sin))
    m[0, 2] += nw / 2.0 - w / 2.0
    m[1, 2] += nh / 2.0 - h / 2.0
    return m, (nh, nw)


def _grow_box(b: Sequence[float], m: float) -> tuple[float, float, float, float]:
    return (b[0] - m, b[1] - m, b[2] + m, b[3] + m)


def _trace_strokes(mask: np.ndarray, s: float, skew: float, anchors: Optional[np.ndarray] = None) -> list[_Piece]:
    """Straight pieces in every traced direction (see module docstring, step 6).

    Horizontal / vertical pieces and the diagonal families are traced on the whole mask
    (a thin diagonal line is a staircase of short horizontal runs at scan resolution, so
    tracing the diagonals on what the axis pass left would cut it to pieces); the
    staircase steps are then dropped (:func:`_drop_staircase`). Diagonal families are
    traced in turn, each on what the previous ones did not explain (a heavy 30 degree
    line also passes the 45 degree filter).
    """
    m8 = mask.astype(np.uint8)
    axis: list[_Piece] = []
    for angle in AXIS_ANGLES:
        axis += _trace_direction(m8, angle + skew, angle, MIN_STROKE_PT * s, s, anchors)
    rest = m8.copy()
    diagonal: list[_Piece] = []
    for angle in DIAGONAL_ANGLES:
        found = _trace_direction(rest, angle + skew, angle, MIN_DIAGONAL_PT * s, s, anchors)
        diagonal += found
        if found and angle in (135.0, 150.0):  # after each diagonal family, clear its ink
            _erase_pieces(rest, diagonal)
    return _drop_staircase(axis, diagonal, s) + diagonal


#: Drift (:func:`_drift`): a traced piece whose fitted slope (in its family's frame)
#: exceeds DRIFT_SLOPE and that drifts at least DRIFT_PT on the sheet across its length runs
#: in another direction (dropped); below DRIFT_MIN_PX a drift is not measured (a thinned
#: centre line steps by whole pixels), so up to about 240 dpi that floor decides.
#: One that bows away from its fit (RMS residual of half that) is a stretch of a curve when
#: it is at most DRIFT_SPLIT_PT long (dropped); a longer one is kept whole when it bends
#: gently, else cut into parts of about that length, each judged with its neighbours
#: (:func:`_split_bowed`: a straight line on a wavy or bowed scan survives, a fixture rim or
#: door swing does not).
DRIFT_SLOPE = 0.03
DRIFT_PT = 0.6
DRIFT_MIN_PX = 2.0
DRIFT_SPLIT_PT = 12.0
#: A long piece bending no tighter than DRIFT_MIN_RADIUS_PT (paper waves bend over thousands
#: of points; drawn curves over tens) that stays within DRIFT_WHOLE_PT of one straight line
#: is kept as that line.
DRIFT_MIN_RADIUS_PT = 1500.0
DRIFT_WHOLE_PT = 1.0
#: ... a part of a cut piece is judged together with this many parts on each side.
DRIFT_NEIGHBOURS = 2
#: ... but a straight piece off its family by less than half the spacing of the traced
#: directions (7.5 degrees) that starts at a pipe label is that label's leader (kept).
DRIFT_LEADER_SLOPE = math.tan(math.radians(7.5))
#: An axis piece is a step of a diagonal stroke's staircase when it is at most this long
#: (pt) and both its ends lie within the diagonal stroke (half its thickness + this, px).
STAIRCASE_MAX_PT = 6.0
STAIRCASE_SLACK_PX = 1.5


def _drop_staircase(axis: list[_Piece], diagonal: list[_Piece], s: float) -> list[_Piece]:
    if not axis or not diagonal:
        return axis
    lengths = np.array([math.hypot(p.x2 - p.x1, p.y2 - p.y1) for p in axis])
    short = np.flatnonzero(lengths <= STAIRCASE_MAX_PT * s)
    if not len(short):
        return axis
    lines = shapely.linestrings([[(d.x1, d.y1), (d.x2, d.y2)] for d in diagonal])
    tree = shapely.STRtree(lines)
    reach = np.array([d.thick / 2.0 + STAIRCASE_SLACK_PX for d in diagonal])
    drop = np.zeros(len(axis), dtype=bool)
    for i in short.tolist():
        p = axis[i]
        a, b = shapely.points([p.x1, p.x2], [p.y1, p.y2])
        for j in tree.query(shapely.linestrings([(p.x1, p.y1), (p.x2, p.y2)]), predicate="dwithin",
                            distance=float(reach.max())):
            if shapely.distance(a, lines[j]) <= reach[j] and shapely.distance(b, lines[j]) <= reach[j]:
                drop[i] = True
                break
    return [p for p, d in zip(axis, drop) if not d]


def _erase_pieces(mask: np.ndarray, pieces: Sequence[_Piece]) -> None:
    for p in pieces:
        t = max(1, int(round(p.thick + 2)))
        cv2.line(mask, (int(round(p.x1)), int(round(p.y1))), (int(round(p.x2)), int(round(p.y2))), 0, t)


def _trace_direction(m8: np.ndarray, rot: float, family: float, min_len: float, s: float,
                     anchors: Optional[np.ndarray] = None) -> list[_Piece]:
    """Pieces running at ``rot`` degrees: turn them horizontal, open, thin, fit.

    ``anchors``: boxes (px) of pipe labels; a straight piece a few degrees off this direction
    (:data:`DRIFT_LEADER_SLOPE`) with an end in one is a leader and is kept."""
    if abs(rot) < 1e-6:
        img, inv = m8, None
    elif abs(rot - 90.0) < 1e-6:
        img, inv = np.ascontiguousarray(m8.T), "T"
    else:
        mat, (nh, nw) = _rotation(rot, m8.shape)
        img = cv2.warpAffine(m8 * 255, mat, (nw, nh), flags=cv2.INTER_LINEAR)
        img = (img >= 128).astype(np.uint8)
        inv = cv2.invertAffineTransform(mat)
    k = max(3, int(round(min_len)))
    opened = cv2.morphologyEx(img, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (k, 1)))
    rows_on = np.flatnonzero(opened.any(axis=1))
    if not len(rows_on):
        return []
    # work on the box holding what passed the filter (little, for the diagonal directions
    # of an orthogonal drawing); (c0, r0) takes its coordinates back to the turned image
    cols_on = np.flatnonzero(opened[rows_on[0]:rows_on[-1] + 1].any(axis=0))
    r0, c0 = int(rows_on[0]), int(cols_on[0])
    opened = opened[r0:int(rows_on[-1]) + 1, c0:int(cols_on[-1]) + 1]
    # thin to the centre line column by column: one pixel per vertical run of ink
    col_major = np.ascontiguousarray(opened.T)
    pad = np.zeros((col_major.shape[0], col_major.shape[1] + 2), np.int8)
    pad[:, 1:-1] = col_major
    d = np.diff(pad, axis=1)
    sc, sr = np.nonzero(d == 1)  # (column, start row)
    ec, er = np.nonzero(d == -1)
    thick = (er - sr).astype(np.float32)
    center = ((sr + er - 1) / 2.0).astype(np.float32)
    max_t = MAX_STROKE_PT * s + 1.0
    ok = thick <= max_t
    sc, center, thick = sc[ok], center[ok], thick[ok]
    if not len(sc):
        return []
    cmask = np.zeros(opened.shape, np.uint8)
    rows = (np.round(center + r0) - r0).astype(np.int64)  # rounded as in the whole turned image
    cmask[rows, sc] = 1
    tmap = np.zeros(opened.shape, np.float32)
    tmap[rows, sc] = thick
    cmap = np.zeros(opened.shape, np.float32)
    cmap[rows, sc] = center
    n, labels, st, _ = cv2.connectedComponentsWithStats(cmask, connectivity=8)
    if n <= 1:
        return []
    ys, xs = np.nonzero(cmask)
    lab = labels[ys, xs]
    tks = tmap[ys, xs]
    yc = cmap[ys, xs].astype(np.float64) + r0
    xs = xs.astype(np.float64) + c0
    cnt = np.bincount(lab, minlength=n).astype(np.float64)
    sx_ = np.bincount(lab, xs, n)
    sy_ = np.bincount(lab, yc, n)
    sxx = np.bincount(lab, xs ** 2, n)
    sxy = np.bincount(lab, xs * yc, n)
    syy = np.bincount(lab, yc * yc, n)
    st_ = np.bincount(lab, tks, n)
    x0 = st[:, cv2.CC_STAT_LEFT].astype(np.float64) + c0
    x1 = x0 + st[:, cv2.CC_STAT_WIDTH] - 1
    span = st[:, cv2.CC_STAT_WIDTH].astype(np.float64)
    good = (np.arange(n) > 0) & (span >= min_len) & (cnt >= 0.6 * span)
    idx = np.nonzero(good)[0]
    if not len(idx):
        return []
    c = cnt[idx]
    slope, rms = _line_fit(c, sx_[idx], sy_[idx], sxx[idx], sxy[idx], syy[idx])
    mx, my = sx_[idx] / c, sy_[idx] / c  # the fitted line passes through the centroid
    xa, xb = x0[idx] - 0.5, x1[idx] + 0.5  # pixel edges (pixel-centre coordinates)
    tk = st_[idx] / c
    keep, cut, slant = _drift(slope, rms, span[idx], s)

    def to_image(pts: np.ndarray) -> np.ndarray:  # (k, 2, 2) rotated frame -> image
        if inv is None:
            return pts
        if isinstance(inv, str):
            return pts[..., ::-1]
        return (pts.reshape(-1, 2) @ inv[:, :2].T + inv[:, 2]).reshape(-1, 2, 2)

    lead = slant & (np.abs(slope) <= DRIFT_LEADER_SLOPE)
    leader = np.zeros(len(keep), dtype=bool)
    if anchors is not None and len(anchors) and lead.any():
        # a leader runs from a pipe label to its pipe at whatever angle the drafter drew it;
        # the label needs it to find the pipe it names
        li = np.flatnonzero(lead)
        ends = to_image(np.stack([np.stack([xa[li], my[li] + slope[li] * (xa[li] - mx[li])], 1),
                                  np.stack([xb[li], my[li] + slope[li] * (xb[li] - mx[li])], 1)], 1))
        ex, ey = ends[:, :, 0][:, :, None], ends[:, :, 1][:, :, None]
        a = anchors[None, None, :, :]
        inside = (ex >= a[..., 0]) & (ex <= a[..., 2]) & (ey >= a[..., 1]) & (ey <= a[..., 3])
        leader[li[inside.any(axis=(1, 2))]] = True
        keep |= leader
    ext: list[tuple[float, float, float, float, float, float]] = []
    if cut.any():
        # a long piece that bows (a line on a wavy scan, or one running into a curve): its
        # parts are judged on their own
        order = np.argsort(lab, kind="stable")
        bounds = np.searchsorted(lab[order], np.arange(n + 1))
        for k in idx[cut].tolist():
            mem = order[bounds[k]:bounds[k + 1]]
            ext += _split_bowed(xs[mem], yc[mem], tks[mem], min_len, s)
    slope, mx, my, xa, xb, tk = slope[keep], mx[keep], my[keep], xa[keep], xb[keep], tk[keep]
    leader = leader[keep]
    if ext:
        es, ex, ey, ea, eb, et = (np.array(v, dtype=np.float64) for v in zip(*ext))
        slope, mx, my = np.r_[slope, es], np.r_[mx, ex], np.r_[my, ey]
        xa, xb, tk = np.r_[xa, ea], np.r_[xb, eb], np.r_[tk, et]
        leader = np.r_[leader, np.zeros(len(es), dtype=bool)]
    if not len(slope):
        return []
    slope = np.clip(slope, -0.06, 0.06)  # a piece of this family is near-horizontal here
    ya, yb = my + slope * (xa - mx), my + slope * (xb - mx)
    # back to unrotated image coordinates (pixel centres: +0.5 later when converting to pt)
    pts = to_image(np.stack([np.stack([xa, ya], 1), np.stack([xb, yb], 1)], 1))  # (k, 2, 2)
    return [_Piece(float(p[0, 0]), float(p[0, 1]), float(p[1, 0]), float(p[1, 1]), family, float(t), bool(ld))
            for p, t, ld in zip(pts, tk, leader)]


def _line_fit(c: np.ndarray, sx: np.ndarray, sy: np.ndarray, sxx: np.ndarray, sxy: np.ndarray,
              syy: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Least-squares slope (through the centroid) from pixel sums, and the RMS residual (px)."""
    var = sxx - sx ** 2 / c
    cov = sxy - sx * sy / c
    slope = np.where(var > 1e-9, cov / np.maximum(var, 1e-9), 0.0)
    rms = np.sqrt(np.maximum(syy - sy ** 2 / c - slope * cov, 0.0) / c)
    return slope, rms


def _drift(slope: np.ndarray, rms: np.ndarray, span: np.ndarray,
           s: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(keep, cut, slant) for traced pieces (see :data:`DRIFT_SLOPE`).

    A piece that drifts across its own length is not a stroke in this direction: part of a
    line in another direction (a shallow leader, a heavy bar seen through a diagonal filter)
    or of a curve (a fixture bowl, a door swing; a symmetric stretch of a curve fits a level
    line but bows away from it). The tolerances are distances on the sheet, so a given bow
    is judged alike at every resolution. Only a short piece is dropped for bowing: a long one
    is ``cut`` and its parts judged on their own (:func:`_split_bowed`). ``slant``: dropped
    for its slope alone (a straight line in another direction)."""
    tol = max(DRIFT_MIN_PX, DRIFT_PT * s)
    slanted = (np.abs(slope) > DRIFT_SLOPE) & (np.abs(slope) * span >= tol)
    bowed = rms >= tol / 2.0
    long_ = span > DRIFT_SPLIT_PT * s
    return ~slanted & ~bowed, ~slanted & bowed & long_, slanted & ~bowed


def _split_bowed(xs: np.ndarray, yc: np.ndarray, tk: np.ndarray, min_len: float,
                 s: float) -> list[tuple[float, float, float, float, float, float]]:
    """A long bowed centre line: one straight stroke when it bends gently and stays close to
    it (:data:`DRIFT_MIN_RADIUS_PT`), else cut into parts of about :data:`DRIFT_SPLIT_PT`.

    A part is kept when it is straight (:func:`_drift`) and so is the stretch it makes with
    its neighbours (:data:`DRIFT_NEIGHBOURS`): a line on a wavy scan bends over thousands of
    points, so a few parts of it still lie on one line, while a few parts of a drawn curve (a
    fixture rim, a door swing) do not, even where one of them (at the curve's apex) is level
    on its own. Parts
    come back as (slope, centroid x, centroid y, xa, xb, thick)."""
    lo, hi = float(xs.min()), float(xs.max()) + 1.0
    x, y = xs.astype(np.float64), yc.astype(np.float64)
    mx, my = float(x.mean()), float(y.mean())
    slope = float(np.polyfit(x - mx, y - my, 1)[0])
    bend = abs(float(np.polyfit(x - mx, y, 2)[0]))  # y'' / 2
    dev = float(np.abs(y - my - slope * (x - mx)).max())
    if (bend <= 0 or 1.0 / (2.0 * bend) >= DRIFT_MIN_RADIUS_PT * s) and dev <= DRIFT_WHOLE_PT * s \
            and abs(slope) <= DRIFT_SLOPE:
        # a gentle bend (paper wave): one straight stroke stays within a pen's width of it
        return [(slope, mx, my, lo - 0.5, hi - 0.5, float(tk.mean()))]
    parts = max(2, int(math.ceil((hi - lo) / (DRIFT_SPLIT_PT * s))))
    edges = np.linspace(lo, hi, parts + 1)
    which = np.clip(np.searchsorted(edges, xs, side="right") - 1, 0, parts - 1)
    # per-part pixel sums: count, x, y, xx, xy, yy
    sums = np.stack([np.bincount(which, w, parts) for w in (np.ones_like(x), x, y, x * x, x * y, y * y)], 1)

    def straight(rows: np.ndarray, span: float) -> bool:
        tot = rows.sum(axis=0)
        if tot[0] < 2:
            return False
        slope, rms = _line_fit(tot[0:1], tot[1:2], tot[2:3], tot[3:4], tot[4:5], tot[5:6])
        return bool(_drift(slope, rms, np.array([span]), s)[0][0])

    out: list[tuple[float, float, float, float, float, float]] = []
    for k in range(parts):
        m = which == k
        cnt = float(sums[k, 0])
        if cnt < 2:
            continue
        a, b = float(x[m].min()), float(x[m].max())
        span = b - a + 1.0
        if span < min_len or cnt < 0.6 * span or not straight(sums[k:k + 1], span):
            continue
        lo_k, hi_k = max(0, k - DRIFT_NEIGHBOURS), min(parts, k + DRIFT_NEIGHBOURS + 1)
        if not straight(sums[lo_k:hi_k], float(edges[hi_k] - edges[lo_k])):
            continue
        slope, _rms = _line_fit(sums[k, 0:1], sums[k, 1:2], sums[k, 2:3], sums[k, 3:4], sums[k, 4:5], sums[k, 5:6])
        out.append((float(slope[0]), float(sums[k, 1] / cnt), float(sums[k, 2] / cnt), a - 0.5, b + 0.5,
                    float(tk[m].mean())))
    return out


# ----------------------------------------------------------------------- merge + dash


@dataclass
class _Line:
    x1: float
    y1: float
    x2: float
    y2: float
    angle: float
    thick: float
    dash: str = ""  # "" solid, else a dash class pattern ("3 1.5", "6 3", "12 3", "12 3 2 3")
    ink: float = 0.0  # measured ink width (pt)
    tone: float = 1.0  # measured peak darkness
    layer: str = ""  # background linework found by :func:`tag_background` (a non-pipe layer name)


def _merge_pieces(pieces: Sequence[_Piece], s: float, cap: float) -> list[_Line]:
    """Merge collinear pieces into strokes and chains of dashes into dashed strokes.

    Leaders kept for a pipe label (:attr:`_Piece.leader`) merge among themselves and go on the
    annotation layer: the label follows them to its pipe, but they are never pipe."""
    if any(p.leader for p in pieces):
        leaders = _merge_pieces([_Piece(p.x1, p.y1, p.x2, p.y2, p.angle, p.thick) for p in pieces if p.leader], s, cap)
        for ln in leaders:
            ln.layer = LAYER_ANNO
        return _merge_pieces([p for p in pieces if not p.leader], s, cap) + leaders
    out: list[_Line] = []
    by_family: dict[float, list[_Piece]] = {}
    for p in pieces:
        by_family.setdefault(p.angle, []).append(p)
    tol = max(1.0, COLLINEAR_PT * s)
    for fam, group in by_family.items():
        # in each family, measure along u (the direction) and across n
        a = math.radians(fam)
        u = np.array([math.cos(a), -math.sin(a)])
        nrm = np.array([-u[1], u[0]])
        xy = np.array([[p.x1, p.y1, p.x2, p.y2] for p in group], dtype=float)
        t1 = xy[:, :2] @ u
        t2 = xy[:, 2:] @ u
        lo, hi = np.minimum(t1, t2), np.maximum(t1, t2)
        off = ((xy[:, :2] + xy[:, 2:]) / 2.0) @ nrm
        thick = np.array([p.thick for p in group])
        order = np.argsort(off, kind="stable")
        # cluster offsets: consecutive (sorted) offsets within tol
        breaks = np.nonzero(np.diff(off[order]) > tol)[0] + 1
        for cl in np.split(order, breaks):
            cl = cl[np.argsort(lo[cl], kind="stable")]
            out += _chain(cl, lo, hi, off, thick, u, nrm, fam, s, cap)
    return out


def _chain(idx: np.ndarray, lo: np.ndarray, hi: np.ndarray, off: np.ndarray, thick: np.ndarray, u: np.ndarray,
           nrm: np.ndarray, fam: float, s: float, cap: float) -> list[_Line]:
    """Pieces on one line (sorted along it) -> solid runs -> dashed chains."""
    solid_gap = SOLID_GAP_PT * s
    runs: list[list[int]] = []
    end = -1e18
    for i in idx.tolist():
        if runs and lo[i] - end <= solid_gap:
            runs[-1].append(i)
            end = max(end, hi[i])
        else:
            runs.append([i])
            end = hi[i]
    spans = [(float(min(lo[r])), float(max(hi[r])), r) for r in runs]
    out: list[_Line] = []
    k = 0
    n = len(spans)
    while k < n:
        # try a dashed chain starting here
        j = k
        while (j + 1 < n and spans[j][1] - spans[j][0] <= DASH_MAX_PT * s
               and spans[j + 1][1] - spans[j + 1][0] <= DASH_MAX_PT * s
               and DASH_GAP_MIN_PT * s <= spans[j + 1][0] - spans[j][1] <= DASH_GAP_MAX_PT * s):
            j += 1
        pieces = spans[k:j + 1]
        if len(pieces) >= DASH_MIN_PIECES:
            out.append(_make_line(pieces, off, thick, u, nrm, fam, _dash_class(pieces, s), hi - lo))
            k = j + 1
            continue
        a, b, r = spans[k]
        if (b - a) >= MIN_LONE_CAPS * cap * s:
            out.append(_make_line([spans[k]], off, thick, u, nrm, fam, "", hi - lo))
        k += 1
    return out


def _make_line(pieces: list, off: np.ndarray, thick: np.ndarray, u: np.ndarray, nrm: np.ndarray, fam: float,
               dash: str, length: Optional[np.ndarray] = None) -> _Line:
    members = [i for _a, _b, r in pieces for i in r]
    a, b = pieces[0][0], pieces[-1][1]
    if length is None:
        o = float(np.median(off[members]))
    else:
        # length-weighted median: a few short ticks beside a long stroke (merged with it when
        # they lie within the collinear tolerance) must not pull the stroke off its ink
        m = np.asarray(members)
        order = m[np.argsort(off[m], kind="stable")]
        cum = np.cumsum(np.maximum(length[order], 1e-6))
        o = float(off[order][int(np.searchsorted(cum, cum[-1] / 2.0))])
    p1, p2 = a * u + o * nrm, b * u + o * nrm
    return _Line(float(p1[0]), float(p1[1]), float(p2[0]), float(p2[1]), fam, float(np.median(thick[members])), dash)


def _dash_class(pieces: list, s: float) -> str:
    """A coarse dash pattern for a chain (so one pen keeps one key despite scan noise)."""
    lens = np.array([(b - a) / s for a, b, _ in pieces])
    gaps = np.array([(pieces[i + 1][0] - pieces[i][1]) / s for i in range(len(pieces) - 1)])
    if len(lens) >= 4:
        alt_long, alt_short = lens[0::2], lens[1::2]
        ml, ms = float(np.median(alt_long)), float(np.median(alt_short))
        if max(ml, ms) >= 2.5 * min(ml, ms) and min(ml, ms) <= 2.5:
            return "12 3 2 3"  # dash-dot: centre / grid / property lines
    d = float(np.median(lens))
    del gaps
    if d < 4.5:
        return "3 1.5"
    if d < 9.0:
        return "6 3"
    return "12 3"


# ------------------------------------------------------------------------- measuring


#: Lines measured per batch (cv2.remap maps are limited to 32767 rows).
MEASURE_BATCH = 1000


def _measure(lines: list[_Line], dark: np.ndarray, s: float) -> list[_Line]:
    """Ink width (integrated darkness across the stroke, pt) and tone (peak darkness)."""
    for k in range(0, len(lines), MEASURE_BATCH):
        _measure_batch(lines[k:k + MEASURE_BATCH], dark, s)
    return lines


def _measure_batch(lines: list[_Line], dark: np.ndarray, s: float) -> None:
    if not lines:
        return
    half = int(math.ceil(1.6 * MAX_STROKE_PT * s / 2.0)) + 2
    offs = np.arange(-half, half + 1, 0.5, dtype=np.float32)
    n_s = 24
    xs_all, ys_all = [], []
    for ln in lines:
        length = math.hypot(ln.x2 - ln.x1, ln.y2 - ln.y1)
        ux, uy = ((ln.x2 - ln.x1) / length, (ln.y2 - ln.y1) / length) if length > 0 else (1.0, 0.0)
        nx, ny = -uy, ux
        t = np.linspace(0.08, 0.92, n_s, dtype=np.float32) * length
        cx = ln.x1 + ux * t + 0.0
        cy = ln.y1 + uy * t + 0.0
        xs_all.append(cx[:, None] + nx * offs[None, :])
        ys_all.append(cy[:, None] + ny * offs[None, :])
    mx = np.concatenate(xs_all).astype(np.float32)
    my = np.concatenate(ys_all).astype(np.float32)
    prof = cv2.remap(dark, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0.0)
    prof = prof.reshape(len(lines), n_s, len(offs))
    c = len(offs) // 2
    win = max(2, int(round(1.5 * 2)))  # +-1.5 px around the fitted centre for the peak
    peak = prof[:, :, c - win:c + win + 1].max(axis=2)
    # contiguous region around the peak above 15% of it (neighbouring strokes excluded)
    above = prof >= np.maximum(0.15 * peak[..., None], 0.06)
    left = np.cumprod(above[:, :, :c + 1][:, :, ::-1], axis=2)[:, :, ::-1]
    right = np.cumprod(above[:, :, c:], axis=2)
    region = np.concatenate([left[:, :, :-1], right], axis=2).astype(bool)
    integral = (prof * region).sum(axis=2) * 0.5 / s  # 0.5 px sample spacing -> pt
    on = peak >= INK_DARKNESS  # samples on ink (dashed strokes: skip the gaps)
    for k, ln in enumerate(lines):
        sel = on[k]
        if sel.sum() >= 3:
            ln.ink = float(np.median(integral[k][sel]))
            ln.tone = float(np.median(peak[k][sel]))
        else:
            ln.ink = float(np.median(integral[k]))
            ln.tone = float(np.median(peak[k]))


def width_class(ink: float) -> float:
    for bound, value in WIDTH_CLASSES:
        if ink <= bound:
            return value
    return WIDTH_CLASSES[-1][1]


def tone_color(tone: float) -> str:
    return TONE_COLORS[0] if tone >= TONE_LIGHT else TONE_COLORS[1]


class PenClasses:
    """The page's stroke weights, found from the traced linework (see :data:`PEN_BIN`).

    A scan's ink widths cluster around the pens the drawing was plotted with; the class
    boundaries sit in the valleys between the clusters, so one pen keeps one style key
    and two close pens (a thin pipe and a wall) stay apart when the scan resolves them.
    Without enough linework the fixed :data:`WIDTH_CLASSES` ladder is used.
    """

    def __init__(self, inks: Sequence[float], lengths: Sequence[float]) -> None:
        self.bounds: list[float] = []  # log-ink boundaries
        self.values: list[float] = []  # style width per class
        v = np.log(np.maximum(np.asarray(inks, dtype=float), 1e-3))
        w = np.asarray(lengths, dtype=float)
        if len(v) < 20 or w.sum() <= 0:
            return
        lo = math.floor(v.min() / PEN_BIN) * PEN_BIN
        edges = np.arange(lo, v.max() + 2 * PEN_BIN, PEN_BIN)
        hist, _ = np.histogram(v, bins=edges, weights=w)
        sm = np.convolve(hist, [0.25, 0.5, 0.25], mode="same")
        peaks = [i for i in range(len(sm)) if sm[i] >= PEN_MIN_SHARE * w.sum()
                 and (i == 0 or sm[i] > sm[i - 1]) and (i == len(sm) - 1 or sm[i] >= sm[i + 1])]
        for a, b in zip(peaks, peaks[1:]):
            j = a + int(np.argmin(sm[a:b + 1]))
            if sm[j] <= PEN_VALLEY * min(sm[a], sm[b]):
                self.bounds.append(float(edges[j] + PEN_BIN / 2.0))
        cls = np.searchsorted(self.bounds, v)
        used: set[float] = set()
        for k in range(len(self.bounds) + 1):
            sel = cls == k
            if not sel.any():
                self.values.append(self.values[-1] + WIDTH_STEP if self.values else WIDTH_STEP)
                continue
            order = np.argsort(v[sel])
            cum = np.cumsum(w[sel][order])
            med = float(np.exp(v[sel][order][int(np.searchsorted(cum, cum[-1] / 2.0))]))
            val = max(WIDTH_STEP, round(med / WIDTH_STEP) * WIDTH_STEP)
            while round(val, 2) in used or (self.values and val <= self.values[-1]):
                val += WIDTH_STEP
            used.add(round(val, 2))
            self.values.append(round(val, 2))

    def width(self, ink: float) -> float:
        if not self.values:
            return width_class(ink)
        return self.values[int(np.searchsorted(self.bounds, math.log(max(ink, 1e-3))))]


#: Style widths are multiples of this (pt), like ``pdf_extract``'s quantized widths.
WIDTH_STEP = 0.05


def style_key(width: float, color: str, dashes: str, layer: str = "") -> str:
    """The ``pdf_extract`` stroke style key (a scan has no CAD layers; background linework
    found by :func:`tag_background` gets a non-pipe layer name such as ``SCAN-WALL``)."""
    return f"w{width:.2f}|{color}|{dashes}|{layer}"


# ---------------------------------------------------------------------------- output


#: The sheet border: strokes at least this share of the page side long, this close (share
#: of the page side) to an edge (CAD exports' border rectangles are dropped by pdf_extract),
#: and any stroke spanning :data:`SHEET_SPAN` of the page (title block separators).
BORDER_MIN_SPAN = 0.85
BORDER_EDGE = 0.06
SHEET_SPAN = 0.9


def _drop_sheet_border(lines: list[_Line], w: int, h: int) -> list[_Line]:
    """Drop the sheet border, sheet-spanning separators and the linework of a title block
    column / strip cut off by one (a scan has no layers to tell them from pipe)."""
    out = []
    cut_x, cut_y = float(w), float(h)
    joined = _border_spans(lines, w, h)
    for ln, edge_span in zip(lines, joined):
        horizontal = abs(ln.y2 - ln.y1) <= abs(ln.x2 - ln.x1)
        span = abs(ln.x2 - ln.x1) / w if horizontal else abs(ln.y2 - ln.y1) / h
        pos = ((ln.y1 + ln.y2) / 2.0 / h) if horizontal else ((ln.x1 + ln.x2) / 2.0 / w)
        # along the edge, the pieces of a border line broken by a wavy scan count together
        if span >= SHEET_SPAN or (max(span, edge_span) >= BORDER_MIN_SPAN and min(pos, 1.0 - pos) <= BORDER_EDGE):
            if span >= SHEET_SPAN and TITLE_BLOCK_ZONE[0] <= pos <= TITLE_BLOCK_ZONE[1]:
                if horizontal:
                    cut_y = min(cut_y, pos * h)
                else:
                    cut_x = min(cut_x, pos * w)
            continue
        out.append(ln)
    tol = 2.0
    return [ln for ln in out if not (min(ln.x1, ln.x2) >= cut_x - tol or min(ln.y1, ln.y2) >= cut_y - tol)]


#: A paper outline: two rules running edge to edge (share of the page side; a border keeps a
#: margin) placed symmetrically (within this share of the page side) about the page centre.
OUTLINE_SPAN, OUTLINE_SYMMETRY = 0.995, 0.01


def _paper_outline(lines: Sequence[_Line], w: int, h: int) -> list[_Line]:
    """The two sides of a smaller sheet printed fit to the page (a 30 x 42 sheet on 11 x 17
    paper: two rules running the page's full height, centred, with nothing outside them):
    copies of those strokes, or [] (the sheet border is dropped with the rest)."""
    for vertical in (True, False):
        side, across = (h, w) if vertical else (w, h)
        rules = []
        for ln in lines:
            if (abs(ln.x2 - ln.x1) <= abs(ln.y2 - ln.y1)) != vertical:
                continue
            span = abs(ln.y2 - ln.y1) if vertical else abs(ln.x2 - ln.x1)
            if span >= OUTLINE_SPAN * side:
                rules.append((((ln.x1 + ln.x2) if vertical else (ln.y1 + ln.y2)) / 2.0, ln))
        if len(rules) < 2:
            continue
        lo, hi = min(rules, key=lambda r: r[0]), max(rules, key=lambda r: r[0])
        if lo[0] >= 0.25 * across or hi[0] <= 0.75 * across or lo[0] < 0.01 * across:
            continue
        if abs(lo[0] - (across - hi[0])) > OUTLINE_SYMMETRY * across:
            continue
        outside = sum(1 for ln in lines
                      if (max(ln.x1, ln.x2) if vertical else max(ln.y1, ln.y2)) < lo[0] - 2.0
                      or (min(ln.x1, ln.x2) if vertical else min(ln.y1, ln.y2)) > hi[0] + 2.0)
        if outside > max(3, 0.005 * len(lines)):
            continue
        return [replace(lo[1]), replace(hi[1])]
    return []


#: A sheet-spanning separator this far across the page (share of the side) cuts off a
#: title block column (right) or strip (bottom).
TITLE_BLOCK_ZONE = (0.78, 0.97)
#: Pieces of one border line broken where a wavy scan bends it lie this close across (share
#: of the page side): their spans add up (:func:`_border_spans`).
BORDER_JOIN = 0.004


def _border_spans(lines: Sequence[_Line], w: int, h: int) -> list[float]:
    """Per stroke, the share of the page side covered by the axis line it lies on: the union
    of the horizontal (vertical) strokes at about its height (position) on the sheet."""
    out = [0.0] * len(lines)
    for horizontal in (True, False):
        side, across = (w, h) if horizontal else (h, w)
        rows = []
        for k, ln in enumerate(lines):
            if (abs(ln.y2 - ln.y1) <= abs(ln.x2 - ln.x1)) != horizontal:
                continue
            a, b = (ln.x1, ln.x2) if horizontal else (ln.y1, ln.y2)
            pos = ((ln.y1 + ln.y2) if horizontal else (ln.x1 + ln.x2)) / 2.0 / across
            rows.append((pos, min(a, b), max(a, b), k))
        rows.sort()
        i = 0
        while i < len(rows):
            j = i + 1
            while j < len(rows) and rows[j][0] - rows[j - 1][0] <= BORDER_JOIN:
                j += 1
            group = rows[i:j]
            covered = _union_length([(a, b) for _p, a, b, _k in group]) / side
            for _p, _a, _b, k in group:
                out[k] = covered
            i = j
    return out


# ----------------------------------------------------------------- background linework

#: Background filter (:func:`tag_background`); off, every traced stroke is a pipe candidate.
BACKGROUND_FILTER = True
#: Layer names given to background strokes. ``pipe_styles.classify_layer`` never takes them
#: for pipe, and the estimator sees them (and can override them) in the Line styles panel.
LAYER_GRID, LAYER_WALL, LAYER_OUTLINE, LAYER_DUCT = "SCAN-GRID", "SCAN-WALL", "SCAN-FIXT-OUTLINE", "SCAN-DUCT"
LAYER_SYMBOL, LAYER_ANNO, LAYER_CLOUD = "SCAN-SYMB", "SCAN-ANNO", "SCAN-REVS"
#: The paper outline of a sheet printed fit to smaller paper (:func:`_paper_outline`).
LAYER_FRAME = "SCAN-BORDER"  # "BORD": never a pipe layer (pipe_styles.classify_layer)
#: Grid bubbles: round closed shapes of this radius (pt) with a stroke leaving them along a
#: radius; every stroke of that family within GRID_AXIS_PT of the axis is grid, when they
#: add up to GRID_MIN_SPAN of the page side.
GRID_BUBBLE_PT = (3.0, 14.0)
GRID_BUBBLE_MIN_VERTICES = 10
GRID_AXIS_PT = 0.7
GRID_MIN_SPAN = 0.25
#: ... except solid strokes on the axis with this many times the grid pen's ink width (a
#: pipe or wall drawn along the grid line).
GRID_PEN_RATIO = 1.8
#: Double lines (walls, duct sides): parallel strokes DOUBLE_GAP_PT apart, each covered by
#: the other(s) along DOUBLE_COVER of its length, of similar weight (ink ratio at most
#: DOUBLE_INK_RATIO).
DOUBLE_GAP_PT = (1.4, 8.0)
#: ... and up to WIDE_WALL_PT[0] apart when both are at least WIDE_WALL_PT[1] long and drawn
#: with the same pen (thick walls on enlarged plans).
WIDE_WALL_PT = (16.0, 60.0)
DOUBLE_COVER = 0.6
DOUBLE_INK_RATIO = 2.0
#: Walls run in these directions; parallel 30 / 60 degree pairs are pipe bundles in
#: isometric riser diagrams.
WALL_ANGLES = (0.0, 90.0, 45.0, 135.0)
#: Ducts: double lines up to DUCT_GAP_MAX_PT apart with a duct size callout between them.
DUCT_GAP_MAX_PT = 40.0
#: Closed outlines (fixtures, equipment, boxes): strokes joined end to end into closed
#: chains (ends within OUTLINE_JOIN_PX + the stroke thickness), at least 3 strokes.
OUTLINE_JOIN_PX = 2.0
#: A stroke parallel to a pipe label within this many cap heights of it (or ending at the
#: label's gap) is kept whatever the tests above say: the label says it is pipe.
LABEL_REACH_CAPS = 2.5
#: ... the nearest such stroke, and any within this many cap heights of it.
LABEL_SAME_LINE_CAPS = 0.5
#: ... unless strokes on both sides bracket the text within this many times its height, the
#: text centred between them (clearances differing by at most this share of the band).
LABEL_BRACKET = 1.5
LABEL_CENTRED = 0.25


@dataclass
class _Geo:
    """Per-line geometry in px along / across each line's own family direction."""

    u: np.ndarray  # (n, 2) unit direction
    off: np.ndarray  # (n,) offset across (along the normal)
    lo: np.ndarray  # (n,) start along
    hi: np.ndarray  # (n,) end along
    length: np.ndarray

    @staticmethod
    def of(lines: Sequence[_Line]) -> "_Geo":
        a = np.radians(np.array([ln.angle for ln in lines], dtype=float))
        u = np.stack([np.cos(a), -np.sin(a)], 1)
        nrm = np.stack([-u[:, 1], u[:, 0]], 1)
        p1 = np.array([[ln.x1, ln.y1] for ln in lines], dtype=float)
        p2 = np.array([[ln.x2, ln.y2] for ln in lines], dtype=float)
        t1, t2 = (p1 * u).sum(1), (p2 * u).sum(1)
        off = (((p1 + p2) / 2.0) * nrm).sum(1)
        return _Geo(u, off, np.minimum(t1, t2), np.maximum(t1, t2), np.hypot(*(p2 - p1).T))


def _join_along_shapes(lines: list[_Line], shapes: Sequence[_Shape], s: float) -> list[_Line]:
    """Join two pieces of one dashed line broken where a small closed shape sits on it.

    A tag box or oval drawn on a line (a room number on a callout boundary) shares a stretch
    of it with its own outline, and that stretch goes with the shape's ring when the ring is
    taken out of the stroke image. When the break lies along a side of the shape, the line
    runs on under it."""
    if not shapes:
        return lines
    boxes = [(sh.pts[:, 0].min(), sh.pts[:, 1].min(), sh.pts[:, 0].max(), sh.pts[:, 1].max()) for sh in shapes]
    tol = max(1.0, COLLINEAR_PT * s)
    edge = 1.5 * s
    along = edge + DASH_GAP_MAX_PT * s
    gone: set[int] = set()
    for fam in AXIS_ANGLES:
        vertical = fam == 90.0
        idx = [i for i, ln in enumerate(lines) if ln.angle == fam and ln.dash]

        def span(ln: _Line) -> tuple[float, float, float]:
            if vertical:
                return ln.x1, min(ln.y1, ln.y2), max(ln.y1, ln.y2)
            return ln.y1, min(ln.x1, ln.x2), max(ln.x1, ln.x2)

        rows = sorted((span(lines[i]) + (i,) for i in idx), key=lambda r: (round(r[0] / tol), r[1]))
        for a, b in zip(rows, rows[1:]):
            (oa, _la, ha, ia), (ob, lb, _hb, ib) = a, b
            if abs(oa - ob) > tol or lb <= ha or ia in gone or lines[ia].dash != lines[ib].dash:
                continue
            for x0, y0, x1, y1 in boxes:
                lo_, hi_, e0, e1 = (y0, y1, x0, x1) if vertical else (x0, x1, y0, y1)
                # the ring's erased band, and a dash gap, may lie between the shape and a piece
                if lo_ - along <= ha and lb <= hi_ + along and min(abs(oa - e0), abs(oa - e1)) <= edge:
                    la, lbb = lines[ia], lines[ib]
                    if vertical:
                        lbb.y1, lbb.y2 = min(la.y1, la.y2, lbb.y1, lbb.y2), max(la.y1, la.y2, lbb.y1, lbb.y2)
                    else:
                        lbb.x1, lbb.x2 = min(la.x1, la.x2, lbb.x1, lbb.x2), max(la.x1, la.x2, lbb.x1, lbb.x2)
                    gone.add(ia)
                    break
    return [ln for i, ln in enumerate(lines) if i not in gone]


#: Scalloped strokes (:func:`_scalloped`): a "dashed" chain at least this many of whose
#: breaks (and at least SCALLOP_MIN_GAPS of them) have ink beside them.
SCALLOP_DIRTY = 0.75
SCALLOP_MIN_GAPS = 3
#: Beside a break: SCALLOP_SIDE_PT (from, to) across the stroke.
SCALLOP_SIDE_PT = (0.8, 2.0)
#: ... while beside the middle of the dashes (the tops of the arcs) the paper is clean: at
#: most this share of them has ink there (a line drawn alongside has ink beside all of them).
SCALLOP_MID_DIRTY = 0.25


def _scalloped(lines: Sequence[_Line], ink: np.ndarray, s: float) -> np.ndarray:
    """Dashed-looking chains that are the envelope of a row of arcs (revision clouds,
    scalloped outlines), not a dashed pen (:func:`_dirty_breaks`)."""
    return _dirty_breaks(lines, ink, s)[0]


def _dirty_breaks(lines: Sequence[_Line], ink: np.ndarray, s: float) -> tuple[np.ndarray, np.ndarray]:
    """(scalloped, crowded): dashed-looking chains with ink right beside nearly every break.

    The tracer sees the flat tops of a revision cloud's arcs as dashes. The breaks of a
    dashed line are clean paper; between two arcs the ink curves away to one side, so nearly
    every break of a scalloped edge has ink right beside it (a dashed line has some only
    where another line crosses it), while beside the top of each arc there is none: those
    are ``scalloped`` (the revision-cloud layer :data:`LAYER_CLOUD`). A dashed chain with ink
    beside its dashes as well as its breaks runs tight along other linework (``crowded``):
    hidden and overhead lines along walls, hatching read as dashes, but also a dashed pipe
    drawn in a wall, so :func:`tag_background` sets those aside only when no pipe label
    names them."""
    out = np.zeros(len(lines), dtype=bool)
    crowded = np.zeros(len(lines), dtype=bool)
    h, w = ink.shape
    step = max(0.5, 0.25 * s)
    sides = np.arange(SCALLOP_SIDE_PT[0], SCALLOP_SIDE_PT[1] + 1e-9, 0.4) * s
    for k, ln in enumerate(lines):
        if not ln.dash:
            continue
        length = math.hypot(ln.x2 - ln.x1, ln.y2 - ln.y1)
        if length <= 0:
            continue
        u = np.array([ln.x2 - ln.x1, ln.y2 - ln.y1]) / length
        nv = np.array([-u[1], u[0]])
        t = np.linspace(0.0, length, int(length / step) + 1)

        def at(off: float) -> np.ndarray:
            xi = np.clip(np.round(ln.x1 + u[0] * t + nv[0] * off).astype(np.int64), 0, w - 1)
            yi = np.clip(np.round(ln.y1 + u[1] * t + nv[1] * off).astype(np.int64), 0, h - 1)
            return ink[yi, xi]

        centre = at(0.0) | at(0.5) | at(-0.5)
        beside = np.zeros(len(t), dtype=bool)
        for o in sides:
            beside |= at(float(o)) | at(-float(o))
        edges = np.diff(np.r_[1, centre.astype(np.int8), 1])
        starts, ends = np.flatnonzero(edges == -1), np.flatnonzero(edges == 1)
        gaps = [(a, b) for a, b in zip(starts, ends) if a > 0 and b < len(t)]
        if len(gaps) < SCALLOP_MIN_GAPS:
            continue
        dirty = sum(1 for a, b in gaps if beside[a:b].any())
        if dirty < SCALLOP_DIRTY * len(gaps):
            continue
        # the middle half of every dash between two breaks
        mids = [(e + (s_ - e) // 4, s_ - (s_ - e) // 4) for (_a, e), (s_, _b) in zip(gaps, gaps[1:]) if s_ - e >= 2]
        mid_dirty = sum(1 for a, b in mids if beside[a:max(b, a + 1)].any())
        out[k] = not mids or mid_dirty <= SCALLOP_MID_DIRTY * len(mids)
        crowded[k] = not out[k]
    return out, crowded


def tag_background(lines: list[_Line], shapes: Sequence[_Shape], texts: Sequence[TextSpan], s: float, cap: float,
                   w: int, h: int, *, crowded: Optional[np.ndarray] = None) -> dict[str, int]:
    """Give the traced strokes that are building / sheet linework a background layer (in place).

    At scan resolution walls, grid lines, ductwork and fixture outlines are drawn with pens
    that measure like thin pipe, so the pen classes cannot tell them apart. Their shapes can:

    * **grid lines** (:data:`LAYER_GRID`): a stroke leaving a grid bubble (a round closed
      shape) along its radius, and every stroke on that axis across the sheet;
    * **ductwork** (:data:`LAYER_DUCT`): two parallel strokes a duct width apart with a duct
      size (``18x12``, ``12"Ø``) between them, and the double lines joined to them;
    * **double lines** (:data:`LAYER_WALL`): two parallel strokes of similar weight a wall
      thickness apart, each running alongside the other for most of its length;
    * **closed outlines** (:data:`LAYER_OUTLINE`): strokes joined end to end into closed
      chains (fixtures, equipment, boxes, room outlines; a pipe run ends somewhere), and
      strokes running from one background stroke to another (partitions inside them);
    * **leaders** (:data:`LAYER_ANNO`): short lone strokes ending on a tag (a small closed
      shape with text inside);
    * **crowded dashes** (:data:`LAYER_CLOUD`, ``crowded``): dashed chains running tight
      along other linework (:func:`_dirty_breaks`).

    Double lines pair by pen (:func:`_double_lines`): the faces of a wall are each other's
    closest pen, so a pipe running along a wall, or a fixture edge on it, is not taken for
    its other face; a solid stroke on a grid axis (a wall face the grid runs along) still
    partners the other face, and thick walls of enlarged plans (up to :data:`WIDE_WALL_PT`)
    pair when both strokes are long and drawn with one pen.

    A stroke a pipe label annotates (parallel to it, within :data:`LABEL_REACH_CAPS` cap
    heights, including the two sides of an inline label's gap) is never tagged, a closed
    chain holding one is kept whole, and a stroke ending on a labelled one (a branch) is
    not taken for a wall. The strokes stay on the page (fixture matching and the viewer
    still see them); only their style says "not pipe". Returns counts per layer.
    """
    n = len(lines)
    if not BACKGROUND_FILTER or n == 0:
        return {}
    geo = _Geo.of(lines)
    keep = _along_runs(lines, geo, _label_protected(lines, geo, texts, s, cap), s)
    branch = keep | _touching(lines, geo, keep, ~keep, s).any(axis=1)
    tag = [""] * n
    for i in np.flatnonzero(_grid_axes(lines, geo, shapes, s, w, h) & ~keep):
        tag[i] = LAYER_GRID
    for i in np.flatnonzero(_ducts(lines, geo, texts, s) & ~keep):
        tag[i] = tag[i] or LAYER_DUCT
    for i in np.flatnonzero(_underlines(lines, geo, texts, s) & ~keep):
        tag[i] = tag[i] or LAYER_ANNO
    for i in np.flatnonzero(_tag_leaders(lines, shapes, texts, s, cap) & ~keep):
        tag[i] = tag[i] or LAYER_ANNO
    if crowded is not None and len(crowded) == n:
        # dashed chains tight along other linework (:func:`_dirty_breaks`), unless labelled
        for i in np.flatnonzero(crowded & ~keep):
            tag[i] = tag[i] or LAYER_CLOUD
    # a pipe beside a grid line or a duct side is no wall; but a solid stroke on a grid axis
    # is a wall face the grid line runs along (exterior walls are often gridded on a face),
    # so it partners the wall's other face
    free = np.array([t not in (LAYER_DUCT, LAYER_GRID) and ln.angle in WALL_ANGLES for t, ln in zip(tag, lines)])
    faces = np.array([t == LAYER_GRID and not ln.dash and ln.angle in WALL_ANGLES for t, ln in zip(tag, lines)])
    # a labelled stroke is pipe, so it is nobody's other face either
    for i in np.flatnonzero(_double_lines(lines, geo, s, free & ~keep, faces & ~keep) & ~branch):
        tag[i] = tag[i] or LAYER_WALL
    links = _end_links(lines, s)
    # closed chains: first on their own, then closed against the background found so far
    # (a fixture box drawn against a wall, the cross inside a diffuser)
    free = np.array([not t for t in tag])
    for i in _closed_chains(links, free, np.zeros((n, 2), dtype=bool), keep):
        tag[i] = LAYER_OUTLINE
    bg = np.array([bool(t) for t in tag])
    anchored = _touching(lines, geo, bg, ~bg, s)
    for i in _closed_chains(links, ~bg, anchored, keep):
        tag[i] = LAYER_OUTLINE
    counts: dict[str, int] = {}
    for ln, t in zip(lines, tag):
        if t:
            ln.layer = t
            counts[t] = counts.get(t, 0) + 1
    return counts


def _touching(lines: Sequence[_Line], geo: _Geo, targets: np.ndarray, cand: np.ndarray, s: float) -> np.ndarray:
    """Per stroke and end ``(n, 2)``: the end of a candidate lies on a target stroke (its end or side)."""
    hit = np.zeros((len(lines), 2), dtype=bool)
    t_idx, c_idx = np.flatnonzero(targets), np.flatnonzero(cand)
    if not len(t_idx) or not len(c_idx):
        return hit
    segs = shapely.linestrings([[(lines[i].x1, lines[i].y1), (lines[i].x2, lines[i].y2)] for i in t_idx])
    tree = shapely.STRtree(segs)
    reach = OUTLINE_JOIN_PX + 1.5 * max(float(max(ln.thick for ln in lines)), 1.0)
    for k in (0, 1):
        pts = shapely.points([(lines[i].x1, lines[i].y1) if k == 0 else (lines[i].x2, lines[i].y2) for i in c_idx])
        p_i, t_i = tree.query(pts, predicate="dwithin", distance=reach)
        ok = c_idx[p_i] != t_idx[t_i]
        hit[c_idx[np.unique(p_i[ok])], k] = True
    return hit


def _label_protected(lines: Sequence[_Line], geo: _Geo, texts: Sequence[TextSpan], s: float,
                     cap: float) -> np.ndarray:
    """Strokes a pipe label names: the nearest parallel stroke beside the label (or ending at
    its inline gap), or, for a label on a leader, the strokes at the leader's far end. Text
    centred in the band between two strokes and nearly filling it is written inside a double
    line (a note in a wall), not beside a pipe: it names neither (:data:`LABEL_BRACKET`)."""
    keep = np.zeros(len(lines), dtype=bool)
    if not len(lines):
        return keep
    reach = LABEL_REACH_CAPS * max(cap, 0.5) * s
    segs = shapely.linestrings([[(ln.x1, ln.y1), (ln.x2, ln.y2)] for ln in lines])
    tree = shapely.STRtree(segs)
    for t in texts:
        if not t.text or len(t.text) > 40 or not _is_pipe_label(t.text):
            continue
        x0, y0, x1, y1 = (v * s for v in t.bbox)
        c = np.array([(x0 + x1) / 2.0, (y0 + y1) / 2.0])
        a = math.radians(float(t.angle or 0.0))
        tu = np.array([math.cos(a), -math.sin(a)])
        tips = _leader_tips(lines, geo, segs, tree, (x0, y0, x1, y1), tu, s, cap)
        if tips:
            # the label is written away from its pipe; the leader lands on it
            for tip in tips:
                hit = tree.query(shapely.Point(*tip), predicate="dwithin", distance=LEADER_LAND_CAPS * cap * s)
                keep[hit] = True
            continue
        half = 0.5 * (abs(tu[0]) * (x1 - x0) + abs(tu[1]) * (y1 - y0))
        par = np.abs(geo.u @ tu) >= math.cos(math.radians(10.0))
        nrm = np.stack([-geo.u[:, 1], geo.u[:, 0]], 1)
        signed = nrm @ c - geo.off  # parallel strokes share their family's normal
        across = np.abs(signed)
        along = geo.u @ c
        near = (along >= geo.lo - half - reach) & (along <= geo.hi + half + reach)
        cand = par & (across <= reach) & near
        if cand.any():
            # text centred between two strokes that it nearly fills the space between is
            # written inside a double line (a note in a wall's poche); a pipe label is set
            # beside its pipe, off the middle of any band, or in a gap of it
            side = signed > 0.0
            tall = abs(tu[0]) * (y1 - y0) + abs(tu[1]) * (x1 - x0)  # the text's height
            if (cand & side).any() and (cand & ~side).any():
                d1, d2 = across[cand & side].min(), across[cand & ~side].min()
                if d1 + d2 <= LABEL_BRACKET * tall and abs(d1 - d2) <= LABEL_CENTRED * (d1 + d2):
                    continue
            # the label names the stroke it is written on or beside: the nearest one(s), not
            # a wall face a little further across (a label between a wall and its pipe)
            keep |= cand & (across <= across[cand].min() + LABEL_SAME_LINE_CAPS * max(cap, 0.5) * s)
    return keep


#: Leaders (:func:`_leader_tips`): a stroke across the label's direction starting within
#: LEADER_START_CAPS of the label box, free at that end, LEADER_LEN_CAPS long; the strokes
#: within LEADER_LAND_CAPS of its far end are the labelled pipe.
LEADER_START_CAPS = 0.8
LEADER_LEN_CAPS = (1.5, 12.0)
LEADER_LAND_CAPS = 0.8


def _leader_tips(lines: Sequence[_Line], geo: _Geo, segs: np.ndarray, tree: Any, box: tuple[float, float, float, float],
                 tu: np.ndarray, s: float, cap: float) -> list[np.ndarray]:
    """Far ends (px) of leader lines drawn from a label to its pipe.

    A leader starts at the label (one end within :data:`LEADER_START_CAPS` cap heights of its
    box, touching no other stroke there: a branch pipe ending on its main next to an inline
    label is joined to the main) and runs away from it across the label's direction."""
    c = cap * s
    x0, y0, x1, y1 = box
    m = LEADER_START_CAPS * c
    near_box = shapely.box(x0 - m, y0 - m, x1 + m, y1 + m)
    tips: list[np.ndarray] = []
    for i in tree.query(near_box, predicate="intersects").tolist():
        ln = lines[i]
        if not LEADER_LEN_CAPS[0] * c <= geo.length[i] <= LEADER_LEN_CAPS[1] * c or ln.dash:
            continue
        if abs(float(geo.u[i] @ tu)) > math.cos(math.radians(30.0)):
            continue  # along the label: the pipe itself, not a leader
        ends = [np.array([ln.x1, ln.y1]), np.array([ln.x2, ln.y2])]
        d = [shapely.distance(near_box, shapely.Point(*e)) for e in ends]
        if min(d) > 0.0 or max(d) <= 0.0:
            continue  # one end at the label, the other away from it
        start, tip = (ends[0], ends[1]) if d[0] <= d[1] else (ends[1], ends[0])
        others = [j for j in tree.query(shapely.Point(*start), predicate="dwithin", distance=max(1.0, ln.thick) + 1.0)
                  .tolist() if j != i]
        if others:
            continue
        tips.append(tip)
    return tips


#: A tag's text is at most this share of the tag's smaller side.
TAG_TEXT_FILL = 0.8
#: Tags are at most this many cap heights long.
TAG_MAX_CAPS = 6.0


def _tag_leaders(lines: Sequence[_Line], shapes: Sequence[_Shape], texts: Sequence[TextSpan], s: float,
                 cap: float) -> np.ndarray:
    """Strokes ending on a tag: a small closed shape with text inside (fixture tags, keynote
    hexagons, equipment tags). A tag is annotation, so a stroke drawn to it is its leader;
    a pipe ends at a fixture, a riser circle or another pipe, never at a tag."""
    out = np.zeros(len(lines), dtype=bool)
    if not len(lines) or not shapes or not texts:
        return out
    # a lone round glyph is a ring read as a letter (a drain, a cleanout), not a tag's text
    boxes = np.array([[v * s for v in t.bbox] for t in texts
                      if t.text and re.search(r"[A-Za-z0-9]", t.text) and t.text.strip() not in ("O", "o", "0")])
    if not len(boxes):
        return out
    cx, cy = (boxes[:, 0] + boxes[:, 2]) / 2.0, (boxes[:, 1] + boxes[:, 3]) / 2.0
    th = np.minimum(boxes[:, 2] - boxes[:, 0], boxes[:, 3] - boxes[:, 1])  # across the text line
    rings = []
    for sh in shapes:
        x0, y0 = sh.pts.min(axis=0)
        x1, y1 = sh.pts.max(axis=0)
        if max(x1 - x0, y1 - y0) > TAG_MAX_CAPS * cap * s:
            continue  # a fixture or equipment outline, not a tag
        # text written inside the shape, smaller than it (a drain or cleanout ring read as an
        # "O" is the shape itself, not a tag)
        inside = ((cx > x0) & (cx < x1) & (cy > y0) & (cy < y1) & (th <= TAG_TEXT_FILL * min(x1 - x0, y1 - y0))).any()
        if inside:
            rings.append(shapely.LinearRing(sh.pts))
    if not rings:
        return out
    tree = shapely.STRtree(rings)
    geo = _Geo.of(lines)
    fams = np.array([ln.angle for ln in lines])
    tol = max(1.0, COLLINEAR_PT * s)
    short = geo.length <= LEADER_LEN_CAPS[1] * cap * s
    for k in (0, 1):
        pts = shapely.points([(ln.x1, ln.y1) if k == 0 else (ln.x2, ln.y2) for ln in lines])
        reach = np.array([OUTLINE_JOIN_PX + ln.thick for ln in lines])
        p_i, _r = tree.query(pts, predicate="dwithin", distance=float(reach.max()))
        for i, r in zip(p_i.tolist(), _r.tolist()):
            if out[i] or not short[i] or shapely.distance(pts[i], rings[r]) > reach[i]:
                continue
            # a leader is a lone stroke; a pipe run passing a tag (a valve tag beside it) goes on
            # past a break (the valve symbol) in line with itself
            along = (fams == fams[i]) & (np.abs(geo.off - geo.off[i]) <= tol) & (np.arange(len(lines)) != i) \
                & (geo.lo <= geo.hi[i] + RUN_GAP_PT * s) & (geo.hi >= geo.lo[i] - RUN_GAP_PT * s)
            if not along.any():
                out[i] = True
    return out


_WORD_RE = re.compile(r"[A-Za-z]{4,}")


def _underlines(lines: Sequence[_Line], geo: _Geo, texts: Sequence[TextSpan], s: float) -> np.ndarray:
    """Horizontal strokes right under a line of words (view title bars, underlined notes)."""
    out = np.zeros(len(lines), dtype=bool)
    horiz = np.array([ln.angle == 0.0 and not ln.dash for ln in lines])  # a title bar is a solid stroke
    if not horiz.any():
        return out
    y = np.array([(ln.y1 + ln.y2) / 2.0 for ln in lines])
    thick = np.array([ln.thick for ln in lines])
    x0s = np.array([min(ln.x1, ln.x2) for ln in lines])
    x1s = np.array([max(ln.x1, ln.x2) for ln in lines])
    for t in texts:
        if not t.text or abs(float(t.angle or 0.0)) > 1.0 or not _WORD_RE.search(t.text) or _is_pipe_label(t.text):
            continue
        tx0, ty0, tx1, ty1 = (v * s for v in t.bbox)
        size = max(float(t.size or 0.0), 1.0) * s
        below = y - ty1
        ov = np.minimum(x1s, tx1) - np.maximum(x0s, tx0)
        near = (below >= -thick) & (below <= 0.8 * size + thick)
        out |= horiz & near & (ov >= 0.5 * np.minimum(tx1 - tx0, x1s - x0s))
    return out


#: A labelled run continues across breaks (crossings, tees, scan dropouts) up to this (pt).
RUN_GAP_PT = 8.0


def _along_runs(lines: Sequence[_Line], geo: _Geo, keep: np.ndarray, s: float) -> np.ndarray:
    """``keep`` grown along each kept stroke's line: collinear strokes continuing it across
    breaks of up to :data:`RUN_GAP_PT` (the rest of the labelled run)."""
    out = keep.copy()
    if not out.any():
        return out
    fams = np.array([ln.angle for ln in lines])
    thick = np.array([ln.thick for ln in lines])
    tol = max(1.0, COLLINEAR_PT * s)
    stack = list(np.flatnonzero(out))
    while stack:
        i = stack.pop()
        cand = (~out & (fams == fams[i]) & (np.abs(geo.off - geo.off[i]) <= tol + (thick + thick[i]) / 4.0)
                & (geo.lo <= geo.hi[i] + RUN_GAP_PT * s) & (geo.hi >= geo.lo[i] - RUN_GAP_PT * s))
        for j in np.flatnonzero(cand):
            out[j] = True
            stack.append(int(j))
    return out


def _grid_axes(lines: Sequence[_Line], geo: _Geo, shapes: Sequence[_Shape], s: float, w: int,
               h: int) -> np.ndarray:
    out = np.zeros(len(lines), dtype=bool)
    nrm = np.stack([-geo.u[:, 1], geo.u[:, 0]], 1)
    fams = np.array([ln.angle for ln in lines])
    thick = np.array([ln.thick for ln in lines])
    p1 = np.array([[ln.x1, ln.y1] for ln in lines])
    p2 = np.array([[ln.x2, ln.y2] for ln in lines])
    ink = np.array([ln.ink for ln in lines])
    solid = np.array([not ln.dash for ln in lines])
    done: set[tuple[float, int]] = set()
    for sh in shapes:
        # a small circle at scan resolution may not pass the curve test; its outline still has
        # many vertices (a hexagon tag has six to eight), and it is round (checked below)
        if len(sh.pts) < 6 or (not sh.curved and len(sh.pts) < GRID_BUBBLE_MIN_VERTICES):
            continue
        c = (sh.pts.min(axis=0) + sh.pts.max(axis=0)) / 2.0  # vertices bunch where the outline bends
        rad = np.hypot(*(sh.pts - c).T)
        r = float(rad.mean())
        if not (GRID_BUBBLE_PT[0] * s <= r <= GRID_BUBBLE_PT[1] * s) or rad.max() > 1.35 * max(rad.min(), 1e-6):
            continue
        across = np.abs(nrm @ c - geo.off)
        tc = geo.u @ c
        end_d = np.minimum(np.hypot(*(p1 - c).T), np.hypot(*(p2 - c).T))
        outside = (tc <= geo.lo + 0.5 * r) | (tc >= geo.hi - 0.5 * r)
        radial = (across <= 0.35 * r) & (end_d <= r + 6.0 * s) & outside & (geo.length >= 1.0 * r)
        for i in np.flatnonzero(radial):
            fam = float(fams[i])
            o = float(nrm[i] @ c)
            key = (fam, int(round(o / max(1.0, GRID_AXIS_PT * s))))
            if key in done:
                continue
            done.add(key)
            on = (fams == fam) & (np.abs(geo.off - o) <= GRID_AXIS_PT * s + thick / 2.0)
            side = abs(geo.u[i, 0]) * w + abs(geo.u[i, 1]) * h
            if geo.length[on].sum() >= GRID_MIN_SPAN * side:
                # a clearly heavier solid line drawn on the axis is a pipe or wall running
                # along the grid line (a storm leader down a column line), not the grid line
                # (the grid's pen: the length-weighted median ink on the axis)
                order = np.flatnonzero(on)[np.argsort(ink[on])]
                cum = np.cumsum(geo.length[order])
                pen = float(ink[order[int(np.searchsorted(cum, cum[-1] / 2.0))]])
                out |= on & ~(solid & (ink > GRID_PEN_RATIO * pen))
    return out


def _double_lines(lines: Sequence[_Line], geo: _Geo, s: float, among: np.ndarray,
                  partners: Optional[np.ndarray] = None) -> np.ndarray:
    """Strokes of ``among`` that are one face of a wall: a parallel stroke drawn with the same
    pen (:func:`_pen_distance`) a wall thickness away runs alongside for most of their length.

    The two faces of a wall are each other's closest pen among the strokes beside them, so a
    pair counts only when neither stroke has a clearly closer pen beside it along most of the
    pair: a pipe running along a wall (or inside it) pairs with a face, but along that stretch
    the face's best partner is the wall's other face.
    ``partners`` are strokes that may be the other face without being tagged themselves.
    """
    n = len(lines)
    pool = among | partners if partners is not None else among
    _covered, pairs = _parallel_pairs(lines, geo, DOUBLE_GAP_PT[0] * s, WIDE_WALL_PT[0] * s, pool)
    out = np.zeros(n, dtype=bool)
    # a thick wall on an enlarged plan (an exterior wall at 1/4" = 1'-0" is 12 pt and more):
    # only long strokes drawn with one pen
    wide = [abs(geo.off[i] - geo.off[j]) > DOUBLE_GAP_PT[1] * s for i, j, _lo, _hi in pairs]
    face = partners if partners is not None else np.zeros(n, dtype=bool)

    def same_pen(i: int, j: int) -> bool:
        a, b = lines[i], lines[j]
        if bool(a.dash) != bool(b.dash) or abs(math.log(max(a.ink, 1e-3) / max(b.ink, 1e-3))) > 2 * PEN_MARGIN:
            return False
        # a face under a grid line is darkened by it: its weight still tells, its tone does not
        return bool(face[i] or face[j]) or abs(a.tone - b.tone) <= PEN_MARGIN

    pairs = [pr for pr, w_ in zip(pairs, wide) if not w_ or (
        min(geo.length[pr[0]], geo.length[pr[1]]) >= WIDE_WALL_PT[1] * s and same_pen(pr[0], pr[1]))]
    if not pairs:
        return out
    dist = [_pen_distance(lines[i], lines[j]) for i, j, _lo, _hi in pairs]
    by_line: dict[int, list[int]] = {}
    for k, (i, j, _lo, _hi) in enumerate(pairs):
        by_line.setdefault(i, []).append(k)
        by_line.setdefault(j, []).append(k)

    def outmatched(k: int, end: int) -> bool:
        """Stroke ``end`` of pair ``k`` has a clearly closer pen beside it along most of the pair."""
        lo, hi = pairs[k][2], pairs[k][3]
        better = [(max(lo, pairs[q][2]), min(hi, pairs[q][3])) for q in by_line[end]
                  if q != k and dist[q] < dist[k] - PEN_MARGIN]
        better = [(a, b) for a, b in better if b > a]
        return bool(better) and _union_length(better) >= 0.5 * (hi - lo)

    cover: list[list[tuple[float, float]]] = [[] for _ in range(n)]
    for k, (i, j, lo, hi) in enumerate(pairs):
        if dist[k] <= PEN_MAX and not outmatched(k, i) and not outmatched(k, j):
            cover[i].append((lo, hi))
            cover[j].append((lo, hi))
    for i in np.flatnonzero(among):
        if cover[i] and _union_length(cover[i]) >= DOUBLE_COVER * geo.length[i]:
            out[i] = True
    return out


#: Pen distance (:func:`_pen_distance`): a tone difference of 1 (black against paper) weighs
#: this much against the log of the ink-width ratio; a pair within PEN_MARGIN of a stroke's
#: best partner is as good as the best.
PEN_TONE_WEIGHT = 2.0
PEN_MARGIN = 0.15
PEN_DASH_PENALTY = 0.5
#: Two strokes further apart than this are never the two faces of one wall.
PEN_MAX = 1.0


def _pen_distance(a: _Line, b: _Line) -> float:
    """How unlike the pens of two strokes are: ink-width ratio (log), darkness, and line type
    (solid / dashed)."""
    d = abs(math.log(max(a.ink, 1e-3) / max(b.ink, 1e-3))) + PEN_TONE_WEIGHT * abs(a.tone - b.tone)
    # a faint solid line on a noisy scan breaks into pieces that pass for dashes, so a dash
    # mismatch weighs heavily without ruling the pair out
    return d + (PEN_DASH_PENALTY if bool(a.dash) != bool(b.dash) else 0.0)


def _parallel_pairs(lines: Sequence[_Line], geo: _Geo, gmin: float, gmax: float,
                    among: Optional[np.ndarray] = None) -> tuple[np.ndarray, list[tuple[int, int, float, float]]]:
    """Strokes (of ``among``) running alongside a parallel stroke of similar weight ``gmin..gmax``
    px away for :data:`DOUBLE_COVER` of their length, and the pairs ``(i, j, lo, hi)``."""
    n = len(lines)
    out = np.zeros(n, dtype=bool)
    fams = np.array([ln.angle if among is None or among[k] else -1.0 for k, ln in enumerate(lines)])
    ink = np.array([max(ln.ink, 1e-3) for ln in lines])
    cover: list[list[tuple[float, float]]] = [[] for _ in range(n)]
    pairs: list[tuple[int, int, float, float]] = []
    for fam in np.unique(fams[fams >= 0]):
        idx = np.flatnonzero(fams == fam)
        idx = idx[np.argsort(geo.off[idx], kind="stable")]
        offs = geo.off[idx]
        for a, i in enumerate(idx.tolist()):
            b = a + 1
            while b < len(idx) and offs[b] - offs[a] <= gmax:
                j = int(idx[b])
                b += 1
                if offs[b - 1] - offs[a] < gmin:
                    continue
                if max(ink[i], ink[j]) > DOUBLE_INK_RATIO * min(ink[i], ink[j]):
                    continue
                lo, hi = max(geo.lo[i], geo.lo[j]), min(geo.hi[i], geo.hi[j])
                if hi - lo <= 0:
                    continue
                cover[i].append((lo, hi))
                cover[j].append((lo, hi))
                pairs.append((i, j, float(lo), float(hi)))
    for i in range(n):
        if cover[i] and _union_length(cover[i]) >= DOUBLE_COVER * geo.length[i]:
            out[i] = True
    return out, pairs


def _ducts(lines: Sequence[_Line], geo: _Geo, texts: Sequence[TextSpan], s: float) -> np.ndarray:
    """Duct sides: double lines with a duct size between them, and the double lines joined to them."""
    from .pipe_styles import DUCT_SIZE_RE

    n = len(lines)
    out = np.zeros(n, dtype=bool)
    sizes = []
    for t in texts:
        if t.text and len(t.text) <= 16 and DUCT_SIZE_RE.match(t.text.upper()):
            x0, y0, x1, y1 = (v * s for v in t.bbox)
            sizes.append(np.array([(x0 + x1) / 2.0, (y0 + y1) / 2.0]))
    if not sizes:
        return out
    covered, pairs = _parallel_pairs(lines, geo, DOUBLE_GAP_PT[0] * s, DUCT_GAP_MAX_PT * s)
    nrm = np.stack([-geo.u[:, 1], geo.u[:, 0]], 1)
    for i, j, lo, hi in pairs:
        for c in sizes:
            along = float(geo.u[i] @ c)
            oi, oj = float(nrm[i] @ c) - geo.off[i], float(nrm[j] @ c) - geo.off[j]
            if lo - 2.0 * s <= along <= hi + 2.0 * s and oi * oj < 0:  # between the two lines
                out[i] = out[j] = True
                break
    if not out.any():
        return out
    # the rest of each duct: double lines joined end to end / end on side to a duct side
    while True:
        more = _touching(lines, geo, out, covered & ~out, s).any(axis=1)
        if not more.any():
            return out
        out |= more


def _union_length(spans: list[tuple[float, float]]) -> float:
    tot, end = 0.0, -1e18
    for a, b in sorted(spans):
        if b <= end:
            continue
        tot += b - max(a, end)
        end = b
    return tot


def _end_links(lines: Sequence[_Line], s: float) -> list[set[int]]:
    """Per stroke end (``i`` start, ``i + n`` end): the other strokes with an end there."""
    from scipy.spatial import cKDTree

    n = len(lines)
    linked: list[set[int]] = [set() for _ in range(2 * n)]
    if n < 2:
        return linked
    ends = np.array([[ln.x1, ln.y1] for ln in lines] + [[ln.x2, ln.y2] for ln in lines])
    thick = np.array([ln.thick for ln in lines] * 2)
    dashed = np.array([bool(ln.dash) for ln in lines] * 2)
    owner = np.r_[np.arange(n), np.arange(n)]
    gap = DASH_GAP_MAX_PT * s  # dashed sides of a box may stop a dash gap short of the corner
    pairs = cKDTree(ends).query_pairs(OUTLINE_JOIN_PX + 1.5 * float(thick.max()) + gap, output_type="ndarray")
    for e, f in pairs.tolist():
        a, b = int(owner[e]), int(owner[f])
        reach = OUTLINE_JOIN_PX + 1.5 * max(thick[e], thick[f]) + (gap if dashed[e] and dashed[f] else 0.0)
        if a == b or np.hypot(*(ends[e] - ends[f])) > reach:
            continue
        linked[e].add(b)
        linked[f].add(a)
    return linked


def _closed_chains(links: list[set[int]], cand: np.ndarray, anchored: np.ndarray, keep: np.ndarray) -> list[int]:
    """Candidate strokes on closed chains joined end to end (the 2-core of the end graph), an
    ``anchored`` end (on background linework) counting as joined. A chain holding a ``keep``
    stroke is left out whole."""
    n = len(cand)
    if n < 3 or not cand.any():
        return []
    alive = cand.copy()
    sets = [{b for b in links[e] if cand[b]} for e in range(2 * n)]
    users: list[list[int]] = [[] for _ in range(n)]  # stroke -> ends of other strokes joined to it
    for e in range(2 * n):
        for b in sets[e]:
            users[b].append(e)
    count = np.array([len(x) + (1 if anchored[e % n, e // n] else 0) for e, x in enumerate(sets)])
    queue = [i for i in np.flatnonzero(cand).tolist() if count[i] == 0 or count[i + n] == 0]
    while queue:
        i = queue.pop()
        if not alive[i]:
            continue
        alive[i] = False
        for e in users[i]:
            count[e] -= 1
            if count[e] == 0 and alive[e % n]:
                queue.append(e % n)
    core = np.flatnonzero(alive)
    if not len(core):
        return []
    parent = {int(i): int(i) for i in core}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i in core.tolist():
        for e in (i, i + n):
            for b in sets[e]:
                if alive[b]:
                    parent[find(i)] = find(int(b))
    comps: dict[int, list[int]] = {}
    for i in core.tolist():
        comps.setdefault(find(i), []).append(i)
    out: list[int] = []
    for members in comps.values():
        anchored_any = anchored[members].any()
        if (len(members) < 3 and not anchored_any) or keep[members].any():
            continue
        out += members
    return out


def _assemble(lines: Sequence[_Line], shapes: Sequence[_Shape], sx: float,
              sy: float) -> tuple[dict[str, Style], list[VPath], list[Segment]]:
    styles: dict[str, Style] = {}
    paths: list[VPath] = []
    segments: list[Segment] = []

    drawn = [ln for ln in lines if ln.layer != LAYER_FRAME]  # the paper outline does not weigh in the pens
    pens = PenClasses([ln.ink for ln in drawn], [math.hypot(ln.x2 - ln.x1, ln.y2 - ln.y1) for ln in drawn])

    def style_of(ink: float, tone: float, dash: str, layer: str = "") -> str:
        w, col = pens.width(ink), tone_color(tone)
        key = style_key(w, col, dash, layer)
        if key not in styles:
            styles[key] = Style(key=key, width=w, color=col, dashes=dash, layer=layer)
        return key

    def pt(x: float, y: float) -> tuple[float, float]:
        return round((x + 0.5) / sx, 3), round((y + 0.5) / sy, 3)

    for ln in lines:
        key = style_of(ln.ink, ln.tone, ln.dash, ln.layer)
        (x1, y1), (x2, y2) = pt(ln.x1, ln.y1), pt(ln.x2, ln.y2)
        if math.hypot(x2 - x1, y2 - y1) <= 1e-3:
            continue
        pid = len(paths)
        segments.append(Segment(len(segments), x1, y1, x2, y2, key, pid, False))
        paths.append(VPath(pid, (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)), key, None, False,
                           [len(segments) - 1], 0, pid))
    for sh in shapes:
        # small closed shapes are symbols (tag ovals, riser circles, diffuser quadrants, deltas),
        # never pipe: their own pen keeps them out of the pipe pens' statistics (tags and
        # risers are read from the geometry, whatever the pen)
        layer = LAYER_SYMBOL if BACKGROUND_FILTER else ""
        key = style_of(sh.ink, sh.tone, "", layer)
        pts = [pt(float(x), float(y)) for x, y in sh.pts]
        pid = len(paths)
        ids = []
        for (xa, ya), (xb, yb) in zip(pts, pts[1:] + pts[:1]):
            if (xa, ya) == (xb, yb):
                continue
            ids.append(len(segments))
            segments.append(Segment(len(segments), xa, ya, xb, yb, key, pid, sh.curved))
        if len(ids) < 3:
            del segments[len(segments) - len(ids):]
            continue
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        bbox: BBox = (min(xs), min(ys), max(xs), max(ys))
        paths.append(VPath(pid, bbox, key, None, True, ids, len(ids) if sh.curved else 0, pid))
    return styles, paths, segments


__all__ = [
    "WARN_RASTER_TRACED", "TraceResult", "TraceStats", "adjust_analysis", "apply_trace", "as_vector", "darkness",
    "estimate_skew", "is_traced", "load_page_image", "native_dpi", "tag_background", "trace_image", "trace_raster_page",
    "width_class",
]
