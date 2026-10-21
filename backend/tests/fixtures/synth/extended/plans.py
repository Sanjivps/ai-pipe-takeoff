"""Level plans (P1.0 LEVEL 1, P1.2 LEVEL 2) and the enlarged restroom plans (P1.1).

Both draw the same :mod:`.piping` model. A level plan counts the ``main`` region and
shows the restroom core only as reference (dashed callout, simplified mains, fixtures and
tags - recorded in ``extra.reference_only``); the enlarged plans count the ``restroom``
region in full detail.
"""
from __future__ import annotations

import random
from typing import TYPE_CHECKING, Any, Optional

from .. import arch
from ..frame import frame
from ..geom import r3
from ..layout import SOFT
from ..network import LABEL_SIZE, Network
from ..symbols import fixture, notes_block, view_title
from . import annot
from .common import CALLOUT, DEPTH, EXT, GENERAL_NOTES, GRID_X, GRID_Y, RISER_BY_TAG, RISERS, WIDTH, in_callout
from .piping import LevelModel, RunDef, level_model

if TYPE_CHECKING:
    from ..context import SheetContext, ViewContext
    from ..model import Run

PLAN_SCALE = "1/4\" = 1'-0\""
PLAN_PPF = 18.0
PLAN_ORIGIN = (180.0, 190.0)
ENL_SCALE = "1/2\" = 1'-0\""
ENL_PPF = 36.0
ENL_ORIGINS = ((170.0, 205.0), (1230.0, 205.0))

#: Interior walls shared by both levels: (a, b, thickness, door openings as absolute (start, end)).
_WALLS: list[tuple[tuple[float, float], tuple[float, float], float, tuple[tuple[float, float], ...]]] = [
    ((11.0, EXT), (11.0, 14.0), 0.4, ()),
    ((13.4, EXT), (13.4, 14.0), 0.4, ()),
    ((24.4, EXT), (24.4, 14.0), 0.4, ()),
    ((EXT, 14.0), (41.0, 14.0), 0.42, ((2.0, 5.0), (20.0, 23.0), (28.4, 30.6), (35.6, 38.6))),
    ((31.0, EXT), (31.0, 14.0), 0.42, ()),
    ((41.0, EXT), (41.0, 14.0), 0.42, ()),
    ((EXT, 19.0), (41.0, 19.0), 0.42, ((6.0, 9.0),)),
]
_WALLS_L1 = [((62.0, 34.0), (WIDTH - EXT, 34.0), 0.42, ((74.0, 77.0),)), ((62.0, 34.0), (62.0, DEPTH - EXT), 0.42, ())]
_WALLS_L2 = [((56.0, EXT), (56.0, 14.0), 0.42, ()), ((41.0, 14.0), (WIDTH - EXT, 14.0), 0.42, ((44.0, 47.0),
                                                                                                (66.0, 69.0)))]
#: hinge, along (across the opening), into (swing)
_DOORS = [((2.0, 14.0), (1, 0), (0, -1)), ((23.0, 14.0), (-1, 0), (0, -1)), ((30.6, 14.0), (-1, 0), (0, -1)),
          ((35.6, 14.0), (1, 0), (0, -1))]
_DOORS_L1 = [((74.0, 34.0), (1, 0), (0, 1))]
_DOORS_L2 = [((44.0, 14.0), (1, 0), (0, -1)), ((69.0, 14.0), (-1, 0), (0, -1))]
_ROOMS = {
    "LEVEL 1": [((4.6, 11.9), "MEN", "111"), ((19.4, 11.6), "WOMEN", "112"), ((29.4, 4.6), "JANITOR", "113"),
                ((38.4, 12.0), "MECH", "114"), ((4.0, 17.3), "CORRIDOR", "115"), ((48.0, 30.0), "SALES", "100"),
                ((77.0, 44.0), "STOCK", "105")],
    "LEVEL 2": [((4.6, 11.9), "MEN", "211"), ((19.4, 11.6), "WOMEN", "212"), ((28.0, 4.6), "STORAGE", "213"),
                ((35.0, 8.0), "STORAGE", "214"), ((4.0, 17.3), "CORRIDOR", "215"), ((48.5, 6.5), "OFFICE", "201"),
                ((70.0, 7.0), "OFFICE", "202"), ((60.0, 34.0), "OPEN OFFICE", "200")],
}

KEYED_L1 = [
    "2\" CW SERVICE FROM SITE. GATE VALVE AND Y-STRAINER INSIDE BUILDING, SEE CIVIL.",
    "4\" BUILDING DRAIN CONTINUES TO SITE SANITARY SEWER, SEE CIVIL.",
    "4\" STORM DRAIN CONTINUES TO SITE STORM SYSTEM, SEE CIVIL.",
    "(E) 1\" GAS SERVICE TO REMAIN. EXTEND NEW 3/4\" GAS TO WH-1 WITH GAS COCK AND UNION.",
    "BALANCING VALVE BV-1 AND CHECK VALVE CV ON HOT WATER RETURN AT WH-1.",
]
KEYED_L2 = [
    "CW AND HW RISERS WR-1 / WR-2 FROM LEVEL 1 MECHANICAL ROOM 114. SEE RISER DIAGRAM ON SHEET P2.1.",
    "4\" STORM LEADER SR-1 FROM ROOF DRAIN ABOVE CONTINUES DOWN TO LEVEL 1.",
    "3\" VENT STACK VS-1 FROM LEVEL 1 CONTINUES UP THROUGH ROOF.",
]
KEYED_ENL = [
    "4\" BUILDING DRAIN CONTINUES, SEE SHEET P1.0.",
    "CW, HW AND HWR CONTINUE FROM MECHANICAL ROOM 114, SEE SHEET P1.0.",
    "CW AND HW FROM RISERS WR-1 / WR-2, SEE SHEET P1.2.",
]
NOTES_ENL = [
    "ENLARGED PLANS GOVERN OVER THE LEVEL PLANS FOR ALL WORK INSIDE THE RESTROOM CORE.",
    "REFER TO THE FIXTURE CONNECTION SCHEDULE ON SHEET P2.0 FOR BRANCH SIZES NOT SHOWN.",
    "PROVIDE STOPS ON ALL FIXTURE SUPPLIES AND WATER HAMMER ARRESTERS AT FLUSH VALVES.",
]


# ============================================================================ background
def _clip(a: float, b: float, lo: float, hi: float) -> Optional[tuple[float, float]]:
    s, e = max(min(a, b), lo), min(max(a, b), hi)
    return (s, e) if e - s > 0.05 else None


def _walls(vc: "ViewContext", level: str, region: Optional[tuple[float, float, float, float]]) -> None:
    rx0, ry0, rx1, ry1 = region or (-1e9, -1e9, 1e9, 1e9)
    if region is None:
        arch.exterior(vc, 0.0, 0.0, WIDTH, DEPTH, EXT)
    else:  # cut faces of the exterior walls inside the enlarged area
        segs = []
        for y in (0.0, EXT):
            c = _clip(0.0 if y == 0.0 else EXT, WIDTH, rx0, rx1)
            if c and ry0 <= y <= ry1:
                segs.append((vc.P((c[0], y)), vc.P((c[1], y))))
        for x in (0.0, EXT):
            c = _clip(0.0 if x == 0.0 else EXT, DEPTH, ry0, ry1)
            if c and rx0 <= x <= rx1:
                segs.append((vc.P((x, c[0])), vc.P((x, c[1]))))
        vc.segs(segs, "wall", obstacle=SOFT)
    walls = _WALLS + (_WALLS_L1 if level == "LEVEL 1" else _WALLS_L2)
    for a, b, t, openings in walls:
        horiz = a[1] == b[1]
        fixed = a[1] if horiz else a[0]
        if not (ry0 <= fixed <= ry1 if horiz else rx0 <= fixed <= rx1):
            continue
        lo, hi = (rx0, rx1) if horiz else (ry0, ry1)
        s0, s1 = (a[0], b[0]) if horiz else (a[1], b[1])
        cuts = [s0] + [v for o in sorted(openings) for v in o] + [s1]
        for i in range(0, len(cuts), 2):
            c = _clip(cuts[i], cuts[i + 1], lo, hi)
            if not c:
                continue
            p0, p1 = ((c[0], fixed), (c[1], fixed)) if horiz else ((fixed, c[0]), (fixed, c[1]))
            arch.wall(vc, p0, p1, t, cap_a=c[0] > s0 + 1e-6 and (c[0] > lo + 1e-6 or region is None),
                      cap_b=c[1] < s1 - 1e-6 and (c[1] < hi - 1e-6 or region is None))
    for hinge, along, into in _DOORS + (_DOORS_L1 if level == "LEVEL 1" else _DOORS_L2):
        if rx0 <= hinge[0] <= rx1 and ry0 <= hinge[1] <= ry1 and rx0 <= hinge[0] + along[0] * 3 <= rx1:
            arch.door(vc, hinge, along, into, 3.0)
    for at, name, num in _ROOMS[level]:
        if rx0 + 1 <= at[0] <= rx1 - 1 and ry0 + 1 <= at[1] <= ry1 - 1:
            arch.room_tag(vc, at, name, num)
    # toilet partitions
    if region is None or rx1 > 10.0:
        for y in (3.9,):
            vc.mline((9.0, y), (11.0 - 0.2, y), "arch", obstacle=SOFT)
        for y in (5.3,):
            vc.mline((13.6, y), (15.8, y), "arch", obstacle=SOFT)


# ============================================================================ drawing the model
class _Drawn:
    """Book-keeping of one view: run objects, fixture records, reference items."""

    def __init__(self) -> None:
        self.runs: dict[str, "Run"] = {}
        self.fixtures: dict[str, Any] = {}
        self.ref_runs: dict[str, "Run"] = {}
        self.ref_fixtures: dict[str, Any] = {}


def _add_run(net: Network, rd: RunDef, *, labels: bool = True) -> "Run":
    return net.add(rd.system, rd.size, rd.pts, existing=rd.existing, token=rd.token,
                   labels=rd.make_labels() if labels else False, riser_start=rd.riser_start,
                   riser_end=rd.riser_end, name=rd.name)


def _draw_fixture(vc: "ViewContext", fd, *, reference: bool) -> Any:
    fx = fixture(vc, fd.kind, fd.at, fd.facing, prefer=fd.prefer)
    for k, p in fd.points.items():
        q = fx.points[k]
        assert abs(q[0] - p[0]) < 1e-6 and abs(q[1] - p[1]) < 1e-6, (fd.key, k, p, q)
    if reference:
        vc.fixtures.remove(fx.rec)  # drawn and tagged, but not a counted truth fixture
    return fx


def _check_no_stray_junctions(model: LevelModel, runs: list[RunDef]) -> None:
    """Every run end that lands on another run must be a planned junction (same system,
    or the HWR branch off the HW header). Guards the oracle against accidental tees."""
    from ..geom import project_on_segment
    for rd in runs:
        for end in (rd.pts[0], rd.pts[-1]):
            for other in runs:
                if other is rd:
                    continue
                for a, b in zip(other.pts, other.pts[1:]):
                    t, d = project_on_segment(end, a, b)
                    if d < 1e-6 and -1e-9 <= t <= 1 + 1e-9 and other.system != rd.system:
                        assert {rd.system, other.system} == {"HW", "HWR"}, (rd.name, other.name, end)


def draw_model(vc: "ViewContext", model: LevelModel, *, counted_region: str, reference: bool) -> _Drawn:
    """Draw the runs / fixtures / components of ``counted_region`` (counted) and, when
    ``reference``, the simplified restroom linework as reference only."""
    out = _Drawn()
    runs = [r for r in model.runs if r.region == counted_region]
    _check_no_stray_junctions(model, runs)
    for fd in model.fixtures:
        if fd.region == counted_region:
            out.fixtures[fd.key] = _draw_fixture(vc, fd, reference=False)
        elif reference and fd.region == "restroom":
            out.ref_fixtures[fd.key] = _draw_fixture(vc, fd, reference=True)
    for rd in runs:
        out.runs[rd.name] = _add_run(vc.net, rd)
    if reference:
        ref = Network(vc.view, random.Random(f"ref|{vc.sheet.truth.sheet_number}"), LABEL_SIZE)
        for rd in model.runs:
            if rd.region == "restroom" and rd.simplified:
                out.ref_runs[rd.name] = _add_run(ref, rd, labels=rd.name in ("san_stack", "cw_rr1", "cw2_rr1"))
        ref.register_obstacles(vc.obs)
        vc.sheet.truth.extra.setdefault("_ref_networks", []).append((vc, ref, out))

        def _draw_ref() -> None:
            vc.sheet.truth.warnings.extend(ref.place_labels(vc.obs))
            ref.draw(vc.cv)
            for r in ref.runs:
                vc.track_pts(ref.sheet_pts(r))

        vc.after_layout(_draw_ref)
    for cd in model.comps:
        if cd.run in out.runs:
            annot.component(vc, cd.kind, out.runs[cd.run], cd.at, level=model.level, tag=cd.tag, prefer=cd.prefer,
                            side=cd.side)
    _riser_marks(vc, model, out, counted_region, reference)
    _connections(vc, model, out)
    return out


def _riser_marks(vc: "ViewContext", model: LevelModel, out: _Drawn, counted_region: str, reference: bool) -> None:
    level = model.level
    for r in RISERS:
        if level not in r.marks:
            continue
        region = "restroom" if in_callout(r.at) else "main"
        if region != counted_region and not (reference and region == "restroom"):
            continue
        is_ref = region != counted_region
        pool = out.ref_runs if is_ref else out.runs
        run = None
        if r.marks[level][0] == "turn":
            run = next(x for x in pool.values()
                       if (x.riser_start and _same(x.pts[0], r.at)) or (x.riser_end and _same(x.pts[-1], r.at)))
        prefer = {"WS-1": 150.0, "VS-1": -20.0, "VS-2": 60.0, "SR-1": -30.0, "WR-1": 30.0, "WR-2": 120.0}[r.tag]
        annot.riser_mark(vc, RISER_BY_TAG[r.tag], level, run=run, reference=is_ref, prefer=prefer)


def _same(a, b) -> bool:
    return abs(a[0] - b[0]) < 1e-6 and abs(a[1] - b[1]) < 1e-6


def _connections(vc: "ViewContext", model: LevelModel, out: _Drawn) -> None:
    """Record fixture branch sizes vs the schedule (truth for the schedule cross-check)."""
    from .common import SCHEDULE_BY_TAG
    sc = vc.sheet
    for c in model.conns:
        if c.run not in out.runs or c.fixture not in out.fixtures:
            continue
        fx = out.fixtures[c.fixture]
        run = out.runs[c.run]
        sched = SCHEDULE_BY_TAG.get(fx.rec.tag, {}).get(c.system)
        annot.extra_list(sc, "fixture_connections").append({
            "fixture_key": c.fixture, "fixture_tag": fx.rec.tag, "fixture_type": fx.rec.type,
            "fixture_bbox": annot.dbox(sc, fx.rec.bbox), "view_index": vc.view.index, "level": model.level,
            "system": c.system, "pipe_id": run.name, "drawn_size_in": run.size_in, "schedule_size_in": sched,
            "mismatch": sched is not None and abs(sched - run.size_in) > 1e-9,
        })


def finish_reference(sc: "SheetContext") -> None:
    """After every view is finished: move the reference networks / fixtures into
    ``extra.reference_only`` (display space) and drop the scratch entry."""
    items = sc.truth.extra.pop("_ref_networks", [])
    for vc, ref, out in items:
        pipes, fittings, labels, fixtures = [], [], [], []
        D = sc.truth.D
        for run in ref.runs:
            pts = [D(p) for p in ref.sheet_pts(run)]
            ppf = vc.view.pts_per_ft * sc.truth.scale
            from ..geom import polyline_length
            pipes.append({"id": run.name, "view_index": vc.view.index, "system": run.system, "size_in": run.size_in,
                          "existing": run.existing, "points": [[r3(x), r3(y)] for x, y in pts],
                          "length_ft": r3(polyline_length(pts) / ppf), "riser_start": run.riser_start,
                          "riser_end": run.riser_end, "counted": False, "reference_only": True,
                          "same_as": {"sheet": "P1.1", "pipe_id": run.name}})
            for lab in run.labels:
                labels.append({"text": lab.text, "bbox": annot.dbox(sc, lab.bbox), "pipe_id": run.name,
                               "system": run.system, "size_in": run.size_in, "view_index": vc.view.index})
        for f in ref.fittings():
            x, y = D(vc.view.P(f.pos))
            fittings.append({"x": r3(x), "y": r3(y), "type": f.type, "system": f.system, "size_in": f.size_in,
                             "size2_in": f.size2_in, "view_index": vc.view.index, "counted": False,
                             "pipe_ids": list(f.runs)})
        for key, fx in out.ref_fixtures.items():
            fixtures.append({"key": key, "type": fx.rec.type, "tag": fx.rec.tag, "bbox": annot.dbox(sc, fx.rec.bbox),
                             "tag_bbox": None if fx.rec.tag_bbox is None else annot.dbox(sc, fx.rec.tag_bbox),
                             "view_index": vc.view.index, "counted": False, "reference_only": True,
                             "same_as": {"sheet": "P1.1", "fixture_key": key}})
        sc.truth.extra["reference_only"] = {"pipes": pipes, "fittings": fittings, "labels": labels,
                                            "fixtures": fixtures}


# ============================================================================ sheets
def _level_sheet(sc: "SheetContext", level: str, number: str, title: str, view_no: str, enl_no: str,
                 keyed_notes: list[str], keyed_targets: list[tuple[float, float]]) -> None:
    area = frame(sc, number, [title.split(" - ")[0] + " -", title.split(" - ")[1]])
    vc = sc.view(title, "plan", PLAN_ORIGIN, number=view_no, scale_text=PLAN_SCALE, pts_per_ft=PLAN_PPF)
    vc.view.level = level  # type: ignore[attr-defined]
    _walls(vc, level, None)
    arch.grid(vc, GRID_X, GRID_Y, (0.0, WIDTH), (0.0, DEPTH))
    arch.dim_string(vc, [x for _, x in GRID_X], -2.2, horizontal=True)
    arch.dim_string(vc, [y for _, y in GRID_Y], -2.2, horizontal=False)
    annot.callout(vc, CALLOUT, "RESTROOMS", f"SEE ENLARGED PLAN {enl_no}/P1.1", (5.0, 3.0),
                  {"sheet": "P1.1", "view_number": enl_no, "level": level})
    model = level_model(level)
    draw_model(vc, model, counted_region="main", reference=True)
    for i, (txt, tgt) in enumerate(zip(keyed_notes, keyed_targets), 1):
        annot.keyed(vc, str(i), txt, tgt, prefer=(28.0, 24.0) if tgt[1] > 40 else (30.0, -24.0))
    vc.finish()
    finish_reference(sc)
    ext = vc.view.extent
    assert ext is not None
    view_title(sc, PLAN_ORIGIN[0], ext[3] + 34.0, view_no, title, PLAN_SCALE, north=True)
    x_notes = PLAN_ORIGIN[0] + WIDTH * PLAN_PPF + 70.0
    width = area[2] - x_notes
    y0 = area[1] + 40.0
    y = notes_block(sc, x_notes, y0, width, "PLUMBING GENERAL NOTES:", GENERAL_NOTES)
    annot.record_notes(sc, "PLUMBING GENERAL NOTES:", GENERAL_NOTES, x_notes, y0, y, width, keyed_=False)
    y1 = y + 18.0
    y = notes_block(sc, x_notes, y1, width, "PLUMBING PLAN NOTES:", keyed_notes, hexagons=True)
    annot.record_notes(sc, "PLUMBING PLAN NOTES:", keyed_notes, x_notes, y1, y, width, keyed_=True)


def build_level1(sc: "SheetContext") -> None:
    _level_sheet(sc, "LEVEL 1", "P1.0", "PLUMBING PLAN - LEVEL 1", "1", "1", KEYED_L1,
                 [(40.4, 0.67), (60.0, 51.33), (70.0, 51.33), (32.2, 0.67), (36.4, 7.6)])


def build_level2(sc: "SheetContext") -> None:
    _level_sheet(sc, "LEVEL 2", "P1.2", "PLUMBING PLAN - LEVEL 2", "1", "2", KEYED_L2,
                 [(39.2, 2.0), (56.8, 1.6), (12.85, 12.6)])


def build_enlarged(sc: "SheetContext") -> None:
    area = frame(sc, "P1.1", ["PLUMBING ENLARGED", "RESTROOM PLANS"])
    region = CALLOUT
    bottoms = []
    k = 0
    for i, level in enumerate(("LEVEL 1", "LEVEL 2")):
        title = f"ENLARGED RESTROOM PLAN - {level}"
        origin = (ENL_ORIGINS[i][0] - region[0] * ENL_PPF, ENL_ORIGINS[i][1] - region[1] * ENL_PPF)
        vc = sc.view(title, "plan", origin, number=str(i + 1), scale_text=ENL_SCALE, pts_per_ft=ENL_PPF)
        vc.view.level = level  # type: ignore[attr-defined]
        _walls(vc, level, region)
        arch.grid(vc, [("1", 0.0)], [], (region[0], region[2]), (region[1], region[3]), over=1.6)
        model = level_model(level)
        draw_model(vc, model, counted_region="restroom", reference=False)
        targets = [(region[2], 16.4), (region[2], 9.0)] if i == 0 else [(region[2], 13.3)]
        for tgt in targets:
            k += 1
            annot.keyed(vc, str(k), KEYED_ENL[k - 1], tgt, prefer=(30.0, 26.0) if tgt[1] > 15 else (34.0, -20.0))
        vc.finish()
        ext = vc.view.extent
        assert ext is not None
        view_title(sc, ENL_ORIGINS[i][0], ext[3] + 34.0, str(i + 1), title, ENL_SCALE, north=True)
        bottoms.append(ext[3] + 34.0)
    y0 = max(bottoms) + 60.0
    x0 = ENL_ORIGINS[0][0]
    y = notes_block(sc, x0, y0, 620.0, "PLUMBING GENERAL NOTES:", NOTES_ENL)
    annot.record_notes(sc, "PLUMBING GENERAL NOTES:", NOTES_ENL, x0, y0, y, 620.0, keyed_=False)
    x1 = x0 + 700.0
    y = notes_block(sc, x1, y0, 600.0, "PLUMBING PLAN NOTES:", KEYED_ENL, hexagons=True)
    annot.record_notes(sc, "PLUMBING PLAN NOTES:", KEYED_ENL, x1, y0, y, 600.0, keyed_=True)
    del area
