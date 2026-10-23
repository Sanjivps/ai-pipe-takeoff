"""Pipe-label grammar and the on-sheet pipe-label finder.

Two layers:

* :func:`parse_pipe_label` is a pure string grammar for the annotations estimators
  read off piping drawings: ``2"V``, ``(E)4"S``, ``1 1/4"CD``, ``3/4"CW/HW``,
  ``(E)1"G (84.5 CFH)``, ``4" SAN``, ``1½"``... It returns ``None`` for everything that
  is merely *inch-shaped*: dimensions (``12'-0"``), scales (``1/4" = 1'-0"``),
  elevations (``(12'-6" AFF)``), slab / curb callouts (``4" CONC SLAB``), duct sizes
  (``24x12``, ``12"Ø SA``), note sentences, sheet references.
* :func:`find_pipe_labels` locates labels on a :class:`~app.pipeline.types.PageData`.
  CAD exports split one visual label into several text objects (``2"`` + ``V``,
  ``(E)`` + ``4"S``, ``1`` + ``1/4"CD``) and sometimes pack several labels into one
  object (``3/4"CW 1/2"HW``). Spans are therefore first chained into baseline-aligned
  *runs* (spatially indexed, O(n log n)); each run is split into words and scanned
  left-to-right with the grammar, longest window first. A gas load / tonnage written on
  the line below a label (``(84.5 CFH)``) is attached to it. Context rules keep precision
  high: a run that reads as a note sentence (several unexplained words, a note verb such
  as CONNECT / ROUTE / PROVIDE, or a full stop) yields nothing; a bare size must stand
  alone in its run (``4"`` + ``CONC SLAB`` is not a label) and must not be a cell of a
  table of sizes (fixture connection schedules on plan sheets).

Grammar (applied to the normalized, upper-cased text)::

    label   := [status] core [extras...]
    status  := (E) | (EX) | (EXIST) | (EXISTING) | EXIST | EXISTING | EX. | E- | E.
             | (N) | (NEW) | NEW | (D) | (DEMO)
    core    := size [system] [material] | system size        (<= MAX_CORE_CHARS chars)
    size    := [Ø] number unit [Ø|DIA] | Ø number             number snapped to NOMINAL_SIZES
    number  := 1 1/4 | 1-1/4 | 3/4 | 4 | 2.5 | .75            (½ ¼ ¾ and U+2044 normalized)
    unit    := " | IN | INCH | INCHES                         (” ″ '' normalized to ")
    system  := TOKEN | TOKEN/TOKEN[/...] | multi-word alias   exact alias match only
    extras  := (84.5 CFH) | (7.5 TON) | (5 GPM) | (120 MBH)   -> extra.cfh / tons / gpm / mbh
             | @ 1/4"/FT | 1% SLOPE                           (ignored)
             | UP | DN | DOWN | VTR | TO ROOF | BELOW | ABOVE [FLOOR|SLAB|CLG...]
             | @ 12'-0" AFF | (TYP) | PIPE | PIPING            (stripped)

System tokens resolve through the legend-derived ``aliases`` first and then
:data:`app.systems.ALIAS_TO_SYSTEM`, by exact token only: ``CWS`` is condenser water,
never ``CW`` + ``S``. A size without a system is still a label (``system=None``); a
system token without a size is not (fixture tags and abbreviations belong to
``fixtures.py``).

The run builder (:func:`build_text_runs`) and the size parser (:func:`parse_size`) are
shared with :mod:`app.pipeline.legend`.
"""
from __future__ import annotations

import logging
import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

import numpy as np
import shapely
from scipy.spatial import cKDTree

from app.pipeline.types import BBox, Legend, PageData, PipeLabel, TextSpan
from app.systems import ALIAS_TO_SYSTEM, NOMINAL_SIZES, SYSTEMS, size_label

logger = logging.getLogger(__name__)

__all__ = [
    "PipeLabel",
    "RunWord",
    "TextRun",
    "build_text_runs",
    "find_pipe_labels",
    "normalize_label_text",
    "parse_load_extras",
    "parse_pipe_label",
    "parse_size",
    "snap_to_nominal",
]

# ============================================================================ tunables

#: Longest label core (status + size + system + material), in characters.
MAX_CORE_CHARS = 24
#: Longest text (including load / routing annotations) the grammar even looks at.
MAX_LABEL_CHARS = 64
#: Most words one label may span when a run is scanned ('(E)', '1', '1/4"CD', '(84.5', 'CFH)').
MAX_WINDOW_WORDS = 7
#: Spans closer than this many font sizes along one baseline are chained into a run.
LABEL_MERGE_GAP_EM = 0.75
#: Pieces closer than this (font sizes) are glued without a space ('1/2"' + 'CW' -> '1/2"CW').
JOIN_GAP_EM = 0.12
#: Spans whose text is longer than this are notes / specs; they never contain a label we keep.
MAX_SPAN_CHARS = 120
#: A run with this many words not consumed by labels is prose: none of its labels are kept.
PROSE_MIN_FREE_WORDS = 3
#: Runs at least this long are prose if they contain a note word or end a sentence.
PROSE_MIN_WORDS = 5
#: Imperatives and function words of plan / keyed notes ('CONNECT NEW 1 1/4" CW TO EXISTING ...').
NOTE_WORDS = frozenset({
    "CONNECT", "PROVIDE", "ROUTE", "TERMINATE", "EXTEND", "VERIFY", "INSTALL", "SEE", "REFER", "FIELD",
    "COORDINATE", "REMOVE", "RELOCATE", "REUSE", "REPLACE", "CONTINUE", "SHALL", "SEAL", "SLEEVE", "MAINTAIN",
    "LOCATE", "ADJUST", "PATCH", "INSULATE", "REROUTE", "MATCH", "TIE", "CAP", "OFFSET", "PENETRATE",
    "THE", "OF", "AND", "WITH", "FROM", "FOR", "ALL", "EACH", "THIS", "THAT", "THESE", "NOTE", "NOTES", "WHERE",
})
#: Relative / absolute tolerance when snapping a parsed size to a nominal pipe size.
SNAP_REL_TOL = 0.02
SNAP_ABS_TOL = 0.01

# ======================================================================= normalization

_VULGAR_FRACTIONS = {
    "¼": "1/4", "½": "1/2", "¾": "3/4", "⅛": "1/8", "⅜": "3/8", "⅝": "5/8", "⅞": "7/8",
    "⅓": "1/3", "⅔": "2/3", "⅕": "1/5", "⅙": "1/6", "⅐": "1/7", "⅑": "1/9", "⅒": "1/10",
}
_VULGAR_RE = re.compile(r"(?:(\d)\s*)?([" + "".join(_VULGAR_FRACTIONS) + r"])")

_CHAR_MAP = str.maketrans(
    {
        # inch marks / double quotes
        "“": '"', "”": '"', "„": '"', "‟": '"', "″": '"', "〃": '"',
        "ʺ": '"', "«": '"', "»": '"',
        # foot marks / apostrophes
        "‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'", "´": "'",
        "ʹ": "'", "ʼ": "'", "`": "'",
        # fraction / division slashes
        "⁄": "/", "∕": "/",
        # dashes / minus
        "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-", "−": "-",
        # spaces
        " ": " ", " ": " ", " ": " ", " ": " ", " ": " ", "\t": " ",
        "​": "",
        # diameter marks
        "ø": "Ø", "⌀": "Ø", "φ": "Ø", "Φ": "Ø", "ϕ": "Ø", "∅": "Ø",
    }
)
_SPACES_RE = re.compile(r"\s+")


def normalize_label_text(text: str) -> str:
    """Canonical upper-case ASCII-ish form of drawing text used by every grammar here.

    Vulgar fractions become ``a/b`` (``1½`` -> ``1 1/2``), typographic inch marks and
    ``''`` become ``"``, primes become ``'``, fraction slashes become ``/``, diameter
    glyphs (ø ⌀ φ) become ``Ø``, dashes become ``-`` and whitespace is collapsed.
    """
    if not text:
        return ""
    s = _VULGAR_RE.sub(lambda m: (m.group(1) + " " if m.group(1) else "") + _VULGAR_FRACTIONS[m.group(2)], text)
    s = unicodedata.normalize("NFKC", s)  # full-width digits, ligatures, double-prime -> two primes
    s = s.translate(_CHAR_MAP).replace("''", '"')
    s = s.upper().replace("ø", "Ø")
    return _SPACES_RE.sub(" ", s).strip()


# ================================================================================ sizes

_NUM = (
    r"(?:(?P<w>\d{1,2})(?:\s+|\s*-\s*)(?P<n>\d{1,2})\s*/\s*(?P<d>\d{1,2})"  # 1 1/4, 1-1/4
    r"|(?P<fn>\d{1,2})\s*/\s*(?P<fd>\d{1,2})"  # 3/4
    r"|(?P<dec>\d{1,2}(?:\.\d{1,3})?|\.\d{1,3}))"  # 4, 2.5, .75
)
_UNIT = r'(?:"|INCH(?:ES)?\b|IN\b\.?)'
_DIA = r"(?:Ø|DIA\b\.?)"
_SIZE_RE = re.compile(rf"(?P<pre>Ø\s*)?{_NUM}\s*(?P<unit>{_UNIT})?\s*(?P<post>{_DIA})?")
_SIZE_FULL_RE = re.compile(rf"^\s*(?P<pre>Ø\s*)?{_NUM}\s*(?P<unit>{_UNIT})?\s*(?P<post>{_DIA})?\s*$")


def snap_to_nominal(value: float) -> Optional[float]:
    """Snap ``value`` (inches) to the closest :data:`NOMINAL_SIZES` entry, or ``None`` if none is close."""
    if value is None or not math.isfinite(value) or value <= 0:
        return None
    best = min(NOMINAL_SIZES, key=lambda n: abs(n - value))
    return best if abs(best - value) <= max(SNAP_ABS_TOL, SNAP_REL_TOL * best) else None


def _size_from_match(m: re.Match[str]) -> Optional[float]:
    """Numeric inches of a :data:`_NUM` match (``None`` for improper fractions / zero denominators)."""
    g = m.groupdict()
    try:
        if g.get("w") is not None:
            n, d = int(g["n"]), int(g["d"])
            if d == 0 or n == 0 or n >= d:
                return None
            return int(g["w"]) + n / d
        if g.get("fn") is not None:
            n, d = int(g["fn"]), int(g["fd"])
            if d == 0 or n == 0:
                return None
            return n / d
        if g.get("dec") is not None:
            return float(g["dec"])
    except (TypeError, ValueError):
        return None
    return None


def parse_size(text: str, require_unit: bool = True) -> Optional[float]:
    """Parse a stand-alone size such as ``1-1/4"``, ``½"``, ``2" DIA`` or (``require_unit=False``) ``3/4``.

    Returns the nominal size in inches, or ``None`` when the text is not exactly one
    size or does not snap to a nominal pipe size. Used for schedule cells.
    """
    s = normalize_label_text(text)
    if not s or len(s) > 20:
        return None
    m = _SIZE_FULL_RE.match(s)
    if not m:
        return None
    if require_unit and not (m.group("pre") or m.group("unit") or m.group("post")):
        return None
    value = _size_from_match(m)
    return snap_to_nominal(value) if value is not None else None


# ======================================================================== label grammar

# Anything with these is not a pipe label (scale / equation, duct & reducer sizes, air terms).
_REJECT_RE = re.compile(
    r"=|\d\s*\"?\s*[X×]\s*\.?\d"
    r"|\b(?:CFM|FPM|DUCT|DUCTS|SA|RA|EA|OA|SUPPLY AIR|RETURN AIR|EXHAUST|FLEX|DIFFUSER|GRILLE|REGISTER|LOUVER)\b"
)
# Gas load / tonnage / flow written with the label: (84.5 CFH), (7.5 TON), (5 GPM), (120 MBH).
_LOAD_RE = re.compile(r"\(?\s*(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)\s*(CFH|MBH|TONS?|GPM)\b\.?\s*\)?")
_LOAD_KEYS = {"CFH": "cfh", "MBH": "mbh", "TON": "tons", "TONS": "tons", "GPM": "gpm"}
# Slopes: @ 1/4"/FT, 1/8" PER FT, 1% SLOPE.
_SLOPE_RE = re.compile(
    r"(?:@|\bAT\b)?\s*(?:\d+\s*/\s*\d+|\d*\.\d+|\d+)\s*(?:\"|IN\b\.?)?\s*(?:/|\bPER\b)\s*(?:FT\b|FOOT\b|')\.?"
    r"(?:\s*(?:SLOPE|MIN\b\.?|MINIMUM))?"
    r"|(?:@|\bAT\b)?\s*(?:\d*\.\d+|\d+)\s*%\s*(?:SLOPE|MIN\b\.?|MINIMUM)?"
    r"|\bSLOPED?\b|\bPITCH(?:ED)?\b"
)
# Heights / elevations: @ 12'-0" AFF, (12'-6" AFF), +12'-6" AFF, 18" AFF, INV EL 98.5'.
_ELEV_RE = re.compile(
    r"\(?\s*(?:@|\bAT\b)?\s*(?:\b(?:INV|IE|EL|ELEV|BOP|COP|TOP|CL)\b\.?\s*)?[+\-±]?\s*\d+(?:\.\d+)?\s*'"
    r"(?:\s*-?\s*\d+(?:\s+\d+\s*/\s*\d+|\s*/\s*\d+)?\s*\"?)?"
    r"\s*(?:\b(?:AFF|AFG|BFF|BFG|ABOVE\s+FIN(?:ISHED)?\.?\s+(?:FLOOR|GRADE)|BELOW\s+FIN(?:ISHED)?\.?\s+FLOOR)\b\.?"
    r"|A\.F\.F\.?)\s*\)?"
    r"|\(?\s*(?:@|\bAT\b)?\s*[+\-]?\s*\d+(?:\s+\d+/\d+)?\s*\"\s*(?:\b(?:AFF|AFG|BFF)\b\.?|A\.F\.F\.?)\s*\)?"
    r"|(?:@|\bAT\b)\s*[+\-]?\s*\d+\s*'(?:\s*-?\s*\d+(?:\s+\d+\s*/\s*\d+|\s*/\s*\d+)?\s*\"?)?"
)
_TYP_RE = re.compile(r"\(\s*TYP\.?\s*\)|\bTYP(?:ICAL)?\b\.?")
# Routing / position words that ride along with a label; (pattern, direction tag or None).
_ROUTING_RE = re.compile(
    r"\b(?:"
    r"(?P<uproof>UP\s+(?:TO|THRU|THROUGH)\s+(?:ROOF|ABOVE|CLG|CEILING))"
    r"|(?P<dnto>(?:DN|DOWN|DWN)\s+(?:TO|THRU|THROUGH)\s+(?:BELOW|FLOOR|SLAB|GRADE))"
    r"|(?P<thruroof>(?:TO|THRU|THROUGH)\s+(?:ROOF|ABOVE|BELOW))"
    r"|(?P<where>(?:ABOVE|ABV|BELOW|BLW|UNDER|IN)\.?\s+(?:CLG|CEILING|FLR|FLOOR|SLAB|GRADE|GRD|WALL|CHASE|GROUND)\b\.?)"
    r"|(?P<ug>U/G|UG)"
    r"|(?P<vtr>V\.T\.R\.?|VTR)"
    r"|(?P<up>UP)"
    r"|(?P<down>DN|DOWN|DWN)"
    r"|(?P<pos>BELOW|ABOVE|ABV|BLW|OVHD|OVERHEAD)"
    r")(?![A-Z0-9])"
)
_STATUS_PREFIX_RE = re.compile(
    r"^(?:"
    r"(?P<e>\(\s*(?:E|EX|EXIST|EXISTING)\.?\s*\)|EXISTING\b|EXIST(?:\.|\b)|EX\.|EX(?=\s*[\dØ.])|E\s*-(?=\s*[\dØ.])|E\.(?=\s*\d))"
    r"|(?P<n>\(\s*(?:N|NEW)\s*\)|NEW\b)"
    r"|(?P<d>\(\s*(?:D|DEMO)\s*\))"
    r")\s*"
)
_SYS_FIRST_RE = re.compile(r"^(?P<sys>[A-Z][A-Z0-9]*(?:\s*/\s*[A-Z][A-Z0-9]*)*)\s*-?\s*(?=[\dØ.])")
_WORD_RE = re.compile(r"[A-Z0-9][A-Z0-9.&]*")

#: Pipe-material tokens that may follow a size ('4" CI', '2" PVC'); recorded as extra.material.
_MATERIALS = frozenset(
    {"PVC", "CPVC", "CI", "CISP", "NH", "NHCI", "CU", "COPPER", "PEX", "ABS", "DI", "DIP", "DIW", "GALV",
     "STL", "STEEL", "BLK", "HDPE", "PP", "PVDF", "CS", "SCH40", "SCH80", "SDR35", "K", "L", "M"}
)
#: Words that may follow the system token without changing meaning.
_FILLERS = frozenset({"PIPE", "PIPING", "LINE", "MAIN", "RISER", "TYPE", "SCH", "SCHED", "40", "80"})
_DIGITISH_RE = re.compile(r"[\d¼½¾⅛⅜⅝⅞]")


def _lookup_system(token: str, aliases: Optional[Mapping[str, str]]) -> Optional[str]:
    """Exact-token system lookup: legend aliases first, then the static defaults."""
    t = token.strip(" .").upper()
    if not t:
        return None
    if aliases:
        code = aliases.get(t)
        if code in SYSTEMS:
            return code
    code = ALIAS_TO_SYSTEM.get(t)
    return code if code in SYSTEMS else None


def _resolve_tokens(rest: str, aliases: Optional[Mapping[str, str]]) -> Optional[tuple[list[str], Optional[str]]]:
    """Resolve what follows a size: ``([systems...], material)`` or ``None`` if anything is unknown."""
    rest = re.sub(r"\s*/\s*", "/", rest.strip())
    if not rest:
        return [], None
    words = rest.split()
    systems: list[str] = []
    material: Optional[str] = None
    i = 0
    while i < len(words):
        if not systems:  # multi-word aliases first: 'COLD WATER', 'GREASE WASTE'
            hit = False
            for k in (3, 2):
                if i + k <= len(words):
                    code = _lookup_system(" ".join(words[i : i + k]), aliases)
                    if code:
                        systems, i, hit = [code], i + k, True
                        break
            if hit:
                continue
        w = words[i].strip(".")
        if not systems and "/" in w:
            parts = [p for p in w.split("/") if p]
            codes = [_lookup_system(p, aliases) for p in parts]
            if len(parts) < 2 or not all(codes):
                return None
            systems = [c for c in codes if c]
        elif not systems and (code := _lookup_system(w, aliases)):
            systems = [code]
        elif material is None and w in _MATERIALS and (w not in {"K", "L", "M"} or (i > 0 and words[i - 1] == "TYPE")):
            material = w
        elif w in _FILLERS:
            pass
        else:
            return None
        i += 1
    return systems, material


def parse_load_extras(text: str) -> dict[str, float]:
    """Loads written with a label: ``'(84.5 CFH)'`` -> ``{'cfh': 84.5}``, ``'(7.5 TON)'`` -> ``{'tons': 7.5}``."""
    out: dict[str, float] = {}
    for m in _LOAD_RE.finditer(normalize_label_text(text)):
        key = _LOAD_KEYS[m.group(2)]
        try:
            out.setdefault(key, float(m.group(1).replace(",", "")))
        except ValueError:  # pragma: no cover - regex guarantees a number
            continue
    return out


def _is_load_only(text: str) -> bool:
    """True if ``text`` is nothing but load annotations, e.g. ``'(84.5 CFH)'``."""
    s = normalize_label_text(text)
    return bool(s) and bool(_LOAD_RE.search(s)) and not _LOAD_RE.sub(" ", s).strip(" ,;()")


#: A fraction glued to a system token with the inch mark lost ('1/2CW', '(E)1 1/4CD'):
#: OCR of reduced prints often drops the tiny '"'.
_NO_MARK_RE = re.compile(r"^(?P<pre>\((?:E|EX|N)\)\s*)?(?P<num>(?:\d{1,2}[ -])?\d{1,2}/(?:2|4|8|16))(?P<sys>[A-Z]{1,4})$")


def _restore_inch_mark(s: str, aliases: Optional[Mapping[str, str]]) -> str:
    if '"' in s:
        return s
    m = _NO_MARK_RE.match(s.strip())
    if m is None or _lookup_system(m.group("sys"), aliases) is None:
        return s
    return f'{m.group("pre") or ""}{m.group("num")}"{m.group("sys")}'


#: A diameter sign after the inch mark read as a zero or an O ('3/4"0 HW'): CAD writes it
#: as the SHX glyph %%c, a slashed circle that OCR reads as the closest letter or digit.
_ZERO_DIA_RE = re.compile(r'(?<=")\s*[0O](?=\s+(?P<sys>[A-Z][A-Z0-9]*))')


def _restore_diameter_mark(s: str, aliases: Optional[Mapping[str, str]]) -> str:
    m = _ZERO_DIA_RE.search(s)
    if m is None or _lookup_system(m.group("sys"), aliases) is None:
        return s
    return s[: m.start()] + "Ø" + s[m.end() :]


def parse_pipe_label(text: str, aliases: Optional[dict[str, str]] = None) -> Optional[PipeLabel]:
    """Parse one pipe annotation, e.g. ``'(E)1"G (84.5 CFH)'``; ``None`` if it is not a pipe label.

    ``aliases`` maps label tokens to system codes (legend-derived, upper-case keys) and
    takes precedence over :data:`app.systems.ALIAS_TO_SYSTEM`. The returned label has
    ``text_ids=[]``, ``bbox=(0, 0, 0, 0)`` and ``angle=0``; :func:`find_pipe_labels`
    fills those in.
    """
    try:
        if aliases and any(not isinstance(k, str) or k != k.upper() for k in aliases):
            aliases = {str(k).upper(): v for k, v in aliases.items()}
        return _parse_label(text, aliases)
    except Exception:  # never let one odd string take the pipeline down
        logger.debug("label grammar failed on %r", text, exc_info=True)
        return None


def _parse_label(text: str, aliases: Optional[Mapping[str, str]]) -> Optional[PipeLabel]:
    if not text or not isinstance(text, str):
        return None
    s = normalize_label_text(text)
    if not s or len(s) > MAX_LABEL_CHARS or not _DIGITISH_RE.search(s):
        return None
    if _REJECT_RE.search(s):
        return None
    s = _restore_inch_mark(s, aliases)
    s = _restore_diameter_mark(s, aliases)
    extra: dict[str, Any] = {}

    # --- annotations riding along with the label
    for m in _LOAD_RE.finditer(s):
        extra.setdefault(_LOAD_KEYS[m.group(2)], float(m.group(1).replace(",", "")))
    s = _LOAD_RE.sub(" ", s)
    s = _ELEV_RE.sub(" ", s)
    s = _SLOPE_RE.sub(" ", s)
    s = _TYP_RE.sub(" ", s)
    vtr = False

    def _routing(m: re.Match[str]) -> str:
        nonlocal vtr
        if m.group("up") or m.group("uproof"):
            extra.setdefault("direction", "up")
        elif m.group("down") or m.group("dnto"):
            extra.setdefault("direction", "down")
        elif m.group("vtr"):
            vtr = True
        return " "

    s = _ROUTING_RE.sub(_routing, s)
    s = _SPACES_RE.sub(" ", s).strip(" ,;:-")
    if "'" in s or not s:  # feet => a dimension / elevation, never a pipe size
        return None

    # --- existing / new / demolition status prefix
    existing = False
    m = _STATUS_PREFIX_RE.match(s)
    if m:
        if m.group("e"):
            existing = True
        elif m.group("d"):
            existing = True
            extra["demolish"] = True
        s = s[m.end() :].strip(" -")
    if not s or len(s) > MAX_CORE_CHARS or len(s.split()) > 5:
        return None

    # --- size first ('2"V', '1 1/4" CD', 'Ø2" SAN') or system first ('CW 3/4"')
    size_in: Optional[float] = None
    resolved: Optional[tuple[list[str], Optional[str]]] = None
    sm = _SIZE_RE.match(s)
    if sm and (sm.group("pre") or sm.group("unit") or sm.group("post")):
        rest = s[sm.end() :]
        if rest[:1].isdigit() or rest[:1] == "/":
            return None
        value = _size_from_match(sm)
        size_in = snap_to_nominal(value) if value is not None else None
        if size_in is None:
            return None
        resolved = _resolve_tokens(rest, aliases)
    else:
        fm = _SYS_FIRST_RE.match(s)
        if not fm:
            return None
        sm = _SIZE_RE.match(s, fm.end())
        if not sm or not (sm.group("pre") or sm.group("unit") or sm.group("post")):
            return None
        value = _size_from_match(sm)
        size_in = snap_to_nominal(value) if value is not None else None
        if size_in is None:
            return None
        head = _resolve_tokens(fm.group("sys"), aliases)
        tail = _resolve_tokens(s[sm.end() :], aliases)
        if head is None or tail is None or not head[0] or tail[0]:
            return None
        resolved = (head[0], tail[1])
    if resolved is None:
        return None
    systems, material = resolved
    if not systems and vtr:
        systems = ["VENT"]
    unique = list(dict.fromkeys(systems))
    if len(unique) > 1:
        extra["alt_systems"] = unique
    if material:
        extra["material"] = material
    if vtr:
        extra["vtr"] = True
    return PipeLabel(
        raw=" ".join(text.split()),
        text_ids=[],
        bbox=(0.0, 0.0, 0.0, 0.0),
        angle=0.0,
        size_in=size_in,
        size_label=size_label(size_in),
        system=unique[0] if unique else None,
        existing=existing,
        extra=extra,
    )


# ======================================================================== text geometry


@dataclass(slots=True)
class RunWord:
    """A whitespace-delimited word of a run, located along the run's baseline."""

    text: str
    span_ids: tuple[int, ...]
    u0: float  # start along the run direction (run frame, pt)
    u1: float  # end along the run direction
    whole_spans: bool  # the word covers its spans' complete text (bbox = union of span bboxes)


@dataclass
class TextRun:
    """Text spans chained along one baseline, in reading order (a phrase, label or table cell).

    The run has its own frame: ``u`` runs along the text direction ``(dx, dy)`` and ``v``
    along the downward normal ``(nx, ny)``; a display point is ``u*(dx,dy) + v*(nx,ny)``.
    """

    spans: list[TextSpan]
    words: list[RunWord]
    angle: float  # degrees CCW on screen, (-180, 180]
    em: float  # font size (pt)
    height: float  # line height perpendicular to the baseline (pt)
    dx: float
    dy: float
    nx: float
    ny: float
    v: float  # center line, along the normal
    u0: float
    u1: float
    bbox: BBox = (0.0, 0.0, 0.0, 0.0)

    @property
    def text(self) -> str:
        """Words joined by single spaces."""
        return " ".join(w.text for w in self.words)

    @property
    def raw_text(self) -> str:
        """Span texts joined by single spaces (keeps blanks inside a span, e.g. ``'CW   COLD WATER'``)."""
        return " ".join(s.text.strip() for s in self.spans)

    @property
    def span_ids(self) -> list[int]:
        return [s.id for s in self.spans]

    @property
    def cx(self) -> float:
        return (self.bbox[0] + self.bbox[2]) / 2.0

    @property
    def cy(self) -> float:
        return (self.bbox[1] + self.bbox[3]) / 2.0

    def frame_bbox(self, u0: float, u1: float) -> BBox:
        """Display-space AABB of the run strip between ``u0`` and ``u1``."""
        hv = self.height / 2.0
        xs, ys = [], []
        for u in (u0, u1):
            for v in (self.v - hv, self.v + hv):
                xs.append(u * self.dx + v * self.nx)
                ys.append(u * self.dy + v * self.ny)
        return (min(xs), min(ys), max(xs), max(ys))

    def words_bbox(self, words: Sequence[RunWord]) -> BBox:
        """Tight display bbox of some of this run's words."""
        if not words:
            return self.bbox
        by_id = {s.id: s for s in self.spans}
        boxes: list[BBox] = []
        for w in words:
            if w.whole_spans:
                boxes.extend(by_id[i].bbox for i in w.span_ids if i in by_id)
            else:
                boxes.append(self.frame_bbox(w.u0, w.u1))
        return _union(boxes)


def _union(boxes: Iterable[BBox]) -> BBox:
    bs = list(boxes)
    if not bs:
        return (0.0, 0.0, 0.0, 0.0)
    return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))


def _norm_angle(a: float) -> float:
    a = ((float(a) + 180.0) % 360.0) - 180.0
    return 180.0 if a == -180.0 else a + 0.0


def _span_ok(s: TextSpan) -> bool:
    try:
        x0, y0, x1, y1 = (float(v) for v in s.bbox)
    except (TypeError, ValueError):
        return False
    if not all(math.isfinite(v) for v in (x0, y0, x1, y1)) or not math.isfinite(float(s.angle or 0.0)):
        return False
    return bool(s.text and s.text.strip()) and (x1 - x0) + (y1 - y0) > 0.05


def _dedupe_spans(spans: Sequence[TextSpan], tol: float = 0.6) -> list[TextSpan]:
    """Drop re-draws of the same text within ``tol`` pt (fake-bold overdraw, double-exported entities)."""
    groups: dict[tuple[str, int], list[int]] = {}
    for i, s in enumerate(spans):
        groups.setdefault((s.text.strip(), round(_norm_angle(s.angle or 0.0))), []).append(i)
    drop: set[int] = set()
    for idx in groups.values():
        if len(idx) < 2:
            continue
        centers = np.array([[(spans[i].bbox[0] + spans[i].bbox[2]) / 2.0, (spans[i].bbox[1] + spans[i].bbox[3]) / 2.0]
                            for i in idx])
        for a, b in cKDTree(centers).query_pairs(tol):
            drop.add(idx[max(a, b)])  # keep the first-drawn copy
    return [s for i, s in enumerate(spans) if i not in drop]


def build_text_runs(
    spans: Sequence[TextSpan],
    max_gap_em: float = LABEL_MERGE_GAP_EM,
    join_gap_em: float = JOIN_GAP_EM,
    angle_tol: float = 3.0,
    breaker: Optional[Callable[[TextSpan, TextSpan], bool]] = None,
) -> list[TextRun]:
    """Chain spans that sit on one baseline with small gaps into :class:`TextRun` objects.

    Two spans link when they have (nearly) the same angle and font size, their centers lie
    on the same baseline (within 35% of the line height) and the second starts no further
    than ``max_gap_em`` font sizes after the first ends. Candidate pairs come from an
    STRtree over the span boxes and links are assigned greedily by gap, so the cost is
    O(n log n) in the number of spans. ``breaker(a, b)`` may veto a link (e.g. a table
    rule between two cells).
    """
    items = _dedupe_spans([s for s in spans if _span_ok(s)])
    n = len(items)
    if n == 0:
        return []
    bb = np.array([s.bbox for s in items], dtype=float)
    ang = np.array([_norm_angle(s.angle or 0.0) for s in items])
    rad = np.radians(ang)
    dx, dy = np.cos(rad), -np.sin(rad)
    nx, ny = np.sin(rad), np.cos(rad)
    W, H = bb[:, 2] - bb[:, 0], bb[:, 3] - bb[:, 1]
    cx, cy = (bb[:, 0] + bb[:, 2]) / 2.0, (bb[:, 1] + bb[:, 3]) / 2.0
    c, s_ = np.abs(dx), np.abs(dy)
    det = c * c - s_ * s_
    with np.errstate(divide="ignore", invalid="ignore"):
        L = np.where(np.abs(det) > 0.3, (W * c - H * s_) / det, 0.0)
        h = np.where(np.abs(det) > 0.3, (H * c - W * s_) / det, 0.0)
    size = np.array([float(sp.size or 0.0) for sp in items])
    diag = np.abs(det) <= 0.3  # near-45-degree text: the AABB is ambiguous, lean on the font size
    h = np.where(diag, np.where(size > 0, size * 1.2, np.minimum(W, H) * 0.35), h)
    L = np.where(diag, (W + H) / np.maximum(c + s_, 1e-6) - h, L)
    h = np.where(np.isfinite(h) & (h > 0.3), h, np.maximum(size * 1.2, 1.0))
    L = np.where(np.isfinite(L) & (L > 0.1), L, np.maximum(W, H))
    em = np.where(size > 0, size, h / 1.2)
    em = np.clip(em, 0.5, None)

    # candidate pairs from an STRtree of boxes grown by the largest admissible gap
    pad = max_gap_em * em * 1.6 + 0.5  # covers the larger neighbour's em (size ratio <= 1.6)
    grown = shapely.box(bb[:, 0] - pad, bb[:, 1] - pad, bb[:, 2] + pad, bb[:, 3] + pad)
    tree = shapely.STRtree(shapely.box(bb[:, 0], bb[:, 1], bb[:, 2], bb[:, 3]))
    pi, pj = tree.query(grown, predicate="intersects")
    keep = pi != pj
    pi, pj = pi[keep], pj[keep]
    if pi.size:
        uci = cx[pi] * dx[pi] + cy[pi] * dy[pi]
        ucj = cx[pj] * dx[pi] + cy[pj] * dy[pi]
        gap = (ucj - L[pj] / 2.0) - (uci + L[pi] / 2.0)
        vdiff = np.abs((cx[pj] - cx[pi]) * nx[pi] + (cy[pj] - cy[pi]) * ny[pi])
        da = np.abs(((ang[pj] - ang[pi]) + 180.0) % 360.0 - 180.0)
        emr = np.maximum(em[pi], em[pj])
        ratio = np.maximum(em[pi], em[pj]) / np.minimum(em[pi], em[pj])
        ok = (
            (da <= angle_tol)
            & (vdiff <= 0.35 * np.maximum(h[pi], h[pj]))
            & (ratio <= 1.6)
            & (gap <= max_gap_em * emr)
            & (gap >= -0.3 * emr)
            & (ucj > uci)
        )
        pi, pj, gap, vdiff = pi[ok], pj[ok], gap[ok], vdiff[ok]
        order = np.lexsort((vdiff, np.maximum(gap, 0.0)))
        pi, pj = pi[order], pj[order]
    succ = np.full(n, -1, dtype=np.int64)
    pred = np.full(n, -1, dtype=np.int64)
    for a, b in zip(pi.tolist(), pj.tolist()):
        if succ[a] != -1 or pred[b] != -1:
            continue
        if breaker is not None and breaker(items[a], items[b]):
            continue
        succ[a], pred[b] = b, a

    runs: list[TextRun] = []
    visited = np.zeros(n, dtype=bool)
    heads = [i for i in range(n) if pred[i] == -1] + [i for i in range(n) if pred[i] != -1]  # cycles: defensive
    for head in heads:
        if visited[head]:
            continue
        chain: list[int] = []
        k = head
        while k != -1 and not visited[k]:
            visited[k] = True
            chain.append(k)
            k = int(succ[k])
        runs.append(_make_run(chain, items, ang, dx, dy, nx, ny, cx, cy, L, h, em, join_gap_em))
    return runs


def _make_run(chain, items, ang, dx, dy, nx, ny, cx, cy, L, h, em, join_gap_em) -> TextRun:  # noqa: ANN001
    k0 = chain[0]
    fdx, fdy, fnx, fny = float(dx[k0]), float(dy[k0]), float(nx[k0]), float(ny[k0])
    words: list[RunWord] = []
    prev_end_u: Optional[float] = None
    prev_trailing_blank = True
    run_em = float(np.median(em[chain]))
    vs: list[float] = []
    for k in chain:
        sp = items[k]
        text = sp.text
        uc = float(cx[k] * fdx + cy[k] * fdy)
        vs.append(float(cx[k] * fnx + cy[k] * fny))
        su0, slen = uc - float(L[k]) / 2.0, float(L[k])
        stripped = text.strip()
        lead = len(text) - len(text.lstrip())
        nchar = max(len(stripped), 1)
        matches = list(re.finditer(r"[^\s,;]+", stripped))
        for wi, m in enumerate(matches):
            u0 = su0 + slen * m.start() / nchar
            u1 = su0 + slen * m.end() / nchar
            whole = m.start() == 0 and m.end() == len(stripped)
            glue = (
                wi == 0
                and words
                and prev_end_u is not None
                and not prev_trailing_blank
                and lead == 0
                and (su0 - prev_end_u) < join_gap_em * run_em
            )
            if glue:
                last = words[-1]
                words[-1] = RunWord(
                    text=last.text + m.group(0),
                    span_ids=last.span_ids + (sp.id,),
                    u0=last.u0,
                    u1=u1,
                    whole_spans=last.whole_spans and whole,
                )
            else:
                words.append(RunWord(text=m.group(0), span_ids=(sp.id,), u0=u0, u1=u1, whole_spans=whole))
        prev_end_u = su0 + slen
        prev_trailing_blank = bool(stripped) and (stripped[-1] in ",;" or text != text.rstrip())
    spans = [items[k] for k in chain]
    return TextRun(
        spans=spans,
        words=words,
        angle=float(ang[k0]),
        em=run_em,
        height=float(np.median(h[chain])),
        dx=fdx,
        dy=fdy,
        nx=fnx,
        ny=fny,
        v=float(np.mean(vs)),
        u0=min(w.u0 for w in words) if words else 0.0,
        u1=max(w.u1 for w in words) if words else 0.0,
        bbox=_union(s.bbox for s in spans),
    )


# ======================================================================= label finding


@dataclass
class _Found:
    label: PipeLabel
    run: TextRun
    i0: int  # first word index in run
    i1: int  # one past the last word
    u0: float
    u1: float
    words: list[RunWord] = field(default_factory=list)


_DASH_CELL_RE = re.compile(r"^(?:-+|N/?A|NONE|—|–)$")


def find_pipe_labels(page: PageData, legend: Optional[Legend] = None) -> list[PipeLabel]:
    """Find every pipe label on a page, with merged span ids, bbox and text angle.

    ``legend.system_aliases`` (if given) overrides the default token -> system map.
    Never raises: a malformed page yields ``[]`` and is logged.
    """
    try:
        return _find_pipe_labels(page, legend)
    except Exception:
        logger.exception("find_pipe_labels failed on page %s", getattr(page, "index", "?"))
        return []


def _find_pipe_labels(page: PageData, legend: Optional[Legend]) -> list[PipeLabel]:
    texts = [s for s in (page.texts or []) if s.text and len(s.text) <= MAX_SPAN_CHARS]
    if not texts:
        return []
    aliases = {k.upper(): v for k, v in (legend.system_aliases or {}).items()} if legend else None
    runs = build_text_runs(texts, max_gap_em=LABEL_MERGE_GAP_EM)
    cache: dict[str, Optional[PipeLabel]] = {}
    found: list[_Found] = []
    load_runs: list[TextRun] = []
    for run in runs:
        try:
            if not any(_DIGITISH_RE.search(w.text) for w in run.words):
                continue
            if _is_load_only(run.text):
                load_runs.append(run)
                continue
            found.extend(_scan_run(run, aliases, cache))
        except Exception:
            logger.debug("label scan failed on run %r", run.text, exc_info=True)
    if not found:
        return []
    found = _drop_table_cells(found, runs)
    found = _drop_duct_sizes(found, texts)
    _attach_loads(found, load_runs)
    out: list[PipeLabel] = []
    for f in found:
        lab = f.label
        lab.angle = round(f.run.angle, 2)
        out.append(lab)
    out.sort(key=lambda lb: (round(lb.bbox[1], 1), lb.bbox[0]))
    return out


#: Rectangular duct callouts ("24x12", "10X6"): on a sheet full of them, a bare size
#: without a system ('8"', the round duct to a diffuser whose Ø was lost) is a duct size.
_DUCT_RECT_RE = re.compile(r"^\s*\d{1,2}\s*[xX×]\s*\d{1,2}\b")
DUCT_SHEET_MIN_CALLOUTS = 6
DUCT_BARE_MIN_IN = 5.0


def _drop_duct_sizes(found: list[_Found], texts: Sequence[TextSpan]) -> list[_Found]:
    n_duct = sum(1 for t in texts if _DUCT_RECT_RE.match(t.text or ""))
    if n_duct < DUCT_SHEET_MIN_CALLOUTS:
        return found
    return [f for f in found
            if f.label.system is not None or f.label.size_in is None or f.label.size_in < DUCT_BARE_MIN_IN]


def _scan_run(run: TextRun, aliases: Optional[Mapping[str, str]], cache: dict[str, Optional[PipeLabel]]) -> list[_Found]:
    """Greedy longest-window scan of one run; applies the prose and size-only isolation rules."""
    words = run.words
    n = len(words)
    hits: list[tuple[int, int, PipeLabel]] = []
    i = 0
    while i < n:
        best: Optional[tuple[int, PipeLabel]] = None
        for j in range(min(n, i + MAX_WINDOW_WORDS), i, -1):
            window = " ".join(w.text for w in words[i:j])
            if not _DIGITISH_RE.search(window):
                continue
            if window in cache:
                lab = cache[window]
            else:
                lab = cache[window] = parse_pipe_label(window, aliases)
            if lab is not None:
                best = (j, lab)
                break
        if best is None:
            i += 1
            continue
        j, lab = best
        hits.append((i, j, lab))
        i = j
    if not hits:
        return []
    consumed = np.zeros(n, dtype=bool)
    for i0, i1, _ in hits:
        consumed[i0:i1] = True
    if _is_prose(words, consumed):
        return []  # a note / spec sentence that merely mentions sizes
    out: list[_Found] = []
    for i0, i1, lab in hits:
        if lab.system is None and not lab.extra.get("material"):
            # a bare size must stand alone: '4"' + 'CONC SLAB', '3'-6' + '1/2"' are not labels
            if (i0 > 0 and not consumed[i0 - 1]) or (i1 < n and not consumed[i1]):
                continue
        ws = words[i0:i1]
        label = PipeLabel(
            raw=" ".join(w.text for w in ws),
            text_ids=list(dict.fromkeys(sid for w in ws for sid in w.span_ids)),
            bbox=_round_bbox(run.words_bbox(ws)),
            angle=run.angle,
            size_in=lab.size_in,
            size_label=lab.size_label,
            system=lab.system,
            existing=lab.existing,
            extra=dict(lab.extra),
        )
        out.append(_Found(label=label, run=run, i0=i0, i1=i1, u0=ws[0].u0, u1=ws[-1].u1, words=list(ws)))
    return out


def _is_prose(words: Sequence[RunWord], consumed: np.ndarray) -> bool:
    """A note sentence: several words no label explains, or a note word / full stop in a longer run."""
    free = sum(1 for k, w in enumerate(words) if not consumed[k] and sum(ch.isalpha() for ch in w.text) >= 2)
    if free >= PROSE_MIN_FREE_WORDS:
        return True
    if len(words) >= PROSE_MIN_WORDS:
        if any(w.text.strip(".,;:()").upper() in NOTE_WORDS for w in words):
            return True
        if words[-1].text.endswith(".") and not words[-1].text.upper().startswith(("TYP", "DIA", "IN")):
            return True
    return False


def _round_bbox(b: BBox) -> BBox:
    return (round(b[0], 3), round(b[1], 3), round(b[2], 3), round(b[3], 3))


def _drop_table_cells(found: list[_Found], runs: list[TextRun]) -> list[_Found]:
    """Drop bare sizes that are cells of a table (schedule columns of '1/2"', '–', '2"' ...)."""
    bare = [f for f in found if f.label.system is None]
    if not bare:
        return found
    cells = [r for r in runs if len(r.words) == 1 and (parse_size(r.text) or _DASH_CELL_RE.match(r.text))]
    if len(cells) < 3:
        return found
    pts = np.array([[r.cx, r.cy] for r in cells])
    tree = cKDTree(pts)
    drop: set[int] = set()
    for f in bare:
        r = f.run
        cx, cy = r.cx, r.cy
        row = col = 0
        for k in tree.query_ball_point([cx, cy], r=250.0):
            other = cells[k]
            if other is r:
                continue
            du = (other.cx - cx) * r.dx + (other.cy - cy) * r.dy
            dv = (other.cx - cx) * r.nx + (other.cy - cy) * r.ny
            if abs(dv) <= 0.3 * r.height and abs(du) > r.em:
                row += 1
            elif abs(du) <= 2.0 and r.height * 0.8 <= abs(dv) <= 6.0 * r.height:
                col += 1
        if row >= 2 or col >= 2:
            drop.add(id(f))
    return [f for f in found if id(f) not in drop]


def _attach_loads(found: list[_Found], load_runs: list[TextRun]) -> None:
    """Attach '(84.5 CFH)' / '(7.5 TON)' written right after or on the line below a label."""
    if not load_runs or not found:
        return
    centers = np.array([[f.run.cx, f.run.cy] for f in found])
    tree = cKDTree(centers)
    taken: set[int] = set()
    for lr in load_runs:
        loads = parse_load_extras(lr.text)
        if not loads:
            continue
        best: Optional[tuple[float, int]] = None
        radius = 4.0 * lr.height + (lr.u1 - lr.u0) + 60.0
        for k in tree.query_ball_point([lr.cx, lr.cy], r=radius):
            f = found[k]
            if k in taken or any(key in f.label.extra for key in loads):
                continue
            run = f.run
            if abs(((lr.angle - run.angle) + 180.0) % 360.0 - 180.0) > 3.0:
                continue
            lu0 = lr.cx * run.dx + lr.cy * run.dy - (lr.u1 - lr.u0) / 2.0
            lu1 = lu0 + (lr.u1 - lr.u0)
            lv = lr.cx * run.nx + lr.cy * run.ny
            dv = lv - run.v
            if 0.5 * run.height <= dv <= 2.8 * run.height and lu0 <= f.u1 + run.em and lu1 >= f.u0 - run.em:
                score = dv
            elif abs(dv) <= 0.35 * run.height and 0.0 <= lu0 - f.u1 <= 4.0 * run.em:
                score = (lu0 - f.u1) * 0.5  # same line, a little further right
            else:
                continue
            if best is None or score < best[0]:
                best = (score, k)
        if best is None:
            continue
        f = found[best[1]]
        taken.add(best[1])
        f.label.extra.update(loads)
        f.label.raw = f"{f.label.raw} {lr.text}"
        f.label.text_ids.extend(i for i in lr.span_ids if i not in f.label.text_ids)
        f.label.bbox = _round_bbox(_union([f.label.bbox, lr.bbox]))
