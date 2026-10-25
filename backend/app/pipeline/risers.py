"""Vertical pipe: riser marks on the plans, floor levels, and floor-to-floor riser runs.

Plumbing plans show where a pipe turns up or down through a floor with a small *riser
circle*, usually with a tag and a note next to it (``WS-1`` / ``4"S UP``, ``VS-1`` /
``3"V UP TO ROOF (VTR)``, ``1 1/4"CW DN``). A riser diagram (or a section) gives the floor
elevations (``LEVEL 2 FF EL 14'-0"``). The vertical pipe between floors is never drawn to
scale on a plan, so it is counted from these facts:

* :func:`find_riser_marks` (per plan sheet, pure): every riser note next to a riser circle
  becomes a ``riser`` mark (a :class:`~app.pipeline.types.DetectedFitting` of type
  ``riser`` with ``meta.riser``): its tag, note, direction (up / down / both), whether the
  plan pipe *turns* vertical there (a pipe ends at the circle) or the riser only *passes*
  through the level (a lone circle), the level of the plan, and the pipe system and size
  (from the note's label, else from the pipe that turns there).
* :func:`find_levels` (any sheet, pure): floor names with their elevations as printed,
  e.g. on a riser diagram or a building section.
* :func:`riser_runs` (project level, pure): groups the marks of one riser across the level
  plans (same tag; untagged marks at the same place on adjacent levels), works out its
  bottom and top level from the marks (a turn up starts it, a turn down ends it, a pass or
  ``UP TO ROOF`` / ``VTR`` carries it on) and measures it floor to floor from the level
  elevations (drawings, or the project settings with a warning). Isometric riser diagrams
  are NTS reference views: their pipe is never measured, so nothing is counted twice.

Level names are compared in a canonical form (:func:`level_name`): ``LEVEL 2``,
``SECOND FLOOR``, ``2ND FLOOR`` and ``FLOOR 2`` are all ``LEVEL 2``; ``ROOF``,
``BASEMENT``, ``MEZZANINE`` and ``PENTHOUSE`` keep their names.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Optional, Sequence

import numpy as np

from app.pipeline import labels as label_parser
from app.pipeline.iso_risers import leader_ends
from app.pipeline.pipe_graph import find_circles
from app.pipeline.types import BBox, DetectedFitting, DetectedPipe, PageData, SheetMeta, TextSpan, View
from app.systems import SYSTEMS

__all__ = [
    "Level",
    "RiserMark",
    "RiserRun",
    "find_diagram_labels",
    "find_levels",
    "find_riser_marks",
    "format_elevation",
    "level_in_title",
    "level_name",
    "parse_elevation",
    "resolve_levels",
    "riser_runs",
]

RISER = "riser"

# ============================================================================ levels

_ORDINALS = {
    "FIRST": 1, "SECOND": 2, "THIRD": 3, "FOURTH": 4, "FIFTH": 5, "SIXTH": 6, "SEVENTH": 7, "EIGHTH": 8,
    "NINTH": 9, "TENTH": 10, "ELEVENTH": 11, "TWELFTH": 12, "GROUND": 1,
}
_NUMBERED_RE = re.compile(
    r"\b(?:LEVEL|LVL|FLOOR|FLR|STORY)\s*[-#.]?\s*(?P<n>\d{1,2})\b"
    r"|\b(?P<ord>FIRST|SECOND|THIRD|FOURTH|FIFTH|SIXTH|SEVENTH|EIGHTH|NINTH|TENTH|ELEVENTH|TWELFTH|GROUND)"
    r"\s+(?:FLOOR|FLR|LEVEL|STORY)\b"
    r"|\b(?P<num>\d{1,2})(?:ST|ND|RD|TH)\s+(?:FLOOR|FLR|LEVEL|STORY)\b"
)
_NAMED_RE = re.compile(
    r"\b(?P<roof>(?:HIGH |LOW |MAIN )?ROOF)\b|\b(?P<base>BASEMENT|CELLAR|LOWER LEVEL)\b|\b(?P<mezz>MEZZANINE|MEZZ)\b"
    r"|\b(?P<pent>PENTHOUSE)\b"
)
# Elevation: EL 14'-0", EL. +114'-6", ELEV: 100'-0", EL 14.5', ELEVATION 100.00
_ELEV_RE = re.compile(
    r"\bEL(?:EV(?:ATION)?)?\b\.?\s*[:=]?\s*(?P<sign>[+\-])?\s*(?P<ft>\d{1,4}(?:\.\d+)?)\s*(?:'|’|FT\b)\s*-?\s*"
    r"(?:(?P<inch>\d{1,2})(?:\s+(?P<fn>\d)\s*/\s*(?P<fd>\d{1,2}))?\s*(?:\"|”|''|IN\b)?)?"
)
#: A level line is part of a paragraph when it is longer than this (notes mention levels).
_MAX_LEVEL_LINE_CHARS = 48


def level_name(text: Optional[str]) -> Optional[str]:
    """Canonical level name in ``text`` ('SECOND FLOOR PLAN' -> 'LEVEL 2'), or None."""
    if not text:
        return None
    s = " ".join(str(text).upper().replace("_", " ").split())
    m = _NUMBERED_RE.search(s)
    if m:
        n = int(m.group("n") or m.group("num") or _ORDINALS.get(m.group("ord") or "", 0))
        if n > 0:
            return f"LEVEL {n}"
    m = _NAMED_RE.search(s)
    if m:
        if m.group("roof"):
            return "ROOF"
        if m.group("base"):
            return "BASEMENT"
        if m.group("mezz"):
            return "MEZZANINE"
        return "PENTHOUSE"
    return None


def level_in_title(title: Optional[str]) -> Optional[str]:
    """The level a plan title names ('PLUMBING PLAN - LEVEL 1', 'SECOND FLOOR PLAN')."""
    return level_name(title)


def parse_elevation(text: str) -> Optional[float]:
    """Feet of the first elevation in ``text`` ('FF EL 14'-0"' -> 14.0), or None."""
    m = _ELEV_RE.search(" ".join(str(text).upper().split()))
    if not m:
        return None
    try:
        ft = float(m.group("ft"))
        inch = float(m.group("inch") or 0.0)
        if m.group("fn") and m.group("fd") and float(m.group("fd")) > 0:
            inch += float(m.group("fn")) / float(m.group("fd"))
    except (TypeError, ValueError):
        return None
    if inch >= 12.0:
        return None
    value = ft + inch / 12.0
    return -value if m.group("sign") == "-" else value


def format_elevation(ft: Optional[float]) -> str:
    """14.0 -> 14'-0"; -2.5 -> -2'-6"."""
    if ft is None or not math.isfinite(ft):
        return "?"
    sign = "-" if ft < 0 else ""
    total = round(abs(ft) * 12.0)
    return f"{sign}{total // 12}'-{total % 12}\""


#: Words kept in capitals when a level name is display-cased (frontend ``displayTitle``).
_KEEP_UPPER = frozenset({"MEP", "HVAC", "NTS", "PVC", "CPVC", "DWV", "ABS", "PEX", "ADA", "WC", "CW", "HW", "HWR",
                         "SAN", "RD", "OD", "ID", "FF", "EL", "II", "III", "IV"})
_SMALL_WORDS = frozenset({"a", "an", "and", "as", "at", "by", "for", "in", "of", "on", "or", "the", "to", "with"})


def display_level(name: Optional[str]) -> str:
    """A level name as the drawing prints it ('LEVEL 1', 'ROOF', 'SECOND FLOOR') in the
    title case the app shows drawing text in ('Level 1', 'Roof', 'Second Floor'); codes with
    digits ('2ND', 'L1') and trade abbreviations stay as written, and a name typed with lower
    case letters is kept."""
    text = (name or "").strip()
    if not text or re.search(r"[a-z]", text):
        return text
    out: list[str] = []
    first = True
    for part in re.split(r"(\s+|/|\(|\))", text):
        if not re.search(r"[A-Z0-9]", part):
            out.append(part)
            continue
        if re.search(r"\d", part) or not re.fullmatch(r"[A-Z][A-Z']*", part) or part in _KEEP_UPPER:
            out.append(part)
        elif not first and part.lower() in _SMALL_WORDS:
            out.append(part.lower())
        else:
            out.append(part[:1] + part[1:].lower())
        first = False
    return "".join(out)


@dataclass
class _Line:
    text: str
    bbox: BBox
    size: float
    ids: list[int]


def text_lines(texts: Sequence[TextSpan]) -> list[_Line]:
    """Horizontal text spans merged into lines (same baseline, small gaps)."""
    spans = [t for t in texts if t.text and t.text.strip() and abs(float(t.angle or 0.0)) < 3.0]
    spans.sort(key=lambda t: ((t.bbox[1] + t.bbox[3]) / 2.0, t.bbox[0]))
    lines: list[_Line] = []
    open_: list[_Line] = []
    for t in spans:
        h = max(0.5, float(t.size or (t.bbox[3] - t.bbox[1])))
        cy = (t.bbox[1] + t.bbox[3]) / 2.0
        best = None
        for ln in open_:
            lcy = (ln.bbox[1] + ln.bbox[3]) / 2.0
            gap = t.bbox[0] - ln.bbox[2]
            if abs(lcy - cy) <= 0.35 * max(h, ln.size) and -0.5 * h <= gap <= 1.2 * h and abs(ln.size - h) <= 0.35 * h:
                best = ln
                break
        if best is None:
            ln = _Line(t.text.strip(), tuple(t.bbox), h, [t.id])  # type: ignore[arg-type]
            lines.append(ln)
            open_.append(ln)
            open_ = [o for o in open_ if (o.bbox[3] + o.size) >= t.bbox[1]]
            continue
        sep = "" if t.bbox[0] - best.bbox[2] < 0.15 * h else " "
        best.text = f"{best.text}{sep}{t.text.strip()}"
        best.bbox = (min(best.bbox[0], t.bbox[0]), min(best.bbox[1], t.bbox[1]),
                     max(best.bbox[2], t.bbox[2]), max(best.bbox[3], t.bbox[3]))
        best.ids.append(t.id)
    return lines


def find_levels(page: PageData) -> list[dict[str, Any]]:
    """Floor levels printed with their elevation on ``page`` (riser diagrams, sections).

    A line like ``LEVEL 2 FF EL 14'-0"`` (or a level name with ``EL 114'-0"`` on the line
    just below or above it) gives ``{"name": "LEVEL 2", "elevation_ft": 14.0, "text": ...,
    "bbox": [...]}``. Sentences in notes are ignored. One entry per level name (the first).
    """
    lines = text_lines(page.texts)
    out: dict[str, dict[str, Any]] = {}
    named: list[tuple[_Line, str]] = []
    elevs: list[tuple[_Line, float]] = []
    for ln in lines:
        if len(ln.text) > _MAX_LEVEL_LINE_CHARS:
            continue
        name = level_name(ln.text)
        el = parse_elevation(ln.text)
        if name and el is not None:
            out.setdefault(name, {"name": name, "elevation_ft": round(el, 4), "text": ln.text,
                                  "bbox": [round(v, 2) for v in ln.bbox]})
        elif name:
            named.append((ln, name))
        elif el is not None:
            elevs.append((ln, el))
    for ln, name in named:  # 'LEVEL 2' over 'EL 114'-0"'
        if name in out:
            continue
        best = None
        for el_ln, el in elevs:
            dy = min(abs(el_ln.bbox[1] - ln.bbox[3]), abs(ln.bbox[1] - el_ln.bbox[3]))
            overlap = min(ln.bbox[2], el_ln.bbox[2]) - max(ln.bbox[0], el_ln.bbox[0])
            if dy <= 1.6 * max(ln.size, el_ln.size) and overlap > -0.5 * ln.size:
                if best is None or dy < best[0]:
                    best = (dy, el_ln, el)
        if best is not None:
            _, el_ln, el = best
            bb = (min(ln.bbox[0], el_ln.bbox[0]), min(ln.bbox[1], el_ln.bbox[1]),
                  max(ln.bbox[2], el_ln.bbox[2]), max(ln.bbox[3], el_ln.bbox[3]))
            out[name] = {"name": name, "elevation_ft": round(el, 4), "text": f"{ln.text} {el_ln.text}",
                         "bbox": [round(v, 2) for v in bb]}
    return list(out.values())


def find_diagram_labels(page: PageData, levels: Optional[Sequence[Mapping[str, Any]]] = None) -> dict[str, str]:
    """Riser tag -> the pipe label written next to it, on a riser diagram (a sheet with two
    or more floor levels): ``{"WS-1": '4"S CI'}``. Only labels naming a size are kept; the
    takeoff takes a riser's material from them (``app.takeoff.vertical``)."""
    levels = find_levels(page) if levels is None else levels
    if len(levels or []) < 2:
        return {}
    em = _text_height(page)
    tags = [t for t in page.texts if t.text and _TAG_RE.match(t.text.strip().upper().replace(" ", ""))]
    cands = []
    for t in page.texts:
        if not t.text or len(t.text) > 24:
            continue
        try:
            lab = label_parser.parse_pipe_label(t.text)
        except Exception:  # noqa: BLE001
            lab = None
        if lab is not None and lab.size_in:
            cands.append(t)
    out: dict[str, str] = {}
    for tag in tags:
        best = None
        for c in cands:
            d = _bbox_dist(tag.bbox, _center(c.bbox))
            if d <= 8.0 * em and (best is None or d < best[0]):
                best = (d, c)
        if best is not None:
            out.setdefault(tag.text.strip().upper().replace(" ", ""), best[1].text.strip())
    return out


# ============================================================================ marks

_NOTE_RE = re.compile(r"(?<![A-Z0-9])(?:UP|DN|DOWN|DWN|VTR|V\.T\.R\.?)(?![A-Z0-9])")
_ROOF_RE = re.compile(r"\bROOF\b|(?<![A-Z0-9])V\.?T\.?R\.?(?![A-Z0-9])")
_UP_RE = re.compile(r"(?<![A-Z0-9])UP(?![A-Z0-9])|(?<![A-Z0-9])V\.?T\.?R\.?(?![A-Z0-9])")
_DOWN_RE = re.compile(r"(?<![A-Z0-9])(?:DN|DOWN|DWN)(?![A-Z0-9])")
_TAG_RE = re.compile(r"^[A-Z]{1,4}-?\d{1,3}[A-Z]?$")
#: A riser note is a short annotation, not a sentence of the notes.
MAX_NOTE_CHARS = 40
MAX_NOTE_WORDS = 8
#: Search radius for the riser circle around a note, in text heights.
CIRCLE_SEARCH_EM = 12.0
#: Riser circle radius range, in text heights.
CIRCLE_R_EM = (0.2, 1.3)


def _center(b: Sequence[float]) -> tuple[float, float]:
    return ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)


def _bbox_dist(b: Sequence[float], p: Sequence[float]) -> float:
    dx = max(b[0] - p[0], 0.0, p[0] - b[2])
    dy = max(b[1] - p[1], 0.0, p[1] - b[3])
    return math.hypot(dx, dy)


def _union(a: Sequence[float], b: Sequence[float]) -> BBox:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def view_at(views: Sequence[View], x: float, y: float) -> Optional[View]:
    """Smallest view containing the point (views may nest)."""
    best = None
    for v in views or []:
        b = v.bbox
        if b[0] <= x <= b[2] and b[1] <= y <= b[3]:
            area = (b[2] - b[0]) * (b[3] - b[1])
            if best is None or area < best[0]:
                best = (area, v)
    return best[1] if best else None


def _measurable(v: Optional[View]) -> bool:
    """Riser marks are read on plan views only (not riser diagrams, details or legends)."""
    if v is None:
        return True
    if v.kind != "plan":
        return False
    return not getattr(v.scale, "nts", False)


def direction_of(note: str) -> Optional[str]:
    s = note.upper()
    up, down = bool(_UP_RE.search(s)), bool(_DOWN_RE.search(s))
    if up and down:
        return "both"
    return "up" if up else "down" if down else None


def _note_label(note: str) -> Optional[Any]:
    """Size / system / material written in a riser note ('4"S UP', '3"V UP TO ROOF (VTR)')."""
    s = re.sub(r"\(\s*V\.?T\.?R\.?\s*\)", " ", note.upper())
    s = re.sub(r"\([^()0-9]*\)", " ", s)  # '(UP)', '(ON ROOF)': direction words, not the label
    s = re.sub(r"\b(?:UP|DN|DOWN|DWN)\s+(?:TO|THRU|THROUGH)\s+(?:ROOF|ABOVE|BELOW|LEVEL\s*\d+|FLOOR)\b", " ", s)
    s = " ".join(s.split())
    for cand in (s, re.sub(r"(?<![A-Z0-9])(?:UP|DN|DOWN|DWN|VTR)(?![A-Z0-9])", " ", s)):
        try:
            lab = label_parser.parse_pipe_label(" ".join(cand.split()))
        except Exception:  # noqa: BLE001 - a parser bug must not lose the mark
            lab = None
        if lab is not None and lab.size_in:
            return lab
    return None


def _text_height(page: PageData) -> float:
    sizes = [float(t.size) for t in page.texts if t.size and 0.5 <= t.size <= 72.0]
    return float(np.median(sizes)) if sizes else 6.0


def _is_paragraph(ln: _Line, lines: Sequence[_Line]) -> bool:
    """A short line that belongs to a wrapped sentence (a long line right above / below)."""
    for o in lines:
        if o is ln or len(o.text) <= MAX_NOTE_CHARS:
            continue
        dy = min(abs(o.bbox[1] - ln.bbox[3]), abs(ln.bbox[1] - o.bbox[3]))
        if dy <= 0.8 * ln.size and abs(o.bbox[0] - ln.bbox[0]) <= 2.0 * ln.size:
            return True
    return False


def _leader_target(page: PageData, block: BBox, circles: Sequence[Any], em: float) -> Optional[int]:
    """Index of the circle a leader from the note block points at (a polyline of up to three
    segments), if any."""
    best = None
    for bx, by in leader_ends(page, block, em):
        for i, c in enumerate(circles):
            d = math.hypot(bx - c.cx, by - c.cy)
            if d <= c.r + 0.6 * em and _bbox_dist(block, (c.cx, c.cy)) > c.r + 0.5 * em:
                if best is None or d < best[0]:
                    best = (d, i)
    return best[1] if best else None


def _plain_circle(page: PageData, c: Any) -> bool:
    """A riser circle is empty: no text inside (a keyed-note, detail or section bubble) and no
    straight line across its centre (a section cut's diameter line)."""
    for t in page.texts:
        b = t.bbox
        if t.text and t.text.strip() and math.hypot((b[0] + b[2]) / 2 - c.cx, (b[1] + b[3]) / 2 - c.cy) < 0.8 * c.r:
            return False
    r2 = (1.2 * c.r) ** 2
    for s in page.segments:
        if s.curve or s.path_id == c.path_id:
            continue
        if (min(s.x1, s.x2) > c.cx + c.r or max(s.x1, s.x2) < c.cx - c.r or min(s.y1, s.y2) > c.cy + c.r
                or max(s.y1, s.y2) < c.cy - c.r):
            continue
        if (s.x1 - c.cx) ** 2 + (s.y1 - c.cy) ** 2 > r2 or (s.x2 - c.cx) ** 2 + (s.y2 - c.cy) ** 2 > r2:
            continue  # a pipe ending at the circle, or running past it: not inside
        if math.hypot(s.x2 - s.x1, s.y2 - s.y1) >= 1.4 * c.r and _seg_point_dist((c.cx, c.cy), s) <= 0.25 * c.r:
            return False
    return True


def _seg_point_dist(p: Sequence[float], s: Any) -> float:
    dx, dy = s.x2 - s.x1, s.y2 - s.y1
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - s.x1) * dx + (p[1] - s.y1) * dy) / L2))
    return math.hypot(p[0] - (s.x1 + t * dx), p[1] - (s.y1 + t * dy))


def _near_pipe(pipes: Sequence[DetectedPipe], c: Any, reach: float) -> bool:
    for p in pipes:
        for a, b in zip(p.points, p.points[1:]):
            dx, dy = b[0] - a[0], b[1] - a[1]
            L2 = dx * dx + dy * dy
            t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((c.cx - a[0]) * dx + (c.cy - a[1]) * dy) / L2))
            if math.hypot(c.cx - (a[0] + t * dx), c.cy - (a[1] + t * dy)) <= reach:
                return True
    return False


@dataclass
class _Cand:
    line: _Line
    tag: Optional[_Line]
    block: BBox


def find_riser_marks(
    page: PageData,
    views: Sequence[View],
    pipes: Sequence[DetectedPipe],
    meta: Optional[SheetMeta] = None,
) -> list[DetectedFitting]:
    """Riser marks on the plan views of ``page`` (see the module docstring).

    Each mark is a ``riser`` :class:`DetectedFitting` at the riser circle's centre with
    ``meta = {"tag", "riser": {"note", "direction", "kind", "level", "roof"}, "detector": "riser"}``.
    A note needs a riser circle within reach (a leader pointing at it, else the nearest);
    notes in riser diagrams, details and legends are ignored.
    """
    em = _text_height(page)
    lines = text_lines(page.texts)
    tags = [ln for ln in lines if _TAG_RE.match(ln.text.replace(" ", ""))]
    cands: list[_Cand] = []
    for ln in lines:
        s = ln.text.upper()
        if not _NOTE_RE.search(s) or len(s) > MAX_NOTE_CHARS or len(s.split()) > MAX_NOTE_WORDS:
            continue
        if _TAG_RE.match(s.replace(" ", "")) or _is_paragraph(ln, lines):
            continue
        tag = None
        for t in tags:  # the tag sits right above / below / beside the note
            dy = min(abs(t.bbox[3] - ln.bbox[1]), abs(ln.bbox[3] - t.bbox[1]))
            same_row = abs(_center(t.bbox)[1] - _center(ln.bbox)[1]) <= 0.5 * ln.size
            near_x = min(abs(t.bbox[0] - ln.bbox[0]), abs(t.bbox[2] - ln.bbox[2])) <= 3.0 * ln.size
            beside = same_row and -0.3 * ln.size <= min(abs(t.bbox[0] - ln.bbox[2]), abs(ln.bbox[0] - t.bbox[2])) <= 1.5 * ln.size
            if (dy <= 0.9 * max(t.size, ln.size) and near_x) or beside:
                if tag is None or _bbox_dist(ln.bbox, _center(t.bbox)) < _bbox_dist(ln.bbox, _center(tag.bbox)):
                    tag = t
        block = _union(ln.bbox, tag.bbox) if tag is not None else ln.bbox
        cands.append(_Cand(ln, tag, block))
    if not cands:
        return []

    circles = [c for c in find_circles(page, CIRCLE_R_EM[0] * em, CIRCLE_R_EM[1] * em)
               if page.paths[c.path_id].fill is None and _plain_circle(page, c)] if page.paths else []
    if not circles:
        return []
    ends = [(p, pt) for p in pipes for pt in (p.points[0], p.points[-1])] if pipes else []
    level_of_sheet = level_in_title(meta.title if meta else None)
    used: set[int] = set()
    out: list[DetectedFitting] = []
    for cand in sorted(cands, key=lambda c: c.block[1]):
        target = _leader_target(page, cand.block, circles, em)
        if target is None or target in used:
            best = None
            for i, c in enumerate(circles):
                if i in used:
                    continue
                d = _bbox_dist(cand.block, (c.cx, c.cy))
                if d <= CIRCLE_SEARCH_EM * em and (best is None or d < best[0]):
                    best = (d, i)
            target = best[1] if best else None
        if target is None:
            continue
        c = circles[target]
        v = view_at(views, c.cx, c.cy)
        if not _measurable(v):
            continue
        if v is not None and not any(p.view_id == v.id for p in pipes or []):
            continue  # a view without piping (a duct or architectural plan): no riser there
        if cand.tag is None and not _near_pipe(pipes or [], c, c.r + 1.0 * em):
            continue  # an untagged note's circle must sit on piping (not a duct riser or a bubble)
        used.add(target)
        note = cand.line.text.strip()
        turning = [p for p, pt in ends if math.hypot(pt[0] - c.cx, pt[1] - c.cy) <= c.r + 0.5 * em]
        lab = _note_label(note)
        system = lab.system if lab is not None and lab.system in SYSTEMS else None
        size = lab.size_in if lab is not None else None
        pipe = max(turning, key=lambda p: (p.size_in or 0.0)) if turning else None
        if pipe is not None:
            system = system or (pipe.system if pipe.system in SYSTEMS else None)
            size = size or pipe.size_in
        level = level_in_title(v.title if v is not None else None) or level_of_sheet
        material = (lab.extra or {}).get("material") if lab is not None else None
        out.append(DetectedFitting(
            x=round(c.cx, 3), y=round(c.cy, 3), type=RISER, system=system or "UNKNOWN", size_in=size,
            view_id=v.id if v is not None else None,
            confidence=0.9 if (cand.tag is not None and lab is not None) else 0.75,
            existing=bool(lab.existing) if lab is not None else bool(pipe.existing) if pipe is not None else False,
            meta={
                "tag": cand.tag.text.replace(" ", "") if cand.tag is not None else None,
                "detector": "riser",
                "riser": {
                    "note": note,
                    "direction": direction_of(note),
                    "kind": "turn" if turning else "pass",
                    "level": level,
                    "roof": bool(_ROOF_RE.search(note.upper())),
                    **({"material": material} if material else {}),
                },
            },
        ))
    return out


# ============================================================================ runs

@dataclass
class Level:
    name: str
    elevation_ft: float
    source: str = "drawing"  # drawing | settings | typical
    text: Optional[str] = None
    sheet: Optional[str] = None  # sheet label the elevation was read on


@dataclass
class RiserMark:
    """One riser mark as the project-level step sees it (a stored ``riser`` fitting)."""

    id: str
    sheet_id: str
    sheet_label: str
    x: float
    y: float
    tag: Optional[str] = None
    level: Optional[str] = None
    direction: Optional[str] = None  # up | down | both | None
    kind: str = "turn"  # turn | pass
    roof: bool = False
    system: str = "UNKNOWN"
    size_in: Optional[float] = None
    existing: bool = False
    material: Optional[str] = None
    page_size: tuple[float, float] = (0.0, 0.0)
    #: Estimator overrides (inspector): bottom / top level names, or a vertical length in ft.
    bottom_level: Optional[str] = None
    top_level: Optional[str] = None
    length_ft: Optional[float] = None


@dataclass
class RiserRun:
    """One riser (all its marks) measured floor to floor."""

    key: str
    tag: Optional[str]
    system: str
    size_in: Optional[float]
    existing: bool
    material: Optional[str]
    bottom_level: Optional[str]
    top_level: Optional[str]
    bottom_elevation_ft: Optional[float]
    top_elevation_ft: Optional[float]
    vertical_ft: Optional[float]  # None = cannot be measured (see ``problem``)
    basis: str
    problem: Optional[str] = None
    mark_ids: list[str] = field(default_factory=list)
    sheets: list[str] = field(default_factory=list)
    levels: list[str] = field(default_factory=list)  # levels with a mark


def resolve_levels(
    sheet_levels: Iterable[tuple[str, Mapping[str, Any]]],
    settings_levels: Iterable[Mapping[str, Any]] = (),
    typical_height_ft: Optional[float] = None,
) -> tuple[dict[str, Level], list[str]]:
    """Level elevations for the project: ``{canonical name: Level}`` and warnings.

    ``sheet_levels``: (sheet label, {name, elevation_ft, text}) read on the drawings.
    ``settings_levels``: the project's own list ({name, elevation_ft}); it wins over the
    drawings. ``typical_height_ft`` fills numbered levels neither gives (LEVEL n at
    (n - k) x height from LEVEL k, the nearest numbered level with an elevation; LEVEL 1 = 0
    when none has one, or one height above a BASEMENT at or above 0; ROOF one height above
    the top level) — with a warning.
    """
    warnings: list[str] = []
    seen: dict[str, Counter] = defaultdict(Counter)
    first: dict[tuple[str, float], tuple[str, Optional[str]]] = {}
    for sheet, d in sheet_levels:
        name = level_name(d.get("name")) if d else None
        try:
            el = float(d.get("elevation_ft"))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        if not name or not math.isfinite(el):
            continue
        el = round(el, 3)
        seen[name][el] += 1
        first.setdefault((name, el), (sheet, d.get("text")))
    out: dict[str, Level] = {}
    for name, counts in seen.items():
        (el, _), *rest = counts.most_common()
        sheet, text = first[(name, el)]
        out[name] = Level(name, el, "drawing", text, sheet)
        if rest:
            others = ", ".join(format_elevation(v) for v, _ in rest)
            warnings.append(f"{name} is printed at more than one elevation ({format_elevation(el)} used; also "
                            f"{others}). Check it and enter the right one in Settings.")
    for d in settings_levels or ():
        name = level_name(d.get("name")) or (str(d.get("name") or "").strip().upper() or None)
        try:
            el = float(d.get("elevation_ft"))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        if name and math.isfinite(el):
            out[name] = Level(name, round(el, 3), "settings")
    if typical_height_ft and typical_height_ft > 0:
        out["__typical__"] = Level("__typical__", float(typical_height_ft), "typical")
    return out, warnings


def _numbered(name: str) -> Optional[int]:
    m = re.fullmatch(r"LEVEL (\d+)", name or "")
    return int(m.group(1)) if m else None


def _with_typical(levels: Mapping[str, Level], wanted: Iterable[str]) -> dict[str, Level]:
    """Fill numbered levels (and the roof) from the typical floor height, when one is set."""
    out = {k: v for k, v in levels.items() if k != "__typical__"}
    typ = levels.get("__typical__")
    if typ is None:
        return out
    h = typ.elevation_ft
    # Anchor each missing numbered level on the nearest numbered level with an elevation
    # (drawings or Settings), so a set drawn to another datum (LEVEL 2 at 114'-0") is not
    # filled from LEVEL 1 = 0. With none known, LEVEL 1 sits one height above a known
    # BASEMENT that is at or above 0, else at 0.
    anchors = {n: lv.elevation_ft for k, lv in out.items() if (n := _numbered(k)) is not None}
    base_el = 0.0
    basement = out.get("BASEMENT")
    if basement is not None and basement.elevation_ft >= 0.0:
        base_el = basement.elevation_ft + h
    nums = [n for n in (_numbered(w) for w in [*wanted, *out]) if n is not None]
    for n in sorted(set(nums)):
        if f"LEVEL {n}" in out:
            continue
        if anchors:
            k = min(anchors, key=lambda a: (abs(a - n), a > n))  # nearest known level, the lower one on a tie
            el = anchors[k] + (n - k) * h
        else:
            el = base_el + (n - 1) * h
        out[f"LEVEL {n}"] = Level(f"LEVEL {n}", round(el, 3), "typical")
    if "ROOF" in set(wanted) and "ROOF" not in out and nums:
        top = max(nums)
        out["ROOF"] = Level("ROOF", round(out[f"LEVEL {top}"].elevation_ft + h, 3), "typical")
    return out


def _norm_tag(tag: Optional[str]) -> Optional[str]:
    t = re.sub(r"[\s\-_.]+", "", (tag or "").upper())
    return t or None


def _group(marks: Sequence[RiserMark]) -> list[list[RiserMark]]:
    """Marks of one riser: same tag; untagged marks join one at the same place on an
    adjacent level of a same-size sheet with the same system and size, else stand alone."""
    tagged: dict[str, list[RiserMark]] = defaultdict(list)
    loose: list[RiserMark] = []
    for m in marks:
        t = _norm_tag(m.tag)
        if t:
            tagged[t].append(m)
        else:
            loose.append(m)
    groups = list(tagged.values())
    taken: set[int] = set()
    for i, a in enumerate(loose):
        if i in taken:
            continue
        g = [a]
        taken.add(i)
        for j, b in enumerate(loose):
            if j in taken or not any(_same_place(m, b) for m in g):
                continue
            g.append(b)
            taken.add(j)
        groups.append(g)
    return groups


def _same_place(a: RiserMark, b: RiserMark) -> bool:
    if a.level is None or b.level is None or a.level == b.level:
        return False
    if a.system != b.system or (a.size_in or 0) != (b.size_in or 0):
        return False
    if max(abs(a.page_size[0] - b.page_size[0]), abs(a.page_size[1] - b.page_size[1])) > 2.0:
        return False
    diag = math.hypot(*a.page_size) or 1000.0
    return math.hypot(a.x - b.x, a.y - b.y) <= 0.01 * diag


def _majority(values: Iterable[Any]) -> Any:
    vals = [v for v in values if v not in (None, "", "UNKNOWN")]
    return Counter(vals).most_common(1)[0][0] if vals else None


def riser_runs(marks: Sequence[RiserMark], levels: Mapping[str, Level]) -> tuple[list[RiserRun], list[str]]:
    """Group riser marks into risers and measure each floor to floor.

    Returns the runs (including ones that cannot be measured, with ``problem`` set) and
    plain-English warnings for the estimator.
    """
    warnings: list[str] = []
    groups = _group(marks)
    wanted = {m.level for m in marks if m.level} | ({"ROOF"} if any(m.roof for m in marks) else set())
    known = _with_typical(levels, wanted)
    order = sorted(known.values(), key=lambda lv: lv.elevation_ft)
    names = [lv.name for lv in order]
    runs: list[RiserRun] = []
    for g in groups:
        g = sorted(g, key=lambda m: (m.sheet_label, m.y, m.x))
        tag = next((m.tag for m in g if m.tag), None)
        system = _majority(m.system for m in g) or "UNKNOWN"
        size = _majority(m.size_in for m in g)
        material = _majority(m.material for m in g)
        mark_levels = sorted({m.level for m in g if m.level}, key=lambda n: names.index(n) if n in names else -1)
        run = RiserRun(
            key=_norm_tag(tag) or f"{g[0].sheet_id}:{g[0].id}", tag=tag, system=system, size_in=size,
            existing=all(m.existing for m in g), material=material, bottom_level=None, top_level=None,
            bottom_elevation_ft=None, top_elevation_ft=None, vertical_ft=None, basis="",
            mark_ids=[m.id for m in g], sheets=sorted({m.sheet_label for m in g}), levels=mark_levels,
        )
        runs.append(run)
        who = f"Riser {tag}" if tag else f"The riser on {g[0].sheet_label}"
        # the takeoff line already says riser: the basis names it by its tag
        which = tag if tag else f"Riser on {g[0].sheet_label}"
        override = next((m for m in g if m.length_ft is not None and m.length_ft >= 0), None)
        if override is not None:
            run.vertical_ft = round(float(override.length_ft), 2)  # type: ignore[arg-type]
            run.basis = f"{which}: {run.vertical_ft:g} LF entered by the estimator"
            continue
        missing = [m.level for m in g if m.level and m.level not in names]
        if any(m.level is None for m in g):
            run.problem = "no level"
            warnings.append(f"{who} is on a plan whose floor level is not known. Select the riser on the drawing "
                            "and set its level in the panel on the right to count its vertical pipe.")
            continue
        if missing:
            run.problem = "no elevation"
            warnings.append(f"{who}: {', '.join(sorted(set(missing)))} has no elevation. Enter the floor elevations in "
                            "Settings to count its vertical pipe.")
            continue
        idx = [names.index(m.level) for m in g]  # type: ignore[arg-type]
        bottom, top = min(idx), max(idx)
        open_top = open_bottom = False
        for m, i in zip(g, idx):
            goes_up = m.direction in ("up", "both") or m.kind == "pass"
            goes_down = m.direction in ("down", "both") or m.kind == "pass"
            if m.roof:
                if "ROOF" in names:
                    top = max(top, names.index("ROOF"))
                else:
                    open_top = True
            elif goes_up:
                if i + 1 < len(names):
                    top = max(top, i + 1)
                else:
                    open_top = True
            if goes_down:
                if i - 1 >= 0:
                    bottom = min(bottom, i - 1)
                else:
                    open_bottom = True
        fixed_bottom = next((m.bottom_level for m in g if m.bottom_level), None)
        fixed_top = next((m.top_level for m in g if m.top_level), None)
        for fixed, attr in ((fixed_bottom, "bottom"), (fixed_top, "top")):
            if fixed is None:
                continue
            name = level_name(fixed) or fixed.upper()
            if name not in names:
                run.problem = "no elevation"
                warnings.append(f"{who}: {name} has no elevation. Enter the floor elevations in Settings.")
                break
            if attr == "bottom":
                bottom, open_bottom = names.index(name), False
            else:
                top, open_top = names.index(name), False
        if run.problem:
            continue
        if open_top and top == max(idx) and not fixed_top:
            run.problem = "no top"
            warnings.append(f"{who} goes up from {names[max(idx)]}, but no level above it has an elevation. Enter the "
                            "floor elevations (and the roof) in Settings.")
            continue
        if open_bottom and not fixed_bottom and top > bottom:
            warnings.append(f"{who} continues below {names[bottom]}, but no lower level has an elevation, so it is "
                            f"counted from {names[bottom]}.")
        if top <= bottom and open_bottom:
            run.problem = "no bottom"
            warnings.append(f"{who} goes down from {names[bottom]}, below the lowest level with an elevation, so its "
                            "vertical pipe is not counted. Enter the lower level in Settings, or select the riser on "
                            "the drawing and set its levels in the panel on the right.")
            continue
        if top <= bottom:
            run.problem = "one level"
            warnings.append(f"{who} is only shown on {names[bottom]} with no UP or DN note, so its vertical length "
                            "is not known. Select the riser on the drawing and set its levels in the panel on the right.")
            continue
        lo, hi = order[bottom], order[top]
        run.bottom_level, run.top_level = lo.name, hi.name
        run.bottom_elevation_ft, run.top_elevation_ft = lo.elevation_ft, hi.elevation_ft
        run.vertical_ft = round(hi.elevation_ft - lo.elevation_ft, 2)
        run.basis = (f"{which}: {display_level(lo.name)} ({format_elevation(lo.elevation_ft)}) to "
                     f"{display_level(hi.name)} ({format_elevation(hi.elevation_ft)}), {run.vertical_ft:g} LF")
        sources = {lv.source for lv in (lo, hi)}
        if "settings" in sources or "typical" in sources:
            run.basis += " (elevations from the project settings)"
    return runs, warnings
