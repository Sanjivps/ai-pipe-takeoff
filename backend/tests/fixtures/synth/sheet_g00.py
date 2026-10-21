"""G0.0 — COVER SHEET AND SHEET INDEX (fictional project data)."""
from __future__ import annotations

from typing import TYPE_CHECKING

from .frame import PROJECT, frame
from .symbols import notes_block
from .tables import table

if TYPE_CHECKING:
    from .context import SheetContext

SHEET_NUMBER = "G0.0"
TITLE_LINES = ["COVER SHEET AND", "SHEET INDEX"]
INDEX = [
    ("G0.0", "COVER SHEET AND SHEET INDEX"),
    ("MP1.0", "MECHANICAL AND PLUMBING SYMBOLS LEGEND"),
    ("P1.0A", "PLUMBING PLAN"),
    ("P1.0B", "PLUMBING PLAN - AREA B"),
    ("P1.1", "PLUMBING PARTIAL PLANS AND RISERS"),
    ("P2.0", "PLUMBING SCHEDULES AND DETAILS"),
    ("M1.0", "MECHANICAL PLAN"),
]


def build(sc: "SheetContext") -> None:
    area = frame(sc, SHEET_NUMBER, TITLE_LINES)
    cv = sc.cv
    x0, y0 = area[0] + 80.0, area[1] + 120.0
    cv.text((x0, y0), PROJECT["name"], 44.0, role="anno", bold=True)
    cv.text((x0, y0 + 40.0), PROJECT["store"], 22.0, role="anno", bold=True)
    cv.text((x0, y0 + 68.0), f"{PROJECT['addr1']}, {PROJECT['addr2']}", 14.0, role="anno")
    cv.text((x0, y0 + 120.0), "PLUMBING AND MECHANICAL CONSTRUCTION DOCUMENTS", 18.0, role="anno", bold=True)
    cv.line((x0, y0 + 130.0), (x0 + 900.0, y0 + 130.0), sc.pen("anno"))
    table(sc, x0, y0 + 200.0, "SHEET INDEX", [("SHEET", 90.0, "c"), ("SHEET TITLE", 380.0, "l")],
               [list(r) for r in INDEX], row_h=22.0, size=8.0)
    notes_block(sc, x0 + 560.0, y0 + 200.0, 420.0, "PROJECT DIRECTORY:", [
        "OWNER: MERIDIAN MUSIC RETAIL GROUP - FACILITIES DEPARTMENT",
        "ARCHITECT: STUDIO NORTH ARCHITECTS",
        "MEP ENGINEER: NORTHWIND MEP ENGINEERS",
        "GENERAL CONTRACTOR: TO BE DETERMINED BY BID",
    ], size=8.0, numbered=False)
    notes_block(sc, x0 + 560.0, y0 + 360.0, 420.0, "APPLICABLE CODES:", [
        "INTERNATIONAL BUILDING CODE, CURRENT ADOPTED EDITION",
        "UNIFORM PLUMBING CODE, CURRENT ADOPTED EDITION, WITH LOCAL AMENDMENTS",
        "INTERNATIONAL MECHANICAL CODE AND FUEL GAS CODE",
        "ENERGY CODE AND ACCESSIBILITY STANDARDS",
    ], size=8.0, numbered=False)
    _vicinity_map(sc, (x0 + 1100.0, y0 + 200.0, x0 + 1600.0, y0 + 620.0))
    sc.truth.extra["sheet_index"] = [{"sheet_number": n, "title": t} for n, t in INDEX]


def _vicinity_map(sc: "SheetContext", b: tuple[float, float, float, float]) -> None:
    cv = sc.cv
    pen = sc.pen("arch")
    cv.rect(b, sc.pen("anno"))
    x0, y0, x1, y1 = b
    for k in range(1, 5):
        x = x0 + (x1 - x0) * k / 5
        cv.line((x, y0), (x + 20, y1), pen)
        y = y0 + (y1 - y0) * k / 5
        cv.line((x0, y), (x1, y - 15), pen)
    cx, cy = (x0 + x1) / 2 + 20, (y0 + y1) / 2
    cv.rect((cx - 22, cy - 14, cx + 22, cy + 14), sc.pen("anno"), fill=(0.75, 0.75, 0.75))
    cv.text((cx, cy + 30), "PROJECT SITE", 9.0, anchor="c", role="anno", bold=True)
    cv.text((x0, y1 + 18), "VICINITY MAP", 11.0, role="anno", bold=True)
    cv.text((x0, y1 + 30), "NOT TO SCALE", 7.0, role="anno")
