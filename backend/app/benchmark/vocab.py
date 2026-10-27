"""Estimator vocabulary for reading manual-takeoff descriptions.

Everything here works on text already passed through
:func:`app.pipeline.labels.normalize_label_text` (upper case, ``"`` for inches, ``1 1/2``
for ``1½``) and split into words with :func:`words`. Matching is by whole words / phrases,
longest phrase first, so ``HOT WATER RETURN`` wins over ``HOT WATER`` and ``VALVE`` never
matches ``V``.

Single-letter and other ambiguous system abbreviations (``S``, ``W``, ``V``, ``T``, ``G``,
``SS`` = stainless steel, ``RL`` = rain leader or refrigerant) are only accepted where the
estimator clearly meant a system: glued to a size (``2"V``, read by
:func:`app.pipeline.labels.parse_pipe_label`) or as the whole content of a System column.
"""
from __future__ import annotations

import re
from typing import Iterable, Optional

from app.systems import ALIAS_TO_SYSTEM, FIXTURE_TYPES, SYSTEMS, TAG_TO_FIXTURE

Category = str  # "pipe" | "fitting" | "valve" | "fixture" | "other"
CATEGORIES: tuple[str, ...] = ("pipe", "fitting", "valve", "fixture", "other")

_WORD_SPLIT = re.compile(r"[^A-Z0-9\"'/.#%&-]+")


def words(text: str) -> list[str]:
    """Words of normalized text; punctuation that never belongs to a word is a separator.

    ``-`` and ``.`` are stripped from the ends of words (``NO-HUB`` stays one word,
    ``ELL.`` becomes ``ELL``).
    """
    out = []
    for w in _WORD_SPLIT.split(text.upper()):
        w = w.strip("-.,;:")
        if w:
            out.append(w)
    return out


def _phrases(table: dict[str, Iterable[str]]) -> list[tuple[tuple[str, ...], str]]:
    """``{value: [phrase, ...]}`` -> ``[(phrase words, value)]`` longest phrase first."""
    out = [(tuple(p.split()), value) for value, phrases in table.items() for p in phrases]
    out.sort(key=lambda item: -len(item[0]))
    return out


def find_phrases(ws: list[str], table: list[tuple[tuple[str, ...], str]]) -> list[tuple[int, int, str]]:
    """Non-overlapping matches ``(start, end, value)`` of ``table`` phrases in ``ws``, left to right."""
    used = [False] * len(ws)
    hits: list[tuple[int, int, str]] = []
    for phrase, value in table:
        n = len(phrase)
        for i in range(0, len(ws) - n + 1):
            if any(used[i : i + n]):
                continue
            if tuple(ws[i : i + n]) == phrase:
                hits.append((i, i + n, value))
                for k in range(i, i + n):
                    used[k] = True
    hits.sort()
    return hits


# ============================================================================ systems

#: Free-text system names and the unambiguous abbreviations estimators write in descriptions.
_SYSTEM_WORDS: dict[str, list[str]] = {
    "SAN": [
        "SAN", "SANITARY", "SANITARY SEWER", "SANITARY WASTE", "SOIL", "WASTE", "SEWER", "SOIL AND WASTE",
        "SOIL & WASTE", "GREASE WASTE", "GW", "ACID WASTE", "AW", "BUILDING DRAIN",
        "BUILDING SEWER", "SW",
        # a combination waste and vent system (a drain sized up to vent itself) is waste pipe;
        # its first word is not the combination wye & 1/8 bend (fitting_in). 'WASTE/VENT' is
        # one word to words() (fitting_in) and 'WASTE / VENT' once the system reading splits
        # letters around a slash (parse._SLASH_SPLIT_RE), so both spellings are listed.
        "COMBINATION WASTE & VENT", "COMBINATION WASTE AND VENT", "COMBINATION WASTE/VENT",
        "COMBINATION WASTE / VENT", "COMBINED WASTE & VENT", "COMBINED WASTE AND VENT", "COMBINED WASTE/VENT",
        "COMBINED WASTE / VENT", "COMBO WASTE & VENT", "COMBO WASTE AND VENT", "COMBO WASTE/VENT",
        "COMBO WASTE / VENT", "COMBINATION DRAIN & VENT", "COMBINATION DRAIN AND VENT",
        "COMBINATION DRAIN/VENT", "COMBINATION DRAIN / VENT",
    ],
    "VENT": ["VENT", "VENTS", "VTR", "VENT THRU ROOF", "SANITARY VENT", "SV"],
    "STORM": [
        "STORM", "STM", "STORM DRAIN", "STORM DRAINAGE", "SD", "RAIN LEADER", "RAIN WATER", "RAINWATER",
        "OVERFLOW", "OVERFLOW DRAIN", "ORD", "SECONDARY DRAIN", "ROOF DRAIN", "ROOF DRAINAGE", "STORM SEWER",
    ],
    "CW": [
        "CW", "DCW", "COLD WATER", "DOMESTIC COLD WATER", "DOMESTIC COLD", "DOM CW", "CITY WATER",
        "TRAP PRIMER", "TRAP PRIMER LINE",
    ],
    "NPW": ["NPW", "NON POTABLE WATER", "NON-POTABLE WATER", "NONPOTABLE WATER"],
    "HW": ["HW", "DHW", "HOT WATER", "DOMESTIC HOT WATER", "DOMESTIC HOT", "TEMPERED WATER", "TW", "TMW"],
    "HWR": [
        "HWR", "HWC", "DHWR", "DHWC", "RHW", "RECIRC", "RECIRCULATION", "HOT WATER RETURN", "HOT WATER RECIRC",
        "HOT WATER RECIRCULATION", "HOT WATER CIRCULATION", "HW RETURN", "HW RECIRC",
    ],
    "GAS": ["GAS", "NATURAL GAS", "NG", "LPG", "PROPANE", "MPG", "FUEL GAS", "GAS PIPING"],
    "CD": ["CD", "COND", "CONDENSATE", "CONDENSATE DRAIN", "AC CONDENSATE", "A/C CONDENSATE", "EQUIPMENT DRAIN"],
    "ID": ["INDIRECT DRAIN", "INDIRECT WASTE", "IW"],
    "HHW": ["HHW", "HHWS", "HHWR", "HEATING HOT WATER", "HEATING WATER", "HTG HW", "HYDRONIC HEATING"],
    "CHW": ["CHW", "CHWS", "CHWR", "CHILLED WATER"],
    "CNDW": ["CWS", "CWR", "CNDW", "CONDENSER WATER"],
    "RL": ["REFRIGERANT", "REFRIG", "REFRIGERATION", "REF", "SUCTION LINE", "LIQUID LINE", "HOT GAS"],
    "STEAM": ["STEAM", "LPS", "MPS", "HPS", "STEAM SUPPLY", "LOW PRESSURE STEAM", "MEDIUM PRESSURE STEAM",
              "HIGH PRESSURE STEAM"],
    "STEAMC": ["STEAM CONDENSATE", "LPC", "MPC", "HPC", "STEAM CONDENSATE RETURN", "LOW PRESSURE CONDENSATE",
               "MEDIUM PRESSURE CONDENSATE", "HIGH PRESSURE CONDENSATE"],
}
SYSTEM_PHRASES = _phrases(_SYSTEM_WORDS)

#: Abbreviations accepted as a whole System-column value even though they are too
#: ambiguous for free text (``S``, ``W``, ``V``, ``G`` ...): the static label aliases.
_CELL_ONLY_SYSTEMS = {k: v for k, v in ALIAS_TO_SYSTEM.items() if v in SYSTEMS}


def systems_in(ws: list[str]) -> list[str]:
    """System codes named in the words, in order of appearance (duplicates removed)."""
    seen: list[str] = []
    for _, _, code in find_phrases(ws, SYSTEM_PHRASES):
        if code not in seen:
            seen.append(code)
    return seen


def without_system_names(ws: list[str]) -> list[str]:
    """The words minus multi-word system names ('STORM / ROOF DRAIN', 'TRAP PRIMER LINE')."""
    drop: set[int] = set()
    for start, end, _ in find_phrases(ws, SYSTEM_PHRASES):
        if end - start > 1:
            drop.update(range(start, end))
    return [w for i, w in enumerate(ws) if i not in drop]


def system_from_cell(text: str) -> Optional[str]:
    """System named by a System / Service cell (``CW``, ``Domestic Cold Water``, ``S``, ``Sanitary``)."""
    t = " ".join(words(text))
    if not t:
        return None
    if t in SYSTEMS:
        return t
    code = _CELL_ONLY_SYSTEMS.get(t)
    if code:
        return code
    found = systems_in(t.split())
    return found[0] if len(found) == 1 else None


# ========================================================================== materials

_MATERIAL_WORDS: dict[str, list[str]] = {
    "Copper Type K": ["TYPE K COPPER", "COPPER TYPE K", "TYPE K CU", "CU TYPE K", "TYPE K"],
    "Copper Type L": ["TYPE L COPPER", "COPPER TYPE L", "TYPE L CU", "CU TYPE L", "TYPE L"],
    "Copper Type M": ["TYPE M COPPER", "COPPER TYPE M", "TYPE M CU", "CU TYPE M", "TYPE M"],
    "Copper": ["COPPER", "CU", "COPPER DWV", "DWV COPPER"],
    "PVC DWV": ["PVC DWV", "DWV PVC", "PVC SCH 40 DWV", "PVC DWV SCH 40"],
    "PVC": ["PVC", "PVC SCH 40", "SCH 40 PVC", "PVC SCH 80", "SCH 80 PVC", "PVC SDR 35", "SDR 35"],
    "CPVC": ["CPVC"],
    "ABS": ["ABS", "ABS DWV"],
    "Cast iron": [
        "CAST IRON", "CI", "NH CI", "NHCI", "NO-HUB", "NO HUB", "NO-HUB CAST IRON", "NO HUB CAST IRON", "NH",
        "CISP", "SERVICE WEIGHT", "HUB AND SPIGOT", "CAST IRON NO-HUB", "CAST IRON NO HUB",
    ],
    "Ductile iron": ["DUCTILE IRON", "DI", "DIP"],
    "PEX": ["PEX", "PEX-A", "PEX-B", "CROSSLINKED POLYETHYLENE"],
    "Black steel": ["BLACK STEEL", "BLK STL", "BLACK IRON", "BI", "SCH 40 BLACK STEEL", "BLACK STEEL SCH 40", "BLK"],
    "Galvanized steel": ["GALVANIZED", "GALV", "GALVANIZED STEEL", "GALV STL"],
    "Steel": ["STEEL", "STL", "CARBON STEEL", "CS", "SCH 40 STEEL", "SCH 80 STEEL"],
    "Stainless steel": ["STAINLESS", "STAINLESS STEEL", "SS", "SST"],
    "CSST": ["CSST"],
    "Polyethylene": ["POLYETHYLENE", "HDPE", "PE"],
    "Polypropylene": ["POLYPROPYLENE", "PP", "PP-R", "PPR"],
}
MATERIAL_PHRASES = _phrases(_MATERIAL_WORDS)


def material_in(ws: list[str]) -> Optional[str]:
    hits = find_phrases(ws, MATERIAL_PHRASES)
    return hits[0][2] if hits else None


# ========================================================================== categories

#: Words of a Category / Section value or a heading row.
_CATEGORY_WORDS: dict[str, list[str]] = {
    "pipe": ["PIPE", "PIPING", "PIPES", "TUBE", "TUBING", "LINE", "LINES", "PIPE AND TUBE"],
    "fitting": ["FITTING", "FITTINGS", "FTG", "FTGS", "FITTINGS AND ACCESSORIES"],
    "valve": ["VALVE", "VALVES", "VLV", "VLVS"],
    "fixture": [
        "FIXTURE", "FIXTURES", "PLUMBING FIXTURES", "FIXTURE COUNT", "EQUIPMENT", "SPECIALTIES",
        "PLUMBING SPECIALTIES", "DRAINS", "FIXTURES AND EQUIPMENT", "FIXTURES & EQUIPMENT",
    ],
}
CATEGORY_PHRASES = _phrases(_CATEGORY_WORDS)


def category_from_cell(text: str) -> Optional[str]:
    """Category named by a Category / Section cell (``Pipe``, ``Fittings``, ``Plumbing Fixtures``)."""
    ws = words(text)
    if not ws:
        return None
    hits = find_phrases(ws, CATEGORY_PHRASES)
    cats = {h[2] for h in hits}
    return cats.pop() if len(cats) == 1 else None


# ============================================================================ fixtures

#: Fixture / equipment names estimators write, by fixture type code.
_FIXTURE_WORDS: dict[str, list[str]] = {
    "water_closet": ["WATER CLOSET", "WATER CLOSETS", "TOILET", "TOILETS", "W.C", "W.C.", "WC", "ADA WATER CLOSET"],
    "urinal": ["URINAL", "URINALS", "UR"],
    "lavatory": ["LAVATORY", "LAVATORIES", "LAV", "LAVS", "LV", "WASH BASIN"],
    "sink": [
        "SINK", "SINKS", "KITCHEN SINK", "BAR SINK", "HAND SINK", "HAND WASH SINK", "BREAKROOM SINK", "COUNTER SINK",
        "SK", "KS", "HS", "BS", "TWO COMPARTMENT SINK", "THREE COMPARTMENT SINK", "SINGLE COMPARTMENT SINK",
    ],
    "mop_sink": [
        "MOP SINK", "MOP BASIN", "MOP RECEPTOR", "JANITOR SINK", "JANITORS SINK", "JANITOR'S SINK", "SERVICE SINK",
        "MS", "JS", "MSB",
    ],
    "floor_drain": ["FLOOR DRAIN", "FLOOR DRAINS", "FD", "TRENCH DRAIN", "AREA DRAIN"],
    "floor_sink": ["FLOOR SINK", "FLOOR SINKS", "FS"],
    "cleanout": [
        "CLEANOUT", "CLEANOUTS", "CLEAN OUT", "CLEAN OUTS", "CO", "FCO", "WCO", "GCO", "COTG", "ECO", "CODB",
        "FLOOR CLEANOUT", "WALL CLEANOUT", "GRADE CLEANOUT", "CLEANOUT TO GRADE",
    ],
    "drinking_fountain": [
        "DRINKING FOUNTAIN", "DRINKING FOUNTAINS", "WATER COOLER", "ELECTRIC WATER COOLER", "EWC", "DF",
        "BOTTLE FILLER", "BOTTLE FILLING STATION", "BI-LEVEL WATER COOLER",
    ],
    "bathtub": ["BATHTUB", "BATH TUB", "TUB", "BT"],
    "water_heater": [
        "WATER HEATER", "WATER HEATERS", "WH", "EWH", "GWH", "TANKLESS WATER HEATER", "GAS WATER HEATER",
        "ELECTRIC WATER HEATER", "INSTANTANEOUS WATER HEATER",
    ],
    "expansion_tank": ["EXPANSION TANK", "THERMAL EXPANSION TANK", "ET", "EXT"],
    "hose_bibb": ["HOSE BIBB", "HOSE BIBBS", "HOSE BIB", "WALL HYDRANT", "WALL HYDRANTS", "HB", "WHY", "NFWH", "YARD HYDRANT"],
    "roof_drain": ["ROOF DRAIN", "ROOF DRAINS", "RD", "OVERFLOW DRAIN", "OVERFLOW DRAINS", "OD", "ORD", "SCUPPER"],
    "trap_primer": ["TRAP PRIMER", "TRAP PRIMERS", "TRAP PRIMER VALVE", "TPV"],
    "arrester": [
        "WATER HAMMER ARRESTER", "WATER HAMMER ARRESTERS", "WATER HAMMER ARRESTOR", "WATER HAMMER ARRESTORS",
        "HAMMER ARRESTER", "HAMMER ARRESTOR", "SHOCK ARRESTER", "SHOCK ARRESTOR", "SHOCK ARRESTERS", "SHOCK ARRESTORS",
    ],
    "backflow_preventer": [
        "BACKFLOW PREVENTER", "BACKFLOW PREVENTERS", "BACKFLOW", "RPZ", "RPBP", "RP", "BFP", "DCVA", "DCV",
        "REDUCED PRESSURE BACKFLOW", "REDUCED PRESSURE ZONE", "DOUBLE CHECK VALVE", "DOUBLE CHECK VALVE ASSEMBLY",
        "REDUCED PRESSURE BACKFLOW PREVENTER", "VACUUM BREAKER",
    ],
    "mixing_valve": ["THERMOSTATIC MIXING VALVE", "MIXING VALVE", "TMV", "MASTER MIXING VALVE"],
    "pump": ["PUMP", "PUMPS", "CIRCULATOR", "CIRCULATING PUMP", "RECIRC PUMP", "RECIRCULATION PUMP", "RCP", "HWP", "SUMP PUMP"],
    "humidifier": ["HUMIDIFIER", "HU", "HUM"],
    "shower": ["SHOWER", "SHOWERS", "SH", "SHR", "EMERGENCY SHOWER", "EYEWASH", "EYE WASH", "EMERGENCY EYEWASH"],
}
FIXTURE_PHRASES = _phrases(_FIXTURE_WORDS)
#: Fixture types that are valves to an estimator but counted as equipment by the takeoff.
VALVE_LIKE_FIXTURES = frozenset({"backflow_preventer", "mixing_valve", "trap_primer"})

_TAG_RE = re.compile(r"^(?P<prefix>[A-Z]{2,4})-?(?P<num>\d{1,3}[A-Z]?)$")
#: Tag prefixes too ambiguous to stand for a fixture on their own.
_AMBIGUOUS_TAGS = frozenset({"SS", "WH-H", "CP", "MV", "TP", "BV", "GV", "SOV", "PRV", "V", "P", "S", "L", "U"})


def fixture_tag(word: str) -> Optional[tuple[str, str]]:
    """``WC-1`` -> ``("water_closet", "WC-1")``; ``None`` for anything that is not a fixture tag."""
    m = _TAG_RE.match(word)
    if not m:
        return None
    prefix = m.group("prefix")
    if prefix in _AMBIGUOUS_TAGS:
        return None
    code = TAG_TO_FIXTURE.get(prefix)
    return (code, word) if code and code in FIXTURE_TYPES and code != "valve" else None


def fixture_in(ws: list[str]) -> Optional[tuple[str, Optional[str]]]:
    """``(fixture type, tag or None)`` named in the words, or ``None``."""
    hits = find_phrases(ws, FIXTURE_PHRASES)
    tag = None
    for w in ws:
        t = fixture_tag(w)
        if t:
            tag = t
            break
    if hits:
        return hits[0][2], (tag[1] if tag and tag[0] == hits[0][2] else None)
    if tag:
        return tag[0], tag[1]
    return None


# ============================================================================ fittings

#: Fitting names -> fitting type codes (app.systems.FITTING_TYPES). Order of the checks in
#: :func:`fitting_in`: tee / wye / cross before reducer (a reducing tee is a tee), elbows last.
_FITTING_WORDS: dict[str, list[str]] = {
    "tee": [
        "TEE", "TEES", "SANITARY TEE", "SAN TEE", "REDUCING TEE", "TEST TEE", "STRAIGHT TEE", "T-Y", "TY", "TEE WYE",
        "BULLHEAD TEE",
        # The combination wye & 1/8 bend is how a horizontal drainage branch drawn as a tee is
        # bought: the takeoff names its tees so (app.takeoff.compute.flow_fitting_name) and the
        # export reads that name back as a tee. An estimator's 'combo wye' / 'wye & 1/8 bend' is the
        # same fitting, so every spelling of it is a tee too; a plain wye or lateral stays a wye.
        "COMBINATION WYE & 1/8 BEND", "COMBINATION WYE AND 1/8 BEND", "COMBO WYE & 1/8 BEND", "COMBO WYE AND 1/8 BEND",
        "COMBINATION WYE", "COMBO WYE", "COMBINATION", "COMBO", "WYE AND 1/8 BEND", "WYE & 1/8 BEND",
    ],
    "wye": ["WYE", "WYES", "Y", "LATERAL", "REDUCING WYE"],
    "cross": ["CROSS", "CROSSES", "DOUBLE SANITARY TEE", "DOUBLE TEE", "DOUBLE WYE", "DOUBLE COMBO", "DOUBLE COMBINATION",
              "DOUBLE COMBINATION WYE & 1/8 BEND", "DOUBLE COMBINATION WYE AND 1/8 BEND", "DOUBLE COMBINATION WYE",
              "DOUBLE COMBO WYE", "DOUBLE COMBO WYE & 1/8 BEND", "DOUBLE WYE & 1/8 BEND", "DOUBLE WYE AND 1/8 BEND"],
    "reducer": [
        "REDUCER", "REDUCERS", "REDUCING COUPLING", "REDUCING ADAPTER", "INCREASER", "INCREASERS", "INCREASER REDUCER",
        "BUSHING", "BUSHINGS", "ECCENTRIC REDUCER", "CONCENTRIC REDUCER", "REDUCING BUSHING",
    ],
    "elbow_45": ["45", "45°", "45 DEG", "45 DEGREE", "45 ELL", "45 ELBOW", "1/8 BEND", "EIGHTH BEND", "ELL 45", "ELBOW 45"],
    "elbow_90": [
        "90", "90°", "90 DEG", "90 DEGREE", "90 ELL", "90 ELBOW", "1/4 BEND", "QUARTER BEND", "LONG SWEEP",
        "SHORT SWEEP", "LONG TURN", "ELL 90", "ELBOW 90", "STREET ELL", "STREET ELBOW", "CLOSET BEND",
    ],
    "elbow_other": ["22.5", "22-1/2", "22 1/2", "1/16 BEND", "11.25", "1/32 BEND", "60 ELL", "1/6 BEND", "1/5 BEND"],
    "coupling": ["COUPLING", "COUPLINGS", "CPLG", "CPLGS", "UNION", "UNIONS", "NO-HUB COUPLING", "NO HUB COUPLING", "BAND"],
    "cap": ["CAP", "CAPS", "PLUG", "PLUGS", "TEST CAP", "END CAP"],
    "vtr": ["VTR", "V.T.R.", "VENT THROUGH ROOF", "VENT THRU ROOF", "VENT TERMINAL"],
    "transition": [
        "TRANSITION", "TRANSITIONS", "ADAPTER", "ADAPTERS", "ADAPTOR", "FEMALE ADAPTER", "MALE ADAPTER", "FA", "MA",
        "DIELECTRIC UNION", "DIELECTRIC", "FLANGE", "FLANGES", "NIPPLE", "NIPPLES",
    ],
}
FITTING_PHRASES = _phrases(_FITTING_WORDS)
_ELBOW_WORDS = frozenset({"ELBOW", "ELBOWS", "ELL", "ELLS", "EL", "BEND", "BENDS", "SWEEP"})
_FITTING_PRIORITY = ("vtr", "tee", "cross", "wye", "reducer", "elbow_other", "elbow_45", "elbow_90", "coupling", "cap", "transition")


def without_fitting_names(ws: list[str]) -> list[str]:
    """The words minus fitting names, so ``SANITARY TEE`` / ``SAN TEE`` do not name a system."""
    drop: set[int] = set()
    for start, end, _ in find_phrases(ws, FITTING_PHRASES):
        if end - start > 1:
            drop.update(range(start, end))
    return [w for i, w in enumerate(ws) if i not in drop]


#: Fitting names that are too short to override a stated unit of LF ('2" CW @ 45').
_WEAK_FITTING_NAMES = frozenset({"90", "45", "Y", "FA", "MA", "BAND", "TY", "22.5", "11.25", "PLUG", "CAP", "CAPS", "PLUGS"})


def _outside_system_names(ws: list[str], hits: list[tuple[int, int, str]]) -> list[tuple[int, int, str]]:
    """Fitting-name hits that are not part of a longer system name: the COMBINATION of
    'COMBINATION WASTE & VENT' names the pipe system, not a combination wye. A system name no
    longer than the fitting name ('VENT THRU ROOF') leaves the fitting."""
    systems = [(a, b) for a, b, _ in find_phrases(ws, SYSTEM_PHRASES) if b - a > 1]
    return [h for h in hits if not any(a <= h[0] and h[1] <= b and b - a > h[1] - h[0] for a, b in systems)]


def fitting_in(ws: list[str], *, strict: bool = False) -> Optional[tuple[str, Optional[str]]]:
    """``(fitting type, note)`` named in the words, or ``None``.

    ``ELBOW`` / ``ELL`` without an angle counts as a 90° elbow (with a note): estimators
    write the angle only for anything but 90°. ``strict`` ignores bare numbers and
    single-letter names (``90``, ``Y``).
    """
    hits = _outside_system_names(ws, find_phrases(ws, FITTING_PHRASES))
    if strict:
        hits = [h for h in hits if not (h[1] - h[0] == 1 and ws[h[0]] in _WEAK_FITTING_NAMES)]
    found = {h[2] for h in hits}
    for code in _FITTING_PRIORITY:
        if code in found:
            return code, None
    if any(w in _ELBOW_WORDS for w in ws):
        return "elbow_90", "Elbow angle not stated; counted as a 90° elbow."
    return None


# ============================================================================== valves

_VALVE_WORDS: dict[str, list[str]] = {
    "ball valve": ["BALL VALVE", "BALL VALVES", "BV", "FULL PORT BALL VALVE"],
    "gate valve": ["GATE VALVE", "GATE VALVES", "GV"],
    "check valve": ["CHECK VALVE", "CHECK VALVES", "SWING CHECK", "SPRING CHECK"],
    "butterfly valve": ["BUTTERFLY VALVE", "BUTTERFLY VALVES", "BFV", "BUTTERFLY"],
    "globe valve": ["GLOBE VALVE", "GLOBE VALVES"],
    "pressure reducing valve": ["PRESSURE REDUCING VALVE", "PRV", "PRESSURE REGULATOR", "REGULATOR"],
    "balancing valve": ["BALANCING VALVE", "BALANCING VALVES", "CIRCUIT SETTER", "BAL VALVE"],
    "gas cock": ["GAS COCK", "GAS COCKS", "PLUG VALVE", "GAS VALVE", "GAS SHUTOFF"],
    "shutoff valve": ["SHUTOFF VALVE", "SHUT-OFF VALVE", "SHUT OFF VALVE", "SOV", "ISOLATION VALVE", "STOP VALVE"],
    "solenoid valve": ["SOLENOID VALVE", "SOLENOID"],
    "relief valve": ["RELIEF VALVE", "T&P VALVE", "T & P VALVE", "PRESSURE RELIEF VALVE", "T&P"],
    "valve": ["VALVE", "VALVES", "VLV", "VLVS"],
}
VALVE_PHRASES = _phrases(_VALVE_WORDS)


def valve_in(ws: list[str]) -> Optional[str]:
    """Valve kind named in the words (``"ball valve"``), or ``None``."""
    hits = find_phrases(ws, VALVE_PHRASES)
    if not hits:
        return None
    named = [h[2] for h in hits if h[2] != "valve"]
    return named[0] if named else "valve"


# ======================================================================== not compared

#: Reason code -> (phrases, sentence). Lines naming these are kept but not compared.
OUT_OF_SCOPE: dict[str, tuple[list[str], str]] = {
    "insulation": (
        ["INSULATION", "INSUL", "INSULATED", "JACKET", "JACKETING", "ARMAFLEX", "FIBERGLASS", "PIPE COVERING", "LAGGING"],
        "Insulation is not part of the pipe takeoff.",
    ),
    "hangers": (
        [
            "HANGER", "HANGERS", "CLEVIS", "STRAP", "STRAPS", "SUPPORT", "SUPPORTS", "UNISTRUT", "STRUT", "RISER CLAMP",
            "ALL THREAD", "ALL-THREAD", "THREADED ROD", "ROD", "BEAM CLAMP", "ANCHOR", "ANCHORS", "SEISMIC BRACE",
            "SEISMIC BRACING", "PIPE STAND", "PIPE STANDS",
        ],
        "Hangers and supports are calculated from pipe length, not counted on the drawings; not compared.",
    ),
    "labor_pricing": (
        [
            "LABOR", "LABOUR", "HOURS", "HRS", "MANHOURS", "MAN HOURS", "MARKUP", "OVERHEAD", "PROFIT", "TAX", "FREIGHT",
            "PERMIT", "PERMITS", "BOND", "CONTINGENCY", "ALLOWANCE", "MOBILIZATION", "SUPERVISION", "GENERAL CONDITIONS",
            "EQUIPMENT RENTAL", "RENTAL", "DELIVERY",
        ],
        "Labor, pricing and general costs are outside the takeoff scope.",
    ),
    "ductwork": (
        ["DUCT", "DUCTWORK", "DUCTS", "DIFFUSER", "DIFFUSERS", "GRILLE", "GRILLES", "REGISTER", "REGISTERS", "VAV", "DAMPER", "DAMPERS", "LOUVER"],
        "Ductwork is excluded from the scope.",
    ),
    "fire": (
        ["SPRINKLER", "SPRINKLERS", "SPRINKLER HEAD", "SPRINKLER HEADS", "STANDPIPE", "FDC", "FIRE DEPARTMENT CONNECTION", "FIRE LINE", "FIRE MAIN"],
        "Fire sprinklers are excluded from the scope.",
    ),
    "electrical": (
        ["CONDUIT", "WIRE", "WIRING", "ELECTRICAL", "BREAKER", "DISCONNECT", "RECEPTACLE"],
        "Electrical work is excluded from the scope.",
    ),
    "site_work": (
        [
            "EXCAVATION", "EXCAVATE", "TRENCH", "TRENCHING", "BACKFILL", "SAWCUT", "SAW CUT", "CONCRETE", "PATCH",
            "PATCHING", "CORE DRILL", "CORE DRILLING", "CORING", "SLEEVE", "SLEEVES", "FIRESTOP", "FIRESTOPPING",
            "FIRE STOP", "FIRE STOPPING", "ESCUTCHEON", "ESCUTCHEONS", "ACCESS PANEL", "ACCESS PANELS", "IDENTIFICATION",
            "PIPE MARKERS", "LABELS", "TESTING", "PRESSURE TEST", "FLUSHING", "DISINFECTION", "STERILIZATION",
            "CHLORINATION", "DEMOLITION", "DEMO",
        ],
        "Site work, penetrations, testing and identification are not compared.",
    ),
    "hvac_equipment": (
        ["BOILER", "BOILERS", "CHILLER", "CHILLERS", "AHU", "RTU", "FAN COIL", "FCU", "UNIT HEATER", "COOLING TOWER", "HEAT PUMP", "VRF", "CONDENSING UNIT"],
        "Mechanical equipment is not a piping quantity; not compared.",
    ),
}
OUT_OF_SCOPE_PHRASES = _phrases({code: phrases for code, (phrases, _) in OUT_OF_SCOPE.items()})


#: Codes whose words also show up as context in pipe descriptions ('4" SAN BELOW SLAB IN
#: TRENCH'): they only explain a row that is not recognized otherwise.
WEAK_OUT_OF_SCOPE = frozenset({"site_work"})


def out_of_scope_in(ws: list[str], *, weak: bool = False) -> Optional[str]:
    """Reason code of an out-of-scope line (strong codes only unless ``weak``)."""
    for _, _, code in find_phrases(ws, OUT_OF_SCOPE_PHRASES):
        if weak or code not in WEAK_OUT_OF_SCOPE:
            return code
    return None


# ================================================================================ units

UNIT_LF = frozenset({
    "LF", "L F", "LIN FT", "LINEAR FT", "LINEAL FT", "LINEAR FEET", "LINEAL FEET", "FT", "FEET", "FOOT", "'", "LFT",
    "LN FT", "LINFT", "LIN", "VLF",
})
UNIT_EA = frozenset({
    "EA", "E A", "EACH", "PC", "PCS", "PIECE", "PIECES", "CT", "COUNT", "NO", "NOS", "UNIT", "UNITS", "QTY", "SET",
    "SETS", "ASSY", "ASSEMBLY", "#",
})
UNIT_M = frozenset({"M", "METER", "METERS", "METRE", "METRES", "LM", "LIN M"})
UNIT_LOT = frozenset({"LS", "L S", "LOT", "LUMP SUM", "ALLOW", "ALLOWANCE", "JOB"})
FEET_PER_METER = 3.28084


def unit_of(text: str) -> Optional[str]:
    """``"LF"``, ``"EA"``, ``"M"`` (meters), ``"LOT"`` or ``None`` for a unit cell / suffix."""
    t = " ".join(re.sub(r"[^A-Z0-9'#]+", " ", str(text).upper()).split())
    if not t:
        return None
    if t in UNIT_LF:
        return "LF"
    if t in UNIT_EA:
        return "EA"
    if t in UNIT_M:
        return "M"
    if t in UNIT_LOT:
        return "LOT"
    return None


# ================================================================================ totals

_TOTAL_RE = re.compile(r"^(?:GRAND\s+|SUB\s*-?\s*)?TOTALS?\b|\b(?:SUB\s*-?\s*)?TOTALS?\s*:?\s*$|^SUM\b")


def is_total_row(text: str) -> bool:
    """``TOTAL``, ``Subtotal CW``, ``Domestic water total``, ``GRAND TOTAL`` ..."""
    return bool(_TOTAL_RE.search(" ".join(words(text))))
