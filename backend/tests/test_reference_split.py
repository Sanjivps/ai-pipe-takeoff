"""Reference-only views done right: pipe drawn across an enlarged-plan callout boundary is
split on the boundary (the part outside counts, the part inside is reference only), the
callout boundary sits on its drawn outline, dimension strings never become pipe, and the
full-stack scoring leaves reference-only items out exactly like the takeoff does.
"""
from __future__ import annotations

import math

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import jobs
from app.main import create_app
from app.pipeline import pipe_styles
from app.pipeline.pipe_network import _rect_crossings, detect_pipes
from app.pipeline.scale_views import _snap_to_outline
from app.pipeline.types import Legend, LegendLineType, ScaleInfo, View
from tests.pipe_helpers import GENERATED, PageBuilder, label, plan_view, style_key

CW = style_key(0.7, "#1f3fbf")
SAN = style_key(1.4)
DIM = style_key(0.25, "#7a7a7a")
CALLOUT = (100.0, 100.0, 400.0, 400.0)


def _length(points) -> float:
    return sum(math.dist(points[i], points[i + 1]) for i in range(len(points) - 1))


def _views() -> list[View]:
    ref = View(0, CALLOUT, "Enlarged plan area (see P1.1)", None, "plan", ScaleInfo(pts_per_ft=18.0, source="text"),
               reference={"kind": "enlarged", "sheet": "P1.1", "view": None, "items": "all", "note": "see P1.1"})
    return [ref, plan_view(vid=1)]


def test_rect_crossings():
    assert _rect_crossings((0, 50), (200, 50), (100, 0, 300, 100)) == [pytest.approx(0.5)]
    assert sorted(_rect_crossings((0, 50), (400, 50), (100, 0, 300, 100))) == [pytest.approx(0.25),
                                                                              pytest.approx(0.75)]
    assert _rect_crossings((100, 20), (100, 80), (100, 0, 300, 100)) == []  # along an edge
    assert _rect_crossings((0, 200), (400, 200), (100, 0, 300, 100)) == []  # misses the box


def test_pipe_across_the_callout_boundary_is_split_on_it():
    pb = PageBuilder()
    # an L-shaped run that starts inside the callout and leaves it through the right edge
    pb.add_polyline([(200, 200), (200, 300), (700, 300)], CW)
    pb.add_line((900, 600), (1100, 600), CW)  # a run nowhere near the callout stays whole
    labels = [label(pb, '2"CW', (550, 294.4)), label(pb, '2"CW', (1000, 594.4))]
    res = detect_pipes(pb.page(), labels, _views())
    by_view: dict = {}
    for p in res.pipes:
        by_view.setdefault(p.view_id, []).append(p)
    inside, outside = by_view[0], by_view[1]
    assert len(inside) == 1 and _length(inside[0].points) == pytest.approx(300.0, abs=0.01)
    assert inside[0].points[-1] == pytest.approx((400.0, 300.0))
    assert sorted(round(_length(p.points), 2) for p in outside) == [200.0, 300.0]
    for p in res.pipes:  # both pieces keep the run's attributes
        assert (p.system, p.size_in) == ("CW", 2.0) and p.label_ids
    elbow = next(f for f in res.fittings if f.type == "elbow_90")
    assert elbow.view_id == 0  # the fitting inside the callout is reference only


def test_pipe_end_overshooting_the_callout_outline_stays_outside():
    pb = PageBuilder()
    pb.add_line((394.6, 300), (900, 300), CW)  # dead end 5.4 pt (0.3 ft) past the outline
    pb.add_line((300, 200), (300, 380), CW)  # inside piping (not connected)
    pb.add_line((410, 380), (380, 380), CW)  # crosses into the callout by 20 pt, ends there
    labels = [label(pb, '2"CW', (700, 294.4)), label(pb, '1"CW', (305.6, 250), angle=90)]
    # the unlabelled 30 pt stub is pipe on the pen's own evidence: the legend names the CW pen
    legend = Legend(line_types=[LegendLineType("CW", "DOMESTIC COLD WATER", (0, 0, 1, 1), CW)])
    res = detect_pipes(pb.page(), labels, _views(), legend)
    main = next(p for p in res.pipes if abs(p.points[0][1] - 300) < 0.1)
    assert main.view_id == 1 and _length(main.points) == pytest.approx(505.4, abs=0.01)
    short = sorted((p for p in res.pipes if abs(p.points[0][1] - 380) < 0.1), key=lambda p: p.view_id)
    assert [round(_length(p.points), 2) for p in short] == [20.0, 10.0]  # > 1 ft inside: split


def test_run_along_the_callout_edge_is_not_cut():
    """A line hugging the callout edge inside it (the outline itself traced on a scan) keeps
    one view for the whole run instead of leaving its overhangs counted."""
    pb = PageBuilder()
    pb.add_line((397.0, 60), (397.0, 410), CW)
    labels = [label(pb, '2"CW', (391.4, 250), angle=90)]
    res = detect_pipes(pb.page(), labels, _views())
    assert len(res.pipes) == 1 and res.pipes[0].view_id == 0


def test_run_grazing_a_callout_corner_is_not_cut_into_slivers():
    pb = PageBuilder()
    pb.add_line((399.6, 50), (399.6, 700), CW)  # runs just inside the right edge... then past the box
    labels = [label(pb, '2"CW', (405.2, 600), angle=90)]
    res = detect_pipes(pb.page(), labels, _views())
    assert sum(_length(p.points) for p in res.pipes) == pytest.approx(650.0, abs=0.01)
    assert all(_length(p.points) > 1.0 for p in res.pipes)


def test_callout_band_snaps_to_its_drawn_outline():
    x0, y0, x1, y1 = 163.8, 173.8, 633.6, 503.2
    segs = []
    for t in np.arange(y0, y1, 7.0):  # dashed verticals
        segs += [(x0, t, x0, min(t + 4, y1)), (x1, t, x1, min(t + 4, y1))]
    for t in np.arange(x0, x1, 7.0):  # dashed horizontals
        segs += [(t, y0, min(t + 4, x1), y0), (t, y1, min(t + 4, x1), y1)]
    xy = np.asarray(segs, dtype=float)
    snapped = _snap_to_outline((166.5, 175.5, 631.5, 501.0), xy, 4.5)
    assert snapped == pytest.approx((x0, y0, x1, y1), abs=0.01)
    # an edge with no outline stroke nearby (inner edge of an L-shaped outline) stays put
    assert _snap_to_outline((166.5, 175.5, 560.0, 501.0), xy, 4.5)[2] == 560.0


def _dimension_page(with_feet_inch: bool = True) -> tuple[PageBuilder, list]:
    pb = PageBuilder()
    pb.add_line((100, 100), (1100, 100), DIM)  # chained dimension string with ticks
    for x in (100, 600, 1100):
        pb.add_line((x, 94), (x, 106), DIM)
        pb.add_line((x - 3.5, 103.5), (x + 3.5, 96.5), DIM)
    if with_feet_inch:
        for x in (350, 850):
            pb.add_text("27'-9\"", (x, 95.5))
    # real piping elsewhere: a labelled cold water main and branch
    pb.add_line((100, 500), (1100, 500), CW)
    pb.add_line((600, 500), (600, 300), CW)
    labels = [label(pb, '2"CW', (300, 494.4)), label(pb, '2"CW', (900, 494.4)),
              label(pb, '1"CW', (605.6, 400), angle=90),
              label(pb, '4"S', (200, 101))]  # a riser note written across the dimension line
    return pb, labels


def test_a_pipe_label_on_a_dimension_string_does_not_make_it_pipe():
    pb, labels = _dimension_page()
    res = detect_pipes(pb.page(), labels, [plan_view()])
    assert not [p for p in res.pipes if all(abs(y - 100) < 7 for _x, y in p.points)], \
        [(p.system, p.points) for p in res.pipes]
    assert any(p.system == "CW" for p in res.pipes)


def test_dimension_fraction_needs_feet_inch_text_along_the_line():
    pb, _labels = _dimension_page()
    page = pb.page()
    keys = sorted(page.styles)
    idx = {k: i for i, k in enumerate(keys)}
    xy = np.asarray([(s.x1, s.y1, s.x2, s.y2) for s in page.segments], dtype=float)
    st = np.asarray([idx[s.style] for s in page.segments])
    f = pipe_styles._dimension_fraction(page, xy, st, len(keys), 7.0)
    assert f[idx[DIM]] > 0.9 and f[idx[CW]] == 0.0
    pb2, _ = _dimension_page(with_feet_inch=False)
    page2 = pb2.page()
    f2 = pipe_styles._dimension_fraction(page2, xy, st, len(keys), 7.0)
    assert not f2.any()


# ============================================================ full stack (set_extended)

@pytest.fixture(scope="module")
def extended_run(tmp_path_factory):
    if not (GENERATED / "set_extended.pdf").is_file():
        pytest.skip("set_extended not generated")
    from e2e_helpers import run_document

    data = tmp_path_factory.mktemp("refsplit-data")
    env = {"DATA_DIR": str(data), "DATABASE_URL": f"sqlite:///{data}/app.db", "LLM_DISABLED": "1",
           "ANTHROPIC_API_KEY": "", "FRONTEND_DIST": str(data / "no-dist")}
    with pytest.MonkeyPatch.context() as mp:
        for k, v in env.items():
            mp.setenv(k, v)
        with TestClient(create_app()) as c:
            run = run_document(c, GENERATED / "set_extended.pdf", "set_extended")
        jobs.wait_all(30)
        jobs.shutdown(wait=True)
    return run


def test_set_extended_counts_the_level_plans_outside_the_callouts(extended_run):
    from e2e_helpers import score_document

    score = score_document(extended_run)
    t = score.totals
    assert abs(t["lf_err"]) <= 0.005, t
    assert t["recall"] >= 0.99 and t["fp_ratio"] <= 0.01, t
    assert t["fixture_precision"] == 1.0 and t["fixture_recall"] == 1.0, t
    assert t["fittings_det_total"] == t["fittings_truth_total"], t
    level = {m["sheet"]: m for m in score.sheets if m["sheet"] in ("P1.0", "P1.2")}
    for m in level.values():  # the callout's own items are there, but not counted
        assert m["reference_items"]["pipes"] > 0 and m["reference_items"]["fittings"] > 0, m["reference_items"]
    assert level["P1.0"]["reference_items"]["fixtures"] > 0
    tk = score.takeoff
    assert abs(tk["lf_err"]) <= 0.005, tk
    for system, lf in tk["truth_by_system"].items():
        assert tk["takeoff_by_system"].get(system, 0.0) == pytest.approx(lf, rel=0.01, abs=0.2), system
    assert tk["takeoff_fixtures"] == tk["truth_fixtures"]  # tagged valves are not fixtures too
    # in-line cleanouts are counted once, as fixtures (truth: fixture=true), never as components
    assert not [ln for ln in extended_run.takeoff["lines"]
                if ln["category"] == "fitting" and ln.get("item_type") == "cleanout"]


def test_sheet_and_project_pipe_ft_follow_the_takeoff_rule(extended_run):
    """The project header / list ('Plan pipe') and the sheet cards report the plan pipe the
    takeoff counts: reference-only enlarged-area pipe goes to ``reference_pipe_ft``."""
    tk = extended_run.takeoff
    plan = [ln for ln in tk["lines"] if ln["category"] == "pipe" and not ln["existing"] and not ln.get("basis")]
    risers = [ln for ln in tk["lines"] if ln["category"] == "pipe" and not ln["existing"] and ln.get("basis")]
    assert risers, "set_extended has computed riser pipe"
    plan_ft = sum(ln["quantity"] for ln in plan)
    stats = extended_run.project["stats"]
    assert stats["total_pipe_ft"] == pytest.approx(plan_ft, abs=0.05)
    assert stats["reference_pipe_ft"] > 100  # the enlarged-area pipe on P1.0 and P1.2
    by_sheet: dict[str, float] = {}
    for ln in tk["lines"]:
        if ln["category"] == "pipe" and not ln["existing"]:
            for label, lf in ln["by_sheet"].items():
                by_sheet[label] = by_sheet.get(label, 0.0) + (0.0 if ln.get("basis") else lf)
    refs = {}
    for s in extended_run.sheets:
        if not s["included"]:
            continue
        label = s["sheet_number"]
        assert s["counts"]["pipe_ft"] == pytest.approx(by_sheet.get(label, 0.0), abs=0.05), label
        # the sheet endpoint agrees with the list
        detail = extended_run.details[s["id"]]["sheet"]["counts"]
        assert detail["pipe_ft"] == pytest.approx(s["counts"]["pipe_ft"], abs=0.01), label
        assert detail["reference_pipe_ft"] == pytest.approx(s["counts"]["reference_pipe_ft"], abs=0.01), label
        refs[label] = s["counts"]["reference_pipe_ft"]
    assert refs["P1.0"] > 0 and refs["P1.2"] > 0 and refs["P1.1"] == 0, refs
    assert sum(refs.values()) == pytest.approx(stats["reference_pipe_ft"], abs=0.05)


def test_sheet_cards_split_reference_fixtures_so_they_add_up_to_the_takeoff(extended_run):
    """The counted fixtures on the sheet cards (fixtures minus those shown for reference and
    counted on another sheet) add up to the takeoff's fixture count."""
    tk = extended_run.takeoff
    takeoff_fixtures = sum(ln["quantity"] for ln in tk["lines"] if ln["category"] == "fixture")
    counted, refs = 0, {}
    for s in extended_run.sheets:
        if not s["included"]:
            continue
        c = s["counts"]
        assert 0 <= c["reference_fixtures"] <= c["fixtures"], s["sheet_number"]
        assert extended_run.details[s["id"]]["sheet"]["counts"]["reference_fixtures"] == c["reference_fixtures"]
        counted += c["fixtures"] - c["reference_fixtures"]
        refs[s["sheet_number"]] = c["reference_fixtures"]
    assert refs["P1.2"] > 0, refs
    assert counted == takeoff_fixtures, (counted, takeoff_fixtures, refs)


def test_callout_pieces_end_on_the_drawn_boundary(extended_run):
    """The pipe that leaves the restroom core on P1.0 is cut where the dashed callout is
    drawn (truth: x = 633.6 pt), not on the coarse grid box a couple of points inside."""
    sheet = next(s for s in extended_run.sheets if s["sheet_number"] == "P1.0")
    ref = next(v for v in sheet["views"] if v.get("reference"))
    assert ref["bbox"][2] == pytest.approx(633.6, abs=0.3)
    pipes = extended_run.details[sheet["id"]]["pipes"]
    cuts = [p for p in pipes if p["system"] == "SAN" and p["size_in"] == 4.0]
    inside = [p for p in cuts if p["view_id"] == ref["id"]]
    assert inside and inside[0]["length_ft"] == pytest.approx(28.0, abs=0.05)
