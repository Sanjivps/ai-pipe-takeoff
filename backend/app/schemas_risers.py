"""API models for vertical pipe (riser marks, floor levels) and couplings.

* A riser mark is a fitting of type ``riser`` (``FittingOut.riser``): a pipe turning up or
  down through a floor on a plan, read from the riser circle and its note
  (``app.pipeline.risers``). Vertical pipe is counted per riser, floor to floor, from the
  level elevations: printed on the drawings (``SheetOut.levels``) or entered in the
  project settings (``ProjectSettings.levels`` / ``typical_floor_height_ft``).
* In-line components (valves, unions, strainers, P/T ports) are fittings of the component
  types (``app.systems.COMPONENT_TYPES``); ``FittingOut.tag`` is their plan tag ('BV-1').
* Couplings are computed per material rule (``ProjectSettings.coupling_rules``, defaults
  below) and shown with their basis (``TakeoffLine.basis``).
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

__all__ = [
    "CouplingRule",
    "LevelOut",
    "LevelSetting",
    "RiserInfo",
    "RiserReport",
    "RiserRunOut",
    "RoughIn",
    "VerticalHeights",
    "default_coupling_rules",
]


class LevelOut(BaseModel):
    """A floor level and its elevation (feet; any datum, only differences matter)."""

    name: str  # canonical: "LEVEL 2", "ROOF", "BASEMENT"
    elevation_ft: float
    text: Optional[str] = None  # as printed, e.g. 'LEVEL 2 FF EL 14\'-0"'
    source: Literal["drawing", "settings", "typical"] = "drawing"
    sheet: Optional[str] = None  # sheet the elevation was read on


class LevelSetting(BaseModel):
    """A floor elevation entered by the estimator (wins over the drawings)."""

    name: str = Field(min_length=1, max_length=40)  # "LEVEL 2", "SECOND FLOOR", "ROOF"
    elevation_ft: float = Field(ge=-1000.0, le=10000.0)


class RiserInfo(BaseModel):
    """A riser mark's facts (``FittingOut.riser`` for fittings of type ``riser``)."""

    note: Optional[str] = Field(default=None, max_length=120)  # as written: '4"S UP', '3"V UP TO ROOF (VTR)'
    direction: Optional[Literal["up", "down", "both"]] = None
    # the plan pipe turns vertical here / the riser only passes the level / one vertical piece of a
    # single-storey isometric riser diagram or a 'DOWN WALL' note (app.pipeline.iso_risers)
    kind: Literal["turn", "pass", "drop"] = "turn"
    level: Optional[str] = Field(default=None, max_length=40)  # level of the plan the mark is on
    roof: bool = False  # goes up to / through the roof (UP TO ROOF, VTR)
    material: Optional[str] = Field(default=None, max_length=40)  # material named in the note ('CI')
    # Estimator overrides: the riser's lowest / highest level, or its vertical length outright.
    bottom_level: Optional[str] = Field(default=None, max_length=40)
    top_level: Optional[str] = Field(default=None, max_length=40)
    length_ft: Optional[float] = Field(default=None, ge=0.0, le=2000.0)
    # kind 'drop' only: what the piece runs between, read off the drawing (heights come from the
    # project settings, AFF notes and the rough-in table, never from the drawn length):
    # 'overhead', 'roof', 'floor', 'below_slab', 'fixture:<type>:<supply|drain>[:<tag>]',
    # 'aff:<feet>[:<tag>]', 'end'.
    top: Optional[str] = Field(default=None, max_length=80)
    bottom: Optional[str] = Field(default=None, max_length=80)
    top_tag: Optional[str] = Field(default=None, max_length=40)
    bottom_tag: Optional[str] = Field(default=None, max_length=40)
    chain: Optional[int] = None  # the vertical line of the diagram it is on (pieces of one stack)
    order: Optional[int] = None  # its place on that line, top first
    span: Optional[list[float]] = Field(default=None, max_length=2)  # drawn y extent (page points)
    em: Optional[float] = None  # the sheet's text height (page points): tolerances on the diagram
    vtr: Optional[float] = None  # the piece ends in a vent through the roof of this size (inches)


class RoughIn(BaseModel):
    """Rough-in heights of one fixture type (feet above the finished floor), entered by the
    estimator; empty values keep the built-in tables (``app.takeoff.vertical_drops.ROUGH_IN``,
    ``RECEPTOR``)."""

    fixture_type: str = Field(min_length=1, max_length=40)  # app.systems.FIXTURE_TYPES code
    supply_ft: Optional[float] = Field(default=None, ge=0.0, le=60.0)  # water connection
    drain_ft: Optional[float] = Field(default=None, ge=-30.0, le=60.0)  # trap arm / drain connection
    #: As a receptor: where an indirect / condensate drain ends above it (the rim of a mop sink,
    #: 0 for a floor sink or drain); ``app.takeoff.vertical_drops.RECEPTOR`` when empty.
    rim_ft: Optional[float] = Field(default=None, ge=0.0, le=60.0)


class VerticalHeights(BaseModel):
    """Heights for vertical pipe on a single-storey job (``app.takeoff.vertical_drops``), in feet
    above the finished floor. Empty values use the defaults, and every piece that uses one says
    "height assumed" in the takeoff until it is entered here."""

    piping_elevation_ft: Optional[float] = Field(default=None, ge=0.0, le=100.0)  # overhead mains, vent header
    roof_deck_ft: Optional[float] = Field(default=None, ge=0.0, le=200.0)
    below_slab_ft: Optional[float] = Field(default=None, ge=0.0, le=30.0)  # drainage depth at stack bases
    vtr_above_roof_ft: Optional[float] = Field(default=None, ge=0.0, le=20.0)  # vent extension above the roof
    drop_end_ft: Optional[float] = Field(default=None, ge=0.0, le=60.0)  # a drop to nothing readable
    rough_in: list[RoughIn] = Field(default_factory=list, max_length=60)


class CouplingRule(BaseModel):
    """How many couplings a material needs (first rule whose words appear in the material wins)."""

    name: str = Field(min_length=1, max_length=80)  # "No-hub cast iron"
    #: Words looked for in the pipe's material (case-insensitive), e.g. ["NO-HUB", "CAST IRON"].
    match: list[str] = Field(default_factory=list, max_length=20)
    #: Stick length used for couplings; None = the material rule's stick length.
    stick_length_ft: Optional[float] = Field(default=None, gt=0.0, le=100.0)
    per_stick: bool = True  # one coupling per stick (ceil(LF / stick), no waste)
    per_fitting_end: bool = False  # plus one per fitting end (no-hub bands at every joint)
    enabled: bool = True


def default_coupling_rules() -> list[CouplingRule]:
    """Hub-and-spigot cast iron: none (its joints are gaskets in the hubs, priced with the pipe and
    fittings; it comes first because its name also says cast iron); no-hub cast iron: one band
    per stick plus one per fitting end; copper, steel and plastic: one coupling per stick
    (sticks = ceil(LF / stick), no waste factor)."""
    return [
        CouplingRule(name="Hub-and-spigot cast iron (gasket joints)",
                     match=["HUB & SPIGOT", "HUB AND SPIGOT", "HUB-AND-SPIGOT", "CI_HUB"], per_stick=False),
        CouplingRule(name="No-hub cast iron", match=["NO-HUB", "NO HUB", "NOHUB", "CISPI", "CAST IRON", "CI_NOHUB"],
                     stick_length_ft=10.0, per_fitting_end=True),
        CouplingRule(name="Copper", match=["COPPER", "CU_", "TYPE L", "TYPE K", "TYPE M", "ACR"]),
        CouplingRule(name="Steel", match=["STEEL", "STL"]),
        CouplingRule(name="Plastic (PVC / CPVC / ABS)", match=["PVC", "CPVC", "ABS"]),
    ]


class RiserRunOut(BaseModel):
    """One riser measured floor to floor (``GET /projects/{pid}/risers``)."""

    key: str
    tag: Optional[str] = None
    system: str = "UNKNOWN"
    size_in: Optional[float] = None
    size_label: Optional[str] = None
    existing: bool = False
    material: Optional[str] = None
    bottom_level: Optional[str] = None
    top_level: Optional[str] = None
    bottom_elevation_ft: Optional[float] = None
    top_elevation_ft: Optional[float] = None
    vertical_ft: Optional[float] = None  # None = cannot be measured yet (see ``problem``)
    basis: str = ""
    problem: Optional[str] = None  # no level / no elevation / no top / no bottom / one level
    mark_ids: list[str] = Field(default_factory=list)  # the riser fittings (one per plan it is shown on)
    sheets: list[str] = Field(default_factory=list)
    levels: list[str] = Field(default_factory=list)  # levels with a mark
    counted: bool = True  # on an included sheet, new work (or existing work included)


class RiserReport(BaseModel):
    levels: list[LevelOut] = Field(default_factory=list)
    runs: list[RiserRunOut] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    total_vertical_ft: float = 0.0  # counted risers only
    #: Vertical pipe of a single-storey job read from its riser diagrams (app.takeoff.vertical_drops),
    #: counted in the takeoff besides the risers above; its pieces, and whether any height is assumed.
    diagram_vertical_ft: float = 0.0
    diagram_pieces: int = 0
    diagram_heights_assumed: bool = False
