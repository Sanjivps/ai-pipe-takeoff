"""MP1.0 — MECHANICAL AND PLUMBING SYMBOLS LEGEND.

Line-type legend (each sample drawn with the same pen the plans use, some broken by
an inline abbreviation), plumbing symbol legend, abbreviations and a few mechanical
symbols. The legend content is exported as ``extra.legend`` in the truth.
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING, Optional

from .canvas import text_width
from .frame import frame
from .geom import BBox, bbox_union
from .styles import Pen
from .symbols import arrow_leader
from .tables import table

if TYPE_CHECKING:
    from .context import SheetContext

SHEET_NUMBER = "MP1.0"
TITLE_LINES = ["MECHANICAL AND PLUMBING", "SYMBOLS LEGEND"]

# system, legend label, inline abbreviation drawn in the sample (None = plain line)
LINE_TYPES: list[tuple[str, str, Optional[str]]] = [
    ("SAN", "SANITARY WASTE / SOIL (S, W)", None),
    ("VENT", "VENT (V)", None),
    ("CW", "DOMESTIC COLD WATER (CW)", None),
    ("HW", "DOMESTIC HOT WATER (HW)", None),
    ("HWR", "HOT WATER RETURN (HWR)", None),
    ("GAS", "NATURAL GAS (G)", "G"),
    ("CD", "CONDENSATE DRAIN (CD)", "CD"),
    ("STORM", "STORM DRAIN (ST)", None),
    ("CW", "TRAP PRIMER LINE (T)", "T"),
]
ABBREVIATIONS: dict[str, str] = {
    "AFF": "ABOVE FINISHED FLOOR",
    "CD": "CONDENSATE DRAIN",
    "CFH": "CUBIC FEET PER HOUR",
    "CO": "CLEANOUT",
    "CW": "DOMESTIC COLD WATER",
    "(E)": "EXISTING",
    "ET": "EXPANSION TANK",
    "EWC": "ELECTRIC WATER COOLER",
    "FD": "FLOOR DRAIN",
    "G": "NATURAL GAS",
    "HB": "HOSE BIBB",
    "HW": "DOMESTIC HOT WATER",
    "HWR": "HOT WATER RETURN",
    "JS": "JANITOR SINK",
    "LV": "LAVATORY",
    "NTS": "NOT TO SCALE",
    "RD": "ROOF DRAIN",
    "RP": "REDUCED PRESSURE BACKFLOW PREVENTER",
    "RTU": "ROOFTOP UNIT",
    "S": "SANITARY",
    "ST": "STORM DRAIN",
    "T": "TRAP PRIMER",
    "TYP": "TYPICAL",
    "UR": "URINAL",
    "V": "VENT",
    "VTR": "VENT THROUGH ROOF",
    "W": "WASTE",
    "WC": "WATER CLOSET",
    "WCO": "WALL CLEANOUT",
    "WH": "WATER HEATER",
}


#: Line types added with RenderOptions.legend_extra_systems.
EXTRA_LINE_TYPES: list[tuple[str, str, Optional[str]]] = [
    ("ID", "INDIRECT DRAIN (ID)", "ID"),
    ("NPW", "NON-POTABLE WATER (NPW)", "NPW"),
    ("STEAM", "LOW PRESSURE STEAM SUPPLY (LPS)", "LPS"),
]


#: The sanitary rows with RenderOptions.below_floor_linetype.
BELOW_FLOOR_TYPES: list[tuple[str, str, Optional[str]]] = [
    ("SAN", "WASTE PIPING - ABOVE FLOOR (W)", None),
    ("SAN", "WASTE PIPING - BELOW FLOOR (W)", None),
]


def build(sc: "SheetContext") -> None:
    area = frame(sc, SHEET_NUMBER, TITLE_LINES)
    x0, y0 = area[0] + 40.0, area[1] + 40.0
    extra = EXTRA_LINE_TYPES if sc.opts.legend_extra_systems else []
    types = LINE_TYPES
    if sc.opts.below_floor_linetype:  # the sanitary row as an above / below floor pair, one pen
        types = [r for t in LINE_TYPES for r in (BELOW_FLOOR_TYPES if t[0] == "SAN" else [t])]
    line_types = _line_types(sc, x0, y0, types + extra)
    _materials(sc, x0, y0 + 330.0 + 26.0 * len(extra))
    symbols = _symbols(sc, x0 + 560.0, y0)
    _mounting_heights(sc, x0 + 560.0, y0 + 360.0)
    _abbreviations(sc, x0 + 1060.0, y0)
    _mechanical(sc, x0 + 1520.0, y0)
    sc.truth.extra["legend"] = {
        "line_types": line_types,
        "symbols": symbols,
        "abbreviations": dict(ABBREVIATIONS),
    }


def _section(sc: "SheetContext", x: float, y: float, title: str, width: float) -> float:
    sc.cv.text((x, y), title, 11.0, role="legend", bold=True)
    sc.cv.line((x, y + 5.0), (x + width, y + 5.0), sc.pen("legend"))
    return y + 30.0


def _db(sc: "SheetContext", b: BBox) -> list[float]:
    if any(sc.opts.offset):
        return [round(v, 3) for v in sc.cv.D_bbox(b)]
    return [round(v * sc.opts.scale, 3) for v in b]


def _line_types(sc: "SheetContext", x: float, y: float,
                types: list[tuple[str, str, Optional[str]]] = LINE_TYPES) -> list[dict]:
    cv = sc.cv
    y = _section(sc, x, y, "PLUMBING PIPING", 460.0)
    out = []
    sample_len = 96.0
    for system, label, abbr in types:
        pen = sc.pen(f"pipe:{system}")
        if "ABOVE FLOOR" in label:  # the same pen, solid
            pen = type(pen)(pen.width, pen.color, (), pen.layer)
        if abbr:
            tw = text_width(abbr, 7.0) + 6.0
            mid = x + sample_len / 2
            cv.polyline([(x, y), (mid - tw / 2, y)], pen)
            cv.polyline([(mid + tw / 2, y), (x + sample_len, y)], pen)
            cv.text((mid, y), abbr, 7.0, anchor="c", valign="mid", role="label", real=True)
        elif sc.opts.below_floor_linetype and sc.opts.exploded and pen.dashes:
            cv.pipe([(x, y), (x + sample_len, y)], pen)  # printed like the plans: loose dashes
        else:
            cv.polyline([(x, y), (x + sample_len, y)], pen)
        cv.text((x + sample_len + 16.0, y), label, 7.0, valign="mid", role="legend")
        out.append({"system": system, "label": label, "abbreviation": abbr,
                    "bbox": _db(sc, (x, y - 2.0, x + sample_len, y + 2.0))})
        y += 26.0
    return out


def _symbols(sc: "SheetContext", x: float, y: float) -> list[dict]:
    cv = sc.cv
    pen = sc.pen("fixture")
    pipe = sc.pen("pipe:CW")
    y = _section(sc, x, y, "PLUMBING SYMBOLS", 440.0)
    out = []

    def row(label: str, ftype: Optional[str], abbr: Optional[str], draw) -> None:
        nonlocal y
        b = draw((x + 40.0, y))
        cv.text((x + 100.0, y), label, 7.0, valign="mid", role="legend")
        out.append({"label": label, "fixture_type": ftype, "abbreviation": abbr, "bbox": _db(sc, b)})
        y += 34.0

    def fd(c):
        cv.circle(c, 8.0, pen)
        cv.rect((c[0] - 5, c[1] - 5, c[0] + 5, c[1] + 5), pen)
        cv.line((c[0] - 5, c[1]), (c[0] + 5, c[1]), pen)
        cv.line((c[0], c[1] - 5), (c[0], c[1] + 5), pen)
        return (c[0] - 8, c[1] - 8, c[0] + 8, c[1] + 8)

    def co(c):
        cv.circle(c, 6.0, pen)
        cv.circle(c, 2.4, pen, fill=pen.color)
        return (c[0] - 6, c[1] - 6, c[0] + 6, c[1] + 6)

    def wco(c):
        cv.circle(c, 6.0, pen)
        cv.line((c[0] - 6, c[1]), (c[0] + 6, c[1]), pen)
        cv.line((c[0], c[1] - 6), (c[0], c[1] - 12), pen)
        return (c[0] - 6, c[1] - 12, c[0] + 6, c[1] + 6)

    def ball_valve(c):
        cv.line((c[0] - 30, c[1]), (c[0] - 8, c[1]), pipe)
        cv.line((c[0] + 8, c[1]), (c[0] + 30, c[1]), pipe)
        cv.polyline([(c[0] - 8, c[1] - 5), (c[0] + 8, c[1] + 5), (c[0] + 8, c[1] - 5), (c[0] - 8, c[1] + 5)], pen,
                    closed=True)
        cv.circle(c, 2.2, pen, fill=pen.color)
        return (c[0] - 30, c[1] - 6, c[0] + 30, c[1] + 6)

    def check_valve(c):
        cv.line((c[0] - 30, c[1]), (c[0] - 8, c[1]), pipe)
        cv.line((c[0] + 8, c[1]), (c[0] + 30, c[1]), pipe)
        cv.polyline([(c[0] - 8, c[1] - 5), (c[0] + 8, c[1] + 5), (c[0] + 8, c[1] - 5), (c[0] - 8, c[1] + 5)], pen,
                    closed=True)
        cv.line((c[0] - 8, c[1] + 7), (c[0] + 8, c[1] - 7), pen)
        return (c[0] - 30, c[1] - 7, c[0] + 30, c[1] + 7)

    def riser(c):
        cv.line((c[0] - 30, c[1]), (c[0] - 3.4, c[1]), pipe)
        cv.circle(c, 3.4, pipe)
        return (c[0] - 30, c[1] - 3.4, c[0] + 3.4, c[1] + 3.4)

    def tag(c):
        r = 5.5
        w = text_width("WC", 6.5) + 9
        cv.arc((c[0] + w / 2 - r, c[1]), r, -90, 90, pen)
        cv.arc((c[0] - w / 2 + r, c[1]), r, 90, 270, pen)
        cv.line((c[0] - w / 2 + r, c[1] - r), (c[0] + w / 2 - r, c[1] - r), pen)
        cv.line((c[0] - w / 2 + r, c[1] + r), (c[0] + w / 2 - r, c[1] + r), pen)
        cv.text(c, "WC", 6.5, anchor="c", valign="mid", role="tag")
        return (c[0] - w / 2, c[1] - r, c[0] + w / 2, c[1] + r)

    def keyed(c):
        pts = [(c[0] + 7.5 * math.cos(math.radians(a)), c[1] + 7.5 * math.sin(math.radians(a)))
               for a in range(0, 360, 60)]
        cv.polyline(pts, pen, closed=True)
        cv.text(c, "1", 6.5, anchor="c", valign="mid", role="note")
        arrow_leader(sc, (c[0] + 7.5, c[1] - 2), (c[0] + 30, c[1] - 12))
        return bbox_union([(c[0] - 7.5, c[1] - 7.5, c[0] + 7.5, c[1] + 7.5), (c[0], c[1] - 12, c[0] + 30, c[1])])

    row("FLOOR DRAIN (FD)", "floor_drain", "FD", fd)
    row("FLOOR CLEANOUT (CO)", "cleanout", "CO", co)
    row("WALL CLEANOUT (WCO)", "cleanout", "WCO", wco)
    row("BALL VALVE", "valve", "BV", ball_valve)
    row("CHECK VALVE", "valve", None, check_valve)
    row("PIPE TURNING UP / DOWN (RISER)", None, None, riser)
    row("FIXTURE / EQUIPMENT TAG - SEE SCHEDULE", None, None, tag)
    row("KEYED NOTE", None, None, keyed)
    return out


def _materials(sc: "SheetContext", x: float, y: float) -> None:
    cols = [("SYSTEM", 150.0, "l"), ("MATERIAL", 200.0, "l"), ("JOINTS", 110.0, "l")]
    table(sc, x, y, "PIPE MATERIAL SCHEDULE", cols,
          [["SANITARY / WASTE / VENT", "PVC DWV SCHEDULE 40", "SOLVENT WELD"],
           ["STORM DRAIN", "PVC DWV SCHEDULE 40", "SOLVENT WELD"],
           ["DOMESTIC WATER (CW/HW/HWR)", "COPPER TYPE L, HARD DRAWN", "SOLDER / PRESS"],
           ["NATURAL GAS", "BLACK STEEL SCHEDULE 40", "THREADED"],
           ["CONDENSATE DRAIN", "PVC SCHEDULE 40", "SOLVENT WELD"]])


def _mounting_heights(sc: "SheetContext", x: float, y: float) -> None:
    cols = [("FIXTURE", 200.0, "l"), ("STANDARD", 110.0, "c"), ("ADA", 110.0, "c")]
    table(sc, x, y, "STANDARD MOUNTING HEIGHTS", cols,
          [["LAVATORY (TO RIM)", "34\" AFF", "34\" AFF"], ["URINAL (TO RIM)", "24\" AFF", "17\" AFF"],
           ["WATER CLOSET (TO SEAT)", "15\" AFF", "17\"-19\" AFF"],
           ["WATER COOLER (TO SPOUT)", "41\" AFF", "36\" AFF"], ["HOSE BIBB", "24\" AFF", "-"]])


def _abbreviations(sc: "SheetContext", x: float, y: float) -> None:
    y = _section(sc, x, y, "ABBREVIATIONS", 400.0)
    for abbr, meaning in ABBREVIATIONS.items():
        sc.cv.text((x, y), abbr, 7.0, role="legend", bold=True)
        sc.cv.text((x + 60.0, y), meaning, 7.0, role="legend")
        y += 13.0


def _mechanical(sc: "SheetContext", x: float, y: float) -> None:
    cv = sc.cv
    duct = sc.pen("duct")
    eq = sc.pen("equip")
    y = _section(sc, x, y, "MECHANICAL SYMBOLS", 330.0)
    cv.line((x, y - 9), (x + 90, y - 9), duct)
    cv.line((x, y + 9), (x + 90, y + 9), duct)
    cv.text((x + 45, y), "18x12", 6.0, anchor="c", valign="mid", role="anno")
    cv.text((x + 110, y), "RECTANGULAR DUCT (W x D)", 7.0, valign="mid", role="legend")
    y += 40.0
    for supply, label in ((True, "SUPPLY DIFFUSER"), (False, "RETURN GRILLE")):
        cv.rect((x + 30, y - 12, x + 54, y + 12), eq)
        cv.line((x + 30, y - 12), (x + 54, y + 12), eq)
        if supply:
            cv.line((x + 30, y + 12), (x + 54, y - 12), eq)
        cv.text((x + 110, y), label, 7.0, valign="mid", role="legend")
        y += 40.0
    hidden = Pen(eq.width, eq.color, (4.0, 3.0), eq.layer)
    cv.rect((x + 12, y - 14, x + 72, y + 14), hidden)
    cv.text((x + 110, y), "EQUIPMENT ABOVE (HIDDEN)", 7.0, valign="mid", role="legend")
