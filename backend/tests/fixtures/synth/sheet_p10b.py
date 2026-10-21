"""P1.0B — PLUMBING PLAN - AREA B (building B, 1/8" = 1'-0").

A larger, sparser plan: roof drains collected by a storm main (with a 45-degree
dogleg), a sanitary main with a cleanout tee, an existing water service through a
backflow preventer, and hose bibbs. The restroom group is only outlined here
("SEE ENLARGED PLAN 1/P1.1"); its piping is on P1.1, so the set never double counts.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from . import building_b
from .building_b import CW_ENTRY_LOCAL, ENLARGED_ORIGIN, ENLARGED_SIZE, SAN_EXIT_LOCAL, to_b
from .frame import frame
from .model import Label
from .styles import HIDDEN_DASH, Pen
from .symbols import fixture, keyed_note, notes_block, view_title

if TYPE_CHECKING:
    from .context import SheetContext

SHEET_NUMBER = "P1.0B"
TITLE_LINES = ["PLUMBING PLAN -", "AREA B"]
SCALE_TEXT = "1/8\" = 1'-0\""
PPF = 9.0
ORIGIN = (150.0, 215.0)
EXT_IN = building_b.EXT  # inner face of the exterior wall (ft)

NOTES = [
    "ROOF DRAIN AND STORM PIPING SIZES ARE BASED ON A RAINFALL RATE OF 3\" PER HOUR.",
    "PROVIDE CLEANOUTS AT THE BASE OF EACH ROOF DRAIN LEADER AND AT ALL CHANGES OF DIRECTION.",
    "HOSE BIBBS SHALL BE FROST-FREE TYPE WITH INTEGRAL VACUUM BREAKER, MOUNTED 24\" AFF.",
    "SEE SHEET P1.1 FOR ENLARGED RESTROOM PLAN AND RISER DIAGRAMS.",
]
KEYED = [
    "2\" REDUCED PRESSURE BACKFLOW PREVENTER (RP). PROVIDE AIR GAP DRAIN TO NEAREST FLOOR DRAIN.",
    "CONNECT NEW 6\" STORM TO EXISTING 6\" STORM LATERAL. FIELD VERIFY INVERT.",
    "CONNECT NEW 4\" SANITARY TO EXISTING 4\" SEWER LATERAL. FIELD VERIFY INVERT.",
]


def build(sc: "SheetContext") -> None:
    frame(sc, SHEET_NUMBER, TITLE_LINES)
    vc = sc.view("PLUMBING PLAN - AREA B", "plan", ORIGIN, number="1", scale_text=SCALE_TEXT, pts_per_ft=PPF)
    building_b.background(vc)
    _enlarged_outline(vc)
    net = vc.net

    # ---------------------------------------------------------------- storm
    rds_n = [fixture(vc, "RD", (x, 45.0), prefer="NE", max_dist=20) for x in (55.0, 95.0, 135.0, 175.0)]
    rds_s = [fixture(vc, "RD", (x, 95.0), prefer="SE", max_dist=20) for x in (75.0, 115.0, 155.0)]
    co = fixture(vc, "CO", (50.0, 70.0), prefer="W")
    net.add("STORM", 4, [co["waste"], (85.0, 70.0)], name="st_main_a", labels=Label(pref=0.4))
    net.add("STORM", 6, [(85.0, 70.0), (120.0, 70.0), (124.0, 74.0), (196.0, 74.0)], name="st_main",
            labels=[Label(pref=0.15), Label(pref=0.62, seg=2)])
    net.add("STORM", 6, [(196.0, 74.0), (207.0, 74.0)], existing=True, name="st_exist",
            labels=Label(mode="above"))
    for i, rd in enumerate(rds_n):
        y_main = 70.0 if rd["waste"][0] < 120 else 74.0
        net.add("STORM", 4, [rd["waste"], (rd["waste"][0], y_main)], name=f"st_rd_n{i + 1}",
                labels=Label(pref=0.5))
    for i, rd in enumerate(rds_s):
        y_main = 70.0 if rd["waste"][0] < 120 else 74.0
        net.add("STORM", 4, [rd["waste"], (rd["waste"][0], y_main)], name=f"st_rd_s{i + 1}",
                labels=Label(pref=0.5))

    # ---------------------------------------------------------------- sanitary
    san_start = to_b(SAN_EXIT_LOCAL)
    net.add("SAN", 4, [san_start, (san_start[0], 56.0)], name="san_from_rr", labels=Label(pref=0.45))
    cob = fixture(vc, "CO", (san_start[0] - 3.0, 56.0), prefer="SW")
    net.add("SAN", 4, [cob["waste"], (san_start[0], 56.0)], name="san_co", labels=False)
    net.add("SAN", 4, [(san_start[0], 56.0), (84.0, 56.0), (84.0, 116.0)], name="san_main",
            labels=[Label(pref=0.3), Label(pref=0.8, seg=1)])
    net.add("SAN", 4, [(84.0, 116.0), (84.0, 125.0)], existing=True, name="san_exist", labels=Label(mode="above"))
    fd1 = fixture(vc, "FD", (130.0, 100.0), prefer="NE")
    fd2 = fixture(vc, "FD", (70.0, 63.0), prefer="E")
    net.add("SAN", 3, [fd1["waste"], (84.0, 100.0)], token="W", name="san_fd1", labels=Label(pref=0.5))
    net.add("SAN", 3, [fd2["waste"], (70.0, 56.0)], token="W", name="san_fd2", labels=Label(mode="leader"))

    # ---------------------------------------------------------------- domestic water
    rp = fixture(vc, "RP", (194.0, 20.0), "S", prefer="N")
    net.add("CW", 2, [(206.0, 20.0), rp["out"]], existing=True, riser_start=True, name="cw_service",
            labels=Label(mode="leader"))
    net.add("CW", 2, [rp["in"], (120.0, 20.0)], name="cw_main", labels=[Label(mode="above", pref=0.3)])
    cw_end = to_b(CW_ENTRY_LOCAL)
    net.add("CW", 1.5, [(120.0, 20.0), (46.0, 20.0), (46.0, cw_end[1]), cw_end], name="cw_main2",
            labels=[Label(mode="above", pref=0.35)])
    hb1 = fixture(vc, "HB", (150.0, EXT_IN), "S", prefer="E")
    hb2 = fixture(vc, "HB", (56.0, EXT_IN), "S", prefer="E")
    net.add("CW", 0.75, [(150.0, 20.0), hb1["cw"]], name="cw_hb1", labels=Label(pref=0.5))
    net.add("CW", 0.75, [(56.0, 20.0), hb2["cw"]], name="cw_hb2", labels=Label(pref=0.5))

    def annotate() -> None:
        P = vc.P
        keyed_note(vc, "1", P((194.0, 20.0)), prefer=(-10.0, 30.0))
        keyed_note(vc, "2", P((196.0, 74.0)), prefer=(10.0, 30.0))
        keyed_note(vc, "3", P((84.0, 116.0)), prefer=(30.0, 10.0))

    vc.after_layout(annotate)
    vc.finish()
    ext = vc.view.extent
    assert ext is not None
    view_title(sc, ORIGIN[0], ext[3] + 34.0, "1", "PLUMBING PLAN - AREA B", SCALE_TEXT, north=True)
    x_notes = ORIGIN[0] + 760.0
    notes_block(sc, x_notes, ext[3] + 30.0, 520.0, "PLUMBING GENERAL NOTES:", NOTES)
    notes_block(sc, x_notes + 560.0, ext[3] + 30.0, 520.0, "PLUMBING PLAN NOTES:", KEYED, hexagons=True)


def _enlarged_outline(vc) -> None:
    """Restroom walls (screened) + dashed boundary + reference to the enlarged plan."""
    building_b.restroom_walls(vc, ENLARGED_ORIGIN, doors=False)
    x0, y0 = ENLARGED_ORIGIN
    x1, y1 = x0 + ENLARGED_SIZE[0], y0 + ENLARGED_SIZE[1]
    anno = vc.pen("anno")
    pen = Pen(0.8, anno.color, HIDDEN_DASH, anno.layer)
    pts = [vc.P((x0 - 0.6, y0 - 0.6)), vc.P((x1 + 0.6, y0 - 0.6)), vc.P((x1 + 0.6, y1 + 0.6)),
           vc.P((x0 - 0.6, y1 + 0.6))]
    vc.cv.polyline(pts, pen, closed=True)
    vc.track_pts(pts)
    for a, b in zip(pts, pts[1:] + pts[:1]):
        vc.obs.add_polyline([a, b], 1.0)
    c = vc.P((x0 + ENLARGED_SIZE[0] / 2, y0 + 8.0))
    vc.text(c, "RESTROOMS", 8.0, anchor="c", valign="mid", role="anno", bold=True)
    vc.text((c[0], c[1] + 12.0), "SEE ENLARGED PLAN 1/P1.1", 6.5, anchor="c", valign="mid", role="anno")
