"""Canonical vocabularies shared by the pipeline, the takeoff engine and the UI.

Everything that names a piping system, fixture type, fitting type or nominal pipe
size goes through this module so the backend and frontend agree on codes.
The frontend reads these via ``GET /api/meta``.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class System:
    code: str
    name: str
    category: str  # "drainage" | "vent" | "water" | "gas" | "hydronic" | "other"
    color: str  # hex, used for overlays and exports
    aliases: tuple[str, ...] = field(default_factory=tuple)  # label tokens, upper-case


# Order matters for UI listing. Colors are each at least 3:1 on white; the teal/cyan group
# (CD, CHW, CNDW) is kept apart in lightness so the three read as different lines.
# Sanitary is a muted brown, never an amber: amber (#B45309 warning, #F59E0B / #92400E
# review mark) means "needs review" in the UI, and the review diamonds sit on sanitary pipe.
# #624230 also stays apart from vent and gas under deuteranopia and protanopia.
# Gas is a light mustard (#A28E42, hue about 93 degrees in CIELAB) well away from the sanitary
# brown and the review ambers in hue and lightness (both near 55 degrees): the old #A16207
# (70 degrees) read as a lighter sanitary on thin lines.
# The frontend mirrors these in frontend/src/lib/systems.ts (FALLBACK_SYSTEMS).
SYSTEMS: dict[str, System] = {
    s.code: s
    for s in [
        System("SAN", "Sanitary / Waste", "drainage", "#624230",
               ("S", "SAN", "SS", "W", "WASTE", "SANITARY", "SOIL", "SW", "GW", "GREASE WASTE", "AW")),
        System("VENT", "Vent", "vent", "#15803D", ("V", "VENT", "VTR", "SV")),
        System("STORM", "Storm / Roof Drain", "drainage", "#4F46E5",
               ("ST", "STM", "SD", "RD", "STORM", "ORD", "OD", "OVERFLOW", "ROOF DRAIN")),
        System("CW", "Domestic Cold Water", "water", "#2563EB", ("CW", "DCW", "COLD WATER", "T", "TP", "TRAP PRIMER", "PW")),
        System("HW", "Domestic Hot Water", "water", "#DC2626", ("HW", "DHW", "HOT WATER", "TW", "TEMPERED WATER", "TMW")),
        System("HWR", "Hot Water Return", "water", "#DB2777", ("HWR", "HWC", "RHW", "DHWR", "HOT WATER RETURN", "RECIRC")),
        System("GAS", "Natural Gas", "gas", "#A28E42", ("G", "NG", "GAS", "NATURAL GAS", "LPG", "MPG", "LP")),
        System("CD", "Condensate Drain", "drainage", "#0F766E", ("CD", "COND", "CONDENSATE", "D")),
        # Indirect drain: equipment / relief drains spilling over an air gap into a receptor
        # (never joined to the sanitary system); priced apart from waste pipe.
        System("ID", "Indirect Drain", "drainage", "#4D7C0F", ("ID", "INDIRECT DRAIN", "INDIRECT DRAINS", "IW", "INDIRECT WASTE")),
        # Non-potable water: a water-family system of its own, priced apart from domestic water.
        # (Trap primer tubing 'T' stays with cold water until the client says how it is priced.)
        System("NPW", "Non-Potable Water", "water", "#9D174D", ("NPW", "NON POTABLE WATER", "NONPOTABLE WATER")),
        System("HHW", "Heating Hot Water", "hydronic", "#EA580C", ("HHW", "HHWS", "HHWR", "HWS", "HWRH", "HTG")),
        System("CHW", "Chilled Water", "hydronic", "#0891B2", ("CHW", "CHWS", "CHWR")),
        System("CNDW", "Condenser Water", "hydronic", "#164E63", ("CWS", "CWR", "CNDW")),
        System("RL", "Refrigerant", "hydronic", "#9333EA", ("RL", "RS", "RG", "REF", "REFRIGERANT")),
        # Steam (low / medium / high pressure) and its condensate return (humidifiers, coils).
        System("STEAM", "Steam", "hydronic", "#991B1B", ("STEAM", "LPS", "MPS", "HPS", "STEAM SUPPLY")),
        System("STEAMC", "Steam Condensate", "hydronic", "#86198F",
               ("LPC", "MPC", "HPC", "STEAM CONDENSATE", "STEAM CONDENSATE RETURN")),
        System("UNKNOWN", "No system", "other", "#6B7280", ()),
    ]
}

# Label tokens that are ambiguous between systems are resolved by legend/abbreviation
# parsing at runtime; this static map is only the default fallback.
ALIAS_TO_SYSTEM: dict[str, str] = {}
for _s in SYSTEMS.values():
    for _a in _s.aliases:
        ALIAS_TO_SYSTEM.setdefault(_a, _s.code)
# "CWS"/"CWR" (condenser water) must not be confused with "CW" (cold water): exact-token
# lookup only — never prefix-match aliases.


@dataclass(frozen=True)
class FixtureType:
    code: str
    name: str
    tags: tuple[str, ...]  # typical plan tag abbreviations, upper-case
    systems: tuple[str, ...] = ()  # systems usually connected


FIXTURE_TYPES: dict[str, FixtureType] = {
    f.code: f
    for f in [
        FixtureType("water_closet", "Water closet", ("WC", "W.C.", "TOILET"), ("SAN", "VENT", "CW")),
        FixtureType("urinal", "Urinal", ("UR", "U"), ("SAN", "VENT", "CW")),
        FixtureType("lavatory", "Lavatory", ("LV", "LAV", "L"), ("SAN", "VENT", "CW", "HW")),
        FixtureType("sink", "Sink", ("S", "SK", "SINK", "KS", "BS", "HS"), ("SAN", "VENT", "CW", "HW")),
        FixtureType("mop_sink", "Mop / janitor sink", ("MS", "JS", "MSB", "SS"), ("SAN", "VENT", "CW", "HW")),
        FixtureType("floor_drain", "Floor drain", ("FD",), ("SAN", "VENT")),
        FixtureType("floor_sink", "Floor sink", ("FS",), ("SAN", "VENT")),
        FixtureType("cleanout", "Cleanout", ("CO", "FCO", "WCO", "GCO", "COTG", "ECO", "CODB"), ("SAN",)),
        FixtureType("drinking_fountain", "Drinking fountain / EWC", ("EWC", "DF", "BF"), ("SAN", "VENT", "CW")),
        FixtureType("shower", "Shower", ("SH", "SHR"), ("SAN", "VENT", "CW", "HW")),
        FixtureType("bathtub", "Bathtub", ("BT", "TUB"), ("SAN", "VENT", "CW", "HW")),
        FixtureType("water_heater", "Water heater", ("WH", "EWH", "GWH"), ("CW", "HW", "GAS")),
        FixtureType("expansion_tank", "Expansion tank", ("ET", "EXT"), ("CW",)),
        FixtureType("hose_bibb", "Hose bibb / wall hydrant", ("HB", "WHY", "WH-H", "NFWH"), ("CW",)),
        FixtureType("roof_drain", "Roof drain", ("RD", "OD", "ORD"), ("STORM",)),
        FixtureType("trap_primer", "Trap primer", ("TP", "TPV"), ("CW",)),
        # No default tag: 'WHA' is also a wall hydrant (type A) on some sets, so only a schedule
        # or legend naming a water hammer / shock arrester types it.
        FixtureType("arrester", "Water hammer arrester", (), ("CW", "HW")),
        FixtureType("backflow_preventer", "Backflow preventer", ("RP", "RPZ", "BFP", "DCV", "DCVA", "RPBP"), ("CW",)),
        FixtureType("mixing_valve", "Thermostatic mixing valve", ("TMV", "MV"), ("CW", "HW")),
        FixtureType("pump", "Pump / circulator", ("RCP", "CP", "P", "HWP"), ("HWR",)),
        FixtureType("humidifier", "Humidifier", ("HU", "HUM"), ("CW",)),
        FixtureType("valve", "Valve", ("V", "BV", "GV", "SOV", "PRV"), ()),
        FixtureType("other", "Other", (), ()),
    ]
}

TAG_TO_FIXTURE: dict[str, str] = {}
for _f in FIXTURE_TYPES.values():
    for _t in _f.tags:
        TAG_TO_FIXTURE.setdefault(_t, _f.code)


FITTING_TYPES: dict[str, str] = {
    "elbow_90": "90° elbow",
    "elbow_45": "45° elbow",
    "elbow_other": "Elbow (other angle)",
    "tee": "Tee",
    "wye": "Wye",
    "cross": "Cross",
    "reducer": "Reducer",
    "cap": "Cap / plug",
    "coupling": "Coupling",
    "valve": "Valve",
    "transition": "Transition",
    "vtr": "Vent through roof (VTR)",  # a stack's roof termination (app.takeoff.vertical_drops)
    # In-line components: drawn ON a pipe, they take its system and size (app.pipeline.components).
    "gate_valve": "Gate valve",
    "ball_valve": "Ball valve",
    "check_valve": "Check valve",
    "balancing_valve": "Balancing valve",
    "butterfly_valve": "Butterfly valve",
    "union": "Union",
    "strainer": "Strainer",
    "pt_port": "P/T port",
    # A pipe turning up / down at a floor (riser symbol + UP / DN note): vertical pipe is
    # counted from these marks and the floor elevations (app.pipeline.risers), not as a fitting.
    "riser": "Riser (vertical pipe)",
}

#: Fitting types that are in-line components (valves and specialties), not pipe fittings.
COMPONENT_TYPES: tuple[str, ...] = (
    "valve", "gate_valve", "ball_valve", "check_valve", "balancing_valve", "butterfly_valve", "union", "strainer",
    "pt_port",
)
#: Component types an estimator lists as valves.
VALVE_TYPES: frozenset[str] = frozenset(
    {"valve", "gate_valve", "ball_valve", "check_valve", "balancing_valve", "butterfly_valve"})
#: The riser mark "fitting" type (never a purchased fitting).
RISER_TYPE = "riser"

# Nominal pipe sizes in inches (US). Parsed sizes must snap to one of these.
NOMINAL_SIZES: tuple[float, ...] = (
    0.25, 0.375, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 5.0, 6.0, 8.0, 10.0, 12.0, 14.0, 15.0, 16.0, 18.0, 24.0,
)


def size_label(size_in: float | None) -> str | None:
    """Format a nominal size as estimators write it: 0.75 -> '3/4"', 1.5 -> '1-1/2"'."""
    if size_in is None:
        return None
    whole = int(size_in)
    frac = round(size_in - whole, 3)
    fracs = {0.25: "1/4", 0.375: "3/8", 0.5: "1/2", 0.75: "3/4", 0.125: "1/8"}
    if frac == 0:
        return f'{whole}"'
    f = fracs.get(frac)
    if f is None:
        return f'{size_in:g}"'
    return f'{f}"' if whole == 0 else f'{whole}-{f}"'


def meta_payload() -> dict:
    """Serializable vocabularies for GET /api/meta."""
    return {
        "systems": [
            {"code": s.code, "name": s.name, "category": s.category, "color": s.color, "aliases": list(s.aliases)}
            for s in SYSTEMS.values()
        ],
        "fixture_types": [
            {"code": f.code, "name": f.name, "tags": list(f.tags), "systems": list(f.systems)} for f in FIXTURE_TYPES.values()
        ],
        "fitting_types": [{"code": k, "name": v} for k, v in FITTING_TYPES.items()],
        "nominal_sizes": [{"value": v, "label": size_label(v)} for v in NOMINAL_SIZES],
    }
