"""Shared data of the extended set: building, levels, risers, materials, schedule, rules.

Everything here is *data*; the sheet builders draw it and :mod:`.render` turns it into
ground truth, so the drawing and the oracle cannot disagree.

Building model space (all plans): feet, origin at the outside face of the north-west
corner, x east, y south (down on the sheet). Both levels share the same footprint, the
same column grid and the same riser locations.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

# ----------------------------------------------------------------------------- building
WIDTH, DEPTH = 84.0, 52.0
EXT = 0.67  # exterior wall thickness (ft)
GRID_X = [("1", 0.0), ("2", 28.0), ("3", 56.0), ("4", 84.0)]
GRID_Y = [("C", 0.0), ("B", 26.0), ("A", 52.0)]

#: Restroom core shown simplified on the level plans and detailed on P1.1 (building ft):
#: (x0, y0, x1, y1). Items of a level plan inside it are reference-only (the enlarged
#: plan counts them). Pipes that leave it end / start exactly on its east edge.
CALLOUT = (-0.9, -0.9, 25.2, 17.4)
CALLOUT_EDGE_X = CALLOUT[2]

# ----------------------------------------------------------------------------- levels
#: name, finished floor / roof elevation (ft), text printed on the riser diagram.
LEVELS: list[tuple[str, float, str]] = [
    ("LEVEL 1", 0.0, "LEVEL 1 FF EL 0'-0\""),
    ("LEVEL 2", 14.0, "LEVEL 2 FF EL 14'-0\""),
    ("ROOF", 28.0, "ROOF EL 28'-0\""),
]
ELEVATION = {name: el for name, el, _ in LEVELS}


# ----------------------------------------------------------------------------- risers
@dataclass(frozen=True)
class RiserDef:
    tag: str
    system: str
    size_in: float
    at: tuple[float, float]  # building ft, identical on every level
    bottom: str  # level name
    top: str  # level name
    #: level name -> (mark kind, note printed next to the riser on that level's plans).
    #: 'turn' = the plan pipe turns vertical here (riser circle at a run end -> elbow_90);
    #: 'pass' = the riser only passes through this level (a lone circle, no fitting).
    marks: dict[str, tuple[str, str]] = field(default_factory=dict)
    vtr: bool = False  # vent through roof

    @property
    def vertical_lf(self) -> float:
        return ELEVATION[self.top] - ELEVATION[self.bottom]


RISERS: list[RiserDef] = [
    RiserDef("WS-1", "SAN", 4, (12.2, 1.4), "LEVEL 1", "LEVEL 2",
             {"LEVEL 1": ("turn", '4"S UP'), "LEVEL 2": ("turn", '4"S DN')}),
    RiserDef("VS-1", "VENT", 3, (12.85, 12.6), "LEVEL 1", "ROOF",
             {"LEVEL 1": ("turn", '3"V UP'), "LEVEL 2": ("pass", '3"V UP TO ROOF (VTR)')}, vtr=True),
    RiserDef("VS-2", "VENT", 2, (12.85, 1.2), "LEVEL 2", "ROOF",
             {"LEVEL 2": ("turn", '2"V UP TO ROOF (VTR)')}, vtr=True),
    RiserDef("SR-1", "STORM", 4, (56.8, 1.6), "LEVEL 1", "ROOF",
             {"LEVEL 1": ("turn", '4"ST UP TO ROOF'), "LEVEL 2": ("pass", '4"ST UP TO ROOF')}),
    RiserDef("WR-1", "CW", 1.25, (39.2, 2.0), "LEVEL 1", "LEVEL 2",
             {"LEVEL 1": ("turn", '1 1/4"CW UP'), "LEVEL 2": ("turn", '1 1/4"CW DN')}),
    RiserDef("WR-2", "HW", 0.75, (38.0, 2.0), "LEVEL 1", "LEVEL 2",
             {"LEVEL 1": ("turn", '3/4"HW UP'), "LEVEL 2": ("turn", '3/4"HW DN')}),
]
RISER_BY_TAG = {r.tag: r for r in RISERS}


def in_callout(p: tuple[float, float]) -> bool:
    x0, y0, x1, y1 = CALLOUT
    return x0 - 1e-6 <= p[0] <= x1 + 1e-6 and y0 - 1e-6 <= p[1] <= y1 + 1e-6


# ----------------------------------------------------------------------------- materials
#: Pipe material by system and location, as written in the P3.0 specifications.
#: (system, location) -> (material code, spec section)
MATERIAL_RULES: dict[tuple[str, str], tuple[str, str]] = {
    ("SAN", "above_grade"): ("CI_NOHUB", "22 13 16"),
    ("SAN", "below_grade"): ("PVC_SCH40", "22 13 16"),
    ("VENT", "above_grade"): ("CI_NOHUB", "22 13 16"),
    ("VENT", "below_grade"): ("PVC_SCH40", "22 13 16"),
    ("STORM", "above_grade"): ("CI_NOHUB", "22 14 13"),
    ("STORM", "below_grade"): ("PVC_SCH40", "22 14 13"),
    ("CW", "above_grade"): ("CU_L", "22 11 16"),
    ("HW", "above_grade"): ("CU_L", "22 11 16"),
    ("HWR", "above_grade"): ("CU_L", "22 11 16"),
    ("GAS", "above_grade"): ("STEEL_SCH40", "23 11 23"),
}
MATERIAL_NAMES = {
    "CI_NOHUB": "Service weight cast iron, no-hub",
    "PVC_SCH40": "PVC Schedule 40",
    "CU_L": "Copper tube Type L",
    "STEEL_SCH40": "Black steel Schedule 40",
}
#: Material words drafters put in labels ('4" CI', '2" PVC', '3/4" CU') -> material code.
LABEL_MATERIAL = {"CI": "CI_NOHUB", "PVC": "PVC_SCH40", "CU": "CU_L", "STL": "STEEL_SCH40"}


def location_for(level: str, system: str) -> str:
    """Below grade = drainage (SAN / STORM) on LEVEL 1, which is under the slab (general
    note 4 on P1.0); everything else - LEVEL 1 vents and water, all of LEVEL 2 and every
    vertical riser - is above grade."""
    if level == "LEVEL 1" and system in ("SAN", "STORM"):
        return "below_grade"
    return "above_grade"


def material_for(level: str, system: str) -> tuple[str, str, str]:
    """(location, material code, spec section) of a horizontal pipe on ``level``."""
    loc = location_for(level, system)
    mat, section = MATERIAL_RULES[(system, loc)]
    return loc, mat, section


# ----------------------------------------------------------------------------- couplings
#: material -> (stick length ft, one coupling per fitting end?). See the package docstring.
COUPLING_RULES: dict[str, tuple[float, bool]] = {
    "CI_NOHUB": (10.0, True),
    "PVC_SCH40": (20.0, False),
    "CU_L": (20.0, False),
    "STEEL_SCH40": (21.0, False),
}


# ----------------------------------------------------------------------------- hangers
#: Horizontal hanger spacing (ft) by material and size, the International Plumbing Code's
#: maxima (Table 308.5): material -> [(largest size in that band, spacing)]. Pipe below grade
#: (under the slab) is bedded, not hung. See the package docstring.
HANGER_SPACING: dict[str, list[tuple[float, float]]] = {
    "CI_NOHUB": [(99.0, 10.0)],
    "PVC_SCH40": [(99.0, 4.0)],
    "CU_L": [(1.25, 6.0), (99.0, 10.0)],
    "STEEL_SCH40": [(99.0, 12.0)],
}


def hanger_spacing(material: str, size_in: float) -> float:
    return next(sp for top, sp in HANGER_SPACING[material] if size_in <= top)


def fitting_ends(ftype: str, size_in: float, size2_in: Optional[float]) -> list[float]:
    """Nominal size of every pipe end a fitting joins (one no-hub coupling each)."""
    s2 = size_in if size2_in is None else size2_in
    if ftype.startswith("elbow") or ftype == "reducer":
        return [size_in, s2]
    if ftype in ("tee", "wye"):
        return [size_in, size_in, s2]
    if ftype == "cross":
        return [size_in, size_in, s2, s2]
    return []


def stick_count(lf: float, stick_ft: float) -> int:
    """ceil(LF / stick) with LF rounded to 0.01 ft first (no waste factor)."""
    lf = round(lf, 2)
    return 0 if lf <= 0 else int(math.ceil(lf / stick_ft - 1e-9))


# ----------------------------------------------------------------------------- schedule
#: tag, fixture type, description, connection sizes {system: size}
SCHEDULE: list[tuple[str, str, str, dict[str, float]]] = [
    ("WC", "water_closet", "WATER CLOSET - FLOOR MOUNTED, FLUSH VALVE, ELONGATED BOWL",
     {"CW": 1.0, "SAN": 3.0, "VENT": 2.0}),
    ("UR", "urinal", "URINAL - WALL HUNG, FLUSH VALVE 0.125 GPF", {"CW": 0.75, "SAN": 2.0, "VENT": 1.5}),
    ("LV", "lavatory", "LAVATORY - WALL HUNG, VITREOUS CHINA, 0.5 GPM FAUCET",
     {"CW": 0.5, "HW": 0.5, "SAN": 2.0, "VENT": 1.5}),
    ("FD", "floor_drain", "FLOOR DRAIN - CAST IRON BODY, NICKEL BRONZE STRAINER", {"SAN": 3.0, "VENT": 2.0}),
    ("EWC", "drinking_fountain", "ELECTRIC WATER COOLER - BI-LEVEL, ADA, BOTTLE FILLER",
     {"CW": 0.5, "SAN": 2.0, "VENT": 1.5}),
    ("JS", "mop_sink", "MOP / JANITOR SINK - 24\"x24\" MOLDED STONE, WALL FAUCET",
     {"CW": 0.75, "HW": 0.75, "SAN": 3.0, "VENT": 2.0}),
    ("WH", "water_heater", "WATER HEATER WH-1 - GAS FIRED, 75 GALLON, 120,000 BTUH",
     {"CW": 0.75, "HW": 0.75, "HWR": 0.5, "GAS": 0.75}),
    ("CO", "cleanout", "CLEANOUT - LINE SIZE, FLOOR TYPE, NICKEL BRONZE TOP", {}),
]
SCHEDULE_BY_TAG = {tag: conn for tag, _, _, conn in SCHEDULE}

#: Valves and in-line specialties, as listed on P2.0 (type code, symbol name, description).
VALVE_SCHEDULE: list[tuple[str, str, str]] = [
    ("gate_valve", "GATE VALVE", "BRONZE BODY, RISING STEM, 125 PSI. MAIN WATER SHUT-OFF."),
    ("ball_valve", "BALL VALVE", "TWO-PIECE BRONZE, FULL PORT, 600 PSI WOG. LINE SIZE."),
    ("check_valve", "CHECK VALVE (CV)", "SWING CHECK, BRONZE BODY, CLASS 125."),
    ("balancing_valve", "BALANCING VALVE (BV-1)", "CIRCUIT SETTER, 1/2\", 0.5 GPM, WITH P/T PORTS."),
    ("union", "UNION", "DIELECTRIC WHERE DISSIMILAR METALS ARE JOINED."),
    ("strainer", "Y-STRAINER", "BRONZE BODY, 20 MESH STAINLESS STEEL SCREEN, BLOW-DOWN VALVE."),
    ("pt_port", "P/T PORT", "PRESSURE / TEMPERATURE TEST PLUG, 1/4\" NPT."),
    ("cleanout", "CLEANOUT (CO)", "IN-LINE CLEANOUT TEE WITH FLOOR CLEANOUT, LINE SIZE (4\" MAX)."),
]

#: The one branch deliberately drawn smaller than the schedule (truth: flagged mismatch).
#: (level, fixture key, system, drawn size)
MISMATCH = ("LEVEL 2", "WCW2", "CW", 0.75)

# ----------------------------------------------------------------------------- notes
GENERAL_NOTES = [
    "DRAWINGS ARE DIAGRAMMATIC. VERIFY ALL EXISTING CONDITIONS AND UTILITY LOCATIONS PRIOR TO BID.",
    "INSTALL ALL WORK IN ACCORDANCE WITH THE CURRENT ADOPTED PLUMBING CODE AND LOCAL AMENDMENTS.",
    "PIPE MATERIALS SHALL BE AS SPECIFIED ON SHEET P3.0. PIPE SIZES SHOWN ARE NOMINAL.",
    "ALL SANITARY, WASTE AND STORM PIPING ON LEVEL 1 IS BELOW GRADE (UNDER SLAB) UNLESS NOTED "
    "OTHERWISE. ALL OTHER PIPING IS ABOVE GRADE.",
    "PROVIDE A BALL VALVE AT THE BASE OF EACH WATER RISER AND ON EACH BRANCH SERVING A RESTROOM GROUP.",
    "PROVIDE CLEANOUTS AT 100'-0\" MAXIMUM SPACING, AT THE BASE OF ALL STACKS AND AT CHANGES OF "
    "DIRECTION GREATER THAN 45 DEGREES.",
    "RISER TAGS (WS-1, VS-1, SR-1, WR-1 ...) ARE SHOWN AT THE SAME LOCATION ON EVERY LEVEL. SEE RISER "
    "DIAGRAM ON SHEET P2.1 FOR FLOOR ELEVATIONS.",
    "BRANCH PIPING TO FIXTURES SHALL BE SIZED PER THE FIXTURE CONNECTION SCHEDULE UNLESS NOTED OTHERWISE.",
    "RESTROOM PIPING IS SHOWN FOR REFERENCE ONLY ON THIS PLAN. SEE ENLARGED PLANS ON SHEET P1.1.",
]
