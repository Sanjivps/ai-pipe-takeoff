"""Sheet metadata from the title block: sheet number, title, discipline, sheet type.

Pipeline step 2 (see docs/ARCHITECTURE.md). Pure functions over :class:`PageData`.

How it works
------------
1. **Text lines.** Extracted spans are merged into lines (``text_lines``): spans that
   share a baseline and orientation and sit within a word gap of each other. CAD
   exports often split a single string into several spans (font changes, kerning).
2. **Sheet layout.** The sheet border and the title-block strip (a right-hand strip or
   a bottom band) are found from long axis-aligned linework (``sheet_layout``). The
   remaining *drawing area* is what ``scale_views`` partitions into viewports. A
   boxed title block in the bottom-right corner (Revit style) is recognised once
   the sheet number is known.
3. **Sheet number.** Every token matching the discipline-prefix pattern (``P1.0A``,
   ``P-101``, ``M2.01``, ``MEP2.0``, ``FP-1``, ``T24`` ...) is a candidate. Candidates
   are scored by font size relative to the page's typical text, closeness to the
   bottom-right corner, membership in the title block, standing alone on their line
   and proximity to a ``SHEET NO.`` label; the best one wins.
4. **Title.** The block of large text next to the number (or under a ``SHEET TITLE``
   label) that reads like a drawing title (``PLUMBING PLAN``, ``MECHANICAL ENLARGED
   PLAN`` ...). Multi-line titles are grown from the best line while neighbouring
   lines have a similar font, overlap horizontally and are not separated by a
   title-block rule.
5. **Discipline** comes from the number prefix, refined by title keywords;
   **sheet type** from title keywords. ``analyze`` is true for plumbing / mechanical
   / MEP plans, enlarged plans and risers (and for untyped sheets of those
   disciplines - when in doubt we analyze, the estimator can exclude a sheet).

Raster pages (scans, flattened exports) carry no text: they get an empty
zero-confidence result and ``analyze=False``; the optional LLM step fills them in.
The public entry point never raises - junk input degrades to a low-confidence result.
"""
from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from typing import Callable, Literal, Optional, Sequence

import numpy as np
from scipy.spatial import cKDTree

from .types import BBox, Discipline, PageData, SheetMeta, SheetType

log = logging.getLogger(__name__)

__all__ = [
    "TextLine",
    "SheetLayout",
    "TitleBlockInfo",
    "analyze_sheet_meta",
    "analyze_title_block",
    "classify_title",
    "discipline_from_title",
    "match_sheet_number",
    "page_segments",
    "sheet_layout",
    "text_lines",
]


# =============================================================================
# Geometry helpers
# =============================================================================

def _bbox_union(boxes: Sequence[BBox]) -> BBox:
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def _contains(box: BBox, x: float, y: float, pad: float = 0.0) -> bool:
    return box[0] - pad <= x <= box[2] + pad and box[1] - pad <= y <= box[3] + pad


def _bbox_gap(a: BBox, b: BBox) -> float:
    """Euclidean gap between two boxes (0 when they touch or overlap)."""
    dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
    return math.hypot(dx, dy)


def _overlap_1d(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def page_segments(page: PageData) -> tuple[np.ndarray, np.ndarray]:
    """All page segments as an ``(n, 4)`` float array ``x1, y1, x2, y2`` plus an
    ``(n,)`` bool array of ``curve`` flags. Rows with non-finite coordinates are
    dropped."""
    segs = page.segments
    if not segs:
        return np.zeros((0, 4)), np.zeros(0, dtype=bool)
    xy = np.array([(s.x1, s.y1, s.x2, s.y2) for s in segs], dtype=float)
    curve = np.array([bool(s.curve) for s in segs], dtype=bool)
    ok = np.isfinite(xy).all(axis=1)
    return xy[ok], curve[ok]


# =============================================================================
# Text lines
# =============================================================================

@dataclass
class TextLine:
    """Spans on one baseline merged into a line of text (display space)."""

    text: str
    bbox: BBox
    size: float  # font size in pt (max over the spans)
    angle: float  # snapped to 0 / 90 / -90 / 180 when within 2 degrees
    span_ids: list[int] = field(default_factory=list)

    @property
    def cx(self) -> float:
        return (self.bbox[0] + self.bbox[2]) / 2.0

    @property
    def cy(self) -> float:
        return (self.bbox[1] + self.bbox[3]) / 2.0

    @property
    def width(self) -> float:
        return self.bbox[2] - self.bbox[0]

    @property
    def height(self) -> float:
        return self.bbox[3] - self.bbox[1]

    @property
    def horizontal(self) -> bool:
        return abs(self.angle) < 1.0


def _snap_angle(a: float) -> float:
    if a is None or not math.isfinite(a):
        return 0.0
    a = ((a + 180.0) % 360.0) - 180.0  # [-180, 180)
    for t in (-180.0, -90.0, 0.0, 90.0, 180.0):
        if abs(a - t) <= 2.0:
            return 180.0 if t in (-180.0, 180.0) else t
    return round(a, 1)


def text_lines(page: PageData) -> list[TextLine]:
    """Merge the page's text spans into lines.

    Two spans join when they have the same orientation and a similar font size,
    sit on the same baseline (perpendicular offset < 0.4 x size) and the second one
    starts within ``[-0.3, 0.9] x size`` of where the first ends - a word gap, not a
    table column. Neighbours are found with a KD-tree, so this is O(n log n).
    Lines are returned in reading order (top-to-bottom, left-to-right).
    """
    spans = []
    for t in page.texts:
        try:
            txt = (t.text or "").strip()
            x0, y0, x1, y1 = (float(v) for v in t.bbox)
        except (TypeError, ValueError):
            continue
        if not txt or not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
            continue
        spans.append((t, txt, (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))))
    if not spans:
        return []

    n = len(spans)
    bb = np.array([s[2] for s in spans], dtype=float)
    ang = np.array([_snap_angle(s[0].angle) for s in spans], dtype=float)
    th = np.radians(ang)
    ux, uy = np.cos(th), -np.sin(th)  # reading direction on screen (y down)
    bw, bh = bb[:, 2] - bb[:, 0], bb[:, 3] - bb[:, 1]
    along_x = np.abs(ux) >= np.abs(uy)
    ext = np.where(along_x, bw, bh)  # extent along the reading direction
    thick = np.where(along_x, bh, bw)
    raw_size = np.array([float(s[0].size or 0.0) for s in spans], dtype=float)
    size = np.where(np.isfinite(raw_size) & (raw_size > 0), raw_size, thick)
    size = np.maximum(size, 0.5)
    cx, cy = (bb[:, 0] + bb[:, 2]) / 2.0, (bb[:, 1] + bb[:, 3]) / 2.0
    sx, sy = cx - ux * ext / 2.0, cy - uy * ext / 2.0
    ex, ey = cx + ux * ext / 2.0, cy + uy * ext / 2.0

    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    if n > 1:
        tree = cKDTree(np.column_stack([sx, sy]))
        hits = tree.query_ball_point(np.column_stack([ex, ey]), r=1.0 * size)
        for i, js in enumerate(hits):
            for j in js:
                if j == i or abs(ang[i] - ang[j]) > 1.0:
                    continue
                ratio = size[i] / size[j]
                if ratio > 1.5 or ratio < 0.67:
                    continue
                if (ratio > 1.3 or ratio < 0.77) and min(len(spans[i][1]), len(spans[j][1])) <= 2:
                    continue  # a view-bubble number ("2") beside its smaller title text
                s = max(size[i], size[j])
                dxc, dyc = cx[j] - cx[i], cy[j] - cy[i]
                along = dxc * ux[i] + dyc * uy[i]
                perp = dxc * uy[i] - dyc * ux[i]
                if along <= 0 or abs(perp) > 0.4 * s:
                    continue
                gap = (sx[j] - ex[i]) * ux[i] + (sy[j] - ey[i]) * uy[i]
                if -0.3 * s <= gap <= 0.9 * s:
                    ri, rj = find(i), find(j)
                    if ri != rj:
                        parent[rj] = ri

    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)

    lines: list[TextLine] = []
    for members in groups.values():
        k0 = members[0]
        members.sort(key=lambda k: cx[k] * ux[k0] + cy[k] * uy[k0])
        parts: list[str] = []
        prev = None
        for k in members:
            if prev is not None:
                gap = (sx[k] - ex[prev]) * ux[k0] + (sy[k] - ey[prev]) * uy[k0]
                if gap > 0.12 * max(size[k], size[prev]):
                    parts.append(" ")
            parts.append(spans[k][1])
            prev = k
        text = re.sub(r"\s+", " ", "".join(parts)).strip()
        lines.append(
            TextLine(
                text=text,
                bbox=_bbox_union([spans[k][2] for k in members]),
                size=float(max(size[k] for k in members)),
                angle=float(ang[k0]),
                span_ids=[int(spans[k][0].id) for k in members],
            )
        )
    lines.sort(key=lambda L: (round(L.bbox[1], 1), L.bbox[0]))
    return lines


def _median_size(lines: Sequence[TextLine]) -> float:
    if not lines:
        return 1.0
    return max(float(np.median([L.size for L in lines])), 0.5)


# =============================================================================
# Sheet layout (border, title block, drawing area)
# =============================================================================

@dataclass
class SheetLayout:
    """Where things are on the sheet, in display space."""

    frame: BBox  # outer sheet border (the page rect when none is drawn)
    drawing_area: BBox  # frame minus the title block (the frame for a corner box)
    title_block: Optional[BBox] = None
    # "right" strip, "bottom" band, or a "corner" box (Revit-style; found from the number)
    title_block_side: Optional[Literal["right", "bottom", "corner"]] = None


def _axis_runs(
    xy: np.ndarray,
    horizontal: bool,
    min_run: float,
    min_piece: float = 6.0,
    coord_tol: float = 0.75,
    join_gap: float = 3.0,
) -> list[tuple[float, float, float]]:
    """Long straight axis-aligned runs, as ``(coord, start, end)``.

    Collinear pieces (same y for horizontals / same x for verticals, within
    ``coord_tol``) are merged when the gap between them is at most ``join_gap``.
    Only runs at least ``min_run`` long are returned. Vectorized grouping; Python
    loops only over the few coordinate groups long enough to matter.
    """
    if len(xy) == 0:
        return []
    x1, y1, x2, y2 = xy.T
    if horizontal:
        m = np.abs(y2 - y1) <= coord_tol
        c, a, b = (y1 + y2) / 2.0, np.minimum(x1, x2), np.maximum(x1, x2)
    else:
        m = np.abs(x2 - x1) <= coord_tol
        c, a, b = (x1 + x2) / 2.0, np.minimum(y1, y2), np.maximum(y1, y2)
    m &= (b - a) >= min_piece
    if not m.any():
        return []
    c, a, b = c[m], a[m], b[m]
    order = np.argsort(c, kind="stable")
    c, a, b = c[order], a[order], b[order]
    starts = np.r_[0, np.flatnonzero(np.diff(c) > coord_tol) + 1]
    ends = np.r_[starts[1:], len(c)]
    totals = np.add.reduceat(b - a, starts)
    runs: list[tuple[float, float, float]] = []
    for k in np.flatnonzero(totals >= min_run):
        s, e = starts[k], ends[k]
        cc, aa, bb_ = c[s:e], a[s:e], b[s:e]
        o = np.argsort(aa)
        cur_a, cur_b = float(aa[o[0]]), float(bb_[o[0]])
        coord = float(np.median(cc))
        for idx in o[1:]:
            if aa[idx] <= cur_b + join_gap:
                cur_b = max(cur_b, float(bb_[idx]))
            else:
                if cur_b - cur_a >= min_run:
                    runs.append((coord, cur_a, cur_b))
                cur_a, cur_b = float(aa[idx]), float(bb_[idx])
        if cur_b - cur_a >= min_run:
            runs.append((coord, cur_a, cur_b))
    return runs


def sheet_layout(page: PageData, xy: Optional[np.ndarray] = None) -> SheetLayout:
    """Locate the sheet border and the title-block strip from long rules.

    * Border: the outermost long (>= 60 % of the page) horizontal / vertical rules
      near each page edge.
    * Right title strip: the leftmost vertical rule in the right part of the sheet
      that runs (nearly) border to border.
    * Bottom title band (only looked for when there is no right strip): the lowest
      horizontal rule in the bottom part that runs border to border.

    Falls back to the full page when nothing is drawn (raster pages, bare tests).
    """
    W, H = float(page.width), float(page.height)
    page_box: BBox = (0.0, 0.0, W, H)
    if xy is None:
        xy, _ = page_segments(page)
    if len(xy) == 0 or W <= 0 or H <= 0:
        return SheetLayout(frame=page_box, drawing_area=page_box)

    hr = _axis_runs(xy, True, min_run=0.5 * W)
    vr = _axis_runs(xy, False, min_run=0.5 * H)

    top = min((y for y, a, b in hr if y < 0.12 * H and b - a >= 0.6 * W), default=0.0)
    bottom = max((y for y, a, b in hr if y > 0.88 * H and b - a >= 0.6 * W), default=H)
    left = min((x for x, a, b in vr if x < 0.12 * W and b - a >= 0.6 * H), default=0.0)
    right = max((x for x, a, b in vr if x > 0.88 * W and b - a >= 0.6 * H), default=W)
    frame: BBox = (left, top, right, bottom)
    fw, fh = right - left, bottom - top

    # Right-hand title strip.
    seps = [
        x
        for x, a, b in vr
        if 0.55 * W <= x <= right - 0.04 * W
        and b - a >= 0.85 * fh
        and a <= top + 0.04 * H
        and b >= bottom - 0.04 * H
    ]
    if seps:
        sx = min(seps)
        return SheetLayout(
            frame=frame,
            drawing_area=(left, top, sx, bottom),
            title_block=(sx, top, right, bottom),
            title_block_side="right",
        )

    # Bottom title band.
    seps = [
        y
        for y, a, b in hr
        if 0.65 * H <= y <= bottom - 0.035 * H
        and b - a >= 0.85 * fw
        and a <= left + 0.04 * W
        and b >= right - 0.04 * W
    ]
    if seps:
        sy = max(seps)
        return SheetLayout(
            frame=frame,
            drawing_area=(left, top, right, sy),
            title_block=(left, sy, right, bottom),
            title_block_side="bottom",
        )
    return SheetLayout(frame=frame, drawing_area=frame)


# =============================================================================
# Vocabulary
# =============================================================================

# Sheet-number prefixes -> discipline. Longest first in the regex.
_PREFIX_DISCIPLINE: dict[str, Discipline] = {
    "P": "plumbing", "PL": "plumbing", "PD": "plumbing",
    "M": "mechanical", "MD": "mechanical", "MH": "mechanical", "H": "mechanical", "HV": "mechanical",
    "MP": "mep", "MEP": "mep", "ME": "mep", "PM": "mep",
    "A": "architectural", "AD": "architectural", "AE": "architectural", "ID": "architectural", "I": "architectural",
    "E": "electrical", "EL": "electrical", "EP": "electrical", "ED": "electrical",
    "FP": "fire", "F": "fire", "FA": "fire", "FS": "fire",
    "C": "civil", "CS": "civil", "CG": "civil", "CU": "civil",
    "S": "structural", "SD": "structural",
    "G": "other", "GI": "other", "GN": "other", "T": "other", "TS": "other",
    "L": "other", "LS": "other", "Q": "other", "R": "other", "X": "other", "D": "other",
}
# Prefixes that are common enough on real sets to score at full weight.
_COMMON_PREFIXES = {"P", "PL", "M", "MP", "MEP", "ME", "A", "E", "FP", "F", "C", "S", "G", "T", "PD", "MD", "AD", "ED"}

_SHEET_NO_RE = re.compile(
    r"^(?P<prefix>" + "|".join(sorted(_PREFIX_DISCIPLINE, key=len, reverse=True)) + r")"
    r"(?P<sep>[-.]?)"
    r"(?P<num>\d{1,3}(?:\.\d{1,3}){0,2})"
    r"(?P<suffix>(?:[-.]?[A-Z]{1,2})?)$"
)

_NUMBER_LABEL_RE = re.compile(
    r"\b(?:SHEET|SHT|DWG|DRAWING)\.?\s*(?:NO|NUMBER|NUM|#)\b\.?|^SHEET\s*[:#]?$|\bSHEET\s*:"
)
# "SHEET TITLE:", "DRAWING TITLE", "DWG. NAME", or a bare "TITLE:" (colon required so
# that "TITLE 24 COMPLIANCE" is not mistaken for a label).
_TITLE_LABEL_RE = re.compile(
    r"^(?:(?:SHEET|DRAWING|DWG\.?)\s*(?:TITLE|NAME)\s*[:.]?|TITLE\s*:)\s*(?P<rest>.*)$"
)
# Lines that are title-block field labels rather than content.
_FIELD_LABEL_RE = re.compile(
    r"^(?:SHEET|SHT|DRAWING|DWG\.?)\s*(?:TITLE|NAME|NO\.?|NUMBER|#)?\s*[:.#]?$"
    r"|^(?:TITLE|PROJECT(?:\s*(?:NO\.?|NUMBER|NAME|TITLE))?|JOB(?:\s*(?:NO\.?|NUMBER))?|DATE|DRAWN(?:\s*BY)?"
    r"|CHECKED(?:\s*BY)?|DESIGNED(?:\s*BY)?|APPROVED(?:\s*BY)?|SCALE|REVISIONS?|ISSUED?(?:\s*(?:DATE|FOR))?"
    r"|CLIENT|OWNER|CONSULTANTS?|SEAL|STAMP|OF|KEY\s*PLAN|NORTH)\s*[:.#]?$"
)

# Words that make a line read like a drawing title.
_TITLE_WORDS = frozenset(
    """PLAN PLANS PLUMBING MECHANICAL HVAC PIPING SCHEDULE SCHEDULES DETAIL DETAILS RISER RISERS
    DIAGRAM DIAGRAMS ISOMETRIC ISOMETRICS ISO LEGEND LEGENDS SYMBOLS ABBREVIATIONS NOTES SPECIFICATION
    SPECIFICATIONS SPECS COVER INDEX ENLARGED PARTIAL FLOOR ROOF LEVEL SITE BASEMENT GROUND FIRST SECOND
    THIRD FOURTH MEZZANINE UNDERGROUND UNDERSLAB UNDERFLOOR DEMOLITION DEMO SECTION SECTIONS ELEVATION
    ELEVATIONS COMPLIANCE WASTE VENT WATER GAS STORM SANITARY DOMESTIC FIRE PROTECTION SPRINKLER ELECTRICAL
    LIGHTING POWER ARCHITECTURAL STRUCTURAL FOUNDATION FRAMING CIVIL GRADING CALCULATIONS CALCS GENERAL
    CEILING REFLECTED CONTROLS EQUIPMENT DUCTWORK TOILET RESTROOM KITCHEN SCHEMATIC SCHEMATICS UTILITY
    MEP TITLE""".split()
)
# Phrases typical of boilerplate / stamps / revision blocks - never a sheet title.
_NOISE_RE = re.compile(
    r"\b(?:SHALL|CONTRACTOR|CONTRACTORS|VERIFY|RESPONSIBILIT\w*|STAMPED|CONSTRUCTION\s+SET|ADDENDUM|SUBMITTAL"
    r"|RESUBMITTAL|REVISION|PERMIT\s+SET|BID\s+SET|COPYRIGHT|ALL\s+RIGHTS|INC\.?|LLC|ENGINEERS?|ENGINEERING"
    r"|ARCHITECTS?|SUITE|TEL|FAX|WWW|HTTP|EMAIL|LICENSE|EXPIRES|PROFESSIONAL|NOT\s+FOR\s+CONSTRUCTION)\b"
)
_DATE_RE = re.compile(r"\b\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b")

_DISCIPLINE_PATTERNS: list[tuple[Discipline, re.Pattern[str]]] = [
    ("plumbing", re.compile(r"\bPLUMBING\b|\bSANITARY\b|\bDOMESTIC\s+WATER\b|\bWASTE\s*(?:AND|&)\s*VENT\b|\bSTORM\s+DRAIN")),
    ("mechanical", re.compile(r"\bMECHANICAL\b|\bHVAC\b|\bDUCTWORK\b|\bHYDRONIC\b")),
    ("fire", re.compile(r"\bFIRE\s*(?:PROTECTION|SPRINKLER|SUPPRESSION|ALARM)\b|\bSPRINKLERS?\b")),
    ("electrical", re.compile(r"\bELECTRICAL\b|\bLIGHTING\b|\bPOWER\s+PLAN\b|\bONE[- ]LINE\b|\bSINGLE[- ]LINE\b")),
    ("architectural", re.compile(r"\bARCHITECTURAL\b|\bREFLECTED\s+CEILING\b|\bFINISH\s+PLAN\b|\bDOOR\s+SCHEDULE\b")),
    ("structural", re.compile(r"\bSTRUCTURAL\b|\bFOUNDATION\b|\bFRAMING\b")),
    ("civil", re.compile(r"\bCIVIL\b|\bGRADING\b|\bSITE\s+UTILIT")),
]
_MEP_RE = re.compile(r"\bM\.?E\.?P\.?\b")

_ANALYZE_DISCIPLINES = {"plumbing", "mechanical", "mep"}
_ANALYZE_TYPES = {"plan", "enlarged_plan", "riser"}


def discipline_from_title(title: Optional[str]) -> Optional[Discipline]:
    """Discipline implied by title keywords (``None`` when the title says nothing)."""
    if not title:
        return None
    t = title.upper()
    hits = [d for d, rx in _DISCIPLINE_PATTERNS if rx.search(t)]
    if _MEP_RE.search(t) or ("plumbing" in hits and "mechanical" in hits):
        return "mep"
    return hits[0] if hits else None


def classify_title(title: Optional[str]) -> Optional[SheetType]:
    """Sheet type from title keywords, ``None`` when no rule applies.

    Precedence: cover > compliance/specs > legend > plans (enlarged/partial before
    plain) > risers (only when the title is *only* risers) > details / schedules
    (whichever is named first) > notes/calculations (specs).
    """
    if not title:
        return None
    t = " " + re.sub(r"\s+", " ", title.upper()) + " "
    if re.search(r"\bCOVER\b|\bTITLE\s+SHEET\b|\b(?:SHEET|DRAWING)\s+(?:INDEX|LIST)\b|\bINDEX\s+OF\s+DRAWINGS\b"
                 r"|\bINDEX\b", t):
        return "cover"
    if re.search(r"\bTITLE\s*-?\s*24\b|\bT-?24\b|\bCOMPLIANCE\b|\bENERGY\b|\bCALGREEN\b|\bGREEN\s+BUILDING\b", t):
        return "specs"
    if re.search(r"\bSPECIFICATIONS?\b|\bSPECS\b", t):
        return "specs"
    if re.search(r"\bLEGENDS?\b|\bSYMBOLS?\b|\bABBREVIATIONS?\b", t):
        return "legend"
    if re.search(r"\bPLANS?\b", t):
        if re.search(r"\bENLARGED\b|\bPARTIAL\b|\bBLOW[- ]?UPS?\b", t):
            return "enlarged_plan"
        return "plan"
    riser = re.search(r"\bRISERS?\b|\bISOMETRICS?\b|\bISO\b|\bSCHEMATICS?\b|\bDIAGRAMS?\b", t) and not re.search(
        r"\b(?:ONE|SINGLE)[- ]LINE\b|\bCONTROLS?\b", t
    )
    m_detail = re.search(r"\bDETAILS?\b|\bSECTIONS?\b|\bELEVATIONS?\b", t)
    m_sched = re.search(r"\bSCHEDULES?\b", t)
    if riser and not m_detail and not m_sched:
        return "riser"
    if m_detail or m_sched:
        if m_detail and m_sched:
            return "detail" if m_detail.start() < m_sched.start() else "schedule"
        return "detail" if m_detail else "schedule"
    if re.search(r"\bNOTES\b|\bCALCULATIONS?\b|\bCALCS\b|\bSEQUENCES?\s+OF\s+OPERATIONS?\b", t):
        return "specs"
    if re.search(r"\b(?:ONE|SINGLE)[- ]LINE\b|\bCONTROLS?\b", t):
        return "detail"
    return None


def match_sheet_number(token: str) -> Optional[re.Match[str]]:
    """Match a single token against the sheet-number pattern (upper-cased)."""
    tok = token.strip().upper().strip("()[]{},;:'\"")
    tok = tok.rstrip(".")
    if not tok or len(tok) > 12:
        return None
    return _SHEET_NO_RE.match(tok)


def _tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[\s:]+", text.upper()) if t]


def _title_words(text: str) -> set[str]:
    return {w for w in re.findall(r"[A-Z]+", text.upper()) if w in _TITLE_WORDS}


def _is_field_label(text: str) -> bool:
    return bool(_FIELD_LABEL_RE.match(text.strip().upper()))


# =============================================================================
# Title-block analysis
# =============================================================================

@dataclass
class _NumberHit:
    number: str
    prefix: str
    line: TextLine
    score: float
    confidence: float


@dataclass
class TitleBlockInfo:
    """Full result of the title-block analysis (``SheetMeta`` plus where it was read)."""

    meta: SheetMeta
    layout: SheetLayout
    number_bbox: Optional[BBox] = None
    title_bboxes: list[BBox] = field(default_factory=list)
    median_text_size: float = 0.0


def _near_label(L: TextLine, labels: Sequence[TextLine]) -> bool:
    """Is ``L`` just below or just right of one of the ``labels``?

    "Below" tolerates a horizontal offset: field labels sit at the left of a
    title-block cell while the value is usually centred in it."""
    for lab in labels:
        if lab is L:
            continue
        s = max(L.size, lab.size)
        below = -0.5 * s <= L.bbox[1] - lab.bbox[3] <= 4.0 * s and (
            _overlap_1d(L.bbox[0] - 3 * s, L.bbox[2] + 3 * s, lab.bbox[0], lab.bbox[2]) > 0
            or lab.bbox[0] - 3 * s <= L.bbox[0] <= lab.bbox[2] + 25 * lab.size
        )
        right = abs(L.cy - lab.cy) <= max(L.height, lab.height) and 0 <= L.bbox[0] - lab.bbox[2] <= 15 * lab.size
        if below or right:
            return True
    return False


def _corner_title_block(xy: np.ndarray, layout: SheetLayout, nb: BBox) -> Optional[BBox]:
    """A boxed title block in the sheet's bottom-right corner (no full-height strip
    or full-width band): the outermost rule left of the sheet number that runs down
    to the border and whose top is closed by a rule running to the right border."""
    fx0, fy0, fx1, fy1 = layout.frame
    fw, fh = fx1 - fx0, fy1 - fy0
    if fw <= 0 or fh <= 0 or len(xy) == 0:
        return None
    cy = (nb[1] + nb[3]) / 2.0
    vr = _axis_runs(xy, False, min_run=0.05 * fh)
    hr = _axis_runs(xy, True, min_run=0.05 * fw)
    best: Optional[BBox] = None
    for x, a, b in vr:
        if not (fx0 + 0.5 * fw <= x < nb[0] - 1.0 and a <= cy <= b and b >= fy1 - 0.02 * fh):
            continue
        if fy1 - a > 0.6 * fh:
            continue
        closed = any(abs(y - a) <= 3.0 and ha <= x + 3.0 and hb >= fx1 - 0.02 * fw for y, ha, hb in hr)
        if closed and (best is None or x < best[0]):
            best = (x, a, fx1, fy1)
    return best


def _find_sheet_number(
    lines: Sequence[TextLine], layout: SheetLayout, W: float, H: float, med: float
) -> Optional[_NumberHit]:
    number_labels = [L for L in lines if _NUMBER_LABEL_RE.search(L.text.upper())]
    scored: list[_NumberHit] = []
    for L in lines:
        if len(L.text) > 40:
            continue
        toks = _tokens(L.text)
        cands: list[tuple[str, bool]] = [(t, False) for t in toks]
        # "P 101" written with a space.
        if len(toks) == 2 and toks[0] in _PREFIX_DISCIPLINE and toks[1][:1].isdigit():
            cands.append((toks[0] + toks[1], True))
        same_line_label = bool(_NUMBER_LABEL_RE.search(L.text.upper()))
        for tok, joined in cands:
            m = match_sheet_number(tok)
            if not m:
                continue
            number = m.group(0)
            prefix = m.group("prefix")
            rel = L.size / med
            size_score = min(max(rel, 0.25), 8.0)
            u, v = L.cx / max(W, 1e-6), L.cy / max(H, 1e-6)
            pos = math.exp(-math.hypot(1.0 - u, 1.0 - v) / 0.3)
            if layout.title_block is not None:
                in_tb = _contains(layout.title_block, L.cx, L.cy)
                tb = 1.6 if in_tb else 0.5
            else:
                in_tb, tb = False, 1.0
            alone = len(toks) == 1 or joined
            near_label = same_line_label or _near_label(L, number_labels)
            standing = 1.3 if alone else (1.15 if same_line_label else 0.55)
            label_w = 1.8 if same_line_label else (1.6 if near_label else 1.0)
            known = 1.0 if prefix in _COMMON_PREFIXES else 0.8
            num = m.group("num")
            fmt = 1.1 if ("." in num or m.group("sep") or len(num) >= 3 or m.group("suffix")) else 0.85
            score = size_score * pos * tb * standing * label_w * known * fmt
            conf = (
                0.35
                + (0.15 if near_label else 0.0)
                + (0.15 if in_tb else 0.0)
                + 0.15 * min(1.0, max(0.0, (rel - 1.0) / 2.0))
                + (0.05 if alone else 0.0)
            )
            scored.append(_NumberHit(number=number, prefix=prefix, line=L, score=score, confidence=conf))
    if not scored:
        return None
    scored.sort(key=lambda h: h.score, reverse=True)
    best = scored[0]
    runner = next((h for h in scored[1:] if h.number != best.number), None)
    margin = 1.0 if runner is None else max(0.0, 1.0 - runner.score / max(best.score, 1e-9))
    best.confidence = min(1.0, best.confidence + 0.2 * margin)
    return best


def _separated_by_rule(a: BBox, b: BBox, hsegs: np.ndarray) -> bool:
    """True if a horizontal rule runs between vertically stacked boxes ``a`` and ``b``."""
    if len(hsegs) == 0:
        return False
    top, bot = (a, b) if a[1] <= b[1] else (b, a)
    y0, y1 = top[3] - 0.5, bot[1] + 0.5
    if y1 <= y0:
        return False
    x0, x1 = max(top[0], bot[0]), min(top[2], bot[2])
    if x1 <= x0:
        x0, x1 = min(top[2], bot[2]), max(top[0], bot[0])
    hy, ha, hb = hsegs[:, 0], hsegs[:, 1], hsegs[:, 2]
    m = (hy > y0) & (hy < y1)
    if not m.any():
        return False
    cover = np.minimum(hb[m], x1) - np.maximum(ha[m], x0)
    return bool((cover >= 0.5 * max(x1 - x0, 1.0)).any())


def _find_title(
    lines: Sequence[TextLine],
    number: Optional[_NumberHit],
    layout: SheetLayout,
    W: float,
    H: float,
    med: float,
    hsegs: np.ndarray,
) -> tuple[Optional[str], list[TextLine], float]:
    """Return (title, lines used, confidence)."""
    # Candidate region.
    if layout.title_block is not None:
        tb = layout.title_block
        region = [L for L in lines if _contains(tb, L.cx, L.cy, pad=1.0)]
    elif number is not None:
        R = max(0.3 * min(W, H), 12.0 * number.line.size)
        nb = number.line.bbox
        region = [L for L in lines if _bbox_gap(L.bbox, nb) <= R]
    else:
        region = [L for L in lines if L.cx >= 0.6 * W and L.cy >= 0.55 * H]
    if not region:
        return None, [], 0.0

    num_line = number.line if number is not None else None
    title_labels = [L for L in region if _TITLE_LABEL_RE.match(L.text.upper())]

    def excluded(L: TextLine) -> bool:
        up = L.text.upper()
        if L is num_line or len(L.text) > 70:
            return True
        if _is_field_label(up) or _NUMBER_LABEL_RE.search(up):
            return True
        if _DATE_RE.search(up) or not re.search(r"[A-Z]{2}", up):
            return True
        toks = _tokens(up)
        if toks and all(match_sheet_number(t) for t in toks):
            return True
        return False

    # Title written on the label's own line: "SHEET TITLE: PLUMBING PLAN".
    for lab in title_labels:
        m = _TITLE_LABEL_RE.match(lab.text.upper())
        rest = (m.group("rest") if m else "").strip(" :.-")
        if rest and re.search(r"[A-Z]{2}", rest) and not _is_field_label(rest):
            block = _grow_title_block(lab, region, excluded, hsegs, num_line)
            extra = [L.text for L in block if L is not lab]
            return _clean_title(" ".join([rest] + extra)), block, 0.9

    num_box = num_line.bbox if num_line is not None else (W, H, W, H)
    num_size = num_line.size if num_line is not None else med
    best: Optional[TextLine] = None
    best_score = 0.0
    for L in region:
        if excluded(L) or _NOISE_RE.search(L.text.upper()):
            continue  # firm names, stamps, issue / revision boilerplate
        words = _title_words(L.text)
        under_label = bool(title_labels) and _near_label(L, title_labels)
        if not words and not under_label:
            continue
        kw = min(1 + len(words), 4)
        d = _bbox_gap(L.bbox, num_box)
        prox = math.exp(-d / (10.0 * max(num_size, med)))
        size_f = min(max(L.size / med, 0.5), 4.0) ** 0.5
        side = 1.0 if (L.cy <= num_box[1] or L.bbox[2] <= num_box[0] + 1.0) else 0.6
        lab_w = 2.0 if under_label else 1.0
        score = kw * prox * size_f * side * lab_w
        if score > best_score:
            best, best_score = L, score
    conf = 0.75
    if best is None:
        # No keyword line: take the nearest large line above / left of the number.
        if num_line is None:
            return None, [], 0.0
        pool = [
            L for L in region
            if not excluded(L) and L.size >= 1.2 * med and not _NOISE_RE.search(L.text.upper())
            and (L.cy <= num_box[1] or L.bbox[2] <= num_box[0])
        ]
        if not pool:
            return None, [], 0.0
        best = min(pool, key=lambda L: _bbox_gap(L.bbox, num_box))
        conf = 0.4
    block = _grow_title_block(best, region, excluded, hsegs, num_line)
    if title_labels and any(_near_label(L, title_labels) for L in block):
        conf = max(conf, 0.9)
    return _clean_title(" ".join(L.text for L in block)), block, conf


def _grow_title_block(
    seed: TextLine,
    region: Sequence[TextLine],
    excluded: Callable[[TextLine], bool],
    hsegs: np.ndarray,
    num_line: Optional[TextLine],
) -> list[TextLine]:
    """Grow a multi-line title from ``seed`` (horizontal text only)."""
    block = [seed]
    if not seed.horizontal:
        return block
    ref = seed.size
    changed = True
    while changed and len(block) < 5:
        changed = False
        bb = _bbox_union([L.bbox for L in block])
        for L in region:
            if L in block or L is num_line or not L.horizontal or excluded(L):
                continue
            if not (0.7 <= L.size / ref <= 1.43):
                continue
            s = max(L.size, ref)
            gap = max(L.bbox[1] - bb[3], bb[1] - L.bbox[3])
            if gap < -0.3 * s or gap > TITLE_STACK_GAP * s:
                continue
            if gap > 1.0 * s and not _stacked(L, block):
                continue
            ov = _overlap_1d(L.bbox[0], L.bbox[2], bb[0], bb[2])
            if ov < 0.2 * min(L.width, bb[2] - bb[0]):
                continue
            if _NOISE_RE.search(L.text.upper()):
                continue
            nearest = min(block, key=lambda B: abs(B.cy - L.cy))
            if _separated_by_rule(nearest.bbox, L.bbox, hsegs):
                continue
            block.append(L)
            changed = True
            break
    block.sort(key=lambda L: (L.bbox[1], L.bbox[0]))
    return block


#: Title lines further apart than one text size still join when they are lettered alike and
#: stand in one aligned stack: double-spaced title lines, or a font with small capitals for
#: its size (lettering read from strokes is sized by its drawn cap height, so such lines
#: stand up to ~1.5 sizes apart where a text layer's boxes, ascent to descent, touch).
TITLE_STACK_GAP = 1.6
TITLE_STACK_SIZE = 1.15
TITLE_STACK_ALIGN = 1.0


def _stacked(L: TextLine, block: Sequence[TextLine]) -> bool:
    """``L`` is lettered like a line of ``block`` and aligned with it: centered on it, or
    starting or ending at the same place (within :data:`TITLE_STACK_ALIGN` sizes)."""
    for B in block:
        if max(L.size, B.size) > TITLE_STACK_SIZE * min(L.size, B.size):
            continue
        tol = TITLE_STACK_ALIGN * max(L.size, B.size)
        if (abs(L.cx - B.cx) <= tol or abs(L.bbox[0] - B.bbox[0]) <= tol
                or abs(L.bbox[2] - B.bbox[2]) <= tol):
            return True
    return False


def _clean_title(text: str) -> Optional[str]:
    t = re.sub(r"\s+", " ", text).strip(" :-.,")
    t = re.sub(r"^(?:SHEET|DRAWING|DWG\.?)\s*TITLE\s*[:.]?\s*", "", t, flags=re.I)
    return t or None


def _horizontal_rules(xy: np.ndarray) -> np.ndarray:
    """Horizontal segments as ``(y, x_min, x_max)`` rows."""
    if len(xy) == 0:
        return np.zeros((0, 3))
    x1, y1, x2, y2 = xy.T
    m = (np.abs(y2 - y1) <= 0.5) & (np.abs(x2 - x1) >= 4.0)
    return np.column_stack([(y1[m] + y2[m]) / 2.0, np.minimum(x1[m], x2[m]), np.maximum(x1[m], x2[m])])


def _resolve_discipline(prefix: Optional[str], title: Optional[str]) -> tuple[Discipline, bool]:
    """Return (discipline, prefix-and-title-agree)."""
    by_prefix = _PREFIX_DISCIPLINE.get(prefix) if prefix else None
    by_title = discipline_from_title(title)
    if by_prefix is None or by_prefix == "other":
        return (by_title or by_prefix or "unknown"), False
    if by_prefix in _ANALYZE_DISCIPLINES and by_title in _ANALYZE_DISCIPLINES:
        return by_title, by_title == by_prefix
    return by_prefix, by_title == by_prefix


def _decide_analyze(discipline: str, sheet_type: str, page: PageData) -> bool:
    if discipline in _ANALYZE_DISCIPLINES:
        return sheet_type in _ANALYZE_TYPES or sheet_type == "other"
    if discipline == "unknown":
        if sheet_type in _ANALYZE_TYPES:
            return True
        return sheet_type == "other" and bool(page.has_vector)
    return False


def analyze_title_block(
    page: PageData,
    lines: Optional[Sequence[TextLine]] = None,
    layout: Optional[SheetLayout] = None,
) -> TitleBlockInfo:
    """Title-block analysis with provenance (bboxes of the number and title lines).

    ``analyze_sheet_meta`` returns just the ``meta``; ``scale_views`` uses the
    layout and bboxes to keep the sheet title out of its view-title search.
    """
    W, H = float(page.width), float(page.height)
    xy, _ = page_segments(page)
    if layout is None:
        layout = sheet_layout(page, xy)
    if lines is None:
        lines = text_lines(page)
    if not lines:
        # Raster scans (and SHX-only CAD exports) carry no text layer. Vector pages
        # are still analyzed; raster ones wait for the LLM / manual tools.
        meta = SheetMeta(discipline="unknown", sheet_type="other", confidence=0.0,
                         analyze=bool(page.has_vector) and not page.is_raster)
        return TitleBlockInfo(meta=meta, layout=layout)

    med = _median_size(lines)
    number = _find_sheet_number(lines, layout, W, H, med)
    if number is not None and layout.title_block is None:
        corner = _corner_title_block(xy, layout, number.line.bbox)
        if corner is not None:
            layout = SheetLayout(frame=layout.frame, drawing_area=layout.drawing_area,
                                 title_block=corner, title_block_side="corner")
    hsegs = _horizontal_rules(xy)
    title, title_lines, title_conf = _find_title(lines, number, layout, W, H, med, hsegs)

    prefix = number.prefix if number else None
    discipline, agree = _resolve_discipline(prefix, title)
    sheet_type: SheetType = classify_title(title) or "other"

    conf = 0.0
    if number is not None:
        conf += 0.45 * number.confidence
    if title:
        conf += 0.25 * title_conf
    if discipline != "unknown":
        conf += 0.15 if (agree or number is None or title is None) else 0.1
    if sheet_type != "other":
        conf += 0.15
    meta = SheetMeta(
        sheet_number=number.number if number else None,
        title=title,
        discipline=discipline,
        sheet_type=sheet_type,
        confidence=round(min(conf, 1.0), 3),
        analyze=_decide_analyze(discipline, sheet_type, page),
    )
    return TitleBlockInfo(
        meta=meta,
        layout=layout,
        number_bbox=number.line.bbox if number else None,
        title_bboxes=[L.bbox for L in title_lines],
        median_text_size=med,
    )


def analyze_sheet_meta(page: PageData) -> SheetMeta:
    """Sheet number, title, discipline and type from the page's title block.

    Never raises: on unexpected input it logs and returns an empty zero-confidence
    ``SheetMeta`` (``analyze`` follows whether the page has vector content).
    """
    try:
        return analyze_title_block(page).meta
    except Exception:  # noqa: BLE001 - the pipeline must survive any PDF
        log.exception("sheet metadata analysis failed on page %s", getattr(page, "index", "?"))
        return SheetMeta(
            discipline="unknown",
            sheet_type="other",
            confidence=0.0,
            analyze=bool(getattr(page, "has_vector", False)),
        )
