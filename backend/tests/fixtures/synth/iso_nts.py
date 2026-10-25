"""Single-storey isometric riser diagrams drawn NOT to scale (Track H, ``RenderOptions.riser_style
= "nts"``), like the client's P1.1.

The drafter draws every drop the same length whatever its height (``riser_drop`` model units), a
small flat ellipse where a stack passes the floor, the building drain and the WC closet arms below
the floor, wall-hung fixtures' trap arms joining their stack above it, a vent header joining the
stack tops and one stack carried up through the roof with a ``3"VTR (ON ROOF)`` note. One AFF note
gives the water heater's height. On the enlarged plan a keyed note sends the water heater's relief
pipe DOWN WALL to the floor drain.

**The truth comes from the job's heights, never from the strokes** (:data:`JOB`, :data:`ROUGH_IN`:
what the estimator would enter in Settings), so variants that differ only in ``riser_drop`` (the
drawn length) have the same truth. Every vertical piece is listed in the page's
``extra.single_storey`` = ``{heights, rough_in, pieces[{system, size_in, top_ft, bottom_ft, lf,
what}], vertical_lf_by_system_size {'SAN|2': ...}, vertical_lf, vtr_count}``. Piece rules (the
conventions the drawing follows): a drop runs from the overhead piping to its fixture's supply
height (the AFF note when there is one); a stack from below the slab through the floor to the
vent header, drawn in the vent's pen all the way: vent above its fixture's trap arm, sanitary below
it at the trap arm's size (a vent carries no water); a stack with no trap arm is sanitary below the
floor at the size of the drain it joins; the VTR stack on to the roof plus the vent's extension; a
WC's closet riser from below the slab to the floor. Every drop and arm carries its size label.
"""
from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING, Any

from .canvas import text_width
from .geom import BBox, inflate
from .layout import HARD
from .model import FixtureRec, Label
from .symbols import arrow_leader

if TYPE_CHECKING:
    from .context import SheetContext, ViewContext

#: The job's heights (feet above the finished floor): what an estimator enters in Settings.
JOB: dict[str, float] = {"piping_elevation_ft": 11.0, "roof_deck_ft": 18.0, "below_slab_ft": 1.5,
                         "vtr_above_roof_ft": 1.0}
#: Rough-in heights per fixture type (supply, drain), feet AFF.
ROUGH_IN: dict[str, tuple[Any, Any]] = {
    "water_closet": (1.25, None), "urinal": (4.0, 1.75), "lavatory": (2.0, 1.25), "drinking_fountain": (3.0, 1.5),
    "water_heater": (6.0, None),
}
#: The water heater's height as its AFF note prints it (wins over the rough-in table).
WH_AFF = 5.5
WH_AFF_TEXT = "(5'-6\" AFF)"
#: The keyed note (enlarged plan) that sends the relief pipe down the wall.
GENERAL_NOTE = "VERTICAL PIPING IS SHOWN ON THE ISOMETRIC RISER DIAGRAMS; RISER DIAGRAMS ARE NOT TO SCALE."
DOWN_WALL_NOTE = "ROUTE WATER HEATER RELIEF PIPE DOWN WALL AND TERMINATE OVER FLOOR DRAIN WITH AIR GAP."
FLOOR_ELLIPSE = (9.6, 4.0)  # w, h (sheet pt): a horizontal circle seen in isometric

P_TOP = JOB["piping_elevation_ft"]


def _u(sc: "SheetContext") -> float:
    """Drawn model units per schematic step (``riser_drop`` / 3)."""
    return float(sc.opts.riser_drop) / 3.0


class _Pieces:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def add(self, system: str, size: float | None, top: float, bottom: float, what: str) -> None:
        lf = round(abs(top - bottom), 4)
        if lf > 0:
            self.items.append({"system": system, "size_in": size, "top_ft": top, "bottom_ft": bottom, "lf": lf,
                               "what": what})


def _ellipse(vc: "ViewContext", at: tuple[float, float, float]) -> None:
    c = vc.P(at)
    w, h = FLOOR_ELLIPSE
    vc.oval((c[0] - w / 2, c[1] - h / 2, c[0] + w / 2, c[1] + h / 2), "fixture", obstacle=HARD)


def _note(vc: "ViewContext", text: str, tip: tuple[float, float], dx: float, dy: float) -> BBox:
    size = 6.0
    w = text_width(text, size)
    pos = (tip[0] + dx, tip[1] + dy)
    b = vc.text(pos, text, size, role="note", anchor="r" if dx < 0 else "l", valign="mid")
    end = (b[2] + 1.5, pos[1]) if dx < 0 else (b[0] - 1.5, pos[1])
    arrow_leader(vc, end, tip)
    vc.obs.add_polyline([end, tip], HARD)
    del w
    return b


# ===================================================================== waste & vent
def waste_vent(sc: "SheetContext", target: BBox, iso_view, pieces: _Pieces) -> "ViewContext":
    u = _u(sc)
    zh, zarm, zr, zb = 5.0 * u, 1.2 * u, 8.0 * u, -1.0  # header, wall-fixture arms, roof, below the floor
    extent = [(0, 0, zb), (26, 0, zb), (3, 3, 0.6 * u), (20, 0, zr), (4, -1.5, zh), (18, 3, zb)]
    vc = iso_view(sc, "WASTE & VENT RISER DIAGRAM", "2", extent, target)
    net = vc.net
    below = -JOB["below_slab_ft"]
    net.add("SAN", 4, [(0, 0, zb), (21, 0, zb)], name="n_drain", labels=[Label(pref=0.3), Label(pref=0.8)])
    net.add("SAN", 4, [(21, 0, zb), (26, 0, zb)], existing=True, name="n_drain_exist", labels=Label(pref=0.5))
    vc.tag_fixture("cleanout", "WCO", vc.P((0, 0, zb)), prefer="W")
    # water closets: arm below the floor, closet riser up through the floor to the bowl
    for i, x in enumerate((3.0, 5.0)):
        net.add("SAN", 3, [(x, 0, zb), (x, 3, zb), (x, 3, 0.6 * u)], token="W", name=f"n_wc{i}",
                labels=Label(pref=0.35, seg=0) if i == 0 else False)
        vc.tag_fixture("water_closet", "WC", vc.P((x, 3, 0.6 * u)), prefer="S")
        pieces.add("SAN", 3, 0.0, below, "WC closet riser")
    # stacks: below-floor arm from the drain, up through the floor
    stacks = [  # (x, fixture type, tag, wet size)
        (4.0, None, None, 3), (8.0, "urinal", "UR", 2), (12.0, "lavatory", "LV", 2), (16.0, "drinking_fountain", "EWC", 2),
    ]
    for i, (x, ftype, tag, wet) in enumerate(stacks):
        # one stroke in the vent's pen from the drain to the header; a vent carries no water, so
        # below the trap arm (or the floor) it is the drain it runs down to
        net.add("VENT", 2, [(x, 0, zb), (x, 0, zh)], name=f"n_stack{i}", labels=Label(pref=0.8))
        if ftype is None:  # a vent stack for the closets
            pieces.add("SAN", 4, 0.0, below, "stack below the floor (the drain's size: no trap arm)")
            pieces.add("VENT", 2, P_TOP, 0.0, "vent stack")
        else:
            drain = ROUGH_IN[ftype][1]
            net.add("SAN", wet, [(x, 0, zarm), (x, -1.5, zarm)], token="W", name=f"n_arm{i}", labels=Label(pref=0.6))
            vc.tag_fixture(ftype, tag, vc.P((x, -1.5, zarm)), prefer="N")
            pieces.add("SAN", wet, drain, below, f"{tag} stack, wet")
            pieces.add("VENT", 2, P_TOP, drain, f"{tag} stack, vent")
        _ellipse(vc, (x, 0, 0.0))
    for i, x in enumerate((3.0, 5.0)):
        _ellipse(vc, (x, 3, 0.0))
    # vent header over the stack tops, into the VTR stack
    net.add("VENT", 2, [(4, 0, zh), (20, 0, zh)], name="n_vent_hdr", labels=Label(pref=0.3))
    net.add("VENT", 3, [(20, 0, zb), (20, 0, zr)], name="n_vtr_stack", labels=Label(pref=0.45))
    _ellipse(vc, (20, 0, 0.0))
    pieces.add("SAN", 4, 0.0, below, "VTR stack below the floor")
    pieces.add("VENT", 3, JOB["roof_deck_ft"] + JOB["vtr_above_roof_ft"], 0.0, "VTR stack")
    net.add("SAN", 3, [(18, 3, zb), (18, 0, zb)], token="W", name="n_fd", labels=Label(pref=0.5))
    vc.tag_fixture("floor_drain", "FD", vc.P((18, 3, zb)), prefer="S")

    def vtr_note() -> None:
        _note(vc, '3"VTR (ON ROOF)', vc.P((20, 0, zr)), -30.0, -6.0)

    vc.after_layout(vtr_note)
    vc.finish()
    return vc


# ===================================================================== water
def water(sc: "SheetContext", target: BBox, iso_view, pieces: _Pieces) -> "ViewContext":
    from .sheet_p11 import _iso_tank

    u = _u(sc)
    zm, zh, ze, zt = 5.0 * u, 5.6 * u, 2.0 * u, 3.0 * u  # CW main, HW main, drop ends, tank top
    extent = [(26, 0, zm), (2, 0, ze), (2, 0, zm), (23.5, -1.2, zh), (22.75, -0.6, 0.0), (15, 0, ze)]
    vc = iso_view(sc, "WATER RISER DIAGRAM", "3", extent, target)
    net = vc.net
    _iso_tank(vc, (22.75, -0.6), zt, (vc.P((22, 0, zt)), vc.P((23.5, -1.2, zt))))
    wh = next(f for f in vc.fixtures if f.tag == "WH")
    net.add("CW", 1.25, [(26, 0, zm), (12, 0, zm)], name="n_cw_a", labels=Label(pref=0.55))
    net.add("CW", 1.0, [(12, 0, zm), (2, 0, zm), (2, 0, ze)], name="n_cw_b", labels=Label(pref=0.5, seg=0))
    vc.tag_fixture("water_closet", "WC", vc.P((2, 0, ze)), prefer="S")
    pieces.add("CW", 1.0, P_TOP, ROUGH_IN["water_closet"][0], "WC drop")
    drops = [("WC", "water_closet", 1.0, 5.5), ("UR", "urinal", 0.75, 9.0), ("LV", "lavatory", 0.5, 15.0),
             ("LV", "lavatory", 0.5, 18.0)]
    for i, (tag, ftype, size, x) in enumerate(drops):
        net.add("CW", size, [(x, 0, zm), (x, 0, ze)], name=f"n_cw_drop{i}", labels=Label(pref=0.5))
        vc.tag_fixture(ftype, tag, vc.P((x, 0, ze)), prefer="S")
        pieces.add("CW", size, P_TOP, ROUGH_IN[ftype][0], f"{tag} drop")
    net.add("CW", 0.75, [(22, 0, zm), (22, 0, zt)], name="n_cw_wh", labels=Label(pref=0.35))
    pieces.add("CW", 0.75, P_TOP, WH_AFF, "WH cold water")
    net.add("HW", 0.75, [(23.5, -1.2, zt), (23.5, -1.2, zh), (18, -1.2, zh)], name="n_hw_a", labels=Label(pref=0.7, seg=1))
    pieces.add("HW", 0.75, P_TOP, WH_AFF, "WH hot water")
    net.add("HW", 0.5, [(18, -1.2, zh), (15, -1.2, zh), (15, -1.2, zh - 3.0 * u)], name="n_hw_b",
            labels=Label(pref=0.6, seg=1))
    net.add("HW", 0.5, [(18, -1.2, zh), (18, -1.2, zh - 3.0 * u)], name="n_hw_lv2", labels=Label(pref=0.5))
    for _ in range(2):
        pieces.add("HW", 0.5, P_TOP, ROUGH_IN["lavatory"][0], "LV hot water drop")

    def notes() -> None:
        tb = wh.tag_bbox or wh.bbox
        pos = ((tb[0] + tb[2]) / 2.0, tb[3] + 5.0)
        bb = vc.text(pos, WH_AFF_TEXT, 6.0, role="note", anchor="c", valign="mid")
        vc.obs.add_box(inflate(bb, 1.0), HARD)

    vc.after_layout(notes)
    vc.finish()
    return vc


def truth(pieces: _Pieces, relief: bool) -> dict[str, Any]:
    items = list(pieces.items)
    if relief:  # the DOWN WALL keyed note: water heater (its AFF note) to the floor drain's rim
        items.append({"system": "ID", "size_in": None, "top_ft": WH_AFF, "bottom_ft": 0.0, "lf": WH_AFF,
                      "what": "WH relief down the wall (keyed note)"})
    by: dict[str, float] = defaultdict(float)
    for p in items:
        by[f"{p['system']}|{p['size_in'] or 0:g}"] += p["lf"]
    return {
        "heights": dict(JOB),
        "rough_in": {k: {"supply_ft": v[0], "drain_ft": v[1]} for k, v in ROUGH_IN.items()},
        "aff_notes": {"WH": WH_AFF},
        "pieces": items,
        "vertical_lf_by_system_size": {k: round(v, 4) for k, v in sorted(by.items())},
        "vertical_lf": round(sum(by.values()), 4),
        "vtr_count": 1,
    }


__all__ = ["DOWN_WALL_NOTE", "GENERAL_NOTE", "JOB", "ROUGH_IN", "WH_AFF", "truth", "waste_vent", "water"]
_ = FixtureRec  # re-exported type for callers


def variants() -> dict[str, Any]:
    """Single-storey variants with not-to-scale risers (in memory, not committed): the riser
    reader is scored on them in tests/test_iso_risers.py. ``set_single_long`` is the control:
    the same drawing with every drop drawn longer, so the same truth."""
    from .build import Variant
    from .styles import RenderOptions

    sheets = ("MP1.0", "P1.1", "P2.0")
    out = [
        Variant("set_single", "Legend, P1.1 and P2.0 with not-to-scale single-storey risers (uniform drops, floor "
                "ellipses, a VTR note, an AFF note, a DOWN WALL keyed note).", sheets, RenderOptions(riser_style="nts")),
        Variant("set_single_long", "set_single with every drop drawn 5/3 as long (same truth).", sheets,
                RenderOptions(riser_style="nts", riser_drop=5.0)),
        Variant("set_single_outlined", "set_single printed to fit 11x17 with every glyph a filled outline (read with "
                "OCR).", sheets, RenderOptions(riser_style="nts", print_to="11x17", outlined=True)),
    ]
    return {v.name: v for v in out}
