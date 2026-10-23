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


# =============================================================================
# Sheet scope: reference-only and by-others sheets
# =============================================================================
#
# A landlord / shell coordination sheet, or a sheet stamped FOR REFERENCE ONLY, shows work
# that is not in this contract. Drafters say so in one of two ways, and only those fire:
#
# * a **stamp**: a standalone line (any rotation) whose whole text is a scope-moving
#   disclaimer, lettered at least STAMP_SIZE x the sheet's median text height and not part of
#   a sentence (no other words on its baseline);
# * a **scope note** whose subject is the whole sheet: "ALL M/E/P WORK SHOWN ON THIS PLAN
#   SHALL BE PROVIDED BY THE LANDLORD". A sentence naming an area or a system ("RESTROOM
#   PIPING IS SHOWN FOR REFERENCE ONLY ON THIS PLAN") or a bare "PROVIDED BY LANDLORD" never
#   fires: those stay with the per-view reference logic.
#
# Issue statuses (NOT FOR CONSTRUCTION, PRELIMINARY, FOR BID, PERMIT SET) never fire. Title
# words (LANDLORD, COORDINATION, SHELL, BY OTHERS) only lower the stamp size bar. The
# orchestrator adds a set-level guard: a trigger firing on more than half of the analysed
# sheets is the set's issue status, so every sheet stays in (``set_scope_guard``).

#: Whole-line disclaimers that take a sheet's work out of the contract (normalised: upper
#: case, letters and digits, single spaces; dotted abbreviations closed up, N.I.C. -> NIC).
SCOPE_PHRASES: frozenset[str] = frozenset({
    "FOR REFERENCE ONLY", "REFERENCE ONLY", "FOR REFERENCE PURPOSES ONLY", "FOR REFERENCE USE ONLY",
    "FOR INFORMATION ONLY", "FOR INFORMATIONAL ONLY", "FOR INFORMATION PURPOSES ONLY",
    "FOR INFORMATIONAL PURPOSES ONLY", "INFORMATION ONLY",
    "FOR COORDINATION ONLY", "FOR COORDINATION PURPOSES ONLY", "COORDINATION ONLY",
    "BY OTHERS", "WORK BY OTHERS", "ALL WORK BY OTHERS",
    "BY LANDLORD", "BY THE LANDLORD", "WORK BY LANDLORD", "WORK BY THE LANDLORD", "ALL WORK BY LANDLORD",
    "LANDLORD WORK", "BY OWNER", "BY THE OWNER", "WORK BY OWNER", "WORK BY THE OWNER", "ALL WORK BY OWNER",
    "NOT IN CONTRACT", "NOT IN CONTRACT NIC", "NIC",
})
#: Issue statuses: they describe the whole set's state, never a sheet's scope.
ISSUE_STATUSES: frozenset[str] = frozenset({
    "NOT FOR CONSTRUCTION", "PRELIMINARY", "PRELIMINARY NOT FOR CONSTRUCTION", "FOR BID", "FOR BIDDING",
    "BID SET", "PERMIT SET", "FOR PERMIT", "CONSTRUCTION SET", "FOR CONSTRUCTION", "ISSUED FOR CONSTRUCTION",
    "DESIGN DEVELOPMENT", "SCHEMATIC DESIGN", "FOR REVIEW", "FOR PRICING", "PRICING SET",
})
#: A stamp is lettered at least this many times the sheet's median text height ...
STAMP_SIZE = 2.0
#: ... or this many when the sheet title says it is a landlord / shell / coordination sheet ...
STAMP_SIZE_TITLED = 1.5
#: ... and larger than the sheet title's lettering (view titles and detail captions such as
#: "FOR INFORMATION PURPOSES ONLY" under one detail are lettered like titles, not stamps).
STAMP_OVER_TITLE = 1.2
STAMP_OVER_TITLE_TITLED = 1.0
#: OCR tolerance: a read within this similarity of a phrase of 12+ letters counts as it.
STAMP_FUZZY = 0.9

_TITLE_SCOPE_RE = re.compile(r"\bLANDLORD\b|\bCOORDINATION\b|\bSHELL\b|\bBY\s+OTHERS\b|\bOWNER\b")
#: Between "ON THIS PLAN" and "BY THE LANDLORD" only the verb may stand ("SHALL BE PROVIDED",
#: "IS TO BE FURNISHED AND INSTALLED", "IS"), so a sentence about something else that ends on
#: a party ("... SHALL BE COORDINATED WITH WORK BY OTHERS", "... REQUIRES APPROVAL BY THE
#: OWNER", "... IN THE SHELL SPACE SHALL BE BY LANDLORD") and "BY THE OWNER'S CONTRACTOR"
#: never fire.
_SCOPE_VERB = r"(?:PROVIDED|FURNISHED|SUPPLIED|INSTALLED|PERFORMED|DONE|COMPLETED|CONSTRUCTED)"
_SCOPE_NOTE_RE = re.compile(
    r"\bALL\b(?:\s+[A-Z0-9/&,'-]+){0,6}?\s+WORK\s+(?:SHOWN|INDICATED|DEPICTED)\s+(?:ON|IN)\s+THIS\s+"
    r"(?:PLAN|SHEET|DRAWING)S?\b,?(?:\s+UNLESS\s+(?:OTHERWISE\s+)?NOTED(?:\s+OTHERWISE)?,?|\s+UNO,?)?"
    r"(?:\s+(?:SHALL|WILL|IS|ARE|TO|BE|BEEN|HAS|HAVE|EXISTING|ALREADY|AND|OR)){0,5}\s+"
    rf"(?:{_SCOPE_VERB}(?:\s+(?:AND|&|/)\s+{_SCOPE_VERB})?\s+)?"
    r"(?:BY\s+(?:THE\s+)?(?:BUILDING\s+)?(?:LANDLORD|OWNER|OTHERS)\b(?!\s*'S\b)"
    r"|NOT\s+IN\s+(?:THE\s+|THIS\s+)?CONTRACT\b|NIC\b)"
)
# "... BY THE LANDLORD EXCEPT THE GAS PIPING": part of the work is in the contract after all.
# ("UNLESS NOTED OTHERWISE" / "EXCEPT AS NOTED" are boilerplate and carve nothing out.)
_SCOPE_EXCEPT_RE = re.compile(r"\b(?:EXCEPT(?!\s+AS\s+(?:NOTED|SHOWN))|EXCEPTING|EXCLUDING|OTHER\s+THAN|BUT\s+NOT)\b")


#: Digits OCR reads for letters (0/O, 1/I, 5/S, 8/B): no scope phrase has a digit.
_OCR_DIGITS = str.maketrans("0158", "OISB")


def _norm_scope(text: str) -> str:
    """Upper case, dotted abbreviations closed up (N.I.C. -> NIC, M.E.P. -> MEP), anything but
    letters / digits / slashes to spaces, single spaces."""
    t = text.upper()
    t = re.sub(r"\b(?:[A-Z]\.){2,}", lambda m: m.group(0).replace(".", ""), t)
    t = re.sub(r"[^A-Z0-9/&' ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def scope_phrase(text: str) -> Optional[str]:
    """The disclaimer ``text`` is, as its canonical phrase, or None. Exact after
    normalisation; a phrase of 12+ letters also within OCR tolerance (one or two misread
    letters). Issue statuses are never a scope phrase."""
    from difflib import SequenceMatcher

    t = _norm_scope(text).replace("&", " ").replace("/", " ")
    t = re.sub(r"\s+", " ", t).strip().translate(_OCR_DIGITS)  # the phrases have no digits
    if not t or t in ISSUE_STATUSES:
        return None
    if t in SCOPE_PHRASES:
        return t
    if len(t) < 12:
        return None
    best, score = None, 0.0
    for p in (*SCOPE_PHRASES, *ISSUE_STATUSES):
        if len(p) < 12 or abs(len(p) - len(t)) > 3:
            continue
        r = SequenceMatcher(None, t, p).ratio()
        if r > score:
            best, score = p, r
    if best is None or score < STAMP_FUZZY or best in ISSUE_STATUSES:
        return None
    return best


def _stamp_phrase(texts: Sequence[str]) -> Optional[str]:
    """The scope phrase a stamp's lines say. The whole text must be the disclaimer; a stamp
    in parts ("FOR REFERENCE ONLY - NOT FOR CONSTRUCTION", or one part per line) fires when
    every part is a scope phrase or an issue status and at least one is a scope phrase."""
    whole = scope_phrase(" ".join(texts))
    if whole is not None:
        return whole
    parts = [p for t in texts for p in re.split(r"\s+[-\u2013\u2014:/|]+\s+|\s*[\u2013\u2014|]\s*", t)
             if p.strip()]
    if len(parts) < 2:
        return None
    found = None
    for p in parts:
        ph = scope_phrase(p)
        if ph is not None:
            found = found or ph
            continue
        norm = re.sub(r"\s+", " ", _norm_scope(p)).strip()
        if norm not in ISSUE_STATUSES:
            return None
    return found


def _axes(angle: float) -> tuple[float, float, float, float]:
    """Reading direction and its normal on screen (y down) for a text angle in degrees."""
    th = math.radians(angle)
    ux, uy = math.cos(th), -math.sin(th)
    return ux, uy, -uy, ux


def _extent(L: TextLine, ux: float, uy: float, nx: float, ny: float) -> tuple[float, float, float]:
    """(start, end) along the reading direction and the offset across it, of ``L``'s box."""
    x0, y0, x1, y1 = L.bbox
    along = [x * ux + y * uy for x, y in ((x0, y0), (x1, y0), (x0, y1), (x1, y1))]
    return min(along), max(along), L.cx * nx + L.cy * ny


def _stamp_blocks(lines: Sequence[TextLine], min_size: float) -> list[list[TextLine]]:
    """Large lines grouped into stacked blocks (a stamp may wrap: FOR REFERENCE / ONLY):
    same angle, size within 1.3x, next line within 1.8 sizes and overlapping along the
    reading direction."""
    big = [L for L in lines if L.size >= min_size and len(re.findall(r"[A-Za-z]", L.text)) >= 2]
    parent = list(range(len(big)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(big):
        ux, uy, nx, ny = _axes(a.angle)
        a0, a1, ap = _extent(a, ux, uy, nx, ny)
        for j in range(i + 1, len(big)):
            b = big[j]
            if abs(a.angle - b.angle) > 1.0 or max(a.size, b.size) > 1.3 * min(a.size, b.size):
                continue
            b0, b1, bp = _extent(b, ux, uy, nx, ny)
            s = max(a.size, b.size)
            if not 0.3 * s <= abs(bp - ap) <= 1.8 * s:
                continue
            if _overlap_1d(a0, a1, b0, b1) < 0.3 * min(a1 - a0, b1 - b0):
                continue
            parent[find(j)] = find(i)
    groups: dict[int, list[TextLine]] = {}
    for i, L in enumerate(big):
        groups.setdefault(find(i), []).append(L)
    out = []
    for g in groups.values():
        ux, uy, nx, ny = _axes(g[0].angle)
        g.sort(key=lambda L: _extent(L, ux, uy, nx, ny)[2])  # first line first
        out.append(g)
    return out


def _in_sentence(block: Sequence[TextLine], lines: Sequence[TextLine]) -> bool:
    """Other words lettered alike (at least 0.6x its size) on a block line's baseline within
    1.5 sizes: the phrase is part of a sentence (or a label row), not a stamp. Small text
    the stamp happens to cross (a keynote number, a room tag) is not."""
    members = {id(L) for L in block}
    for L in block:
        ux, uy, nx, ny = _axes(L.angle)
        a0, a1, ap = _extent(L, ux, uy, nx, ny)
        for M in lines:
            if id(M) in members or abs(M.angle - L.angle) > 1.0 or not re.search(r"[A-Za-z0-9]", M.text):
                continue
            if M.size < 0.6 * L.size:
                continue
            b0, b1, bp = _extent(M, ux, uy, nx, ny)
            if abs(bp - ap) > 0.5 * L.size:
                continue
            gap = max(b0 - a1, a0 - b1)
            if gap <= 1.5 * L.size:
                return True
    return False


def _paragraphs(lines: Sequence[TextLine], max_lines: int = 6) -> list[str]:
    """Note text that may hold a whole-sheet scope sentence, joined across wrapped lines.

    Seeds are the lines with the word ALL (the sentence's subject); each grows downward
    while the next line has the same angle and a similar size, starts within 3 sizes of
    the line's left edge and sits at most about one line below it."""
    rows = [L for L in lines if re.search(r"[A-Za-z]{2}", L.text)]
    out: list[str] = []
    for seed in rows:
        if not re.search(r"\bALL\b", seed.text.upper()):
            continue
        chain = [seed]
        while len(chain) < max_lines:
            last = chain[-1]
            ux, uy, nx, ny = _axes(last.angle)
            l0, _l1, lp = _extent(last, ux, uy, nx, ny)
            best, best_d = None, None
            for M in rows:
                if M is last or abs(M.angle - last.angle) > 1.0:
                    continue
                if max(M.size, last.size) > 1.25 * min(M.size, last.size):
                    continue
                m0, _m1, mp = _extent(M, ux, uy, nx, ny)
                d = mp - lp
                if not 0.5 * last.size <= d <= 2.2 * last.size or abs(m0 - l0) > 3.0 * last.size:
                    continue
                if best_d is None or d < best_d:
                    best, best_d = M, d
            if best is None or any(best is C for C in chain):
                break
            chain.append(best)
        out.append(" ".join(L.text for L in chain))
    return out


def _scope_note(lines: Sequence[TextLine]) -> Optional[str]:
    """The first sentence saying all the work shown on this sheet is by others, or None."""
    for para in _paragraphs(lines):
        t = para.upper().replace("’", "'")
        t = re.sub(r"\b(?:[A-Z]\.){2,}", lambda m: m.group(0).replace(".", ""), t)
        t = re.sub(r"(\w)-\s+(\w)", r"\1\2", t)  # a word hyphenated across lines
        for sentence in re.split(r"(?<=[.;!?])\s+", re.sub(r"\s+", " ", t)):
            m = _SCOPE_NOTE_RE.search(sentence)
            if m and not _SCOPE_EXCEPT_RE.search(sentence[m.end():]):
                return sentence.strip(" .;")
    return None


def reference_scope(lines: Sequence[TextLine], median_size: float, title: Optional[str] = None,
                    title_size: float = 0.0) -> Optional[dict]:
    """Is the sheet marked as not in this contract? ``{"trigger", "text", "key"}`` or None.

    ``trigger`` is "stamp" (a large standalone disclaimer, ``text`` as read) or "note" (the
    whole-sheet scope sentence); ``key`` is what the set-level guard compares (the stamp's
    canonical phrase, or "note"). ``title_size``: the sheet title's lettering height (0 when
    no title was read)."""
    med = max(median_size, 0.5)
    titled = bool(title and _TITLE_SCOPE_RE.search(title.upper()))
    bar = max((STAMP_SIZE_TITLED if titled else STAMP_SIZE) * med,
              (STAMP_OVER_TITLE_TITLED if titled else STAMP_OVER_TITLE) * max(title_size, 0.0))
    for block in sorted(_stamp_blocks(lines, bar), key=lambda b: -max(L.size for L in b)):
        text = " ".join(L.text for L in block)
        phrase = _stamp_phrase([L.text for L in block])
        # a heading ("WORK BY OTHERS:" over a list) or a phrase inside a sentence is no stamp
        if phrase is None or block[-1].text.rstrip().endswith(":") or _in_sentence(block, lines):
            continue
        return {"trigger": "stamp", "text": re.sub(r"\s+", " ", text).strip(), "key": phrase}
    note = _scope_note(lines)
    if note:
        return {"trigger": "note", "text": note[:200], "key": "note"}
    return None


def set_scope_guard(refs: Sequence[Optional[dict]], analyzed: Sequence[bool]) -> tuple[list[Optional[dict]], Optional[str]]:
    """Set-level guard: a scope trigger (same ``key``) firing on more than half of the
    sheets that would be analysed (and on at least two) is the set's issue status, not a
    sheet's scope. Returns the references to keep (None where the guard cleared one) and
    the guard's key, or None when it did not fire."""
    n = sum(1 for a in analyzed if a)
    counts: dict[str, int] = {}
    for ref, a in zip(refs, analyzed):
        if ref and a:
            counts[ref.get("key", "")] = counts.get(ref.get("key", ""), 0) + 1
    guard = next((k for k, c in counts.items() if c >= 2 and c > n / 2), None)
    if guard is None:
        return list(refs), None
    return [None if (r and r.get("key", "") == guard) else r for r in refs], guard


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
    try:
        reference = reference_scope(lines, med, title, max((L.size for L in title_lines), default=0.0))
    except Exception:  # noqa: BLE001 - scope is a default, never a reason to lose the title block
        log.warning("sheet scope check failed on page %s", getattr(page, "index", "?"), exc_info=True)
        reference = None
    meta = SheetMeta(
        sheet_number=number.number if number else None,
        title=title,
        discipline=discipline,
        sheet_type=sheet_type,
        confidence=round(min(conf, 1.0), 3),
        analyze=_decide_analyze(discipline, sheet_type, page),
        reference=reference,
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
