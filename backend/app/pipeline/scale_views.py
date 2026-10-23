"""Drawing scales and viewports.

Pipeline step 4a (see docs/ARCHITECTURE.md). Pure functions over :class:`PageData`.

Public API
----------
* ``parse_scale_text(text)``: scale notation -> :class:`ScaleInfo` (``1/4" = 1'-0"``,
  ``1"=10'``, ``1:50``, ``NTS``, ``SCALE: NONE``...), or ``None`` when the text is not
  a scale (or says ``AS NOTED`` / ``AS SHOWN``).
* ``detect_views(page)``: the page's viewports (plans, risers, details), each with its
  own scale.
* ``primary_scale(views, page)``: the sheet's headline scale.
* ``calibrate(p1, p2, distance_ft)``: two-point calibration -> points per foot.
* ``infer_scale_from_dimensions(page, region=None)``: points per foot measured from
  architectural dimension strings, used to verify the written scale.

How views are found
-------------------
1. **Anchors.** Every scale note in the drawing area (``SCALE: 1/4" = 1'-0"``) anchors a
   view: its title is the text directly above it (one to three lines, or the text
   before ``SCALE`` on the same line); the bubble number is the short token just left
   of the title; a rule under the title is its underline. Titles that name a view
   (PLAN / RISER / DIAGRAM / DETAIL / ISOMETRIC / SECTION ...) but carry no scale also
   anchor a view when they have at least two cues among bubble, underline and large
   font. The title block (and the sheet title / number found by ``sheet_meta``) is
   never searched.
2. **Regions.** With a single anchor the view is the whole drawing area. Otherwise the
   drawing area's linework (minus sheet rules, a corner title block and the anchors'
   own annotation incl. north arrows) is rasterized onto a coarse occupancy grid.
   Raw connected components that are text blocks - schedule tables, notes and
   contractor boxes - are dropped first; the rest is dilated and split into blobs.
   Each title claims the blobs it "sees" directly above it (first significant blob in
   each grid column over the title, nearest wins); remaining blobs join the view
   whose blobs they touch (within a small gap). Views that still overlap heavily are
   cut back along the side facing the smaller view when that keeps >= 85 % of their
   linework; a view that remains nested in another (a riser in the notch of an
   L-shaped plan) is listed before its container, so "first view containing the
   point" picks the most specific one.
3. **Scales.** Each view takes its own scale note; views without one inherit the
   title-block scale (risers without a note are treated as NTS). Scaled views are
   cross-checked against dimension strings measured inside them: agreement raises
   confidence; a consistent disagreement (e.g. a half-size print where everything
   measures 1/8" = 1'-0" under a 1/4" note) switches to the measured value with a
   warning. 11x17-type pages without a dimension check get a half-size warning.

Everything is in display space. Work is vectorized (numpy) or indexed (KD-tree /
STRtree / grids); nothing is quadratic in the number of segments or spans.
"""
from __future__ import annotations

import logging
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Iterable, Optional, Sequence

import numpy as np
import shapely
from scipy import ndimage

from .sheet_meta import (
    SheetLayout,
    TextLine,
    TitleBlockInfo,
    analyze_title_block,
    match_sheet_number,
    page_segments,
    sheet_layout,
    text_lines,
)
from .types import BBox, PageData, Point, ScaleInfo, View

log = logging.getLogger(__name__)

__all__ = [
    "calibrate",
    "describe_scale",
    "detect_views",
    "half_size_format",
    "scanned_half_size_warning",
    "infer_scale_from_dimensions",
    "normalize_measure_text",
    "parse_dimension_text",
    "parse_scale_text",
    "primary_scale",
]


# =============================================================================
# Small geometry helpers
# =============================================================================

def _union(boxes: Iterable[BBox]) -> BBox:
    bs = list(boxes)
    return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))


def _expand(b: BBox, d: float) -> BBox:
    return (b[0] - d, b[1] - d, b[2] + d, b[3] + d)


def _area(b: BBox) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _inter_area(a: BBox, b: BBox) -> float:
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def _overlap_1d(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def _round_box(b: BBox) -> BBox:
    return (round(float(b[0]), 2), round(float(b[1]), 2), round(float(b[2]), 2), round(float(b[3]), 2))


def _clip(b: BBox, to: BBox) -> BBox:
    x0, y0 = max(b[0], to[0]), max(b[1], to[1])
    x1, y1 = min(b[2], to[2]), min(b[3], to[3])
    if x1 < x0:
        x0 = x1 = (x0 + x1) / 2.0
    if y1 < y0:
        y0 = y1 = (y0 + y1) / 2.0
    return (x0, y0, x1, y1)


def _inside(box: BBox, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    return (x >= box[0]) & (x <= box[2]) & (y >= box[1]) & (y <= box[3])


def _box_gaps(b: np.ndarray, others: np.ndarray) -> np.ndarray:
    """Euclidean gaps between box ``b`` (4,) and each row of ``others`` (k, 4)."""
    dx = np.maximum(0.0, np.maximum(b[0], others[:, 0]) - np.minimum(b[2], others[:, 2]))
    dy = np.maximum(0.0, np.maximum(b[1], others[:, 1]) - np.minimum(b[3], others[:, 3]))
    return np.hypot(dx, dy)


# =============================================================================
# Scale text
# =============================================================================

_VULGAR_FRACTIONS = {
    "¼": "1/4", "½": "1/2", "¾": "3/4", "⅛": "1/8", "⅜": "3/8", "⅝": "5/8", "⅞": "7/8",
    "⅓": "1/3", "⅔": "2/3", "⅕": "1/5", "⅙": "1/6", "⅚": "5/6", "⅟": "1/",
}
_VULGAR_RE = re.compile(r"(\d?)\s?([" + "".join(_VULGAR_FRACTIONS) + r"])")
_CHAR_MAP = str.maketrans({
    "’": "'", "‘": "'", "′": "'", "´": "'", "`": "'", "ʹ": "'",
    "”": '"', "“": '"', "″": '"', "〃": '"', "ʺ": '"',
    "⁄": "/", "∕": "/",
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "−": "-",
    " ": " ", " ": " ", " ": " ", " ": " ",
})


def normalize_measure_text(text: str) -> str:
    """Upper-case ASCII form of a measurement string.

    Typographic quotes and primes become ``'`` / ``"``, ``''`` becomes ``"``, dashes
    become ``-``, the fraction slash becomes ``/`` and vulgar fractions are spelled out
    (``1½`` -> ``1 1/2``). Whitespace is collapsed.
    """
    s = _VULGAR_RE.sub(lambda m: (m.group(1) + " " if m.group(1) else "") + _VULGAR_FRACTIONS[m.group(2)], text)
    s = unicodedata.normalize("NFKC", s).translate(_CHAR_MAP)
    s = s.replace("''", '"')
    return re.sub(r"\s+", " ", s).strip().upper()


_FRAC = r"\d{1,2}\s*/\s*\d{1,3}"
_PAPER = rf"(?P<paper>\d{{1,2}}(?:\s+|\s*-\s*){_FRAC}|{_FRAC}|\d{{1,2}}(?:\.\d+)?|\.\d+)"
_INCH = r'(?:"|\s?IN(?:CH(?:ES)?)?\b\.?)'
_REAL_FT = (
    r"(?P<ft>\d{1,4}(?:\.\d+)?)\s*(?:'|FT\b\.?|FEET\b|FOOT\b)"
    r"(?:\s*-\s*(?P<rin>\d{1,2}(?:\.\d+)?)(?:\s+(?P<rfrac>" + _FRAC + r"))?\s*(?:\"|IN\b\.?)?"
    r"|\s*(?P<rin2>\d{1,2}(?:\.\d+)?)(?:\s+(?P<rfrac2>" + _FRAC + r"))?\s*(?:\"|IN\b\.?))?"
)
_REAL_IN = r'(?P<rinonly>\d{1,3}(?:\.\d+)?)\s*(?:"|IN(?:CH(?:ES)?)?\b\.?)'
_ARCH_RE = re.compile(rf"(?<![\d/.]){_PAPER}\s*{_INCH}\s*=\s*(?:{_REAL_FT}|{_REAL_IN})")
_IMPLICIT_RE = re.compile(rf"\bSCALE\b\s*[:=]?\s*{_PAPER}\s*\"\s*$")
_RATIO_RE = re.compile(r"(?<![\d.:/])1\s*:\s*(?P<den>\d{1,5}(?:\.\d+)?)(?!\d|\.\d|\s*:)(?!\s*(?:AM|PM)\b)")
_NTS_RE = re.compile(
    r"(?<![A-Z0-9])N\.?\s?T\.?\s?S(?![A-Z0-9])\.?|\bNOT\s+TO\s+SCALE\b|\bNO\s+SCALE\b"
    r"|\bSCALE\s*[:=]?\s*(?:NONE|N/A)(?![A-Z])"
)
_AS_NOTED_RE = re.compile(r"\bAS\s+(?:NOTED|SHOWN|INDICATED)\b|\bVARIES\b")
_SCALE_LABEL_RE = re.compile(r"\bSCALE\b")


def _parse_inches(expr: str) -> Optional[float]:
    s = expr.strip()
    m = re.fullmatch(r"(\d+)(?:\s+|\s*-\s*)(\d+)\s*/\s*(\d+)", s)
    if m:
        n, d = int(m.group(2)), int(m.group(3))
        return int(m.group(1)) + n / d if d and n < d else None
    m = re.fullmatch(r"(\d+)\s*/\s*(\d+)", s)
    if m:
        d = int(m.group(2))
        return int(m.group(1)) / d if d else None
    try:
        return float(s)
    except ValueError:
        return None


def _fmt_paper(expr: str) -> str:
    s = expr.strip()
    m = re.fullmatch(r"(\d+)(?:\s+|\s*-\s*)(\d+)\s*/\s*(\d+)", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}/{m.group(3)}"
    m = re.fullmatch(r"(\d+)\s*/\s*(\d+)", s)
    if m:
        return f"{m.group(1)}/{m.group(2)}"
    v = float(s)
    return f"{v:g}"


def _num(v: float) -> str:
    return f"{v:g}"


def parse_scale_text(text: str) -> Optional[ScaleInfo]:
    """Parse a scale note.

    Returns ``ScaleInfo(source="text")`` with ``pts_per_ft`` for architectural /
    engineering scales (``paper inches * 72 / real feet``; ``1/4" = 1'-0"`` -> 18) and
    metric ratios (``1:50`` -> ``12 * 72 / 50``); ``nts=True`` for NTS / NOT TO SCALE /
    SCALE: NONE; ``None`` for anything else, including ``AS NOTED`` / ``AS SHOWN`` and
    look-alikes such as a bare dimension (``12'-0"``) or a pipe label (``1/2" CW``).
    A ratio needs a ``SCALE`` label or must stand alone (``SLOPE 1:12`` is not a scale).
    ``text`` is returned in canonical form, e.g. ``1-1/2" = 1'-0"``.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        s = normalize_measure_text(text)
    except Exception:  # noqa: BLE001 - unicode junk
        return None
    labelled = bool(_SCALE_LABEL_RE.search(s))

    m = _ARCH_RE.search(s)
    if m:
        info = _arch_scale(m, labelled)
        if info is not None:
            return info

    m = _IMPLICIT_RE.search(s)
    if m:
        paper = _parse_inches(m.group("paper"))
        if paper and 0 < paper <= 36:
            return ScaleInfo(
                pts_per_ft=paper * 72.0,
                text=f"{_fmt_paper(m.group('paper'))}\" = 1'-0\"",
                source="text",
                confidence=0.8,
            )

    m = _RATIO_RE.search(s)
    if m:
        bare = re.sub(r"[\s.:]", "", s) == re.sub(r"[\s.:]", "", m.group(0))
        den = float(m.group("den"))
        if (labelled or bare) and 1 <= den <= 20000:
            return ScaleInfo(
                pts_per_ft=12.0 * 72.0 / den,
                text=f"1:{_num(den)}",
                source="text",
                confidence=0.9 if labelled else 0.75,
            )

    if _NTS_RE.search(s):
        return ScaleInfo(
            pts_per_ft=None,
            text="NTS",
            source="text",
            nts=True,
            confidence=0.95 if (labelled or len(s) <= 16) else 0.7,
        )
    return None


def _arch_scale(m: re.Match[str], labelled: bool) -> Optional[ScaleInfo]:
    paper = _parse_inches(m.group("paper"))
    if paper is None or not (0 < paper <= 36):
        return None
    if m.group("ft") is not None:
        ft = float(m.group("ft"))
        rin = m.group("rin") or m.group("rin2")
        rfrac = m.group("rfrac") or m.group("rfrac2")
        inches = float(rin) if rin else 0.0
        if rfrac:
            f = _parse_inches(rfrac)
            if f is None:
                return None
            inches += f
        if inches >= 12:
            return None
        real_ft = ft + inches / 12.0
        real_txt = f"{_num(ft)}'-{_num(inches)}\""
    else:
        real_in = float(m.group("rinonly"))
        real_ft = real_in / 12.0
        real_txt = f'{_num(real_in)}"'
    if real_ft <= 0:
        return None
    pts = paper * 72.0 / real_ft
    if not (0.05 <= pts <= 2000.0):
        return None
    return ScaleInfo(
        pts_per_ft=pts,
        text=f'{_fmt_paper(m.group("paper"))}" = {real_txt}',
        source="text",
        confidence=0.95 if labelled else 0.85,
    )


_STANDARD_SCALES: tuple[tuple[float, str], ...] = (
    (216.0, '3" = 1\'-0"'), (108.0, '1-1/2" = 1\'-0"'), (72.0, '1" = 1\'-0"'), (54.0, '3/4" = 1\'-0"'),
    (36.0, '1/2" = 1\'-0"'), (27.0, '3/8" = 1\'-0"'), (18.0, '1/4" = 1\'-0"'), (13.5, '3/16" = 1\'-0"'),
    (9.0, '1/8" = 1\'-0"'), (6.75, '3/32" = 1\'-0"'), (4.5, '1/16" = 1\'-0"'), (2.25, '1/32" = 1\'-0"'),
    (7.2, '1" = 10\'-0"'), (3.6, '1" = 20\'-0"'), (2.4, '1" = 30\'-0"'), (1.8, '1" = 40\'-0"'),
    (1.44, '1" = 50\'-0"'), (1.2, '1" = 60\'-0"'), (0.72, '1" = 100\'-0"'),
)


def describe_scale(pts_per_ft: float) -> str:
    """Human form of a points-per-foot value: the nearest standard scale when within
    2.5 % (``9.0`` -> ``1/8" = 1'-0"``), else ``"12.34 pt/ft"``."""
    if not pts_per_ft or not math.isfinite(pts_per_ft) or pts_per_ft <= 0:
        return "unknown scale"
    val, label = min(_STANDARD_SCALES, key=lambda s: abs(math.log(pts_per_ft / s[0])))
    if abs(pts_per_ft / val - 1.0) <= 0.025:
        return label
    return f"{pts_per_ft:.2f} pt/ft"


# =============================================================================
# Half-size sheets, calibration
# =============================================================================

# (short side in, long side in) of prints that are typically half-size reductions.
_HALF_SIZE_SHEETS: tuple[tuple[float, float], ...] = ((11.0, 17.0), (12.0, 18.0), (15.0, 21.0))


def half_size_format(width_pt: float, height_pt: float) -> Optional[str]:
    """``"11x17"`` (etc.) when the page matches a common half-size print, else None."""
    try:
        a, b = sorted((float(width_pt) / 72.0, float(height_pt) / 72.0))
    except (TypeError, ValueError):
        return None
    for s, l in _HALF_SIZE_SHEETS:
        if abs(a - s) <= 0.015 * s + 0.05 and abs(b - l) <= 0.015 * l + 0.05:
            return f"{s:g}x{l:g}"
    return None


#: Cap height / font size of drafting fonts (Helvetica / Arial 0.72, RomanS ~0.75; the OCR
#: reader reports sizes on the same basis, see ``ocr_text.CAP_HEIGHT_EM``).
CAP_HEIGHT_EM = 0.74
#: The smallest lettering CAD standards use on a full-size plot: 3/32" (0.09375 in) caps.
STANDARD_CAP_PT = 6.75
#: Lettering below this share of 3/32" means the sheet was printed reduced.
REDUCED_TEXT_RATIO = 0.65


def _reduced_print(s: ScaleInfo, cap: Optional[float], fmt: str) -> Optional[ScaleInfo]:
    """The scale of a half-size print that has no dimensions to measure: the note's scale
    halved when the lettering is far below standard CAD text height (3/32"), with a plain
    warning and low confidence - the estimator confirms it by calibrating."""
    if not s.pts_per_ft or cap is None or cap <= 0 or cap > REDUCED_TEXT_RATIO * STANDARD_CAP_PT:
        return None
    corrected = s.pts_per_ft * 0.5
    stated = s.text or describe_scale(s.pts_per_ft)
    return replace(
        s,
        pts_per_ft=corrected,
        source="inferred",  # from the lettering height, not measured from dimensions
        confidence=0.45,
        # the decision and the action first; why (the lettering, no dimensions) last
        warning=(f"Looks like a half-size print ({fmt.replace('x', ' × ')}), so lengths use "
                 f"{describe_scale(corrected)}, half the printed {stated}. Calibrate a known dimension, such as a "
                 "door, to confirm. The lettering is smaller than on a full-size drawing and there are no "
                 "dimensions to measure."),
    )


def _half_size_warning(fmt: str) -> str:
    return (f"This page is {fmt}, which is often a half-size print. "
            "Check the scale by calibrating a known dimension.")


def scanned_half_size_warning(width_pt: float, height_pt: float) -> Optional[str]:
    """Scale warning for a scanned (raster) page of a half-size format, else None.

    A scan cannot be checked against dimension strings, so the estimator is told up front
    not to trust the printed scale.
    """
    fmt = half_size_format(width_pt, height_pt)
    if fmt is None:
        return None
    return (f"This scanned sheet is {fmt}, which is usually a half-size print. Calibrate from a "
            "known dimension instead of using the printed scale.")


def calibrate(p1: Point, p2: Point, distance_ft: float) -> float:
    """Points per foot from two picked points a known real distance apart.

    Raises ``ValueError`` for a non-positive / non-finite distance or coincident points.
    """
    try:
        d_ft = float(distance_ft)
        x1, y1 = float(p1[0]), float(p1[1])
        x2, y2 = float(p2[0]), float(p2[1])
    except (TypeError, ValueError, IndexError) as exc:
        raise ValueError(f"invalid calibration input: {exc}") from exc
    if not math.isfinite(d_ft) or d_ft <= 0:
        raise ValueError("distance_ft must be a positive number")
    d_pt = math.hypot(x2 - x1, y2 - y1)
    if not math.isfinite(d_pt) or d_pt <= 1e-9:
        raise ValueError("calibration points must be distinct")
    return d_pt / d_ft


# =============================================================================
# Dimension strings -> measured scale
# =============================================================================

_DIM_RE = re.compile(
    r"^(?:±|\+/-|\+-)?\s*(?P<ft>\d{1,4})\s*'"
    r"(?:\s*-?\s*(?P<in>\d{1,2})(?:\s*(?:\s|-)\s*(?P<fn>\d{1,2})\s*/\s*(?P<fd>\d{1,2}))?\s*\"?)?\s*$"
)


def parse_dimension_text(text: str) -> Optional[float]:
    """Feet value of an architectural dimension string (``24'-0"``, ``12'-6"``,
    ``8'-10 1/2"``, ``10'``), or ``None``."""
    if not isinstance(text, str):
        return None
    m = _DIM_RE.match(normalize_measure_text(text))
    if not m:
        return None
    ft = float(m.group("ft"))
    inches = float(m.group("in")) if m.group("in") else 0.0
    if m.group("fn"):
        n, d = int(m.group("fn")), int(m.group("fd"))
        if d == 0 or n >= d:
            return None
        inches += n / d
    if inches >= 12:
        return None
    value = ft + inches / 12.0
    return value if value > 0 else None


def _consensus(values: Sequence[float], tol: float = 0.03, min_count: int = 3) -> Optional[float]:
    """Median of the largest group agreeing within ``tol`` (relative), if it has at
    least ``min_count`` members and is at least 40 % of all values."""
    v = np.asarray([x for x in values if x and math.isfinite(x) and x > 0], dtype=float)
    if len(v) < min_count:
        return None
    v.sort()
    lv = np.log(v)
    hi = np.searchsorted(lv, lv + math.log1p(tol), side="right")
    counts = hi - np.arange(len(v))
    best = int(np.argmax(counts))
    n = int(counts[best])
    if n < min_count or n < 0.4 * len(v):
        return None
    return float(np.median(v[best: best + n]))


class _SegmentIndex:
    """STRtree over the page's straight segments with oriented-box queries."""

    def __init__(self, xy: np.ndarray, curve: np.ndarray) -> None:
        self.xy = xy
        self.curve = curve
        self.tree = shapely.STRtree(shapely.linestrings(xy.reshape(-1, 2, 2))) if len(xy) else None

    def query(self, c: np.ndarray, u: np.ndarray, n: np.ndarray, u0: float, u1: float, n0: float, n1: float) -> np.ndarray:
        if self.tree is None:
            return np.zeros(0, dtype=np.int64)
        corners = np.array([c + u * a + n * b for a in (u0, u1) for b in (n0, n1)])
        box = shapely.box(corners[:, 0].min(), corners[:, 1].min(), corners[:, 0].max(), corners[:, 1].max())
        return np.asarray(self.tree.query(box), dtype=np.int64)

    def local(self, idx: np.ndarray, c: np.ndarray, u: np.ndarray, n: np.ndarray):
        P = self.xy[idx]
        A, B = P[:, :2] - c, P[:, 2:] - c
        return A @ u, A @ n, B @ u, B @ n


class _DimensionIndex:
    """Measures every dimension string on a page once; answers per-region queries."""

    def __init__(self, page: PageData, xy: np.ndarray, curve: np.ndarray, lines: Sequence[TextLine]) -> None:
        self.page = page
        self.lines = lines
        self.segs = _SegmentIndex(xy, curve)
        self._cands: Optional[list[tuple[float, float, float]]] = None

    def candidates(self) -> list[tuple[float, float, float]]:
        """``(cx, cy, pts_per_ft)`` per dimension string that could be measured."""
        if self._cands is None:
            self._cands = self._measure_all()
        return self._cands

    def infer(self, region: Optional[BBox] = None) -> Optional[float]:
        vals = [p for (x, y, p) in self.candidates() if region is None or (
            region[0] <= x <= region[2] and region[1] <= y <= region[3])]
        return _consensus(vals)

    def _measure_all(self) -> list[tuple[float, float, float]]:
        if self.segs.tree is None:
            return []
        spans = {t.id: t for t in self.page.texts}
        items: list[tuple[BBox, float, float, float]] = []
        for L in self.lines:
            v = parse_dimension_text(L.text)
            if v is not None:
                items.append((L.bbox, L.angle, L.size, v))
                continue
            if len(L.span_ids) > 1:
                for sid in L.span_ids:
                    t = spans.get(sid)
                    if t is None:
                        continue
                    v = parse_dimension_text(t.text)
                    if v is not None:
                        items.append((tuple(t.bbox), L.angle, float(t.size or L.size), v))
        out: list[tuple[float, float, float]] = []
        for bbox, angle, size, value in items:
            try:
                p = self._measure(bbox, angle, size, value)
            except Exception:  # noqa: BLE001 - one odd dimension must not stop the rest
                log.debug("dimension measurement failed", exc_info=True)
                continue
            if p is not None and 0.05 <= p <= 2000:
                out.append(((bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0, p))
        return out

    def _measure(self, bbox: BBox, angle: float, size: float, value_ft: float) -> Optional[float]:
        th = math.radians(angle)
        u = np.array([math.cos(th), -math.sin(th)])
        n = np.array([math.sin(th), math.cos(th)])  # the text's "down" side
        c = np.array([(bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0])
        bw, bh = bbox[2] - bbox[0], bbox[3] - bbox[1]
        horiz = abs(u[0]) >= abs(u[1])
        w = bw if horiz else bh
        s = size if size and size > 0 else (bh if horiz else bw)
        s = max(s, 1.0)
        seg = self.segs

        # 1) The dimension line: a straight piece parallel to the text, just under it
        #    (or broken around it), passing under the text's middle.
        idx = seg.query(c, u, n, -(w / 2 + 3 * s), w / 2 + 3 * s, -0.5 * s, 2.3 * s)
        if len(idx) == 0:
            return None
        au, an, bu, bn = seg.local(idx, c, u, n)
        du, dn = bu - au, bn - an
        ln = np.hypot(du, dn)
        par = (ln > 0.5) & (np.abs(dn) <= np.maximum(0.03 * ln, 0.3)) & ~seg.curve[idx]
        off = (an + bn) / 2.0
        par &= (off >= -0.4 * s) & (off <= 2.2 * s)
        if not par.any():
            return None
        lo, hi, offs = np.minimum(au, bu)[par], np.maximum(au, bu)[par], off[par]
        order = np.argsort(offs)
        lo, hi, offs = lo[order], hi[order], offs[order]
        groups = np.split(np.arange(len(offs)), np.flatnonzero(np.diff(offs) > 0.6) + 1)
        run = None
        off0 = 0.0
        for g in groups:
            run = _run_through_text(lo[g], hi[g], w, s)
            if run is not None:
                off0 = float(np.median(offs[g]))
                break
        if run is None:
            return None
        r0, r1 = run

        # 2) Follow collinear pieces beyond the query window (chained / broken lines).
        for _ in range(8):
            idx2 = seg.query(c, u, n, r0 - 2 * s, r1 + 2 * s, off0 - 0.6, off0 + 0.6)
            au, an, bu, bn = seg.local(idx2, c, u, n)
            du, dn = bu - au, bn - an
            ln = np.hypot(du, dn)
            col = (ln > 0.5) & (np.abs(dn) <= np.maximum(0.03 * ln, 0.3)) & (np.abs((an + bn) / 2 - off0) <= 0.6)
            col &= ~seg.curve[idx2]
            nr0, nr1 = r0, r1
            for a, b in sorted(zip(np.minimum(au, bu)[col], np.maximum(au, bu)[col])):
                if b >= nr0 - 1.0 and a <= nr1 + 1.0:
                    nr0, nr1 = min(nr0, a), max(nr1, b)
            if nr0 >= r0 - 1e-6 and nr1 <= r1 + 1e-6:
                break
            r0, r1 = nr0, nr1

        # 3) Terminators: extension lines, ticks and arrow bases crossing the line,
        #    plus arrow sides (short shallow strokes with one end on the line).
        idx3 = seg.query(c, u, n, r0 - 1.5 * s, r1 + 1.5 * s, off0 - 2.5 * s, off0 + 2.5 * s)
        if len(idx3) == 0:
            return None
        au, an, bu, bn = seg.local(idx3, c, u, n)
        du, dn = bu - au, bn - an
        ln = np.hypot(du, dn)
        adn = np.abs(dn)
        with np.errstate(divide="ignore", invalid="ignore"):
            cross = (ln > 0.3) & (adn >= 0.342 * ln)  # > 20 degrees off the line
            reach = (np.minimum(an, bn) - 0.75 <= off0) & (off0 <= np.maximum(an, bn) + 0.75)
            t = np.clip(np.where(dn != 0, (off0 - an) / dn, 0.0), 0.0, 1.0)
        pu = au + t * du
        on_a, on_b = np.abs(an - off0) <= 0.75, np.abs(bn - off0) <= 0.75
        side = (ln > 0.3) & (ln <= 2.0 * s) & (adn >= 0.14 * ln) & (adn < 0.342 * ln) & (on_a != on_b)
        side_pu = np.where(on_a, au, bu)
        pos = np.concatenate([pu[cross & reach], side_pu[side]])
        plen = np.concatenate([ln[cross & reach], ln[side]])
        keep = (pos >= r0 - 1.0) & (pos <= r1 + 1.0)
        pos, plen = pos[keep], plen[keep]
        lmask, rmask = pos <= -0.35 * w, pos >= 0.35 * w
        if not lmask.any() or not rmask.any():
            return None
        li = int(np.flatnonzero(lmask)[np.argmax(pos[lmask])])
        ri = int(np.flatnonzero(rmask)[np.argmin(pos[rmask])])
        left, right = float(pos[li]), float(pos[ri])
        # Arrowheads: the nearest crossing is the arrow's base, one arrow length
        # inside the tip where the extension line is. Step out to the tip.
        if plen[li] <= 1.5 * s:
            outer = pos[(pos < left) & (pos >= left - 1.2 * s)]
            if len(outer):
                left = float(outer.min())
        if plen[ri] <= 1.5 * s:
            outer = pos[(pos > right) & (pos <= right + 1.2 * s)]
            if len(outer):
                right = float(outer.max())
        length = right - left
        if length < max(2.0, 0.6 * w):
            return None
        return length / value_ft


def _run_through_text(lo: np.ndarray, hi: np.ndarray, w: float, s: float) -> Optional[tuple[float, float]]:
    """Merge collinear intervals (allowing a break where the text sits) and return the
    run passing under the text's middle, if any."""
    order = np.argsort(lo)
    zone0, zone1 = -w / 2 - 1.5 * s, w / 2 + 1.5 * s
    runs: list[list[float]] = []
    for k in order:
        a, b = float(lo[k]), float(hi[k])
        if runs:
            r = runs[-1]
            gap_ok = a <= r[1] + 1.0 or (r[1] >= zone0 and a <= zone1 and r[1] <= 0.0 <= a + 1e-9)
            if gap_ok:
                r[1] = max(r[1], b)
                continue
        runs.append([a, b])
    for a, b in runs:
        if a <= -0.2 * w and b >= 0.2 * w:
            return a, b
    return None


def infer_scale_from_dimensions(page: PageData, region: Optional[BBox] = None) -> Optional[float]:
    """Points per foot measured from dimension strings inside ``region`` (whole page
    when ``None``).

    A dimension string (``24'-0"``, ``12'-6"``, ``8'-10 1/2"``) is measured when its
    text sits on / next to a straight line parallel to it that is bounded on both sides
    by tick marks, arrowheads or extension lines; ``pts_per_ft = length / value``.
    Returns the median of the largest group of at least three measurements agreeing
    within 3 %, or ``None``. Never raises.
    """
    try:
        xy, curve = page_segments(page)
        if len(xy) == 0 or not page.texts:
            return None
        return _DimensionIndex(page, xy, curve, text_lines(page)).infer(region)
    except Exception:  # noqa: BLE001
        log.exception("dimension-based scale inference failed on page %s", getattr(page, "index", "?"))
        return None


def _reconcile(s: ScaleInfo, measured: Optional[float], half: Optional[str]) -> ScaleInfo:
    """Cross-check a written scale against the measured one (and the page format)."""
    if s.nts or not s.pts_per_ft:
        return s
    if measured is None or measured <= 0:
        if half and not s.warning:
            return replace(s, confidence=min(s.confidence, 0.6), warning=_half_size_warning(half))
        return s
    ratio = measured / s.pts_per_ft
    if abs(ratio - 1.0) <= 0.03:
        return replace(s, confidence=max(s.confidence, 0.97), warning=None)
    stated = s.text or describe_scale(s.pts_per_ft)
    if abs(ratio / 0.5 - 1.0) <= 0.04:
        note = " (a half-size print)"
    elif abs(ratio / 2.0 - 1.0) <= 0.04:
        note = " (an enlarged print)"
    else:
        note = ""
    return replace(
        s,
        pts_per_ft=measured,
        source="measured",
        confidence=0.85,
        warning=(f"The scale note says {stated}, but the dimensions measure {describe_scale(measured)}{note}, "
                 "so the measured scale is used. Check it by calibrating a known dimension."),
    )


# =============================================================================
# Views
# =============================================================================

_VIEW_WORD_RE = re.compile(
    r"\b(?:PLANS?|DIAGRAMS?|RISERS?|DETAILS?|ISOMETRICS?|ISO|SECTIONS?|ELEVATIONS?|SCHEMATICS?)\b"
)
_NOT_VIEW_TITLE_RE = re.compile(
    r"\bNOTES?\b|\bLEGENDS?\b|\bSCHEDULES?\b|\bKEY\s*PLAN\b|\bKEYPLAN\b|\bSEE\b|\bREFER\b|^(?:FOR|PER|TO|AND)\b"
    r"|\bNORTH\b|\bMATCH\s*LINE\b|\bABBREVIATIONS?\b|\bSYMBOLS?\b|:\s*$"
)
# Headings of tables / text blocks that share the drawing area with views.
_HEADING_RE = re.compile(
    r"\b(?:SCHEDULES?|LEGENDS?|NOTES?|ABBREVIATIONS?|SYMBOLS?|INDEX|SPECIFICATIONS?)\b"
)
_BUBBLE_RE = re.compile(r"^(?:[A-Z]?\d{1,3}[A-Z]?|[A-Z])$")
_LEADING_NUMBER_RE = re.compile(r"^(\d{1,2}[A-Z]?)\s+(.*[A-Z]{2}.*)$")


def _nts_stands_alone(up: str) -> bool:
    """An NTS phrase is a scale note only on its own ("SCALE: NONE", "N.T.S.") or
    after a view title on the same line ("WATER RISER DIAGRAM  NTS") - never inside
    a sentence such as "DRAWINGS ARE NOT TO SCALE"."""
    rest = _NTS_RE.sub(" ", up)
    rest = _SCALE_LABEL_RE.sub(" ", rest)
    rest = re.sub(r"[^A-Z0-9 ]+", " ", rest).strip()
    if not rest:
        return True
    return len(rest) <= 60 and bool(_VIEW_WORD_RE.search(rest)) and not re.search(
        r"\b(?:ARE|IS|BE|SHALL|DO|DRAWINGS?|ALL|THE)\b", rest)


def _view_kind(title: Optional[str]) -> str:
    if not title:
        return "other"
    t = title.upper()
    if re.search(r"\b(?:ONE|SINGLE)[- ]LINE\b", t):
        return "other"
    if re.search(r"\bRISERS?\b|\bISOMETRICS?\b|\bISO\b|\bDIAGRAMS?\b|\bSCHEMATICS?\b", t):
        return "riser"
    if re.search(r"\bPLANS?\b", t):
        # 'PLUMBING PLAN - SECTION A', 'FLOOR PLAN SECTION', 'PLAN AND ELEVATION': a plan of
        # one area of the building (its pipe counts). Only a title that ends in DETAIL
        # ('SHOWER PAN PLAN DETAIL') is a detail drawn in plan.
        return "detail" if re.search(r"\bDETAILS?\W*$", t) else "plan"
    if re.search(r"\bDETAILS?\b|\bSECTIONS?\b|\bELEVATIONS?\b", t):
        return "detail"
    return "other"


def _clean_title(t: str) -> Optional[str]:
    t = re.sub(r"\s+", " ", t).strip(" :-.,")
    return t or None


@dataclass
class _ScaleLine:
    line: TextLine
    info: ScaleInfo
    labelled: bool
    sheet_level: bool  # inside the title block


@dataclass
class _Anchor:
    title: Optional[str]
    number: Optional[str]
    scale: Optional[ScaleInfo]
    ann: BBox  # title + scale + bubble + underline
    size: float
    lines: list[TextLine] = field(default_factory=list)


class _ViewDetector:
    def __init__(self, page: PageData) -> None:
        self.page = page
        self.W, self.H = float(page.width), float(page.height)
        self.xy, self.curve = page_segments(page)
        self.lines = text_lines(page)
        layout = sheet_layout(page, self.xy)
        self.tb: TitleBlockInfo = analyze_title_block(page, self.lines, layout)
        self.layout: SheetLayout = self.tb.layout
        self.med = self.tb.median_text_size or (
            float(np.median([L.size for L in self.lines])) if self.lines else 1.0)
        self.half = half_size_format(self.W, self.H)
        self.excl: list[BBox] = []
        if self.layout.title_block is not None:
            self.excl.append(self.layout.title_block)
        meta_boxes = ([self.tb.number_bbox] if self.tb.number_bbox else []) + list(self.tb.title_bboxes)
        if meta_boxes:
            pad = 3.0 * max(self.med, 1.0)
            self.excl.extend(_expand(b, pad) for b in meta_boxes)
        x1, y1, x2, y2 = self.xy.T if len(self.xy) else (np.zeros(0),) * 4
        hm = (np.abs(y2 - y1) <= 0.5) & (np.abs(x2 - x1) >= 2.0)
        self.hsegs = np.column_stack([(y1[hm] + y2[hm]) / 2, np.minimum(x1[hm], x2[hm]), np.maximum(x1[hm], x2[hm])])
        cm = self.curve if len(self.xy) else np.zeros(0, bool)
        self.curve_mid = np.column_stack([(x1[cm] + x2[cm]) / 2, (y1[cm] + y2[cm]) / 2]) if len(self.xy) else np.zeros((0, 2))
        self._dims: Optional[_DimensionIndex] = None
        # Short tokens that can be view-bubble numbers ("1", "2A", "B"), found once.
        self.bubble_lines = [B for B in self.lines
                             if B.horizontal and _BUBBLE_RE.match(B.text.strip().upper()) and not self.excluded(B)]

    # ------------------------------------------------------------------ helpers
    def dims(self) -> _DimensionIndex:
        if self._dims is None:
            self._dims = _DimensionIndex(self.page, self.xy, self.curve, self.lines)
        return self._dims

    def measured(self, region: BBox) -> Optional[float]:
        try:
            return self.dims().infer(region)
        except Exception:  # noqa: BLE001
            log.debug("dimension inference failed", exc_info=True)
            return None

    def excluded(self, L: TextLine) -> bool:
        return any(b[0] <= L.cx <= b[2] and b[1] <= L.cy <= b[3] for b in self.excl)

    def in_drawing_area(self, L: TextLine) -> bool:
        da = self.layout.drawing_area
        return da[0] - 1 <= L.cx <= da[2] + 1 and da[1] - 1 <= L.cy <= da[3] + 1

    # ------------------------------------------------------------------ run
    def run(self) -> list[View]:
        if not self.lines and len(self.xy) == 0:
            return []
        scale_lines = self._scale_lines()
        sheet_scale = self._sheet_scale(scale_lines)
        anchors = self._anchors(scale_lines)
        if not anchors:
            return self._finish(self._fallback(sheet_scale))
        if len(anchors) == 1:
            boxes = [self.layout.drawing_area]
        else:
            boxes = self._regions(anchors)
        order = _view_order(boxes, self.H)
        views: list[View] = []
        for vid, i in enumerate(order):
            a = anchors[i]
            kind = _view_kind(a.title)
            if a.title is None and a.scale is not None and a.scale.pts_per_ft:
                kind = "plan"
            views.append(View(
                id=vid,
                bbox=tuple(round(float(v), 2) for v in boxes[i]),  # type: ignore[arg-type]
                title=a.title,
                number=a.number,
                kind=kind,  # type: ignore[arg-type]
                scale=self._view_scale(a, kind, sheet_scale, boxes[i]),
                annotation=_round_box(a.ann),
            ))
        return self._finish(views)

    # ------------------------------------------------------------------ sub-views
    def _finish(self, views: list[View]) -> list[View]:
        """Add the views that have no title of their own - untitled isometric diagrams drawn
        inside a plan's region and enlarged-plan callout areas - re-number everything in
        view order and mark plans that repeat another plan of the same sheet."""
        if not views:
            return views
        extra: list[View] = []
        for what, fn in (("isometric diagrams", self._iso_views), ("enlarged-plan callouts", self._callout_views)):
            try:
                extra += fn(views + extra)
            except Exception:  # noqa: BLE001 - optional refinements never fail the views
                log.exception("finding %s failed on page %s", what, getattr(self.page, "index", "?"))
        allv = views + extra
        order = _view_order([v.bbox for v in allv], self.H)
        out = [replace(allv[i], id=k) for k, i in enumerate(order)]
        try:
            self._mark_duplicates(out)
        except Exception:  # noqa: BLE001
            log.exception("comparing plan views failed on page %s", getattr(self.page, "index", "?"))
        return out

    def _container(self, views: Sequence[View], box: BBox) -> Optional[View]:
        """The smallest plan / other view holding most of ``box``."""
        best = None
        for v in views:
            if v.kind not in ("plan", "other") or v.reference is not None:
                continue
            vb = tuple(v.bbox)
            if _inter_area(box, vb) >= 0.7 * max(_area(box), 1e-9) and (best is None or _area(vb) < _area(tuple(best.bbox))):
                best = v
        return best

    def _iso_views(self, views: Sequence[View]) -> list[View]:
        """Isometric riser diagrams drawn inside a plan's region without a title of their
        own: clusters of linework along both 30 and 150 degree axes. They become NTS riser
        views so their pipe is never measured as plan length."""
        if len(self.xy) == 0:
            return []
        med = max(self.med, 1.0)
        x1, y1, x2, y2 = self.xy.T
        ln = np.hypot(x2 - x1, y2 - y1)
        ang = np.degrees(np.arctan2(-(y2 - y1), x2 - x1)) % 180.0
        long_ = ~self.curve & (ln >= 1.5 * med)
        a30 = long_ & (np.abs(ang - 30.0) <= _ISO_TOL_DEG)
        a150 = long_ & (np.abs(ang - 150.0) <= _ISO_TOL_DEG)
        iso = a30 | a150
        if int(iso.sum()) < 6:
            return []
        da = self.layout.drawing_area
        cell = float(np.clip(max(self.W, self.H) / 300.0, 3.0, 8.0))
        pts, seg = _sample_points(self.xy[iso], cell)
        gw, gh = int(math.ceil(self.W / cell)) + 1, int(math.ceil(self.H / cell)) + 1
        gx = np.clip((pts[:, 0] / cell).astype(np.int64), 0, gw - 1)
        gy = np.clip((pts[:, 1] / cell).astype(np.int64), 0, gh - 1)
        occ = np.zeros((gh, gw), dtype=bool)
        occ[gy, gx] = True
        r = max(1, int(round(5.0 * med / cell)))
        grown = ndimage.binary_dilation(occ, structure=np.ones((2 * r + 1, 2 * r + 1), dtype=bool))
        lab, nlab = ndimage.label(grown)
        if nlab == 0:
            return []
        iso_idx = np.flatnonzero(iso)
        seg_lab = np.zeros(len(iso_idx), dtype=np.int64)
        np.maximum.at(seg_lab, seg, lab[gy, gx])
        mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        out: list[View] = []
        taken = [tuple(v.bbox) for v in views if v.kind in ("riser", "detail")]
        for lb in range(1, nlab + 1):
            m = seg_lab == lb
            if not m.any():
                continue
            rows = iso_idx[m]
            l30, l150 = float(ln[rows][a30[rows]].sum()), float(ln[rows][a150[rows]].sum())
            if l30 + l150 < 25.0 * med or min(l30, l150) < 0.2 * (l30 + l150):
                continue  # one direction only: hatching, a sloped wall
            box = (float(min(x1[rows].min(), x2[rows].min())), float(min(y1[rows].min(), y2[rows].min())),
                   float(max(x1[rows].max(), x2[rows].max())), float(max(y1[rows].max(), y2[rows].max())))
            box = _clip(_expand(box, 2.0 * med), da)
            inside = _inside(box, mx, my) & ~self.curve
            total = float(ln[inside].sum())
            if total <= 0 or (l30 + l150) < 0.25 * total:
                continue
            if any(_inter_area(box, b) >= 0.3 * min(_area(box), _area(b)) for b in taken):
                continue  # already a titled riser / detail view
            host = self._container(views, box)
            if host is None or _area(box) > 0.6 * _area(tuple(host.bbox)):
                continue
            title = self._nearby_title(box, r"\bRISERS?\b|\bISOMETRICS?\b|\bISO\b|\bDIAGRAMS?\b")
            out.append(View(
                id=-1, bbox=_round_box(box), title=title or "Isometric diagram", number=None, kind="riser",
                scale=ScaleInfo(nts=True, source="default", confidence=0.6,
                                warning="This looks like an isometric (riser) diagram drawn inside the plan, so it is "
                                        "treated as not to scale and its pipe is not counted as plan length."),
            ))
            taken.append(box)
        return out

    def _nearby_title(self, box: BBox, pattern: str) -> Optional[str]:
        med = max(self.med, 1.0)
        rx = re.compile(pattern)
        best = None
        for L in self.lines:
            if not L.horizontal or len(L.text) > 60 or not rx.search(L.text.upper()):
                continue
            gap = max(box[0] - L.cx, L.cx - box[2], 0.0) + max(L.bbox[1] - box[3], box[1] - L.bbox[3], 0.0)
            if gap <= 8.0 * med and (best is None or gap < best[0]):
                best = (gap, L.text)
        return _clean_title(best[1]) if best else None

    # enlarged-plan callouts ------------------------------------------------------
    def _sheet_refs(self) -> list[tuple[str, TextLine]]:
        """References to other sheets in the drawing area (``P1.1`` under a callout bubble,
        ``SEE ENLARGED PLAN 1/P1.1``)."""
        own = _norm_sheet(self.tb.meta.sheet_number)
        out = []
        for L in self.lines:
            if not L.horizontal or self.excluded(L) or not self.in_drawing_area(L) or L.size > 2.5 * self.med:
                continue
            for tok in re.split(r"[\s/:,()]+", L.text.upper()):
                if not tok or not re.search(r"\d\.\d|\d{3}", tok) or match_sheet_number(tok) is None:
                    continue
                if _norm_sheet(tok) != own:
                    out.append((_norm_sheet(tok), L))
        return out

    def _loops(self) -> list[tuple[BBox, float, int]]:
        """Closed dashed outlines (enlarged-plan boundaries): ``(box, interior fraction,
        loop number)`` per loop at least 40 pt across. An L-shaped
        or stepped outline gives one box per band of rows of equal width, so the boxes
        cover the enclosed area without its notch."""
        page = self.page
        styles = page.styles or {}
        # Callout boundaries are dashed / phantom lines (walls and pipes are solid): pens with
        # a dash pattern; heavy solid pens drawn as separate short pieces (exploded dashes);
        # and "Print to PDF" heavy dashes, written as one small filled outline per dash.
        dashed = {k for k, st in styles.items() if not k.startswith("fill|") and st.dashes}
        heavy = {k for k, st in styles.items() if not k.startswith("fill|") and not st.dashes and st.width >= 0.5}
        n_seg = {pa.id: len(pa.seg_ids) for pa in page.paths}
        fill_paths = {pa.id for pa in page.paths if not pa.style and pa.fill
                      and max(pa.bbox[2] - pa.bbox[0], pa.bbox[3] - pa.bbox[1]) <= 40.0 and len(pa.seg_ids) <= 80}
        rows = [(sg.x1, sg.y1, sg.x2, sg.y2, sg.style) for sg in page.segments if sg.style in dashed]
        rows += [(sg.x1, sg.y1, sg.x2, sg.y2, sg.style + "#pieces") for sg in page.segments
                 if sg.style in heavy and n_seg.get(sg.path_id, 0) == 1
                 and math.hypot(sg.x2 - sg.x1, sg.y2 - sg.y1) <= 12.0]
        rows += [(sg.x1, sg.y1, sg.x2, sg.y2, "fill") for sg in page.segments
                 if sg.style.startswith("fill|") and sg.path_id in fill_paths]
        if not rows:
            return []
        cell = 1.5
        gw, gh = int(math.ceil(self.W / cell)) + 2, int(math.ceil(self.H / cell)) + 2
        da = self.layout.drawing_area
        out: list[tuple[BBox, float, int]] = []
        n_loops = 0
        by_pen: dict[str, list[tuple[float, float, float, float]]] = {}
        for x_1, y_1, x_2, y_2, st in rows:
            by_pen.setdefault(_pen_of(st), []).append((x_1, y_1, x_2, y_2))
        for st, segs in by_pen.items():
            xy = np.asarray(segs, dtype=float)
            xy = xy[np.isfinite(xy).all(axis=1)]
            if len(xy) < 4:
                continue
            pts, _seg = _sample_points(xy, cell / 2.0)
            gx = np.clip((pts[:, 0] / cell).astype(np.int64), 0, gw - 1)
            gy = np.clip((pts[:, 1] / cell).astype(np.int64), 0, gh - 1)
            occ = np.zeros((gh, gw), dtype=bool)
            occ[gy, gx] = True
            occ = ndimage.binary_dilation(occ, structure=np.ones((3, 3), dtype=bool), iterations=2)
            lab, n = ndimage.label(occ)
            for k, sl in enumerate(ndimage.find_objects(lab), start=1):
                if sl is None:
                    continue
                h_, w_ = (sl[0].stop - sl[0].start) * cell, (sl[1].stop - sl[1].start) * cell
                if h_ < 40.0 or w_ < 40.0:
                    continue
                comp = lab[sl] == k
                holes = ndimage.binary_fill_holes(comp) & ~comp
                if float(holes.sum()) < 0.45 * comp.size:
                    continue
                hl, nh = ndimage.label(holes)
                sizes = np.bincount(hl.ravel(), minlength=nh + 1)
                sizes[0] = 0
                big = ndimage.binary_fill_holes(hl == int(np.argmax(sizes)))  # the area the outline encloses
                interior = float(sizes.max()) / float(comp.size)
                if interior < 0.45:
                    continue
                ys, xs = np.nonzero(big)
                box = ((sl[1].start + xs.min() - 1) * cell, (sl[0].start + ys.min() - 1) * cell,
                       (sl[1].start + xs.max() + 2) * cell, (sl[0].start + ys.max() + 2) * cell)
                if box[2] - box[0] < 40.0 or box[3] - box[1] < 40.0:
                    continue
                if _area(box) >= 0.5 * _area(da):
                    continue  # the sheet border
                for r in _row_bands(big, 20.0 / cell, 6.0 / cell):
                    band = ((sl[1].start + r[0] - 1) * cell, (sl[0].start + r[1] - 1) * cell,
                            (sl[1].start + r[2] + 2) * cell, (sl[0].start + r[3] + 2) * cell)
                    out.append((_snap_to_outline(band, xy, 3.0 * cell), interior, n_loops))
                n_loops += 1
        return out

    def _callout_views(self, views: Sequence[View]) -> list[View]:
        """Areas of a plan drawn again, enlarged, on another sheet: a closed boundary (heavy
        or dashed outline) next to a reference to that sheet (``1/P1.1`` bubbles, ``SEE
        ENLARGED PLAN``). They become reference-only views (``View.reference``)."""
        refs = self._sheet_refs()
        # A sheet referenced all over the plan is a details sheet (equipment detail tags);
        # an enlarged plan is called out once or twice.
        seen = Counter(r for r, _L in refs)
        refs = sorted((r for r in refs if seen[r[0]] <= 3), key=lambda r: seen[r[0]])
        if not refs:
            return []
        loops = self._loops()
        if not loops:
            return []
        med = max(self.med, 1.0)
        reach = 12.0 * med
        out: list[View] = []
        used: set[int] = set()
        for ref, L in refs:
            best = None
            for box, _f, k in loops:
                inside = box[0] <= L.cx <= box[2] and box[1] <= L.cy <= box[3]
                edge = min(abs(L.cx - box[0]), abs(L.cx - box[2]), abs(L.cy - box[1]), abs(L.cy - box[3]))
                if inside:  # "SEE ENLARGED PLAN 1/P1.1" written inside the box, or a bubble on its edge
                    gap = 0.0 if _CALLOUT_TEXT_RE.search(L.text.upper()) else edge
                else:
                    gap = _box_gap(L.bbox, box)
                if gap <= reach and (best is None or gap < best[0]):
                    best = (gap, k)
            if best is None or best[1] in used:
                continue
            bands = [b for b, _f, k in loops if k == best[1]]
            whole = _union(bands)
            host = self._container(views, whole)
            if host is None or _area(whole) > 0.6 * _area(tuple(host.bbox)):
                continue
            used.add(best[1])
            note = (f"This area is drawn enlarged on sheet {ref}. Its items are shown here for reference and "
                    f"counted on {ref}; they count on this sheet only if {ref} is left out of the takeoff.")
            for box in bands:
                out.append(View(
                    id=-1, bbox=_round_box(box), title=f"Enlarged plan area (see {ref})", number=None, kind="plan",
                    scale=replace(host.scale),
                    reference={"kind": "enlarged", "sheet": ref, "view": None, "items": "all", "note": note},
                ))
        return out

    # duplicate plans ----------------------------------------------------------
    def _view_tokens(self, v: View) -> list[tuple[str, float, float]]:
        b = tuple(v.bbox)
        out = []
        for L in self.lines:
            t = L.text.strip().upper()
            if not L.horizontal or not (b[0] <= L.cx <= b[2] and b[1] <= L.cy <= b[3]):
                continue
            if not t or len(t) > 14 or '"' in t or parse_scale_text(t) is not None or not re.search(r"[A-Z0-9]", t):
                continue
            out.append((t, L.cx, L.cy))
        return out

    def _mark_duplicates(self, views: list[View]) -> None:
        """Two plans of the same rooms on one sheet (same room names / tags at the same
        relative positions): the second one becomes reference-only - fixtures only when the
        titles name different piping systems (a water plan and a waste & vent plan)."""
        plans = [v for v in views if v.kind == "plan" and v.reference is None]
        if len(plans) < 2:
            return
        med = max(self.med, 1.0)
        toks = {v.id: self._view_tokens(v) for v in plans}
        marked: set[int] = set()
        for i, A in enumerate(plans):
            for B in plans[i + 1:]:
                if A.id in marked or B.id in marked:
                    continue
                pa, pb = A.scale.pts_per_ft, B.scale.pts_per_ft
                if pa and pb and abs(pa / pb - 1.0) > 0.03:
                    continue
                n, matched, common = _translation_matches(toks[A.id], toks[B.id], 1.5 * med)
                if matched < 6 or matched < 0.3 * n:
                    continue
                fa, fb = _title_systems(A.title), _title_systems(B.title)
                if fa and fb and fa != fb:
                    items = "fixtures"  # a water plan and a waste & vent plan of the same rooms
                elif _norm_title(A.title) == _norm_title(B.title):
                    items = "all"  # the same plan drawn twice
                else:
                    continue  # other levels / units with the same layout: both count
                keep, ref = A, B
                what = "fixtures drawn on both plans are" if items == "fixtures" else "items are"
                note = (f"{_view_name(ref)} shows the same rooms as {_view_name(keep)}, so its {what} shown for "
                        f"reference only and counted once, on {_view_name(keep)}.")
                if items == "fixtures":
                    note += " Pipe is counted on both plans (they show different systems)."
                both = {t for t, _x, _y in toks[A.id]} & {t for t, _x, _y in toks[B.id]}
                tags = sorted(t for t in both if re.fullmatch(r"[A-Z][A-Z0-9-]{0,7}", t)) if items == "fixtures" else None
                ref.reference = {"kind": "duplicate", "sheet": None, "view": keep.id, "items": items, "tags": tags,
                                 "note": note[:1].upper() + note[1:]}
                marked.add(ref.id)

    # ------------------------------------------------------------------ scales
    def _scale_lines(self) -> list[_ScaleLine]:
        out: list[_ScaleLine] = []
        for L in self.lines:
            if len(L.text) > 90:
                continue
            info = parse_scale_text(L.text)
            if info is None:
                continue
            up = normalize_measure_text(L.text)
            labelled = bool(_SCALE_LABEL_RE.search(up))
            if info.nts and not _nts_stands_alone(up):
                continue  # "DRAWINGS ARE DIAGRAMMATIC AND NOT TO SCALE" - a note, not a scale
            out.append(_ScaleLine(L, info, labelled, self.excluded(L) or not self.in_drawing_area(L)))
        return out

    @staticmethod
    def _sheet_scale(scale_lines: Sequence[_ScaleLine]) -> Optional[ScaleInfo]:
        sheet = [sl for sl in scale_lines if sl.sheet_level and sl.labelled]
        for sl in sheet:
            if sl.info.pts_per_ft:
                return replace(sl.info)
        for sl in sheet:
            if sl.info.nts:
                return replace(sl.info)
        return None

    def _view_scale(self, a: _Anchor, kind: str, sheet_scale: Optional[ScaleInfo], bbox: BBox) -> ScaleInfo:
        if a.scale is not None:
            s = replace(a.scale)
        elif kind == "riser":
            s = ScaleInfo(nts=True, source="default", confidence=0.5,
                          warning="No scale is noted for this diagram, so it is treated as not to scale.")
        elif sheet_scale is not None:
            s = replace(sheet_scale, confidence=min(sheet_scale.confidence, 0.75))
        else:
            s = ScaleInfo()
        if s.pts_per_ft and not s.nts:
            measured = self.measured(bbox)
            if measured is None and self.half and s.source == "text":
                reduced = _reduced_print(s, self.cap_height(), self.half)
                if reduced is not None:
                    return reduced
            s = _reconcile(s, measured, self.half)
        return s

    def cap_height(self, region: Optional[BBox] = None) -> Optional[float]:
        """Typical cap height (pt) of the short annotations (pipe labels, tags, room names)
        in ``region`` - the drawing area by default: lettering is uniform over a sheet - or
        None with too few of them."""
        region = region or self.layout.drawing_area
        sizes = [float(t.size) for t in self.page.texts
                 if t.text and len(t.text.strip()) <= 14 and 0.5 <= (t.size or 0) <= 72.0
                 and region[0] <= (t.bbox[0] + t.bbox[2]) / 2 <= region[2]
                 and region[1] <= (t.bbox[1] + t.bbox[3]) / 2 <= region[3]]
        if len(sizes) < 15:
            return None
        return CAP_HEIGHT_EM * float(np.median(sizes))

    def _fallback(self, sheet_scale: Optional[ScaleInfo]) -> list[View]:
        """No view titles: one view over the drawing area if any scale is known."""
        da = self.layout.drawing_area
        sheet_type = self.tb.meta.sheet_type

        def kind_for(scaled: bool) -> str:
            if sheet_type in ("plan", "enlarged_plan") or (sheet_type == "other" and scaled):
                return "plan"
            return {"riser": "riser", "detail": "detail"}.get(sheet_type, "other")

        if sheet_scale is not None:
            s = replace(sheet_scale)
            if s.pts_per_ft:
                s = _reconcile(s, self.measured(da), self.half)
            kind = kind_for(bool(s.pts_per_ft))
            return [View(id=0, bbox=_round_box(da), title=None, number=None, kind=kind, scale=s)]  # type: ignore[arg-type]
        if self.lines and len(self.xy):
            m = self.measured(da)
            kind = kind_for(True)
            if m:
                s = ScaleInfo(
                    pts_per_ft=m,
                    text=describe_scale(m),
                    source="default",
                    confidence=0.6,
                    warning=f"No scale note was found, so the scale ({describe_scale(m)}) was measured from the "
                            "dimensions. Check it by calibrating a known dimension.",
                )
                return [View(id=0, bbox=_round_box(da), title=None, number=None, kind=kind, scale=s)]  # type: ignore[arg-type]
        return []

    # ------------------------------------------------------------------ anchors
    def _anchors(self, scale_lines: Sequence[_ScaleLine]) -> list[_Anchor]:
        anchors: list[_Anchor] = []
        used: set[int] = set()
        da_scales = [sl for sl in scale_lines if not sl.sheet_level and sl.line.horizontal]
        for sl in sorted(da_scales, key=lambda x: (x.line.bbox[1], x.line.bbox[0])):
            title, tlines = self._title_for_scale(sl, used)
            if title is None and not sl.labelled:
                continue  # a bare "1:12" or similar with nothing that makes it a view
            used.add(id(sl.line))
            used.update(id(T) for T in tlines)
            anchors.append(self._make_anchor(title, tlines, sl))

        scale_ids = {id(sl.line) for sl in scale_lines}
        for L in self.lines:
            if id(L) in used or id(L) in scale_ids or not L.horizontal or self.excluded(L):
                continue
            if not self.in_drawing_area(L):
                continue
            up = L.text.upper()
            if len(up) > 60 or not _VIEW_WORD_RE.search(up) or _NOT_VIEW_TITLE_RE.search(up):
                continue
            if L.size < 0.9 * self.med:
                continue
            a = self._make_anchor(L.text, [L], None)
            cues = (a.number is not None) + (self._underline(L.bbox, L.size) is not None) + (L.size >= 1.4 * self.med)
            if cues >= 2:
                used.add(id(L))
                anchors.append(a)

        # Drop anchors whose annotation overlaps an earlier one.
        kept: list[_Anchor] = []
        for a in anchors:
            if all(_inter_area(a.ann, k.ann) <= 0.3 * min(_area(a.ann), _area(k.ann)) for k in kept):
                kept.append(a)
        return kept

    def _title_for_scale(self, sl: _ScaleLine, used: set[int]) -> tuple[Optional[str], list[TextLine]]:
        L = sl.line
        s = L.size
        up = normalize_measure_text(L.text)
        if _SCALE_LABEL_RE.search(up):
            pre = re.split(r"\bSCALE\b", up, maxsplit=1)[0].strip(" :-")
            if re.search(r"[A-Z]{3}", pre):
                return _clean_title(pre), []
        else:
            # "WATER RISER DIAGRAM  NTS", "PLUMBING PLAN 1/4"=1'-0"": the title is the rest.
            rest = _ARCH_RE.sub(" ", up)
            rest = _RATIO_RE.sub(" ", _NTS_RE.sub(" ", rest)).strip(" :-")
            if _VIEW_WORD_RE.search(rest):
                return _clean_title(rest), []

        def usable(T: TextLine) -> bool:
            return (
                T is not L
                and id(T) not in used
                and T.horizontal
                and not self.excluded(T)
                and len(T.text) <= 70
                and re.search(r"[A-Z]{2}", T.text.upper()) is not None
                and not _BUBBLE_RE.match(T.text.strip().upper())
                and parse_scale_text(T.text) is None
            )

        above = [
            T for T in self.lines
            if T.bbox[3] <= L.bbox[1] + 0.3 * s
            and L.bbox[1] - T.bbox[3] <= 2.5 * max(T.size, s)
            and (_overlap_1d(T.bbox[0], T.bbox[2], L.bbox[0], L.bbox[2]) > 0 or abs(T.bbox[0] - L.bbox[0]) <= 3 * s)
            and T.size >= 0.8 * s
            and usable(T)
        ]
        if above:
            T = min(above, key=lambda T: L.bbox[1] - T.bbox[3])
            block = [T]
            while len(block) < 3:
                top = block[0]
                more = [
                    U for U in self.lines
                    if U not in block
                    and usable(U)
                    and 0.75 <= U.size / top.size <= 1.33
                    and -0.3 * top.size <= top.bbox[1] - U.bbox[3] <= 1.0 * top.size
                    and _overlap_1d(U.bbox[0], U.bbox[2], top.bbox[0], top.bbox[2]) > 0.2 * min(U.width, top.width)
                ]
                if not more:
                    break
                block.insert(0, min(more, key=lambda U: top.bbox[1] - U.bbox[3]))
            return _clean_title(" ".join(B.text for B in block)), block

        beside = [
            T for T in self.lines
            if abs(T.cy - L.cy) <= 0.6 * max(T.size, s)
            and 0 <= L.bbox[0] - T.bbox[2] <= 25 * s
            and _VIEW_WORD_RE.search(T.text.upper())
            and usable(T)
        ]
        if beside:
            T = min(beside, key=lambda T: L.bbox[0] - T.bbox[2])
            return _clean_title(T.text), [T]
        return None, []

    def _make_anchor(self, title: Optional[str], tlines: Sequence[TextLine], sl: Optional[_ScaleLine]) -> _Anchor:
        number = None
        if title:
            m = _LEADING_NUMBER_RE.match(title)
            if m:
                number, title = m.group(1), _clean_title(m.group(2))
        boxes = [T.bbox for T in tlines]
        if sl is not None:
            boxes.append(sl.line.bbox)
        size = max([T.size for T in tlines] + ([sl.line.size] if sl else []) + [1.0])
        core = _union(boxes)
        title_box = _union([T.bbox for T in tlines]) if tlines else core
        ann_parts = [core]
        ul = self._underline(title_box, size)
        if ul is not None:
            ann_parts.append(ul)
        if number is None:
            bub = self._bubble(title_box, core, size)
            if bub is not None:
                number, bbox = bub
                ann_parts.append(bbox)
        return _Anchor(
            title=title,
            number=number,
            scale=replace(sl.info) if sl is not None else None,
            ann=_expand(_union(ann_parts), 1.0),
            size=size,
            lines=list(tlines) + ([sl.line] if sl else []),
        )

    def _bubble(self, title_box: BBox, core: BBox, size: float) -> Optional[tuple[str, BBox]]:
        best = None
        best_gap = math.inf
        for B in self.bubble_lines:
            gap = title_box[0] - B.bbox[2]
            if gap < -0.5 * size or gap > 10 * size:
                continue
            if not (core[1] - 1.5 * size <= B.cy <= core[3] + 1.5 * size):
                continue
            if gap < best_gap:
                best, best_gap = B, gap
        if best is None:
            return None
        box = best.bbox
        if len(self.curve_mid):
            r = 2.5 * max(best.height, best.width, 0.5 * size)
            d = np.hypot(self.curve_mid[:, 0] - best.cx, self.curve_mid[:, 1] - best.cy)
            near = self.curve_mid[d <= r]
            if len(near):
                box = _union([box, (near[:, 0].min(), near[:, 1].min(), near[:, 0].max(), near[:, 1].max())])
                box = _expand(box, 1.0)
        return best.text.strip().upper(), box

    def _underline(self, title_box: BBox, size: float) -> Optional[BBox]:
        if len(self.hsegs) == 0:
            return None
        hy, ha, hb = self.hsegs[:, 0], self.hsegs[:, 1], self.hsegs[:, 2]
        tw = max(title_box[2] - title_box[0], 1.0)
        m = (hy >= title_box[3] - 0.2 * size) & (hy <= title_box[3] + 1.2 * size)
        m &= (np.minimum(hb, title_box[2]) - np.maximum(ha, title_box[0])) >= 0.5 * tw
        if not m.any():
            return None
        return (float(ha[m].min()), float(hy[m].min()), float(hb[m].max()), float(hy[m].max()))

    # ------------------------------------------------------------------ regions
    def _regions(self, anchors: Sequence[_Anchor]) -> list[BBox]:
        da = self.layout.drawing_area
        fallback = [_clip(_expand(a.ann, 2.0 * a.size), da) for a in anchors]
        if len(self.xy) == 0:
            return fallback
        W, H = self.W, self.H
        cell = float(np.clip(max(W, H) / 400.0, 2.0, 8.0))
        dil = float(np.clip(0.01 * max(W, H), 8.0, 20.0))

        x1, y1, x2, y2 = self.xy.T
        mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        # Midpoints strictly inside (border / title-block rules lie on the edge).
        keep = _inside(_expand(da, -2.0), mx, my)
        seg_len = np.hypot(x2 - x1, y2 - y1)
        daw, dah = da[2] - da[0], da[3] - da[1]
        # Rules spanning (nearly) the whole drawing area are sheet furniture, not views.
        sheet_rule = ((np.abs(y2 - y1) <= 0.5) & (seg_len >= 0.9 * daw)) | ((np.abs(x2 - x1) <= 0.5) & (seg_len >= 0.9 * dah))
        keep &= ~sheet_rule
        if self.layout.title_block_side == "corner" and self.layout.title_block is not None:
            tb = self.layout.title_block  # a corner box lies inside the drawing area
            keep &= ~(_inside(tb, x1, y1) & _inside(tb, x2, y2))
        for a in anchors:
            # The annotation itself, plus a band to its right where north arrows and
            # long title underlines sit.
            box = (a.ann[0] - 2.0, a.ann[1] - 2.0, a.ann[2] + 6.0 * a.size, a.ann[3] + 2.0)
            keep &= ~(_inside(box, x1, y1) & _inside(box, x2, y2))
        kept_idx = np.flatnonzero(keep)
        pts, pt_seg = _sample_points(self.xy[kept_idx], cell)
        if len(pts) == 0:
            return fallback

        gw, gh = int(math.ceil(W / cell)) + 1, int(math.ceil(H / cell)) + 1
        gx = np.clip((pts[:, 0] / cell).astype(np.int64), 0, gw - 1)
        gy = np.clip((pts[:, 1] / cell).astype(np.int64), 0, gh - 1)
        occ = np.zeros((gh, gw), dtype=bool)
        occ[gy, gx] = True

        # Tables, notes boxes and other text blocks are recognised on the raw
        # (undilated) components - before dilation can fuse them with a view drawn
        # next to them - and taken out.
        raw, nraw = ndimage.label(occ, structure=np.ones((3, 3), dtype=int))
        drop = self._non_view_components(raw, nraw, raw[gy, gx], pt_seg, pts, cell)
        keep_pts = ~drop[raw[gy, gx]]
        if not keep_pts.any():
            return fallback
        pts, gx, gy = pts[keep_pts], gx[keep_pts], gy[keep_pts]
        occ[:] = False
        occ[gy, gx] = True

        r = max(1, int(round(dil / cell)))
        grown = ndimage.binary_dilation(occ, structure=np.ones((1, 2 * r + 1), dtype=bool))
        grown = ndimage.binary_dilation(grown, structure=np.ones((2 * r + 1, 1), dtype=bool))
        lab, nlab = ndimage.label(grown, structure=np.ones((3, 3), dtype=int))
        if nlab == 0:
            return fallback
        plab = lab[gy, gx]

        blob_box = _label_boxes(plab, pts, nlab)
        bx0, by0, bx1, by1 = blob_box.T
        counts = np.bincount(plab, minlength=nlab + 1)
        significant = (counts >= 20) | (((bx1 - bx0) * (by1 - by0)) >= (3 * dil) ** 2)
        significant[0] = False
        sig_lab = np.where(significant[lab], lab, 0)

        # Pass 1: each title claims the blobs it sees directly above it.
        max_gap = 0.4 * dah
        cost = np.full(nlab + 1, np.inf)
        owner = np.full(nlab + 1, -1, dtype=np.int64)
        seen_by: dict[int, list[int]] = {}
        for ai, a in enumerate(anchors):
            seen = _seen(sig_lab, a.ann, cell, max_gap, up=True) or _seen(lab, a.ann, cell, max_gap, up=True)
            if not seen:
                # Nothing straight above the title: look over a wider column band
                # (titles are often left-aligned under a view offset to the right).
                aw = a.ann[2] - a.ann[0]
                wide = (a.ann[0] - aw, a.ann[1], a.ann[2] + 4 * aw, a.ann[3])
                seen = {lb: g + 0.5 * aw for lb, g in _seen(sig_lab, wide, cell, max_gap, up=True).items()}
            for lb, g in seen.items():
                seen_by.setdefault(lb, []).append(ai)
                if g < cost[lb]:
                    cost[lb], owner[lb] = g, ai
        # Titles that see nothing above may sit above their view.
        claimed = set(owner[owner >= 0].tolist())
        for ai, a in enumerate(anchors):
            if ai in claimed:
                continue
            for lb, g in _seen(sig_lab, a.ann, cell, max_gap, up=False).items():
                if owner[lb] < 0 and 2.5 * g < cost[lb]:
                    cost[lb], owner[lb] = 2.5 * g, ai

        # Pass 2: unclaimed blobs join the view whose blobs they touch.
        attach = max(2.5 * dil, 0.04 * min(W, H))
        for _ in range(8):
            asg = np.flatnonzero(owner[1:] >= 0) + 1
            un = np.flatnonzero(owner[1:] < 0) + 1
            if not len(asg) or not len(un):
                break
            A = blob_box[asg]
            changed = False
            for b in un:
                gaps = _box_gaps(blob_box[b], A)
                k = int(np.argmin(gaps))
                if gaps[k] <= attach:
                    owner[b] = owner[asg[k]]
                    changed = True
            if not changed:
                break

        point_owner = owner[plab]
        self._split_shared_blobs(anchors, seen_by, plab, pts, point_owner)
        boxes: list[BBox] = []
        for ai in range(len(anchors)):
            m = point_owner == ai
            if m.any():
                p = pts[m]
                boxes.append((float(p[:, 0].min()), float(p[:, 1].min()), float(p[:, 0].max()), float(p[:, 1].max())))
            else:
                boxes.append(fallback[ai])
        boxes = _resolve_overlaps(boxes, pts, point_owner)
        return [_clip(_expand(b, cell), da) for b in boxes]

    @staticmethod
    def _split_shared_blobs(anchors: Sequence[_Anchor], seen_by: dict[int, list[int]], plab: np.ndarray,
                            pts: np.ndarray, point_owner: np.ndarray) -> None:
        """Side-by-side views joined into one blob (two partial plans of the same rooms
        tied together by a grid line or the building outline) are split between the
        titles that all see the blob above them: each point goes to the title whose
        centre is nearest along the row of titles (in place on ``point_owner``)."""
        for lb, ais in seen_by.items():
            ais = sorted(set(ais))
            if len(ais) < 2:
                continue
            # titles in one row (similar height on the sheet), side by side
            ys = [(anchors[ai].ann[1] + anchors[ai].ann[3]) / 2 for ai in ais]
            size = max(anchors[ai].size for ai in ais)
            if max(ys) - min(ys) > 4.0 * size:
                continue
            xs = np.array([(anchors[ai].ann[0] + anchors[ai].ann[2]) / 2 for ai in ais])
            if np.min(np.diff(np.sort(xs))) < 10.0 * size:
                continue
            m = plab == lb
            if not m.any():
                continue
            near = np.argmin(np.abs(pts[m, 0][:, None] - xs[None, :]), axis=1)
            point_owner[np.flatnonzero(m)] = np.array(ais)[near]

    def _non_view_components(self, raw: np.ndarray, nraw: int, praw: np.ndarray, pt_seg: np.ndarray,
                             pts: np.ndarray, cell: float) -> np.ndarray:
        """Raw linework components that are text blocks rather than drawings.

        * a table / box right under (or around) a SCHEDULE / LEGEND / NOTES heading
          with text covering >= 10 % of it;
        * any box whose area is >= 30 % text, or >= 15 % text with only a handful
          of strokes (general notes, contractor notes, keyed-note lists).

        Plans and risers carry labels too, but sparsely. Returns a bool per label.
        """
        drop = np.zeros(nraw + 1, dtype=bool)
        if nraw == 0:
            return drop
        box = _label_boxes(praw, pts, nraw)
        n_segs = np.zeros(nraw + 1, dtype=np.int64)
        if len(pt_seg):
            m = int(pt_seg.max()) + 1
            pairs = np.unique(praw.astype(np.int64) * m + pt_seg)  # distinct (component, segment)
            n_segs = np.bincount(pairs // m, minlength=nraw + 1)
        frac = _text_fraction(self.lines, box, raw.shape, cell)
        headed = np.zeros(nraw + 1, dtype=bool)
        gh, gw = raw.shape
        for L in self.lines:
            if not L.horizontal or not _HEADING_RE.search(L.text.upper()):
                continue
            gx = min(max(int(L.cx // cell), 0), gw - 1)
            gy = min(max(int(L.cy // cell), 0), gh - 1)
            enclosing = (box[:, 0] <= L.cx) & (box[:, 2] >= L.cx) & (box[:, 1] <= L.cy) & (box[:, 3] >= L.cy)
            headed |= enclosing
            headed[raw[gy, gx]] = True
            headed[list(_seen(raw, L.bbox, cell, 4.0 * L.size, up=False))] = True
        drop = (headed & (frac >= 0.1)) | (frac >= 0.3) | ((n_segs <= 12) & (frac >= 0.15))
        drop[0] = False
        return drop


def _label_boxes(plab: np.ndarray, pts: np.ndarray, nlab: int) -> np.ndarray:
    """Per-label bounding boxes ``(nlab + 1, 4)`` of the points carrying each label
    (``inf`` rows for labels without points)."""
    bx0 = np.full(nlab + 1, np.inf)
    by0 = np.full(nlab + 1, np.inf)
    bx1 = np.full(nlab + 1, -np.inf)
    by1 = np.full(nlab + 1, -np.inf)
    np.minimum.at(bx0, plab, pts[:, 0])
    np.minimum.at(by0, plab, pts[:, 1])
    np.maximum.at(bx1, plab, pts[:, 0])
    np.maximum.at(by1, plab, pts[:, 1])
    return np.column_stack([bx0, by0, bx1, by1])


def _text_fraction(lines: Sequence[TextLine], boxes: np.ndarray, shape: tuple[int, int], cell: float) -> np.ndarray:
    """Fraction of each box's area covered by text lines centred inside it, using an
    integral image of text area so each box costs O(1)."""
    gh, gw = shape
    grid = np.zeros((gh + 1, gw + 1))
    if lines:
        cx = np.array([L.cx for L in lines])
        cy = np.array([L.cy for L in lines])
        area = np.array([L.width * L.height for L in lines])
        ix = np.clip((cx / cell).astype(np.int64), 0, gw - 1)
        iy = np.clip((cy / cell).astype(np.int64), 0, gh - 1)
        np.add.at(grid, (iy + 1, ix + 1), area)
    integ = grid.cumsum(axis=0).cumsum(axis=1)
    ok = np.isfinite(boxes).all(axis=1)
    out = np.zeros(len(boxes))
    if not ok.any():
        return out
    b = boxes[ok]
    c0 = np.clip((b[:, 0] / cell).astype(np.int64), 0, gw - 1)
    r0 = np.clip((b[:, 1] / cell).astype(np.int64), 0, gh - 1)
    c1 = np.clip((b[:, 2] / cell).astype(np.int64), 0, gw - 1) + 1
    r1 = np.clip((b[:, 3] / cell).astype(np.int64), 0, gh - 1) + 1
    total = integ[r1, c1] - integ[r0, c1] - integ[r1, c0] + integ[r0, c0]
    area = np.maximum(b[:, 2] - b[:, 0], cell) * np.maximum(b[:, 3] - b[:, 1], cell)
    out[ok] = total / area
    return out


def _view_order(boxes: Sequence[BBox], page_h: float) -> list[int]:
    """Reading order (rows, then left to right), except that a view lying inside
    another view's box (a riser drawn in the notch of an L-shaped plan) is listed
    right before its container, so "first view containing the point" is the most
    specific one."""
    def reading(i: int) -> tuple[float, float]:
        return (round(boxes[i][1] / max(0.05 * page_h, 1.0)), boxes[i][0])

    n = len(boxes)
    container: list[Optional[int]] = [None] * n
    for i in range(n):
        ai = _area(boxes[i])
        best = None
        for j in range(n):
            if i != j and _area(boxes[j]) > ai and _inter_area(boxes[i], boxes[j]) >= 0.8 * max(ai, 1e-9):
                if best is None or _area(boxes[j]) < _area(boxes[best]):
                    best = j
        container[i] = best
    out: list[int] = []

    def emit(i: int) -> None:
        for k in sorted((k for k in range(n) if container[k] == i), key=reading):
            emit(k)
        out.append(i)

    for i in sorted((i for i in range(n) if container[i] is None), key=reading):
        emit(i)
    return out if len(out) == n else sorted(range(n), key=reading)


def _seen(lab: np.ndarray, ann: BBox, cell: float, max_gap: float, up: bool) -> dict[int, float]:
    """Labels first hit when scanning each grid column of ``ann`` upward (or
    downward) from it, with the distance in points to the first hit."""
    gh, gw = lab.shape
    c0 = max(0, int(ann[0] // cell) - 1)
    c1 = min(gw, int(ann[2] // cell) + 2)
    rows = int(max_gap // cell) + 1
    if c1 <= c0:
        return {}
    if up:
        r_top = max(0, min(gh, int(ann[1] // cell)))
        sub = lab[max(0, r_top - rows): r_top, c0:c1][::-1]
    else:
        r_bot = max(0, min(gh, int(ann[3] // cell) + 1))
        sub = lab[r_bot: r_bot + rows, c0:c1]
    if sub.size == 0:
        return {}
    has = sub > 0
    valid = has.any(axis=0)
    first = has.argmax(axis=0)
    out: dict[int, float] = {}
    for col in np.flatnonzero(valid):
        lb = int(sub[first[col], col])
        g = float(first[col]) * cell
        if g < out.get(lb, math.inf):
            out[lb] = g
    return out


def _sample_points(xy: np.ndarray, step: float, max_points: int = 3_000_000) -> tuple[np.ndarray, np.ndarray]:
    """Points every ``step`` pt along each segment (endpoints included), and the
    index (into ``xy``) of the segment each point came from."""
    if len(xy) == 0:
        return np.zeros((0, 2)), np.zeros(0, dtype=np.int64)
    x1, y1, x2, y2 = xy.T
    ln = np.hypot(x2 - x1, y2 - y1)
    total = float((np.ceil(ln / step) + 1).sum())
    if total > max_points:
        step *= math.sqrt(total / max_points)
    k = np.minimum(np.ceil(ln / step).astype(np.int64) + 1, 4000)
    seg = np.repeat(np.arange(len(xy)), k)
    start = np.repeat(np.cumsum(k) - k, k)
    j = np.arange(int(k.sum())) - start
    t = j / np.maximum(np.repeat(k - 1, k), 1)
    return np.column_stack([x1[seg] + t * (x2 - x1)[seg], y1[seg] + t * (y2 - y1)[seg]]), seg


def _resolve_overlaps(boxes: list[BBox], pts: np.ndarray, owner: np.ndarray) -> list[BBox]:
    """Cut back a view box that heavily overlaps a smaller one, along the side facing
    it, when the cut keeps >= 85 % of the larger view's linework."""
    boxes = list(boxes)
    n = len(boxes)
    for _ in range(2):
        changed = False
        for i in range(n):
            for j in range(i + 1, n):
                a, b = boxes[i], boxes[j]
                inter = _inter_area(a, b)
                if inter <= 0.15 * max(min(_area(a), _area(b)), 1e-9):
                    continue
                big, small = (i, j) if _area(a) >= _area(b) else (j, i)
                B, S = boxes[big], boxes[small]
                m = owner == big
                if not m.any():
                    continue
                p = pts[m]
                cuts = [
                    (B[0], B[1], S[0] - 1.0, B[3]),
                    (S[2] + 1.0, B[1], B[2], B[3]),
                    (B[0], B[1], B[2], S[1] - 1.0),
                    (B[0], S[3] + 1.0, B[2], B[3]),
                ]
                best, best_frac = None, 0.0
                for cut in cuts:
                    if cut[2] <= cut[0] or cut[3] <= cut[1]:
                        continue
                    frac = float(_inside(cut, p[:, 0], p[:, 1]).mean())
                    if frac > best_frac:
                        best, best_frac = cut, frac
                if best is not None and best_frac >= 0.85:
                    q = p[_inside(best, p[:, 0], p[:, 1])]
                    boxes[big] = (float(q[:, 0].min()), float(q[:, 1].min()), float(q[:, 0].max()), float(q[:, 1].max()))
                    changed = True
        if not changed:
            break
    return boxes


_ISO_TOL_DEG = 3.0
_TITLE_SYSTEMS = (
    ("water", re.compile(r"\bWATER\b|\bDOMESTIC\b")),
    ("dwv", re.compile(r"\bWASTE\b|\bVENT\b|\bSANITARY\b|\bSOIL\b|\bDWV\b")),
    ("gas", re.compile(r"\bGAS\b")),
    ("storm", re.compile(r"\bSTORM\b|\bROOF\s+DRAIN")),
)


def _snap_to_outline(band: BBox, xy: np.ndarray, reach: float) -> BBox:
    """Move each edge of a callout band (found on a coarse grid) onto the outline's own
    strokes: the length-weighted median position of the parallel strokes within
    ``reach`` of the edge that overlap it, so the boundary is where it is drawn (pipe
    crossing it is split there). An edge with no stroke nearby (the inner edge between
    two bands of an L-shaped outline) stays put."""
    if len(xy) == 0:
        return band
    d = xy[:, 2:] - xy[:, :2]
    length = np.hypot(d[:, 0], d[:, 1])
    vert = (np.abs(d[:, 0]) <= 0.5) & (length > 0)
    horiz = (np.abs(d[:, 1]) <= 0.5) & (length > 0)
    x = (xy[:, 0] + xy[:, 2]) / 2.0
    y = (xy[:, 1] + xy[:, 3]) / 2.0
    lo_x, hi_x = np.minimum(xy[:, 0], xy[:, 2]), np.maximum(xy[:, 0], xy[:, 2])
    lo_y, hi_y = np.minimum(xy[:, 1], xy[:, 3]), np.maximum(xy[:, 1], xy[:, 3])
    x0, y0, x1, y1 = band
    on_y = (hi_y >= y0 + reach) & (lo_y <= y1 - reach)  # beside the band, not its corners
    on_x = (hi_x >= x0 + reach) & (lo_x <= x1 - reach)

    def median(sel: np.ndarray, pos: np.ndarray, edge: float) -> float:
        sel = sel & (np.abs(pos - edge) <= reach)
        if not sel.any():
            return edge
        order = np.argsort(pos[sel])
        p, w = pos[sel][order], length[sel][order]
        return float(p[np.searchsorted(np.cumsum(w), 0.5 * w.sum())])

    out = (median(vert & on_y, x, x0), median(horiz & on_x, y, y0),
           median(vert & on_y, x, x1), median(horiz & on_x, y, y1))
    return out if out[2] - out[0] > 2 * reach and out[3] - out[1] > 2 * reach else band


def _row_bands(mask: np.ndarray, min_rows: float, tol: float = 2.0) -> list[tuple[int, int, int, int]]:
    """Rectangles ``(c0, r0, c1, r1)`` (grid cells, inclusive) covering a row-convex
    region: consecutive rows whose left / right ends agree within ``tol`` cells form one band;
    bands thinner than ``min_rows`` join the band above."""
    rows = np.flatnonzero(mask.any(axis=1))
    if not len(rows):
        return []
    bands: list[list[int]] = []
    for r in rows:
        cols = np.flatnonzero(mask[r])
        c0, c1 = int(cols.min()), int(cols.max())
        if bands and r == bands[-1][3] + 1 and abs(c0 - bands[-1][4]) <= tol and abs(c1 - bands[-1][5]) <= tol:
            b = bands[-1]
            b[0], b[2], b[3] = min(b[0], c0), max(b[2], c1), int(r)
        else:
            bands.append([c0, int(r), c1, int(r), c0, c1])
    out: list[list[int]] = []
    for b in bands:
        if out and (b[3] - b[1] + 1) < min_rows:
            out[-1][0], out[-1][2], out[-1][3] = min(out[-1][0], b[0]), max(out[-1][2], b[2]), b[3]
        else:
            out.append(b)
    if len(out) > 1 and (out[0][3] - out[0][1] + 1) < min_rows:
        first = out.pop(0)
        out[0][0], out[0][2], out[0][1] = min(out[0][0], first[0]), max(out[0][2], first[2]), first[1]
    return [(b[0], b[1], b[2], b[3]) for b in out]


_CALLOUT_TEXT_RE = re.compile(r"\bENLARGED\b|\bSEE\b|\bREFER\b")


def _pen_of(style: str) -> str:
    """The pen of a style key for outline grouping: a scanned sheet's tracer guesses a
    background layer per stroke (``SCAN-WALL``, ``SCAN-ANNO`` ...), so one drawn pen can
    carry several of them; a CAD layer stays part of the pen."""
    pieces = style.endswith("#pieces")
    parts = (style[:-len("#pieces")] if pieces else style).split("|")
    if len(parts) >= 4 and parts[3].startswith("SCAN-"):
        parts[3] = ""
    return "|".join(parts) + ("#pieces" if pieces else "")


def _norm_sheet(number: Optional[str]) -> str:
    return re.sub(r"[\s\-_]+", "", (number or "").upper()).strip(".,;:")


def _box_gap(a: BBox, b: BBox) -> float:
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    return math.hypot(dx, dy)


def _norm_title(title: Optional[str]) -> str:
    return re.sub(r"[^A-Z0-9]+", " ", (title or "").upper()).strip()


def _title_systems(title: Optional[str]) -> frozenset[str]:
    t = (title or "").upper().replace("WATER HEATER", "")
    return frozenset(name for name, rx in _TITLE_SYSTEMS if rx.search(t))


def _view_name(v: View) -> str:
    if v.number and v.title:
        return f"view {v.number} ({v.title})"
    return f"view {v.title}" if v.title else f"view {v.id + 1}"


def _translation_matches(a: Sequence[tuple[str, float, float]], b: Sequence[tuple[str, float, float]],
                         tol: float) -> tuple[int, int, set[str]]:
    """(tokens in the smaller view, tokens of ``a`` found in ``b`` at the same place
    after the best common shift, the texts found), voting the shift over identical texts."""
    n = min(len(a), len(b))
    if n == 0:
        return 0, 0, set()
    by_text: dict[str, list[tuple[float, float]]] = {}
    for t, x, y in b:
        by_text.setdefault(t, []).append((x, y))
    votes: Counter = Counter()
    for t, x, y in a:
        for bx, by in by_text.get(t, ())[:6]:
            votes[(round((bx - x) / tol), round((by - y) / tol))] += 1
    if not votes:
        return n, 0, set()
    (kx, ky), _c = votes.most_common(1)[0]
    dx, dy = kx * tol, ky * tol
    used: set[tuple[str, int]] = set()
    matched = 0
    found: set[str] = set()
    for t, x, y in a:
        for j, (bx, by) in enumerate(by_text.get(t, ())):
            if (t, j) not in used and abs(bx - x - dx) <= 1.5 * tol and abs(by - y - dy) <= 1.5 * tol:
                used.add((t, j))
                matched += 1
                found.add(t)
                break
    return n, matched, found


def detect_views(page: PageData) -> list[View]:
    """Viewports on the sheet, each with its scale (see the module docstring).

    Returns ``[]`` for raster pages and for sheets with neither view titles nor any
    scale information. Never raises.
    """
    try:
        return _ViewDetector(page).run()
    except Exception:  # noqa: BLE001 - the pipeline must survive any PDF
        log.exception("view detection failed on page %s", getattr(page, "index", "?"))
        return []


def primary_scale(views: Sequence[View], page: Optional[PageData] = None) -> ScaleInfo:
    """The sheet's headline scale.

    The scale of the largest plan view that has one; else the most common scale among
    scaled views; else an NTS view's scale; else (no usable views) a labelled scale
    note anywhere on the page; else ``ScaleInfo(source="none")``. Returns a copy.
    """
    try:
        def area(v: View) -> float:
            return _area(tuple(v.bbox))  # type: ignore[arg-type]

        plans = [v for v in views if v.kind == "plan" and v.scale.pts_per_ft]
        if plans:
            return replace(max(plans, key=area).scale)
        scaled = [v for v in views if v.scale.pts_per_ft]
        if scaled:
            counts = Counter(round(float(v.scale.pts_per_ft), 3) for v in scaled)  # type: ignore[arg-type]
            best = max(counts, key=lambda k: (counts[k], sum(area(v) for v in scaled
                                                             if round(float(v.scale.pts_per_ft), 3) == k)))
            pick = max((v for v in scaled if round(float(v.scale.pts_per_ft), 3) == best), key=area)
            return replace(pick.scale)
        nts = [v for v in views if v.scale.nts]
        if nts:
            return replace(max(nts, key=area).scale)
        if page is not None and page.texts:
            found: list[ScaleInfo] = []
            for L in text_lines(page):
                if len(L.text) > 90 or not _SCALE_LABEL_RE.search(normalize_measure_text(L.text)):
                    continue
                info = parse_scale_text(L.text)
                if info is not None:
                    found.append(info)
            for info in sorted(found, key=lambda s: (s.pts_per_ft is None, -s.confidence)):
                if info.pts_per_ft:
                    return _reconcile(info, None, half_size_format(page.width, page.height))
                return info
    except Exception:  # noqa: BLE001
        log.exception("primary scale selection failed")
    return ScaleInfo(source="none")
