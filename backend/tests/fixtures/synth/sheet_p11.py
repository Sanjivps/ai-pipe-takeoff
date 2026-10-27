"""P1.1 — PLUMBING PARTIAL PLANS AND RISERS.

* View 1: ENLARGED RESTROOM PLAN at 1/2" = 1'-0" — the building-B restroom group
  (outlined on P1.0B) with a back-to-back plumbing chase: fixtures face east and
  west, so branch labels run horizontally and chase labels vertically.
* View 2: WASTE & VENT RISER DIAGRAM, isometric, SCALE: NONE.
* View 3: WATER RISER DIAGRAM, isometric, SCALE: NONE.

Riser diagrams are modelled in 3-D (x east, y south, z up) and projected with true
30-degree isometric axes; their fittings are derived in 3-D (so a vertical rise is a
90-degree elbow even though it looks like 60/120 degrees on paper). Nothing in the
riser views counts toward the takeoff (no length, ``counted: false``).
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING, Sequence

from shapely.geometry import LineString, box

from . import arch, building_b, iso_nts
from .building_b import CW_ENTRY_LOCAL, SAN_EXIT_LOCAL
from .canvas import text_geometry, text_width
from .frame import frame
from .geom import BBox, Pt, bbox_of, inflate
from .layout import HARD
from .model import Label, View
from .network import LABEL_SIZE
from .symbols import arrow_leader, fixture, keyed_note, notes_block, view_title

if TYPE_CHECKING:
    from .context import SheetContext, ViewContext

SHEET_NUMBER = "P1.1"
TITLE_LINES = ["PLUMBING PARTIAL", "PLANS AND RISERS"]
PLAN_SCALE = "1/2\" = 1'-0\""
PPF = 36.0
PLAN_ORIGIN = (120.0, 160.0)
ISO_K = 21.0

NOTES = [
    "REFER TO SHEET P1.0B FOR CONTINUATION OF PIPING OUTSIDE THE ENLARGED AREA.",
    "REFER TO THE PLUMBING FIXTURE CONNECTION SCHEDULE ON SHEET P2.0 FOR BRANCH SIZES NOT SHOWN.",
    "RISER DIAGRAMS ARE SCHEMATIC. FIELD COORDINATE ACTUAL ROUTING.",
]
KEYED = [
    "4\" SANITARY CONTINUES TO BUILDING SEWER, SEE SHEET P1.0B.",
    "1 1/2\" CW FROM BACKFLOW PREVENTER, SEE SHEET P1.0B.",
    "3\" VENT UP THROUGH ROOF (VTR).",
]


def build(sc: "SheetContext") -> None:
    area = frame(sc, SHEET_NUMBER, TITLE_LINES)
    plan = _enlarged_plan(sc)
    ext = plan.view.extent
    assert ext is not None
    view_title(sc, PLAN_ORIGIN[0], ext[3] + 34.0, "1", "ENLARGED RESTROOM PLAN", PLAN_SCALE, north=True)
    nts = sc.opts.riser_style == "nts"
    notes_block(sc, PLAN_ORIGIN[0], ext[3] + 84.0, 520.0, "PLUMBING GENERAL NOTES:",
                NOTES + [iso_nts.GENERAL_NOTE] if nts else NOTES)
    keyed = KEYED + [iso_nts.DOWN_WALL_NOTE] if nts else KEYED
    notes_block(sc, PLAN_ORIGIN[0] + 560.0, ext[3] + 84.0, 440.0, "PLUMBING PLAN NOTES:", keyed, hexagons=True)
    right = (ext[2] + 90.0, area[1] + 10.0, area[2] - 10.0, area[3] - 90.0)
    mid = (right[1] + right[3]) / 2.0
    pieces = iso_nts._Pieces()
    if nts:
        wv = iso_nts.waste_vent(sc, (right[0], right[1] + 20.0, right[2], mid - 70.0), _iso_view, pieces)
    else:
        wv = _waste_vent_riser(sc, (right[0], right[1] + 20.0, right[2], mid - 70.0))
    wext = wv.view.extent
    assert wext is not None
    view_title(sc, wext[0], wext[3] + 34.0, "2", "WASTE & VENT RISER DIAGRAM", "NONE")
    if nts:
        wr = iso_nts.water(sc, (right[0], mid + 10.0, right[2], right[3] - 40.0), _iso_view, pieces)
        sc.truth.extra["single_storey"] = iso_nts.truth(pieces, relief=True)
    else:
        wr = _water_riser(sc, (right[0], mid + 10.0, right[2], right[3] - 40.0))
    rext = wr.view.extent
    assert rext is not None
    view_title(sc, rext[0], rext[3] + 34.0, "3", "WATER RISER DIAGRAM", "NONE")


# ===================================================================== enlarged plan
def _enlarged_plan(sc: "SheetContext") -> "ViewContext":
    vc = sc.view("ENLARGED RESTROOM PLAN", "plan", PLAN_ORIGIN, number="1", scale_text=PLAN_SCALE,
                 pts_per_ft=PPF)
    building_b.restroom_walls(vc)
    arch.grid(vc, [("2", 15.0)], [("D", 20.0)], (0.0, 30.0), (0.0, 22.0), over=2.2)
    for at, name, num in (((5.5, 4.0), "MEN", "112"), ((23.0, 3.6), "WOMEN", "113"),
                          ((27.2, 16.4), "JAN", "114"), ((5.0, 18.6), "CORRIDOR", "115")):
        arch.room_tag(vc, at, name, num)
    net = vc.net
    wc1 = fixture(vc, "WC", (12.6, 2.5), "W", prefer="W")
    wc2 = fixture(vc, "WC", (12.6, 6.0), "W", prefer="W")
    ur = fixture(vc, "UR", (12.6, 9.3), "W", prefer="W")
    lv1 = fixture(vc, "LV", (12.6, 11.4), "W", prefer="W")
    lv2 = fixture(vc, "LV", (12.6, 13.6), "W", prefer="W")
    wc3 = fixture(vc, "WC", (15.4, 2.5), "E", prefer="E")
    wc4 = fixture(vc, "WC", (15.4, 6.5), "E", prefer="E")
    lv3 = fixture(vc, "LV", (15.4, 10.0), "E", prefer="E")
    lv4 = fixture(vc, "LV", (15.4, 12.4), "E", prefer="E")
    fdm = fixture(vc, "FD", (7.0, 8.0), prefer="S")
    fdw = fixture(vc, "FD", (21.5, 8.6), prefer="S")
    ewc = fixture(vc, "EWC", (10.0, 15.2), "S", prefer="W")
    wh = fixture(vc, "WH", (24.0, 17.6), prefer="E")
    wco = fixture(vc, "WCO", (14.0, 1.2), "S", prefer="NE")

    # sanitary stack in the chase + branches from both sides
    net.add("SAN", 4, [wco["waste"], SAN_EXIT_LOCAL], name="san_stack",
            labels=[Label(pref=0.94), Label(pref=0.73)])
    for f, size, nm, lab in ((wc1, 3, "san_wc1", True), (wc3, 3, "san_wc3", True), (wc2, 3, "san_wc2", True),
                             (wc4, 3, "san_wc4", True), (ur, 2, "san_ur", True), (lv1, 2, "san_lv1", False),
                             (lv2, 2, "san_lv2", False), (lv3, 2, "san_lv3", True), (lv4, 2, "san_lv4", False)):
        net.add("SAN", size, [f["waste"], (14.0, f["waste"][1])], token="W", name=nm,
                labels=Label(pref=0.4) if lab else False)
    net.add("SAN", 3, [fdm["waste"], (14.0, 8.0)], token="W", name="san_fdm", labels=Label(pref=0.3))
    net.add("SAN", 3, [fdw["waste"], (14.0, 8.6)], token="W", name="san_fdw", labels=Label(pref=0.5))
    net.add("SAN", 2, [ewc["waste"], (10.0, 17.5), (14.0, 17.5)], token="W", name="san_ewc",
            labels=Label(pref=0.6, seg=1))

    # vent stack (dashed) with VTR
    net.add("VENT", 3, [(14.6, 14.2), (14.6, 1.6)], riser_end=True, name="vent_stack",
            labels=Label(pref=0.45, text=None))
    net.add("VENT", 2, [(11.2, 4.3), (14.6, 4.3)], name="vent_men", labels=Label(pref=0.35))
    net.add("VENT", 2, [(17.0, 4.6), (14.6, 4.6)], name="vent_women", labels=Label(pref=0.5))
    net.add("VENT", 2, [(17.0, 11.2), (14.6, 11.2)], name="vent_women_lv", labels=Label(mode="above"))

    # domestic cold water
    net.add("CW", 1.5, [CW_ENTRY_LOCAL, (16.0, 19.4)], name="cw_a", labels=Label(mode="above", pref=0.55))
    net.add("CW", 1.25, [(16.0, 19.4), (13.2, 19.4), (13.2, 7.6)], name="cw_b", labels=Label(pref=0.62, seg=1))
    net.add("CW", 1.0, [(13.2, 7.6), (13.2, 1.95), wc1["cw"]], name="cw_c", labels=Label(pref=0.42, seg=0))
    net.add("CW", 1.0, [(13.2, wc3["cw"][1]), wc3["cw"]], name="cw_wc3", labels=False)
    net.add("CW", 1.0, [(13.2, wc2["cw"][1]), wc2["cw"]], name="cw_wc2", labels=False)
    net.add("CW", 1.0, [(13.2, wc4["cw"][1]), wc4["cw"]], name="cw_wc4", labels=Label(mode="below"))
    net.add("CW", 0.75, [(13.2, 8.9), (12.5, 8.9)], name="cw_ur", labels=False)
    for f, nm in ((lv1, "cw_lv1"), (lv2, "cw_lv2"), (lv3, "cw_lv3"), (lv4, "cw_lv4")):
        net.add("CW", 0.5, [(13.2, f["cw"][1]), f["cw"]], name=nm, labels=False)
    net.add("CW", 0.5, [(13.2, 16.4), (10.4, 16.4), ewc["cw"]], name="cw_ewc", labels=Label(mode="above", seg=0))
    net.add("CW", 0.75, [(wh["cw"][0], 19.4), wh["cw"]], name="cw_wh", labels=False)

    # domestic hot water from the water heater
    net.add("HW", 0.75, [wh["hw"], (wh["hw"][0], 20.6), (13.55, 20.6), (13.55, 14.4)], name="hw_a",
            labels=Label(mode="below", pref=0.55, seg=1))
    net.add("HW", 0.5, [(13.55, 14.4), (13.55, 9.6), lv3["hw"]], name="hw_b", labels=False)
    for f, nm in ((lv1, "hw_lv1"), (lv2, "hw_lv2"), (lv4, "hw_lv4")):
        net.add("HW", 0.5, [(13.55, f["hw"][1]), f["hw"]], name=nm, labels=False)

    if vc.opts.curved_tubing:
        _trap_primers(vc, fdm, fdw)

    def annotate() -> None:
        P = vc.P
        keyed_note(vc, "1", P(SAN_EXIT_LOCAL), prefer=(-30.0, 10.0))
        keyed_note(vc, "2", P(CW_ENTRY_LOCAL), prefer=(20.0, 26.0))
        keyed_note(vc, "3", P((14.6, 1.6)), prefer=(26.0, -18.0))
        if vc.opts.riser_style == "nts":  # the water heater's relief pipe goes down the wall
            keyed_note(vc, "4", P((wh["hw"][0] + 1.0, wh["hw"][1])), prefer=(26.0, 20.0))

    vc.after_layout(annotate)
    vc.finish()
    return vc


def _arc(a: Pt, b: Pt, bulge: float, step: float) -> list[Pt]:
    """Points of a circular arc from ``a`` to ``b`` whose middle stands ``bulge`` (a share of
    the chord; positive: to the left walking a -> b on the sheet, y down) off the chord, about
    ``step`` apart."""
    cx, cy = b[0] - a[0], b[1] - a[1]
    c = math.hypot(cx, cy)
    s = abs(bulge) * c
    r = (c * c / 4.0 + s * s) / (2.0 * s)
    ux, uy = cx / c, cy / c
    nx, ny = (uy, -ux) if bulge > 0 else (-uy, ux)  # left of a -> b with y pointing down (or right)
    mx, my = (a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0
    ox, oy = mx - nx * (r - s), my - ny * (r - s)  # centre
    a0 = math.atan2(a[1] - oy, a[0] - ox)
    a1 = math.atan2(b[1] - oy, b[0] - ox)
    am = math.atan2(my + ny * s - oy, mx + nx * s - ox)
    sweep = (a1 - a0) % (2 * math.pi)
    if (am - a0) % (2 * math.pi) > sweep:  # the middle lies on the other way round
        sweep -= 2 * math.pi
    n = max(2, int(math.ceil(abs(sweep) * r / step)))
    return [(ox + r * math.cos(a0 + sweep * k / n), oy + r * math.sin(a0 + sweep * k / n)) for k in range(n + 1)]


#: trap-primer tubing: arc samples about this far apart on the sheet (pt)
TUBING_STEP_PT = 6.5


def _trap_primers(vc: "ViewContext", fdm, fdw) -> None:
    """``RenderOptions.curved_tubing``: a trap primer on each side of the chase. A 1/2" CW
    branch leaves the main and turns down at the primer (an elbow down); 1/2" tubing in the
    trap-primer linetype curves from the primer to a floor drain's rim, labelled '1/2"T' by
    a leader (T: trap primer, cold water). Tubing has no fittings along it; it starts at the
    primer, under the elbow-down symbol (touching it), not at the pipe's elbow."""
    net = vc.net
    c_style = vc.opts.elbow_down_style == "c_center"
    start_pt = 0.6 if c_style else 3.4  # the C's middle, or the riser circle's edge (network.RISER_R)
    k = PPF
    for y, tp_x, fd, rim_deg, bulge in ((7.2, 10.0, fdm, -60.0, -0.22), (7.8, 16.5, fdw, -120.0, 0.22)):
        net.add("CW", 0.5, [(13.2, y), (tp_x, y)], riser_end=True, name=f"cw_tp_{len(net.runs)}",
                labels=Label(pref=0.5))
        fx, fy = fd["waste"]
        rim = (fx + 0.42 * math.cos(math.radians(rim_deg)), fy + 0.42 * math.sin(math.radians(rim_deg)))
        toward = (rim[0] - tp_x, rim[1] - y)
        L = math.hypot(*toward)
        a = (tp_x + toward[0] / L * start_pt / k, y + toward[1] / L * start_pt / k)
        pts = _arc((a[0] * k, a[1] * k), (rim[0] * k, rim[1] * k), bulge, TUBING_STEP_PT)
        net.add("CW", 0.5, [(px / k, py / k) for px, py in pts], token="T", tubing=True,
                name=f"tp_tubing_{len(net.runs)}", labels=Label(mode="leader", pref=0.55))


# ===================================================================== isometric helpers
def _iso_origin(points: Sequence[Sequence[float]], k: float, target: BBox) -> Pt:
    """Origin that centres the projected points inside ``target`` (sheet bbox)."""
    probe = View(index=-1, title="", kind="riser", origin=(0.0, 0.0), iso_unit=k)
    b = bbox_of([probe.P(p) for p in points])
    cx = (target[0] + target[2]) / 2.0 - (b[0] + b[2]) / 2.0
    cy = (target[1] + target[3]) / 2.0 - (b[1] + b[3]) / 2.0
    return (cx, cy)


def _iso_view(sc: "SheetContext", title: str, number: str, pts: Sequence[Sequence[float]],
              target: BBox) -> "ViewContext":
    origin = _iso_origin(pts, ISO_K, target)
    return sc.view(title, "riser", origin, number=number, scale_text="NONE", pts_per_ft=None, iso_unit=ISO_K)


# ===================================================================== waste & vent riser
def _waste_vent_riser(sc: "SheetContext", target: BBox) -> "ViewContext":
    arms = [  # (tag, fixture type, size, x, side y, top z)
        ("WC", "water_closet", 3, 3.0, -3.0, 1.2),
        ("WC", "water_closet", 3, 3.0, 3.0, 1.2),
        ("WC", "water_closet", 3, 7.0, -3.0, 1.2),
        ("UR", "urinal", 2, 11.0, -3.0, 1.6),
        ("LV", "lavatory", 2, 15.0, -3.0, 1.8),
    ]
    extent_pts = [(0, 0, 0), (26, 0, 0), (3, -3, 1.2), (3, 3, 1.2), (20, 0, 13.5), (3, -1.5, 9), (18, 3, 0)]
    vc = _iso_view(sc, "WASTE & VENT RISER DIAGRAM", "2", extent_pts, target)
    net = vc.net
    net.add("SAN", 4, [(0, 0, 0), (21, 0, 0)], name="r_drain", labels=[Label(pref=0.55), Label(pref=0.88)])
    net.add("SAN", 4, [(21, 0, 0), (26, 0, 0)], existing=True, name="r_drain_exist", labels=Label(pref=0.5))
    vc.tag_fixture("cleanout", "WCO", vc.P((0, 0, 0)), prefer="W")
    for i, (tag, ftype, size, x, y, z) in enumerate(arms):
        net.add("SAN", size, [(x, y, z), (x, y, 0), (x, 0, 0)], token="W", name=f"r_arm{i}",
                labels=Label(pref=0.75, seg=1) if i in (1, 3, 4) else False)
        vc.tag_fixture(ftype, tag, vc.P((x, y, z)), prefer="N" if y < 0 else "S")
    net.add("SAN", 3, [(18, 3, 0), (18, 0, 0)], token="W", name="r_fd", labels=Label(pref=0.5))
    vc.tag_fixture("floor_drain", "FD", vc.P((18, 3, 0)), prefer="S")
    net.add("VENT", 3, [(20, 0, 0), (20, 0, 13.5)], name="r_vent_stack", token="VTR",
            labels=Label(pref=0.82))
    net.add("VENT", 2, [(3, -1.5, 9), (20, -1.5, 9), (20, 0, 9)], name="r_vent_hdr",
            labels=Label(pref=0.5, seg=0))
    for i, x in enumerate((3.0, 7.0, 11.0, 15.0)):
        net.add("VENT", 2, [(x, -1.5, 0), (x, -1.5, 9)], name=f"r_vent{i}", labels=Label(pref=0.55) if i in (0, 2)
                else False)
    vc.finish()
    return vc


# ===================================================================== water riser
def _water_riser(sc: "SheetContext", target: BBox) -> "ViewContext":
    extent_pts = [(26, 0, 9), (2, 0, 3), (2, 0, 9), (23.5, -1.2, 9.6), (22.75, -0.6, 0.0), (15, 0, 2.5)]
    vc = _iso_view(sc, "WATER RISER DIAGRAM", "3", extent_pts, target)
    net = vc.net
    _iso_tank(vc, (22.75, -0.6), 5.5, (vc.P((22, 0, 5.5)), vc.P((23.5, -1.2, 5.5))))
    net.add("CW", 1.25, [(26, 0, 9), (12, 0, 9)], name="r_cw_a", labels=Label(pref=0.55))
    net.add("CW", 1.0, [(12, 0, 9), (2, 0, 9), (2, 0, 3)], name="r_cw_b", labels=Label(pref=0.5, seg=0))
    drops = [("WC", "water_closet", 1.0, 5.5, 3.0), ("UR", "urinal", 0.75, 9.0, 4.0),
             ("LV", "lavatory", 0.5, 15.0, 2.5), ("LV", "lavatory", 0.5, 18.0, 2.5)]
    vc.tag_fixture("water_closet", "WC", vc.P((2, 0, 3)), prefer="S")
    for i, (tag, ftype, size, x, z) in enumerate(drops):
        net.add("CW", size, [(x, 0, 9), (x, 0, z)], name=f"r_cw_drop{i}",
                labels=Label(pref=0.5) if i in (1, 3) else False)
        vc.tag_fixture(ftype, tag, vc.P((x, 0, z)), prefer="S")
    net.add("CW", 0.75, [(22, 0, 9), (22, 0, 5.5)], name="r_cw_wh", labels=False)
    net.add("HW", 0.75, [(23.5, -1.2, 5.5), (23.5, -1.2, 9.6), (18, -1.2, 9.6)], name="r_hw_a",
            labels=Label(pref=0.7, seg=1))
    net.add("HW", 0.5, [(18, -1.2, 9.6), (15, -1.2, 9.6), (15, -1.2, 2.5)], name="r_hw_b",
            labels=Label(pref=0.6, seg=1))
    net.add("HW", 0.5, [(18, -1.2, 9.6), (18, -1.2, 2.5)], name="r_hw_lv2", labels=False)

    def combined_label() -> None:
        # '3/4"CW/HW' with two leaders: one label for two parallel pipes (client convention)
        a = vc.P((22, 0, 7.0))
        b = vc.P((23.5, -1.2, 7.0))
        _multi_label(vc, '3/4"CW/HW', [a, b], ["CW", "HW"], 0.75)

    vc.after_layout(combined_label)
    vc.finish()
    return vc


def _iso_tank(vc: "ViewContext", c: tuple[float, float], h: float, ports: tuple[Pt, Pt]) -> None:
    """Water heater as an upright cylinder whose top ellipse spans both pipe ports."""
    top = vc.P((c[0], c[1], h))
    bot = vc.P((c[0], c[1], 0.3))
    w = abs(ports[1][0] - ports[0][0]) + 10.0
    eh = w * 0.42
    vc.oval((top[0] - w / 2, top[1] - eh / 2, top[0] + w / 2, top[1] + eh / 2), "fixture")
    vc.poly([(top[0] - w / 2, top[1]), (bot[0] - w / 2, bot[1])], "fixture")
    vc.poly([(top[0] + w / 2, top[1]), (bot[0] + w / 2, bot[1])], "fixture")
    half = [(bot[0] + w / 2 * math.cos(math.radians(a)), bot[1] + eh / 2 * math.sin(math.radians(a)))
            for a in range(0, 181, 10)]
    vc.poly(half, "fixture")
    bb = (top[0] - w / 2, top[1] - eh / 2, bot[0] + w / 2, bot[1] + eh / 2)
    from .model import FixtureRec
    rec = FixtureRec(type="water_heater", tag="WH", bbox=bb, view_index=vc.view.index)
    vc.add_fixture(rec, "WH", prefer="E")


def _multi_label(vc: "ViewContext", text: str, targets: list[Pt], systems: list[str], size_in: float) -> None:
    w = text_width(text, LABEL_SIZE)
    mx = sum(p[0] for p in targets) / len(targets)
    my = sum(p[1] for p in targets) / len(targets)
    best = None
    for dx, dy in ((60, 10), (60, -14), (-60, 14), (-60, -10), (50, 30), (-50, -30), (40, 40), (70, 0)):
        c = (mx + dx, my + dy)
        tb = (c[0] - w / 2 - 1, c[1] - 4.5, c[0] + w / 2 + 1, c[1] + 4.5)
        score = vc.obs.score(box(*inflate(tb, 1.0)))
        for p in targets:
            hard, _ = vc.obs.hits(LineString([(c[0] - w / 2 if dx > 0 else c[0] + w / 2, c[1]), p]))
            score -= 0.8 * max(0, hard - 2)
        if best is None or score > best[0]:
            best = (score, c)
    assert best is not None
    c = best[1]
    _, corners, _ = text_geometry(c, text, LABEL_SIZE, anchor="c", valign="mid")
    bb = bbox_of(corners)
    vc.cv.text(c, text, LABEL_SIZE, anchor="c", valign="mid", role="label", real=True)
    end = (c[0] - w / 2 - 2.0, c[1]) if c[0] > targets[0][0] else (c[0] + w / 2 + 2.0, c[1])
    for p in targets:
        arrow_leader(vc, end, p)
    vc.obs.add_box(bb, HARD)
    vc.track(bb)
    vc.sheet.truth.free_labels.append({
        "text": text, "bbox": bb, "angle": 0.0, "mode": "leader", "system": systems[0], "systems": systems,
        "size_in": size_in, "existing": False, "pipe_id": None, "view_index": vc.view.index, "extra": None,
        "extra_bbox": None,
    })
