"""Pens (stroke styles), CAD layer names and per-variant pen palettes.

Every drawn entity is drawn with a *role* (``"pipe:SAN"``, ``"wall"``, ``"tag"`` ...).
The active :class:`RenderOptions` decide which :class:`Pen` a role maps to, so the
same sheet geometry can be emitted as a color-coded export, a monochrome export, a
"same pen for every pipe" export, or a layered (OCG) export without touching the
sheet builders.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Optional

RGB = tuple[float, float, float]
PenMode = Literal["distinct", "mono", "same"]


def hex_rgb(h: str) -> RGB:
    h = h.lstrip("#")
    return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0)


@dataclass(frozen=True)
class Pen:
    width: float
    color: RGB = (0.0, 0.0, 0.0)
    dashes: tuple[float, ...] = ()  # () = solid; e.g. (6, 3)
    layer: str | None = None

    @property
    def dash_str(self) -> str | None:
        if not self.dashes:
            return None
        return "[" + " ".join(f"{d:g}" for d in self.dashes) + "] 0"


BLACK: RGB = (0.0, 0.0, 0.0)
GRAY: RGB = hex_rgb("#7a7a7a")
DARK: RGB = hex_rgb("#3c3c3c")
VENT_DASH = (6.0, 3.0)
#: RenderOptions.below_floor_linetype: sanitary below the floor.
BELOW_FLOOR_DASH = (12.0, 1.6)
GRID_DASH = (18.0, 4.0, 3.0, 4.0)
HIDDEN_DASH = (4.0, 3.0)

# AIA / NCS layer names used by the layered variant.
LAYERS: dict[str, str] = {
    "pipe:SAN": "P-SANR-PIPE",
    "pipe:VENT": "P-VENT-PIPE",
    "pipe:CW": "P-DOMW-CPIP",
    "pipe:HW": "P-DOMW-HPIP",
    "pipe:HWR": "P-DOMW-RPIP",
    "pipe:GAS": "P-NGAS-PIPE",
    "pipe:CD": "P-COND-PIPE",
    "pipe:STORM": "P-STRM-PIPE",
    "riser": "P-ANNO-SYMB",
    "fixture": "P-FIXT",
    "tag": "P-ANNO-TEXT",
    "label": "P-ANNO-TEXT",
    "leader": "P-ANNO-TEXT",
    "anno": "P-ANNO-TEXT",
    "note": "P-ANNO-NOTE",
    "cloud": "G-ANNO-REVS",
    "wall": "A-WALL",
    "door": "A-DOOR",
    "grid": "A-GRID",
    "gridtag": "A-GRID",
    "dim": "A-ANNO-DIMS",
    "room": "A-ANNO-TEXT",
    "arch": "A-FLOR-EVTR",
    "border": "G-ANNO-TTLB",
    "titleblock": "G-ANNO-TTLB",
    "duct": "M-HVAC-DUCT",
    "equip": "M-HVAC-EQPM",
    "table": "P-ANNO-SCHD",
    "detail": "P-DETL",
    "legend": "P-ANNO-LGND",
}

# Pipe pens of the color-coded ("distinct") export: each system has its own pen.
_DISTINCT_PIPES: dict[str, Pen] = {
    "SAN": Pen(1.40, BLACK),
    "VENT": Pen(0.70, BLACK, VENT_DASH),
    "CW": Pen(0.70, hex_rgb("#1f3fbf")),
    "HW": Pen(0.70, hex_rgb("#bf1f1f")),
    "HWR": Pen(0.55, hex_rgb("#a0186a")),
    "GAS": Pen(0.85, hex_rgb("#7a5c00")),
    "CD": Pen(0.60, hex_rgb("#00706a")),
    "STORM": Pen(1.20, hex_rgb("#3a2a8c")),
}
# Monochrome export: heavier soil/waste/storm, everything else one pen; vents dashed.
_MONO_PIPES: dict[str, Pen] = {
    "SAN": Pen(1.40, BLACK),
    "STORM": Pen(1.40, BLACK),
    "VENT": Pen(0.70, BLACK, VENT_DASH),
}
_SAME_PIPE = Pen(0.70, BLACK)
#: The existing-work pen per ``RenderOptions.existing_pen`` (it keeps its system's dash pattern):
#: 'thin' as on the client's tenant plans; 'heavy' (existing drawn heavier than new work),
#: 'screened' (a halftone gray) and 'colour' (one coloured pen) are conventions of other offices.
EXISTING_PENS: dict[str, Pen] = {
    "thin": Pen(0.25, BLACK),
    "heavy": Pen(1.0, BLACK),
    "screened": Pen(0.5, hex_rgb("#8c8c8c")),
    "colour": Pen(0.7, hex_rgb("#c8007a")),
}

_ROLE_PENS: dict[str, Pen] = {
    "riser": Pen(0.60, BLACK),
    "fixture": Pen(0.45, DARK),
    "tag": Pen(0.50, BLACK),
    "leader": Pen(0.35, BLACK),
    "anno": Pen(0.50, BLACK),
    "note": Pen(0.50, BLACK),
    "cloud": Pen(0.80, BLACK),
    "wall": Pen(0.50, GRAY),
    "door": Pen(0.30, GRAY),
    "grid": Pen(0.30, GRAY, GRID_DASH),
    "gridtag": Pen(0.40, GRAY),  # grid bubbles are solid circles
    "dim": Pen(0.25, GRAY),
    "room": Pen(0.30, GRAY),
    "arch": Pen(0.30, GRAY),
    "border": Pen(1.60, BLACK),
    "titleblock": Pen(0.60, BLACK),
    "duct": Pen(0.60, BLACK),
    "equip": Pen(0.50, BLACK),
    "table": Pen(0.45, BLACK),
    "detail": Pen(0.45, BLACK),
    "legend": Pen(0.45, BLACK),
}

TEXT_COLORS: dict[str, RGB] = {"room": GRAY, "dim": GRAY, "grid": GRAY, "gridtag": GRAY}


@dataclass(frozen=True)
class RenderOptions:
    """How one PDF variant is emitted. Geometry/truth never depend on these, except
    ``scale`` / ``offset`` (display = sheet * scale + offset) and ``rotation`` (page /Rotate)."""

    pen_mode: PenMode = "distinct"
    layers: bool = False
    exploded: bool = False
    shx: bool = False
    outlined: bool = False  # every glyph drawn as a filled outline, no text layer
    rotation: int = 0
    scale: float = 1.0
    seed: int = 1234
    extras: dict[str, str] = field(default_factory=dict)
    #: Print the sheet "fit to page" on this paper ("11x17"), centred: the scale and offset
    #: follow from the sheet size, and the sheet's paper outline is drawn (a fitted print).
    print_to: str | None = None
    #: With ``print_to``: the printer's margin (pt) the fitted sheet keeps from the paper edges
    #: on every side (0: flush, as "fit to page" in a PDF printer; a desk printer keeps ~0.12").
    print_margin_pt: float = 0.0
    #: Display offset of the sheet on the page (set from ``print_to``; (0, 0) otherwise).
    offset: tuple[float, float] = (0.0, 0.0)
    #: Architectural dimension strings on the plans (off: nothing to measure the scale from,
    #: like the client's plumbing sheets).
    dimensions: bool = True
    # --- drafting conventions seen on the client's set (Track G); off by default, so the
    # committed variants are byte-identical.
    #: clear space (pt) between an inline label and the broken pipe ends (None: network.GAP_PAD);
    #: ~0.5 puts the pipe end right against the label's first character ('1 1/2"CW')
    label_gap_pt: Optional[float] = None
    #: P2.0 fixture connection schedule: "ruled" (CAD table), "rulefree" (text only, no rules)
    schedule_style: str = "ruled"
    #: tag and description in one 'FIXTURE' column ('WC - WATER CLOSET ...')
    schedule_combined: bool = False
    #: one letter dropped in a long header word ('FXTURE' / 'DESCRIPTON'), as OCR reads it
    schedule_header_typo: bool = False
    #: a paragraph tag list ('TMV  THERMOSTATIC MIXING VALVE ...') right beside the schedule
    schedule_paragraph: bool = False
    #: the connection schedule split in two tables side by side (first rows left, the rest
    #: right), 60 pt apart: rule-free, their header lines read as one line
    schedule_split: bool = False
    #: header of the schedule's tag column ('TAG'; 'ID' and 'MARK' are drawn too)
    schedule_tag_header: str = "TAG"
    #: MP1.0 legend also lists indirect drain (ID), non-potable water (NPW) and steam (LPS)
    legend_extra_systems: bool = False
    #: Sanitary waste drawn in a BELOW FLOOR linetype (long dashes, short breaks: one slab-on-grade
    #: storey) next to a solid ABOVE FLOOR twin in the same pen in the MP1.0 legend (Track I; with
    #: ``exploded`` the dashes are loose strokes, like the client's print). Every sanitary pipe of
    #: the set is then below the floor (the truth files are unchanged: the option says it).
    below_floor_linetype: bool = False
    # Non-pipe linework in piping pens (Track C, see synth/nonpipe.py); all off by default.
    grid_exploded: bool = False
    grid_beside_pipe: bool = False
    north_arrow_style: str = "plain"  # "hatched": straight segments in a piping pen
    title_underline_in_pipe_pen: bool = False
    panel_outlines_in_pipe_pen: bool = False
    equipment_outlines_in_pipe_pen: bool = False
    legend_pens_collapsed: bool = False
    electrical_one_line_view: bool = False
    looped_header: bool = False  # control: real labelled looped pipe
    # New vs existing from the line weight (Track E); 'same' (the default) draws existing pipe
    # in its system's pen. 'thin': existing pipe in one thin black existing-work pen (0.25 pt) that
    # keeps its system's dash pattern, as on the client's tenant plans.
    existing_pen: str = "same"
    # Fitting drafting conventions (Track D, see synth/network.py); all off by default.
    #: a short tick across every leg of every fitting, a little way from the fitting
    fitting_end_ticks: bool = False
    #: clear space (pt) each side of the over pipe where the lower pipe is broken at a
    #: crossing (None: 3.2); ~0.6 is a broken line passing tight under the other
    crossing_gap_pt: Optional[float] = None
    #: how a riser (pipe turning vertical) is drawn in plans: "circle" (the pipe stops at
    #: its edge) or "c_center" (an open C with the pipe running into its centre; every
    #: other one has a short arrester stub beyond it)
    elbow_down_style: str = "circle"
    #: ball valves drawn with end ticks and a handle flag beside the pipe (set_extended)
    valve_handle_flags: bool = False
    #: P1.1's enlarged plan gets two trap primers (a CW branch turning down at each) whose
    #: 1/2" tubing curves to a floor drain in the trap-primer linetype: "dashes" (every dash
    #: its own little polyline along the arc, as on the client's print) or "path" (one
    #: polyline with a dash pattern). "" (default): no trap primers.
    curved_tubing: str = ""
    #: that tubing's linetype: dash, gap (pt on the sheet). The default is the client's print
    #: (dashes about 1.05 text heights, gaps about half a text height); a tight linetype (a gap
    #: within the snap tolerance, e.g. (4, 2) or (7, 1.6)) tests tubing whose dashes the graph
    #: joins by itself.
    tubing_dash: tuple[float, float] = (7.0, 3.2)
    # Single-storey vertical pipe (Track H, synth/iso_nts.py); off by default.
    #: P1.1's isometric riser diagrams: "scale" (modelled in 3-D, drawn to proportion) or "nts" (every
    #: drop drawn the same length, floor-line ellipses, a VTR note, an AFF note and a DOWN WALL keyed note)
    riser_style: str = "scale"
    #: "nts" only: the drawn length of every drop (model units); the truth does not depend on it
    riser_drop: float = 3.0

    def pen(self, role: str) -> Pen:
        if role.startswith("pipe:"):
            system = role.split(":", 1)[1]
            if self.pen_mode == "distinct":
                base = _DISTINCT_PIPES.get(system, Pen(0.7, BLACK))
            elif self.pen_mode == "mono":
                base = _MONO_PIPES.get(system, _SAME_PIPE)
            else:
                base = Pen(_SAME_PIPE.width, _SAME_PIPE.color, VENT_DASH if system == "VENT" else ())
            if self.below_floor_linetype and system == "SAN":
                base = Pen(base.width, base.color, BELOW_FLOOR_DASH)
            if self.legend_pens_collapsed:
                from .nonpipe import collapsed_pen

                base = collapsed_pen(system, base)
        else:
            base = _ROLE_PENS.get(role, Pen(0.5, BLACK))
        layer = LAYERS.get(role) if self.layers else None
        return Pen(base.width, base.color, base.dashes, layer)

    def text_color(self, role: str) -> RGB:
        return TEXT_COLORS.get(role, BLACK)

    def layer(self, role: str) -> str | None:
        return LAYERS.get(role) if self.layers else None
