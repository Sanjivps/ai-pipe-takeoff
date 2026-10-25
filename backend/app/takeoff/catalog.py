"""Default pipe material catalog and the rule matcher used by the takeoff engine.

A project's ``ProjectSettings.materials`` is an ordered list of
:class:`~app.schemas.MaterialRule`. Each rule maps a piping system plus a nominal
size range to a material, a stick (random length) and an optional unit price.
When a project has no rules of its own, :func:`default_materials` supplies the
set below. Estimators are expected to edit it to match the project specification
(Division 22 / 23); the defaults only have to be *plausible* so a first takeoff is
immediately useful.

Default assumptions (US commercial / tenant-improvement work)
------------------------------------------------------------
=====================  =====================================  ==========  =======================================
System                 Material                               Stick (ft)  Notes
=====================  =====================================  ==========  =======================================
SAN, VENT, STORM       PVC DWV Sch 40 (ASTM D2665 fittings)   20          Common default above and below grade
                                                                          where code allows. Many specs require
                                                                          Cast Iron No-Hub (CISPI 301, 10' lengths)
                                                                          above grade; override per spec.
CW, HW, HWR            Copper Type L (ASTM B88)               20          Hard-drawn straight lengths.
GAS                    Black Steel Sch 40 (ASTM A53)          21          Threaded <= 2", welded above.
CD                     PVC Sch 40 (ASTM D1785 pipe)           20          Copper DWV / Type M is a common alternate.
ID                     Copper Type L (ASTM B88)               20          Indirect / relief drains to a receptor.
NPW                    Copper Type L (ASTM B88)               20
HHW, CHW  <= 2"        Copper Type L (ASTM B88)               20          Typical hydronic spec split:
HHW, CHW  >  2"        Black Steel Sch 40 (ASTM A53)          21          copper 2" and smaller, steel above.
CNDW                   Black Steel Sch 40 (ASTM A53)          21
RL                     ACR Copper (ASTM B280)                 20          Hard-drawn lengths; small line sets are
                                                                          often bought as 50' soft coils instead.
STEAM                  Black Steel Sch 40 (ASTM A53)          21          LPS / MPS / HPS supply.
STEAMC                 Black Steel Sch 80 (ASTM A53)          21          Condensate return (LPC / MPC / HPC).
UNKNOWN                Unspecified                            20          Classify the pipe to get a material.
=====================  =====================================  ==========  =======================================

No prices are shipped (``unit_cost_per_ft = 0`` means "not priced"): material
pricing is volatile and regional, so the estimator enters it per project.

Hanger spacing (:func:`default_hanger_rules`)
---------------------------------------------
Horizontal hanger spacing per material, from the International Plumbing Code (Table 308.5,
maximum horizontal spacing). They are code maxima, so a project specification that hangs pipe
closer (MSS SP-58 tables, "within 18 inches of each joint") is entered in Settings; the
client's own rule is client question Q12. Pipe below the slab is bedded, not hung: it gets
no hangers unless ``ProjectSettings.hangers_below_slab``. A hanger line is
``ceil(LF / spacing)`` per system, size and material, on the LF without waste.

=================================  ===========  ==============================================
Material (words in its name)       Spacing      Notes
=================================  ===========  ==============================================
Cast iron (no-hub, hub & spigot)   10 ft        IPC: 5 ft, 10 ft where 10 ft lengths are
                                                installed (CISPI 301 / ASTM A74 come in 10 ft)
Copper, 1-1/4" and smaller         6 ft         Copper and copper-alloy tubing
Copper, 1-1/2" and larger          10 ft
CPVC, 1" and smaller               3 ft
CPVC, 1-1/4" and larger            4 ft
PVC, ABS                           4 ft
Steel (black, galvanized)          12 ft
PEX                                2.67 ft      32 inches
Polypropylene, 1" and smaller      2.67 ft
Polypropylene, 1-1/4" and larger   4 ft
anything else                      ``hanger_spacing_ft`` (8 ft by default)
=================================  ===========  ==============================================

Matching semantics (:func:`material_for`)
-----------------------------------------
* Rules are scanned in order and the **first match wins**, so specific rules go
  before general ones.
* A rule matches when its system equals the pipe system (case-insensitive) and
  ``min_size_in <= size_in <= max_size_in`` (both bounds inclusive). Contiguous
  splits are therefore written as ``max_size_in=2.0`` followed by
  ``min_size_in=2.0``: 2" hits the first rule, 2-1/2" the second, and any
  off-nominal size in between still finds a rule.
* An unsized pipe (``size_in is None``) matches the first rule of its system, so
  it still gets a material and stick length; the takeoff flags unsized pipe
  separately.
"""
from __future__ import annotations

import math
from collections.abc import Sequence

from app.schemas import HangerRule, MaterialRule

__all__ = [
    "DEFAULT_STICK_LENGTH_FT",
    "UNSPECIFIED_MATERIAL",
    "default_hanger_rules",
    "default_materials",
    "find_rule_by_material",
    "hanger_rule_for",
    "known_material_rule",
    "material_for",
]

#: Stick length assumed when no rule supplies one (the most common random length).
DEFAULT_STICK_LENGTH_FT = 20.0

#: Material name used for pipe that has not been classified into a system.
UNSPECIFIED_MATERIAL = "Unspecified"

_PVC_DWV = "PVC DWV Sch 40"
_PVC_40 = "PVC Sch 40"
_COPPER_L = "Copper Type L (ASTM B88)"
_BLACK_STEEL = "Black Steel Sch 40 (ASTM A53)"
_ACR = "ACR Copper (ASTM B280)"
_BLACK_STEEL_80 = "Black Steel Sch 80 (ASTM A53)"


def default_materials() -> list[MaterialRule]:
    """Return a fresh copy of the default material rules (safe for callers to mutate).

    See the module docstring for the assumptions behind each rule.
    """
    rules: list[MaterialRule] = []
    for system in ("SAN", "VENT", "STORM"):
        rules.append(MaterialRule(system=system, material=_PVC_DWV, stick_length_ft=20.0))
    for system in ("CW", "HW", "HWR"):
        rules.append(MaterialRule(system=system, material=_COPPER_L, stick_length_ft=20.0))
    rules.append(MaterialRule(system="GAS", material=_BLACK_STEEL, stick_length_ft=21.0))
    rules.append(MaterialRule(system="CD", material=_PVC_40, stick_length_ft=20.0))
    rules.append(MaterialRule(system="ID", material=_COPPER_L, stick_length_ft=20.0))
    rules.append(MaterialRule(system="NPW", material=_COPPER_L, stick_length_ft=20.0))
    for system in ("HHW", "CHW"):
        rules.append(MaterialRule(system=system, max_size_in=2.0, material=_COPPER_L, stick_length_ft=20.0))
        rules.append(MaterialRule(system=system, min_size_in=2.0, material=_BLACK_STEEL, stick_length_ft=21.0))
    rules.append(MaterialRule(system="CNDW", material=_BLACK_STEEL, stick_length_ft=21.0))
    rules.append(MaterialRule(system="RL", material=_ACR, stick_length_ft=20.0))
    rules.append(MaterialRule(system="STEAM", material=_BLACK_STEEL, stick_length_ft=21.0))
    rules.append(MaterialRule(system="STEAMC", material=_BLACK_STEEL_80, stick_length_ft=21.0))
    rules.append(MaterialRule(system="UNKNOWN", material=UNSPECIFIED_MATERIAL, stick_length_ft=20.0))
    return rules


def _norm(code: str | None) -> str:
    return (code or "").strip().upper()


def material_for(
    system: str,
    size_in: float | None,
    rules: Sequence[MaterialRule] | None = None,
) -> MaterialRule | None:
    """Return the first rule matching ``system`` and ``size_in``, or ``None``.

    ``rules`` defaults to :func:`default_materials` when ``None`` (an explicitly
    empty list means "no rules" and always returns ``None``). A non-finite or
    non-positive size is treated as unsized.
    """
    if rules is None:
        rules = default_materials()
    code = _norm(system)
    size = size_in if size_in is not None and math.isfinite(size_in) and size_in > 0 else None
    for rule in rules:
        if _norm(rule.system) != code:
            continue
        if size is None or rule.min_size_in <= size <= rule.max_size_in:
            return rule
    return None


def find_rule_by_material(
    material: str,
    rules: Sequence[MaterialRule],
    system: str | None = None,
) -> MaterialRule | None:
    """Find a rule by material name (case-insensitive), preferring one for ``system``.

    Used when an estimator overrides a pipe's material: the stick length and
    price still come from the catalog if that material appears in it.
    """
    wanted = material.strip().casefold()
    if not wanted:
        return None
    fallback: MaterialRule | None = None
    code = _norm(system)
    for rule in rules:
        if rule.material.strip().casefold() != wanted:
            continue
        if system is None or _norm(rule.system) == code:
            return rule
        if fallback is None:
            fallback = rule
    return fallback


def known_material_rule(material: str, system: str | None = None) -> MaterialRule | None:
    """An unpriced rule for a material the drawing vocabulary knows (``app.pipeline.materials``)
    but the project's rules do not list, with its standard stick length: "Cast Iron No-Hub
    (CISPI 301)" -> 10 ft. ``None`` for an unknown material."""
    from app.pipeline import materials  # pure module; late import keeps the catalog import-light

    code = materials.material_code(material)
    stick = materials.stick_length_ft(code)
    if code is None or stick is None:
        return None
    return MaterialRule(system=_norm(system) or "UNKNOWN", material=material.strip(), stick_length_ft=stick)


def default_hanger_rules() -> list[HangerRule]:
    """A fresh copy of the default hanger spacing rules (see the module docstring); CPVC comes
    before PVC because its name contains PVC."""
    return [
        HangerRule(name="Cast iron", match=["CAST IRON", "CISPI", "NO-HUB", "CI_"], spacing_ft=10.0),
        HangerRule(name='Copper, 1-1/4" and smaller', match=["COPPER", "CU_", "TYPE L", "TYPE K", "TYPE M", "ACR"],
                   max_size_in=1.25, spacing_ft=6.0),
        HangerRule(name='Copper, 1-1/2" and larger', match=["COPPER", "CU_", "TYPE L", "TYPE K", "TYPE M", "ACR"],
                   min_size_in=1.25, spacing_ft=10.0),
        HangerRule(name='CPVC, 1" and smaller', match=["CPVC"], max_size_in=1.0, spacing_ft=3.0),
        HangerRule(name='CPVC, 1-1/4" and larger', match=["CPVC"], min_size_in=1.0, spacing_ft=4.0),
        HangerRule(name="PVC and ABS", match=["PVC", "ABS"], spacing_ft=4.0),
        HangerRule(name="Steel", match=["STEEL", "STL", "GALV"], spacing_ft=12.0),
        HangerRule(name="PEX", match=["PEX"], spacing_ft=2.67),
        HangerRule(name='Polypropylene, 1" and smaller', match=["POLYPROPYLENE", "PP-R"], max_size_in=1.0,
                   spacing_ft=2.67),
        HangerRule(name='Polypropylene, 1-1/4" and larger', match=["POLYPROPYLENE", "PP-R"], min_size_in=1.0,
                   spacing_ft=4.0),
    ]


def hanger_rule_for(material: str | None, size_in: float | None,
                    rules: Sequence[HangerRule]) -> HangerRule | None:
    """The first enabled rule whose words appear in ``material`` (a rule without words takes
    every material) and whose size range holds ``size_in`` (an unsized pipe takes the first
    rule of its material). A size on a boundary belongs to the first rule that lists it, so a
    split is written as ``max_size_in=1.25`` then ``min_size_in=1.25``."""
    name = (material or "").upper()
    size = size_in if size_in is not None and math.isfinite(size_in) and size_in > 0 else None
    for rule in rules:
        if not rule.enabled:
            continue
        words = [w.strip().upper() for w in rule.match if w.strip()]
        if words and not any(w in name for w in words):
            continue
        if size is None or rule.min_size_in <= size <= rule.max_size_in:
            return rule
    return None
