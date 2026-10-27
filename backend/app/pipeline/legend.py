"""Legend, abbreviation and fixture-schedule parsing (project-wide drawing knowledge).

A drawing set explains its own conventions on legend and schedule sheets. This module
reads them from vector PDFs (raster sheets yield an empty result; ``llm.py`` covers
those) and folds everything into one :class:`~app.pipeline.types.Legend`:

* **Line types** -- a short straight sample (one pen, 20-200 pt, horizontal), often broken
  by inline text (``——CW——``), immediately left of a description naming a piping system
  (``DOMESTIC COLD WATER``). Gives :class:`LegendLineType` (system, matched ``Style.key``,
  inline abbreviation), which lets ``pipe_network`` classify linework by pen.
* **Symbols** -- a small graphic left of a fixture / device name (``FLOOR DRAIN (FD)``,
  ``WALL CLEANOUT (WCO)``, ``BALL VALVE``) -> :class:`LegendSymbol`.
* **Abbreviations** -- rows ``CW   DOMESTIC COLD WATER`` / ``CW - COLD WATER`` / ``CW = ...``
  in an aligned list (3+ rows or under a LEGEND / ABBREVIATIONS / SYMBOLS header).
* **System aliases** -- label token -> system code derived from line-type abbreviations
  and abbreviation definitions (``W WASTE`` -> ``W: SAN``, ``T TRAP PRIMER`` -> ``T: CW``,
  ``CWS CHILLED WATER SUPPLY`` -> ``CWS: CHW``). These override ``ALIAS_TO_SYSTEM`` in
  :func:`app.pipeline.labels.parse_pipe_label`, with one guard: a generic master legend
  may define a core plumbing token as a hydronic system (``HWR HEATING HOT WATER
  RETURN``, ``RD REFRIGERANT DISCHARGE``) while the plumbing sheets use the plumbing
  meaning, so a legend never re-maps a plumbing default to a hydronic system.
* **Fixture schedules** -- tables whose header has a tag column (TAG / MARK / SYMBOL /
  FIXTURE) plus a description and/or connection columns (CW / HW / W / V ...), including
  combined ``EWC - ELECTRIC WATER COOLER`` cells, and paragraph-style "PLUMBING FIXTURE
  SCHEDULE" tag lists -> ``{tag: FixtureTagInfo}`` with branch sizes per system.

All geometry is display space (see ``types.py``). Everything here is pure and never
raises on odd input: :func:`build_legend` logs and skips a page that fails.
"""
from __future__ import annotations

import logging
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import Iterable, Optional, Sequence

import numpy as np
import shapely
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from app.pipeline.labels import TextRun, build_text_runs, normalize_label_text, parse_pipe_label, parse_size
from app.pipeline.types import (
    BBox,
    FixtureTagInfo,
    Legend,
    LegendLineType,
    LegendSymbol,
    PageData,
    SheetMeta,
    TextSpan,
)
from app.systems import ALIAS_TO_SYSTEM, FIXTURE_TYPES, SYSTEMS, TAG_TO_FIXTURE

logger = logging.getLogger(__name__)

__all__ = [
    "build_legend",
    "classify_fixture_text",
    "classify_system_text",
    "merge_legends",
    "parse_legend_page",
    "parse_schedule_page",
]

# ============================================================================ tunables

SAMPLE_MIN_PT = 18.0  # shortest line-type sample
SAMPLE_MAX_PT = 220.0  # longest line-type sample
SAMPLE_DASH_GAP_PT = 8.0  # collinear pieces closer than this are one sample (exploded dashes)
SAMPLE_TEXT_GAP_PT = 60.0  # widest gap an inline abbreviation may open in a sample
DESC_MAX_OFFSET_PT = 45.0  # description must start within this distance right of the sample
SYMBOL_WINDOW_PT = 130.0  # how far left of a description a symbol graphic may sit
SYMBOL_MAX_W_PT = 110.0
SYMBOL_MAX_H_PT = 45.0
CUT_REACH = 0.25  # ... one running on this share of the row pitch past the band
CUT_STROKES = True  # a legend sample touching a stroke the row band cuts (the next row's graphic) is dropped
ABBR_MIN_ROWS = 3  # aligned rows needed for an abbreviation list without a header
ABBR_MAX_DEF_CHARS = 60
RUN_GAP_EM = 1.0  # word gap inside one legend phrase / table cell
HEADER_RE = re.compile(r"\b(?:LEGENDS?|ABBREVIATIONS?|ABBREV\.?|SYMBOLS?)\b")
SCHEDULE_RE = re.compile(r"\bSCHEDULES?\b")

PLUMBING_SYSTEMS = frozenset({"SAN", "VENT", "STORM", "CW", "HW", "HWR", "GAS", "CD", "ID", "NPW"})
HYDRONIC_SYSTEMS = frozenset({"HHW", "CHW", "CNDW", "RL", "STEAM", "STEAMC"})

# ================================================================== keyword classifiers

# Media that are piping but not one of our systems -> never classified.
_SYSTEM_BLOCKERS = re.compile(
    r"\b(?:FUEL\s+OIL|MEDICAL|OXYGEN|NITROGEN|NITROUS|VACUUM|COMPRESSED\s+AIR|FIRE|SPRINKLERS?|CARBON|"
    r"EVACUATION|DUCTS?|DIFFUSERS?|GRILLES?|DAMPERS?|AIR\s+VENTS?|ELECTRIC(?:AL)?|CONDUITS?|GROUND(?:ING)?|"
    r"VOLTS?|WIRES?|HOT\s*/\s*CHILLED|CHILLED\s*/\s*HOT|DUAL\s+TEMP\w*|HEAT\s+PUMP)\b"
)
# Words that make a definition a device / fixture rather than a pipe system (abbreviation lists).
_DEVICE_WORDS = re.compile(
    r"\b(?:VALVES?|PUMPS?(?!\s+DISCHARGE)|HEATERS?|TANKS?|METERS?|GAUGES?|COCKS?|REGULATORS?|CLEAN\s*-?\s*OUTS?|"
    r"HYDRANTS?|BIBBS?|FOUNTAINS?|COOLERS?|CLOSETS?|LAVATOR(?:Y|IES)|URINALS?|SINKS?|(?:FLOOR|HUB|TRENCH|AREA|SHOWER)\s+DRAINS?|"
    r"ARREST[OE]RS?|STRAINERS?|TRAPS?(?!\s+PRIMER)|EXCHANGERS?|BOILERS?|CHILLERS?|UNITS?|FANS?|SENSORS?|SWITCH(?:ES)?|"
    r"THERMOSTATS?|THERMOMETERS?|PANELS?|BOX(?:ES)?|OUTLETS?|INLETS?|CONNECTIONS?|HEADS?|INTERCEPTORS?|SEPARATORS?|"
    r"ELEVATIONS?|INVERTS?|BREAKERS?|TOWERS?|COILS?|MANHOLES?|HANGERS?|SUPPORTS?|ANCHORS?|GUIDES?|JOINTS?|UNIONS?|"
    r"FLANGES?|CAPS?|PLUGS?|ELBOWS?|TEES?|REDUCERS?|PREVENTERS?|DETECTORS?|SHOWERS?|TUBS?|WASHERS?|DISPOSERS?|"
    r"MOTORS?|CONTROLS?|CONTROLLERS?|TIMERS?|STATIONS?|ASSEMBL(?:Y|IES)|HAMMER|TEMPERATURE|PRESSURE\s+REDUCING|BASINS?)\b"
)
_SYSTEM_RULES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(p), code)
    for p, code in (
        (r"\bREFRIG\w*", "RL"),
        (r"\bCONDENSER\s+WATER\b", "CNDW"),
        (r"\bCHILLED\s+WATER\b", "CHW"),
        (r"\bHEATING\s+(?:HOT\s+)?WATER\b|\bHYDRONIC\b|\bHEATING\s+(?:SUPPLY|RETURN)\b|\bHOT\s+WATER\s+HEATING\b", "HHW"),
        (r"\bSTEAM\b.*\b(?:CONDENSATE|RETURN)\b|\b(?:CONDENSATE|RETURN)\b.*\bSTEAM\b", "STEAMC"),
        (r"\bSTEAM\b", "STEAM"),
        (r"\bCONDENSATE\b", "CD"),
        (r"\bNATURAL\s+GAS\b|\bPROPANE\b|\bLP\s*GAS\b|\bLPG\b|\bGAS\b", "GAS"),
        (r"\bSTORM\b|\bROOF\s+DRAINS?\b|\bOVERFLOW\b|\bRAIN\s*(?:WATER|LEADERS?)\b|\bDOWNSPOUTS?\b", "STORM"),
        (r"\bTRAP\s+PRIMERS?\b", "CW"),
        (r"\bNON\s*POTABLE\b", "NPW"),
        (r"\bINDIRECT\s+(?:DRAIN|WASTE)S?\b", "ID"),
        (r"\b(?:HOT\s+WATER|DHW)\b.*\b(?:RETURN|RECIRC\w*|CIRC\w*)\b|\bRECIRC\w*\b", "HWR"),
        (r"\bHOT\s+WATER\b|\bTEMPERED\s+WATER\b", "HW"),
        (r"\bCOLD\s+WATER\b|\bDOMESTIC\s+WATER\b|\bPOTABLE\s+WATER\b|\bWATER\s+SERVICE\b|\bCITY\s+WATER\b|"
         r"\bSOFT(?:ENED)?\s+WATER\b|\bWATER\s+SUPPLY\b|\bDOMESTIC\b", "CW"),
        (r"\bVENT(?:S|ING)?\b|\bVTR\b", "VENT"),
        (r"\bSANITARY\b|\bSOIL\b|\bWASTE\b|\bSEWER\b|\bSEWAGE\b|\bGREASE\b|\bDRAINAGE\b", "SAN"),
    )
)


def _clean(text: str) -> str:
    """Upper-case, typographic marks normalized, hyphens between words turned into spaces."""
    s = normalize_label_text(text)
    return re.sub(r"(?<=[A-Z])-(?=[A-Z])", " ", s)


def classify_system_text(text: str, device_check: bool = False) -> Optional[str]:
    """Map a legend / abbreviation description to a system code by keywords, or ``None``.

    ``device_check=True`` (abbreviation lists) also rejects definitions naming equipment,
    fixtures or fittings (``WATER HEATER``, ``HEATING WATER PUMP``, ``FLOOR DRAIN``) so
    their tags never become system aliases.
    """
    if not text:
        return None
    s = _clean(text)
    if _SYSTEM_BLOCKERS.search(s):
        return None
    if device_check and _DEVICE_WORDS.search(s):
        return None
    for pattern, code in _SYSTEM_RULES:
        if pattern.search(s):
            return code
    return None


_FIXTURE_RULES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(p), code)
    for p, code in (
        (r"\bWATER\s+CLOSETS?\b|\bTOILETS?\b|\bW\.\s?C\.", "water_closet"),
        (r"\bURINALS?\b", "urinal"),
        (r"\bLAVATOR(?:Y|IES)\b|\bLAVS?\b", "lavatory"),
        (r"\bMOP\s+(?:SINK|BASIN|RECEPTOR)S?\b|\bSERVICE\s+(?:SINK|BASIN)S?\b|\bJANITOR'?S?\s+(?:SINK|BASIN)S?\b", "mop_sink"),
        (r"\bFLOOR\s+SINKS?\b", "floor_sink"),
        (r"\b(?:FLOOR|AREA|TRENCH|SHOWER)\s+DRAINS?\b", "floor_drain"),
        (r"\b(?:OVERFLOW\s+)?ROOF\s+DRAINS?\b|\bOVERFLOW\s+DRAINS?\b", "roof_drain"),
        (r"\bCLEAN\s*OUTS?\b|\bC\.O\.", "cleanout"),
        (r"\bDRINKING\s+FOUNTAINS?\b|\bWATER\s+COOLERS?\b|\bBOTTLE\s+FILL(?:ER|ING)?S?\b|\bEWC\b", "drinking_fountain"),
        (r"\bWATER\s+HEATERS?\b|\bTANKLESS\b", "water_heater"),
        (r"\bEXPANSION\s+TANKS?\b|\bTHERMAL\s+EXPANSION\b", "expansion_tank"),
        (r"\bHOSE\s+BIBB?S?\b|\bWALL\s+HYDRANTS?\b|\bHYDRANTS?\b", "hose_bibb"),
        (r"\bTRAP\s+PRIMERS?\b", "trap_primer"),
        (r"\b(?:WATER\s+)?HAMMER\s+ARREST[OE]RS?\b|\bSHOCK\s+ARREST[OE]RS?\b", "arrester"),
        (r"\bBACKFLOW\b|\bREDUCED\s+PRESSURE\b|\bRPZ\b|\bDOUBLE\s+CHECK\b", "backflow_preventer"),
        (r"\bMIXING\s+VALVES?\b|\bTHERMOSTATIC\s+MIXING\b|\bTMV\b", "mixing_valve"),
        (r"\bHUMIDIFIERS?\b", "humidifier"),
        (r"\bSHOWERS?\b", "shower"),
        (r"\bBATH\s*TUBS?\b|\bTUBS?\b", "bathtub"),
        (r"\bPUMPS?\b|\bCIRCULATORS?\b", "pump"),
        (r"\bSINKS?\b", "sink"),
    )
)
#: Fire-protection devices: never a plumbing fixture type (WALL HYDRANT, RECIRCULATION PUMP stay).
_FIRE_PROTECTION = re.compile(r"\b(?:FIRE|SPRINKLERS?|STANDPIPES?|FDC|SIAMESE|INSPECTOR'?S?\s+TEST)\b")
_FIXTURE_GENERIC: tuple[tuple[re.Pattern[str], str], ...] = ((re.compile(r"\bVALVES?\b|\bCOCKS?\b"), "valve"),)


def classify_fixture_text(text: str) -> Optional[str]:
    """Map a fixture / device description to a ``FIXTURE_TYPES`` code, or ``None``.

    The specific keyword that appears first wins (ties: the longer match), so
    ``JANITOR'S SINK`` is a mop sink and ``FLUSH VALVE WATER CLOSET`` a water closet;
    the generic ``VALVE`` only applies when nothing specific matched.
    """
    if not text:
        return None
    s = _clean(text)
    if _FIRE_PROTECTION.search(s):
        return None  # fire protection (sprinklers, standpipes, FDC, fire pump test header) is out of scope
    for rules in (_FIXTURE_RULES, _FIXTURE_GENERIC):
        best: Optional[tuple[int, int, str]] = None
        for pattern, code in rules:
            m = pattern.search(s)
            if m and (best is None or (m.start(), -(m.end() - m.start())) < (best[0], best[1])):
                best = (m.start(), -(m.end() - m.start()), code)
        if best is not None:
            return best[2] if best[2] in FIXTURE_TYPES else None
    return None


def _first_clause(text: str, limit: int = 80) -> str:
    """Definition up to the first ':' / ';' (spec text follows), whitespace-collapsed."""
    s = " ".join(text.split())
    s = re.split(r"[:;]", s, maxsplit=1)[0].strip(" -,.")
    return s[:limit].rstrip()


# ======================================================================== text helpers

_TOKEN_RE = re.compile(r"^\(?([A-Z][A-Z0-9&/.\-]{0,7})\)?$")
_PAREN_ABBR_RE = re.compile(r"\(([A-Z][A-Z0-9\-]{0,7})\)")
_INLINE_ABBR_RE = re.compile(r"^[A-Z0-9°'\"/\-.]{1,8}$")
# Words that head notes and title-block fields ('NOTE:', 'DRAWN: JD', 'CLIENT: ...'), never abbreviations.
_NOT_TOKENS = frozenset({
    "NOTE", "NOTES", "SEE", "REF", "TYP", "SCALE", "SHEET", "DATE", "TITLE", "PROJECT", "DRAWN", "CHECKED", "JOB",
    "NO", "NO.", "REV", "BY", "AND", "OR", "THE", "TO", "FOR", "ALL", "WITH", "CLIENT", "OWNER", "ISSUE", "ISSUED",
    "PHASE", "STATUS", "PHONE", "FAX", "EMAIL", "ADDRESS", "CITY", "STATE", "ZIP", "DWG", "FILE", "PLOT", "PRINT",
    "SIZE", "SET", "STAMP", "SEAL", "DESIGN", "DESIGNED", "APPROVED", "PERMIT", "BID", "STORE", "SUITE", "UNIT",
})
_SINGLE_ROW_RE = re.compile(r"^\(?(?P<tok>[A-Z][A-Z0-9&/.\-]{0,7})\)?\s*(?:\s-|-\s|=|:|–|—)\s*(?P<def>[A-Z(].*)$")
_DOUBLE_SPACE_ROW_RE = re.compile(r"^\(?(?P<tok>[A-Z][A-Z0-9&/.\-]{0,7})\)?\s{2,}(?P<def>[A-Z(].*)$")


def _horizontal(run: TextRun, tol: float = 2.0) -> bool:
    return abs(run.angle) <= tol


def _clean_phrase(text: str) -> str:
    return " ".join(text.split())


def _norm_token(tok: str) -> str:
    return tok.strip().strip("()[]").strip().upper()


def _is_description(text: str) -> bool:
    """Words, not a number / size / pipe label."""
    s = _clean(text)
    if not re.search(r"[A-Z]{2,}", s):
        return False
    return parse_pipe_label(s) is None


@dataclass
class _Ctx:
    """Per-page geometry shared by the legend parsers (built once, spatially indexed)."""

    page: PageData
    runs: list[TextRun]
    run_tree: Optional[shapely.STRtree]
    seg_xy: np.ndarray  # (n, 4) x1 y1 x2 y2
    seg_style: list[str]
    seg_curve: np.ndarray
    seg_len: np.ndarray
    seg_tree: Optional[shapely.STRtree]

    @classmethod
    def build(cls, page: PageData, runs: Optional[list[TextRun]] = None) -> "_Ctx":
        texts = [t for t in (page.texts or []) if t.text and t.text.strip()]
        if runs is None:
            runs = [r for r in build_text_runs(texts, max_gap_em=RUN_GAP_EM) if _horizontal(r)]
        segs = [s for s in (page.segments or []) if _finite(s.x1, s.y1, s.x2, s.y2)]
        if segs:
            xy = np.array([[s.x1, s.y1, s.x2, s.y2] for s in segs], dtype=float)
            curve = np.array([bool(s.curve) for s in segs])
            seg_len = np.hypot(xy[:, 2] - xy[:, 0], xy[:, 3] - xy[:, 1])
            lo = np.minimum(xy[:, :2], xy[:, 2:])
            hi = np.maximum(xy[:, :2], xy[:, 2:])
            seg_tree = shapely.STRtree(shapely.box(lo[:, 0], lo[:, 1], hi[:, 0], hi[:, 1]))
        else:
            xy, curve, seg_len, seg_tree = np.zeros((0, 4)), np.zeros(0, dtype=bool), np.zeros(0), None
        styles = [s.style if isinstance(s.style, str) else "" for s in segs]
        return cls(page, runs, _run_tree(runs), xy, styles, curve, seg_len, seg_tree)

    def with_runs(self, runs: list[TextRun]) -> "_Ctx":
        """Same page geometry (segment index reused), different text runs."""
        return _Ctx(self.page, runs, _run_tree(runs), self.seg_xy, self.seg_style, self.seg_curve, self.seg_len,
                    self.seg_tree)

    def runs_in(self, box: BBox) -> list[int]:
        if self.run_tree is None:
            return []
        return sorted(int(i) for i in self.run_tree.query(shapely.box(*box)))

    def segs_in(self, box: BBox) -> np.ndarray:
        if self.seg_tree is None:
            return np.zeros(0, dtype=np.int64)
        return np.asarray(self.seg_tree.query(shapely.box(*box)), dtype=np.int64)


def _run_tree(runs: Sequence[TextRun]) -> Optional[shapely.STRtree]:
    return shapely.STRtree(shapely.box(*np.array([r.bbox for r in runs], dtype=float).T)) if runs else None


def _finite(*vals: float) -> bool:
    try:
        return all(math.isfinite(float(v)) for v in vals)
    except (TypeError, ValueError):
        return False


def _in_regions(box: BBox, regions: Optional[Sequence[BBox]]) -> bool:
    if regions is None:
        return True
    cx, cy = (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0
    return any(r[0] <= cx <= r[2] and r[1] <= cy <= r[3] for r in regions)


# ========================================================================== line types


@dataclass
class _Piece:
    style: str
    y: float
    x0: float
    x1: float
    seg_ids: list[int]
    inline: list[int] = field(default_factory=list)  # run indices of inline text


def _horizontal_pieces(ctx: _Ctx) -> list[_Piece]:
    """Collinear horizontal stroked segments grouped per pen into pieces (dash gaps bridged)."""
    xy = ctx.seg_xy
    if not len(xy):
        return []
    dy = np.abs(xy[:, 3] - xy[:, 1])
    dx = np.abs(xy[:, 2] - xy[:, 0])
    is_h = (dy <= 0.35) & (dx >= 0.2) & ~ctx.seg_curve
    by_style: dict[str, list[int]] = defaultdict(list)
    for i in np.flatnonzero(is_h).tolist():
        st = ctx.seg_style[i]
        if st and not st.startswith("fill|"):
            by_style[st].append(i)
    pieces: list[_Piece] = []
    for style, idx in by_style.items():
        arr = np.array(idx)
        ys = (xy[arr, 1] + xy[arr, 3]) / 2.0
        xa = np.minimum(xy[arr, 0], xy[arr, 2])
        xb = np.maximum(xy[arr, 0], xy[arr, 2])
        order = np.lexsort((xa, np.round(ys / 0.5)))
        cur: Optional[_Piece] = None
        for k in order.tolist():
            y, a, b, sid = float(ys[k]), float(xa[k]), float(xb[k]), int(arr[k])
            if cur is not None and abs(y - cur.y) <= 0.5 and a - cur.x1 <= SAMPLE_DASH_GAP_PT:
                cur.x1 = max(cur.x1, b)
                cur.seg_ids.append(sid)
                continue
            if cur is not None:
                pieces.append(cur)
            cur = _Piece(style=style, y=y, x0=a, x1=b, seg_ids=[sid])
        if cur is not None:
            pieces.append(cur)
    return pieces


def _inline_runs(ctx: _Ctx, y: float, x0: float, x1: float) -> list[int]:
    """Short text runs centred on the line y between x0 and x1 (inline abbreviations)."""
    out = []
    for i in ctx.runs_in((x0, y - 6.0, x1, y + 6.0)):
        r = ctx.runs[i]
        if abs(r.cy - y) <= 0.7 * r.height and r.bbox[0] >= x0 - 3.0 and r.bbox[2] <= x1 + 3.0:
            if _INLINE_ABBR_RE.match(normalize_label_text(r.text).replace(" ", "")):
                out.append(i)
    return out


def _merge_text_broken(ctx: _Ctx, pieces: list[_Piece]) -> list[_Piece]:
    """Join same-pen pieces separated by an inline label ('——CW——') into one sample."""
    rows: dict[tuple[str, int], list[_Piece]] = defaultdict(list)
    for p in pieces:
        rows[(p.style, round(p.y / 0.5))].append(p)
    out: list[_Piece] = []
    for row in rows.values():
        row.sort(key=lambda p: p.x0)
        cur = row[0]
        for nxt in row[1:]:
            gap = nxt.x0 - cur.x1
            inline = _inline_runs(ctx, cur.y, cur.x1, nxt.x0) if 0 < gap <= SAMPLE_TEXT_GAP_PT else []
            if inline:
                cur = _Piece(cur.style, cur.y, cur.x0, max(cur.x1, nxt.x1), cur.seg_ids + nxt.seg_ids,
                             cur.inline + inline + nxt.inline)
            else:
                out.append(cur)
                cur = nxt
        out.append(cur)
    return out


_WIPEOUT_PREFIX = "fill|#ffffff"


def _is_clean_sample(ctx: _Ctx, p: _Piece) -> bool:
    """True if nothing but the sample itself (and its inline text) is drawn on it or at its ends.

    Ignored: collinear pens over the sample, white fill-only paths (wipeouts) and any box
    drawn around / behind an inline abbreviation (a padding of ~one text height).
    """
    own = set(p.seg_ids)
    masks = []
    for i in p.inline:
        b, pad = ctx.runs[i].bbox, max(2.5, 0.75 * ctx.runs[i].height)
        masks.append((b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad))
    probes = [(p.x0 + 1.0, p.y - 2.5, p.x1 - 1.0, p.y + 2.5), (p.x0 - 1.0, p.y - 1.0, p.x0 + 1.0, p.y + 1.0),
              (p.x1 - 1.0, p.y - 1.0, p.x1 + 1.0, p.y + 1.0)]
    for box in probes:
        for k in ctx.segs_in(box).tolist():
            if k in own or ctx.seg_len[k] <= 1.5 or ctx.seg_style[k].startswith(_WIPEOUT_PREFIX):
                continue
            x1, y1, x2, y2 = ctx.seg_xy[k]
            if abs(y2 - y1) <= 0.35 and abs((y1 + y2) / 2.0 - p.y) <= 0.6 and not ctx.seg_curve[k]:
                continue  # collinear: another pen drawn over the sample (e.g. a background line)
            if any(_box_in((min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)), m, 0.0) for m in masks):
                continue  # a box drawn around / behind the inline text
            return False
    return True


def _description_right_of(ctx: _Ctx, x1: float, y: float, used: set[int]) -> Optional[int]:
    best: Optional[tuple[float, int]] = None
    for i in ctx.runs_in((x1 - 2.0, y - 8.0, x1 + DESC_MAX_OFFSET_PT, y + 8.0)):
        if i in used:
            continue
        r = ctx.runs[i]
        if not (x1 - 2.0 <= r.bbox[0] <= x1 + DESC_MAX_OFFSET_PT) or abs(r.cy - y) > 0.6 * r.height + 1.0:
            continue
        if not _is_description(r.text):
            continue
        d = r.bbox[0] - x1
        if best is None or d < best[0]:
            best = (d, i)
    return best[1] if best else None


def _line_types(ctx: _Ctx, regions: Optional[Sequence[BBox]], used_runs: set[int]) -> list[LegendLineType]:
    out: list[LegendLineType] = []
    pieces = _merge_text_broken(ctx, _horizontal_pieces(ctx))
    for p in sorted(pieces, key=lambda q: (q.y, q.x0)):
        length = p.x1 - p.x0
        if not (SAMPLE_MIN_PT <= length <= SAMPLE_MAX_PT):
            continue
        box = (p.x0, p.y - 1.0, p.x1, p.y + 1.0)
        if not _in_regions(box, regions):
            continue
        # text drawn on top of an unbroken sample also counts as its inline abbreviation
        p.inline = sorted(set(p.inline) | set(_inline_runs(ctx, p.y, p.x0 + 2.0, p.x1 - 2.0)))
        if not _is_clean_sample(ctx, p):
            continue
        di = _description_right_of(ctx, p.x1, p.y, used_runs | set(p.inline))
        if di is None:
            continue
        desc = _clean_phrase(ctx.runs[di].raw_text)
        system = classify_system_text(desc)
        if system is None:
            continue
        abbr = " ".join(normalize_label_text(ctx.runs[i].text) for i in p.inline) or None
        if abbr is None:
            m = _PAREN_ABBR_RE.search(_clean(desc))
            abbr = m.group(1) if m and m.end() >= len(_clean(desc)) - 1 else None
        style = _dominant_style(ctx, p.seg_ids)
        width = ctx.page.styles.get(style).width if style in (ctx.page.styles or {}) else 1.0
        hw = max(float(width or 0.0) / 2.0, 0.5)
        gaps, drawn = _sample_dashes(ctx, p)
        out.append(LegendLineType(system=system, label=desc, bbox=_rb((p.x0, p.y - hw, p.x1, p.y + hw)), style=style,
                                  abbreviation=abbr, page=ctx.page.index, dash_gaps=gaps, dash_pieces=drawn))
        used_runs.add(di)
        used_runs.update(p.inline)
    return out


def _sample_dashes(ctx: _Ctx, p: _Piece) -> tuple[list[float], list[float]]:
    """(breaks, drawn pieces) along a sample, in pt from left to right, leaving out the break its
    inline abbreviation sits in: ``([], [35.0])`` for a solid sample, ``([1.2, 1.2], [9.4, 5.6, 9.4])``
    for a linetype printed as loose dashes (app.pipeline.materials reads below-floor runs by it)."""
    spans = sorted((min(float(ctx.seg_xy[k][0]), float(ctx.seg_xy[k][2])),
                    max(float(ctx.seg_xy[k][0]), float(ctx.seg_xy[k][2]))) for k in p.seg_ids)
    merged: list[list[float]] = []
    for a, b in spans:
        if merged and a <= merged[-1][1] + 0.05:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    text = [(ctx.runs[i].bbox[0] - 0.5, ctx.runs[i].bbox[2] + 0.5) for i in p.inline]
    gaps: list[float] = []
    pieces: list[float] = []
    run = merged[0][1] - merged[0][0] if merged else 0.0
    for (a0, a1), (b0, b1) in zip(merged, merged[1:]):
        if any(t0 < b0 and t1 > a1 for t0, t1 in text):  # the abbreviation's break: not the pattern
            pieces.append(run)
            run = b1 - b0
            continue
        pieces.append(run)
        gaps.append(round(b0 - a1, 2))
        run = b1 - b0
    if merged:
        pieces.append(run)
    return gaps, [round(x, 2) for x in pieces]


def _dominant_style(ctx: _Ctx, seg_ids: Sequence[int]) -> Optional[str]:
    weight: Counter[str] = Counter()
    for k in seg_ids:
        weight[ctx.seg_style[k]] += float(ctx.seg_len[k])
    return weight.most_common(1)[0][0] if weight else None


def _rb(b: BBox) -> BBox:
    return (round(b[0], 3), round(b[1], 3), round(b[2], 3), round(b[3], 3))


# ============================================================================= symbols


def _clusters(ctx: _Ctx, idx: Sequence[int], tol: float = 1.5) -> list[list[int]]:
    """Connected groups of segments (the strokes themselves within ``tol`` of each other, not
    their grown bounding boxes: a neighbouring row's graphic a gap away stays apart) via
    sparse connected components."""
    idx = list(idx)
    if not idx:
        return []
    xy = ctx.seg_xy[idx]
    lo = np.minimum(xy[:, :2], xy[:, 2:]) - tol
    hi = np.maximum(xy[:, :2], xy[:, 2:]) + tol
    boxes = shapely.box(lo[:, 0], lo[:, 1], hi[:, 0], hi[:, 1])
    a, b = shapely.STRtree(boxes).query(boxes, predicate="intersects")
    # bounding boxes within tol of each other but not overlapping: measure the strokes' real gap
    olo, ohi = lo + tol, hi - tol
    check = (a != b) & ~((olo[a] <= ohi[b]).all(axis=1) & (olo[b] <= ohi[a]).all(axis=1))
    if check.any():
        lines = shapely.linestrings(xy.reshape(-1, 2, 2))
        far = shapely.distance(lines[a[check]], lines[b[check]]) > tol + 1e-9
        keep = np.ones(len(a), dtype=bool)
        keep[np.flatnonzero(check)[far]] = False
        a, b = a[keep], b[keep]
    graph = coo_matrix((np.ones(len(a), dtype=np.int8), (a, b)), shape=(len(idx), len(idx)))
    _, labels = connected_components(graph, directed=False)
    groups: dict[int, list[int]] = defaultdict(list)
    for k, lab in enumerate(labels.tolist()):
        groups[lab].append(idx[k])
    return list(groups.values())


def _seg_bbox(ctx: _Ctx, ids: Sequence[int]) -> BBox:
    xy = ctx.seg_xy[list(ids)]
    return (float(min(xy[:, 0].min(), xy[:, 2].min())), float(min(xy[:, 1].min(), xy[:, 3].min())),
            float(max(xy[:, 0].max(), xy[:, 2].max())), float(max(xy[:, 1].max(), xy[:, 3].max())))


def _symbol_for(ctx: _Ctx, ri: int) -> Optional[tuple[BBox, Optional[str]]]:
    """Graphic immediately left of description run ``ri``: (bbox, tag text inside it)."""
    run = ctx.runs[ri]
    h = run.height
    # Row pitch of the legend column: on a reduced print the rows are a few points apart,
    # so the search band (and how far off the row's centre a graphic may be) follows it.
    pitch = _row_pitch(ctx, ri)
    half = min(max(1.5 * h, 12.0), 0.55 * pitch)
    cy_tol = min(max(0.8 * h, 7.0), 0.45 * pitch)
    x_right = run.bbox[0] - 0.5
    window = (x_right - SYMBOL_WINDOW_PT, run.cy - half, x_right, run.cy + half)
    cand = [k for k in ctx.segs_in(window).tolist() if not ctx.seg_style[k].startswith(_WIPEOUT_PREFIX)]
    if not cand or len(cand) > 400:
        return None
    # Only the parts of strokes inside the row's band: a neighbouring row's graphic (or a
    # column rule) must not join this row's symbol.
    band_lo, band_hi = run.cy - half - 0.5, run.cy + half + 0.5
    ys = ctx.seg_xy[cand][:, [1, 3]]
    cand = [k for k, y in zip(cand, ys) if y.min() >= band_lo and y.max() <= band_hi]
    if not cand:
        return None
    tol = min(1.5, 0.25 * pitch)
    # A stroke the band cuts (it runs on well into the next row: that row's graphic, e.g. the
    # stem under a vacuum-relief caret on a reduced print) takes whatever touches it out too.
    cut: set[int] = set()
    if CUT_STROKES and math.isfinite(pitch):
        reach = CUT_REACH * pitch
        more = ctx.segs_in((window[0], band_lo - reach - tol, window[2], band_hi + reach + tol)).tolist()
        for k in more:
            y0, y1 = sorted((float(ctx.seg_xy[k, 1]), float(ctx.seg_xy[k, 3])))
            if (ctx.seg_style[k].startswith(_WIPEOUT_PREFIX) or y1 < band_lo - tol or y0 > band_hi + tol
                    or not (y1 > band_hi + reach or y0 < band_lo - reach)):
                continue
            if y1 - y0 > 2.5 * pitch:
                continue  # a column rule or frame line running past many rows, not a row's graphic
            cut.add(int(k))
    blockers = [ctx.runs[i] for i in ctx.runs_in(window) if i != ri and abs(ctx.runs[i].cy - run.cy) <= 0.6 * h]
    chosen: list[list[int]] = []
    for group in _clusters(ctx, [*cand, *sorted(cut - set(cand))], tol=tol):
        if cut & set(group):
            continue
        b = _seg_bbox(ctx, group)
        w, hh = b[2] - b[0], b[3] - b[1]
        cy = (b[1] + b[3]) / 2.0
        if w > SYMBOL_MAX_W_PT or hh > SYMBOL_MAX_H_PT or b[2] > x_right + 1.5 or b[0] < x_right - SYMBOL_WINDOW_PT - 10:
            continue
        if abs(cy - run.cy) > cy_tol:
            continue
        glyphy = any(ctx.seg_curve[k] or abs(ctx.seg_xy[k, 3] - ctx.seg_xy[k, 1]) > 0.35 for k in group)
        if not glyphy:
            continue  # a bare line is a line-type sample, not a symbol
        # another phrase between the graphic and the description => it belongs to another entry
        if any(b[2] < o.bbox[0] and o.bbox[2] < run.bbox[0] and not _box_in(o.bbox, b, 2.0) for o in blockers):
            continue
        chosen.append(group)
    if not chosen:
        return None
    ids = [k for g in chosen for k in g]
    full = _seg_bbox(ctx, ids)
    # trim pipe stubs drawn through a valve glyph ('——|><|——' BALL VALVE)
    core = [k for k in ids if not (abs(ctx.seg_xy[k, 3] - ctx.seg_xy[k, 1]) <= 0.35 and ctx.seg_len[k] > 8.0
                                   and not ctx.seg_curve[k])]
    bbox = _seg_bbox(ctx, core) if core else full
    tag = None
    for i in ctx.runs_in((full[0] - 2, full[1] - 2, full[2] + 2, full[3] + 2)):
        if i == ri:
            continue
        r = ctx.runs[i]
        if _box_in(r.bbox, full, 2.0):
            m = _TOKEN_RE.match(normalize_label_text(r.text).replace(" ", ""))
            if m:
                tag = _norm_token(m.group(1))
                break
    return _rb(bbox), tag


def _row_pitch(ctx: _Ctx, ri: int) -> float:
    """Distance to the nearest other text row of the same column (inf when alone)."""
    run = ctx.runs[ri]
    h = max(run.height, 0.5)
    box = (run.bbox[0] - 2.0 * h, run.cy - 40.0, run.bbox[2] + 2.0 * h, run.cy + 40.0)
    best = math.inf
    for i in ctx.runs_in(box):
        if i == ri:
            continue
        o = ctx.runs[i]
        d = abs(o.cy - run.cy)
        if d > 0.5 * h and o.bbox[0] < run.bbox[2] and o.bbox[2] > run.bbox[0]:
            best = min(best, d)
    return best


class _BoxIndex:
    """'Is this box inside any of those boxes?' in O(log n) per query."""

    def __init__(self, boxes: Sequence[BBox]) -> None:
        self.boxes = list(boxes)
        self.tree = shapely.STRtree([shapely.box(*b) for b in self.boxes]) if self.boxes else None

    def contains(self, box: BBox, tol: float) -> bool:
        if self.tree is None:
            return False
        return any(_box_in(box, self.boxes[int(k)], tol) for k in self.tree.query(shapely.box(*box)))


def _box_in(inner: BBox, outer: BBox, tol: float) -> bool:
    return inner[0] >= outer[0] - tol and inner[1] >= outer[1] - tol and inner[2] <= outer[2] + tol and inner[3] <= outer[3] + tol


def _symbols(ctx: _Ctx, regions: Optional[Sequence[BBox]], used_runs: set[int]) -> list[LegendSymbol]:
    out: list[LegendSymbol] = []
    for ri, run in enumerate(ctx.runs):
        if ri in used_runs or not _in_regions(run.bbox, regions):
            continue
        desc = _clean_phrase(run.raw_text)
        if len(desc) > 70 or not _is_description(desc):
            continue
        ftype = classify_fixture_text(desc)
        if ftype is None:
            continue
        found = _symbol_for(ctx, ri)
        if found is None:
            continue
        bbox, tag = found
        m = _PAREN_ABBR_RE.search(_clean(desc))
        abbr = m.group(1) if m else tag
        out.append(LegendSymbol(label=desc, bbox=bbox, fixture_type=ftype, abbreviation=abbr, page=ctx.page.index))
        used_runs.add(ri)
    return out


# ======================================================================= abbreviations


@dataclass
class _AbbrRow:
    token: str
    definition: str
    x0: float  # left edge of the token
    y: float
    height: float
    bbox: BBox
    run_ids: tuple[int, ...]


def _abbreviation_rows(ctx: _Ctx, exclude: Sequence[BBox]) -> list[_AbbrRow]:
    """Candidate ``token -> definition`` rows (single-run and two-run forms), unfiltered by region."""
    rows: list[_AbbrRow] = []
    excluded = _BoxIndex(exclude)
    skip = {ri for ri, run in enumerate(ctx.runs) if excluded.contains(run.bbox, 1.0)}
    single: set[int] = set()
    for ri, run in enumerate(ctx.runs):
        if ri in skip:
            continue
        raw = run.raw_text.strip()
        # single-run forms: 'CW - COLD WATER', 'CW = COLD WATER', 'CW: COLD WATER', 'CW  COLD WATER'
        m = _SINGLE_ROW_RE.match(normalize_label_text(raw))
        if m is None and re.search(r"\S[ \t]{2,}\S", raw):
            m = _DOUBLE_SPACE_ROW_RE.match(re.sub(r"[ \t]{2,}", "  ", raw.upper()))
        if m and _valid_token(m.group("tok")) and _valid_definition(m.group("def")):
            token = _norm_token(m.group("tok"))
            rows.append(_AbbrRow(token, _definition(m.group("def"), token), run.bbox[0], run.cy, run.height, run.bbox, (ri,)))
            single.add(ri)
    # two-run form: a lone token, then its definition further right on the same baseline
    pairs: list[tuple[int, int]] = []
    for ri, run in enumerate(ctx.runs):
        if ri in skip or ri in single:
            continue
        text = normalize_label_text(run.text)
        tm = _TOKEN_RE.match(text) if len(text) <= 10 and " " not in text else None
        if not tm or not _valid_token(tm.group(1)):
            continue
        best: Optional[tuple[float, int]] = None
        reach = 12.0 * run.em + 10.0
        for j in ctx.runs_in((run.bbox[2], run.cy - run.height, run.bbox[2] + reach, run.cy + run.height)):
            if j == ri or j in single or j in skip:
                continue
            o = ctx.runs[j]
            gap = o.bbox[0] - run.bbox[2]
            if gap < 0.4 * run.em or gap > reach or abs(o.cy - run.cy) > 0.35 * max(o.height, run.height):
                continue
            if best is None or gap < best[0]:
                best = (gap, j)
        if best is not None:
            pairs.append((ri, best[1]))
    definitions = {j for _, j in pairs}
    for ri, j in pairs:
        if ri in definitions:
            continue  # this 'token' is itself the definition of the row to its left
        run, d = ctx.runs[ri], ctx.runs[j]
        definition = _clean_phrase(d.raw_text)
        if not _valid_definition(definition) or (len(definition) <= 4 and _TOKEN_RE.match(definition.upper())):
            continue  # two tokens side by side (a row of tags), not token + definition
        token = _norm_token(_TOKEN_RE.match(normalize_label_text(run.text)).group(1))
        rows.append(_AbbrRow(token, _definition(definition, token), run.bbox[0], run.cy, run.height,
                             _union_boxes([run.bbox, d.bbox]), (ri, j)))
    return rows


def _definition(text: str, token: str) -> str:
    """First clause of a definition without a trailing '(TOKEN)' echo: 'MEDICAL AIR (MA)' -> 'MEDICAL AIR'."""
    d = _first_clause(text)
    m = re.search(r"\s*\(([^)]*)\)\s*$", d)
    if m and _norm_token(m.group(1)) == token and d[: m.start()].strip():
        d = d[: m.start()].strip()
    return d


def _valid_token(tok: str) -> bool:
    t = _norm_token(tok)
    if not t or t in _NOT_TOKENS or len(t) > 8:
        return False
    if re.fullmatch(r"[A-Z][.)]", t) or re.fullmatch(r"[A-Z]\.", tok.strip()):
        return False  # list markers 'A.', 'B)'
    return parse_pipe_label(t) is None


def _valid_definition(text: str) -> bool:
    s = _clean(text)
    first = _first_clause(s, limit=1000)
    if not re.search(r"[A-Z]{2,}", s) or len(first) > ABBR_MAX_DEF_CHARS:
        return False
    return parse_pipe_label(s) is None


def _union_boxes(boxes: Iterable[BBox]) -> BBox:
    bs = list(boxes)
    return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))


def _accepted_abbreviation_rows(ctx: _Ctx, rows: list[_AbbrRow], regions: Optional[Sequence[BBox]]) -> list[_AbbrRow]:
    """Keep rows that form an aligned list (3+) or sit under a LEGEND / ABBREVIATIONS / SYMBOLS header."""
    headers = [r for r in ctx.runs if HEADER_RE.search(_clean(r.text))]
    columns: dict[int, list[_AbbrRow]] = defaultdict(list)
    for row in sorted(rows, key=lambda r: r.x0):
        key = next((k for k in columns if abs(columns[k][0].x0 - row.x0) <= 2.5), None)
        columns[key if key is not None else len(columns)].append(row)
    accepted: list[_AbbrRow] = []
    for col in columns.values():
        col.sort(key=lambda r: r.y)
        groups: list[list[_AbbrRow]] = [[col[0]]]
        for row in col[1:]:
            prev = groups[-1][-1]
            if row.y - prev.y <= max(4.5 * prev.height, 40.0):
                groups[-1].append(row)
            else:
                groups.append([row])
        for g in groups:
            x0 = min(r.bbox[0] for r in g)
            x1 = max(r.bbox[2] for r in g)
            top = min(r.bbox[1] for r in g)
            headed = any(
                0.0 <= top - h.bbox[3] <= 250.0 and h.bbox[0] <= x1 + 300.0 and h.bbox[2] >= x0 - 100.0 for h in headers
            )
            if len(g) >= ABBR_MIN_ROWS or headed:
                accepted.extend(r for r in g if _in_regions(r.bbox, regions))
    return accepted


# ========================================================================= aliases


def _resolve_aliases(candidates: dict[str, list[tuple[str, int]]]) -> dict[str, str]:
    """Pick one system per token; never re-map a plumbing default to a hydronic system."""
    out: dict[str, str] = {}
    for token, cands in candidates.items():
        if not re.fullmatch(r"[A-Z][A-Z0-9]{0,5}", token):
            continue
        weights: Counter[str] = Counter()
        for code, w in cands:
            if code in SYSTEMS and code != "UNKNOWN":
                weights[code] += w
        if not weights:
            continue
        default = ALIAS_TO_SYSTEM.get(token)
        if len(weights) == 1:
            code = next(iter(weights))
        elif default in weights:
            code = default
        else:
            (c1, w1), (_, w2) = weights.most_common(2)
            if w1 == w2:
                continue
            code = c1
        if _alias_allowed(token, code):
            out[token] = code
    return out


def _alias_allowed(token: str, code: str) -> bool:
    """A known system code that does not turn a plumbing default token into a hydronic system."""
    if code not in SYSTEMS or code == "UNKNOWN":
        return False
    default = ALIAS_TO_SYSTEM.get(token)
    return not (default and default != code and default in PLUMBING_SYSTEMS and code in HYDRONIC_SYSTEMS)


def _sanitize_aliases(aliases: dict[str, str]) -> dict[str, str]:
    """Upper-case tokens, valid codes only, plumbing defaults protected (also for LLM-read legends)."""
    out: dict[str, str] = {}
    for token, code in (aliases or {}).items():
        t = str(token).strip().upper()
        if t and isinstance(code, str) and _alias_allowed(t, code):
            out.setdefault(t, code)
    return out


# ============================================================================ legend API


def parse_legend_page(page: PageData) -> Legend:
    """Line types, symbols, abbreviations and system aliases drawn on one (legend) sheet."""
    try:
        return _parse_legend(page, regions=None)
    except Exception:
        logger.exception("legend parsing failed on page %s", getattr(page, "index", "?"))
        return Legend()


def _parse_legend(page: PageData, regions: Optional[Sequence[BBox]], ctx: Optional[_Ctx] = None) -> Legend:
    legend = Legend()
    if not page.texts:
        return legend
    ctx = ctx or _Ctx.build(page)
    used: set[int] = set()
    legend.line_types = _line_types(ctx, regions, used)
    legend.symbols = _symbols(ctx, regions, used)
    tables = [t.bbox for t in _find_tables(ctx)]
    rows = _accepted_abbreviation_rows(ctx, _abbreviation_rows(ctx, tables), regions)

    # token -> [(system, weight)]: a line sample's inline abbreviation outweighs a list row
    candidates: dict[str, list[tuple[str, int]]] = defaultdict(list)
    defs: dict[str, list[str]] = defaultdict(list)
    for lt in legend.line_types:
        if lt.abbreviation:
            defs[lt.abbreviation].append(_strip_trailing_paren(lt.label))
            if re.fullmatch(r"[A-Z][A-Z0-9]{0,5}", lt.abbreviation):
                candidates[lt.abbreviation].append((lt.system, 2))
    for row in rows:
        defs[row.token].append(row.definition)
        code = classify_system_text(row.definition, device_check=True)
        if code:
            candidates[row.token].append((code, 1))
    for token, ds in defs.items():
        # prefer a definition naming a piping system ('RD ROOF DRAIN' over 'RD RETURN DUCT')
        legend.abbreviations[token] = next((d for d in ds if classify_system_text(d, device_check=True)), ds[0])
    legend.system_aliases = _resolve_aliases(candidates)
    if legend.line_types or legend.symbols or legend.abbreviations:
        legend.source_pages = [page.index]
    return legend


def _strip_trailing_paren(label: str) -> str:
    return re.sub(r"\s*\([^)]*\)\s*$", "", label).strip() or label


# =========================================================================== schedules

_TAG_HEADER_RE = re.compile(
    r"^(?:(?:FIXTURE|EQUIP(?:MENT|\.)?|PLUMBING)\s+)?(?:TAG|MARK|SYMBOL|SYM\.?|DESIGNATION|DESIG\.?)(?:\s+(?:NO\.?|#))?$"
    r"|^(?:PLUMBING\s+)?FIXTURES?(?:\s+(?:TYPE|TAG|MARK|NO\.?|#))?$"
)
#: A tag column headed "ID" ('FIXTURE ID', 'ID NO.'). The bare word is also the indirect-drain
#: column of a connection schedule, so a bare "ID" heads the tag column only as the table's
#: leftmost column, with no TAG / MARK / FIXTURE NO. column beside it (:func:`_tag_priority`).
_ID_HEADER_RE = re.compile(r"^(?:(?:FIXTURE|EQUIP(?:MENT|\.)?|PLUMBING|ITEM)\s+)?ID(?:\s+(?:NO\.?|#))?$")
_DESC_HEADER_RE = re.compile(r"^(?:FIXTURE\s+|ITEM\s+)?(?:DESCRIPTION|DESC\.?|TYPE|FIXTURE)$")
_MAKER_HEADER_RE = re.compile(r"\b(?:MANUFACTURER|MFR\.?|MFG\.?|MODEL|MAKE)\b")
_SCHED_COLUMN_SYSTEMS = {
    "CW": "CW", "C.W.": "CW", "DCW": "CW", "COLD": "CW", "COLD WATER": "CW", "DOMESTIC COLD WATER": "CW",
    "HW": "HW", "H.W.": "HW", "DHW": "HW", "HOT": "HW", "HOT WATER": "HW", "DOMESTIC HOT WATER": "HW",
    "TW": "HW", "TEMPERED WATER": "HW", "HWR": "HWR", "HOT WATER RETURN": "HWR",
    "W": "SAN", "WASTE": "SAN", "SAN": "SAN", "SANITARY": "SAN", "SOIL": "SAN", "DRAIN": "SAN", "SOIL/WASTE": "SAN",
    "WASTE/SOIL": "SAN", "IW": "ID", "INDIRECT WASTE": "ID", "ID": "ID", "INDIRECT DRAIN": "ID",
    "NPW": "NPW", "NON POTABLE WATER": "NPW",
    "V": "VENT", "VENT": "VENT", "G": "GAS", "GAS": "GAS", "NG": "GAS", "CD": "CD", "CONDENSATE": "CD",
    "RD": "STORM", "STORM": "STORM",
}
_TAG_VALUE_RE = re.compile(r"^(?:[A-Z][A-Z0-9]{0,5}(?:[-.][A-Z0-9]{1,4})?|[A-Z]{1,3}\.[A-Z]\.?)$")
_COMBINED_CELL_RE = re.compile(r"^(?P<tag>[A-Z][A-Z0-9]{0,5}(?:[-.][A-Z0-9]{1,4})?)\s*(?:\s[-–—]|[-–—]\s|:)\s*(?P<desc>.+)$")
_TAG_LIST_TITLE_RE = re.compile(r"\b(?:FIXTURES?|EQUIPMENT)\s+SCHEDULES?\b")


#: Header words OCR may misread by one letter ('FXTURE', 'CONNECTON'): words of
#: :data:`FUZZY_MIN_LETTERS` letters or more are matched to these within one edit.
_HEADER_VOCAB = frozenset({
    "FIXTURE", "FIXTURES", "PLUMBING", "EQUIPMENT", "DESIGNATION", "DESCRIPTION", "MANUFACTURER", "CONNECTION",
    "CONNECTIONS", "BRANCH", "SCHEDULE", "SCHEDULES", "SYMBOL", "WATER", "WASTE", "SANITARY", "CONDENSATE",
    "INDIRECT", "DOMESTIC", "TEMPERED", "RETURN", "MODEL", "NUMBER", "REMARKS",
})
FUZZY_MIN_LETTERS = 5


def _one_edit(a: str, b: str) -> bool:
    """Whether ``a`` and ``b`` differ by at most one inserted, dropped or changed letter."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    return a[i + 1:] == b[i + 1:] if len(a) == len(b) else a[i:] == b[i + 1:]


def _fix_header_words(text: str) -> str:
    """Header text with one-letter OCR slips in long words undone (``FXTURE`` -> ``FIXTURE``).

    Only words of :data:`FUZZY_MIN_LETTERS` letters or more that are not header words
    already, only when exactly one header word is one edit away, and never a plural made
    singular ('SYMBOLS' is a legend heading, not the 'SYMBOL' column)."""
    def fix(m: re.Match[str]) -> str:
        w = m.group(0)
        if len(w) < FUZZY_MIN_LETTERS or w in _HEADER_VOCAB:
            return w
        hits = [v for v in _HEADER_VOCAB if _one_edit(w, v) and w.rstrip("S") != v.rstrip("S")]  # plurals stay
        return hits[0] if len(hits) == 1 else w

    return re.sub(r"[A-Z]+", fix, text)


@lru_cache(maxsize=8192)
def _hdr(text: str) -> str:
    """A header cell's text: :func:`_clean` plus :func:`_fix_header_words` (cached: sheets
    repeat their words)."""
    return _fix_header_words(_clean(text))


@dataclass
class _Column:
    name: str
    x0: float
    x1: float
    lo: float = 0.0
    hi: float = 0.0
    role: str = "other"  # tag | desc | conn | maker | other
    system: Optional[str] = None


@dataclass
class _Table:
    bbox: BBox
    title: Optional[str]
    title_bbox: Optional[BBox]
    columns: list[_Column]
    rows: list[dict[int, str]]  # column index -> cell text
    row_gaps: list[float]  # vertical distance to the previous row (for continuation lines)
    sizes_minimum: bool = False  # a note / header says the sizes are minimums


def _column_system(name: str) -> Optional[str]:
    s = re.sub(r"\b(?:SIZE|SIZES|CONN\.?|CONNECTION|CONNECTIONS|BRANCH|\(IN\.?\)|IN\.?|INCHES|PIPE)\b", " ", _clean(name))
    s = " ".join(s.replace('"', " ").split())
    if s in _SCHED_COLUMN_SYSTEMS:
        return _SCHED_COLUMN_SYSTEMS[s]
    if len(s) > 3:
        return classify_system_text(s)
    return None


@dataclass
class _Rules:
    """Horizontal stroked straight segments usable as table rules, as sorted-by-y arrays."""

    x0: np.ndarray
    x1: np.ndarray
    y: np.ndarray

    @classmethod
    def build(cls, ctx: _Ctx) -> "_Rules":
        xy = ctx.seg_xy
        if not len(xy):
            return cls(np.zeros(0), np.zeros(0), np.zeros(0))
        stroked = np.array([not st.startswith("fill|") for st in ctx.seg_style]) & ~ctx.seg_curve
        dx, dy = np.abs(xy[:, 2] - xy[:, 0]), np.abs(xy[:, 3] - xy[:, 1])
        sel = xy[stroked & (dy <= 0.35) & (dx >= 8.0)]
        y = (sel[:, 1] + sel[:, 3]) / 2.0
        order = np.argsort(y)
        return cls(np.minimum(sel[:, 0], sel[:, 2])[order], np.maximum(sel[:, 0], sel[:, 2])[order], y[order])

    def band(self, y0: float, y1: float) -> slice:
        """Index range of rules with y0 <= y <= y1."""
        return slice(int(np.searchsorted(self.y, y0, "left")), int(np.searchsorted(self.y, y1, "right")))


def _schedule_runs(page: PageData) -> list[TextRun]:
    """Horizontal runs for table parsing: tighter gaps, broken at vertical table rules."""
    segs = [s for s in (page.segments or []) if _finite(s.x1, s.y1, s.x2, s.y2) and not s.curve
            and abs(s.x2 - s.x1) <= 0.35 and abs(s.y2 - s.y1) >= 4.0 and not s.style.startswith("fill|")]
    tree = shapely.STRtree([shapely.box(s.x1 - 0.2, min(s.y1, s.y2), s.x1 + 0.2, max(s.y1, s.y2)) for s in segs]) if segs else None

    def breaker(a: TextSpan, b: TextSpan) -> bool:
        if tree is None:
            return False
        x0, x1 = min(a.bbox[2], b.bbox[0]), max(a.bbox[2], b.bbox[0])
        cy = (a.bbox[1] + a.bbox[3] + b.bbox[1] + b.bbox[3]) / 4.0
        return len(tree.query(shapely.box(x0, cy - 0.5, max(x1, x0 + 0.01), cy + 0.5))) > 0

    texts = [t for t in (page.texts or []) if t.text and t.text.strip()]
    return [r for r in build_text_runs(texts, max_gap_em=0.8, breaker=breaker) if _horizontal(r)]


#: Rule-free header rows: cells on the anchor's line (centers within this share of its
#: height) and of its size (height within :data:`HEADER_HEIGHT_TOL`).
HEADER_ALIGN_SHARE = 0.35
HEADER_HEIGHT_TOL = 0.2
#: Widest gap the walk along a rule-free header crosses: this many pt, or text heights on
#: sheets lettered larger (a wide description column leaves a wide gap between headers).
HEADER_MAX_GAP_PT = 150.0
HEADER_MAX_GAP_EM = 20.0
#: A table anchored on its system columns (no tag header read) needs this many rows with
#: a tag and a size.
SYSTEM_ANCHOR_MIN_ROWS = 2
_NOTE_ROW_RE = re.compile(r"^NOTES?\b")


def _system_header(run: TextRun) -> Optional[str]:
    """The system a header cell names ('COLD WATER' -> CW), None for other cells."""
    return _system_header_text(run.text)


@lru_cache(maxsize=8192)
def _system_header_text(text: str) -> Optional[str]:
    return _column_system(_hdr(text)) if _header_like(text) else None


def _same_header_line(a: TextRun, b: TextRun) -> bool:
    h = max(a.height, 1e-6)
    return abs(b.cy - a.cy) <= HEADER_ALIGN_SHARE * h and abs(b.height - h) <= HEADER_HEIGHT_TOL * h


def _find_tables(ctx: _Ctx) -> list[_Table]:
    """Schedule tables: anchored on a tag header (TAG / MARK / FIXTURE ...), then on rows of
    two or more header cells naming systems on one line ('COLD WATER  HOT WATER  WASTE')."""
    tables: list[_Table] = []
    runs = ctx.runs
    if not runs:
        return tables
    rules = _Rules.build(ctx)
    taken: set[int] = set()
    for ai, anchor in enumerate(runs):
        if ai in taken or _tag_priority(_hdr(anchor.text)) is None:
            continue
        try:
            table = _table_at(ctx, ai, rules, taken)
        except Exception:
            logger.debug("schedule table parse failed at %r", anchor.text, exc_info=True)
            continue
        if table is not None:
            tables.append(table)
    sys_head = {i for i, r in enumerate(runs) if _system_header(r) is not None}
    for ai in sorted(sys_head):
        anchor = runs[ai]
        if ai in taken:
            continue
        h = anchor.height
        reach = max(HEADER_MAX_GAP_PT, HEADER_MAX_GAP_EM * h)
        mates = [j for j in ctx.runs_in((anchor.bbox[0] - reach, anchor.cy - h, anchor.bbox[2] + reach, anchor.cy + h))
                 if j != ai and j in sys_head and j not in taken and _same_header_line(anchor, runs[j])]
        if not mates or not _size_below(ctx, anchor):
            continue
        # a leftmost "ID" column holds the tags, or (when its cells are sizes) the indirect drain
        for id_tag in (True, False):
            try:
                trial = set(taken)
                table = _table_at(ctx, ai, rules, trial, by_system=True, id_tag=id_tag)
            except Exception:
                logger.debug("schedule table parse failed at %r", anchor.text, exc_info=True)
                break
            if table is not None and _system_table_ok(table):
                tables.append(table)
                taken |= trial
                break
    return tables


#: Rows below a rule-free header looked at for the first column's left edge (text heights).
FIRST_COLUMN_ROWS_EM = 15.0


def _first_column_left(ctx: _Ctx, columns: list["_Column"], y: float, h: float, left: float) -> float:
    """Left edge of a rule-free table: ``left``, or further left when the first column's cells
    start well left of its header (a wide left-aligned column under a centred header,
    'FIXTURE' over 'WC - WATER CLOSET ...'). Those cells run on under the header and share
    their left edge; at least two of them are needed."""
    x_head = columns[0].x0
    x_next = columns[1].x0 if len(columns) > 1 else math.inf
    lefts = [ctx.runs[i].bbox[0] for i in ctx.runs_in((left - 600.0, y, x_head, y + FIRST_COLUMN_ROWS_EM * h))
             if ctx.runs[i].cy > y and ctx.runs[i].bbox[0] < left and x_head < ctx.runs[i].bbox[2] < x_next]
    if len(lefts) < 2:
        return left
    edge = float(np.median(lefts))
    if sum(1 for v in lefts if abs(v - edge) <= h) < 2:
        return left
    return min(left, edge - 0.5 * h)


def _size_below(ctx: _Ctx, head: TextRun) -> bool:
    """A size cell ('1/2"', '2', '-') right under a system header cell, as in a schedule."""
    h = head.height
    for i in ctx.runs_in((head.bbox[0] - h, head.bbox[3], head.bbox[2] + h, head.bbox[3] + 4.0 * h)):
        t = ctx.runs[i].text.strip()
        if ctx.runs[i].cy > head.bbox[3] and (t in ("-", "--", "–") or parse_size(t, require_unit=False) is not None):
            return True
    return False


def _system_table_ok(table: _Table) -> bool:
    """A table found from its system columns must give tags with sizes on several rows."""
    tag_ci = next((i for i, c in enumerate(table.columns) if c.role == "tag"), None)
    if tag_ci is None:
        return False
    good = 0
    for row in table.rows:
        text = row.get(tag_ci, "").strip()
        if not text or (_norm_tag(text) is None and _split_combined_cell(text) is None):
            continue
        if any(c.role == "conn" and row.get(i) and parse_size(row[i].split()[0], require_unit=False) is not None
               for i, c in enumerate(table.columns)):
            good += 1
    return good >= SYSTEM_ANCHOR_MIN_ROWS


def _sentence(text: str) -> bool:
    """Prose, not a header cell: four words or more ending in a full stop, or six or more."""
    words = _clean(text).split()
    return len(words) >= 6 or (len(words) >= 4 and words[-1].endswith("."))


def _walk_header(runs: list[TextRun], cells: list[int], ai: int, taken: frozenset[int] = frozenset()) -> list[int]:
    """The header cells of a rule-free table: walk out from the anchor along its line, over
    header-like cells only (a sentence of a paragraph beside the table is not a column), and
    stop at a gap wider than :data:`HEADER_MAX_GAP_PT` / :data:`HEADER_MAX_GAP_EM`.

    Two schedules side by side can stand closer than that. The walk also stops at a header
    cell another table already took (``taken``) and at the next table's tag column: a header
    of the same kind as the anchor's ('TAG' ... 'TAG', 'FIXTURE' ... 'FIXTURE'). A schedule
    starts with its tag column, so the cells between such a header on the left and the anchor
    belong to that table, not to the anchor's."""
    cells = sorted({i for i in cells if i == ai or not _sentence(runs[i].text)}, key=lambda i: runs[i].bbox[0])
    if ai not in cells:
        return []
    pos = cells.index(ai)
    kind = _tag_priority(_hdr(runs[ai].text))

    def wall(k: int) -> bool:
        return k in taken or (kind is not None and _tag_priority(_hdr(runs[k].text)) == kind)

    reach = max(HEADER_MAX_GAP_PT, HEADER_MAX_GAP_EM * runs[ai].height)

    def near_left(lo: int, hi: int) -> bool:
        return min(runs[k].bbox[0] for k in cells[lo:hi + 1]) - runs[cells[lo - 1]].bbox[2] <= reach

    lo = hi = pos
    while (hi + 1 < len(cells) and not wall(cells[hi + 1])
           and runs[cells[hi + 1]].bbox[0] - max(runs[k].bbox[2] for k in cells[lo:hi + 1]) <= reach):
        hi += 1
    while lo > 0 and not wall(cells[lo - 1]) and near_left(lo, hi):
        lo -= 1
    if lo > 0 and cells[lo - 1] not in taken and wall(cells[lo - 1]) and near_left(lo, hi):
        lo = pos  # another table's tag column on the left: the cells up to the anchor are its columns
    return cells[lo:hi + 1]


def _table_at(ctx: _Ctx, ai: int, rules: _Rules, taken: set[int], by_system: bool = False,
              id_tag: bool = True) -> Optional[_Table]:
    runs = ctx.runs
    anchor = runs[ai]
    h = anchor.height
    right_wall: Optional[float] = None
    # --- header band: bounded by the nearest rules above / below the anchor when drawn
    below = above = None
    table_x: Optional[tuple[float, float]] = None
    near = rules.band(anchor.cy - 3.5 * h, anchor.cy + 3.5 * h)
    rx0, rx1, ry = rules.x0[near], rules.x1[near], rules.y[near]
    across = (rx0 - 1.0 <= anchor.cx) & (anchor.cx <= rx1 + 1.0)
    lo = np.flatnonzero(across & (ry >= anchor.bbox[3] - 0.5))
    hi = np.flatnonzero(across & (ry <= anchor.bbox[1] + 0.5))
    if lo.size:
        k = lo[np.argmin(ry[lo])]
        below = (float(ry[k]), float(rx0[k]), float(rx1[k]))
    if hi.size:
        k = hi[np.argmax(ry[hi])]
        above = (float(ry[k]), float(rx0[k]), float(rx1[k]))
    if below is not None:
        band = (above[0] if above else anchor.bbox[1] - 0.2 * h, below[0])
        table_x = (min(below[1], above[1]) if above else below[1], max(below[2], above[2]) if above else below[2])
        table_x = _extend_rule(rules, below[0], table_x)
    else:
        band = (anchor.bbox[1] - 0.2 * h, anchor.bbox[3] + 0.2 * h)
    band_runs = [i for i in ctx.runs_in((anchor.bbox[0] - 1500, band[0] - 0.5, anchor.bbox[2] + 1500, band[1] + 0.5))
                 if band[0] - 0.5 <= runs[i].cy <= band[1] + 0.5 and _header_like(runs[i].text)]
    if below is None:
        # rule-free: header cells on the anchor's own line and of its size ...
        band_runs = [i for i in band_runs if i == ai or _same_header_line(anchor, runs[i])]
        # ... plus stacked header lines directly above ('COLD' over 'WATER')
        top = band[0]
        for _ in range(2):
            extra = [i for i in ctx.runs_in((anchor.bbox[0] - 1500, top - 1.6 * h, anchor.bbox[2] + 1500, top))
                     if top - 1.6 * h <= runs[i].cy < top and _header_like(runs[i].text)
                     and not SCHEDULE_RE.search(_clean(runs[i].text))]
            if not extra:
                break
            band_runs += extra
            top = min(runs[i].bbox[1] for i in extra)
        band = (top, band[1])
    band_runs = sorted(set(band_runs), key=lambda i: runs[i].bbox[0])
    if table_x is not None:
        band_runs = [i for i in band_runs if table_x[0] - 2 <= runs[i].cx <= table_x[1] + 2]
    else:
        line = [i for i in band_runs if i == ai or _same_header_line(anchor, runs[i])]
        kept = _walk_header(runs, line, ai, frozenset(taken))
        if not kept:
            return None
        x0, x1 = min(runs[i].bbox[0] for i in kept), max(runs[i].bbox[2] for i in kept)
        # the next table's header on the same line, when the walk stopped at it
        nxt = [runs[i].bbox[0] for i in line if i not in kept and runs[i].bbox[0] > x1
               and runs[i].bbox[0] - x1 <= max(HEADER_MAX_GAP_PT, HEADER_MAX_GAP_EM * h)]
        right_wall = min(nxt) if nxt else None
        # stacked lines count where they sit over the kept cells
        band_runs = kept + [i for i in band_runs if i not in line and x0 - 2 <= runs[i].cx <= x1 + 2]
    columns = _columns_from_header([runs[i] for i in band_runs], anchor, data_tag=by_system, id_tag=id_tag)
    if len(columns) < 2:
        return None
    roles = {c.role for c in columns}
    if not ({"desc", "conn"} & roles or "maker" in roles):
        return None
    if _tag_priority(_hdr(anchor.text)) == ID_TAG_PRIORITY and "desc" not in roles and not by_system:
        return None  # a bare "ID" (an indirect-drain label on a plan) is a tag column only beside a description
    if table_x is None:
        left = columns[0].x0 - (150.0 if by_system and not columns[0].name else 40.0)
        right = columns[-1].x1 + 60.0
        if right_wall is not None:  # stop half-way to the next table's first column
            right = min(right, (columns[-1].x1 + right_wall) / 2.0)
        table_x = (_first_column_left(ctx, columns, band[1], h, left), right)
    _set_boundaries(columns, table_x)
    taken.update(band_runs)
    # --- title: a SCHEDULE line just above the header
    title = title_bbox = None
    for i in ctx.runs_in((table_x[0] - 20, band[0] - 6.0 * h - 30, table_x[1] + 20, band[0])):
        r = runs[i]
        if r.cy < band[0] and SCHEDULE_RE.search(_clean(r.text)) and band[0] - r.bbox[3] <= 6.0 * h + 30:
            title, title_bbox = _clean_phrase(r.raw_text), r.bbox
            break
    # --- data rows (runs past the table's x-range are not cells)
    unnamed_tag = next((k for k, c in enumerate(columns) if c.role == "tag" and not c.name), None)
    data_x0 = table_x[0] if unnamed_tag is None else columns[unnamed_tag + 1].lo - h
    body = [i for i in ctx.runs_in((data_x0 - 5, band[1], table_x[1] + 5, band[1] + 2500))
            if runs[i].cy > band[1] and data_x0 - 5 <= runs[i].cx <= table_x[1] + 5 and i not in taken]
    body.sort(key=lambda i: runs[i].cy)
    rows: list[dict[int, str]] = []
    row_gaps: list[float] = []
    row_ids: list[list[int]] = []
    last_y = band[1]
    for i in body:
        r = runs[i]
        text = _clean(r.text)
        if row_ids and abs(r.cy - runs[row_ids[-1][0]].cy) <= 0.45 * max(r.height, h):
            if _NOTE_ROW_RE.match(text):  # 'NOTE:' anywhere in a row ends the table there
                row_ids.pop()
                row_gaps.pop()
                break
            row_ids[-1].append(i)
            continue
        gap = r.cy - last_y
        if len(row_gaps) >= 2:  # a gap well beyond the row pitch ends the table
            limit = max(4.5 * h, 3.0 * float(np.median(row_gaps[1:])))
        else:
            limit = max(6.0 * h, 40.0)
        if gap > limit or _NOTE_ROW_RE.match(text) or _TAG_HEADER_RE.match(text.rstrip(":. ")):
            break
        row_ids.append([i])
        row_gaps.append(gap)
        last_y = r.cy
        if len(row_ids) >= 300:
            break
    labels = _row_labels(ctx, row_ids, data_x0, h, taken) if unnamed_tag is not None else {}
    for k, ids in enumerate(row_ids):
        cells: dict[int, list[str]] = defaultdict(list)
        for i in sorted(ids, key=lambda k: runs[k].bbox[0]):
            ci = _assign_column(columns, runs[i].bbox)
            if ci is not None and ci != unnamed_tag:
                cells[ci].append(_clean_phrase(runs[i].raw_text))
        if k in labels:
            cells[unnamed_tag] = [_clean_phrase(runs[labels[k]].raw_text)]
            ids.append(labels[k])
        rows.append({c: " ".join(v) for c, v in cells.items()})
        taken.update(ids)
    x0 = min([table_x[0]] + [runs[i].bbox[0] for i in labels.values()])
    y1 = max(runs[i].bbox[3] for i in row_ids[-1]) if row_ids else band[1]
    return _Table(bbox=(x0, band[0], table_x[1], y1), title=title, title_bbox=title_bbox,
                  columns=columns, rows=rows, row_gaps=row_gaps)


#: How far left of a table's first size column its row labels are looked for (text heights).
ROW_LABEL_REACH_EM = 60.0


def _row_labels(ctx: _Ctx, row_ids: list[list[int]], x_data: float, h: float, taken: set[int]) -> dict[int, int]:
    """Row index -> the run labelling that row: for a table found from its system columns
    without a tag header over its tag column. The label is the run on the row's line just
    left of the first size column; labels share their left edge (a left-aligned column), so
    a run that does not line up with the others (a paragraph beside the table) is not one."""
    runs = ctx.runs
    found: dict[int, int] = {}
    for k, ids in enumerate(row_ids):
        cy = float(np.median([runs[i].cy for i in ids]))
        best = None
        for i in ctx.runs_in((x_data - ROW_LABEL_REACH_EM * h, cy - h, x_data, cy + h)):
            r = runs[i]
            if i in taken or r.bbox[2] > x_data or abs(r.cy - cy) > 0.45 * max(r.height, h):
                continue
            if best is None or r.bbox[2] > runs[best].bbox[2]:
                best = i
        if best is not None:
            found[k] = best
    if len(found) < 2:
        return found
    left = float(np.median([runs[i].bbox[0] for i in found.values()]))
    return {k: i for k, i in found.items() if abs(runs[i].bbox[0] - left) <= 2.0 * h}


def _extend_rule(rules: _Rules, y: float, span: tuple[float, float]) -> tuple[float, float]:
    """Grow a header rule's x-extent across touching collinear pieces (rules drawn per cell)."""
    sl = rules.band(y - 0.5, y + 0.5)
    pieces = sorted(zip(rules.x0[sl].tolist(), rules.x1[sl].tolist()))
    x0, x1 = span
    changed = True
    while changed:
        changed = False
        for a, b in pieces:
            if a <= x1 + 1.0 and b >= x0 - 1.0 and (a < x0 or b > x1):
                x0, x1, changed = min(x0, a), max(x1, b), True
    return x0, x1


def _header_like(text: str) -> bool:
    s = _clean(text)
    return bool(s) and len(s) <= 40 and bool(re.search(r"[A-Z]", s)) and not re.search(r"\d\s*/\s*\d|\d\"", s)


def _columns_from_header(cells: list[TextRun], anchor: TextRun, data_tag: bool = False,
                         id_tag: bool = True) -> list[_Column]:
    """Columns of a header row with their roles. With ``data_tag`` (a table found from its
    system columns) and no tag header, the leftmost column before the system columns holds
    the tags; when there is none, an unnamed tag column is added on the left (the caller
    checks that its cells give tags)."""
    # drop group headers spanning several sub-columns ('CONNECTIONS' over 'CW HW W V')
    keep = []
    for c in cells:
        spanned = sum(1 for o in cells if o is not c and abs(o.cy - c.cy) > 0.5 * c.height and c.bbox[0] - 1 <= o.cx <= c.bbox[2] + 1)
        if spanned < 2 or c is anchor:
            keep.append(c)
    keep.sort(key=lambda r: r.bbox[0])
    cols: list[tuple[list[TextRun], float, float]] = []
    for c in keep:
        for k, (members, x0, x1) in enumerate(cols):
            overlap = min(x1, c.bbox[2]) - max(x0, c.bbox[0])
            if overlap > 0.3 * min(x1 - x0, c.bbox[2] - c.bbox[0]):
                cols[k] = (members + [c], min(x0, c.bbox[0]), max(x1, c.bbox[2]))
                break
        else:
            cols.append(([c], c.bbox[0], c.bbox[2]))
    columns = [
        _Column(name=" ".join(_hdr(m.text) for m in sorted(members, key=lambda r: r.cy)), x0=x0, x1=x1)
        for members, x0, x1 in sorted(cols, key=lambda t: t[1])
    ]
    # the tag column: TAG / MARK / SYMBOL outrank FIXTURE NO., then ID (a bare "ID" only as the
    # leftmost column: elsewhere it is the indirect-drain column), then FIXTURE (TYPE)
    ranked = [(p, k) for k, c in enumerate(columns)
              if (p := _tag_priority(c.name)) is not None
              and (c.name.rstrip(":. ") != "ID" or (id_tag and k == 0))]
    if not ranked and data_tag and columns:
        first_conn = next((k for k, c in enumerate(columns) if _column_system(c.name)), None)
        if first_conn is None:
            return []
        if first_conn == 0:
            x = columns[0].x0
            columns.insert(0, _Column(name="", x0=x - 1.0, x1=x - 0.5))
        ranked = [(9, 0)]
    if not ranked:
        return []
    tag_k = min(ranked)[1]
    for k, c in enumerate(columns):
        if k == tag_k:
            c.role = "tag"
        elif _DESC_HEADER_RE.match(c.name) or _tag_priority(c.name) == 2:
            c.role = "desc"
        elif (code := _column_system(c.name)) is not None:
            c.role, c.system = "conn", code
        elif _MAKER_HEADER_RE.search(c.name):
            c.role = "maker"
    return columns


#: :func:`_tag_priority` of a tag column headed "ID".
ID_TAG_PRIORITY = 1.5


def _tag_priority(name: str) -> Optional[float]:
    """How surely a header names the tag column (lower is surer), None for other headers."""
    n = name.rstrip(":. ")
    if _ID_HEADER_RE.match(n):
        return ID_TAG_PRIORITY
    if re.match(r"^(?:(?:EQUIP(?:MENT|\.)?|PLUMBING|FIXTURE)\s+)?(?:TAG|MARK|SYMBOL|SYM\.?|DESIGNATION|DESIG\.?)"
                r"(?:\s+(?:NO\.?|#))?$", n):
        return 0
    if re.match(r"^(?:PLUMBING\s+)?FIXTURES?\s+(?:NO\.?|#)$", n):
        return 1
    if re.match(r"^(?:PLUMBING\s+)?FIXTURES?(?:\s+TYPE)?$", n):
        return 2
    return None


def _set_boundaries(columns: list[_Column], table_x: tuple[float, float]) -> None:
    for k, c in enumerate(columns):
        c.lo = table_x[0] if k == 0 else (columns[k - 1].x1 + c.x0) / 2.0
        c.hi = table_x[1] if k == len(columns) - 1 else (c.x1 + columns[k + 1].x0) / 2.0


def _assign_column(columns: list[_Column], box: BBox) -> Optional[int]:
    best: Optional[tuple[float, int]] = None
    for k, c in enumerate(columns):
        ov = min(c.hi, box[2]) - max(c.lo, box[0])
        if ov > 0 and (best is None or ov > best[0]):
            best = (ov, k)
    if best is None:
        cx = (box[0] + box[2]) / 2.0
        k = min(range(len(columns)), key=lambda j: abs((columns[j].lo + columns[j].hi) / 2.0 - cx))
        return k
    return best[1]


def _norm_tag(text: str) -> Optional[str]:
    t = normalize_label_text(text).strip("()[]{} ")
    t = re.sub(r"\s*-\s*", "-", t)
    return t if _TAG_VALUE_RE.match(t) else None


def _split_combined_cell(text: str) -> Optional[tuple[str, str]]:
    """``'EWC - ELECTRIC WATER COOLER'`` / ``'WC-1 WATER CLOSET'`` -> ``(tag, description)``."""
    s = normalize_label_text(text)
    m = _COMBINED_CELL_RE.match(s)
    if m and (tag := _norm_tag(m.group("tag"))):
        return tag, _clean_phrase(m.group("desc"))
    head, _, rest = s.partition(" ")
    tag = _norm_tag(head)
    if tag and rest and (re.search(r"\d", tag) or tag in TAG_TO_FIXTURE) and classify_fixture_text(rest):
        return tag, rest
    return None


def _fixture_type_for(tag: str, description: str, title: Optional[str]) -> str:
    for text in (_first_clause(description), title or ""):
        code = classify_fixture_text(text)
        if code:
            return code
    base = re.split(r"[-.]", tag, maxsplit=1)[0]
    base = re.sub(r"\d+[A-Z]?$", "", base) or base
    return TAG_TO_FIXTURE.get(tag) or TAG_TO_FIXTURE.get(base) or "other"


def _records_from_table(table: _Table) -> dict[str, FixtureTagInfo]:
    out: dict[str, FixtureTagInfo] = {}
    cols = table.columns
    tag_ci = next(i for i, c in enumerate(cols) if c.role == "tag")
    desc_cis = [i for i, c in enumerate(cols) if c.role == "desc"]
    maker_cis = [i for i, c in enumerate(cols) if c.role == "maker"]
    last: Optional[FixtureTagInfo] = None
    subject = re.sub(r"\b(?:PLUMBING|FIXTURES?|SCHEDULES?|CONNECTIONS?|BRANCH)\b", " ", _clean(table.title or ""))
    subject = " ".join(subject.split())
    for row, gap in zip(table.rows, table.row_gaps):
        tag_text = row.get(tag_ci, "").strip()
        desc = " ".join(row[i] for i in desc_cis if row.get(i)).strip()
        if not tag_text:
            if last is not None and desc and gap <= 30.0:
                last.description = f"{last.description} {desc}".strip()
            continue
        tag = _norm_tag(tag_text)
        if tag is None:
            split = _split_combined_cell(tag_text)
            if split is None:
                last = None
                continue
            tag, cell_desc = split
            desc = f"{cell_desc} {desc}".strip()
        if not desc:
            maker = " ".join(row[i] for i in maker_cis if row.get(i)).strip()
            desc = f"{subject}: {maker}" if subject and maker else (subject or maker)
        connections: dict[str, float] = {}
        for i, c in enumerate(cols):
            if c.role == "conn" and c.system and row.get(i):
                size = parse_size(row[i], require_unit=False)
                if size is None:
                    sm = re.match(r"^\s*([\d\s/\-.]+\"?)", row[i])
                    size = parse_size(sm.group(1), require_unit=False) if sm else None
                if size is not None:
                    connections[c.system] = max(size, connections.get(c.system, 0.0))
        info = FixtureTagInfo(tag=tag, fixture_type=_fixture_type_for(tag, desc, table.title), description=desc,
                              connections=connections, sizes_minimum=table.sizes_minimum and bool(connections))
        if tag in out:
            _merge_tag_info(out[tag], info)
        else:
            out[tag] = info
        last = out[tag]
    return out


def _tag_list_records(ctx: _Ctx, tables: list[_Table]) -> dict[str, FixtureTagInfo]:
    """Paragraph-style schedules: 'PLUMBING FIXTURE SCHEDULE:' then rows 'WC   FLOOR-MOUNTED WATER CLOSET: ...'."""
    out: dict[str, FixtureTagInfo] = {}
    runs = ctx.runs
    in_table = _BoxIndex([t.bbox for t in tables])
    table_titles = _BoxIndex([t.title_bbox for t in tables if t.title_bbox is not None])
    for title in runs:
        ttext = _clean(title.text)
        if not _TAG_LIST_TITLE_RE.search(ttext) or len(ttext) > 60:
            continue
        if in_table.contains(title.bbox, 2.0) or table_titles.contains(title.bbox, 1.0):
            continue
        region = (title.bbox[0] - 40.0, title.bbox[3], title.bbox[0] + 450.0, title.bbox[3] + 700.0)
        cands: list[tuple[TextRun, TextRun]] = []
        for i in ctx.runs_in(region):
            r = runs[i]
            if r.cy <= title.bbox[3] or not (region[0] <= r.bbox[0] <= region[2]):
                continue
            tag = _norm_tag(r.text) if " " not in r.text.strip() else None
            if tag is None or in_table.contains(r.bbox, 1.0):
                continue
            reach = 12.0 * r.em + 20.0
            best: Optional[tuple[float, TextRun]] = None
            for j in ctx.runs_in((r.bbox[2], r.cy - r.height, r.bbox[2] + reach, r.cy + r.height)):
                o = runs[j]
                gap = o.bbox[0] - r.bbox[2]
                if o is r or gap < 0.4 * r.em or gap > reach or abs(o.cy - r.cy) > 0.35 * max(o.height, r.height):
                    continue
                if best is None or gap < best[0]:
                    best = (gap, o)
            if best is not None and _is_description(best[1].text):
                cands.append((r, best[1]))
        if len(cands) < 2:
            continue
        # the tag column: the most common left edge among candidates
        anchors = Counter(round(r.bbox[0] / 2.5) for r, _ in cands)
        col_key, n = anchors.most_common(1)[0]
        if n < 2:
            continue
        rows = sorted((c for c in cands if abs(round(c[0].bbox[0] / 2.5) - col_key) <= 1), key=lambda c: c[0].cy)
        prev_y = title.bbox[3]
        for tag_run, desc_run in rows:
            if tag_run.cy - prev_y > 150.0:
                break
            prev_y = tag_run.cy
            tag = _norm_tag(tag_run.text)
            if tag is None or tag in out:
                continue
            desc = _first_clause(_clean_phrase(desc_run.raw_text))
            out[tag] = FixtureTagInfo(tag=tag, fixture_type=_fixture_type_for(tag, desc, None), description=desc)
    return out


def parse_schedule_page(page: PageData) -> dict[str, FixtureTagInfo]:
    """Fixture / equipment schedule rows on one sheet: ``{tag: FixtureTagInfo}``."""
    try:
        return _parse_schedules(page)
    except Exception:
        logger.exception("schedule parsing failed on page %s", getattr(page, "index", "?"))
        return {}


def _parse_schedules(page: PageData, base: Optional[_Ctx] = None) -> dict[str, FixtureTagInfo]:
    if not page.texts:
        return {}
    runs = _schedule_runs(page)
    ctx = base.with_runs(runs) if base is not None else _Ctx.build(page, runs=runs)
    tables = _find_tables(ctx)
    for t in tables:
        t.sizes_minimum = _sizes_are_minimum(ctx, t)
    _share_minimum_notes(tables)
    found = [rec for t in tables for rec in _records_from_table(t).items()]
    found += list(_tag_list_records(ctx, tables).items())
    out: dict[str, FixtureTagInfo] = {}
    for tag, info in found:
        if tag in out:
            _merge_tag_info(out[tag], info)
        else:
            out[tag] = info
    return out


#: 'SIZES ... MINIMUM' within one clause (a few words, no full stop between), not a minimum
#: of something else ('VERIFY SIZES OF EXISTING PIPING, MIN. 18 INCH COVER').
_MINIMUM_RE = re.compile(r"\bSIZES?\b(?:\s+[A-Z,/]+){0,5}?\s+MIN(?:IMUMS?)?\b\.?(?![.\s]*\d)"
                         r"|\bMIN(?:IMUM|\.)?\s+(?:BRANCH\s+|PIPE\s+|CONN(?:ECTION)?\.?\s+)*SIZES?\b")
#: How far below a table its notes are read (font heights, plus a fixed margin in pt).
MINIMUM_NOTE_EM = 12.0


def _sizes_are_minimum(ctx: _Ctx, table: _Table) -> bool:
    """Whether the table's title, headers or the notes just below it say its sizes are
    minimums ('PIPE SIZES SHOWN ARE MINIMUM', 'MIN. BRANCH SIZE')."""
    if any(_MINIMUM_RE.search(c.name) for c in table.columns) or _MINIMUM_RE.search(_clean(table.title or "")):
        return True
    x0, _y0, x1, y1 = table.bbox
    h = float(np.median([r.height for r in ctx.runs])) if ctx.runs else 4.0
    for i in ctx.runs_in((x0, y1, x1, y1 + MINIMUM_NOTE_EM * h + 20.0)):
        r = ctx.runs[i]
        if x0 <= r.bbox[0] <= x1 and r.cy > y1 and _MINIMUM_RE.search(_clean(r.text)):
            return True
    return False


def _share_minimum_notes(tables: list[_Table]) -> None:
    """A schedule drawn in parts side by side (the same columns, headers on one line) is one
    schedule: a minimum-size note under one part holds for every part."""
    def key(t: _Table) -> tuple[str, ...]:
        return tuple(c.name for c in t.columns)

    def side_by_side(a: _Table, b: _Table) -> bool:
        overlap = min(a.bbox[3], b.bbox[3]) - max(a.bbox[1], b.bbox[1])
        return overlap >= 0.5 * min(a.bbox[3] - a.bbox[1], b.bbox[3] - b.bbox[1])

    for t in tables:
        if not t.sizes_minimum:
            t.sizes_minimum = any(o is not t and o.sizes_minimum and key(o) == key(t) and side_by_side(o, t)
                                  for o in tables)


def _merge_tag_info(into: FixtureTagInfo, other: FixtureTagInfo) -> None:
    """Fill gaps of ``into`` from ``other`` (connections, description, a specific fixture type)."""
    if other.connections and not into.connections:
        into.sizes_minimum = other.sizes_minimum
    for k, v in other.connections.items():
        into.connections.setdefault(k, v)
    if not into.description and other.description:
        into.description = other.description
    if into.fixture_type == "other" and other.fixture_type != "other":
        into.fixture_type = other.fixture_type


# ======================================================================== whole set


def _legend_regions(ctx: _Ctx) -> list[BBox]:
    """Areas of a non-legend sheet that hold a legend block (below / right of its header)."""
    regions = []
    for r in ctx.runs:
        t = _clean(r.text)
        if HEADER_RE.search(t) and len(t) <= 40 and not re.search(r"\b(?:SEE|REFER|REFERENCE|PER)\b", t):
            regions.append((r.bbox[0] - 40.0, r.bbox[1] - 10.0, r.bbox[0] + 650.0, r.bbox[3] + 650.0))
    return regions


def build_legend(pages: list[PageData], metas: list[SheetMeta]) -> Legend:
    """Parse every legend / schedule sheet of a set (and legend blocks on other sheets) into one Legend.

    Legend-type sheets are parsed whole; other sheets only inside regions below a LEGEND /
    ABBREVIATIONS / SYMBOLS header. Schedules are read from schedule sheets and from any
    sheet mentioning SCHEDULE. Earlier pages win conflicts (see :func:`merge_legends`).
    """
    legend = Legend()
    metas = list(metas or [])
    for k, page in enumerate(pages or []):
        meta = metas[k] if k < len(metas) else None
        try:
            part = _legend_for_page(page, meta)
        except Exception:
            logger.exception("legend extraction failed on page %s", getattr(page, "index", k))
            continue
        if part is not None:
            legend = merge_legends(legend, part)
    return legend


def _legend_for_page(page: PageData, meta: Optional[SheetMeta]) -> Optional[Legend]:
    texts = page.texts or []
    if not texts:
        return None
    kind = getattr(meta, "sheet_type", "other") if meta is not None else "other"
    blob = " ".join(_clean(t.text) for t in texts if t.text and len(t.text) <= 80)
    want_legend = kind == "legend" or bool(HEADER_RE.search(blob))
    want_schedule = kind == "schedule" or bool(SCHEDULE_RE.search(blob))
    if not (want_legend or want_schedule):
        return None
    part = Legend()
    ctx = _Ctx.build(page)
    if want_legend:
        regions = None if kind == "legend" else _legend_regions(ctx)
        if regions is None or regions:
            part = _parse_legend(page, regions, ctx)
    if want_schedule:
        part.fixture_tags = _parse_schedules(page, base=ctx)
    if not (part.line_types or part.symbols or part.abbreviations or part.fixture_tags):
        return None
    part.source_pages = [page.index]
    return part


def merge_legends(a: Legend, b: Legend) -> Legend:
    """Union of two legends; ``a`` wins conflicts, ``b`` only fills gaps. Inputs are not modified.

    System aliases from either side are sanitized (see :func:`_sanitize_aliases`), so a legend
    read by the LLM obeys the same plumbing-token guard as a vector-parsed one.
    """
    out = Legend(
        abbreviations=dict(a.abbreviations),
        system_aliases=_sanitize_aliases(a.system_aliases),
        line_types=[replace(x) for x in a.line_types],
        symbols=[replace(x) for x in a.symbols],
        fixture_tags={k: replace(v, connections=dict(v.connections)) for k, v in a.fixture_tags.items()},
        source_pages=list(a.source_pages),
    )
    for k, v in b.abbreviations.items():
        out.abbreviations.setdefault(k, v)
    for k, v in _sanitize_aliases(b.system_aliases).items():
        out.system_aliases.setdefault(k, v)
    # per page: every sheet keeps its own sample boxes (pipe detection skips them)
    seen_lt = {(x.system, x.style, x.label, x.abbreviation, x.page) for x in out.line_types}
    for x in b.line_types:
        key = (x.system, x.style, x.label, x.abbreviation, x.page)
        if key not in seen_lt:
            seen_lt.add(key)
            out.line_types.append(replace(x))
    seen_sym = {(x.label, x.fixture_type, x.abbreviation) for x in out.symbols}
    for x in b.symbols:
        key = (x.label, x.fixture_type, x.abbreviation)
        if key not in seen_sym:
            seen_sym.add(key)
            out.symbols.append(replace(x))
    for k, v in b.fixture_tags.items():
        if k in out.fixture_tags:
            _merge_tag_info(out.fixture_tags[k], v)
        else:
            out.fixture_tags[k] = replace(v, connections=dict(v.connections))
    out.source_pages = sorted(set(out.source_pages) | set(b.source_pages))
    return out
