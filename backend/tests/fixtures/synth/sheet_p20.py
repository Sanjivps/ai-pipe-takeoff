"""P2.0 — PLUMBING SCHEDULES AND DETAILS.

Fixture connection schedule (TAG | DESCRIPTION | CW | HW | W | V), water heater
schedule and two NTS details whose piping is listed in the truth as not counted.
The schedule content is exported as ``extra.schedule`` in the truth (oracle for the
schedule parser).
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from .frame import frame
from .geom import Pt
from .model import FixtureRec, Label, size_text
from .symbols import notes_block, view_title
from .tables import table

if TYPE_CHECKING:
    from .context import SheetContext, ViewContext

SHEET_NUMBER = "P2.0"
TITLE_LINES = ["PLUMBING SCHEDULES", "AND DETAILS"]

# tag, fixture type, description, {system: size}
SCHEDULE: list[tuple[str, str, str, dict[str, float]]] = [
    ("WC", "water_closet", "WATER CLOSET - FLOOR MOUNTED, FLUSH VALVE, ELONGATED BOWL",
     {"CW": 1.0, "SAN": 3.0, "VENT": 2.0}),
    ("LV", "lavatory", "LAVATORY - WALL HUNG, VITREOUS CHINA, 0.5 GPM FAUCET",
     {"CW": 0.5, "HW": 0.5, "SAN": 2.0, "VENT": 1.5}),
    ("UR", "urinal", "URINAL - WALL HUNG, FLUSH VALVE 0.125 GPF", {"CW": 0.75, "SAN": 2.0, "VENT": 1.5}),
    ("FD", "floor_drain", "FLOOR DRAIN - CAST IRON BODY, NICKEL BRONZE STRAINER, TRAP PRIMER CONN.",
     {"SAN": 3.0, "VENT": 2.0}),
    ("JS", "mop_sink", "MOP / JANITOR SINK - 24\"x24\" MOLDED STONE, WALL FAUCET",
     {"CW": 0.75, "HW": 0.75, "SAN": 3.0, "VENT": 2.0}),
    ("EWC", "drinking_fountain", "ELECTRIC WATER COOLER - BI-LEVEL, ADA, BOTTLE FILLER",
     {"CW": 0.5, "SAN": 2.0, "VENT": 1.5}),
    ("SINK", "sink", "SINK - DOUBLE COMPARTMENT STAINLESS STEEL, BREAK ROOM",
     {"CW": 0.5, "HW": 0.5, "SAN": 2.0, "VENT": 1.5}),
    ("WH", "water_heater", "WATER HEATER - GAS FIRED, 50 GALLON, 76,000 BTUH", {"CW": 0.75, "HW": 0.75}),
    ("ET", "expansion_tank", "EXPANSION TANK - 2 GALLON, PRE-CHARGED DIAPHRAGM", {"CW": 0.75}),
    ("CO", "cleanout", "CLEANOUT - LINE SIZE, CAST IRON BODY", {"SAN": 4.0}),
    ("WCO", "cleanout", "WALL CLEANOUT - STAINLESS STEEL ACCESS COVER", {"SAN": 4.0}),
    ("HB", "hose_bibb", "HOSE BIBB - FREEZE RESISTANT, VACUUM BREAKER", {"CW": 0.75}),
    ("RD", "roof_drain", "ROOF DRAIN - CAST IRON, 15\" DOME, 4\" OUTLET TO STORM", {}),
    ("RP", "backflow_preventer", "REDUCED PRESSURE BACKFLOW PREVENTER - LEAD FREE", {"CW": 2.0}),
    ("TP", "trap_primer", "TRAP PRIMER VALVE - PRESSURE DROP ACTIVATED", {"CW": 0.5}),
]
_COLS = [("TAG", 54.0, "c"), ("DESCRIPTION", 330.0, "l"), ("CW", 50.0, "c"), ("HW", 50.0, "c"), ("W", 50.0, "c"),
         ("V", 50.0, "c")]
_SYS_COLS = ["CW", "HW", "SAN", "VENT"]


#: Paragraph tag list drawn beside the schedule (RenderOptions.schedule_paragraph).
PARAGRAPH_TAGS: list[tuple[str, str, str]] = [
    ("TMV", "mixing_valve", "THERMOSTATIC MIXING VALVE: LEAD FREE, ASSE 1070, UNDER EACH LAVATORY."),
    ("WHA", "arrester", "WATER HAMMER ARRESTER: PDI SIZE A UNLESS SHOWN OTHERWISE ON THE PLANS."),
    ("WC", "water_closet", "WATER CLOSET: FLOOR MOUNTED, FLUSH VALVE, ELONGATED BOWL, SEE SCHEDULE."),
]


def build(sc: "SheetContext") -> None:
    area = frame(sc, SHEET_NUMBER, TITLE_LINES)
    x0, y0 = area[0] + 40.0, area[1] + 40.0
    opts = sc.opts
    cols = _COLS
    if opts.schedule_combined:  # 'WC - WATER CLOSET ...' in one FIXTURE column
        rows = [[f"{tag} - {desc}"] + [size_text(conn[s]) if s in conn else "-" for s in _SYS_COLS]
                for tag, _, desc, conn in SCHEDULE]
        cols = [("FIXTURE", 384.0, "l")] + _COLS[2:]
    else:
        rows = [[tag, desc] + [size_text(conn[s]) if s in conn else "-" for s in _SYS_COLS]
                for tag, _, desc, conn in SCHEDULE]
    if opts.schedule_tag_header != "TAG":
        cols = [(opts.schedule_tag_header if h == "TAG" else h, w, a) for h, w, a in cols]
    if opts.schedule_header_typo:  # one letter lost in the long header word
        cols = [({"FIXTURE": "FXTURE", "DESCRIPTION": "DESCRIPTON"}.get(h, h), w, a) for h, w, a in cols]
    if opts.schedule_paragraph:
        _paragraph_tags(sc, x0, y0 + 30.0)
        x0 += 330.0
    rules = opts.schedule_style != "rulefree"
    detail_y = y0 + 30.0
    if opts.schedule_split:
        # two halves side by side, 60 pt apart (narrower description column); the details go below
        cols = [(h, 250.0 if w == 330.0 else (304.0 if w == 384.0 else w), a) for h, w, a in cols]
        half = (len(rows) + 1) // 2
        left = table(sc, x0, y0, "PLUMBING FIXTURE CONNECTION SCHEDULE", cols, rows[:half], rules=rules)
        right = table(sc, left[2] + 60.0, y0, "PLUMBING FIXTURE CONNECTION SCHEDULE (CONT.)", cols, rows[half:],
                      rules=rules)
        tb = (left[0], left[1], right[2], max(left[3], right[3]))
        detail_y = y0 + 560.0
    else:
        tb = table(sc, x0, y0, "PLUMBING FIXTURE CONNECTION SCHEDULE", cols, rows, rules=rules)
    notes_block(sc, x0, tb[3] + 22.0, 560.0, "NOTES:", [
        "PIPE SIZES SHOWN ARE MINIMUM BRANCH SIZES TO EACH FIXTURE.",
        "PROVIDE STOPS ON ALL SUPPLIES. PROVIDE INSULATION KITS ON EXPOSED LAVATORY PIPING (ADA).",
    ])
    wh = table(sc, x0, tb[3] + 120.0, "WATER HEATER SCHEDULE",
               [("MARK", 60.0, "c"), ("TYPE", 70.0, "c"), ("CAPACITY (GAL)", 90.0, "c"),
                ("INPUT (BTUH)", 90.0, "c"), ("GAS (CFH)", 80.0, "c"), ("RECOVERY (GPH)", 90.0, "c"),
                ("NOTES", 104.0, "c")],
               [["WH-1", "GAS", "50", "76,000", "84.5", "78", "A, B"]])
    notes_block(sc, x0, wh[3] + 22.0, 560.0, "WATER HEATER NOTES:", [
        "SET THERMOSTAT TO 140 F. PROVIDE THERMOSTATIC MIXING VALVE AT LAVATORIES.",
        "PROVIDE SEISMIC STRAPPING, DRAIN PAN AND T&P RELIEF TO INDIRECT WASTE.",
    ])
    sc.truth.extra["schedule"] = [
        {"tag": tag, "fixture_type": ftype, "description": desc, "connections": dict(conn)}
        for tag, ftype, desc, conn in SCHEDULE
    ]
    _trap_primer_detail(sc, (x0 + 700.0, detail_y))
    _water_heater_detail(sc, (x0 + 1250.0, detail_y))


def _paragraph_tags(sc: "SheetContext", x: float, y: float) -> None:
    """'PLUMBING FIXTURES:' then rows 'TAG   DESCRIPTION' (a paragraph schedule)."""
    sc.cv.text((x, y), "PLUMBING FIXTURE SCHEDULE:", 7.5, role="note", bold=True)
    yy = y + 16.0
    for tag, _ftype, desc in PARAGRAPH_TAGS:
        sc.cv.text((x, yy), tag, 6.5, role="note")
        sc.cv.text((x + 40.0, yy), desc, 6.0, role="note")
        yy += 12.0
    sc.truth.extra["paragraph_tags"] = [{"tag": t, "fixture_type": f} for t, f, _d in PARAGRAPH_TAGS]


def _detail_view(sc: "SheetContext", title: str, number: str, origin: Pt) -> "ViewContext":
    return sc.view(title, "detail", origin, number=number, scale_text="NONE", pts_per_ft=None)


def _trap_primer_detail(sc: "SheetContext", origin: Pt) -> None:
    vc = _detail_view(sc, "TRAP PRIMER DETAIL", "1", origin)
    net = vc.net
    P = vc.P
    # wall and floor in section
    vc.poly([P((-20, 0)), P((-20, 330))], "detail")
    vc.poly([P((-8, 0)), P((-8, 300))], "detail")
    vc.poly([P((-20, 330)), P((420, 330))], "detail")
    vc.poly([P((-8, 300)), P((420, 300))], "detail")
    vc.text(P((372, 296)), "FINISHED FLOOR", 6.0, anchor="l", role="anno")
    tp = P((150, 112))
    vc.poly([P((136, 100)), P((164, 100)), P((164, 124)), P((136, 124))], "fixture", closed=True, obstacle=1.0)
    vc.text(P((172, 108)), "TRAP PRIMER VALVE", 6.0, role="anno")
    vc.text(P((172, 117)), "(ACCESSIBLE)", 6.0, role="anno")
    fd_box = (P((316, 290))[0], P((316, 290))[1], P((360, 320))[0], P((360, 320))[1])
    vc.poly([P((316, 290)), P((360, 290)), P((350, 320)), P((326, 320))], "fixture", closed=True)
    vc.add_fixture(FixtureRec(type="floor_drain", tag="FD", bbox=fd_box, view_index=vc.view.index), "FD",
                   prefer="E")
    vc.add_fixture(FixtureRec(type="trap_primer", tag="TP", bbox=(tp[0] - 14, tp[1] - 12, tp[0] + 14, tp[1] + 12),
                              view_index=vc.view.index), None)
    net.add("CW", 0.75, [(0, 40), (300, 40)], name="d1_cw", labels=Label(pref=0.75))
    net.add("CW", 0.5, [(150, 40), (150, 100)], name="d1_cw_tp", labels=Label(mode="leader"))
    net.add("CW", 0.5, [(150, 124), (150, 250), (338, 250), (338, 290)], token="T", name="d1_tp_line",
            labels=Label(pref=0.6, seg=1))
    vc.finish()
    ext = vc.view.extent
    assert ext is not None
    view_title(sc, ext[0], ext[3] + 40.0, "1", "TRAP PRIMER DETAIL", "NONE")


def _water_heater_detail(sc: "SheetContext", origin: Pt) -> None:
    vc = _detail_view(sc, "WATER HEATER PIPING DETAIL", "2", origin)
    net = vc.net
    P = vc.P
    # tank (elevation), stand and floor
    vc.poly([P((200, 120)), P((320, 120)), P((320, 340)), P((200, 340))], "fixture", closed=True, obstacle=1.0)
    vc.poly([P((190, 340)), P((330, 340)), P((330, 380)), P((190, 380))], "detail", closed=True)
    vc.poly([P((0, 380)), P((520, 380))], "detail")
    vc.text(P((215, 238)), "WH-1", 9.0, anchor="l", role="anno", bold=True)
    vc.add_fixture(FixtureRec(type="water_heater", tag="WH", bbox=(*P((200, 120)), *P((320, 340))),
                              view_index=vc.view.index), None)
    # expansion tank hung from the cold water inlet
    vc.poly([P((105, 70)), P((135, 70)), P((135, 130)), P((105, 130))], "fixture", closed=True, obstacle=1.0)
    vc.add_fixture(FixtureRec(type="expansion_tank", tag="ET", bbox=(*P((105, 70)), *P((135, 130))),
                              view_index=vc.view.index), "ET", prefer="W")
    net.add("CW", 0.75, [(20, 40), (230, 40), (230, 120)], name="d2_cw", labels=Label(pref=0.3, seg=0))
    net.add("CW", 0.75, [(120, 40), (120, 70)], name="d2_et", labels=False)
    net.add("HW", 0.75, [(290, 120), (290, 40), (500, 40)], name="d2_hw", labels=Label(pref=0.75, seg=1))
    net.add("HWR", 0.5, [(500, 90), (380, 90), (380, 200), (320, 200)], name="d2_hwr",
            labels=Label(pref=0.3, seg=0))
    net.add("GAS", 0.75, [(20, 300), (170, 300), (170, 320), (200, 320)], name="d2_gas",
            labels=Label(pref=0.4, seg=0))
    vc.finish()
    ext = vc.view.extent
    assert ext is not None
    view_title(sc, ext[0], ext[3] + 40.0, "2", "WATER HEATER PIPING DETAIL", "NONE")
