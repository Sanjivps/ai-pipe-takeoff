"""P1.0A — PLUMBING PLAN (building A, 1/4" = 1'-0").

Restroom core with sanitary/waste, vent, domestic cold/hot water and hot water
return, existing gas to the water heater and condensate from a rooftop unit. The
network deliberately exercises every fitting rule: 90/45 elbows, tees, a wye, a
cross, reducers (also on vents and at a new/existing transition), crossings with and
without breaks, inline labels in pipe gaps, risers and dead ends at fixtures.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable, Optional

from . import building_a
from .frame import frame
from .geom import BBox
from .model import Label
from .symbols import fixture, keyed_note, notes_block, revision_cloud, view_title

if TYPE_CHECKING:
    from .context import SheetContext, ViewContext

SHEET_NUMBER = "P1.0A"
TITLE = "PLUMBING PLAN"
SCALE_TEXT = "1/4\" = 1'-0\""
PPF = 18.0  # 1/4" = 1'-0" -> 0.25 in * 72 pt
ORIGIN = (150.0, 190.0)

GENERAL_NOTES = [
    "DRAWINGS ARE DIAGRAMMATIC AND INDICATE THE GENERAL ARRANGEMENT OF SYSTEMS. VISIT THE SITE AND "
    "VERIFY EXISTING CONDITIONS PRIOR TO SUBMITTING A BID.",
    "INSTALL ALL PLUMBING SYSTEMS IN ACCORDANCE WITH THE AUTHORITIES HAVING JURISDICTION AND THE "
    "CURRENT EDITION OF THE APPLICABLE PLUMBING CODE.",
    "COORDINATE ALL PIPING WITH STRUCTURE, DUCTWORK, LIGHTING AND OTHER TRADES. OFFSET PIPING AS "
    "REQUIRED TO AVOID CONFLICTS.",
    "DO NOT SCALE DRAWINGS FOR EXACT LOCATION OF FIXTURES. REFER TO ARCHITECTURAL PLANS.",
    "ALL PIPING SHALL BE CONCEALED IN WALLS OR ABOVE CEILINGS UNLESS NOTED OTHERWISE.",
    "PROVIDE CLEANOUTS AT THE BASE OF ALL STACKS, AT CHANGES OF DIRECTION GREATER THAN 45 DEGREES "
    "AND AT 100'-0\" MAXIMUM SPACING.",
    "SLOPE SANITARY PIPING 3\" AND SMALLER AT 1/4\" PER FOOT AND 4\" AND LARGER AT 1/8\" PER FOOT.",
    "VALVES SHALL BE LINE SIZE UNLESS NOTED OTHERWISE.",
    "(E) INDICATES EXISTING TO REMAIN. FIELD VERIFY SIZE AND LOCATION OF ALL EXISTING PIPING.",
    "WATER HAMMER ARRESTERS SHALL BE PROVIDED AT ALL QUICK-CLOSING VALVES.",
]
KEYED_NOTES = [
    "CONNECT NEW 4\" SANITARY TO EXISTING 4\" BUILDING SEWER. FIELD VERIFY EXACT LOCATION, SIZE AND INVERT.",
    "3\" VENT UP THROUGH ROOF (VTR). TERMINATE 12\" ABOVE ROOF AND 10'-0\" FROM OUTDOOR AIR INTAKES.",
    "CONNECT NEW 1 1/4\" CW TO EXISTING 1 1/4\" CW MAIN ABOVE CEILING.",
    "3/4\" CONDENSATE FROM RTU-1 ABOVE. ROUTE DOWN IN WALL AND TERMINATE AT JANITOR SINK WITH AIR GAP.",
    "EXISTING GAS METER AND SERVICE TO REMAIN. VERIFY CAPACITY FOR NEW WATER HEATER LOAD.",
    "WATER HEATER WH-1 ON STAND. SEE SCHEDULE AND DETAIL ON SHEET P2.0.",
]


def build(sc: "SheetContext", *, sheet_number: str = SHEET_NUMBER, plan_clip: Optional[BBox] = None,
          before_finish: Optional[Callable[["ViewContext"], None]] = None,
          after_plan: Optional[Callable[["SheetContext"], None]] = None) -> None:
    """The sheet. ``plan_clip``: crop the plan's drawing to this sheet-space box (a plan
    split across sheets); ``before_finish``: adjusts the plan's network before it is laid
    out; ``after_plan``: draws more on the sheet once the plan is done."""
    area = frame(sc, sheet_number, [TITLE])
    if plan_clip is not None:
        sc.cv.clip_begin(plan_clip)
    vc = sc.view("PLUMBING PLAN", "plan", ORIGIN, number="1", scale_text=SCALE_TEXT, pts_per_ft=PPF)
    building_a.background(vc)
    opts = vc.opts
    if opts.grid_beside_pipe:  # a grid line right beside the labelled existing gas main
        from .nonpipe import grid_beside

        grid_beside(vc, 12.0 + 2.4 / PPF, (0.0, building_a.WIDTH), "B.5")
    if opts.panel_outlines_in_pipe_pen:
        from .nonpipe import panels

        panels(vc, 61.79, [(7.0, 10.5), (13.5, 16.5)])
    net = vc.net

    # ---------------------------------------------------------------- fixtures
    wc1 = fixture(vc, "WC", (2.8, 0.67), "S", prefer="SW")
    wc2 = fixture(vc, "WC", (6.6, 0.67), "S", prefer="SW")
    ur = fixture(vc, "UR", (10.6, 0.67), "S", prefer="S")
    wc3 = fixture(vc, "WC", (17.6, 0.67), "S", prefer="SW")
    wc4 = fixture(vc, "WC", (21.4, 0.67), "S", prefer="SW")
    wc5 = fixture(vc, "WC", (25.2, 0.67), "S", prefer="SW")
    lv1 = fixture(vc, "LV", (3.5, 17.79), "N", prefer="N")
    lv2 = fixture(vc, "LV", (6.5, 17.79), "N", prefer="N")
    lv3 = fixture(vc, "LV", (17.0, 17.79), "N", prefer="N")
    lv4 = fixture(vc, "LV", (19.6, 17.79), "N", prefer="N")
    fd1 = fixture(vc, "FD", (12.4, 14.6), prefer="W")
    fd2 = fixture(vc, "FD", (21.4, 14.6), prefer="E")
    fd3 = fixture(vc, "FD", (31.8, 9.5), prefer="SW")
    wco = fixture(vc, "WCO", (1.1, 4.8), "E", prefer="S")
    js = fixture(vc, "JS", (30.0, 0.67), "S", prefer="E")
    sink = fixture(vc, "SINK", (41.0, 0.67), "S", prefer="E")
    ewc = fixture(vc, "EWC", (40.0, 24.29), "N", prefer="E")
    wh = fixture(vc, "WH", (34.6, 15.8), prefer="NE")
    fixture(vc, "ET", (35.6, 13.2), "N", prefer="E")
    # rooftop unit above (equipment outline, hidden line) - not a plumbing fixture
    _rtu_above(vc)
    if opts.looped_header:
        from .nonpipe import looped_header

        looped_header(vc, 66.0, 4.0, 78.0, 10.0)

    # ---------------------------------------------------------------- sanitary / waste
    net.add("SAN", 3, [wco["waste"], (8.6, 4.8)], token="W", name="san_main_w",
            labels=Label(pref=0.55))
    net.add("SAN", 4, [(8.6, 4.8), (31.2, 4.8), (33.0, 6.6), (33.0, 22.2), (46.0, 22.2), (46.0, 50.0)],
            name="san_main", labels=[Label(pref=0.12), Label(pref=0.62, seg=2), Label(pref=0.9, seg=4)])
    net.add("SAN", 4, [(46.0, 50.0), (46.0, 57.0)], existing=True, name="san_exist",
            labels=Label(mode="above", pref=0.5))
    for i, f in enumerate((wc1, wc2, wc3, wc4, wc5)):
        net.add("SAN", 3, [f["waste"], (f["waste"][0], 4.8)], token="W", name=f"san_wc{i + 1}",
                labels=(i in (0, 3)))
    net.add("SAN", 2, [ur["waste"], (ur["waste"][0], 4.8)], token="W", name="san_ur", labels=True)
    net.add("SAN", 3, [js["waste"], (js["waste"][0], 4.8)], token="W", name="san_js", labels=Label(mode="leader"))
    net.add("SAN", 3, [fd1["waste"], (12.4, 4.8)], token="W", name="san_mens", labels=Label(pref=0.3))
    net.add("SAN", 2, [lv1["waste"], (3.5, 13.2), (12.4, 13.2)], token="W", name="san_lv1",
            labels=Label(pref=0.6))
    net.add("SAN", 2, [lv2["waste"], (6.5, 13.2)], token="W", name="san_lv2", labels=False)
    net.add("SAN", 3, [fd2["waste"], (21.4, 4.8)], token="W", name="san_womens", labels=Label(pref=0.3))
    net.add("SAN", 2, [lv3["waste"], (17.0, 13.2), (21.4, 13.2)], token="W", name="san_lv3",
            labels=Label(pref=0.6))
    net.add("SAN", 2, [lv4["waste"], (19.6, 13.2)], token="W", name="san_lv4", labels=False)
    net.add("SAN", 2, [fd3["waste"], (33.0, 9.5)], token="W", name="san_fd3", labels=Label(mode="leader"))
    net.add("SAN", 2, [sink["waste"], (41.0, 19.6), (43.6, 22.2)], token="W", name="san_sink",
            labels=Label(pref=0.35))
    net.add("SAN", 2, [ewc["waste"], (40.0, 22.2)], token="W", name="san_ewc", labels=Label(mode="leader"))

    # ---------------------------------------------------------------- vent (dashed)
    net.add("VENT", 2, [(3.7, 2.2), (3.7, 7.6), (8.6, 7.6)], name="vent_a", labels=Label(pref=0.35, seg=0))
    net.add("VENT", 3, [(8.6, 7.6), (26.9, 7.6)], riser_end=True, name="vent_main",
            labels=[Label(pref=0.15), Label(pref=0.85)])
    for x, nm in ((7.5, "vent_wc2"), (11.6, "vent_ur"), (18.5, "vent_wc3"), (22.3, "vent_wc4"), (26.1, "vent_wc5")):
        net.add("VENT", 2, [(x, 2.2 if nm != "vent_ur" else 1.6), (x, 7.6)], name=nm,
                labels=(nm in ("vent_wc3", "vent_ur")))
    net.add("VENT", 2, [(5.0, 16.6), (5.0, 7.6)], name="vent_lv_m", labels=Label(pref=0.7))
    net.add("VENT", 2, [(20.5, 16.6), (20.5, 7.6)], name="vent_lv_w", labels=Label(pref=0.7))
    net.add("VENT", 2, [(41.8, 2.0), (41.8, 5.2)], riser_end=True, name="vent_sink", labels=Label(mode="leader"))

    # ---------------------------------------------------------------- domestic cold water
    net.add("CW", 1.25, [(49.0, 19.0), (38.0, 19.0)], existing=True, riser_start=True, name="cw_exist",
            labels=Label(mode="above", pref=0.6))
    net.add("CW", 1.25, [(38.0, 19.0), (15.4, 19.0)], name="cw_main1",
            labels=[Label(mode="above", pref=0.25), Label(mode="above", pref=0.75)])
    net.add("CW", 1.0, [(15.4, 19.0), (8.0, 19.0)], name="cw_main2", labels=Label(mode="above"))
    net.add("CW", 0.75, [(8.0, 19.0), (3.9, 19.0), lv1["cw"]], name="cw_main3", labels=Label(mode="above", seg=0))
    net.add("CW", 1.0, [(13.6, 19.0), (13.6, 3.6), (2.25, 3.6), wc1["cw"]], name="cw_mens",
            labels=[Label(pref=0.2), Label(pref=0.62, seg=1)])
    net.add("CW", 1.0, [wc2["cw"], (6.05, 3.6)], name="cw_wc2", labels=False)
    net.add("CW", 0.75, [(10.15, 0.9), (10.15, 3.6)], name="cw_ur", labels=False)
    net.add("CW", 1.0, [(27.6, 19.0), (27.6, 3.6), (17.05, 3.6), wc3["cw"]], name="cw_womens",
            labels=[Label(pref=0.12), Label(pref=0.6, seg=1)])
    net.add("CW", 1.0, [wc4["cw"], (20.85, 3.6)], name="cw_wc4", labels=False)
    net.add("CW", 1.0, [wc5["cw"], (24.65, 3.6)], name="cw_wc5", labels=False)
    net.add("CW", 0.5, [(27.6, 14.6), (21.82, 14.6)], token="T", name="cw_trap_primer", labels=Label(pref=0.5))
    for f, nm in ((lv2, "cw_lv2"), (lv3, "cw_lv3"), (lv4, "cw_lv4")):
        net.add("CW", 0.5, [(f["cw"][0], 19.0), f["cw"]], name=nm, labels=False)
    net.add("CW", 0.75, [(wh["cw"][0], 19.0), wh["cw"]], name="cw_wh", labels=False)
    net.add("CW", 0.5, [(39.6, 19.0), ewc["cw"]], name="cw_ewc", labels=Label(mode="leader", pref=0.2))

    # ---------------------------------------------------------------- domestic hot water / return
    net.add("HW", 0.75, [wh["hw"], (wh["hw"][0], 19.9), (15.0, 19.9)], name="hw_main",
            labels=[Label(mode="below", pref=0.45, seg=1)])
    net.add("HW", 0.5, [(15.0, 19.9), (3.1, 19.9), lv1["hw"]], name="hw_main2", labels=Label(mode="below", seg=0))
    for f, nm in ((lv2, "hw_lv2"), (lv3, "hw_lv3"), (lv4, "hw_lv4")):
        net.add("HW", 0.5, [(f["hw"][0], 19.9), f["hw"]], name=nm, labels=False)
    wh_hwr = (35.5, 16.516)
    net.add("HWR", 0.5, [(4.6, 19.9), (4.6, 20.8), (35.5, 20.8), wh_hwr], name="hwr",
            labels=[Label(mode="below", pref=0.3, seg=1), Label(mode="below", pref=0.75, seg=1)])

    # ---------------------------------------------------------------- gas, condensate
    net.add("GAS", 1.0, [(93.0, 12.0), (37.5, 12.0)], existing=True, riser_start=True, name="gas_exist",
            labels=[Label(mode="break", pref=0.62, extra="(84.5 CFH)"), Label(mode="break", pref=0.15)])
    net.add("GAS", 0.75, [(37.5, 12.0), (34.6, 12.0), wh["gas"]],
            name="gas_wh", labels=Label(mode="leader", seg=0))
    net.add("CD", 0.75, [(68.0, 28.0), (30.6, 28.0), (30.6, 2.87)], riser_start=True, name="cd_rtu1",
            labels=[Label(pref=0.3), Label(pref=0.78, seg=1)])

    # ---------------------------------------------------------------- annotation
    P = vc.P
    cloud = [P((32.3, 10.6)), P((39.2, 10.6)), P((39.2, 13.4)), P((36.75, 13.4)), P((36.75, 17.4)),
             P((32.3, 17.4))]
    revision_cloud(vc, cloud, (cloud[1][0] + 10.0, cloud[1][1] - 10.0), "1")

    def annotate() -> None:
        keyed_note(vc, "1", P((46.0, 50.0)), prefer=(30.0, 18.0))
        keyed_note(vc, "2", P((26.9, 7.6)), prefer=(22.0, -20.0))
        keyed_note(vc, "3", P((38.0, 19.0)), prefer=(18.0, -26.0))
        keyed_note(vc, "4", P((68.0, 28.0)), prefer=(26.0, -20.0))
        keyed_note(vc, "5", P((93.0, 12.0)), prefer=(16.0, -26.0))
        keyed_note(vc, "6", P((34.6, 17.0)), prefer=(-34.0, 30.0))

    vc.after_layout(annotate)
    if before_finish is not None:
        before_finish(vc)
    vc.finish()
    if plan_clip is not None:
        sc.cv.clip_end()
    if after_plan is not None:
        after_plan(sc)

    # ---------------------------------------------------------------- title + notes
    ext = vc.view.extent
    assert ext is not None
    view_title(sc, ORIGIN[0], ext[3] + 34.0, "1", "PLUMBING PLAN", SCALE_TEXT, north=True)
    x_notes = ORIGIN[0] + 96.0 * PPF + 46.0
    width = area[2] - x_notes
    y = notes_block(sc, x_notes, area[1] + 40.0, width, "PLUMBING GENERAL NOTES:", GENERAL_NOTES)
    notes_block(sc, x_notes, y + 18.0, width, "PLUMBING PLAN NOTES:", KEYED_NOTES, hexagons=True)


def _rtu_above(vc) -> None:
    """RTU-1 on the roof above, shown hidden (dashed) - equipment, not piping."""
    from .styles import HIDDEN_DASH, Pen
    P = vc.P
    if vc.opts.equipment_outlines_in_pipe_pen:
        from .nonpipe import rtu_in_pipe_pen

        pts = rtu_in_pipe_pen(vc, (64.0, 25.5, 72.5, 31.0))
    else:
        eq = vc.pen("equip")
        pen = Pen(eq.width, eq.color, HIDDEN_DASH, eq.layer)
        pts = [P((64.0, 25.5)), P((72.5, 25.5)), P((72.5, 31.0)), P((64.0, 31.0))]
        vc.cv.polyline(pts, pen, closed=True)
        inner = [P((65.0, 26.5)), P((69.0, 26.5)), P((69.0, 30.0)), P((65.0, 30.0))]
        vc.cv.polyline(inner, pen, closed=True)
        vc.track_pts(pts)
    for p, q in zip(pts, pts[1:] + pts[:1]):
        vc.obs.add_polyline([p, q], 0.25)
    vc.tag("RTU-1", (pts[0][0], pts[0][1], pts[2][0], pts[2][1]), prefer="NE")
