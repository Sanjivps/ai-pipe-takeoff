"""Pipe materials from the drawings: label tokens, specification rules, levels.

Three sources give a pipe its material, strongest first:

1. **The estimator** (``Pipe.material`` set by hand) - never overridden.
2. **The pipe's own label** when it names a material (``'4"S PVC'``, ``'2"V CI'``,
   ``'1 1/4"CW CU'``, ``'2" CW TYPE L'``, ``'1"G BLK STL SCH 40'``). The label text is
   read from the TextSpans the detector associated with the pipe
   (``DetectedPipe.label_ids``) by :func:`annotate_pipes`, which records it in
   ``DetectedPipe.meta`` (``material_label`` = code, ``material_text`` = label text).
   A label that names only a family (``CU``, ``CI``, ``PVC``) is refined by the project
   specification (or the default catalog) when that names a member of the same family:
   ``3/4" CU`` + "COPPER TUBE ... TYPE L" -> Copper Type L.
3. **Specification rules** (:mod:`app.pipeline.specs`): per system, location (above /
   below grade) and size range, with the sheet / section / paragraph they came from.
4. The default catalog (:mod:`app.takeoff.catalog`).

Location (:func:`pipe_location`): drainage (sanitary, storm, grease / acid waste) on the
lowest floor plan of the project (LEVEL 1 / FIRST FLOOR / GROUND FLOOR, or the basement
when there is one) is *below grade* - under the slab, which is where specifications switch
from cast iron to PVC. A plan titled UNDERGROUND / UNDER SLAB / BELOW GRADE puts every pipe
below grade. Everything else is above grade. Unknown level: above grade (the common case),
said so in the material source.

Pure functions; no database access. :func:`resolve_material` is what the takeoff uses.
"""
from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Optional

import numpy as np
from shapely.geometry import LineString

__all__ = [
    "MATERIALS",
    "Material",
    "annotate_pipes",
    "family_of",
    "level_of",
    "material_code",
    "mark_below_floor",
    "material_name",
    "parse_label_material",
    "parse_material_phrase",
    "pipe_location",
    "resolve_material",
    "stick_length_ft",
]


@dataclass(frozen=True)
class Material:
    code: str
    name: str  # takeoff description, e.g. "Copper Type L (ASTM B88)"
    family: str  # CI | CU | PVC | STEEL | CPVC | PEX | ABS | DI | HDPE | PP
    stick_ft: float  # random length used for sticks / couplings


#: Material vocabulary. Names match :mod:`app.takeoff.catalog` where both exist (so a
#: label-derived Copper Type L groups with the default copper lines). Stick lengths: no-hub
#: cast iron 10 ft (CISPI 301), PVC / copper / CPVC 20 ft, steel 21 ft, ductile iron 18 ft.
MATERIALS: dict[str, Material] = {m.code: m for m in (
    Material("CI_NOHUB", "Cast Iron No-Hub (CISPI 301)", "CI", 10.0),
    Material("CI_HUB", "Cast Iron Hub & Spigot (ASTM A74)", "CI", 10.0),
    Material("CI", "Cast Iron", "CI", 10.0),
    Material("PVC_SCH40", "PVC Sch 40", "PVC", 20.0),
    Material("PVC_SCH80", "PVC Sch 80", "PVC", 20.0),
    Material("PVC_SDR35", "PVC SDR 35", "PVC", 20.0),
    Material("PVC", "PVC", "PVC", 20.0),
    Material("CPVC", "CPVC", "CPVC", 20.0),
    Material("CU_K", "Copper Type K (ASTM B88)", "CU", 20.0),
    Material("CU_L", "Copper Type L (ASTM B88)", "CU", 20.0),
    Material("CU_M", "Copper Type M (ASTM B88)", "CU", 20.0),
    Material("CU_DWV", "Copper DWV (ASTM B306)", "CU", 20.0),
    Material("CU_ACR", "ACR Copper (ASTM B280)", "CU", 20.0),
    Material("CU", "Copper", "CU", 20.0),
    Material("STEEL_SCH40", "Black Steel Sch 40 (ASTM A53)", "STEEL", 21.0),
    Material("STEEL_SCH80", "Black Steel Sch 80 (ASTM A53)", "STEEL", 21.0),
    Material("GALV", "Galvanized Steel Sch 40", "STEEL", 21.0),
    Material("STEEL", "Steel", "STEEL", 21.0),
    Material("PEX", "PEX", "PEX", 20.0),
    Material("ABS", "ABS DWV", "ABS", 20.0),
    Material("DI", "Ductile Iron", "DI", 18.0),
    Material("HDPE", "HDPE", "HDPE", 20.0),
    Material("PP", "Polypropylene", "PP", 20.0),
)}

#: A family's generic code (what a label naming only the family maps to).
_GENERIC = {"CI": "CI", "CU": "CU", "PVC": "PVC", "STEEL": "STEEL"}
_DRAINAGE_SYSTEMS = frozenset({"SAN", "VENT", "STORM"})
_PVC_DWV = "PVC DWV Sch 40"  # catalog name of PVC Sch 40 on drainage


def material_name(code: str, system: Optional[str] = None) -> str:
    """Takeoff name of a material code (PVC Sch 40 on drainage reads 'PVC DWV Sch 40',
    the catalog's name, so label / spec / default lines group together)."""
    if code == "PVC_SCH40" and (system or "").upper() in _DRAINAGE_SYSTEMS:
        return _PVC_DWV
    m = MATERIALS.get(code)
    return m.name if m else code


def material_code(name: Optional[str]) -> Optional[str]:
    """Code of a material name (catalog / label / spec / estimator wording), or ``None``."""
    if not name:
        return None
    s = name.strip()
    for m in MATERIALS.values():
        if m.name.casefold() == s.casefold() or m.code.casefold() == s.casefold():
            return m.code
    if s.casefold() == _PVC_DWV.casefold():
        return "PVC_SCH40"
    return parse_material_phrase(s)


def family_of(code: Optional[str]) -> Optional[str]:
    m = MATERIALS.get(code or "")
    return m.family if m else None


def stick_length_ft(code: Optional[str]) -> Optional[float]:
    m = MATERIALS.get(code or "")
    return m.stick_ft if m else None


# ------------------------------------------------------------------ text -> material

_TOKEN_RE = re.compile(r"[A-Z0-9]+(?:-[A-Z0-9]+)*")


def _words(text: str) -> list[str]:
    s = (text or "").upper().replace("NO HUB", "NO-HUB").replace("NOHUB", "NO-HUB")
    s = re.sub(r"SCH(?:EDULE|ED)?\.?\s*(40|80)", r"SCH\1", s)
    s = re.sub(r"\bSDR\s*-?\s*(\d+)", r"SDR\1", s)
    s = re.sub(r"\bTYPE\s+[\"']?([KLM])[\"']?(?=\W|$)", r"TYPE\1", s)
    s = re.sub(r"\bBLA?C?K\.?\s+(?:STL|STEEL)\b", "BLKSTL", s)
    s = re.sub(r"\bB\.?S\.?\b(?=\s*(?:SCH|PIPE|$))", "BLKSTL", s)
    s = re.sub(r"\bCROSS\s*-?\s*LINKED\s+POLYETHYLENE\b", "PEX", s)
    out: list[str] = []
    for tok in _TOKEN_RE.findall(s):
        out.extend([tok] if tok == "NO-HUB" or "-" not in tok else tok.split("-"))
    return out


def _code_from_words(w: Sequence[str], *, label: bool) -> Optional[str]:
    """The material named by ``w`` (a label core or a spec clause), most specific first."""
    ws = set(w)
    sch80 = "SCH80" in ws
    sch40 = "SCH40" in ws
    if "CPVC" in ws:
        return "CPVC"
    if "PVC" in ws:
        if sch80:
            return "PVC_SCH80"
        if "SDR35" in ws:
            return "PVC_SDR35"
        if sch40 or "DWV" in ws:
            return "PVC_SCH40"
        return "PVC"
    if "PEX" in ws:
        return "PEX"
    if "ABS" in ws:
        return "ABS"
    if "HDPE" in ws or "POLYETHYLENE" in ws:
        return "HDPE"
    if {"DI", "DIP", "DIW"} & ws or ("DUCTILE" in ws and "IRON" in ws):
        return "DI"
    cast_iron = ("CAST" in ws and "IRON" in ws) or bool({"CI", "CISP", "CISPI", "NHCI"} & ws)
    no_hub = bool({"NO-HUB", "NH", "NHCI", "HUBLESS"} & ws)
    if cast_iron or (label and no_hub):
        if no_hub:
            return "CI_NOHUB"
        if ("HUB" in ws and "SPIGOT" in ws) or "SPIGOT" in ws:
            return "CI_HUB"
        return "CI"
    copper = bool({"CU", "COPPER", "CTS"} & ws)
    for t in ("K", "L", "M"):
        if f"TYPE{t}" in ws or (label and copper and t in ws):
            return f"CU_{t}"
    if copper:
        if "ACR" in ws:
            return "CU_ACR"
        if "DWV" in ws:
            return "CU_DWV"
        return "CU"
    if "GALV" in ws or "GALVANIZED" in ws:
        return "GALV"
    steel = bool({"BLKSTL", "STL", "STEEL", "CS"} & ws)
    if steel:
        return "STEEL_SCH80" if sch80 else "STEEL_SCH40" if (sch40 or "BLKSTL" in ws or "BLACK" in ws) else "STEEL"
    if "POLYPROPYLENE" in ws or (label and "PP" in ws):
        return "PP"
    return None


def parse_label_material(text: str) -> Optional[str]:
    """Material code named in a pipe label, e.g. ``'4"S PVC'`` -> ``PVC``,
    ``'2" CW TYPE L'`` -> ``CU_L``, ``'4" SAN NH'`` -> ``CI_NOHUB``; ``None`` if none."""
    return _code_from_words(_words(text), label=True)


#: Words that name a material family in prose (first mention wins: "COPPER TUBE ... WITH
#: CAST IRON VALVES" is copper).
_FAMILY_WORDS: dict[str, str] = {
    "CAST": "CI", "CI": "CI", "CISP": "CI", "CISPI": "CI", "NHCI": "CI", "NO-HUB": "CI", "HUBLESS": "CI",
    "COPPER": "CU", "CU": "CU", "PVC": "PVC", "CPVC": "CPVC", "PEX": "PEX", "ABS": "ABS",
    "STEEL": "STEEL", "STL": "STEEL", "BLKSTL": "STEEL", "GALV": "STEEL", "GALVANIZED": "STEEL",
    "DUCTILE": "DI", "HDPE": "HDPE", "POLYETHYLENE": "HDPE", "POLYPROPYLENE": "PP",
}


def parse_material_phrase(text: str) -> Optional[str]:
    """Material code named in specification prose ('SERVICE WEIGHT CAST IRON SOIL PIPE
    ... NO-HUB' -> ``CI_NOHUB``); the first family mentioned wins, and single letters do
    not count (unlike labels)."""
    words = _words(text)
    first = next((i for i, w in enumerate(words)
                  if _FAMILY_WORDS.get(w) and not (w == "CAST" and "IRON" not in words[i + 1:i + 2])), None)
    if first is None:
        return None
    fam = _FAMILY_WORDS[words[first]]
    keep = [w for w in words if _FAMILY_WORDS.get(w) in (None, fam)]
    if fam != "CI":  # 'NO-HUB COUPLINGS' on a copper line is not cast iron
        keep = [w for w in keep if w not in ("NO-HUB", "NH", "HUBLESS")]
    return _code_from_words(keep, label=False)


# ------------------------------------------------------------------ levels / location

_BELOW_ALL_RE = re.compile(r"\b(UNDER\s*GROUND|UNDER\s*-?\s*SLAB|UNDERSLAB|BELOW\s+(?:GRADE|SLAB)|UNDER\s*FLOOR|"
                           r"FOUNDATION|BURIED)\b")
_LEVEL_RE = re.compile(
    r"\b(?:(?P<base>BASEMENT|CELLAR|LOWER\s+LEVEL|SUB\s*-?\s*BASEMENT)|"
    r"(?:LEVEL|LVL|FLOOR|FLR)\s*(?P<n1>[0-9]{1,2}|ONE|TWO|THREE|FOUR|FIVE)\b|"
    r"(?P<n2>[0-9]{1,2})(?:ST|ND|RD|TH)\s+(?:FLOOR|FLR|LEVEL)|"
    r"(?P<word>FIRST|SECOND|THIRD|FOURTH|FIFTH|GROUND|MAIN)\s+(?:FLOOR|FLR|LEVEL)|"
    r"(?P<roof>ROOF|PENTHOUSE|MEZZANINE))\b"
)
_WORD_N = {"ONE": 1, "TWO": 2, "THREE": 3, "FOUR": 4, "FIVE": 5, "FIRST": 1, "SECOND": 2, "THIRD": 3,
           "FOURTH": 4, "FIFTH": 5, "GROUND": 1, "MAIN": 1}


def level_of(title: Optional[str]) -> Optional[tuple[int, str]]:
    """``(rank, name)`` of the floor a plan title names: basement 0, LEVEL 1 / FIRST FLOOR 1,
    LEVEL 2 2 …, roof / penthouse 99; ``None`` when the title names no level."""
    s = re.sub(r"\s+", " ", (title or "").upper())
    m = _LEVEL_RE.search(s)
    if m is None:
        return None
    if m.group("base"):
        return 0, "BASEMENT"
    if m.group("roof"):
        return 99, m.group("roof")
    raw = m.group("n1") or m.group("n2") or m.group("word")
    n = int(raw) if raw.isdigit() else _WORD_N.get(raw, 1)
    return n, f"LEVEL {n}"


def pipe_location(system: Optional[str], titles: Iterable[Optional[str]],
                  lowest_rank: Optional[int] = 1) -> tuple[Optional[str], str]:
    """``(location, reason)`` for a pipe of ``system`` drawn under ``titles`` (view title
    first, then the sheet title). ``lowest_rank`` is the lowest floor of the project
    (0 with a basement). ``location`` is ``below_grade`` / ``above_grade`` / ``None``."""
    titles = [t for t in titles if t]
    for t in titles:
        if _BELOW_ALL_RE.search(t.upper()):
            return "below_grade", f"plan titled {t!r}"
    level = next((lv for lv in map(level_of, titles) if lv is not None), None)
    if level is None:
        return None, "level not named on the sheet"
    rank, name = level
    sys_code = (system or "").upper()
    if sys_code in ("SAN", "STORM") and lowest_rank is not None and rank <= lowest_rank:
        return "below_grade", f"{_title_case(sys_code)} on {name.title()} (lowest floor: under the slab)"
    return "above_grade", name.title()


def _title_case(code: str) -> str:
    return {"SAN": "Sanitary", "STORM": "Storm"}.get(code, code)


# ------------------------------------------------------------------ detection hook

def annotate_pipes(pipes: Sequence[Any], page: Any) -> int:
    """Record the material each pipe's own label names (``DetectedPipe.meta``):
    ``material_label`` (code) and ``material_text`` (the label as written). Returns the
    number of pipes that got one. Never changes system, size or geometry."""
    texts = {t.id: t for t in getattr(page, "texts", None) or []}
    n = 0
    for pipe in pipes:
        ids = list(getattr(pipe, "label_ids", None) or [])
        if not ids:
            continue
        found: list[tuple[str, str]] = []
        for group in _label_groups(ids, texts):
            text = " ".join(texts[i].text for i in group).strip()
            code = parse_label_material(text)
            if code:
                found.append((code, text))
        if not found:
            continue
        # The most specific code wins (TYPE L over CU); disagreeing families -> keep the first.
        fam = family_of(found[0][0])
        same = [f for f in found if family_of(f[0]) == fam]
        code, text = max(same, key=lambda f: f[0] not in _GENERIC.values())
        extra = getattr(pipe, "meta", None)
        if not isinstance(extra, dict):
            continue
        extra["material_label"] = code
        extra["material_text"] = text
        if len({family_of(f[0]) for f in found}) > 1:
            extra["material_conflict"] = sorted({f[1] for f in found})
        n += 1
    return n


def _label_groups(ids: Sequence[int], texts: Mapping[int, Any]) -> list[list[int]]:
    """Split a pipe's label span ids into labels: spans on one baseline next to each other
    ('4"S' + 'PVC') form one label."""
    spans = [texts[i] for i in ids if i in texts]
    groups: list[list[Any]] = []
    for s in sorted(spans, key=lambda t: (round(t.bbox[1]), t.bbox[0])):
        for g in groups:
            last = g[-1]
            h = max(1.0, min(s.bbox[3] - s.bbox[1], last.bbox[3] - last.bbox[1]))
            same_line = abs((s.bbox[1] + s.bbox[3]) - (last.bbox[1] + last.bbox[3])) / 2 < 0.5 * h
            if same_line and -0.5 * h < s.bbox[0] - last.bbox[2] < 1.5 * h and s.angle == last.angle:
                g.append(s)
                break
        else:
            groups.append([s])
    return [[s.id for s in g] for g in groups]


# ------------------------------------------------------------------ below-floor linetypes

#: A legend line type for pipe under the floor ('WASTE PIPING - BELOW FLOOR', 'VENT BELOW GRADE').
_BELOW_TYPE_RE = re.compile(r"\b(?:BELOW|UNDER)\s*-?\s*(?:THE\s+)?(?:FINISHED\s+)?(?:FLOOR|FLR|GRADE|SLAB)\b|"
                            r"\bUNDER\s*-?\s*(?:GROUND|SLAB)\b|\bUNDERSLAB\b|\bU/[GS]\b|\bBURIED\b")
#: Breaks that differ from the legend's by up to this much (pt, or half the break) match it:
#: the plans and the legend sheet share the linetype's break, not always its dash length.
_GAP_TOL_PT = 0.5
#: A run whose drawn pieces bounded by the pattern's breaks cover this share of it is in that
#: linetype; shorter runs (under about two dashes) take it from a run of it they join.
_DASHED_SHARE = 0.5
_JOIN_PT = 1.0
#: Breaks of the pattern a run must show before it is read as that linetype on its own.
_MIN_BREAKS = 3


def _dashes_of(style: Optional[str]) -> str:
    parts = (style or "").split("|")
    return parts[2].strip() if len(parts) >= 3 else ""


@dataclass(frozen=True)
class _BelowPattern:
    system: str
    style: str
    label: str
    gap: Optional[float]  # loose-dash break (pt); None = the pen's own dash array says it
    #: The longest stretch between two such breaks that is still a dash (pt): a solid run broken
    #: where it crosses other pipes has breaks like the pattern's, but long pieces between them.
    max_dash: float = math.inf


def below_floor_patterns(legend: Any) -> list[_BelowPattern]:
    """The legend's below-floor line types that can be told apart from the same system's other
    line types in the same pen: a dashed sample (a PDF dash array, or loose dashes with a
    regular break) whose above-floor siblings are drawn solid or in another pen."""
    lts = [lt for lt in (getattr(legend, "line_types", None) or []) if getattr(lt, "style", None)]
    out: list[_BelowPattern] = []
    for lt in lts:
        if not _BELOW_TYPE_RE.search((lt.label or "").upper()):
            continue
        siblings = [o for o in lts if o is not lt and o.system == lt.system and not _BELOW_TYPE_RE.search(
            (o.label or "").upper())]
        if _dashes_of(lt.style):  # a real dash array: the pen itself is the pattern
            if any(o.style == lt.style for o in siblings):
                continue
            out.append(_BelowPattern(lt.system, lt.style, lt.label, None))
            continue
        gaps = list(lt.dash_gaps or [])
        if not gaps:
            continue  # solid, or not measured
        gap = sorted(gaps)[len(gaps) // 2]
        same_pen = [o for o in siblings if o.style == lt.style]
        if any(o.dash_gaps is None or any(_gap_match(g, gap) for g in o.dash_gaps) for o in same_pen):
            continue  # an above-floor sibling with the same break (or one not measured): ambiguous
        out.append(_BelowPattern(lt.system, lt.style, lt.label, gap, _max_dash(lt.dash_pieces, gap)))
    return out


#: A plan's dashes may be drawn longer than the legend sample's (another linetype scale), up to
#: this many times its longest piece, or this many breaks long.
_DASH_SCALE = 4.0
_DASH_GAPS = 12.0


def _max_dash(pieces: Optional[Sequence[float]], gap: float) -> float:
    longest = max((float(x) for x in pieces or () if x and math.isfinite(x)), default=0.0)
    return max(_DASH_SCALE * longest, _DASH_GAPS * gap)


def _gap_match(g: float, gap: float) -> bool:
    return abs(g - gap) <= max(_GAP_TOL_PT, 0.5 * gap)


def _run_pieces(pts: Sequence[tuple[float, float]], segs: Sequence[Any]) -> list[tuple[list[float], list[float], float]]:
    """Per leg of a polyline: (drawn pieces, breaks between them, leg length) from the page
    segments lying on it."""
    out = []
    for a, b in zip(pts, pts[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dy)
        if length < 1e-6:
            continue
        ux, uy = dx / length, dy / length
        spans = []
        for s in segs:
            t = []
            for x, y in ((s.x1, s.y1), (s.x2, s.y2)):
                rx, ry = x - a[0], y - a[1]
                if abs(rx * uy - ry * ux) > 0.4:
                    break
                t.append(rx * ux + ry * uy)
            if len(t) == 2 and max(t) >= -0.5 and min(t) <= length + 0.5:
                spans.append((max(0.0, min(t)), min(length, max(t))))
        spans.sort()
        merged: list[list[float]] = []
        for x0, x1 in spans:
            if merged and x0 <= merged[-1][1] + 0.05:
                merged[-1][1] = max(merged[-1][1], x1)
            else:
                merged.append([x0, x1])
        pieces = [m[1] - m[0] for m in merged]
        gaps = [merged[i + 1][0] - merged[i][1] for i in range(len(merged) - 1)]
        out.append((pieces, gaps, length))
    return out


def _dashed_share(legs: list[tuple[list[float], list[float], float]], gap: float,
                  max_dash: float = math.inf) -> tuple[float, int, float]:
    """(share of the run drawn as dashes bounded by the pattern's break, how many such breaks,
    run length). A piece longer than ``max_dash`` is solid pipe, not a dash, and its breaks
    (where it crosses other pipes) are not the pattern's."""
    hit = total = 0.0
    breaks = 0
    for pieces, gaps, length in legs:
        total += length
        dash = [2.0 * gap < p <= max_dash for p in pieces]  # not a dot (dash-dot water lines), not solid
        for i, g in enumerate(gaps):
            if _gap_match(g, gap) and (dash[i] or dash[i + 1]):
                breaks += 1
        for i, p in enumerate(pieces):
            left = i > 0 and _gap_match(gaps[i - 1], gap)
            right = i < len(gaps) and _gap_match(gaps[i], gap)
            if (left or right) and dash[i]:
                hit += p + (gaps[i] if right else 0.0)
    return (hit / total if total > 0 else 0.0), breaks, total


def mark_below_floor(pipes: Sequence[Any], page: Any, legend: Any) -> int:
    """Record ``meta["below_floor"]`` (the legend line type's name) on pipes drawn in a legend
    line type for pipe under the floor (:func:`below_floor_patterns`), new or existing.

    * A pen with a dash array of its own: the pipe's pen is that line type's pen.
    * Loose dashes: the run, measured on the page in its own pen (an existing run is often the
      same line type in a lighter pen), shows the pattern's break at least
      :data:`_MIN_BREAKS` times and is mostly dashes between such breaks.
    * A run too short to show the pattern for sure takes it from a below-floor run of its
      system it joins (a stub off a below-floor main).

    Returns how many pipes were marked."""
    patterns = below_floor_patterns(legend)
    if not patterns or not pipes:
        return 0
    by_pen = {(p.system, p.style): p for p in patterns if p.gap is None}
    loose: dict[str, list[_BelowPattern]] = {}
    for p in patterns:
        if p.gap is not None:
            loose.setdefault(p.system, []).append(p)
    segs_by_style: dict[str, list[Any]] = {}
    if loose:
        for s in getattr(page, "segments", None) or []:
            if not getattr(s, "curve", False):
                segs_by_style.setdefault(s.style, []).append(s)
    boxes: dict[str, np.ndarray] = {}
    found: dict[int, str] = {}
    short: list[int] = []
    for i, pipe in enumerate(pipes):
        system = getattr(pipe, "system", None)
        if len(getattr(pipe, "points", None) or []) < 2:
            continue
        pen = by_pen.get((system, getattr(pipe, "style", None)))
        if pen is not None:
            found[i] = pen.label
            continue
        pats = loose.get(system or "")
        if not pats:
            continue
        pts = [(float(q[0]), float(q[1])) for q in pipe.points]
        x0, x1 = min(q[0] for q in pts) - 1, max(q[0] for q in pts) + 1
        y0, y1 = min(q[1] for q in pts) - 1, max(q[1] for q in pts) + 1
        style = getattr(pipe, "style", None) or ""
        segs = segs_by_style.get(style, [])
        if style not in boxes:
            boxes[style] = np.array([(min(q.x1, q.x2), min(q.y1, q.y2), max(q.x1, q.x2), max(q.y1, q.y2))
                                     for q in segs], dtype=float).reshape(-1, 4)
        b = boxes[style]
        keep = np.flatnonzero((b[:, 0] >= x0) & (b[:, 2] <= x1) & (b[:, 1] >= y0) & (b[:, 3] <= y1))
        near = [segs[k] for k in keep.tolist()]
        legs = _run_pieces(pts, near)
        length = sum(leg[2] for leg in legs)
        most = 0
        for pat in pats:
            share, breaks, _ = _dashed_share(legs, float(pat.gap or 0.0), pat.max_dash)
            most = max(most, breaks)
            if share >= _DASHED_SHARE and breaks >= _MIN_BREAKS:
                found[i] = pat.label
                break
        else:
            if most < _MIN_BREAKS and length < 6.0 * max(float(p.gap or 0.0) for p in pats) + 12.0:
                short.append(i)  # too short to show its pattern for sure
    changed = True
    while changed and short:  # short pieces off below-floor runs of their system
        changed = False
        for i in list(short):
            mine = LineString([tuple(q) for q in pipes[i].points])
            for j, label in list(found.items()):
                if pipes[j].system != pipes[i].system:
                    continue
                if mine.distance(LineString([tuple(q) for q in pipes[j].points])) <= _JOIN_PT:
                    found[i] = label
                    short.remove(i)
                    changed = True
                    break
    for i, label in found.items():
        meta = getattr(pipes[i], "meta", None)
        if isinstance(meta, dict):
            meta["below_floor"] = label
    return len(found)


# ------------------------------------------------------------------ takeoff resolution

@dataclass
class Resolved:
    material: Optional[str]  # name for the takeoff (None = leave to the catalog defaults)
    code: Optional[str]
    source: str  # human-readable basis, e.g. 'Label "4"S PVC"' or 'Spec 22 13 16 2.2 (P3.0)'
    rule_key: Optional[str] = None


def _rule_matches(rule: Mapping[str, Any], system: str, size: Optional[float], location: Optional[str]) -> bool:
    if str(rule.get("system", "")).upper() != system:
        return False
    loc = rule.get("location")
    if loc and loc != (location or "above_grade"):
        return False
    if size is not None:
        lo = float(rule.get("min_size_in") or 0.0)
        hi = float(rule.get("max_size_in") if rule.get("max_size_in") is not None else 99.0)
        if not lo <= size <= hi:
            return False
    return True


def spec_source(rule: Mapping[str, Any]) -> str:
    sec = rule.get("section") or ""
    para = rule.get("paragraph") or ""
    sheet = rule.get("sheet") or ""
    head = " ".join(x for x in (f"Spec {sec}".strip(), para) if x)
    return f"{head} ({sheet})" if sheet else head


def resolve_material(
    system: str,
    size_in: Optional[float],
    location: Optional[str],
    label_code: Optional[str],
    label_text: Optional[str],
    spec_rules: Sequence[Mapping[str, Any]],
    default_material: Optional[str] = None,
) -> Optional[Resolved]:
    """Drawing-derived material of an auto pipe (no estimator material), or ``None`` to let
    the catalog defaults apply. ``spec_rules`` are enabled rule dicts (``system``,
    ``location``, ``min_size_in``, ``max_size_in``, ``material_code``, ``material``,
    ``section``, ``paragraph``, ``sheet``, ``key``), first match wins."""
    sys_code = (system or "UNKNOWN").upper()
    rule = next((r for r in spec_rules if _rule_matches(r, sys_code, size_in, location)), None)
    loc_note = "" if location else ", assumed above grade"
    if label_code:
        code = label_code
        basis = f'Label "{label_text}"' if label_text else "Pipe label"
        if code in _GENERIC.values():  # family only: take the member the spec / catalog names
            fam = family_of(code)
            if rule is not None and family_of(rule.get("material_code")) == fam:
                code = str(rule["material_code"])
                basis += f" + {spec_source(rule)}"
            else:
                dcode = material_code(default_material)
                if dcode and family_of(dcode) == fam and dcode not in _GENERIC.values():
                    code = dcode
                    basis += " + default catalog"
        return Resolved(material_name(code, sys_code), code, basis)
    if rule is not None:
        code = str(rule.get("material_code") or "") or None
        name = str(rule.get("material") or "") or (material_name(code, sys_code) if code else None)
        if not name:
            return None
        return Resolved(name, code, spec_source(rule) + loc_note, rule.get("key"))
    return None
