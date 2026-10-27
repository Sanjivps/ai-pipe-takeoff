"""Single-storey vertical pipe from isometric riser diagrams (Track H of docs/realset/PLAN.md):
app.pipeline.iso_risers (reading the diagrams and DOWN WALL notes), app.takeoff.vertical_drops
(heights from data, never from the drawn length) and the plan riser-mark rules it came with.

Scored against the not-to-scale single-storey synthetic variants (tests/fixtures/synth/iso_nts.py,
rendered in memory): with the job's heights entered, the vertical LF by system and size equals
the truth exactly; the control variant draws every drop longer and gives the same numbers.
"""
from __future__ import annotations

import io
from collections import defaultdict

import pytest
from takeoff_helpers import fitting, pipe, settings, sheet, view

from app.pipeline import iso_risers, risers
from app.pipeline.pipe_graph import Circle
from app.pipeline.types import PageData, Segment, TextSpan
from app.schemas_risers import LevelSetting, RiserInfo, RoughIn, VerticalHeights
from app.takeoff import vertical, vertical_drops
from app.takeoff.compute import build_takeoff
from tests.fixtures.synth import iso_nts, render_variant


# ----------------------------------------------------------------------------- notes

@pytest.mark.parametrize("text,ft", [
    ("(4'-0\" AFF)", 4.0), ("(12'-6\" AFF)", 12.5), ("(3-0\"AFF)", 3.0), ("4'-0\" A.F.F.", 4.0),
    ("(10'-0\"AFF)", 10.0), ("AFF", None), ("SEE NOTE 4", None), ("(36\" AFF)", 3.0),
])
def test_parse_aff(text, ft):
    got = iso_risers.parse_aff(text)
    assert got == pytest.approx(ft) if ft is not None else got is None


def test_vtr_note_keeps_its_size_without_direction_words():
    lab = risers._note_label('3"VTR (UP)')
    assert lab is not None and lab.size_in == 3.0 and lab.system == "VENT"
    lab = risers._note_label('3"V UP TO ROOF (VTR)')
    assert lab is not None and lab.size_in == 3.0


def _page(texts=(), segments=()) -> PageData:
    spans = [TextSpan(id=i, text=t, bbox=b, size=3.0, angle=0.0) for i, (t, b) in enumerate(texts)]
    segs = [Segment(id=i, x1=a[0], y1=a[1], x2=b[0], y2=b[1], style="w0.5|#000000|", path_id=99, curve=False)
            for i, (a, b) in enumerate(segments)]
    return PageData(index=0, width=1224, height=792, rotation=0, has_vector=True, is_raster=False, image="",
                    image_dpi=0, thumb="", styles={}, paths=[], segments=segs, texts=spans, layers=[], warnings=[])


def test_riser_circles_are_empty():
    c = Circle(100.0, 100.0, 3.0, 0)
    assert risers._plain_circle(_page(), c)
    assert not risers._plain_circle(_page(texts=[("5", (99.0, 98.5, 101.0, 101.5))]), c)  # a keyed-note bubble
    assert not risers._plain_circle(_page(segments=[((97.2, 100.0), (102.8, 100.0))]), c)  # a section's diameter
    assert risers._plain_circle(_page(segments=[((103.0, 100.0), (140.0, 100.0))]), c)  # a pipe ending at it


# ----------------------------------------------------------------------------- heights

def _drop(sheet_id, top, bottom, *, chain=0, order=0, system="CW", size=0.5, view_id=2, y=(10.0, 50.0), **kw):
    f = fitting(sheet_id, "riser", system, size, x=100.0, y=sum(y) / 2, view_id=view_id)
    info = RiserInfo(kind="drop", top=top, bottom=bottom, chain=chain, order=order, span=list(y), em=3.0, **kw)
    return f.model_copy(update={"riser": info})


def _riser_sheet():
    return sheet("P1.1", views=[view(1), view(2, "riser")])


def _vertical(t) -> dict:
    out: dict = defaultdict(float)
    for line in t.lines:
        if line.item_type == "riser":
            out[(line.system, line.size_in)] += line.quantity
    return dict(out)


def test_heights_come_from_settings_then_notes_then_the_rough_in_table():
    s = _riser_sheet()
    fits = [_drop(s.id, "overhead", "fixture:lavatory:supply:LV", chain=0),
            _drop(s.id, "overhead", "aff:4:DCV", chain=1),
            _drop(s.id, "overhead", "fixture:lavatory:supply:LV", chain=2, length_ft=3.0)]
    t = build_takeoff("p", [s], [], fits, [], settings())  # defaults: 10'-0" piping, LV 1'-9"
    assert _vertical(t) == {("CW", 0.5): pytest.approx(8.25 + 6.0 + 3.0)}
    line = next(x for x in t.lines if x.item_type == "riser")
    assert "height assumed" in line.basis and "LV supply 1'-9\"" in line.basis and "DCV 4'-0\" AFF" in line.basis
    assert any("assumed heights" in w for w in t.warnings)
    vh = VerticalHeights(piping_elevation_ft=12.0, rough_in=[RoughIn(fixture_type="lavatory", supply_ft=2.0)])
    t = build_takeoff("p", [s], [], fits, [], settings(vertical_heights=vh))
    assert _vertical(t) == {("CW", 0.5): pytest.approx(10.0 + 8.0 + 3.0)}  # the AFF note still wins
    assert not any("assumed heights" in w for w in t.warnings)
    assert "height assumed" not in next(x for x in t.lines if x.item_type == "riser").basis


def test_a_receptor_rim_from_settings_clears_height_assumed():
    """A condensate drop down a wall to a mop sink: the rim height entered in Settings replaces the
    built-in one and the piece is no longer "height assumed"."""
    s = _riser_sheet()
    fits = [_drop(s.id, "overhead", "fixture:mop_sink:receptor:MS", system="CD", size=0.75)]
    t = build_takeoff("p", [s], [], fits, [], settings(vertical_heights=VerticalHeights(piping_elevation_ft=10.0)))
    line = next(x for x in t.lines if x.item_type == "riser")
    assert line.quantity == pytest.approx(9.0) and "height assumed" in line.basis and "rim 1'-0\"" in line.basis
    assert any("receptor rim heights" in w for w in t.warnings)
    vh = VerticalHeights(piping_elevation_ft=10.0, rough_in=[RoughIn(fixture_type="mop_sink", rim_ft=1.5)])
    t = build_takeoff("p", [s], [], fits, [], settings(vertical_heights=vh))
    line = next(x for x in t.lines if x.item_type == "riser")
    assert line.quantity == pytest.approx(8.5) and "height assumed" not in line.basis and "rim 1'-6\"" in line.basis
    assert not any("assumed heights" in w for w in t.warnings)


def test_assumed_heights_warning_names_only_the_pieces_that_assumed_one():
    """A drop whose length the estimator entered assumes nothing: its sheet leaves the warning. A
    keyed-note drop (no span on a diagram) is called a keyed note, not a riser diagram."""
    diagram, plan = _riser_sheet(), sheet("P1.0A")
    note = _drop(plan.id, "overhead", "fixture:mop_sink:receptor:MS", system="CD", size=0.75, view_id=1)
    note = note.model_copy(update={"riser": note.riser.model_copy(update={"span": None})})
    fits = [_drop(diagram.id, "overhead", "fixture:lavatory:supply:LV", chain=0), note]
    t = build_takeoff("p", [diagram, plan], [], fits, [], settings())
    warning = next(w for w in t.warnings if "assumed heights" in w)
    assert warning.startswith("Vertical pipe from the riser diagram on P1.1 and the keyed note on P1.0A uses")
    entered = note.model_copy(update={"riser": note.riser.model_copy(update={"length_ft": 9.0})})
    t = build_takeoff("p", [diagram, plan], [], [fits[0], entered], [], settings())
    warning = next(w for w in t.warnings if "assumed heights" in w)
    assert warning.startswith("Vertical pipe from the riser diagram on P1.1 uses") and "P1.0A" not in warning
    assert "rough-in table" in warning and "rim" not in warning.split("(")[1].split(")")[0]
    t = build_takeoff("p", [diagram, plan], [], [entered], [], settings())
    assert not any("assumed heights" in w for w in t.warnings)


def test_riser_report_includes_the_diagrams_vertical_pipe():
    """Settings > Vertical pipe summarises the same vertical pipe the takeoff counts: on a
    single-storey job that is the riser diagrams' pieces, not floor-to-floor risers."""
    s = _riser_sheet()
    fits = [_drop(s.id, "overhead", "fixture:lavatory:supply:LV", chain=0),
            _drop(s.id, "overhead", "aff:4:DCV", chain=1)]
    t = build_takeoff("p", [s], [], fits, [], settings())
    rep = vertical.riser_report([s], fits, settings())
    assert rep.total_vertical_ft == 0 and rep.diagram_pieces == 2 and rep.diagram_heights_assumed
    assert rep.diagram_vertical_ft == pytest.approx(sum(_vertical(t).values())) == pytest.approx(8.25 + 6.0)
    multi = settings(levels=[LevelSetting(name="LEVEL 1", elevation_ft=0), LevelSetting(name="LEVEL 2", elevation_ft=14)])
    assert vertical.riser_report([s], fits, multi).diagram_vertical_ft == 0


def test_diagram_pipe_counted_as_vertical_is_not_called_without_length():
    """The checklist does not say a riser diagram's pipes "have no length" while the same diagram
    gives the job's vertical pipe; a diagram nothing is read from still says so."""
    s = _riser_sheet()
    nts = [pipe(s.id, None, "CW", 0.5, view_id=2) for _ in range(3)]
    fits = [_drop(s.id, "overhead", "fixture:lavatory:supply:LV")]
    t = build_takeoff("p", [s], nts, fits, [], settings())
    assert _vertical(t) and not any("not-to-scale views" in w for w in t.warnings)
    t = build_takeoff("p", [s], nts, [], [], settings())
    assert "P1.1: 3 pipes are in not-to-scale views (risers, details) and have no length." in t.warnings


def test_settings_offer_every_height_the_takeoff_can_assume():
    """Each built-in rough-in height and default has a field in Settings > Vertical pipe
    (frontend/src/api/typesRisers.ts mirrors them), so "height assumed" can always be cleared."""
    import re
    from pathlib import Path

    ts = Path(__file__).resolve().parents[2] / "frontend" / "src" / "api" / "typesRisers.ts"
    if not ts.exists():
        pytest.skip("no frontend checkout")
    text = ts.read_text(encoding="utf-8")
    found = list(re.finditer(
        r"fixture_type: '(?P<t>\w+)',\s*name: '[^']*',\s*supply: (?P<s>[\d.]+|null),\s*drain: (?P<d>[\d.]+|null),"
        r"\s*rim: (?P<r>[\d.]+|null)", text))
    rows = {m["t"]: (m["s"], m["d"]) for m in found}
    rims = {m["t"]: float(m["r"]) for m in found if m["r"] != "null"}
    assert rims == {k: float(v) for k, v in vertical_drops.RECEPTOR.items()}  # receptor rims, so a drop to one clears
    for ftype, (supply, drain) in vertical_drops.ROUGH_IN.items():
        numeric = [v for v in (supply, drain) if isinstance(v, (int, float))]
        if not numeric:
            continue  # on the overhead piping, or a floor outlet: no rough-in height of its own
        assert ftype in rows, ftype
        assert [float(rows[ftype][0]) if rows[ftype][0] != "null" else None,
                float(rows[ftype][1]) if rows[ftype][1] != "null" else None] == [
            float(v) if isinstance(v, (int, float)) else None for v in (supply, drain)], ftype
    defaults = text.split("VERTICAL_DEFAULTS = {")[1].split("}")[0]
    for name, value in vertical_drops.DEFAULTS.items():
        assert re.search(rf"{name}: {value:g}\b", defaults), name
    form = (ts.parents[1] / "features" / "settings" / "SingleStoreyHeights.tsx").read_text(encoding="utf-8")
    for name in vertical_drops.DEFAULTS:
        assert f"key: '{name}'" in form, name


def test_a_stack_is_never_longer_than_the_heights_it_runs_between():
    """A water closet drawn joining the stack above the floor ellipse joins it at the floor."""
    s = _riser_sheet()
    kw = dict(system="SAN", size=4.0, chain=0)
    fits = [_drop(s.id, "overhead", "fixture:water_closet:drain:WC", order=0, y=(10, 30), **kw),
            _drop(s.id, "fixture:water_closet:drain:WC", "floor", order=1, y=(30, 40), **kw),
            _drop(s.id, "floor", "below_slab", order=2, y=(40, 50), **kw)]
    t = build_takeoff("p", [s], [], fits, [], settings())
    assert _vertical(t) == {("SAN", 4.0): pytest.approx(10.0 + 2.0)}


def test_vtr_and_riser_only_fittings():
    s = _riser_sheet()
    kw = dict(system="VENT", size=2.0, chain=0)
    fits = [_drop(s.id, "roof", "overhead", order=0, y=(10, 20), vtr=3.0, roof=True, **kw),
            _drop(s.id, "overhead", "floor", order=1, y=(20, 40), **kw),
            _drop(s.id, "floor", "below_slab", order=2, y=(40, 50), **kw),
            fitting(s.id, "tee", "VENT", 2.0, x=100.0, y=10.0, view_id=2),  # the top: shown on the roof plan
            fitting(s.id, "tee", "VENT", 2.0, x=100.0, y=20.0, view_id=2),  # the header tee: shown on the plan
            fitting(s.id, "tee", "VENT", 2.0, x=100.0, y=30.0, view_id=2),  # a cleanout tee: riser only
            fitting(s.id, "elbow_90", "SAN", 4.0, x=100.4, y=50.0, view_id=2),  # the stack base: riser only
            fitting(s.id, "cross", "VENT", 2.0, x=100.0, y=26.0, view_id=2),  # a pipe crossing it
            fitting(s.id, "elbow_90", "CW", 0.5, x=140.0, y=30.0, view_id=2)]  # another line
    t = build_takeoff("p", [s], [], fits, [], settings())
    vtr = [x for x in t.lines if x.item_type == "vtr"]
    assert len(vtr) == 1 and vtr[0].quantity == 1 and vtr[0].size_in == 3.0
    riser_only = [x for x in t.lines if x.basis == vertical_drops.FITTING_BASIS]
    assert sorted((x.item_type, x.quantity) for x in riser_only) == [("elbow_90", 1.0), ("tee", 1.0)]
    # named and given a material like plan fittings: drainage fittings by flow, the vertical pipe's material
    vent = next(x for x in t.lines if x.item_type == "riser" and x.system == "VENT")
    tee = next(x for x in riser_only if x.item_type == "tee")
    assert tee.description == '2" Sanitary tee — Vent, vertical' and tee.material and tee.material == vent.material
    bend = next(x for x in riser_only if x.item_type == "elbow_90")
    assert bend.description == '4" 1/4 bend — Sanitary / Waste, vertical' and bend.material
    assert _vertical(t) == {("VENT", 2.0): pytest.approx(7.0 + 10.0 + 2.0)}
    assert tee.unit_cost is None and tee.extended_cost is None
    # priced like plan fittings: the project's unit cost of the fitting type
    t = build_takeoff("p", [s], [], fits, [], settings(fitting_unit_cost={"tee": 12.5}))
    tee = next(x for x in t.lines if x.basis == vertical_drops.FITTING_BASIS and x.item_type == "tee")
    assert tee.unit_cost == 12.5 and tee.extended_cost == 12.5


def test_multi_storey_jobs_leave_the_diagram_pieces_out():
    s = _riser_sheet()
    fits = [_drop(s.id, "overhead", "fixture:lavatory:supply:LV")]
    t = build_takeoff("p", [s], [], fits, [], settings(levels=[LevelSetting(name="LEVEL 1", elevation_ft=0),
                                                                  LevelSetting(name="LEVEL 2", elevation_ft=14)]))
    assert not _vertical(t)
    assert any("more than one floor level" in w for w in t.warnings)


@pytest.mark.parametrize("extra", [
    dict(levels=[LevelSetting(name="LEVEL 1", elevation_ft=0), LevelSetting(name="ROOF", elevation_ft=16)]),
    dict(typical_floor_height_ft=14.0),
])
def test_one_level_and_the_roof_count_the_vtr_stack_once(extra):
    """A single-storey job naming its one level (FIRST FLOOR PLAN) with a roof elevation or a
    typical floor height: the plan's VTR riser mark measures LEVEL 1 to ROOF, the diagram the same
    stack. The diagram carries it; the floor-to-floor run is not added again."""
    s = sheet("P1.1", views=[view(1), view(2, "riser")], title="FIRST FLOOR PLUMBING PLAN")
    kw = dict(system="VENT", size=3.0, chain=0)
    plan_vtr = fitting(s.id, "riser", "VENT", 3.0, x=300.0, y=300.0, view_id=1).model_copy(update={
        "riser": RiserInfo(kind="turn", roof=True, direction="up", level="LEVEL 1", note='3"VTR')})
    fits = [_drop(s.id, "roof", "overhead", order=0, y=(10, 20), vtr=3.0, roof=True, **kw),
            _drop(s.id, "overhead", "below_slab", order=1, y=(20, 50), **kw), plan_vtr]
    t = build_takeoff("p", [s], [], fits, [], settings(**extra))
    assert _vertical(t) == {("VENT", 3.0): pytest.approx(7.0 + 12.0)}
    assert any("riser diagrams give its vertical pipe" in w for w in t.warnings)
    report = vertical.riser_report([s], fits, settings(**extra))
    assert report.runs and not any(r.counted for r in report.runs)
    # a length the estimator entered on the plan mark still counts
    entered = plan_vtr.model_copy(update={"riser": plan_vtr.riser.model_copy(update={"length_ft": 5.0})})
    t = build_takeoff("p", [s], [], fits[:2] + [entered], [], settings(**extra))
    assert _vertical(t) == {("VENT", 3.0): pytest.approx(7.0 + 12.0 + 5.0)}


def test_missing_vertical_pipe_is_reported():
    s = _riser_sheet()
    stack = pipe(s.id, None, "SAN", 4.0, view_id=2, points=((300.0, 100.0), (300.0, 160.0)))
    t = build_takeoff("p", [s], [stack], [], [], settings())
    assert any("no vertical pipe could be read from the riser diagram" in w for w in t.warnings)


# ----------------------------------------------------------------------------- the synthetic variants

@pytest.fixture(scope="module")
def single_runs(tmp_path_factory):
    """set_single and its control through the real pipeline (API), takeoffs with the default
    heights and with the job's heights entered."""
    from fastapi.testclient import TestClient

    from app import jobs
    from app.main import create_app
    from e2e_helpers import run_document

    data = tmp_path_factory.mktemp("iso-risers")
    env = {"DATA_DIR": str(data), "DATABASE_URL": f"sqlite:///{data}/app.db", "LLM_DISABLED": "1",
           "ANTHROPIC_API_KEY": "", "FRONTEND_DIST": str(data / "no-dist")}
    out = {}
    with pytest.MonkeyPatch.context() as mp:
        for k, v in env.items():
            mp.setenv(k, v)
        with TestClient(create_app()) as client:
            for name, variant in iso_nts.variants().items():
                if variant.opts.outlined:
                    continue  # tests/test_iso_risers_slow.py
                pdf, truth = render_variant(variant)
                path = data / f"{name}.pdf"
                path.write_bytes(pdf)
                run = run_document(client, path, name)
                st = client.get(f"/api/projects/{run.project_id}/settings").json()
                st["vertical_heights"] = job_heights()
                assert client.put(f"/api/projects/{run.project_id}/settings", json=st).status_code == 200
                job = client.get(f"/api/projects/{run.project_id}/takeoff").json()
                out[name] = (truth, run, job)
        jobs.wait_all(30)
        jobs.shutdown(wait=True)
    return out


def job_heights() -> dict:
    return {**iso_nts.JOB, "rough_in": [{"fixture_type": k, "supply_ft": v[0], "drain_ft": v[1]}
                                        for k, v in iso_nts.ROUGH_IN.items()]}


def by_system_size(takeoff: dict) -> dict:
    out: dict = defaultdict(float)
    for line in takeoff["lines"]:
        if line["item_type"] == "riser":
            out[f"{line['system']}|{(line['size_in'] or 0):g}"] += line["quantity"]
    return {k: round(v, 2) for k, v in sorted(out.items())}


def truth_of(truth: dict) -> dict:
    return next(p for p in truth["pages"] if p["sheet_number"] == "P1.1")["extra"]["single_storey"]


@pytest.mark.parametrize("name", ["set_single", "set_single_long"])
def test_vertical_pipe_equals_the_truth_once_the_heights_are_entered(single_runs, name):
    truth, run, job = single_runs[name]
    want = {k: round(v, 2) for k, v in truth_of(truth)["vertical_lf_by_system_size"].items()}
    assert by_system_size(job) == want
    assert sum(line["quantity"] for line in job["lines"] if line["item_type"] == "vtr") == truth_of(truth)["vtr_count"]
    assert sum(line["quantity"] for line in job["lines"] if line.get("basis") == vertical_drops.FITTING_BASIS) > 0
    # with the default heights: the same pieces, each flagged until the heights are entered
    default = by_system_size(run.takeoff)
    assert set(default) == set(want)
    assert all("height assumed" in line["basis"] for line in run.takeoff["lines"] if line["item_type"] == "riser")
    assert any("assumed heights" in w for w in run.takeoff["warnings"])


def test_the_drawn_length_changes_nothing(single_runs):
    """The control: every drop drawn 5/3 as long gives the same vertical pipe."""
    a, b = single_runs["set_single"], single_runs["set_single_long"]
    assert by_system_size(a[2]) == by_system_size(b[2])
    assert by_system_size(a[1].takeoff) == by_system_size(b[1].takeoff)


def test_basic_set_diagrams_read_as_drops():
    """set_basic's isometric diagrams (drawn in proportion, no floor ellipses, a VTR label on the
    stack): every water drop ends at its fixture's tag, the VTR stack goes through the roof."""
    from extended_helpers import analyze_set

    _, analyses = analyze_set("set_basic")
    drops = [f for f in analyses["P1.1"].fittings if f.type == "riser" and f.meta["riser"]["kind"] == "drop"]
    water = [f.meta["riser"] for f in drops if f.system in ("CW", "HW")]
    assert len(water) >= 8 and all(r["top"] == "overhead" for r in water)
    assert sum(1 for r in water if r["bottom"].startswith("fixture:")) >= 7
    assert sum(1 for f in drops if f.meta["riser"].get("vtr")) == 1


def test_down_wall_note_gives_a_drop():
    page = _page(texts=[("PLUMBING PLAN NOTES:", (800, 100, 860, 105)),
                        ("1. ROUTE WATER HEATER RELIEF PIPE DOWN WALL AND TERMINATE INTO JANITOR'S SINK.",
                         (800, 110, 960, 113))])
    drops = iso_risers.find_note_drops(page, [])
    assert len(drops) == 1
    r = drops[0].meta["riser"]
    assert (drops[0].system, r["top"], r["bottom"]) == ("ID", "fixture:water_heater:supply", "fixture:mop_sink:receptor")


_ = io
