"""Generate estimator-style manual takeoffs of ``set_basic.pdf`` from its ground truth.

Run from ``backend/``::

    .venv/bin/python tests/fixtures/manual_takeoffs/make_manual_takeoffs.py

Reads ``tests/fixtures/generated/set_basic.truth.json`` (never modifies it) and writes three
manual takeoffs in different house styles, plus ``expected.json`` with the comparison
outcome each one must produce against a takeoff equal to the truth:

* ``estimator_a_single_sheet.xlsx`` — one worksheet with title rows, section headings
  (``SANITARY WASTE``, ``DOMESTIC COLD WATER`` …), Size / System / Material columns,
  pricing columns, subtotal rows, an insulation and a hanger line. Whole-foot rounding.
* ``estimator_b_markups.csv`` — a takeoff-software markup export: one row per sheet and
  item, ``Subject`` text only (``2" CW TYPE L COPPER``), lengths as feet-inches, fittings
  without a system.
* ``estimator_c_by_system.xlsx`` — one tab per system group with a different header
  vocabulary (*Material Description, Dia., Service, Takeoff Qty, U/M*), the header on row 3,
  a fixtures tab keyed by tag, and a Summary tab that must not be read (it repeats totals).

Each file carries three deliberate human differences: a missed fixture, an extra valve
that is not on the drawings, and a size typo.

The comparison keys in ``expected.json`` are ``app.benchmark.compare.key_string`` values:
``category|system|item type|size|N`` (``*`` = across systems).
"""
from __future__ import annotations

import csv
import io
import json
from collections import defaultdict
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font

HERE = Path(__file__).resolve().parent
TRUTH = HERE.parent / "generated" / "set_basic.truth.json"

SYSTEM_ORDER = ["SAN", "VENT", "STORM", "CW", "HW", "HWR", "GAS", "CD"]
SECTION = {
    "SAN": "SANITARY WASTE", "VENT": "VENT", "STORM": "STORM DRAINAGE", "CW": "DOMESTIC COLD WATER",
    "HW": "DOMESTIC HOT WATER", "HWR": "HOT WATER RETURN", "GAS": "NATURAL GAS", "CD": "CONDENSATE",
}
MATERIAL = {
    "SAN": "PVC DWV SCH 40", "VENT": "PVC DWV SCH 40", "STORM": "PVC DWV SCH 40", "CW": "TYPE L COPPER",
    "HW": "TYPE L COPPER", "HWR": "TYPE L COPPER", "GAS": "SCH 40 BLACK STEEL", "CD": "PVC SCH 40",
}
DWV = {"SAN", "VENT", "STORM"}
FIXTURE_TEXT = {
    "water_closet": "WATER CLOSET", "urinal": "URINAL", "lavatory": "LAVATORY", "sink": "SINK",
    "mop_sink": "MOP SINK", "floor_drain": "FLOOR DRAIN", "cleanout": "CLEANOUT", "drinking_fountain": "ELECTRIC WATER COOLER",
    "water_heater": "WATER HEATER", "expansion_tank": "EXPANSION TANK", "hose_bibb": "HOSE BIBB", "roof_drain": "ROOF DRAIN",
    "backflow_preventer": "REDUCED PRESSURE BACKFLOW PREVENTER",
}
FIXTURE_ORDER = list(FIXTURE_TEXT)


def size_text(size: float) -> str:
    whole = int(size)
    frac = round(size - whole, 3)
    fracs = {0.25: "1/4", 0.5: "1/2", 0.75: "3/4"}
    if frac == 0:
        return f'{whole}"'
    return f'{fracs[frac]}"' if whole == 0 else f'{whole}-{fracs[frac]}"'


def ft_in(lf: float) -> str:
    inches = round(lf * 12)
    return f"{inches // 12}'-{inches % 12}\""


def fitting_text(ftype: str, system: str) -> str:
    if system in DWV:
        return {
            "elbow_90": "1/4 BEND", "elbow_45": "1/8 BEND", "tee": "SANITARY TEE", "wye": "COMBO WYE",
            "cross": "DOUBLE SANITARY TEE", "reducer": "REDUCER",
        }[ftype]
    return {"elbow_90": "90 ELL", "elbow_45": "45 ELL", "tee": "TEE", "wye": "WYE", "cross": "CROSS", "reducer": "REDUCER"}[ftype]


def load_truth() -> dict:
    truth = json.loads(TRUTH.read_text())
    pipe = defaultdict(float)  # (system, size) -> LF
    pipe_sheet = defaultdict(float)  # (sheet, system, size) -> LF
    fit = defaultdict(int)  # (system, type, size) -> n
    fit_sheet = defaultdict(int)  # (sheet, type, size) -> n
    fix = defaultdict(int)  # (type, tag) -> n
    fix_sheet = defaultdict(int)  # (sheet, type) -> n
    for page in truth["pages"]:
        sheet = page["sheet_number"]
        for p in page["pipes"]:
            if p["counted"] and not p["existing"]:
                pipe[(p["system"], float(p["size_in"]))] += p["length_ft"]
                pipe_sheet[(sheet, p["system"], float(p["size_in"]))] += p["length_ft"]
        for f in page["fittings"]:
            if f["counted"] and not f["existing"]:
                fit[(f["system"], f["type"], float(f["size_in"]))] += 1
                fit_sheet[(sheet, f["type"], float(f["size_in"]))] += 1
        for f in page["fixtures"]:
            if f["counted"]:
                fix[(f["type"], f["tag"])] += 1
                fix_sheet[(sheet, f["type"])] += 1
    return {"pipe": pipe, "pipe_sheet": pipe_sheet, "fit": fit, "fit_sheet": fit_sheet, "fix": fix, "fix_sheet": fix_sheet}


def _sys_rank(code: str) -> int:
    return SYSTEM_ORDER.index(code)


# ------------------------------------------------------------------- estimator A

def estimator_a(t: dict) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Takeoff"
    ws.append(["MANUAL TAKEOFF - SET BASIC (SYNTHETIC TEST DATA)"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append(["Estimator: A. Example", None, None, "Date: 2026-10-01"])
    ws.append([])
    ws.append(["Item #", "Description", "Size", "System", "Material", "Qty", "Unit", "Unit Cost", "Total $", "Notes"])
    for c in ws[4]:
        c.font = Font(bold=True)
    item = 0

    def add(desc, size, system, material, qty, unit, notes=None):
        nonlocal item
        item += 1
        cost = 4.25 if unit == "LF" else 18.5
        ws.append([item, desc, size, system, material, qty, unit, cost, round(cost * qty, 2), notes])

    for code in SYSTEM_ORDER:
        sizes = sorted(size for (s, size) in t["pipe"] if s == code)
        if not sizes:
            continue
        ws.append([None, SECTION[code]])
        subtotal = 0
        for size in sizes:
            lf = round(t["pipe"][(code, size)])
            shown = size
            if code == "VENT" and size == 3.0:
                shown = 2.0  # deliberate: 3" vent typed as 2"
            desc = "PVC DWV PIPE" if code in DWV else ("BLACK STEEL PIPE" if code == "GAS" else ("PVC CONDENSATE PIPE" if code == "CD" else "COPPER PIPE"))
            add(desc, size_text(shown), code, MATERIAL[code], lf, "LF")
            subtotal += lf
        for (s, ftype, size), n in sorted(t["fit"].items(), key=lambda kv: (kv[0][1], kv[0][2])):
            if s == code:
                add(fitting_text(ftype, code), size_text(size), code, None, n, "EA")
        ws.append([None, f"SUBTOTAL {SECTION[code]}", None, None, None, subtotal, "LF"])
        ws.append([])
    ws.append([None, "VALVES"])
    add('3/4" BALL VALVE, FULL PORT', None, "CW", "BRONZE", 4, "EA", "Deliberate: not on the drawings")
    ws.append([])
    ws.append([None, "FIXTURES & EQUIPMENT"])
    for (ftype, tag), n in sorted(t["fix"].items(), key=lambda kv: (FIXTURE_ORDER.index(kv[0][0]), kv[0][1])):
        qty = n - 1 if ftype == "floor_drain" else n  # deliberate: one floor drain missed
        add(f"{FIXTURE_TEXT[ftype]} ({tag})", None, None, None, qty, "EA")
    ws.append([])
    ws.append([None, "MISCELLANEOUS"])
    add('PIPE INSULATION 1/2" - 2" FIBERGLASS', None, "CW", None, 150, "LF")
    add("HANGERS AND SUPPORTS", None, None, None, 120, "EA")
    ws.append([None, "GRAND TOTAL", None, None, None, None, None, None, 99999.0])
    for col, width in zip("ABCDEFGHIJ", (8, 40, 10, 8, 22, 8, 6, 10, 10, 30)):
        ws.column_dimensions[col].width = width
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------------- estimator B

def estimator_b(t: dict) -> bytes:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(["Subject", "Page Label", "Length", "Count", "Layer", "Comments"])
    pipe_names = {
        "SAN": "SAN PVC DWV", "VENT": "VENT PVC DWV", "STORM": "STORM PVC DWV", "CW": "CW TYPE L COPPER",
        "HW": "HW TYPE L COPPER", "HWR": "HWR TYPE L COPPER", "GAS": "GAS BLACK STEEL", "CD": "CD PVC SCH 40",
    }
    for (sheet, code, size), lf in sorted(t["pipe_sheet"].items(), key=lambda kv: (kv[0][0], _sys_rank(kv[0][1]), kv[0][2])):
        shown = 1.0 if (code == "GAS" and size == 0.75) else size  # deliberate: 3/4" gas typed as 1"
        w.writerow([f"{size_text(shown)} {pipe_names[code]}", sheet, ft_in(lf), "", f"P-{code}", ""])
    names = {"elbow_90": "90 ELBOW", "elbow_45": "45 ELBOW", "tee": "TEE", "wye": "WYE", "cross": "CROSS", "reducer": "REDUCER"}
    for (sheet, ftype, size), n in sorted(t["fit_sheet"].items()):
        w.writerow([f"{size_text(size)} {names[ftype]}", sheet, "", n, "P-FITTINGS", ""])
    missed = False
    for (sheet, ftype), n in sorted(t["fix_sheet"].items()):
        if ftype == "lavatory" and not missed:
            n -= 1  # deliberate: one lavatory missed
            missed = True
        if n:
            w.writerow([FIXTURE_TEXT[ftype], sheet, "", n, "P-FIXTURES", ""])
    w.writerow(['1/2" BALL VALVE', "P1.0A", "", 2, "P-VALVES", "Deliberate: not on the drawings"])
    return out.getvalue().encode("utf-8")


# ------------------------------------------------------------------- estimator C

def estimator_c(t: dict) -> bytes:
    wb = Workbook()
    summary = wb.active
    summary.title = "Summary"
    summary.append(["System", "Total LF", "Material $"])
    for code in SYSTEM_ORDER:
        summary.append([SECTION[code], round(sum(v for (s, _), v in t["pipe"].items() if s == code)), 1000.0])

    service = {"SAN": "SAN", "VENT": "VENT", "STORM": "STORM", "CW": "DCW", "HW": "DHW", "HWR": "DHWR", "GAS": "GAS", "CD": "COND"}
    tabs = [("Domestic Water", ["CW", "HW", "HWR"]), ("Sanitary & Vent", ["SAN", "VENT"]), ("Storm", ["STORM"]),
            ("Gas & Condensate", ["GAS", "CD"])]
    for title, codes in tabs:
        ws = wb.create_sheet(title)
        ws.append([f"{title.upper()} TAKEOFF"])
        ws.append([])
        header = ["Material Description", "Dia.", "Takeoff Qty", "U/M", "Material $"]
        with_service = title != "Storm"  # the Storm tab relies on its name for the system
        if with_service:
            header.insert(2, "Service")
        ws.append(header)
        for code in codes:
            for size in sorted(size for (s, size) in t["pipe"] if s == code):
                lf = round(t["pipe"][(code, size)])
                shown = 8.0 if (code == "STORM" and size == 6.0) else size  # deliberate: 6" storm typed as 8
                row = [MATERIAL[code] + " PIPE", shown, lf, "LF", 0.0]
                if with_service:
                    row.insert(2, service[code])
                ws.append(row)
            for (s, ftype, size), n in sorted(t["fit"].items(), key=lambda kv: (kv[0][1], kv[0][2])):
                if s == code:
                    prefix = "" if code in DWV else ("COPPER " if code in ("CW", "HW", "HWR") else "")
                    row = [prefix + fitting_text(ftype, code), size, n, "EA", 0.0]
                    if with_service:
                        row.insert(2, service[code])
                    ws.append(row)
        if title == "Domestic Water":
            ws.append(["GATE VALVE", 2, "DCW", 1, "EA", 0.0])  # deliberate: not on the drawings
        ws.append(["TOTAL"] + [None] * (len(header) - 1))

    fx = wb.create_sheet("Fixtures")
    fx.append(["PLUMBING FIXTURES AND EQUIPMENT"])
    fx.append([])
    fx.append(["Tag", "Fixture", "Qty", "Remarks"])
    tags = {"SINK": "SK-1", "JS": "MS-1"}
    for (ftype, tag), n in sorted(t["fix"].items(), key=lambda kv: (FIXTURE_ORDER.index(kv[0][0]), kv[0][1])):
        qty = n - 1 if ftype == "water_closet" else n  # deliberate: one water closet missed
        fx.append([tags.get(tag, f"{tag}-1"), FIXTURE_TEXT[ftype] + ", COMMERCIAL GRADE", qty, None])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------- expected

def expected() -> dict:
    return {
        "source_truth": "tests/fixtures/generated/set_basic.truth.json",
        "note": (
            "Statuses each manual takeoff must produce against a takeoff equal to the truth (counted plan views, "
            "new work). Every row not listed has status 'match'. Keys: category|system|item type|size|N."
        ),
        "files": {
            "estimator_a_single_sheet.xlsx": {
                "style": "Single worksheet, section headings, Size/System/Material columns, pricing and subtotal rows.",
                "deliberate": [
                    "Missed one floor drain (6 of 7).",
                    'Added 4 x 3/4" CW ball valves that are not on the drawings.',
                    'Typed the 3" vent as 2".',
                ],
                "granularity": {"fitting": "system", "valve": "system"},
                "rows": {
                    "pipe|VENT||2|N": "under",
                    "pipe|VENT||3|N": "extra",
                    "fixture|*|floor_drain||N": "over",
                    "valve|CW|valve|0.75|N": "missing",
                },
                "not_compared": {"subtotal": 9, "insulation": 1, "hangers": 1},
            },
            "estimator_b_markups.csv": {
                "style": "Markup export: Subject text only, one row per sheet, feet-inch lengths, fittings without a system.",
                "deliberate": [
                    "Missed one lavatory (7 of 8).",
                    'Added 2 x 1/2" ball valves that are not on the drawings.',
                    'Typed the 3/4" gas pipe as 1".',
                ],
                "granularity": {"fitting": "all", "valve": "all"},
                "rows": {
                    "pipe|GAS||1|N": "missing",
                    "pipe|GAS||0.75|N": "extra",
                    "fixture|*|lavatory||N": "over",
                    "valve|*|valve|0.5|N": "missing",
                },
                "not_compared": {},
            },
            "estimator_c_by_system.xlsx": {
                "style": "Tab per system group, Material Description / Dia. / Service / Takeoff Qty / U/M, Summary tab.",
                "deliberate": [
                    "Missed one water closet (8 of 9).",
                    'Added a 2" CW gate valve that is not on the drawings.',
                    'Typed the 6" storm pipe as 8.',
                ],
                "granularity": {"fitting": "system", "valve": "system"},
                "rows": {
                    "pipe|STORM||8|N": "missing",
                    "pipe|STORM||6|N": "extra",
                    "fixture|*|water_closet||N": "over",
                    "valve|CW|valve|2|N": "missing",
                },
                "not_compared": {"subtotal": 4},
                "excluded_worksheets": ["Summary"],
            },
        },
    }


def main() -> None:
    t = load_truth()
    (HERE / "estimator_a_single_sheet.xlsx").write_bytes(estimator_a(t))
    (HERE / "estimator_b_markups.csv").write_bytes(estimator_b(t))
    (HERE / "estimator_c_by_system.xlsx").write_bytes(estimator_c(t))
    (HERE / "expected.json").write_text(json.dumps(expected(), indent=2) + "\n")
    print("wrote", ", ".join(p.name for p in sorted(HERE.glob("estimator_*"))), "and expected.json")


if __name__ == "__main__":
    main()
