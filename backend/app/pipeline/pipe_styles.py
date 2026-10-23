"""Which pens draw pipes, and which piping system each pipe pen defaults to.

Every stroke style (``Style.key``) of a page is classified with this precedence:

1. ``settings.style_overrides`` - the estimator's choice in the Line styles panel;
2. the legend's line types (``LegendLineType.style``) - the pen of each system's
   legend sample (several systems sharing one pen -> pipe, system from labels);
3. the CAD layer name (AIA/NCS conventions: ``P-SANR-PIPE`` -> SAN, ``A-WALL`` -> not
   pipe ...);
4. evidence: pipe labels vote for the pen of the pipe they annotate (the nearest
   roughly parallel stroke within ~2 text heights, a stroke that ends at the label's
   gap, or the stroke a leader arrow points at), combined with shape priors - pipes are
   long straight orthogonal/45 degree chains, not curves, tiny glyph strokes, small
   closed symbols, light-gray background, dash-dot centre lines, paired parallel
   double lines (walls, ductwork) or dimension strings (a feet-inch value such as
   ``28'-0"`` written along the stroke), and they live inside the drawing views.

Real sets often draw *all* piping with one pen; that pen then collects labels of many
systems: it is classified as pipe with no default system (``classification`` =
``"UNKNOWN"``) and every run takes its system from its own labels.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Optional, Sequence

import numpy as np
from scipy.spatial import cKDTree

from app.systems import SYSTEMS

from .types import BBox, Legend, PageData, PipelineSettings, StyleStat

__all__ = ["StyleVerdict", "SegmentTable", "classify_layer", "classify_styles", "style_stats", "color_lightness",
           "duct_segments", "duct_size_texts", "DUCT_SIZE_RE", "GridLines", "grid_lines", "dash_dot_pattern"]

# ----------------------------------------------------------------------------- layers

# Tokens of layers that never hold piping (checked first, anywhere in the name).
_NON_PIPE_SUBSTRINGS = (
    "ANNO", "DIMS", "GRID", "TEXT", "DUCT", "EQPM", "TTLB", "TITL", "BORD", "SYMB", "FIXT", "NOTE", "REVS",
    "SCHD", "LGND", "HATCH", "PATT", "DEFPOINTS", "VPORT", "VIEWPORT", "IDEN", "TAGS", "FURN", "DOOR", "WALL",
    "CLNG", "LITE", "POWR",
)
_NON_PIPE_DISCIPLINES = {"A", "E", "S", "I", "L", "T"}  # architectural, electrical, structural, interiors...

# (system, regex on the upper-cased layer name); first match wins, so specific before generic.
_PIPE_LAYER_RULES: tuple[tuple[Optional[str], re.Pattern[str]], ...] = tuple(
    (sysc, re.compile(rx)) for sysc, rx in (
        ("HWR", r"^P-DOMW-R|HWR|RECIRC|DHWR"),
        ("CW", r"^P-DOMW-C|-CW\b|-CW-|DCW"),
        ("HW", r"^P-DOMW-H|-HW\b|-HW-|DHW"),
        ("SAN", r"^P-SANR|SAN|WAST|SOIL"),
        ("VENT", r"VENT"),
        ("GAS", r"GAS"),
        ("STORM", r"STRM|STORM"),
        ("CD", r"COND"),
        ("HHW", r"^M-HOTW|HHW"),
        ("CHW", r"^M-CHIL|CHW"),
        ("CNDW", r"CNDW"),
        ("RL", r"^M-REFG|REFG|REFR"),
        (None, r"PIPE|PIPING|^P-DOMW|-PIP\b"),
    )
)


def classify_layer(layer: str) -> tuple[Optional[bool], Optional[str]]:
    """``(is_pipe, system)`` from a CAD layer name; ``(None, None)`` when the name says nothing."""
    name = (layer or "").strip().upper()
    if not name:
        return None, None
    tokens = [t for t in re.split(r"[-_ .|$]+", name) if t]
    if any(s in name for s in _NON_PIPE_SUBSTRINGS):
        return False, None
    if tokens and tokens[0] in _NON_PIPE_DISCIPLINES and len(tokens) > 1:
        return False, None
    for system, rx in _PIPE_LAYER_RULES:
        if rx.search(name):
            return True, system
    return None, None


# ----------------------------------------------------------------------------- inputs

@dataclass
class SegmentTable:
    """Straight + curved stroked segments of a page as arrays (fill-only styles excluded)."""

    xy: np.ndarray  # (n, 4)
    style: np.ndarray  # (n,) index into ``keys``
    curve: np.ndarray  # (n,) bool
    path: np.ndarray  # (n,) VPath id
    seg_id: np.ndarray  # (n,) Segment.id
    keys: list[str]  # style keys
    small_closed: np.ndarray  # (n,) bool: belongs to a small closed path (symbol)
    inside: np.ndarray  # (n,) bool: midpoint inside a drawing view (all True without views)

    @property
    def length(self) -> np.ndarray:
        d = self.xy[:, 2:] - self.xy[:, :2]
        return np.hypot(d[:, 0], d[:, 1])

    def __len__(self) -> int:
        return len(self.style)


@dataclass
class StyleVerdict:
    key: str
    is_pipe: bool
    system: Optional[str]  # default system of the pen (None: pipe of mixed / unknown system)
    source: str  # override | legend | layer | labels | duct | none
    score: float
    label_hits: int = 0
    label_systems: Counter = field(default_factory=Counter)
    stat: Optional[StyleStat] = None


# ----------------------------------------------------------------------------- features

def color_lightness(color: str) -> float:
    """Relative luminance 0 (black) .. 1 (white) of '#rrggbb'; 0 for unknown."""
    if not color or not color.startswith("#") or len(color) != 7:
        return 0.0
    try:
        r, g, b = (int(color[i:i + 2], 16) / 255.0 for i in (1, 3, 5))
    except ValueError:
        return 0.0
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _is_gray(color: str) -> bool:
    if not color or not color.startswith("#") or len(color) != 7:
        return False
    try:
        r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    except ValueError:
        return False
    return max(r, g, b) - min(r, g, b) < 24 and max(r, g, b) >= 90


def _dash_numbers(dashes: str) -> int:
    return len([t for t in (dashes or "").split() if t.strip()])


def _paired_fraction(xy: np.ndarray, style: np.ndarray, n_styles: int, text: float) -> np.ndarray:
    """Per style: fraction of long-segment length running parallel to another stroke of
    the same style at a wall / duct-like spacing (double lines)."""
    out = np.zeros(n_styles)
    if len(xy) == 0:
        return out
    d = xy[:, 2:] - xy[:, :2]
    length = np.hypot(d[:, 0], d[:, 1])
    long_ = length >= 3.0 * text
    if not long_.any():
        return out
    idx = np.nonzero(long_)[0]
    th = np.round((np.arctan2(d[idx, 1], d[idx, 0]) % np.pi) / math.radians(1.0)).astype(np.int64) % 180
    ux, uy = np.cos(np.radians(th)), np.sin(np.radians(th))
    mid = (xy[idx, :2] + xy[idx, 2:]) / 2.0
    rho = ux * mid[:, 1] - uy * mid[:, 0]
    t_mid = ux * mid[:, 0] + uy * mid[:, 1]
    half = length[idx] / 2.0
    order = np.lexsort((rho, th, style[idx]))
    st, ths, rs, tm, hf = style[idx][order], th[order], rho[order], t_mid[order], half[order]
    paired = np.zeros(len(order), dtype=bool)
    lo, hi = 0.25 * text, 6.0 * text
    for k in range(1, 16):
        if k >= len(order):
            break
        same = (st[k:] == st[:-k]) & (ths[k:] == ths[:-k])
        dr = rs[k:] - rs[:-k]
        ok = same & (dr >= lo) & (dr <= hi)
        if not ok.any():
            continue
        ov = np.minimum(tm[k:] + hf[k:], tm[:-k] + hf[:-k]) - np.maximum(tm[k:] - hf[k:], tm[:-k] - hf[:-k])
        ok &= ov >= 0.5 * np.minimum(2 * hf[k:], 2 * hf[:-k])
        paired[k:] |= ok
        paired[:-k] |= ok
    w = length[idx][order]
    tot = np.bincount(st, w, n_styles)
    pw = np.bincount(st, w * paired, n_styles)
    np.divide(pw, tot, out=out, where=tot > 0)
    return out


#: Feet-inch dimension values ("28'-0\"", "12' - 6 1/2\"", "9'-11\"").
DIM_TEXT_RE = re.compile(r"^\s*\d{1,3}\s*'\s*-?\s*\d{1,2}(?:\s+\d{1,2}/\d{1,2})?\s*\"\s*$")


def _dimension_fraction(page: PageData, xy: np.ndarray, style: np.ndarray, n_styles: int,
                        text: float) -> np.ndarray:
    """Per style: fraction of its length that is dimension lines - straight horizontal /
    vertical strokes with a feet-inch value (``28'-0"``) written alongside, reading in
    the stroke's direction, within a text height of it. A pipe label that happens to sit
    on a dimension string must not make the dimension pen a pipe pen."""
    out = np.zeros(n_styles)
    dims = []
    for t in page.texts:
        if t.text and len(t.text) <= 16 and DIM_TEXT_RE.match(t.text):
            x0, y0, x1, y1 = t.bbox
            dims.append((x0, y0, x1, y1, (x1 - x0) >= (y1 - y0)))
    if not dims or len(xy) == 0:
        return out
    d = xy[:, 2:] - xy[:, :2]
    length = np.hypot(d[:, 0], d[:, 1])
    cand = length >= 2.0 * text
    horiz = cand & (np.abs(d[:, 1]) <= 0.02 * length)
    vert = cand & (np.abs(d[:, 0]) <= 0.02 * length)
    lo_x, hi_x = np.minimum(xy[:, 0], xy[:, 2]), np.maximum(xy[:, 0], xy[:, 2])
    lo_y, hi_y = np.minimum(xy[:, 1], xy[:, 3]), np.maximum(xy[:, 1], xy[:, 3])
    my, mx = (xy[:, 1] + xy[:, 3]) / 2.0, (xy[:, 0] + xy[:, 2]) / 2.0
    reach = 1.0 * text
    hit = np.zeros(len(xy), dtype=bool)
    for x0, y0, x1, y1, wide in dims:
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        if wide:  # text reading along x: a horizontal line just above / below it
            gap = np.maximum(np.maximum(y0 - my, my - y1), 0.0)
            hit |= horiz & (lo_x <= cx) & (cx <= hi_x) & (gap <= reach)
        else:
            gap = np.maximum(np.maximum(x0 - mx, mx - x1), 0.0)
            hit |= vert & (lo_y <= cy) & (cy <= hi_y) & (gap <= reach)
    if not hit.any():
        return out
    tot = np.bincount(style, length, n_styles)
    np.divide(np.bincount(style, length * hit, n_styles), tot, out=out, where=tot > 0)
    return out


# ----------------------------------------------------------------------------- ductwork

#: Duct size callouts: rectangular "24x12", "10X6", round '12"Ø' / '12" DIA'.
DUCT_SIZE_RE = re.compile(r'^\s*\d{1,2}\s*[xX×]\s*\d{1,2}\b|^\s*\d{1,2}\s*"?\s*(?:[Ø⌀∅]|DIA\b)')
DUCT_GAP_MIN_PT = 3.0  # double lines of a duct are 3..40 pt apart on the sheet
DUCT_GAP_MAX_PT = 40.0


def duct_size_texts(page: PageData) -> list[tuple[float, float, float]]:
    """Centres and heights ``(x, y, h)`` of the duct size callouts on the page."""
    out = []
    for t in page.texts:
        if t.text and len(t.text) <= 16 and DUCT_SIZE_RE.match(t.text.upper()):
            x0, y0, x1, y1 = t.bbox
            out.append(((x0 + x1) / 2.0, (y0 + y1) / 2.0, max(min(x1 - x0, y1 - y0), 1.0)))
    return out


def duct_segments(page: PageData, table: SegmentTable, text: float) -> np.ndarray:
    """Per table row: is the stroke part of HVAC ductwork (out of scope, never pipe)?

    A duct is drawn as two parallel strokes of one pen, 3-40 pt apart, with a size
    callout (``24x12``, ``12"Ø``) between or right beside them. Those pairs seed the
    duct; the rest of the duct is everything of the same pen joined to a seed end to end
    through strokes that are themselves one side of such a double line, or short
    (transitions, end caps, elbows). A long single stroke - a condensate or refrigerant
    pipe running off a unit - stops the spread, so mechanical piping drawn with the
    ductwork pen is kept.
    """
    n = len(table)
    duct = np.zeros(n, dtype=bool)
    sizes = duct_size_texts(page)
    if n == 0 or len(sizes) < 2:
        return duct
    xy = table.xy
    d = xy[:, 2:] - xy[:, :2]
    length = np.hypot(d[:, 0], d[:, 1])
    ok = ~table.curve & (length >= 1.5 * text)
    idx = np.flatnonzero(ok)
    if not len(idx):
        return duct
    u = d[idx] / length[idx, None]
    import shapely  # local: only needed on sheets with duct callouts

    tree = shapely.STRtree(shapely.linestrings(xy[idx].reshape(-1, 2, 2)))
    seeds: set[int] = set()
    for cx, cy, h in sizes:
        cand = tree.query(shapely.box(cx - DUCT_GAP_MAX_PT, cy - DUCT_GAP_MAX_PT, cx + DUCT_GAP_MAX_PT,
                                      cy + DUCT_GAP_MAX_PT))
        if len(cand) < 2:
            continue
        a = xy[idx[cand], :2]
        uu = u[cand]
        rel = np.array([cx, cy]) - a
        along = rel[:, 0] * uu[:, 0] + rel[:, 1] * uu[:, 1]
        side = rel[:, 0] * uu[:, 1] - rel[:, 1] * uu[:, 0]  # signed offset of the text from the line
        inside = (along >= -h) & (along <= length[idx[cand]] + h)
        best = None
        for i in np.flatnonzero(inside):
            for j in np.flatnonzero(inside):
                if j <= i or table.style[idx[cand[i]]] != table.style[idx[cand[j]]]:
                    continue
                if abs(uu[i, 0] * uu[j, 1] - uu[i, 1] * uu[j, 0]) > 0.05:
                    continue  # not parallel
                sj = side[j] * (1.0 if uu[i] @ uu[j] > 0 else -1.0)
                gap = abs(side[i] - sj)
                if not (DUCT_GAP_MIN_PT <= gap <= DUCT_GAP_MAX_PT):
                    continue
                lo, hi = min(side[i], sj), max(side[i], sj)
                # the callout sits between the two lines, or right beside the pair
                miss = max(lo, 0.0) + max(-hi, 0.0)
                if miss > 2.0 * h:
                    continue
                if best is None or miss + 0.01 * gap < best[0]:
                    best = (miss + 0.01 * gap, int(cand[i]), int(cand[j]))
        if best is not None:
            seeds.update((best[1], best[2]))
    if not seeds:
        return duct

    duct_pens = {int(table.style[idx[k]]) for k in seeds}
    rows = np.flatnonzero(np.isin(table.style, list(duct_pens)) & ~table.curve)
    paired = _paired_rows(xy, table.style, rows, length)
    short = length <= DUCT_GAP_MAX_PT
    spread = paired | short
    # adjacency between strokes of the duct pens: an end of one on (or at the end of) another
    ends = np.vstack([xy[rows, :2], xy[rows, 2:]])
    owner = np.r_[rows, rows]
    row_tree = shapely.STRtree(shapely.linestrings(xy[rows].reshape(-1, 2, 2)))
    e_idx, r_idx = row_tree.query(shapely.points(ends), predicate="dwithin", distance=1.0)
    adj: dict[int, list[int]] = {}
    for p_, q_ in zip(e_idx.tolist(), r_idx.tolist()):
        a_, b_ = int(owner[p_]), int(rows[q_])
        if a_ != b_ and table.style[a_] == table.style[b_]:
            adj.setdefault(a_, []).append(b_)
            adj.setdefault(b_, []).append(a_)
    stack = [int(idx[k]) for k in seeds]
    for r in stack:
        duct[r] = True
    while stack:
        r = stack.pop()
        for nb in adj.get(r, ()):
            if not duct[nb] and spread[nb]:
                duct[nb] = True
                stack.append(nb)
    return duct


def _paired_rows(xy: np.ndarray, style: np.ndarray, rows: np.ndarray, length: np.ndarray) -> np.ndarray:
    """Per table row (False outside ``rows``): one side of a duct-like double line - a
    parallel stroke of the same pen 3-40 pt away overlapping at least half its length."""
    out = np.zeros(len(xy), dtype=bool)
    if len(rows) < 2:
        return out
    d = xy[rows, 2:] - xy[rows, :2]
    th = np.round((np.arctan2(d[:, 1], d[:, 0]) % np.pi) / math.radians(1.0)).astype(np.int64) % 180
    ux, uy = np.cos(np.radians(th)), np.sin(np.radians(th))
    mid = (xy[rows, :2] + xy[rows, 2:]) / 2.0
    rho = ux * mid[:, 1] - uy * mid[:, 0]
    t_mid = ux * mid[:, 0] + uy * mid[:, 1]
    half = length[rows] / 2.0
    order = np.lexsort((rho, th, style[rows]))
    st, ths, rs, tm, hf = style[rows][order], th[order], rho[order], t_mid[order], half[order]
    paired = np.zeros(len(order), dtype=bool)
    for k in range(1, 40):
        if k >= len(order):
            break
        same = (st[k:] == st[:-k]) & (ths[k:] == ths[:-k])
        dr = rs[k:] - rs[:-k]
        okk = same & (dr >= DUCT_GAP_MIN_PT) & (dr <= DUCT_GAP_MAX_PT)
        if not okk.any():
            if not (same & (dr <= DUCT_GAP_MAX_PT)).any():
                break
            continue
        ov = np.minimum(tm[k:] + hf[k:], tm[:-k] + hf[:-k]) - np.maximum(tm[k:] - hf[k:], tm[:-k] - hf[:-k])
        okk &= ov >= 0.5 * np.minimum(2 * hf[k:], 2 * hf[:-k])
        paired[k:] |= okk
        paired[:-k] |= okk
    out[rows[order]] = paired
    return out


# ----------------------------------------------------------------------------- grid lines

#: A column-grid bubble holds a short grid name: "B", "3", "C.5", "A1".
GRID_NAME_RE = re.compile(r"^[A-Z]{1,2}(?:\.\d)?$|^\d{1,2}(?:\.\d)?$|^[A-Z]\d$")


@dataclass
class GridLines:
    """Column-grid lines found on a page (see :func:`grid_lines`)."""

    rows: np.ndarray  # (n,) bool per SegmentTable row: part of a grid line
    #: per pen (style index) that draws grid lines: (dash length, dot length) of its
    #: broken linetype, (0, 0) when the grid lines are solid
    pens: dict[int, tuple[float, float]] = field(default_factory=dict)
    bubbles: int = 0


def dash_dot_pattern(lengths: np.ndarray) -> tuple[float, float]:
    """(dash, dot) of a broken line's pieces when it alternates long dashes and short dots
    (centre / grid linetype), else (dash, 0); (0, 0) for fewer than 4 pieces."""
    if len(lengths) < 4:
        return 0.0, 0.0
    hi = float(np.percentile(lengths, 75))
    dots = lengths[lengths < 0.5 * hi]
    dashes = lengths[lengths >= 0.5 * hi]
    if len(dots) >= 0.25 * len(lengths) and len(dashes):
        return float(np.median(dashes)), float(np.median(dots))
    return float(np.median(lengths)), 0.0


def grid_lines(page: PageData, table: SegmentTable, text: float) -> GridLines:
    """Per table row: is the stroke part of a column-grid line (never pipe)?

    Drafting convention: a structural / column grid line starts at a grid bubble - a
    circle holding the grid name ("B", "3", "C.5") - and runs straight across the plan,
    radially out of the bubble, usually in a thin background pen with a centre (dash-dot)
    linetype. A pipe label that happens to sit beside a grid line must never make it
    pipe. A grid line is: the collinear chain of strokes of one pen leaving a named bubble
    radially at its edge, joined across short gaps (the linetype's breaks), at least 15
    text heights long, with a sibling - another bubble of about the same size, lined up
    with it across the lines, whose line runs parallel (grids come in families). The pens of the grid lines found, with
    their dash-dot pattern, are reported so other broken runs of the same pen and pattern
    (grid lines whose bubble lies outside the sheet's views) can be told apart too."""
    from .pipe_graph import find_circles  # local: pipe_graph is the heavier module

    n = len(table)
    out = GridLines(np.zeros(n, dtype=bool))
    if n == 0 or not page.texts:
        return out
    circles = find_circles(page, 0.8 * text, 4.0 * text)
    if len(circles) < 2:
        return out
    names = []
    for t in page.texts:
        s = (t.text or "").strip().upper()
        if s and len(s) <= 4 and GRID_NAME_RE.match(s):
            x0, y0, x1, y1 = t.bbox
            names.append(((x0 + x1) / 2.0, (y0 + y1) / 2.0))
    if not names:
        return out
    name_kd = cKDTree(np.array(names))
    xy = table.xy
    d = xy[:, 2:] - xy[:, :2]
    length = np.hypot(d[:, 0], d[:, 1])
    ok = ~table.curve & (length > 1e-6)
    u = np.zeros_like(d)
    np.divide(d, length[:, None], out=u, where=length[:, None] > 0)
    ends = np.vstack([xy[:, :2], xy[:, 2:]])
    end_kd = cKDTree(ends)
    gap_max = max(3.0, 1.2 * text)
    found: list[tuple[float, np.ndarray, int, np.ndarray, np.ndarray]] = []  # (radius, rows, pen, centre, dir)
    for c in circles:
        ctr = np.array([c.cx, c.cy])
        if not name_kd.query_ball_point(ctr, 0.6 * c.r):
            continue  # an empty circle (riser, symbol): not a grid bubble
        for k in end_kd.query_ball_point(ctr, 1.6 * c.r):
            row = k % n
            if not ok[row]:
                continue
            p = ends[k]
            dist = float(np.hypot(*(p - ctr)))
            if dist < 0.8 * c.r:
                continue  # inside the bubble: its own lettering
            out_dir = (p - ctr) / dist
            uu = u[row] if k < n else -u[row]  # direction from this end into the stroke
            if float(uu @ out_dir) < math.cos(math.radians(4.0)):
                continue  # not radial
            rows = _collinear_chain(xy, table.style, ok, length, row, p, out_dir, gap_max)
            span = float(max(np.max((xy[rows, :2] - p) @ out_dir), np.max((xy[rows, 2:] - p) @ out_dir)))
            if span >= 15.0 * text:
                rows = _without_overdrawn(rows, length)
                found.append((c.r, rows, int(table.style[row]), ctr, out_dir))
    for i, (r, rows, pen, ctr, ui) in enumerate(found):
        # grids come in families: another bubble of the same size whose line runs parallel,
        # the bubbles lined up across the lines (a lone bubble is a keynote or a tag)
        if not any(j != i and abs(rj - r) <= 0.15 * r and abs(ui[0] * uj[1] - ui[1] * uj[0]) <= 0.05
                   and abs(float((cj - ctr) @ ui)) <= 2.0 * r and abs(float((cj - ctr) @ (ui[1], -ui[0]))) > r
                   for j, (rj, _rows, _pen, cj, uj) in enumerate(found)):
            continue
        out.rows[rows] = True
        out.bubbles += 1
        if pen not in out.pens:
            out.pens[pen] = dash_dot_pattern(length[rows])
    return out


def _without_overdrawn(rows: np.ndarray, length: np.ndarray) -> np.ndarray:
    """A broken (dash-dot) grid line's own pieces are its dashes and dots: a solid stroke
    of the same pen lying on it and much longer than a dash is something drawn over the
    grid line (a pipe run along the column line), not part of it."""
    if len(rows) < 4:
        return rows
    dash, dot = dash_dot_pattern(length[rows])
    if dot <= 0.0:
        return rows  # a solid grid line (or no pattern): nothing to tell apart
    return rows[length[rows] <= 1.5 * dash + 0.5]


def _collinear_chain(xy: np.ndarray, style: np.ndarray, ok: np.ndarray, length: np.ndarray, row: int,
                     origin: np.ndarray, u0: np.ndarray, gap_max: float) -> np.ndarray:
    """Rows of the pen of ``row`` lying on the ray from ``origin`` along ``u0`` (within
    0.35 pt), chained from ``row`` outward across gaps of at most ``gap_max``."""
    n0 = np.array([-u0[1], u0[0]])
    rho = float(origin @ n0)
    same = np.flatnonzero((style == style[row]) & ok & (np.abs(xy[:, :2] @ n0 - rho) <= 0.35)
                          & (np.abs(xy[:, 2:] @ n0 - rho) <= 0.35))
    ta, tb = (xy[same, :2] - origin) @ u0, (xy[same, 2:] - origin) @ u0
    lo, hi = np.minimum(ta, tb), np.maximum(ta, tb)
    keep = hi > -0.5
    same, lo, hi = same[keep], lo[keep], hi[keep]
    order = np.argsort(lo)
    same, lo, hi = same[order], lo[order], hi[order]
    chain = [row]
    reach = float(max((xy[row, :2] - origin) @ u0, (xy[row, 2:] - origin) @ u0))
    for s, a, b in zip(same.tolist(), lo.tolist(), hi.tolist()):
        if s == row or b <= reach:
            if s != row and a >= -0.5:
                chain.append(s)
            continue
        if a - reach > gap_max:
            break
        chain.append(s)
        reach = b
    return np.array(sorted(set(chain)), dtype=np.int64)


# ----------------------------------------------------------------------------- classify

def classify_styles(
    page: PageData,
    table: SegmentTable,
    label_votes: Sequence[tuple[int, Optional[str], Sequence[str]]],
    text: float,
    legend: Optional[Legend],
    settings: PipelineSettings,
    has_views: bool,
    duct: Optional[np.ndarray] = None,
    grid: Optional[np.ndarray] = None,
) -> list[StyleVerdict]:
    """Classify every style of ``table.keys``.

    ``label_votes``: one ``(style index, system, alt systems)`` per pipe label whose
    annotated stroke was found. ``duct``: per row, stroke recognized as ductwork
    (:func:`duct_segments`); those strokes are left out of every pen's statistics, and so
    are ``grid`` rows (column-grid lines, :func:`grid_lines`).
    """
    k = len(table.keys)
    length = table.length
    straight = ~table.curve
    f_duct = np.zeros(k)
    if duct is not None and len(duct) == len(length):
        # Ductwork strokes don't count for or against their pen: a pen that draws only
        # ductwork has nothing left to be pipe, one shared with piping is judged on the rest.
        f_duct = _frac(np.bincount(table.style, length * duct, k), np.bincount(table.style, length, k))
        length = np.where(duct, 0.0, length)
        straight = straight & ~duct
    if grid is not None and len(grid) == len(length) and grid.any():
        length = np.where(grid, 0.0, length)
        straight = straight & ~grid
    tot = np.bincount(table.style, length, k)
    nseg = np.bincount(table.style, minlength=k)
    d = table.xy[:, 2:] - table.xy[:, :2]
    ang = np.degrees(np.arctan2(d[:, 1], d[:, 0])) % 180.0
    ortho = (np.abs(((ang + 22.5) % 45.0) - 22.5) <= 2.0) & straight
    iso = (np.abs(((ang + 15.0) % 30.0) - 15.0) <= 2.0) & straight
    f_ortho = _frac(np.bincount(table.style, length * ortho, k), tot)
    f_axial = _frac(np.bincount(table.style, length * (ortho | iso), k), tot)
    f_curve = _frac(np.bincount(table.style, length * table.curve, k), tot)
    f_short = _frac(np.bincount(table.style, length * (length < 0.45 * text), k), tot)
    f_closed = _frac(np.bincount(table.style, length * table.small_closed, k), tot)
    f_out = _frac(np.bincount(table.style, length * ~table.inside, k), tot) if has_views else np.zeros(k)
    f_paired = _paired_fraction(table.xy[straight], table.style[straight], k, text)
    f_dim = _dimension_fraction(page, table.xy[straight], table.style[straight], k, text)

    hits = np.zeros(k, dtype=np.int64)
    sys_votes: list[Counter] = [Counter() for _ in range(k)]
    for si, system, alts in label_votes:
        hits[si] += 1
        syss = [s for s in (alts or ([system] if system else [])) if s]
        for s in syss:
            sys_votes[si][s] += 1.0 / len(syss)

    # Label evidence must be proportionate to the pen's extent: a background pen (ceiling
    # grid, floor tile, casework) collects a few stray votes over a huge length. Compare
    # each pen's hits per pt with the best-labelled pen's (floor: tiny pens can't set the bar).
    dens = hits / np.maximum(tot, 100.0 * text)
    ref_dens = float(dens[hits >= 2].max()) if (hits >= 2).any() else 0.0

    legend_map: dict[str, set[str]] = {}
    if legend is not None:
        for lt in legend.line_types or []:
            if lt.style:
                legend_map.setdefault(lt.style, set()).add(lt.system)

    overrides = settings.style_overrides or {}
    verdicts: list[StyleVerdict] = []
    for i, key in enumerate(table.keys):
        st = page.styles.get(key)
        color = st.color if st else ""
        dashes = st.dashes if st else ""
        layer = st.layer if st else ""
        prior = 0.6
        prior -= 0.5 * f_curve[i] + 0.4 * f_short[i] + 0.45 * f_closed[i] + 0.45 * f_out[i]
        prior -= 0.25 * max(0.0, 0.85 - f_axial[i]) / 0.85
        if _is_gray(color) and color_lightness(color) > 0.35:
            prior -= 0.3
        dash_dot = 0.35 if _dash_numbers(dashes) >= 4 else 0.0
        prior -= dash_dot  # dash-dot: centre / grid / property lines
        prior -= 0.3 * max(0.0, f_paired[i] - 0.35) / 0.65
        prior -= 0.6 * max(0.0, f_dim[i] - 0.25) / 0.75  # dimension strings
        h = int(hits[i])
        score = prior + (min(0.4, 0.15 + 0.1 * h) if h else -0.15)
        score = float(np.clip(score, 0.0, 1.0))
        votes = sys_votes[i]
        label_sys = _pure_system(votes)

        source, is_pipe, system = "none", False, None
        if key in overrides:
            val = overrides[key]
            source = "override"
            is_pipe = val is not None
            system = val if val in SYSTEMS and val != "UNKNOWN" else None
        elif f_duct[i] >= 0.5 and h == 0:
            source = "duct"  # the ductwork pen: its other strokes are duct fittings, not pipe
        elif key in legend_map and prior + dash_dot >= 0.3:
            # An explicit legend linetype outranks the dash-dot 'centre line' prior (legend
            # line types exist only for rows naming a pipe system); the geometry guards stay.
            source, is_pipe = "legend", True
            sy = legend_map[key]
            system = next(iter(sy)) if len(sy) == 1 else label_sys
        else:
            lp, lsys = classify_layer(layer)
            if lp is not None:
                source, is_pipe, system = "layer", lp, lsys if lp else None
                if lp and system is None:
                    system = label_sys
            elif h >= 1 and score >= 0.5 and not (prior < 0.45 and dens[i] < 0.1 * ref_dens):
                # (a weak-shape pen - gray, dash-dot, curvy - whose few votes are spread over
                # a huge length is background linework: tile / ceiling grid, casework)
                source, is_pipe, system = "labels", True, label_sys
        if is_pipe and source != "override":
            score = max(score, 0.55)
        verdicts.append(StyleVerdict(key, is_pipe, system, source, round(score, 3), h, votes))

    _attach_stats(verdicts, page, table, tot, nseg, f_ortho, length, text)
    return verdicts


def _frac(num: np.ndarray, den: np.ndarray) -> np.ndarray:
    out = np.zeros_like(num, dtype=float)
    np.divide(num, den, out=out, where=den > 0)
    return out


def _pure_system(votes: Counter, purity: float = 0.8) -> Optional[str]:
    total = sum(votes.values())
    if total <= 0:
        return None
    system, n = votes.most_common(1)[0]
    return system if n / total >= purity else None


def _attach_stats(verdicts: list[StyleVerdict], page: PageData, table: SegmentTable, tot: np.ndarray,
                  nseg: np.ndarray, f_ortho: np.ndarray, length: np.ndarray, text: float) -> None:
    k = len(verdicts)
    # sample bbox: around the longest straight segment of each style
    best = np.full(k, -1, dtype=np.int64)
    if len(table):
        straight_len = np.where(table.curve, 0.0, length)
        order = np.lexsort((straight_len, table.style))
        last = np.r_[np.nonzero(np.diff(table.style[order]))[0], len(order) - 1]
        best[table.style[order][last]] = order[last]
    for i, v in enumerate(verdicts):
        st = page.styles.get(v.key)
        sample: Optional[BBox] = None
        if best[i] >= 0:
            x1, y1, x2, y2 = table.xy[best[i]]
            pad = 2.0 * text
            sample = (round(float(min(x1, x2) - pad), 2), round(float(min(y1, y2) - pad), 2),
                      round(float(max(x1, x2) + pad), 2), round(float(max(y1, y2) + pad), 2))
        v.stat = StyleStat(
            style=v.key,
            width=float(st.width) if st else 0.0,
            color=st.color if st else "none",
            dashes=st.dashes if st else "",
            layer=st.layer if st else "",
            n_segments=int(nseg[i]),
            total_length=round(float(tot[i]), 2),
            ortho_ratio=round(float(f_ortho[i]), 3),
            label_hits=int(v.label_hits),
            classification=(v.system or "UNKNOWN") if v.is_pipe else None,
            score=v.score,
            sample=sample,
        )


def style_stats(verdicts: Sequence[StyleVerdict], text: float) -> list[StyleStat]:
    """StyleStats of the non-trivial styles, pipes first, then by total length."""
    out = []
    for v in verdicts:
        s = v.stat
        if s is None:
            continue
        if s.n_segments < 2 and s.total_length < 3.0 * text and not v.is_pipe:
            continue
        out.append(s)
    out.sort(key=lambda s: (s.classification is None, -s.total_length, s.style))
    return out
