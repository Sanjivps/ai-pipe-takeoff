"""Specification sheets -> CSI sections, paragraphs and pipe material rules.

A drawing set often carries its Division 22 / 23 specifications on a sheet (P3.0
"PLUMBING SPECIFICATIONS"): ``SECTION 22 13 16 - SANITARY WASTE AND VENT PIPING`` then
numbered paragraphs (``2.1 ABOVE GRADE SOIL, WASTE AND VENT: SERVICE WEIGHT CAST IRON
... NO-HUB``). :func:`parse_specs` reads the page text (vector text or OCR'd text, same
``TextSpan`` contract) into:

* ``sections``: ``{number, title, bbox, paragraphs[{number, text, bbox}]}`` in reading
  order (columns left to right, top to bottom; the title block is ignored because it
  carries no section or paragraph markers);
* ``rules``: material rules per system / location / size range with their source::

      {key, system, location, min_size_in, max_size_in, material_code, material,
       stick_length_ft, section, section_title, paragraph, text, bbox, sheet}

Rule extraction (piping sections only - valves, hangers, insulation, fixtures and
equipment sections name materials too but are not pipe rules): every paragraph, split
into clauses at ``;`` and sentence ends, has a *lead-in* (text before ``:``) and a *body*.
Systems come from the lead-in ("DOMESTIC COLD, HOT AND HOT WATER RETURN" -> CW, HW, HWR),
else the parent paragraph's lead-in, else the section title / CSI number (22 11 16 ->
domestic water, 22 13 16 -> sanitary + vent, 22 14 13 -> storm, 23 11 23 -> gas ...).
Location: ABOVE GRADE / ABOVEGROUND / INTERIOR vs BELOW GRADE / UNDERGROUND / UNDER SLAB.
Size range: "2" AND SMALLER", "2-1/2" AND LARGER", "3" THROUGH 6"" in the lead-in (or in
the body *before* the material: a size after the material describes the fittings or joints).
Material: the first material family named in the body (:func:`materials.parse_material_phrase`).

When a piping section names a material but no rule could be structured, an optional
Claude Haiku assist (:func:`structure_with_llm`, off unless the vision AI is enabled and
the caller passes ``use_llm=True``; cached, inside the document call budget and the daily
cap) reads that section's text into the same rule shape. Cost: one text-only request per
unstructured section, ~1-2k tokens in / ~0.3k out, under $0.001 at Haiku prices.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Optional

from app.pipeline import materials
from app.pipeline.types import BBox, PageData, TextSpan

log = logging.getLogger(__name__)

__all__ = ["Line", "parse_specs", "page_lines", "rule_key", "rules_from_section", "is_spec_page",
           "structure_with_llm", "systems_in"]


# ------------------------------------------------------------------ layout

@dataclass
class Line:
    text: str
    bbox: BBox
    h: float  # text height (pt)
    ids: list[int] = field(default_factory=list)

    @property
    def x0(self) -> float:
        return self.bbox[0]


def _union(boxes: Sequence[BBox]) -> BBox:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def page_lines(spans: Sequence[TextSpan], *, region: Optional[BBox] = None) -> list[Line]:
    """Horizontal text grouped into line fragments: spans on one baseline that follow each
    other within ~2 character heights. A wide gap starts a new fragment (columns)."""
    hs = [s for s in spans if abs(float(s.angle or 0.0)) < 5 and (s.text or "").strip()]
    if region is not None:
        x0, y0, x1, y1 = region
        hs = [s for s in hs if x0 <= (s.bbox[0] + s.bbox[2]) / 2 <= x1 and y0 <= (s.bbox[1] + s.bbox[3]) / 2 <= y1]
    hs.sort(key=lambda s: ((s.bbox[1] + s.bbox[3]) / 2, s.bbox[0]))
    rows: list[list[TextSpan]] = []
    for s in hs:
        cy = (s.bbox[1] + s.bbox[3]) / 2
        h = max(1.0, s.bbox[3] - s.bbox[1])
        for row in reversed(rows[-12:]):
            r = row[-1]
            rh = max(1.0, r.bbox[3] - r.bbox[1])
            if abs(cy - (r.bbox[1] + r.bbox[3]) / 2) <= 0.45 * min(h, rh):
                row.append(s)
                break
        else:
            rows.append([s])
    out: list[Line] = []
    for row in rows:
        row.sort(key=lambda s: s.bbox[0])
        frag: list[TextSpan] = [row[0]]
        for s in row[1:]:
            last = frag[-1]
            h = max(1.0, min(s.bbox[3] - s.bbox[1], last.bbox[3] - last.bbox[1]))
            if s.bbox[0] - last.bbox[2] > 2.2 * h:
                out.append(_line(frag))
                frag = [s]
            else:
                frag.append(s)
        out.append(_line(frag))
    return out


def _line(spans: Sequence[TextSpan]) -> Line:
    text = " ".join((s.text or "").strip() for s in spans)
    bb = _union([s.bbox for s in spans])
    hs = sorted(s.bbox[3] - s.bbox[1] for s in spans)
    return Line(re.sub(r"\s+", " ", text).strip(), bb, max(1.0, hs[len(hs) // 2]), [s.id for s in spans])


def reading_order(lines: Sequence[Line]) -> list[Line]:
    """Lines in column order: blocks of lines stacked under each other (x-overlap, small
    gaps) are grouped; blocks are read left column first, top to bottom."""
    if not lines:
        return []
    order = sorted(range(len(lines)), key=lambda i: (lines[i].bbox[1], lines[i].bbox[0]))
    parent = list(range(len(lines)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a_pos, i in enumerate(order):
        a = lines[i]
        for j in order[a_pos + 1:]:
            b = lines[j]
            gap = b.bbox[1] - a.bbox[3]
            if gap > 3.0 * max(a.h, b.h):
                break
            if gap < -0.3 * a.h:
                continue
            overlap = min(a.bbox[2], b.bbox[2]) - max(a.bbox[0], b.bbox[0])
            same_left = abs(a.bbox[0] - b.bbox[0]) < 6 * a.h
            if (overlap > 0 and same_left) or overlap > 0.5 * min(a.bbox[2] - a.bbox[0], b.bbox[2] - b.bbox[0]):
                parent[find(j)] = find(i)
    blocks: dict[int, list[Line]] = {}
    for i in order:
        blocks.setdefault(find(i), []).append(lines[i])
    groups = list(blocks.values())
    # columns: blocks whose left edges line up (within a few text heights)
    groups.sort(key=lambda g: min(ln.bbox[0] for ln in g))
    columns: list[list[list[Line]]] = []
    for g in groups:
        gx = min(ln.bbox[0] for ln in g)
        gh = max(ln.h for ln in g)
        for col in columns:
            cx = min(ln.bbox[0] for blk in col for ln in blk)
            if abs(gx - cx) < 8 * gh:
                col.append(g)
                break
        else:
            columns.append([g])
    out: list[Line] = []
    for col in columns:
        for blk in sorted(col, key=lambda b: min(ln.bbox[1] for ln in b)):
            out.extend(blk)
    return out


# ------------------------------------------------------------------ section parsing

_SECTION_RE = re.compile(
    r"^(?:SECTION\s+(?P<old>1[0-6]\d{3})|(?:SECTION\s+)?(?P<num>(?:0[1-9]|[1-4]\d)\s?\d{2}\s?\d{2}(?:\.\d{2})?))"
    r"(?![\d/\"'-])\s*(?:[-–—:.]\s*)?(?P<title>[A-Z][^a-z]*)?$"
)
_DIVISION_RE = re.compile(r"^DIVISION\s+(?P<n>\d{2})\b")
_END_RE = re.compile(r"^END\s+OF\s+(SECTION|DIVISION)\b")
_LOST_POINT_RE = re.compile(r"^([1-9])([0-9])\s+(?=[A-Z]{2,})")
_PART_RE = re.compile(r"^PART\s+(?P<n>\d)\s*[-–—:.]?\s*(?P<title>.*)$")
_PARA_RE = re.compile(r"^(?P<num>\d{1,2}\.\d{1,2}(?:\.\d{1,2})?|[A-Z]\.|\d{1,2}\.|[a-z]\.|\(\w{1,2}\))\s+(?P<rest>\S.*)$")
#: An article / sub-article heading of a sheet specification without CSI numbers
#: ("3. PLUMBING PIPING", "A. PIPING MATERIALS"; OCR may drop the period or read I as 1).
_HEADING_RE = re.compile(r"^(?P<num>[A-Z0-9]{1,2})[.)]?\s+(?P<title>[A-Z][A-Z0-9 ,&/()'\"-]{2,})$")
#: A heading is lettered this much larger than the body text.
HEADING_RATIO = 1.35


@dataclass
class _Para:
    number: str
    text: str
    bbox: BBox
    level: int
    parent: Optional["_Para"] = None
    part: Optional[str] = None
    h: float = 0.0  # lettering height of its first line
    heading: bool = False  # a sub-article heading ("A. PIPING MATERIALS"), not prose
    children: int = 0  # unnumbered paragraphs under a heading (their numbers: A.1, A.2 ...)


@dataclass
class _Section:
    number: str
    title: str
    bbox: BBox
    paragraphs: list[_Para] = field(default_factory=list)
    h: float = 0.0


def _csi(num: str) -> str:
    d = re.sub(r"\D", "", num.split(".")[0])
    return f"{d[0:2]} {d[2:4]} {d[4:6]}" if len(d) == 6 else d


def _para_level(num: str) -> int:
    if re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{1,2}", num):
        return 2
    if re.fullmatch(r"\d{1,2}\.\d{1,2}", num):
        return 1
    if re.fullmatch(r"[A-Z]\.", num):
        return 2
    if re.fullmatch(r"\d{1,2}\.", num):
        return 3
    return 4


def _csi_heading(text: str) -> Optional[re.Match[str]]:
    if len(text) >= 140:
        return None
    m = _SECTION_RE.match(text.upper())
    if m is None:
        return None
    if text.upper().startswith("SECTION") or (m.group("title") and len(m.group("title")) > 3):
        return m
    return None


def _body_height(lines: Sequence[Line]) -> float:
    hs = sorted(ln.h for ln in lines if len(ln.text) > 40)
    return hs[len(hs) // 2] if hs else 0.0


def _is_heading(ln: Line, body_h: float) -> Optional[re.Match[str]]:
    text = ln.text.strip()
    if body_h <= 0 or ln.h < HEADING_RATIO * body_h or len(text) > 70:
        return None
    return _HEADING_RE.match(text)


def _parse_sections(lines: Sequence[Line]) -> list[_Section]:
    """Sections in reading order. CSI sheets: ``SECTION 22 13 16 - TITLE`` + numbered
    paragraphs. Sheets without CSI numbers ("Division 22: PLUMBING" / "3. PLUMBING PIPING" /
    "A. PIPING MATERIALS" / unnumbered paragraphs): each numbered article is a section, its
    lettered headings are paragraphs and the prose under them is numbered A.1, A.2 ..."""
    body_h = _body_height(lines)
    csi_mode = any(_csi_heading(ln.text.strip()) for ln in lines)
    headings = [(ln, m) for ln in lines if not csi_mode and (m := _is_heading(ln, body_h))]
    head_hs = sorted(ln.h for ln, _ in headings)
    article_h = 1.12 * head_hs[len(head_hs) // 2] if head_hs else 0.0
    heading_of = {id(ln): m for ln, m in headings}

    sections: list[_Section] = []
    cur: Optional[_Section] = None
    para: Optional[_Para] = None
    part: Optional[str] = None
    stack: list[_Para] = []
    pending_title = False
    for ln in lines:
        text = ln.text.strip()
        m = _csi_heading(text) if csi_mode else None
        hm = heading_of.get(id(ln))
        if m is not None or (hm is not None and hm.group("num").isdigit() and ln.h >= article_h):
            if m is not None:
                number = m.group("old") or _csi(m.group("num"))
                title = (m.group("title") or "").strip(" -–—:")
            else:
                number, title = hm.group("num"), hm.group("title").strip(" -–—:")
            cur = _Section(number, title, ln.bbox, h=ln.h)
            sections.append(cur)
            para, stack, part = None, [], None
            pending_title = not cur.title
            continue
        if _END_RE.match(text.upper()):
            cur, para, stack = None, None, []
            continue
        if cur is None or _DIVISION_RE.match(text.upper()):
            continue
        if csi_mode and (para is None or (not para.heading and ln.bbox[0] <= para.bbox[0] + 0.5 * ln.h)):
            text = _LOST_POINT_RE.sub(r"\1.\2 ", text)  # OCR dropped the point: '21 BALL VALVES' is 2.1
        if pending_title and not _PARA_RE.match(text) and not _PART_RE.match(text.upper()):
            cur.title = text
            cur.bbox = _union([cur.bbox, ln.bbox])
            pending_title = False
            continue
        pending_title = False
        pm = _PART_RE.match(text.upper())
        if pm:
            part = f"PART {pm.group('n')}"
            para = None
            continue
        if hm is not None:  # a sub-article heading: "A. PIPING MATERIALS"
            para = _Para(hm.group("num"), hm.group("title").strip(), ln.bbox, 1, None, part, ln.h, heading=True)
            stack = [para]
            cur.paragraphs.append(para)
            continue
        m2 = _PARA_RE.match(text)
        if m2 and not (para is not None and para.heading is False and ln.h < 0.8 * para.h):
            num = m2.group("num")
            level = _para_level(num)
            while stack and stack[-1].level >= level and not stack[-1].heading:
                stack.pop()
            parent = stack[-1] if stack else None
            if parent is not None and parent.heading:
                level = max(level, parent.level + 1)
            para = _Para(num.rstrip("."), m2.group("rest").strip(), ln.bbox, level, parent, part, ln.h)
            stack.append(para)
            cur.paragraphs.append(para)
            continue
        if para is not None and not para.heading and _continues(para, ln, text):
            para.text = f"{para.text} {text}".strip()
            para.bbox = _union([para.bbox, ln.bbox])
            continue
        # a new unnumbered paragraph (under the current heading, if any); a CSI section's prose
        # is numbered, so loose text after its first paragraph is something else (title block)
        head = next((p for p in reversed(stack) if p.heading), None)
        if head is None and cur.paragraphs and (csi_mode or len(text) <= 20):
            continue
        if head is not None:
            head.children += 1
            number = f"{head.number}.{head.children}"
        else:
            number = ""
        para = _Para(number, text, ln.bbox, (head.level + 1) if head else 1, head, part, ln.h)
        stack = [head, para] if head else [para]
        cur.paragraphs.append(para)
    for s in sections:
        for p in s.paragraphs:
            p.text = _hyphen_join(p.text)
    return sections


def _continues(para: _Para, ln: Line, text: str) -> bool:
    """Is ``ln`` the next line of ``para``? Same lettering, and either right under it (a
    blank line's gap starts a new paragraph) or a lower-case start (the paragraph carries on
    at the top of the next column)."""
    if abs(ln.h - para.h) > 0.35 * max(ln.h, 1.0):
        return False
    if text[:1].islower():
        return True
    gap = ln.bbox[1] - para.bbox[3]
    tight = gap < (2.5 if para.number and "." in para.number and para.number[0].isdigit() else 1.1) * ln.h
    return -0.3 * ln.h <= gap and tight and para.bbox[0] - 2 * ln.h <= ln.bbox[0] <= para.bbox[0] + 12 * ln.h


def _hyphen_join(text: str) -> str:
    return re.sub(r"(\w)- (\w)", r"\1\2", re.sub(r"\s+", " ", text)).strip()


# ------------------------------------------------------------------ systems / location / size

#: CSI section -> the systems its piping rules are about (when a paragraph names none).
CSI_SYSTEMS: dict[str, tuple[str, ...]] = {
    "22 11 16": ("CW", "HW", "HWR"), "22 11 13": ("CW",), "22 13 16": ("SAN", "VENT"), "22 13 13": ("SAN",),
    "22 13 19": ("SAN",), "22 14 13": ("STORM",), "22 14 16": ("STORM",), "22 66 00": ("SAN",),
    "23 11 23": ("GAS",), "22 11 23": (), "23 21 13": ("HHW", "CHW", "CNDW"), "23 21 13.13": ("HHW", "CHW"),
    "23 23 00": ("RL",), "23 21 14": ("HHW", "CHW"), "23 22 13": (), "22 05 00": (), "23 05 00": (),
}
_NOT_PIPE_SECTION = re.compile(
    r"\b(VALVES?|HANGERS?|SUPPORTS?|INSULATION|IDENTIFICATION|METERS?|GAUGES?|SLEEVES?|FIXTURES?|EQUIPMENT|PUMPS?|"
    r"TESTING|DISINFECTION|SPECIALTIES|HEATERS?|SEISMIC|VIBRATION|DUCT\w*|DIFFUSERS?|CONTROLS?|DRAINS|JOINTS?|"
    r"INSTALLATION|SANITIZATION|MARKERS?|PENETRATIONS?|ACCESSORIES)\b")
_PIPE_SECTION = re.compile(r"\b(PIPING|PIPE|DRAINAGE|WATER|SANITARY|STORM|GAS|VENT|REFRIGERANT|HYDRONIC|CONDENSATE|"
                           r"SEWERAGE|SEWER|WASTE)\b")


def is_piping_section(number: str, title: str) -> bool:
    t = (title or "").upper()
    if _NOT_PIPE_SECTION.search(t):
        return False
    if number in CSI_SYSTEMS and CSI_SYSTEMS[number]:
        return True
    return bool(_PIPE_SECTION.search(t))


def systems_in(text: str) -> list[str]:
    """Pipe systems a lead-in names, in a stable order."""
    s = " " + re.sub(r"[^A-Z0-9 ]", " ", (text or "").upper()) + " "
    s = re.sub(r"\s+", " ", s)
    found: list[str] = []

    def add(code: str) -> None:
        if code not in found:
            found.append(code)

    if re.search(r" HEATING (HOT )?WATER | HYDRONIC HEATING | HHW", s):
        add("HHW")
        s = re.sub(r" HEATING (HOT )?WATER | HYDRONIC HEATING ", " ", s)
    if re.search(r" CHILLED WATER | CHW ", s):
        add("CHW")
        s = s.replace(" CHILLED WATER ", " ")
    if " CONDENSER WATER " in s:
        add("CNDW")
        s = s.replace(" CONDENSER WATER ", " ")
    if re.search(r" (HOT WATER|HW) (RETURN|RECIRCULATING|RECIRCULATION|RECIRC)| HWR | RECIRCULAT", s):
        add("HWR")
        s = re.sub(r" (HOT WATER|HW) (RETURN|RECIRCULATING|RECIRCULATION|RECIRC)", " ", s)
    water = " WATER " in s or " DOMESTIC " in s
    if re.search(r" COLD | CW | DCW | WATER SERVICE ", s) and (water or " CW " in s):
        add("CW")
    if re.search(r" HOT | HW | DHW | TEMPERED ", s) and (water or " HW " in s or "HWR" in found):
        add("HW")
    if not any(c in found for c in ("CW", "HW", "HWR")) and re.search(r" DOMESTIC WATER | POTABLE WATER ", s):
        for c in ("CW", "HW", "HWR"):
            add(c)
    storm = bool(re.search(r" STORM | RAIN ?WATER | ROOF DRAIN| RAIN LEADER| OVERFLOW", s))
    if re.search(r" SOIL | WASTE | SANITARY | SEWER | DWV ", s) or (" DRAINAGE " in s and not storm):
        add("SAN")
    if re.search(r" VENT | VENTS | VENTING ", s):
        add("VENT")
    if storm:
        add("STORM")
    if re.search(r" CONDENSATE ", s):
        add("CD")
    if re.search(r" GAS | PROPANE | LP ", s):
        add("GAS")
    if re.search(r" REFRIGERANT ", s):
        add("RL")
    from app.systems import SYSTEMS

    order = list(SYSTEMS)
    return sorted(found, key=order.index)


_ABOVE_RE = re.compile(r"\b(ABOVE\s*-?\s*(?:GRADE|GROUND)|ABOVE\s+(?:THE\s+)?(?:\w+\s+)?(?:FLOOR\s+)?SLAB|ABOVEGROUND|ABOVEGRADE)\b")
_BELOW_RE = re.compile(r"\b(BELOW\s*-?\s*(?:GRADE|GROUND)|(?:BELOW|UNDER)\s+(?:THE\s+)?(?:FLOOR\s+)?SLAB|BELOWGRADE|"
                       r"UNDER\s*GROUND|UNDERGROUND|UNDER\s*-?\s*SLAB|UNDERSLAB|BURIED|IN\s+OR\s+UNDER)\b")


def location_in(text: str) -> Optional[str]:
    t = (text or "").upper()
    a, b = bool(_ABOVE_RE.search(t)), bool(_BELOW_RE.search(t))
    if a == b:
        return None
    return "above_grade" if a else "below_grade"


_NUM = r"(\d{1,2}(?:\s*-\s*\d/\d|\s+\d/\d|\.\d+)?|\d/\d)"
_UNIT = r"\s*(?:\"|''|INCHES|INCH|IN\.?)?"
_SIZE_SMALL_RE = re.compile(r"(?:NPS\s*)?" + _NUM + _UNIT + r"\s*(?:AND|&|OR)\s*(SMALLER|UNDER|LESS|BELOW)\b")
_SIZE_LARGE_RE = re.compile(r"(?:NPS\s*)?" + _NUM + _UNIT + r"\s*(?:AND|&|OR)\s*(LARGER|OVER|ABOVE|GREATER|BIGGER)\b")
_SIZE_RANGE_RE = re.compile(r"(?:NPS\s*)?" + _NUM + _UNIT + r"\s*(?:THROUGH|THRU|TO|-)\s*(?:NPS\s*)?" + _NUM + _UNIT
                            + r"(?=\s|,|:|$)")


def _num(s: str) -> Optional[float]:
    s = s.strip().replace(" - ", "-")
    m = re.fullmatch(r"(\d{1,2})\s*[- ]\s*(\d)/(\d)", s)
    if m:
        return int(m.group(1)) + int(m.group(2)) / int(m.group(3))
    m = re.fullmatch(r"(\d)/(\d)", s)
    if m:
        return int(m.group(1)) / int(m.group(2))
    try:
        return float(s)
    except ValueError:
        return None


def size_range_in(text: str) -> Optional[tuple[float, float]]:
    """``(min, max)`` inches for "2" AND SMALLER" (0, 2), "2-1/2" AND LARGER" (2.5, 99),
    "3" THROUGH 6"" (3, 6); ``None`` when the text has no size condition."""
    t = (text or "").upper()
    m = _SIZE_SMALL_RE.search(t)
    if m and (v := _num(m.group(1))) is not None:
        return 0.0, v
    m = _SIZE_LARGE_RE.search(t)
    if m and (v := _num(m.group(1))) is not None:
        return v, 99.0
    m = _SIZE_RANGE_RE.search(t)
    if m and (a := _num(m.group(1))) is not None and (b := _num(m.group(2))) is not None and a < b <= 48:
        return a, b
    return None


# ------------------------------------------------------------------ rules

def rule_key(section: str, paragraph: str, system: str, location: Optional[str], lo: float, hi: float) -> str:
    return f"{section}|{paragraph}|{system}|{location or '-'}|{lo:g}-{hi:g}"


def _clauses(text: str) -> list[str]:
    parts = re.split(r";\s+|(?<=[A-Z0-9)])\.\s+(?=[A-Z]|\d{1,2}\.?\d?\s+[A-Z])", text)
    return [p.strip() for p in parts if p.strip()]


def _lead_body(clause: str) -> tuple[str, str]:
    if ":" in clause:
        lead, body = clause.split(":", 1)
        return lead.strip(), body.strip()
    return "", clause.strip()


#: Where a clause starts naming its material (what comes before is its scope).
_MATERIAL_WORD_RE = re.compile(
    r"\b(COPPER|CAST\s+IRON|PVC|CPVC|STEEL|PEX|ABS|DUCTILE|HUBLESS|NO-?\s?HUB|CI|CU|GALV\w*|POLYPROPYLENE|"
    r"POLYETHYLENE|HDPE|TYPE\s+[\"']?[KLM]\b)")
#: Scopes about fixture / equipment connections (trap arms ...), not the piping runs.
_CONNECTION_RE = re.compile(r"\b(CONNECTIONS?\s+TO|FIXTURES?|TRAPS?|EQUIPMENT\s+CONNECTIONS?)\b")


def _size_segments(text: str, start: int = 0) -> list[tuple[str, Optional[tuple[float, float]]]]:
    """``[(material code, size range or None)]`` of a clause body. Two or more size conditions
    split it ("TYPE M COPPER ... FOR 1" AND SMALLER AND DWV COPPER ... FOR 1-1/4" AND LARGER");
    a single one after the material describes the fittings or joints and is ignored. Size
    conditions before ``start`` (the scope, before the material is named) do not split."""
    up = text.upper()
    found = sorted(((m.start(), m.end()) for rx in (_SIZE_SMALL_RE, _SIZE_LARGE_RE, _SIZE_RANGE_RE)
                    for m in rx.finditer(up) if m.start() >= start and size_range_in(m.group(0))),
                   key=lambda se: (se[0], -se[1]))
    spans: list[tuple[int, int]] = []
    for st, en in found:  # drop overlaps (a range also matches its parts)
        if spans and st < spans[-1][1]:
            continue
        spans.append((st, en))
    if len(spans) < 2:
        code = materials.parse_material_phrase(text)
        return [(code, None)] if code else []
    out: list[tuple[str, Optional[tuple[float, float]]]] = []
    prev, code = 0, None
    for st, en in spans:
        code = materials.parse_material_phrase(text[prev:en]) or code
        rng = size_range_in(up[st:en])
        if code and rng:
            out.append((code, rng))
        prev = en
    return out


def _ancestors(p: Any) -> list[Any]:
    out = []
    par = _get(p, "parent")
    while par is not None:
        out.append(par)
        par = _get(par, "parent")
    return out


def rules_from_section(number: str, title: str, paragraphs: Sequence[Any], sheet: Optional[str] = None
                       ) -> list[dict[str, Any]]:
    """Material rules of one section (``paragraphs``: objects / dicts with number, text, bbox
    and optionally parent / heading)."""
    if not is_piping_section(number, title):
        return []
    section_systems = systems_in(title) or list(CSI_SYSTEMS.get(number, ()))
    rules: list[dict[str, Any]] = []
    seen: set[str] = set()
    for p in paragraphs:
        if _get(p, "heading"):
            continue
        ancestors = _ancestors(p)
        if any(_get(a, "heading") and _NOT_PIPE_SECTION.search((_get(a, "text") or "").upper()) for a in ancestors):
            continue  # under "B. PIPING AND EQUIPMENT INSULATION", "C. PIPING JOINTS" ...
        num = _get(p, "number") or ""
        text = _get(p, "text") or ""
        bbox = _get(p, "bbox")
        parent_leads = [_lead_body(_get(a, "text") or "")[0] or (_get(a, "text") or "") for a in ancestors]
        clauses = _clauses(text)
        para_lead = _lead_body(clauses[0])[0] if clauses else ""
        used = False
        for clause in clauses:
            lead, body = _lead_body(clause)
            if used and not lead:
                continue  # a later sentence without its own lead-in: alternatives, joints, notes
            mm = _MATERIAL_WORD_RE.search(body.upper())
            if mm is None:
                continue
            scope = f"{lead} {body[:mm.start()]}".strip()
            if _CONNECTION_RE.search(scope.upper()):
                used = True
                continue
            segments = _size_segments(body, mm.start())
            if not segments:
                continue
            used = True
            context = [scope, para_lead, *parent_leads]
            systems = next((s for s in map(systems_in, context) if s), []) or section_systems
            if not systems:
                continue
            location = next((loc for loc in map(location_in, context) if loc), None)
            base = size_range_in(scope) or (size_range_in(para_lead) if not lead else None) \
                or next((r for r in map(size_range_in, parent_leads) if r), None)
            for code, seg in segments:
                lo, hi = seg or base or (0.0, 99.0)
                for sys_code in systems:
                    key = rule_key(number, num, sys_code, location, lo, hi)
                    if key in seen:
                        continue
                    seen.add(key)
                    rules.append({
                        "key": key, "system": sys_code, "location": location, "min_size_in": lo, "max_size_in": hi,
                        "material_code": code, "material": materials.material_name(code, sys_code),
                        "stick_length_ft": materials.stick_length_ft(code) or 20.0,
                        "section": number, "section_title": title, "paragraph": num, "text": text,
                        "bbox": list(bbox) if bbox else None, "sheet": sheet, "source": "parser",
                    })
    return rules


def _get(obj: Any, name: str) -> Any:
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


# ------------------------------------------------------------------ page entry point

def is_spec_page(sections: Sequence[Any]) -> bool:
    return len(sections) >= 2 or any(len(_get(s, "paragraphs") or []) >= 3 for s in sections)


def parse_specs(page: PageData, sheet: Optional[str] = None, *, use_llm: bool = False) -> dict[str, Any]:
    """``{"sections": [...], "rules": [...], "unstructured": [section numbers]}`` for one page.
    Pages with no CSI section headings give empty lists (cheap: text only)."""
    lines = reading_order(page_lines(page.texts))
    secs = _parse_sections(lines)
    if not secs:
        return {"sections": [], "rules": [], "unstructured": []}
    sections_out: list[dict[str, Any]] = []
    rules: list[dict[str, Any]] = []
    unstructured: list[str] = []
    for s in secs:
        sections_out.append({
            "number": s.number, "title": s.title, "bbox": list(s.bbox),
            "paragraphs": [{"number": p.number, "text": p.text, "bbox": list(p.bbox), "part": p.part}
                           for p in s.paragraphs],
        })
        found = rules_from_section(s.number, s.title, s.paragraphs, sheet)
        if not found and is_piping_section(s.number, s.title) and any(
                materials.parse_material_phrase(p.text) for p in s.paragraphs):
            unstructured.append(s.number)
            if use_llm:
                found = structure_with_llm(s.number, s.title, [p.text for p in s.paragraphs], sheet)
        rules.extend(found)
    return {"sections": sections_out, "rules": rules, "unstructured": unstructured}


# ------------------------------------------------------------------ optional LLM assist

_LLM_PROMPT = """Below is the text of one section of a construction specification (CSI MasterFormat), \
read from a drawing sheet. List the PIPE MATERIAL rules it states: for each pipe system it covers, the \
location (above_grade / below_grade / null when not stated), the nominal size range in inches (null = all \
sizes) and the pipe material as written. Use only these system codes: {systems}. Only rules the text \
states; no guesses. Paragraph = the paragraph number as printed.

SECTION {number} - {title}
{body}"""

_LLM_SCHEMA = {
    "type": "object",
    "properties": {"rules": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "system": {"type": "string"},
            "location": {"anyOf": [{"type": "string", "enum": ["above_grade", "below_grade"]}, {"type": "null"}]},
            "min_size_in": {"anyOf": [{"type": "number"}, {"type": "null"}]},
            "max_size_in": {"anyOf": [{"type": "number"}, {"type": "null"}]},
            "material": {"type": "string"},
            "paragraph": {"type": "string"},
        },
        "required": ["system", "location", "min_size_in", "max_size_in", "material", "paragraph"],
        "additionalProperties": False,
    }}},
    "required": ["rules"],
    "additionalProperties": False,
}


def structure_with_llm(number: str, title: str, paragraphs: Sequence[str], sheet: Optional[str] = None
                       ) -> list[dict[str, Any]]:
    """Claude Haiku reads one unstructured section's text into material rules. Returns []
    when the AI is unavailable, over budget or unsure. Every rule is checked against the
    material vocabulary; its source says it was read with AI."""
    try:
        from app import systems as sysvocab
        from app.pipeline import llm

        if not llm.is_available():
            return []
        cfg = llm.get_config()
        body = "\n".join(paragraphs)[:6000]
        req = llm._Request(  # noqa: SLF001 - reuse the cached, budgeted request path
            task="structure_spec",
            prompt=_LLM_PROMPT.format(systems=", ".join(c for c in sysvocab.SYSTEMS if c != "UNKNOWN"),
                                      number=number, title=title, body=body),
            images=[], schema=_LLM_SCHEMA, max_tokens=1200, tag=f"spec {number}",
        )
        payload, _failure = llm._attempt(cfg, req, llm.HAIKU, "low", llm._current_budget(None))  # noqa: SLF001
    except Exception:  # noqa: BLE001 - an assist never breaks the parse
        log.warning("Spec section %s: AI assist failed", number, exc_info=True)
        return []
    out: list[dict[str, Any]] = []
    for r in (payload or {}).get("rules") or []:
        code = materials.parse_material_phrase(str(r.get("material") or ""))
        sys_code = str(r.get("system") or "").upper()
        if code is None or sys_code not in sysvocab.SYSTEMS or sys_code == "UNKNOWN":
            continue
        lo = float(r.get("min_size_in") or 0.0)
        hi = float(r.get("max_size_in") or 99.0)
        loc = r.get("location") if r.get("location") in ("above_grade", "below_grade") else None
        para = str(r.get("paragraph") or "")[:12]
        out.append({
            "key": rule_key(number, para, sys_code, loc, lo, hi), "system": sys_code, "location": loc,
            "min_size_in": lo, "max_size_in": hi, "material_code": code,
            "material": materials.material_name(code, sys_code),
            "stick_length_ft": materials.stick_length_ft(code) or 20.0, "section": number, "section_title": title,
            "paragraph": para, "text": next((t for t in paragraphs if t.startswith(para)), "") if para else "",
            "bbox": None, "sheet": sheet, "source": "ai",
        })
    return out
