"""Regression tests for the real-drawing fixes (views, references, reduced prints,
ductwork, legend symbols) on synthetic look-alikes of the client's set.

The real-set checks themselves live in ``test_realset.py`` (they skip without
``samples/``); these tests reproduce each convention with made-up geometry.
"""
from __future__ import annotations

import math

import pytest

from app.pipeline import scale_views as sv
from app.pipeline.pipe_network import detect_pipes
from app.pipeline.labels import find_pipe_labels
from app.pipeline.sheet_meta import text_lines
from app.pipeline.types import PageData, PipelineSettings, ScaleInfo, TextSpan, View

from realacc_helpers import (
    callout_sheet,
    find_view,
    partial_plans_sheet,
    plan_with_untitled_riser,
    reduced_print_plan,
)
from sheet_meta_helpers import ARCH_D


# =============================================================================
# View titles and side-by-side plans
# =============================================================================

def test_bubble_number_does_not_swallow_the_view_title():
    page = partial_plans_sheet()
    lines = [L.text for L in text_lines(page)]
    assert "PARTIAL WATER PLUMBING PLAN" in lines and "2" in lines  # not "2 PARTIAL WATER ..."
    views = sv.detect_views(page)
    titles = {v.title for v in views}
    assert {"PARTIAL WATER PLUMBING PLAN", "PARTIAL WASTE & VENT PLUMBING PLAN"} <= titles
    assert find_view(views, "PARTIAL WATER").number == "2"


def test_side_by_side_plans_tied_by_a_grid_line_are_split():
    views = sv.detect_views(partial_plans_sheet())
    water, waste = find_view(views, "PARTIAL WATER"), find_view(views, "PARTIAL WASTE")
    assert water.bbox[2] < 600 and waste.bbox[0] > 310  # each plan stops between the two restrooms
    assert water.bbox[0] <= 150 and waste.bbox[2] >= 760
    risers = [v for v in views if v.kind == "riser"]
    assert len(risers) == 2 and all(v.scale.nts for v in risers)


# =============================================================================
# Two plans of the same rooms (convention b)
# =============================================================================

def test_water_and_waste_partial_plans_count_fixtures_once():
    views = sv.detect_views(partial_plans_sheet())
    water, waste = find_view(views, "PARTIAL WATER"), find_view(views, "PARTIAL WASTE")
    assert water.reference is None
    ref = waste.reference
    assert ref["kind"] == "duplicate" and ref["view"] == water.id and ref["items"] == "fixtures"
    assert {"WC", "LV", "FD", "JS", "WH"} <= set(ref["tags"]) and "WCO" not in ref["tags"]
    assert "same rooms" in ref["note"] and "Pipe is counted on both plans" in ref["note"]


def test_two_levels_with_the_same_layout_both_count():
    views = sv.detect_views(partial_plans_sheet("ENLARGED PLAN - LEVEL 1", "ENLARGED PLAN - LEVEL 2"))
    assert all(v.reference is None for v in views)


def test_same_plan_drawn_twice_repeats_everything():
    views = sv.detect_views(partial_plans_sheet("ENLARGED RESTROOM PLAN", "ENLARGED RESTROOM PLAN"))
    refs = [v.reference for v in views if v.reference]
    assert len(refs) == 1 and refs[0]["items"] == "all" and refs[0]["tags"] is None


def test_reference_note_becomes_a_sheet_warning():
    page = partial_plans_sheet()
    views = sv.detect_views(page)
    res = detect_pipes(page, find_pipe_labels(page), views, None, PipelineSettings())
    assert any("shows the same rooms" in w for w in res.warnings)


# =============================================================================
# Isometric riser diagrams sharing a plan's region
# =============================================================================

def test_untitled_isometric_riser_inside_a_plan_becomes_an_nts_view():
    page = plan_with_untitled_riser()
    views = sv.detect_views(page)
    plan = find_view(views, "PLUMBING PLAN")
    risers = [v for v in views if v.kind == "riser"]
    assert len(risers) == 1
    r = risers[0]
    assert r.scale.nts and r.scale.pts_per_ft is None and "isometric" in (r.scale.warning or "")
    assert r.bbox[0] >= 1500 and r.bbox[1] >= 600  # just the riser, not the plan
    assert views.index(r) < views.index(plan)  # most specific first
    # its pipe is assigned to the NTS view, never measured as plan length
    res = detect_pipes(page, [], views, None, PipelineSettings(style_overrides={"w1.00|#000000||": "CW"}))
    in_riser = [p for p in res.pipes if p.view_id == r.id]
    assert in_riser and all(p.view_id != plan.id for p in in_riser)


def test_single_direction_hatching_is_not_an_iso_diagram():
    from sheet_meta_helpers import PageBuilder

    pb = PageBuilder()
    pb.right_title_block("P1.0", ["PLUMBING PLAN"])
    for k in range(60):  # 30 degree hatch lines
        x = 200 + 12 * k
        pb.line(x, 900, x + 60 * math.cos(math.radians(30)), 900 - 60 * math.sin(math.radians(30)), width=0.25)
    pb.line(150, 300, 1450, 300, width=1.0)
    pb.view_title(150, 1500, "1", "PLUMBING PLAN", "SCALE: 1/4\" = 1'-0\"")
    assert [v.kind for v in sv.detect_views(pb.build())] == ["plan"]


# =============================================================================
# Enlarged-plan callouts (convention a)
# =============================================================================

@pytest.mark.parametrize("kw", [{}, {"dashed_fill": True}, {"bubble": False, "text_inside": True}])
def test_enlarged_plan_callout_becomes_a_reference_view(kw):
    views = sv.detect_views(callout_sheet(**kw))
    refs = [v for v in views if v.reference]
    assert refs, [(v.title, v.bbox) for v in views]
    for v in refs:
        assert v.reference["kind"] == "enlarged" and v.reference["sheet"] == "P1.1"
        assert v.reference["items"] == "all" and "drawn enlarged on sheet P1.1" in v.reference["note"]
        assert v.kind == "plan" and v.scale.pts_per_ft  # same scale as the main plan
    box = (min(v.bbox[0] for v in refs), min(v.bbox[1] for v in refs),
           max(v.bbox[2] for v in refs), max(v.bbox[3] for v in refs))
    assert 585 <= box[0] <= 595 and 105 <= box[1] <= 115 and 765 <= box[2] <= 775 and 245 <= box[3] <= 255
    main = find_view(views, "PLUMBING PLAN")
    assert main.reference is None and views.index(main) > max(views.index(v) for v in refs)
    # the pipe inside the callout is assigned to the reference view, the other one to the plan
    page = callout_sheet(**kw)
    res = detect_pipes(page, [], views, None, PipelineSettings(style_overrides={"w0.50|#000000||": "CW"}))
    ref_ids = {v.id for v in refs}
    inside = [p for p in res.pipes if all(590 <= x <= 770 and 110 <= y <= 250 for x, y in p.points)]
    outside = [p for p in res.pipes if all(x < 560 for x, y in p.points)]
    assert inside and all(p.view_id in ref_ids for p in inside)
    assert outside and all(p.view_id == main.id for p in outside)


def test_l_shaped_callout_leaves_the_notch_counted():
    views = sv.detect_views(callout_sheet(l_shape=True))
    refs = [v for v in views if v.reference]
    assert len(refs) >= 2
    # the notch (x 560-620, y 180-250) is outside every reference box
    assert not any(v.bbox[0] <= 590 <= v.bbox[2] and v.bbox[1] <= 220 <= v.bbox[3] for v in refs)
    assert any(v.bbox[0] <= 570 and v.bbox[1] <= 120 for v in refs)


def test_detail_references_repeated_over_the_plan_are_not_callouts():
    views = sv.detect_views(callout_sheet(bubble=False, detail_refs=6))
    assert all(v.reference is None for v in views)


def test_no_reference_without_a_closed_outline():
    from sheet_meta_helpers import PageBuilder, HALF_11X17

    pb = PageBuilder(*HALF_11X17)
    pb.right_title_block("P1.0B", ["PLUMBING PLAN"], strip_w=150.0, number_size=18.0, title_size=9.0, margin=18.0)
    for k in range(8):
        pb.rect(80 + 110 * k, 80, 180 + 110 * k, 520, width=0.25)
    pb.text("P1.1", 545, 156, size=3.2)
    pb.view_title(300, 600, "1", "PLUMBING PLAN", "SCALE: 3/16\" = 1'-0\"", size=6.2, scale_size=3.9)
    assert all(v.reference is None for v in sv.detect_views(pb.build()))


# =============================================================================
# Reduced prints: scale from lettering height
# =============================================================================

def test_reduced_print_without_dimensions_needs_calibration():
    # no paper outline, no dimensions, lettering far below CAD size: the print size is not
    # known. Lengths stay usable at half the note (provisional), and the estimator is asked.
    v = sv.detect_views(reduced_print_plan())[0]
    assert v.scale.pts_per_ft == pytest.approx(6.75)  # 3/16" note -> 3/32" = 1'-0", provisionally
    assert v.scale.source == "inferred" and v.scale.confidence <= 0.3
    assert v.scale.needs_calibration and v.scale.printed_pts_per_ft == pytest.approx(13.5)
    factors = [o["factor"] for o in v.scale.print_sizes]
    assert factors[:2] == [1.0, 0.5] and factors == sorted(factors, reverse=True)
    w = v.scale.warning or ""
    assert w.startswith("Lengths here are provisional: the print size of this 11 × 17 sheet is not known. They use "
                        "3/32\" = 1'-0\", half the printed 3/16\" = 1'-0\", until you calibrate")
    assert "pick the print size" in w and ".04\"" not in w
    primary = sv.primary_scale([v])
    assert primary.pts_per_ft == pytest.approx(6.75) and primary.needs_calibration


def test_normal_lettering_keeps_the_noted_scale():
    v = sv.detect_views(reduced_print_plan(label_size=8.0))[0]
    assert v.scale.pts_per_ft == pytest.approx(13.5) and v.scale.source == "text"
    assert "half-size" in (v.scale.warning or "")  # the generic 11x17 reminder stays
    assert not v.scale.needs_calibration  # CAD-size lettering: the printed scale is likely right


def test_full_size_sheet_with_small_text_is_not_reduced():
    v = sv.detect_views(reduced_print_plan(page=ARCH_D))[0]
    assert v.scale.pts_per_ft == pytest.approx(13.5) and not v.scale.needs_calibration


def test_dimensions_win_over_lettering():
    v = sv.detect_views(reduced_print_plan(dims=True))[0]
    assert v.scale.pts_per_ft == pytest.approx(6.75, rel=0.03)
    assert "dimensions measure" in (v.scale.warning or "")
    assert not v.scale.needs_calibration  # measured: the measured paths come first


def test_reduced_print_helper_bounds():
    s = ScaleInfo(pts_per_ft=18.0, text='1/4" = 1\'-0"', source="text", confidence=0.95)
    W, H = 17 * 72.0, 11 * 72.0
    assert sv._reduced_print(s, 6.75, "11x17", W, H) is None  # standard 3/32" lettering
    assert sv._reduced_print(s, None, "11x17", W, H) is None
    r = sv._reduced_print(s, 3.0, "11x17", W, H)
    assert r is not None and r.pts_per_ft == pytest.approx(9.0) and r.text == s.text
    assert r.needs_calibration and r.printed_pts_per_ft == pytest.approx(18.0)


# =============================================================================
# Ductwork on mechanical sheets (never pipe) vs mechanical piping (kept)
# =============================================================================

def _mech_sheet(same_pen: bool = True):
    """A mechanical plan: ductwork double lines with size callouts, diffusers and an RTU,
    plus condensate, gas and refrigerant piping - drawn with the ductwork pen when
    ``same_pen``."""
    from pipe_helpers import PageBuilder, label, style_key

    pb = PageBuilder()
    duct = style_key(0.6)
    pipe = duct if same_pen else style_key(0.5)
    thin = style_key(0.25)
    # main duct 24x12 (12 pt apart) with two branches 10x6 (6 pt apart) and end caps
    pb.add_line((100, 200), (700, 200), duct)
    pb.add_line((100, 212), (700, 212), duct)
    pb.add_line((100, 200), (100, 212), duct)
    pb.add_line((700, 200), (700, 212), duct)
    pb.add_text("24x12", (400, 206), 3.5)
    for x in (250, 500):
        pb.add_line((x, 212), (x, 400), duct)
        pb.add_line((x + 6, 212), (x + 6, 400), duct)
        pb.add_line((x, 400), (x + 6, 400), duct)
        pb.add_text("10X6", (x + 14, 300), 3.5, angle=90.0)
        pb.add_polyline([(x - 5, 400), (x + 11, 400), (x + 11, 416), (x - 5, 416)], thin, closed=True)  # diffuser
        pb.add_text("SR-1", (x + 3, 425), 3.5)
    # round duct to a diffuser: 8"Ø (OCR often drops the Ø: '8"')
    pb.add_line((600, 212), (600, 330), duct)
    pb.add_line((608, 212), (608, 330), duct)
    pb.add_text('8"', (620, 270), 3.5)
    # RTU outline with an X
    pb.add_polyline([(80, 80), (220, 80), (220, 160), (80, 160)], duct, closed=True)
    pb.add_line((80, 80), (220, 160), duct)
    pb.add_line((80, 160), (220, 80), duct)
    labels = []
    # condensate from the RTU: 1"CD, gas: 1-1/4"G, refrigerant suction 1"RS
    pb.add_polyline([(230, 120), (900, 120), (900, 600)], pipe)
    labels.append(label(pb, '1"CD', (560, 114), size=3.5))
    labels.append(label(pb, '1"CD', (906, 400), angle=90.0, size=3.5))
    pb.add_polyline([(230, 140), (820, 140), (820, 700)], pipe)
    labels.append(label(pb, '1 1/4"G', (560, 134), size=3.5))
    pb.add_polyline([(1000, 100), (1000, 700)], pipe)
    labels.append(label(pb, '1"RS', (1006, 400), angle=90.0, size=3.5))
    for k in range(4):  # a few more duct runs so the pen is mostly ductwork
        y = 500 + 40 * k
        pb.add_line((100, y), (700, y), duct)
        pb.add_line((100, y + 10), (700, y + 10), duct)
        pb.add_text("20x10", (400, y + 5), 3.5)
    return pb.page(), labels


@pytest.mark.parametrize("same_pen", [True, False])
def test_ductwork_is_not_traced_but_mechanical_piping_is(same_pen):
    from pipe_helpers import plan_view

    page, labels = _mech_sheet(same_pen)
    res = detect_pipes(page, labels, [plan_view()], None, PipelineSettings())

    def on_duct(p):
        return all(100 <= x <= 708 and 195 <= y <= 420 or 100 <= x <= 700 and 495 <= y <= 640 for x, y in p.points)

    def length(p):
        return sum(math.dist(a, b) for a, b in zip(p.points, p.points[1:]))

    duct_len = sum(length(p) for p in res.pipes if on_duct(p))
    assert duct_len < 20.0, [(p.system, p.points) for p in res.pipes if on_duct(p)]
    by_sys = {}
    for p in res.pipes:
        by_sys[p.system] = by_sys.get(p.system, 0.0) + length(p)
    assert by_sys.get("CD", 0) > 900 and by_sys.get("GAS", 0) > 1000 and by_sys.get("RL", 0) > 550
    sizes = {(p.system, p.size_in) for p in res.pipes if p.system in ("CD", "GAS", "RL")}
    assert ("CD", 1.0) in sizes and ("GAS", 1.25) in sizes and ("RL", 1.0) in sizes


def test_duct_segments_need_a_size_callout():
    """Two parallel pipes of one pen (CW + HW side by side) are not a duct."""
    from app.pipeline.pipe_styles import SegmentTable, duct_segments
    from pipe_helpers import PageBuilder, style_key
    import numpy as np

    pb = PageBuilder()
    pen = style_key(0.5)
    pb.add_line((100, 200), (700, 200), pen)
    pb.add_line((100, 208), (700, 208), pen)
    pb.add_text('3/4"CW', (400, 194), 3.5)
    page = pb.page()
    xy = np.array([(s.x1, s.y1, s.x2, s.y2) for s in page.segments])
    n = len(xy)
    t = SegmentTable(xy, np.zeros(n, np.int64), np.zeros(n, bool), np.arange(n), np.arange(n), [pen],
                     np.zeros(n, bool), np.ones(n, bool))
    assert not duct_segments(page, t, 3.5).any()


def test_bare_inch_sizes_on_a_duct_sheet_are_duct_sizes():
    page, _labels = _mech_sheet()
    raws = [lb.raw for lb in find_pipe_labels(page)]
    assert '8"' not in raws and '1"CD' in raws and '1"RS' in raws


# =============================================================================
# Labels with leaders on monochrome linework
# =============================================================================

def test_leader_arrow_stopping_short_of_the_pipe_finds_the_pipe_not_the_wall():
    """'1/2"HWR' set on a wall line with a landing + leg whose arrowhead stops a text
    height short of a bundle of vertical pipes (the client's P1.1 water plan)."""
    from pipe_helpers import PageBuilder, label, plan_view, style_key

    pb = PageBuilder()
    wall, pipe, lead = style_key(0.25, "#7f7f7f"), style_key(0.5), style_key(0.35)
    pb.add_line((250, 243.5), (430, 243.5), wall)  # wall through the label
    pb.add_line((250, 239.0), (430, 239.0), wall)
    for x, sysl in ((371.5, "HWR"), (376.0, "HW"), (380.5, "CW")):
        pb.add_line((x, 150), (x, 330), pipe)
    labels = [label(pb, '1/2"HWR', (354.0, 244.0), size=2.8)]
    # landing then leg rising to the right, arrowhead base at (368.3, 243.7)
    pb.add_polyline([(360.6, 244.9), (362.8, 244.9), (368.3, 243.7)], lead)
    pb.add_polyline([(368.3, 243.7), (370.6, 243.1), (368.4, 244.2)], style_key(0.4), closed=True)
    labels.append(label(pb, '1/2"HW', (376.0, 140.0), angle=90.0, size=2.8))
    labels.append(label(pb, '1/2"CW', (380.5, 340.0), angle=90.0, size=2.8))
    page = pb.page()
    res = detect_pipes(page, labels, [plan_view()], None, PipelineSettings())
    hwr = [p for p in res.pipes if labels[0].text_ids[0] in p.label_ids]
    assert hwr and all(abs(p.points[0][0] - 371.5) < 1.0 for p in hwr)
    assert all(p.system == "HWR" for p in hwr)
    assert not any("could not be matched" in w for w in res.warnings)


# =============================================================================
# Fixtures: HVAC tags, lone letters, symbol templates, logos
# =============================================================================

def _tag(tid: int, tag: str, x: float, y: float, size: float = 3.0, enclosed: bool = True):
    from app.pipeline.types import FixtureTag

    bbox = (x, y, x + 0.6 * size * len(tag), y + size)
    enc = (bbox[0] - 2, bbox[1] - 2, bbox[2] + 2, bbox[3] + 2) if enclosed else None
    return FixtureTag(raw=tag, tag=tag, text_ids=[tid], bbox=bbox, enclosure_bbox=enc)


def test_hvac_equipment_and_air_device_tags_are_not_fixtures():
    from app.pipeline.fixtures import detect_fixtures
    from app.pipeline.types import FixtureTagInfo, Legend

    texts = [TextSpan(i, t, (100 + 40 * i, 100, 112 + 40 * i, 103), 3.0, 0.0)
             for i, t in enumerate(["RTU-1", "SD-1", "EF-2", "WC", "P-1", "A", "S"])]
    page = PageData(0, 1224, 792, 0, True, False, "", 150, "", {}, [], [], texts)
    legend = Legend(fixture_tags={"RTU-1": FixtureTagInfo("RTU-1", "other"), "A": FixtureTagInfo("A", "other"),
                                  "WC": FixtureTagInfo("WC", "water_closet")})
    tags = [_tag(i, t.text, t.bbox[0], t.bbox[1]) for i, t in enumerate(texts)]
    got = sorted((f.tag, f.type) for f in detect_fixtures(page, tags, legend, []))
    # 'P-1' is a generic plumbing-fixture designation only when nothing better says what it is:
    # this schedule has no P-n rows, so it is not counted (docs/realset/PLAN.md Track F, fix 1)
    assert got == [("S", "sink"), ("WC", "water_closet")]
    assert ("P-1", "other") in [(f.tag, f.type) for f in detect_fixtures(page, tags, None, [])]


def test_thermostat_letters_on_a_duct_sheet_are_not_trap_primers():
    from app.pipeline.fixtures import detect_fixtures

    texts = [TextSpan(0, "T", (100, 100, 102, 103), 3.0, 0.0), TextSpan(1, "TP", (200, 100, 204, 103), 3.0, 0.0)]
    texts += [TextSpan(2 + k, "12x10", (300 + 30 * k, 300, 312 + 30 * k, 303), 3.0, 0.0) for k in range(6)]
    page = PageData(0, 1224, 792, 0, True, False, "", 150, "", {}, [], [], texts)
    tags = [_tag(0, "T", 100, 100), _tag(1, "TP", 200, 100)]
    assert sorted(f.tag for f in detect_fixtures(page, tags, None, [])) == ["TP"]


def test_tiny_or_flat_legend_symbols_are_not_matched_on_plans():
    from app.pipeline import fixtures as fx
    from app.pipeline.types import Legend, LegendSymbol
    from sheet_meta_helpers import PageBuilder

    pb = PageBuilder()
    for k in range(30):
        pb.text(f"ROW {k}", 300, 100 + 10 * k, size=3.0)
    pb.circle(100, 100, 1.5)  # a 3 pt dot: tiny on a reduced print
    pb.line(95, 100, 105, 100, width=0.25)
    pb.line(80, 200, 120, 200, width=0.25)  # a flat line with a tick
    pb.line(100, 199.6, 100, 200.4, width=0.25)
    pb.circle(100, 300, 5.0)  # a real 10 pt floor drain symbol
    pb.line(96, 300, 104, 300, width=0.35)
    page = pb.build()
    legend = Legend(symbols=[LegendSymbol("BALL VALVE", (97, 97, 103, 103), "valve", page=0),
                             LegendSymbol("EWC", (79, 198, 121, 202), "drinking_fountain", page=0),
                             LegendSymbol("FLOOR DRAIN", (94, 294, 106, 306), "floor_drain", page=0)],
                    source_pages=[0])
    assert [t.fixture_type for t in fx.build_symbol_library(legend, [page])] == ["floor_drain"]


def test_symbol_hits_inside_a_text_block_are_ignored():
    from app.pipeline import fixtures as fx

    texts = [TextSpan(k, "HENDERSON ENGINEERS 8345 LENEXA DRIVE SUITE 300", (900, 650 + 4 * k, 1000, 653 + 4 * k), 3.0,
                      0.0) for k in range(8)]
    page = PageData(0, 1224, 792, 0, True, False, "", 150, "", {}, [], [], texts)
    idx = fx._index(page)
    assert fx._in_text_block(idx, (950, 640, 962, 648))
    assert not fx._in_text_block(idx, (300, 300, 312, 308))


# =============================================================================
# Legend rows on a reduced print
# =============================================================================

def test_reduced_print_legend_symbols_stay_in_their_row():
    from app.pipeline.legend import parse_legend_page
    from sheet_meta_helpers import PageBuilder

    pb = PageBuilder()
    pb.text("SYMBOL LEGEND", 60, 60, size=4.5)
    rows = [("FLOOR DRAIN (FD)", "circle"), ("WALL CLEANOUT (WCO)", "square"), ("HOSE BIBB (HB)", "tri"),
            ("FLOOR CLEANOUT (FCO)", "circle"), ("TRAP PRIMER", "square")]
    for k, (desc, shape) in enumerate(rows):
        cy = 80 + 6.0 * k  # rows 6 pt apart
        pb.line(40, cy, 90, cy, width=0.5)  # the pipe stub the symbol sits on
        if shape == "circle":
            pb.circle(70, cy, 2.2)
        elif shape == "square":
            pb.rect(67.8, cy - 2.2, 72.2, cy + 2.2, width=0.35)
        else:
            pb.polyline([(67.8, cy + 2.2), (70, cy - 2.2), (72.2, cy + 2.2), (67.8, cy + 2.2)], width=0.35)
        pb.text(desc, 100, cy - 1.45, size=2.9)
    legend = parse_legend_page(pb.build())
    syms = {s.label: s for s in legend.symbols}
    assert len(syms) >= 4
    for k, (desc, _shape) in enumerate(rows):
        s = next((v for key, v in syms.items() if key.startswith(desc.split(" (")[0])), None)
        if s is None:
            continue
        cy = 80 + 6.0 * k
        assert cy - 3.1 <= s.bbox[1] and s.bbox[3] <= cy + 3.1, (desc, s.bbox)


# =============================================================================
# Equipment outlines drawn with the piping pen
# =============================================================================

def test_rooftop_unit_outline_on_the_piping_pen_is_not_pipe():
    from pipe_helpers import PageBuilder, label, plan_view, style_key

    pb = PageBuilder()
    pen = style_key(0.25)
    # RTU: a dashed double box with an X and an inner box, the gas and condensate pipes run into it
    for d in (0.0, 0.3):
        pb.add_dashes((400 - d, 300 - d), (440 + d, 300 - d), pen, on=3.3, off=1.6)
        pb.add_dashes((440 + d, 300 - d), (440 + d, 360 + d), pen, on=3.3, off=1.6)
        pb.add_dashes((440 + d, 360 + d), (400 - d, 360 + d), pen, on=3.3, off=1.6)
        pb.add_dashes((400 - d, 360 + d), (400 - d, 300 - d), pen, on=3.3, off=1.6)
    pb.add_line((404, 304), (424, 324), pen)
    pb.add_line((424, 304), (404, 324), pen)
    pb.add_polyline([(404, 330), (430, 330), (430, 356), (404, 356)], pen, closed=True)
    pb.add_polyline([(440, 320), (700, 320)], pen)  # gas
    gas = label(pb, '1 1/4"G', (600, 314), size=3.0)
    pb.add_polyline([(420, 360), (420, 500), (700, 500)], pen)  # condensate
    cd = label(pb, '3/4"CD', (600, 494), size=3.0)
    res = detect_pipes(pb.page(), [gas, cd], [plan_view()], None, PipelineSettings())
    in_box = [p for p in res.pipes if all(399 <= x <= 441 and 299 <= y <= 361 for x, y in p.points)]
    assert not in_box, [(p.system, p.points) for p in in_box]
    systems = {p.system for p in res.pipes}
    assert {"GAS", "CD"} <= systems
    gas_len = sum(math.dist(a, b) for p in res.pipes if p.system == "GAS" for a, b in zip(p.points, p.points[1:]))
    assert gas_len == pytest.approx(260.0, abs=3.0)


def test_a_legend_line_type_on_the_ductwork_pen_does_not_make_ducts_pipe():
    from app.pipeline.types import Legend, LegendLineType
    from pipe_helpers import plan_view, style_key

    page, labels = _mech_sheet(same_pen=False)
    legend = Legend(line_types=[LegendLineType("CW", "DOMESTIC COLD WATER", (0, 0, 40, 4), style=style_key(0.6))])
    res = detect_pipes(page, labels, [plan_view()], legend, PipelineSettings())
    duct_pen = [p for p in res.pipes if p.style == style_key(0.6)]
    assert not duct_pen
    assert {"CD", "GAS", "RL"} <= {p.system for p in res.pipes}


def test_grid_bubble_letter_is_not_a_fixture_even_when_a_schedule_names_it():
    from app.pipeline.fixtures import detect_fixtures
    from app.pipeline.types import FixtureTagInfo, Legend

    texts = [TextSpan(k, "LV", (100 + 30 * k, 200, 104 + 30 * k, 203), 3.0, 0.0) for k in range(10)]
    texts.append(TextSpan(10, "B", (193.4, 291.8, 197.6, 299.6), 6.5, 0.0))  # grid bubble letter
    page = PageData(0, 1224, 792, 0, True, False, "", 150, "", {}, [], [], texts)
    legend = Legend(fixture_tags={"B": FixtureTagInfo("B", "trap_primer"), "LV": FixtureTagInfo("LV", "lavatory")})
    tags = [_tag(k, "LV", 100 + 30 * k, 200) for k in range(10)]
    from app.pipeline.types import FixtureTag
    tags.append(FixtureTag(raw="B", tag="B", text_ids=[10], bbox=texts[10].bbox, enclosure_bbox=(188.8, 289.2, 202.1, 302.4)))
    got = [f.tag for f in detect_fixtures(page, tags, legend, [])]
    assert got.count("LV") == 10 and "B" not in got


def test_existing_pipe_drawn_dashed_with_the_wall_pen_is_traced_where_labeled():
    """Existing piping in the gray background pen (the walls' pen) with a dashed linetype:
    the labeled dashed run becomes pipe; the solid walls of the same pen do not."""
    from pipe_helpers import PageBuilder, label, plan_view, style_key

    pb = PageBuilder()
    gray, black = style_key(0.25, "#7f7f7f"), style_key(0.5)
    for k in range(12):  # the building's walls: most of the gray pen
        y = 100 + 50 * k
        pb.add_line((50, y), (1100, y), gray)
        pb.add_line((50 + 90 * k, 100), (50 + 90 * k, 650), gray)
    pb.add_dashes((100, 300 + 25), (900, 300 + 25), gray, on=6.6, off=1.6)  # (E) gas, dashed, gray
    labels = [label(pb, '(E)1 1/4"G', (500, 321), size=3.0)]
    pb.add_line((100, 225), (900, 225), black)  # a new CW main for the black pen
    for x in (250, 500, 750):
        labels.append(label(pb, '2"CW', (x, 221), size=3.0))
    res = detect_pipes(pb.page(), labels, [plan_view()], None, PipelineSettings())
    gas = [p for p in res.pipes if p.system == "GAS"]
    assert gas and all(p.existing for p in gas)
    gas_len = sum(math.dist(a, b) for p in gas for a, b in zip(p.points, p.points[1:]))
    assert gas_len > 700
    assert not [p for p in res.pipes if p.style == gray and not p.label_ids]  # no wall traced
