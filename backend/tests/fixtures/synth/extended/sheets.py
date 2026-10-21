"""Non-plan sheets of the extended set: legend (P0.1), schedules (P2.0), riser diagram
(P2.1) and specifications (P3.0)."""
from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from ..canvas import text_width
from ..frame import frame
from ..geom import bbox_union, r3
from ..layout import HARD
from ..model import Label, size_text
from ..network import RISER_R
from ..styles import GRAY, HIDDEN_DASH, Pen
from ..symbols import arrow_leader, draw_tag_shape, hexagon_pts, notes_block, view_title, wrap
from ..tables import table
from . import annot
from .common import (ELEVATION, LEVELS, MATERIAL_NAMES, MATERIAL_RULES, RISERS, SCHEDULE, VALVE_SCHEDULE)

if TYPE_CHECKING:
    from ..context import SheetContext

_COS30 = math.cos(math.radians(30.0))


# ============================================================================ P0.1 legend
LINE_TYPES = [("SAN", "SANITARY WASTE / SOIL (S, W)"), ("VENT", "VENT (V)"), ("STORM", "STORM DRAIN (ST)"),
              ("CW", "DOMESTIC COLD WATER (CW)"), ("HW", "DOMESTIC HOT WATER (HW)"),
              ("HWR", "HOT WATER RETURN (HWR)"), ("GAS", "NATURAL GAS (G)")]
COMPONENT_LABELS = [("gate_valve", "GATE VALVE", None), ("ball_valve", "BALL VALVE", None),
                    ("check_valve", "CHECK VALVE", "CV"), ("balancing_valve", "BALANCING VALVE (CIRCUIT SETTER)", "BV"),
                    ("union", "UNION", None), ("strainer", "Y-STRAINER", None),
                    ("pt_port", "PRESSURE / TEMPERATURE PORT", "P/T"), ("cleanout", "IN-LINE CLEANOUT", "CO")]
ABBREVIATIONS = {
    "BV": "BALANCING VALVE", "CI": "CAST IRON (NO-HUB)", "CO": "CLEANOUT", "CU": "COPPER", "CV": "CHECK VALVE",
    "CW": "DOMESTIC COLD WATER", "DN": "DOWN", "(E)": "EXISTING", "EL": "ELEVATION", "EWC": "ELECTRIC WATER COOLER",
    "FD": "FLOOR DRAIN", "FF": "FINISHED FLOOR", "G": "NATURAL GAS", "HW": "DOMESTIC HOT WATER",
    "HWR": "HOT WATER RETURN", "JS": "JANITOR SINK", "LV": "LAVATORY", "P/T": "PRESSURE / TEMPERATURE PORT",
    "PVC": "POLYVINYL CHLORIDE", "S": "SANITARY", "SR": "STORM RISER", "ST": "STORM DRAIN", "UP": "UP",
    "UR": "URINAL", "V": "VENT", "VS": "VENT STACK", "VTR": "VENT THROUGH ROOF", "W": "WASTE",
    "WC": "WATER CLOSET", "WH": "WATER HEATER", "WR": "WATER RISER", "WS": "WASTE STACK",
}


def _section(sc: "SheetContext", x: float, y: float, title: str, width: float) -> float:
    sc.cv.text((x, y), title, 11.0, role="legend", bold=True)
    sc.cv.line((x, y + 5.0), (x + width, y + 5.0), sc.pen("legend"))
    return y + 30.0


def build_legend(sc: "SheetContext") -> None:
    area = frame(sc, "P0.1", ["PLUMBING SYMBOLS", "LEGEND"])
    x0, y0 = area[0] + 40.0, area[1] + 40.0
    cv = sc.cv
    line_types: list[dict[str, Any]] = []
    y = _section(sc, x0, y0, "PLUMBING PIPING", 460.0)
    for system, label in LINE_TYPES:
        cv.polyline([(x0, y), (x0 + 96.0, y)], sc.pen(f"pipe:{system}"))
        cv.text((x0 + 112.0, y), label, 7.0, valign="mid", role="legend")
        line_types.append({"system": system, "label": label, "bbox": annot.dbox(sc, (x0, y - 2.0, x0 + 96.0, y + 2.0))})
        y += 26.0
    symbols: list[dict[str, Any]] = []
    xs = x0 + 560.0
    y = _section(sc, xs, y0, "VALVES AND IN-LINE SPECIALTIES", 460.0)
    pipe = sc.pen("pipe:CW")
    pen = sc.pen("fixture")
    for kind, label, abbr in COMPONENT_LABELS:
        c = (xs + 48.0, y)
        cv.polyline([(xs + 10.0, y), (xs + 86.0, y)], pipe)
        b = annot.draw_symbol(cv, kind, c, (1.0, 0.0), pen)
        if kind == "pt_port":
            cv.text((c[0] + 4.6, c[1] + 10.2), "P/T", 5.0, anchor="l", valign="mid", role="anno")
        cv.text((xs + 110.0, y), label, 7.0, valign="mid", role="legend")
        symbols.append({"label": label, "kind": kind, "abbreviation": abbr,
                        "bbox": annot.dbox(sc, bbox_union([b, (xs + 10.0, y - 1.0, xs + 86.0, y + 1.0)]))})
        y += 34.0
    y = _section(sc, xs, y + 20.0, "PLUMBING SYMBOLS", 460.0)

    def row(label: str, kind: str, abbr, draw) -> None:
        nonlocal y
        b = draw((xs + 48.0, y))
        cv.text((xs + 110.0, y), label, 7.0, valign="mid", role="legend")
        symbols.append({"label": label, "kind": kind, "abbreviation": abbr, "bbox": annot.dbox(sc, b)})
        y += 34.0

    def riser_turn(c):
        cv.line((c[0] - 38, c[1]), (c[0] - RISER_R, c[1]), pipe)
        cv.circle(c, RISER_R, pipe)
        return (c[0] - 38, c[1] - RISER_R, c[0] + RISER_R, c[1] + RISER_R)

    def riser_pass(c):
        cv.circle(c, RISER_R, pipe)
        return (c[0] - RISER_R, c[1] - RISER_R, c[0] + RISER_R, c[1] + RISER_R)

    def fd(c):
        cv.circle(c, 7.5, pen)
        cv.rect((c[0] - 4.7, c[1] - 4.7, c[0] + 4.7, c[1] + 4.7), pen)
        cv.line((c[0] - 4.7, c[1]), (c[0] + 4.7, c[1]), pen)
        cv.line((c[0], c[1] - 4.7), (c[0], c[1] + 4.7), pen)
        return (c[0] - 7.5, c[1] - 7.5, c[0] + 7.5, c[1] + 7.5)

    def tag(c):
        return draw_tag_shape(sc, c, "WC", "oval")

    def keyed(c):
        cv.polyline(hexagon_pts(c, 7.5), sc.pen("note"), closed=True)
        cv.text(c, "1", 6.5, anchor="c", valign="mid", role="note")
        arrow_leader(sc, (c[0] + 7.5, c[1] - 2), (c[0] + 30, c[1] - 12))
        return (c[0] - 7.5, c[1] - 12, c[0] + 30, c[1] + 7.5)

    def enlarged(c):
        anno = sc.pen("anno")
        cv.rect((c[0] - 38, c[1] - 12, c[0] + 38, c[1] + 12), Pen(0.8, anno.color, HIDDEN_DASH, anno.layer))
        cv.text((c[0], c[1] + 1), "SEE 1/P1.1", 5.5, anchor="c", valign="mid", role="anno")
        return (c[0] - 38, c[1] - 12, c[0] + 38, c[1] + 12)

    row("PIPE TURNING UP / DOWN (RISER) - SEE RISER TAG AND NOTE", "riser_turn", None, riser_turn)
    row("RISER PASSING THROUGH THIS LEVEL", "riser_pass", None, riser_pass)
    row("FLOOR DRAIN (FD)", "floor_drain", "FD", fd)
    row("FIXTURE / EQUIPMENT TAG - SEE SCHEDULE", "fixture_tag", None, tag)
    row("KEYED NOTE", "keyed_note", None, keyed)
    row("ENLARGED PLAN CALLOUT", "enlarged_plan_callout", None, enlarged)
    xa = xs + 560.0
    y = _section(sc, xa, y0, "ABBREVIATIONS", 400.0)
    for abbr, meaning in ABBREVIATIONS.items():
        cv.text((xa, y), abbr, 7.0, role="legend", bold=True)
        cv.text((xa + 60.0, y), meaning, 7.0, role="legend")
        y += 13.0
    sc.truth.extra["legend"] = {"line_types": line_types, "symbols": symbols, "abbreviations": dict(ABBREVIATIONS)}


# ============================================================================ P2.0 schedules
_COLS = [("TAG", 54.0, "c"), ("DESCRIPTION", 330.0, "l"), ("CW", 46.0, "c"), ("HW", 46.0, "c"), ("HWR", 46.0, "c"),
         ("W", 46.0, "c"), ("V", 46.0, "c"), ("G", 46.0, "c")]
_SYS_COLS = ["CW", "HW", "HWR", "SAN", "VENT", "GAS"]


def build_schedules(sc: "SheetContext") -> None:
    area = frame(sc, "P2.0", ["PLUMBING", "SCHEDULES"])
    x0, y0 = area[0] + 40.0, area[1] + 40.0
    rows = [[tag, desc] + [size_text(conn[s]) if s in conn else "-" for s in _SYS_COLS]
            for tag, _, desc, conn in SCHEDULE]
    tb = table(sc, x0, y0, "PLUMBING FIXTURE CONNECTION SCHEDULE", _COLS, rows)
    y = notes_block(sc, x0, tb[3] + 22.0, 620.0, "NOTES:", [
        "PIPE SIZES SHOWN ARE MINIMUM BRANCH SIZES TO EACH FIXTURE.",
        "PROVIDE STOPS ON ALL SUPPLIES. PROVIDE INSULATION KITS ON EXPOSED LAVATORY PIPING (ADA).",
    ])
    sc.truth.extra["schedule"] = [{"tag": tag, "fixture_type": ftype, "description": desc, "connections": dict(conn)}
                                  for tag, ftype, desc, conn in SCHEDULE]
    # valve and specialty schedule: symbol drawn in the first column
    xv = x0 + 760.0
    cols = [("SYMBOL", 90.0, "c"), ("TYPE", 170.0, "l"), ("DESCRIPTION", 400.0, "l")]
    vrows = [["", name, desc] for _, name, desc in VALVE_SCHEDULE]
    vt = table(sc, xv, y0, "VALVE AND SPECIALTY SCHEDULE", cols, vrows)
    pipe, pen = sc.pen("pipe:CW"), sc.pen("fixture")
    out = []
    for i, (kind, name, desc) in enumerate(VALVE_SCHEDULE):
        cy = y0 + 24.0 + 20.0 + 19.0 * i + 9.5
        c = (xv + 45.0, cy - (3.0 if kind == "pt_port" else 0.0))
        sc.cv.polyline([(xv + 12.0, c[1]), (xv + 78.0, c[1])], pipe)
        b = annot.draw_symbol(sc.cv, kind, c, (1.0, 0.0), pen, side=-1.0 if kind == "pt_port" else 1.0)
        out.append({"type": kind, "name": name, "description": desc, "symbol_bbox": annot.dbox(sc, b)})
    sc.truth.extra["valve_schedule"] = out
    del y, vt


# ============================================================================ P2.1 riser diagram
ZF = 330.0 / 14.0  # sheet points per foot of elevation (diagram is NTS)
_H = {"WS-1": 150.0, "VS-1": 380.0, "VS-2": 610.0, "SR-1": 840.0, "WR-1": 1070.0, "WR-2": 1300.0}
_STUB = 100.0
#: (riser tag, level) -> (stub direction -1 left / +1 right, text)
_STUBS = {
    ("WS-1", "LEVEL 1"): (1, "TO 4\" BUILDING DRAIN"), ("WS-1", "LEVEL 2"): (-1, "FROM LEVEL 2 RESTROOMS"),
    ("VS-1", "LEVEL 1"): (-1, "FROM LEVEL 1 VENTS"), ("VS-2", "LEVEL 2"): (-1, "FROM LEVEL 2 VENTS"),
    ("SR-1", "LEVEL 1"): (1, "TO STORM BELOW SLAB"), ("WR-1", "LEVEL 1"): (-1, "FROM 2\" CW SERVICE"),
    ("WR-1", "LEVEL 2"): (-1, "TO LEVEL 2 RESTROOMS"), ("WR-2", "LEVEL 1"): (-1, "FROM WH-1"),
    ("WR-2", "LEVEL 2"): (-1, "TO LEVEL 2 RESTROOMS"),
}
_TOKEN = {"SAN": "S", "VENT": "V", "STORM": "ST", "CW": "CW", "HW": "HW"}


def _E(h: float, z_ft: float) -> tuple[float, float, float]:
    """Model point of an elevation-diagram point: h sheet pt right, z feet up (iso trick:
    x = -y makes the isometric projection a plain elevation, fittings stay 3-D)."""
    a = h / (2.0 * _COS30)
    return (a, -a, z_ft * ZF)


def build_risers(sc: "SheetContext") -> None:
    area = frame(sc, "P2.1", ["PLUMBING RISER", "DIAGRAMS"])
    origin = (area[0] + 300.0, area[1] + 860.0)
    vc = sc.view("PLUMBING RISER DIAGRAM", "riser", origin, number="1", scale_text="NONE", pts_per_ft=None,
                 iso_unit=1.0)
    net = vc.net
    P = vc.P
    gray = Pen(0.4, GRAY, (14.0, 4.0), sc.opts.layer("grid"))
    levels_out = []
    for name, el, text in LEVELS:
        a, b = P(_E(-240.0, el)), P(_E(1440.0, el))
        sc.cv.line(a, b, gray)
        vc.track((a[0], a[1] - 1, b[0], b[1] + 1))
        vc.obs.add_polyline([a, b], 0.25)
        tb = vc.text((a[0] + 2.0, a[1] - 4.0), text, 7.5, anchor="l", valign="base", role="anno", bold=True)
        levels_out.append({"name": name, "elevation_ft": el, "text": text, "text_bbox": annot.dbox(sc, tb),
                           "line_y": r3(a[1] * sc.truth.scale)})
    risers_out = []
    texts: list[tuple[tuple[float, float, float], str]] = []
    for r in RISERS:
        h = _H[r.tag]
        zb, zt = ELEVATION[r.bottom], ELEVATION[r.top]
        top = zt + (1.4 if r.vtr else 0.0)
        mat = "CU" if r.system in ("CW", "HW") else "CI"
        lab = f"{size_text(r.size_in)}{_TOKEN[r.system]} {mat}"
        stack = net.add(r.system, r.size_in, [_E(h, zb), _E(h, top)], name=f"riser_{r.tag.lower().replace('-', '')}",
                        labels=[Label(pref=0.62 if r.vertical_lf > 14 else 0.55, text=lab)])
        pipe_ids = [stack.name]
        # horizontal connections at the levels where the riser turns on the plans
        for level, (kind, _) in r.marks.items():
            if kind != "turn":
                continue
            z = ELEVATION[level]
            side, what = _STUBS[(r.tag, level)]
            h2 = h + side * _STUB
            nm = f"{stack.name}_{level[-1]}"
            pts = [_E(h2, z), _E(h, z)] if z == zb else [_E(h, z), _E(h2, z)]
            net.add(r.system, r.size_in, pts, name=nm, labels=False)
            pipe_ids.append(nm)
            texts.append((_E((h + h2) / 2.0, z), what))
            if r.system in ("CW", "HW") and z == zb:
                annot.component(vc, "ball_valve", stack, _E(h, zb + 2.5), level="LEVEL 1")
        if r.vtr:
            texts.append((_E(h, top + 0.35), "VTR"))
        if r.system == "STORM":
            c = P(_E(h, top))
            vc.cv.circle((c[0], c[1] - 6.0), 6.0, vc.pen("fixture"))
            vc.cv.circle((c[0], c[1] - 6.0), 3.0, vc.pen("fixture"))
            vc.track((c[0] - 6, c[1] - 12, c[0] + 6, c[1]))
            vc.obs.add_box((c[0] - 6, c[1] - 12, c[0] + 6, c[1]), HARD)
            texts.append((_E(h, top + 0.75), "ROOF DRAIN RD-1"))
        tag_at = P(_E(h, (zb + zt) / 2.0 + (3.5 if r.vertical_lf > 14 else 0.0)))
        vc.tag(r.tag, (tag_at[0] - 3, tag_at[1] - 3, tag_at[0] + 3, tag_at[1] + 3), prefer="E", max_dist=30.0)
        risers_out.append({"tag": r.tag, "system": r.system, "size_in": r.size_in, "bottom": r.bottom, "top": r.top,
                           "x": r3(P(_E(h, 0))[0] * sc.truth.scale), "pipe_ids": pipe_ids, "label": lab})

    def annotate() -> None:
        for m, text in texts:
            p = P(m)
            vc.text((p[0], p[1] - 4.0), text, 6.5, anchor="c", valign="bottom", role="anno")

    vc.after_layout(annotate)
    vc.finish()
    ext = vc.view.extent
    assert ext is not None
    view_title(sc, ext[0], ext[3] + 40.0, "1", "PLUMBING RISER DIAGRAM", "NONE")
    notes = ["VERTICAL PIPE LENGTHS ARE FLOOR TO FLOOR (FF EL) AS SHOWN. DIAGRAM IS NOT TO SCALE.",
             "ALL RISERS ARE ABOVE GRADE: CAST IRON NO-HUB (DRAINAGE / VENT) AND COPPER TYPE L (WATER).",
             "PROVIDE A CLEANOUT AT THE BASE OF EACH STACK AND A BALL VALVE AT THE BASE OF EACH WATER RISER."]
    y = notes_block(sc, ext[0], ext[3] + 90.0, 700.0, "RISER NOTES:", notes)
    annot.record_notes(sc, "RISER NOTES:", notes, ext[0], ext[3] + 90.0, y, 700.0, keyed_=False)
    sc.truth.extra["riser_diagram"] = {"view_index": vc.view.index, "levels": levels_out, "risers": risers_out,
                                       "diagram_scale": "NONE"}


# ============================================================================ P3.0 specifications
SPEC_SECTIONS: list[tuple[str, str, list[str]]] = [
    ("22 05 00", "COMMON WORK RESULTS FOR PLUMBING", [
        "1.1 THE PLUMBING CONTRACTOR SHALL FURNISH ALL LABOR, MATERIALS AND EQUIPMENT FOR COMPLETE AND OPERATING "
        "SYSTEMS AS SHOWN ON THE DRAWINGS AND SPECIFIED HEREIN.",
        "1.2 PIPE MATERIALS SHALL BE AS SPECIFIED IN THE INDIVIDUAL SECTIONS BELOW. WHERE A MATERIAL IS WRITTEN "
        "IN A PIPE LABEL ON THE DRAWINGS IT SHALL AGREE WITH THESE SPECIFICATIONS.",
        "1.3 ABOVE GRADE: ALL PIPING ABOVE THE LEVEL 1 SLAB. BELOW GRADE: PIPING IN OR UNDER THE LEVEL 1 SLAB.",
    ]),
    ("22 05 23", "GENERAL-DUTY VALVES FOR PLUMBING PIPING", [
        "2.1 BALL VALVES: TWO-PIECE BRONZE BODY, FULL PORT, CHROME PLATED BALL, 600 PSI WOG.",
        "2.2 GATE VALVES: BRONZE BODY, RISING STEM, CLASS 125. CHECK VALVES: SWING TYPE, BRONZE, CLASS 125.",
        "2.3 BALANCING VALVES: CALIBRATED CIRCUIT SETTER WITH P/T PORTS AND MEMORY STOP.",
        "2.4 STRAINERS: Y-PATTERN, BRONZE BODY, 20 MESH STAINLESS STEEL SCREEN.",
    ]),
    ("22 05 29", "HANGERS AND SUPPORTS FOR PLUMBING PIPING", [
        "3.1 MAXIMUM HANGER SPACING: CAST IRON 5'-0\" AND AT EVERY JOINT; COPPER 1 1/4\" AND SMALLER 6'-0\", "
        "1 1/2\" AND LARGER 10'-0\"; STEEL 10'-0\"; PVC 4'-0\".",
    ]),
    ("22 11 16", "DOMESTIC WATER PIPING", [
        "2.1 DOMESTIC COLD, HOT AND HOT WATER RETURN PIPING ABOVE GRADE: COPPER TUBE, ASTM B88, TYPE L, HARD "
        "DRAWN, WROUGHT COPPER FITTINGS, LEAD-FREE SOLDER OR PRESS JOINTS.",
    ]),
    ("22 13 16", "SANITARY WASTE AND VENT PIPING", [
        "2.1 ABOVE GRADE SOIL, WASTE AND VENT: SERVICE WEIGHT CAST IRON SOIL PIPE AND FITTINGS, NO-HUB, ASTM "
        "A888 / CISPI 301, WITH HEAVY DUTY SHIELDED NO-HUB COUPLINGS (ASTM C1540).",
        "2.2 BELOW GRADE SOIL, WASTE AND VENT: PVC SCHEDULE 40 DWV, ASTM D2665, SOLVENT CEMENT JOINTS.",
    ]),
    ("22 14 13", "FACILITY STORM DRAINAGE PIPING", [
        "2.1 ABOVE GRADE STORM DRAINAGE: SERVICE WEIGHT CAST IRON SOIL PIPE AND FITTINGS, NO-HUB, WITH HEAVY "
        "DUTY SHIELDED COUPLINGS.",
        "2.2 BELOW GRADE STORM DRAINAGE: PVC SCHEDULE 40 DWV, ASTM D2665, SOLVENT CEMENT JOINTS.",
    ]),
    ("23 11 23", "FACILITY NATURAL-GAS PIPING", [
        "2.1 NATURAL GAS PIPING ABOVE GRADE: BLACK STEEL PIPE, ASTM A53, SCHEDULE 40, WITH THREADED MALLEABLE "
        "IRON FITTINGS (2\" AND SMALLER).",
    ]),
]
#: (section, paragraph index) -> [(system, location)] the paragraph sets the material for.
_SPEC_RULE_PARAS: dict[tuple[str, int], list[tuple[str, str]]] = {
    ("22 11 16", 0): [("CW", "above_grade"), ("HW", "above_grade"), ("HWR", "above_grade")],
    ("22 13 16", 0): [("SAN", "above_grade"), ("VENT", "above_grade")],
    ("22 13 16", 1): [("SAN", "below_grade"), ("VENT", "below_grade")],
    ("22 14 13", 0): [("STORM", "above_grade")],
    ("22 14 13", 1): [("STORM", "below_grade")],
    ("23 11 23", 0): [("GAS", "above_grade")],
}


def build_specs(sc: "SheetContext") -> None:
    area = frame(sc, "P3.0", ["PLUMBING", "SPECIFICATIONS"])
    col_w, gap, size = 470.0, 50.0, 6.5
    x, y = area[0] + 40.0, area[1] + 40.0
    y_max = area[3] - 120.0
    lead = size * 1.4
    sections_out = []
    rules_out = []
    for number, title, paras in SPEC_SECTIONS:
        heading = f"SECTION {number} - {title}"
        need = 22.0 + sum(len(wrap(p, size, col_w - 12.0)) * lead + 6.0 for p in paras)
        if y + need > y_max:
            x, y = x + col_w + gap, area[1] + 40.0
        hb = sc.cv.text((x, y), heading, 8.0, role="note", bold=True)
        sc.cv.line((x, y + 2.5), (x + text_width(heading, 8.0, True), y + 2.5), sc.pen("anno"))
        y += 16.0
        paras_out = []
        for i, para in enumerate(paras):
            boxes = []
            for j, line in enumerate(wrap(para, size, col_w - 12.0)):
                boxes.append(sc.cv.text((x + (0.0 if j == 0 else 12.0), y), line, size, role="note"))
                y += lead
            y += 6.0
            pb = annot.dbox(sc, bbox_union(boxes))
            paras_out.append({"text": para, "bbox": pb})
            for system, loc in _SPEC_RULE_PARAS.get((number, i), []):
                mat, sec = MATERIAL_RULES[(system, loc)]
                assert sec == number, (system, loc, sec, number)
                rules_out.append({"system": system, "location": loc, "material": mat,
                                  "material_name": MATERIAL_NAMES[mat], "section": number, "paragraph": i,
                                  "text": para, "bbox": pb})
        sections_out.append({"number": number, "title": title, "heading_bbox": annot.dbox(sc, hb),
                             "paragraphs": paras_out})
        y += 10.0
    assert {(r["system"], r["location"]) for r in rules_out} == set(MATERIAL_RULES)
    sc.truth.extra["specifications"] = {"sections": sections_out, "material_rules": rules_out}
