"""Tests for the pipe network engine (app.pipeline.pipe_network / pipe_graph / pipe_styles).

* Geometry unit tests on hand-built pages (T-split, crossings, dash and label-gap
  bridging, junction vs crossing, reducer split, elbow classes, filleted arc bends,
  iso riser views, risers, wyes, leaders, sloppy joints, incompatible systems).
* Style classification (layers, overrides, legend pens, one-pen piping, background).
* Unlabeled branch sizes, robustness on junk / raster input, determinism, performance.
* Accuracy on every generated synthetic variant against its ground truth.
"""
from __future__ import annotations

import math
import time
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest

from app.pdfdraw import text_width
from app.pipeline.pipe_network import detect_pipes
from app.pipeline.pipe_styles import classify_layer
from app.pipeline.types import (
    Legend,
    LegendLineType,
    PageData,
    PipeDetectionResult,
    PipelineSettings,
    Segment,
    Style,
    TextSpan,
    VPath,
    to_json,
)
from tests import pdf_testkit as kit
from tests.pipe_helpers import (
    GENERATED,
    VECTOR_VARIANTS,
    PageBuilder,
    analyze_variant,
    big_page,
    combine,
    fitting_errors,
    label,
    plan_view,
    score_page,
    style_key,
)

SAN = style_key(1.4)
VENT = style_key(0.7, "#000000", "6 3")
CW = style_key(0.7, "#1f3fbf")
HW = style_key(0.7, "#bf1f1f")
PEN = style_key(0.7)  # "one pen for all piping"
WALL = style_key(0.5, "#7a7a7a")


def _length(points) -> float:
    return sum(math.dist(points[i], points[i + 1]) for i in range(len(points) - 1))


def _types(res: PipeDetectionResult) -> Counter:
    return Counter(f.type for f in res.fittings)


def _pipe_near(res: PipeDetectionResult, p, tol: float = 1.0):
    """The detected pipe passing within ``tol`` of point ``p``."""
    for pipe in res.pipes:
        pts = pipe.points
        for a, b in zip(pts[:-1], pts[1:]):
            dx, dy = b[0] - a[0], b[1] - a[1]
            L2 = dx * dx + dy * dy
            t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2))
            if math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy)) <= tol:
                return pipe
    raise AssertionError(f"no pipe at {p}: {[x.points for x in res.pipes]}")


def _run(pb: PageBuilder, labels, views=None, legend=None, settings=None) -> PipeDetectionResult:
    return detect_pipes(pb.page(), labels, views if views is not None else [plan_view()], legend, settings)


# =========================================================================== geometry

def test_t_junction_splits_main_and_sizes_both_runs():
    pb = PageBuilder()
    pb.add_line((100, 300), (600, 300), CW)
    pb.add_line((300, 300), (300, 120), CW)
    labels = [label(pb, '2"CW', (450, 294.4)), label(pb, '1"CW', (305.6, 200), angle=90)]
    res = _run(pb, labels)
    assert _types(res) == Counter({"tee": 1})
    tee = res.fittings[0]
    assert (tee.x, tee.y) == pytest.approx((300, 300), abs=0.01)
    assert (tee.system, tee.size_in, tee.size2_in) == ("CW", 2.0, 1.0)
    main = _pipe_near(res, (500, 300))
    branch = _pipe_near(res, (300, 200))
    assert (main.system, main.size_in, main.size_label) == ("CW", 2.0, '2"')
    assert _length(main.points) == pytest.approx(500, abs=0.01)  # one run straight through the tee
    assert (branch.system, branch.size_in) == ("CW", 1.0)
    assert _length(branch.points) == pytest.approx(180, abs=0.01)
    assert branch.view_id == 0 and branch.confidence > 0.8 and branch.label_ids


def test_broken_crossing_is_bridged_and_not_a_fitting():
    pb = PageBuilder()
    pb.add_line((100, 300), (600, 300), CW)
    # waste line drawn UNDER the water line: ~8 pt break at the crossing
    pb.add_line((350, 100), (350, 296.1), SAN)
    pb.add_line((350, 303.9), (350, 500), SAN)
    labels = [label(pb, '1"CW', (200, 294.4)), label(pb, '4"S', (355.6, 420), angle=90)]
    res = _run(pb, labels)
    assert res.fittings == []
    san = _pipe_near(res, (350, 150))
    assert (san.system, san.size_in) == ("SAN", 4.0)
    assert _length(san.points) == pytest.approx(400, abs=0.01)
    assert len(res.pipes) == 2


def test_unbroken_crossing_without_endpoints_is_not_a_junction():
    pb = PageBuilder()
    pb.add_line((100, 300), (600, 300), PEN)
    pb.add_line((350, 100), (350, 500), PEN)
    labels = [label(pb, '1"CW', (200, 294.4)), label(pb, '3/4"HW', (355.6, 150), angle=90)]
    res = _run(pb, labels)
    assert res.fittings == []
    assert sorted((p.system, p.size_in) for p in res.pipes) == [("CW", 1.0), ("HW", 0.75)]


def test_exploded_dashes_bridge_into_one_vent_even_through_a_crossing():
    pb = PageBuilder()
    solid = style_key(0.7)  # exploded dashes lose their dash attribute
    pb.add_dashes((100, 400), (700, 400), solid)
    # a water line running exactly through one of the vent's dash gaps (403..406)
    pb.add_line((404.5, 200), (404.5, 600), CW)
    labels = [label(pb, '2"V', (250, 394.4)), label(pb, '1"CW', (410.1, 250), angle=90)]
    res = _run(pb, labels)
    assert res.fittings == []
    vent = _pipe_near(res, (150, 400))
    assert (vent.system, vent.size_in) == ("VENT", 2.0)
    assert _length(vent.points) == pytest.approx(600, abs=0.01)
    assert _pipe_near(res, (404.5, 300)).system == "CW"


def test_inline_label_gap_is_bridged():
    pb = PageBuilder()
    pb.add_line((100, 300), (397, 300), CW)
    pb.add_line((433, 300), (700, 300), CW)
    labels = [label(pb, '1"CW', (415, 300))]  # written inside the break
    res = _run(pb, labels)
    assert len(res.pipes) == 1
    assert _length(res.pipes[0].points) == pytest.approx(600, abs=0.01)
    assert (res.pipes[0].system, res.pipes[0].size_in) == ("CW", 1.0)


def test_unexplained_gap_is_not_bridged():
    pb = PageBuilder()
    pb.add_line((100, 300), (380, 300), CW)
    pb.add_line((410, 300), (700, 300), CW)  # 30 pt of nothing: two different pipes
    labels = [label(pb, '1"CW', (200, 294.4))]
    res = _run(pb, labels)
    assert len(res.pipes) == 2


def test_branches_meeting_a_main_from_both_sides_make_a_cross():
    for gap in (0.0, 1.0):  # exact, and sloppy ends 1 pt short of the main
        pb = PageBuilder()
        pb.add_line((100, 300), (600, 300), SAN)
        pb.add_line((350, 300 - gap), (350, 150), SAN)
        pb.add_line((350, 300 + gap), (350, 450), SAN)
        labels = [label(pb, '4"S', (200, 294.4)), label(pb, '3"W', (355.6, 200), 90),
                  label(pb, '3"W', (355.6, 400), 90)]
        res = _run(pb, labels)
        assert _types(res) == Counter({"cross": 1}), gap
        f = res.fittings[0]
        assert (f.size_in, f.size2_in, f.system) == (4.0, 3.0, "SAN")


def test_size_change_splits_at_the_drawn_joint_and_makes_a_reducer():
    pb = PageBuilder()
    pb.add_line((100, 300), (350, 300), CW)  # drafter's first polyline ...
    pb.add_line((350, 300), (600, 300), CW)  # ... and the next one
    pb.add_line((250, 300), (250, 200), CW)  # tees on both sides of the joint
    pb.add_line((450, 300), (450, 200), CW)
    labels = [label(pb, '1 1/4"CW', (150, 294.4)), label(pb, '1"CW', (550, 294.4))]
    res = _run(pb, labels)
    assert _types(res) == Counter({"tee": 2, "reducer": 1})
    red = next(f for f in res.fittings if f.type == "reducer")
    assert (red.x, red.y, red.size_in, red.size2_in) == pytest.approx((350, 300, 1.25, 1.0))
    big = _pipe_near(res, (200, 300))
    small = _pipe_near(res, (500, 300))
    assert big.size_in == 1.25 and _length(big.points) == pytest.approx(250, abs=0.01)
    assert small.size_in == 1.0 and _length(small.points) == pytest.approx(250, abs=0.01)
    tees = {round(f.x): (f.size_in, f.size2_in) for f in res.fittings if f.type == "tee"}
    assert tees[250][0] == 1.25 and tees[450][0] == 1.0  # each tee takes its main's size


def test_existing_label_marks_the_existing_part():
    pb = PageBuilder()
    pb.add_line((100, 300), (400, 300), SAN)
    pb.add_line((400, 300), (600, 300), SAN)
    labels = [label(pb, '4"S', (200, 294.4)), label(pb, '(E)4"S', (520, 294.4))]
    res = _run(pb, labels)
    assert res.fittings == []  # new continuing existing at the same size: plain joint
    new, old = _pipe_near(res, (200, 300)), _pipe_near(res, (500, 300))
    assert (new.existing, old.existing) == (False, True)
    assert _length(old.points) == pytest.approx(200, abs=0.01)


def test_elbow_angle_classes():
    pb = PageBuilder()
    pts = [(100, 500), (300, 500), (300, 300), (400, 200), (500, 200), (550, 200 - 86.6)]
    pb.add_polyline(pts, CW)
    labels = [label(pb, '3/4"CW', (200, 494.4))]
    res = _run(pb, labels)
    assert _types(res) == Counter({"elbow_90": 1, "elbow_45": 2, "elbow_other": 1})
    assert len(res.pipes) == 1 and res.pipes[0].size_in == 0.75
    assert all(f.size_in == 0.75 and f.system == "CW" for f in res.fittings)


def test_filleted_arc_bend_is_one_elbow_and_loose_arcs_are_not_pipe():
    pb = PageBuilder()
    r, c = 12.0, (300.0, 288.0)  # quarter arc from (300, 300) to (312, 288)
    arc = [(c[0] + r * math.sin(math.radians(a)), c[1] + r * math.cos(math.radians(a))) for a in range(0, 91, 10)]
    pb.add_line((100, 300), (300, 300), CW)
    pb.add_polyline(arc, CW, curve=True)
    pb.add_line((312, 288), (312, 100), CW)
    door = [(600 + 40 * math.cos(math.radians(a)), 500 - 40 * math.sin(math.radians(a))) for a in range(0, 91, 10)]
    pb.add_polyline(door, CW, curve=True)  # a door swing drawn with the same pen
    labels = [label(pb, '1"CW', (200, 294.4))]
    res = _run(pb, labels)
    assert _types(res) == Counter({"elbow_90": 1})
    assert len(res.pipes) == 1
    assert _length(res.pipes[0].points) == pytest.approx(200 + 188 + math.pi / 2 * r, abs=0.5)


def test_wye_and_dead_ends():
    pb = PageBuilder()
    pb.add_line((100, 300), (600, 300), SAN)
    pb.add_line((300, 300), (400, 200), SAN)  # 45 degree branch
    labels = [label(pb, '4"S', (150, 294.4)), label(pb, '2"W', (360, 230), angle=-45)]
    res = _run(pb, labels)
    assert _types(res) == Counter({"wye": 1})
    assert (res.fittings[0].size_in, res.fittings[0].size2_in) == (4.0, 2.0)


def test_iso_riser_view_fittings_are_read_in_3d():
    pb = PageBuilder()
    c30, s30 = math.cos(math.radians(30)), 0.5
    a = (200.0, 500.0)
    b = (a[0] + 200 * c30, a[1] - 200 * s30)  # main along the iso x axis (30 deg on paper)
    m = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    pb.add_line(a, b, SAN)
    pb.add_line(m, (m[0], m[1] - 120), SAN)  # vertical branch: a tee in 3-D (looks 60/120 on paper)
    pb.add_line(b, (b[0], b[1] - 80), SAN)  # rise at the end: a 90 degree elbow in 3-D
    q = (a[0] + 50 * c30 + 5.6 * s30, a[1] - 50 * s30 + 5.6 * c30)
    labels = [label(pb, '4"S', q, angle=30)]
    view = plan_view((100, 200, 500, 600), kind="riser")
    view.scale = replace(view.scale, pts_per_ft=None, nts=True)
    res = _run(pb, labels, views=[view])
    assert _types(res) == Counter({"tee": 1, "elbow_90": 1})
    main = _pipe_near(res, (a[0] + 20 * c30, a[1] - 20 * s30))
    assert main.system == "SAN" and main.size_in == 4.0


def test_riser_circle_at_a_pipe_end_is_a_90_elbow_but_fixture_circles_are_not():
    pb = PageBuilder()
    pb.add_line((100, 300), (296.6, 300), CW)  # stops at the circle's edge
    pb.add_circle((300, 300), 3.4, CW)
    pb.add_line((100, 400), (294, 400), SAN)  # ends at a floor drain (circle with a grid inside)
    pb.add_circle((300, 400), 6.0, style_key(0.45, "#3c3c3c"))
    pb.add_line((297, 400), (303, 400), style_key(0.45, "#3c3c3c"))
    pb.add_line((300, 397), (300, 403), style_key(0.45, "#3c3c3c"))
    labels = [label(pb, '1"CW', (150, 294.4)), label(pb, '2"W', (150, 394.4))]
    res = _run(pb, labels)
    assert _types(res) == Counter({"elbow_90": 1})
    elbow = res.fittings[0]
    assert (elbow.x, elbow.y, elbow.size_in) == pytest.approx((300, 300, 1.0))
    cw = _pipe_near(res, (200, 300))
    assert _length(cw.points) == pytest.approx(200, abs=0.01)  # runs to the riser centre


def test_riser_note_labels_the_pipe_turning_at_its_circle_not_the_branch_it_sits_on():
    """'WS-1 / 4"S UP' beside the riser circle at the top of a 4" stack: the note happens to sit
    on the line of a 3" branch tee-ing into the stack (broken where a water line crosses it).
    It is about the stack turning up, so the branch stays 3" right up to the tee (no reducer)."""
    pb = PageBuilder()
    pb.add_circle((300, 121.4), 3.4, SAN)
    pb.add_line((300, 124.8), (300, 400), SAN)  # stack: stops at the riser circle's edge
    pb.add_line((150, 150), (276, 150), SAN)  # 3" branch, broken at the crossing ...
    pb.add_line((284, 150), (300, 150), SAN)  # ... and on to the stack
    pb.add_line((280, 100), (280, 250), CW)  # the water line over it
    labels = [label(pb, '4"S', (305.6, 330), 90), label(pb, '3"W', (200, 144.4)), label(pb, '1"CW', (285.6, 220), 90),
              label(pb, '4"S UP', (319.7, 147.0), size=6.9)]
    res = _run(pb, labels)
    assert _pipe_near(res, (200, 150)).size_in == 3.0
    assert _pipe_near(res, (292, 150)).size_in == 3.0
    assert _pipe_near(res, (300, 250)).size_in == 4.0
    assert _types(res)["reducer"] == 0


def _stack_pair(san_pen: str, vent_pen: str) -> PageBuilder:
    """A waste stack and a vent stack side by side in a chase, riser circles 22 pt apart."""
    pb = PageBuilder()
    for x, pen in ((300, san_pen), (322, vent_pen)):
        pb.add_circle((x, 121.4), 3.4, pen)
        pb.add_line((x, 124.8), (x, 400), pen)
    return pb


@pytest.mark.parametrize("pens", [(SAN, VENT), (PEN, PEN)], ids=["own-pens", "one-pen"])
def test_riser_notes_stacked_over_two_stacks_keep_each_stack_its_size(pens):
    """'4"S UP' over '2"V UP' above a waste and a vent stack 22 pt apart: each note is the same
    distance from both circles. A note goes to the stack of its system (pens or layers tell);
    when nothing tells the stacks apart it labels neither, and their own labels stand."""
    pb = _stack_pair(*pens)
    labels = [label(pb, '4"S', (305.6, 330), 90), label(pb, '2"V', (327.6, 330), 90),
              label(pb, '4"S UP', (311, 100)), label(pb, '2"V UP', (311, 109))]
    res = _run(pb, labels)
    san, vent = _pipe_near(res, (300, 250)), _pipe_near(res, (322, 250))
    assert (san.size_in, vent.size_in) == (4.0, 2.0)
    assert _pipe_near(res, (300, 130)).size_in == 4.0 and _pipe_near(res, (322, 130)).size_in == 2.0
    if pens[0] != pens[1]:
        assert (san.system, vent.system) == ("SAN", "VENT")
    assert _types(res)["reducer"] == 0


def test_riser_note_with_a_leader_in_the_piping_pen_does_not_turn_its_leader_into_pipe():
    """One pen for everything: 'SR-1 / 4"ST UP TO ROOF' sits off to the side with a leader
    (drawn in the piping pen, arrow at the riser circle). The leader ends at the circle like a
    pipe would and is the nearer pipe end; it is the note's own leader, not a 4" pipe turning up."""
    pb = PageBuilder()
    pb.add_circle((300, 121.4), 3.4, PEN)
    pb.add_line((300, 124.8), (300, 400), PEN)  # the storm leader
    pb.add_arrow((314, 126.5), (303.76, 122.77), PEN)  # note leader from the tag, arrow at the circle
    pb.add_text("SR-1", (325, 129.5))
    labels = [label(pb, '4"ST', (305.6, 330), 90), label(pb, '4"ST UP TO ROOF', (345, 139))]
    res = _run(pb, labels)
    stack = _pipe_near(res, (300, 250))
    assert stack.size_in == 4.0 and _length(stack.points) == pytest.approx(278.6, abs=0.5)  # to the centre
    assert [p for p in res.pipes if p is not stack] == []  # the leader is no pipe ...
    assert _types(res) == Counter({"elbow_90": 1})  # ... and turns no elbow: only the stack turns up


def test_leader_label_follows_its_arrow_not_the_nearby_main():
    pb = PageBuilder()
    pb.add_line((300, 300), (700, 300), SAN)
    pb.add_line((500, 300), (500, 200), SAN)
    lead = label(pb, '1 1/2"W', (545, 293.5))  # sits right beside the main ...
    pb.add_arrow((528, 288), (500, 250))  # ... but its leader points at the branch
    labels = [label(pb, '3"W', (380, 294.4)), lead]
    res = _run(pb, labels)
    assert _pipe_near(res, (500, 230)).size_in == 1.5
    assert _pipe_near(res, (650, 300)).size_in == 3.0


def test_snapping_sloppy_joints_and_elbow_gaps():
    pb = PageBuilder()
    pb.add_line((100, 300), (298.8, 300), CW)  # 1.2 pt short of the corner
    pb.add_line((300, 301.3), (300, 500), CW)  # 1.3 pt short on the other leg
    pb.add_line((200, 301.0), (200, 420), CW)  # tee branch with a 1 pt gap
    labels = [label(pb, '1"CW', (150, 294.4)), label(pb, '1/2"CW', (205.6, 380), 90)]
    res = _run(pb, labels)
    assert _types(res) == Counter({"elbow_90": 1, "tee": 1})
    elbow = next(f for f in res.fittings if f.type == "elbow_90")
    assert (elbow.x, elbow.y) == pytest.approx((300, 300), abs=0.01)  # exact corner


def test_incompatible_systems_never_connect():
    pb = PageBuilder()
    gas = style_key(0.85, "#7a5c00")
    pb.add_line((100, 300), (600, 300), gas)
    pb.add_line((350, 100), (350, 300), SAN)  # waste polyline split exactly on the gas line
    pb.add_line((350, 300), (350, 500), SAN)
    labels = [label(pb, '1"G', (200, 294.4)), label(pb, '4"S', (355.6, 150), 90),
              label(pb, '4"S', (355.6, 450), 90)]
    res = _run(pb, labels)
    assert res.fittings == []
    assert _length(_pipe_near(res, (350, 200)).points) == pytest.approx(400, abs=0.01)


@pytest.mark.parametrize("main_label, branch_label", [
    ('1"NPW', '4"S'),  # non-potable water is water: it never tees into a waste line
    ('1"ID', '1"CW'),  # an indirect drain is drainage: it never joins a water line
    ('1"LPS', '4"S'),  # steam is its own family
])
def test_new_systems_keep_their_family(main_label, branch_label):
    pb = PageBuilder()
    pen_a, pen_b = style_key(0.85, "#7a5c00"), style_key(0.7, "#1f3fbf")
    pb.add_line((100, 300), (600, 300), pen_a)
    pb.add_line((350, 100), (350, 300), pen_b)  # a polyline split exactly on the other line
    pb.add_line((350, 300), (350, 500), pen_b)
    labels = [label(pb, main_label, (200, 294.4)), label(pb, branch_label, (355.6, 150), 90),
              label(pb, branch_label, (355.6, 450), 90)]
    res = _run(pb, labels)
    assert res.fittings == []
    assert _length(_pipe_near(res, (350, 200)).points) == pytest.approx(400, abs=0.01)


# =========================================================================== styles

@pytest.mark.parametrize("layer,expected", [
    ("P-SANR-PIPE", (True, "SAN")), ("P-VENT-PIPE", (True, "VENT")), ("P-DOMW-CPIP", (True, "CW")),
    ("P-DOMW-HPIP", (True, "HW")), ("P-DOMW-RPIP", (True, "HWR")), ("P-NGAS-PIPE", (True, "GAS")),
    ("P-STRM-PIPE", (True, "STORM")), ("P-COND-PIPE", (True, "CD")), ("M-HOTW-PIPE", (True, "HHW")),
    ("M-CHIL-SUPP", (True, "CHW")), ("M-REFG", (True, "RL")), ("P-SANR-ANNO", (False, None)),
    ("A-WALL", (False, None)), ("E-LITE", (False, None)), ("S-GRID", (False, None)),
    ("M-HVAC-DUCT", (False, None)), ("G-ANNO-TTLB", (False, None)), ("P-ANNO-TEXT", (False, None)),
    ("A-ANNO-DIMS", (False, None)), ("M-HVAC-PIPE", (True, None)), ("0", (None, None)), ("", (None, None)),
])
def test_layer_names(layer, expected):
    assert classify_layer(layer) == expected


def _two_unlabeled_pipes() -> PageBuilder:
    pb = PageBuilder()
    pb.add_line((100, 300), (600, 300), PEN)
    pb.add_line((300, 300), (300, 150), PEN)
    return pb


def test_overrides_force_pipe_or_ignore():
    pb = _two_unlabeled_pipes()
    assert _run(pb, []).pipes == []  # no evidence at all: not treated as pipe
    res = _run(pb, [], settings=PipelineSettings(style_overrides={PEN: "GAS"}))
    assert {p.system for p in res.pipes} == {"GAS"} and _types(res) == Counter({"tee": 1})
    assert any("has no size" in w or "have no size" in w for w in res.warnings)
    labels = [label(pb, '1"CW', (450, 294.4))]
    res = _run(pb, labels, settings=PipelineSettings(style_overrides={PEN: None}))
    assert res.pipes == [] and any("No pipe linework" in w for w in res.warnings)
    stat = next(s for s in res.style_stats if s.style == PEN)
    assert stat.classification is None


def test_legend_pen_classifies_unlabeled_linework():
    pb = _two_unlabeled_pipes()
    legend = Legend(line_types=[LegendLineType("STORM", "STORM DRAIN", (0, 0, 50, 5), style=PEN)])
    res = _run(pb, [], legend=legend)
    assert {p.system for p in res.pipes} == {"STORM"}
    stat = next(s for s in res.style_stats if s.style == PEN)
    assert stat.classification == "STORM"


def test_layer_classifies_unlabeled_linework():
    pb = PageBuilder()
    key = style_key(0.7, "#000000", "", "P-DOMW-HPIP")
    pb.add_line((100, 300), (600, 300), key)
    pb.add_line((100, 400), (600, 400), style_key(0.7, "#000000", "", "A-WALL"))
    res = _run(pb, [])
    assert [p.system for p in res.pipes] == ["HW"]


def test_one_pen_for_all_piping_takes_systems_from_labels():
    pb = PageBuilder()
    pb.add_line((100, 300), (600, 300), PEN)
    pb.add_line((100, 316), (600, 316), PEN)
    pb.add_line((100, 400), (600, 400), PEN)
    labels = [label(pb, '1"CW', (300, 294.4)), label(pb, '3/4"HW', (300, 321.6)),
              label(pb, '1 1/4"G', (300, 394.4))]
    res = _run(pb, labels)
    got = sorted((round(p.points[0][1]), p.system, p.size_in) for p in res.pipes)
    assert got == [(300, "CW", 1.0), (316, "HW", 0.75), (400, "GAS", 1.25)]
    stat = next(s for s in res.style_stats if s.style == PEN)
    assert stat.classification == "UNKNOWN" and stat.label_hits == 3


def test_stray_strokes_of_a_shared_pipe_pen_are_ignored():
    pb = PageBuilder()
    pb.add_line((100, 300), (600, 300), PEN)
    pb.add_line((100, 400), (600, 400), PEN)
    pb.add_line((800, 600), (830, 600), PEN)  # a fixture detail drawn with the same pen
    pb.add_line((830, 600), (830, 620), PEN)
    labels = [label(pb, '1"CW', (300, 294.4)), label(pb, '1"G', (300, 394.4))]
    res = _run(pb, labels)
    assert sorted(p.system for p in res.pipes) == ["CW", "GAS"]
    assert res.fittings == []
    # the same short unlabeled stroke on a pipe LAYER is real piping and is kept
    pb2 = PageBuilder()
    gas_layer = style_key(0.7, "#000000", "", "P-NGAS-PIPE")
    pb2.add_line((800, 600), (830, 600), gas_layer)
    pb2.add_line((830, 600), (830, 620), gas_layer)
    res2 = _run(pb2, [])
    assert [p.system for p in res2.pipes] == ["GAS"] and _types(res2) == Counter({"elbow_90": 1})


def test_walls_ducts_and_grid_are_not_pipes():
    pb = PageBuilder()
    for y in (200, 207):  # wall: gray double line
        pb.add_line((100, y), (900, y), WALL)
    duct = style_key(0.6)
    for y in (300, 330):  # duct: black double line with a size note
        pb.add_line((100, y), (900, y), duct)
    pb.add_text("24x12", (500, 315))
    pb.add_line((100, 500), (900, 500), style_key(0.3, "#7a7a7a", "18 4 3 4"))  # grid line
    pb.add_line((100, 600), (900, 600), CW)
    labels = [label(pb, '1"CW', (500, 594.4))]
    res = _run(pb, labels)
    assert [p.system for p in res.pipes] == ["CW"]
    by = {s.style: s for s in res.style_stats}
    assert by[WALL].classification is None and by[duct].classification is None
    assert by[CW].classification == "CW" and by[CW].label_hits == 1 and by[CW].sample is not None


def test_linework_outside_the_views_is_ignored():
    pb = PageBuilder()
    pb.add_line((100, 300), (500, 300), CW)
    pb.add_line((900, 300), (1100, 300), CW)  # in the title block area
    labels = [label(pb, '1"CW', (200, 294.4)), label(pb, '1"CW', (1000, 294.4))]
    res = _run(pb, labels, views=[plan_view((50, 50, 700, 700))])
    assert len(res.pipes) == 1 and res.pipes[0].points[0][0] < 600


# =========================================================================== unlabeled branches

def _restroom(label_first: bool = True) -> tuple[PageBuilder, list]:
    pb = PageBuilder()
    pb.add_line((100, 300), (700, 300), CW)
    labels = [label(pb, '1 1/2"CW', (150, 294.4))]
    for k, x in enumerate((250, 350, 450, 550)):
        pb.add_line((x, 300), (x, 240), CW)  # four identical fixture branches
        if k == 0 and label_first:
            labels.append(label(pb, '3/4"CW', (x + 5.6, 270), 90))
    return pb, labels


def test_identical_branches_take_the_labeled_siblings_size():
    pb, labels = _restroom()
    res = _run(pb, labels)
    sizes = sorted(_pipe_near(res, (x, 260)).size_in for x in (250, 350, 450, 550))
    assert sizes == [0.75] * 4
    inferred = _pipe_near(res, (450, 260))
    assert "identical labeled branch" in inferred.notes and inferred.confidence < 0.9
    assert any("taken from similar branches" in w for w in res.warnings)


def test_unlabeled_branch_is_never_bigger_than_its_main():
    pb, labels = _restroom(label_first=False)
    res = _run(pb, labels)
    assert {_pipe_near(res, (x, 260)).size_in for x in (250, 350, 450, 550)} == {1.5}
    assert "no larger than the pipe it branches from" in _pipe_near(res, (250, 260)).notes


def test_hot_and_cold_connections_of_one_fixture_share_a_size():
    pb = PageBuilder()
    pb.add_line((100, 300), (700, 300), CW)
    pb.add_line((100, 316), (700, 316), HW)
    pb.add_line((400, 300), (400, 250), CW)  # cold branch to the lavatory (unlabeled)
    pb.add_line((414, 316), (414, 250), HW)  # hot branch, labeled
    pb.add_text("LV", (440, 240))
    labels = [label(pb, '1"CW', (150, 294.4)), label(pb, '3/4"HW', (150, 321.6)),
              label(pb, '1/2"HW', (419.6, 280), 90)]
    res = _run(pb, labels, views=[plan_view(pts_per_ft=18.0)])
    cold = _pipe_near(res, (400, 270))
    assert cold.size_in == 0.5 and "hot/cold" in cold.notes


def test_typical_fixture_size_from_its_tag_when_nothing_else_tells():
    pb = PageBuilder()
    pb.add_line((100, 300), (700, 300), CW)
    pb.add_line((400, 300), (400, 250), CW)
    pb.add_text("UR", (420, 232))
    labels = [label(pb, '1"CW', (150, 294.4))]
    res = _run(pb, labels)
    ur = _pipe_near(res, (400, 270))
    assert ur.size_in == 0.75 and "typical UR" in ur.notes


# =========================================================================== robustness

def test_raster_page_returns_immediately_with_a_warning():
    page = PageData(0, 1224, 792, 0, False, True, "", 0, "")
    res = detect_pipes(page, [], [])
    assert res.pipes == [] and res.fittings == [] and "image-only" in res.warnings[0]


def test_page_without_vector_linework():
    pb = PageBuilder()
    pb.add_line((100, 300), (600, 300), CW)
    page = replace(pb.page(), has_vector=False)
    res = detect_pipes(page, [], [])
    assert res.pipes == [] and res.warnings
    empty = PageData(0, 100, 100, 0, True, False, "", 0, "")
    assert detect_pipes(empty, [], []).warnings


def test_junk_input_never_raises():
    pb = PageBuilder()
    pb.add_line((100, 300), (600, 300), CW)
    pb.add_line((300, 300), (300, 150), CW)
    labels = [label(pb, '1"CW', (450, 294.4))]
    page = pb.page()
    page.segments += [
        Segment(9001, float("nan"), 1, 2, 3, CW, 0),
        Segment(9002, 5, 5, 5, 5, CW, 0),  # zero length
        Segment(9003, 1e9, 1e9, -1e9, 1e9, "w9.99|#zzzzzz||", 99999),  # unknown style, bad path id
        Segment(9004, 10, 10, 20, 20, "", -1),
        Segment(9005, 10, 10, 20, 20, "fill|#000000|", 0),
    ]
    page.texts.append(TextSpan(9999, "", (0, 0, 0, 0), 0.0, 0.0))
    bad = [replace(labels[0], bbox=(5, 5, 1, 1)), replace(labels[0], text_ids=[123456]),
           replace(labels[0], angle=float("nan")), replace(labels[0], size_in=None, system=None)]
    views = [plan_view((600, 600, 0, 0)), plan_view()]
    res = detect_pipes(page, labels + bad, views)
    assert isinstance(res, PipeDetectionResult)
    assert any(p.system == "CW" for p in res.pipes)


def test_output_is_deterministic():
    runs = analyze_variant("plan_exploded") if (GENERATED / "plan_exploded.pdf").exists() else None
    if runs is None:
        pytest.skip("generated fixtures missing")
    page, labels, views = runs[0].page, runs[0].labels, runs[0].views
    a = detect_pipes(page, labels, views)
    b = detect_pipes(page, list(labels), list(views))
    assert to_json(a) == to_json(b)


def test_50k_pipe_segments_under_5_seconds():
    page, labels, n_pipe = big_page()
    assert n_pipe >= 50_000
    t0 = time.perf_counter()
    res = detect_pipes(page, labels, [])
    dt = time.perf_counter() - t0
    assert dt < 5.0, f"{dt:.2f}s"
    san = [p for p in res.pipes if p.system == "SAN"]
    assert len(san) == 100 and all(p.size_in == 4.0 for p in san)
    assert len([p for p in res.pipes if p.system == "CW"]) == 60
    assert res.fittings == []  # the water risers only cross the waste mains


# =========================================================================== real / generated sets

SCAN_SET = Path(__file__).resolve().parents[2] / "samples" / "scan_set.pdf"


@pytest.mark.skipif(not SCAN_SET.exists(), reason="client sample set not present")
def test_client_raster_set_is_flagged_fast():
    from app.pipeline.pdf_extract import extract_page, open_pdf

    doc = open_pdf(str(SCAN_SET))
    try:
        for i in range(doc.page_count):
            page = extract_page(doc.load_page(i), i)
            t0 = time.perf_counter()
            res = detect_pipes(page, [], [])
            assert time.perf_counter() - t0 < 0.5
            assert res.pipes == [] and res.fittings == [] and res.warnings
    finally:
        doc.close()


def _variant_runs(name: str):
    if not (GENERATED / f"{name}.pdf").exists():
        pytest.skip("generated fixtures missing")
    return analyze_variant(name)


@pytest.fixture(scope="module")
def variant_metrics() -> dict:
    cache: dict = {}

    def get(name: str):
        if name not in cache:
            runs = _variant_runs(name)
            cache[name] = (runs, [score_page(r) for r in runs])
        return cache[name]

    return get


@pytest.mark.parametrize("name", VECTOR_VARIANTS)
def test_accuracy_on_generated_variants(name, variant_metrics):
    runs, metrics = variant_metrics(name)
    tot = combine(metrics)
    assert tot, "no counted views"
    assert tot["recall"] >= 0.99
    assert abs(tot["lf_err"]) <= 0.03, tot["lf_err"]
    assert tot["sys_acc"] >= 0.95, tot["sys_acc"]
    assert tot["size_acc"] >= 0.90, tot["size_acc"]
    assert tot["fp_ratio"] < 0.02, tot["fp_ratio"]
    assert not fitting_errors(tot["truth_fittings"], tot["det_fittings"]) or name == "set_basic"
    if name == "set_basic":  # one reducer on P1.1 has no label on its reduced side (11 of 12)
        bad = fitting_errors(tot["truth_fittings"], tot["det_fittings"])
        assert set(bad) <= {"reducer"} and abs(bad.get("reducer", (0, 0))[0] - bad.get("reducer", (0, 0))[1]) <= 1
    # LF by (system, size, existing) within 3 % for >= 90 % of the truth LF. plan_shx is exempt
    # (glyph text: no fixture tags to read); plan_exploded's random collinear splits make one
    # new->existing boundary ambiguous between two drawn joints (see report).
    floor = {"plan_shx": 0.85, "plan_exploded": 0.85}.get(name, 0.90)
    assert tot["keys_within_3pct"] >= floor, tot["keys_within_3pct"]
    for r in runs:
        assert r.seconds < 2.0


def test_pages_per_sheet_on_the_full_set(variant_metrics):
    runs, metrics = variant_metrics("set_basic")
    by_sheet = {m["sheet"]: m for m in metrics}
    for sheet in ("P1.0A", "P1.0B", "M1.0"):
        m = by_sheet[sheet]
        assert m["keys_within_3pct"] >= 0.98 and m["size_acc"] >= 0.99 and m["sys_acc"] == 1.0, sheet
        assert not fitting_errors(m["truth_fittings"], m["det_fittings"]), sheet
    # MP1.0 legend samples, G0.0 cover and P2.0 schedules produce nothing counted
    stats = {r.truth["sheet_number"]: r.result for r in runs}
    assert stats["P2.0"].pipes == []


def test_riser_views_fittings_match_truth(variant_metrics):
    runs, _ = variant_metrics("set_basic")
    r = next(x for x in runs if x.truth["sheet_number"] == "P1.1")
    riser_views = [v for v in r.views if v.kind == "riser"]
    assert len(riser_views) == 2

    def kind_of(x, y):
        for v in r.views:
            if v.bbox[0] <= x <= v.bbox[2] and v.bbox[1] <= y <= v.bbox[3]:
                return v.kind
        return None

    truth_kinds = {v["index"]: v["kind"] for v in r.truth["views"]}
    t = Counter(f["type"] for f in r.truth["fittings"] if truth_kinds[f["view_index"]] == "riser")
    d = Counter(f.type for f in r.result.fittings if kind_of(f.x, f.y) == "riser")
    assert d == t


def test_set_raster_returns_empty_with_warnings():
    if not (GENERATED / "set_raster.pdf").exists():
        pytest.skip("generated fixtures missing")
    for r in analyze_variant("set_raster"):
        assert r.result.pipes == [] and r.result.warnings


def test_style_stats_on_the_plan(variant_metrics):
    runs, _ = variant_metrics("set_basic")
    r = next(x for x in runs if x.truth["sheet_number"] == "P1.0A")
    cls = {s.style: s.classification for s in r.result.style_stats}
    assert cls["w1.40|#000000||"] == "SAN"
    assert cls["w0.70|#000000|6 3|"] == "VENT"
    assert cls["w0.70|#1f3fbf||"] == "CW"
    assert cls["w0.55|#a0186a||"] == "HWR"
    assert cls["w0.50|#7a7a7a||"] is None  # walls
    assert cls["w0.30|#7a7a7a|18 4 3 4|"] is None  # grid
    pipes_first = [s.classification is not None for s in r.result.style_stats]
    assert pipes_first == sorted(pipes_first, reverse=True)


# =========================================================================== regressions

LEADER = style_key(0.3)  # multileader pen: thinner than any pipe pen


def _multileader(pb: PageBuilder, text: str, tip, elbow, terminator: str = "arrow", landing: float = 8.0):
    """AutoCAD / Revit multileader: tip on the pipe -> elbow -> horizontal landing -> text.

    The landing runs from ``elbow`` away from the tip side; the text starts one landing
    gap (~1 text height) past its end. ``terminator``: arrow | dot | none."""
    side = 1.0 if elbow[0] >= tip[0] else -1.0
    end = (elbow[0] + side * landing, elbow[1])
    pb.add_polyline([tip, elbow, end], LEADER)
    if terminator == "arrow":
        ux, uy = elbow[0] - tip[0], elbow[1] - tip[1]
        L = math.hypot(ux, uy)
        ux, uy = ux / L, uy / L
        bx, by = tip[0] + ux * 4.0, tip[1] + uy * 4.0
        pb.add_polyline([tip, (bx - uy * 1.4, by + ux * 1.4), (bx + uy * 1.4, by - ux * 1.4)], LEADER, closed=True)
    elif terminator == "dot":
        pts = [(tip[0] + 1.0 * math.cos(k * math.pi / 4), tip[1] + 1.0 * math.sin(k * math.pi / 4)) for k in range(8)]
        pb.add_polyline(pts, LEADER, closed=True, curve=True)
    w = text_width(text, 7.0, "helv")
    cx = end[0] + side * (7.0 + w / 2)
    return label(pb, text, (cx, elbow[1]))


def _landing_sheet(pipe_pen: str, terminators=("arrow", "dot", "arrow", "none")) -> tuple[PageBuilder, list]:
    """CW main 1-1/2" -> 1-1/4" (drawn joint at x=500) with three 1" branches; every
    label sits on a multileader with a landing."""
    pb = PageBuilder()
    pb.add_line((100, 300), (500, 300), pipe_pen)
    pb.add_line((500, 300), (900, 300), pipe_pen)
    for x in (600, 700, 800):
        pb.add_line((x, 300), (x, 420), pipe_pen)
    t = list(terminators)
    labels = [
        _multileader(pb, '1-1/2" CW', (250, 300), (270, 260), t[0]),
        _multileader(pb, '1-1/4" CW', (850, 300), (870, 250), t[1]),
        _multileader(pb, '1" CW', (600, 380), (630, 350), t[2]),
        _multileader(pb, '1" CW', (700, 380), (730, 350), t[3]),
    ]
    return pb, labels


@pytest.mark.parametrize("pipe_pen", [CW, PEN], ids=["dedicated-pen", "shared-pen"])
@pytest.mark.parametrize("terminators", [("arrow", "dot", "arrow", "none"), ("arrow",) * 4, ("dot",) * 4])
def test_multileader_with_landing_votes_for_the_pipe_and_is_never_pipe(pipe_pen, terminators):
    """Labels on multileaders with a landing (the CAD default): the leader pen must not
    collect the votes, become a 'pipe' or make leader-elbow fittings."""
    pb, labels = _landing_sheet(pipe_pen, terminators)
    res = _run(pb, labels)
    by = {s.style: s for s in res.style_stats}
    assert by[LEADER].classification is None, by[LEADER]
    assert by[pipe_pen].classification in ("CW", "UNKNOWN") and by[pipe_pen].label_hits == 4
    assert all(p.style != LEADER for p in res.pipes)
    assert "elbow_other" not in _types(res)
    assert _types(res) == Counter({"tee": 3, "reducer": 1})
    assert (_pipe_near(res, (200, 300)).system, _pipe_near(res, (200, 300)).size_in) == ("CW", 1.5)
    assert _pipe_near(res, (650, 300)).size_in == 1.25
    for x in (600, 700, 800):  # labeled, or sized from its labeled look-alike siblings
        assert (_pipe_near(res, (x, 400)).system, _pipe_near(res, (x, 400)).size_in) == ("CW", 1.0)
    assert sum(_length(p.points) for p in res.pipes) == pytest.approx(800 + 3 * 120, abs=0.5)
    assert not any("could not be matched" in w for w in res.warnings)


def test_landing_detection_matches_the_single_segment_leader_case():
    """Same sheet with plain single-segment leaders (no landing): identical takeoff."""
    pb, labels = _landing_sheet(CW)
    pb2 = PageBuilder()
    pb2.add_line((100, 300), (500, 300), CW)
    pb2.add_line((500, 300), (900, 300), CW)
    for x in (600, 700, 800):
        pb2.add_line((x, 300), (x, 420), CW)
    labels2 = []
    for lab, tip in zip(labels, [(250, 300), (850, 300), (600, 380), (700, 380)]):
        lb = label(pb2, lab.raw, ((lab.bbox[0] + lab.bbox[2]) / 2, (lab.bbox[1] + lab.bbox[3]) / 2))
        pb2.add_arrow((lab.bbox[0] - 2.0, (lab.bbox[1] + lab.bbox[3]) / 2), tip, LEADER)
        labels2.append(lb)

    def summary(res):
        return sorted((p.system, p.size_in, round(_length(p.points), 1)) for p in res.pipes), _types(res)

    assert summary(_run(pb, labels)) == summary(_run(pb2, labels2))


def test_pipe_polyline_ending_near_a_label_is_not_a_landing_leader():
    """A short pipe polyline that ends beside its own label is still pipe."""
    pb = PageBuilder()
    pb.add_line((100, 300), (600, 300), CW)
    pb.add_polyline([(400, 300), (400, 260), (430, 260)], CW)  # branch with an elbow, ends at the text
    lab = label(pb, '1" CW', (430 + 7.0 + text_width('1" CW', 7.0, "helv") / 2, 260))
    res = _run(pb, [label(pb, '2" CW', (200, 294.4)), lab])
    assert _length(_pipe_near(res, (400, 280)).points) == pytest.approx(70, abs=0.5)
    assert _types(res) == Counter({"tee": 1, "elbow_90": 1})


def test_legend_samples_on_a_plan_sheet_are_not_pipes():
    pb = PageBuilder()
    pb.add_line((100, 300), (600, 300), CW)
    pb.add_line((100, 400), (600, 400), SAN)
    pb.add_line((900, 100), (960, 100), CW)  # the sheet's own legend: one sample per system
    pb.add_line((900, 120), (960, 120), SAN)
    pb.add_text("DOMESTIC COLD WATER", (1030, 100))
    pb.add_text("SANITARY WASTE", (1030, 120))
    labels = [label(pb, '1"CW', (300, 294.4)), label(pb, '4"S', (300, 394.4))]
    legend = Legend(line_types=[
        LegendLineType("CW", "DOMESTIC COLD WATER", (900, 98, 960, 102), style=CW, page=0),
        LegendLineType("SAN", "SANITARY WASTE", (900, 118, 960, 122), style=SAN, page=0),
    ])
    res = _run(pb, labels, legend=legend)
    assert sorted((p.system, round(_length(p.points))) for p in res.pipes) == [("CW", 500), ("SAN", 500)]
    assert not any("has no size" in w or "have no size" in w for w in res.warnings)
    # a sample box on ANOTHER page, or an LLM-read entry (no page), excludes nothing here
    for page in (3, None):
        other = Legend(line_types=[replace(lt, page=page) for lt in legend.line_types])
        assert len(_run(pb, labels, legend=other).pipes) == 4
    # a real pipe merely passing through a sample box is kept
    pb.add_line((880, 110), (1100, 110), CW)
    res = _run(pb, labels + [label(pb, '1"CW', (1050, 104.4))], legend=legend)
    assert _length(_pipe_near(res, (1000, 110)).points) == pytest.approx(220, abs=0.5)


def test_dash_dot_pen_defined_by_the_legend_is_a_pipe_with_a_single_label():
    hwr = style_key(0.5, "#000000", "8 3 0 3 0 3")  # dash-dot-dot
    vent = style_key(0.6, "#000000", "10 3 1.5 3")  # dash-dot
    pb = PageBuilder()
    pb.add_line((100, 300), (700, 300), hwr)
    pb.add_line((400, 300), (400, 150), hwr)
    pb.add_line((100, 500), (700, 500), vent)
    pb.add_line((100, 500), (100, 650), vent)
    # one label for the HWR pen; the vent pen carries none (split size/system notes elsewhere)
    labels = [label(pb, '1/2" HWR', (250, 294.4))]
    legend = Legend(line_types=[
        LegendLineType("HWR", "DOMESTIC HOT WATER RETURN", (0, 0, 50, 5), style=hwr),
        LegendLineType("VENT", "VENT", (0, 10, 50, 15), style=vent),
    ])
    res = _run(pb, labels, legend=legend)
    by = {s.style: s for s in res.style_stats}
    assert by[hwr].classification == "HWR" and by[vent].classification == "VENT"
    assert sorted(p.system for p in res.pipes) == ["HWR", "HWR", "VENT"]
    assert sum(_length(p.points) for p in res.pipes if p.system == "VENT") == pytest.approx(750, abs=0.5)
    # without the legend, a dash-dot pen with no labels is still a centre / grid line
    pb2 = PageBuilder()
    pb2.add_line((100, 300), (700, 300), hwr)
    pb2.add_line((100, 400), (700, 400), CW)
    res2 = _run(pb2, [label(pb2, '1"CW', (300, 394.4))])
    assert [p.system for p in res2.pipes] == ["CW"]
    assert next(s for s in res2.style_stats if s.style == hwr).classification is None


def _add_gray_grid(src: Path, dst: Path, specs: dict) -> None:
    """Copy ``src`` with a 0.25 pt #999999 ceiling / tile grid drawn into some views:
    ``specs`` = {page: (bbox, dx, dy, broken at intersections)}."""
    doc = kit.Document(src)
    try:
        for pno, ((x0, y0, x1, y1), dx, dy, broken) in specs.items():
            sh = doc[pno].new_shape()
            xs = [x0 + k * dx for k in range(int((x1 - x0) / dx) + 1)]
            ys = [y0 + k * dy for k in range(int((y1 - y0) / dy) + 1)]
            if broken:
                for y in ys:
                    for a, b in zip(xs[:-1], xs[1:]):
                        sh.draw_line((a, y), (b, y))
                for x in xs:
                    for a, b in zip(ys[:-1], ys[1:]):
                        sh.draw_line((x, a), (x, b))
            else:
                for y in ys:
                    sh.draw_line((x0, y), (x1, y))
                for x in xs:
                    sh.draw_line((x, y0), (x, y1))
            sh.finish(color=(0.6, 0.6, 0.6), width=0.25)
            sh.commit()
        doc.save(dst)
    finally:
        doc.close()


def test_dense_gray_background_grid_is_not_pipe(tmp_path):
    """A ceiling / tile grid collects a few stray label votes over a huge length: it must
    not become pipe (on real-size sets it inflated LF ~35x and added 10k+ fittings)."""
    if not (GENERATED / "set_basic.pdf").exists():
        pytest.skip("generated fixtures missing")
    import json
    import shutil

    truth = json.loads((GENERATED / "set_basic.truth.json").read_text())
    specs = {}
    for i, tp in enumerate(truth["pages"]):
        if tp["sheet_number"] in ("P1.0A", "P1.1"):
            v = max((v for v in tp["views"] if v["kind"] == "plan"),
                    key=lambda v: (v["bbox"][2] - v["bbox"][0]) * (v["bbox"][3] - v["bbox"][1]))
            p11 = tp["sheet_number"] == "P1.1"
            specs[i] = (tuple(v["bbox"]), 72.0 if p11 else 36.0, 72.0, p11)
    assert len(specs) == 2
    _add_gray_grid(GENERATED / "set_basic.pdf", tmp_path / "set_grid.pdf", specs)
    shutil.copy(GENERATED / "set_basic.truth.json", tmp_path / "set_grid.truth.json")
    clean, grid = analyze_variant("set_basic"), analyze_variant("set_grid", tmp_path)
    gray = style_key(0.25, "#999999")
    for i in specs:
        c, g = clean[i].result, grid[i].result
        stat = next(s for s in g.style_stats if s.style == gray)
        assert stat.classification is None, stat
        assert sum(_length(p.points) for p in g.pipes) == pytest.approx(sum(_length(p.points) for p in c.pipes), rel=0.005)
        assert _types(g) == _types(c)


def test_label_on_an_unclassified_pen_names_the_pen_in_the_warning():
    """No legend, one label on a dash-dot-dot HWR line: still not auto-classified (grid
    lines look the same) but the warning tells the estimator which pen to set."""
    hwr = style_key(0.5, "#000000", "8 3 0 3 0 3")
    pb = PageBuilder()
    pb.add_line((100, 300), (700, 300), hwr)
    for k in range(8):  # tick marks of an inline valve symbol drawn with the same pen
        pb.add_line((500 + 3 * k, 298.75), (500 + 3 * k, 301.25), hwr)
    pb.add_line((100, 400), (700, 400), CW)
    res = _run(pb, [label(pb, '1/2" HWR', (250, 294.4)), label(pb, '1"CW', (300, 394.4))])
    assert [p.system for p in res.pipes] == ["CW"]
    hint = [w for w in res.warnings if "Line styles" in w]
    assert hint == ["1 label (Hot Water Return) is on a line that wasn’t read as pipe (a thin dashed line). If "
                    "it’s pipe, set that line style in Line styles."], res.warnings
    # once the estimator marks the pen, the hint is gone
    res2 = _run(pb, [label(pb, '1/2" HWR', (250, 294.4))], settings=PipelineSettings(style_overrides={hwr: "HWR"}))
    assert {p.system for p in res2.pipes} == {"HWR"} and not any("Line styles" in w for w in res2.warnings)


@pytest.mark.parametrize("poche", ["stroked", "fill-only"])
def test_pipe_trimmed_at_a_wall_is_bridged_and_keeps_its_size(poche):
    """CAD convention: a pipe passing under a wall is trimmed at the wall faces. The short
    gap crossed only by the wall's two faces is bridged (one run, one size)."""
    pb = PageBuilder()
    pb.add_line((100, 300), (600, 300), CW)
    pb.add_line((300, 300), (300, 396.25), CW)  # branch trimmed at a 4.5 pt wall (y 398.5..403)
    pb.add_line((300, 403.75 + 1.5), (300, 520), CW)
    corners = [(100, 398.5), (600, 398.5), (600, 403), (100, 403)]
    if poche == "stroked":
        pb.add_polyline(corners, style_key(0.3, "#808080"), closed=True)
    else:  # filled poche without an outline: its fill outline crosses the gap
        pid = len(pb.paths)
        ids = []
        for a, b in zip(corners, corners[1:] + corners[:1]):
            ids.append(len(pb.segments))
            pb.segments.append(Segment(len(pb.segments), a[0], a[1], b[0], b[1], "fill|#999999|", pid, False))
        pb.paths.append(VPath(pid, (100, 398.5, 600, 403), "", "#999999", True, ids, 0, pid))
    labels = [label(pb, '2"CW', (450, 294.4)), label(pb, '1"CW', (305.6, 350), angle=90)]
    res = _run(pb, labels)
    branch = _pipe_near(res, (300, 480))
    assert (branch.system, branch.size_in) == ("CW", 1.0)
    assert _length(branch.points) == pytest.approx(220, abs=0.5)
    assert not any("has no size" in w or "have no size" in w for w in res.warnings)


def test_unexplained_short_gap_or_single_line_is_not_a_wall():
    """No wall faces, or just one line (a grid / door line), across the gap: two pipes."""
    for extra in ([], [((100, 401), (600, 401))]):
        pb = PageBuilder()
        pb.add_line((300, 300), (300, 396.25), CW)
        pb.add_line((300, 405.25), (300, 520), CW)
        for a, b in extra:
            pb.add_line(a, b, style_key(0.3, "#808080"))
        res = _run(pb, [label(pb, '1"CW', (305.6, 350), angle=90)])
        assert len(res.pipes) == 2, extra


def test_pipe_crossing_near_a_vertex_of_another_polyline_stays_a_crossing():
    """A dashed vent drawn as one many-vertex polyline crosses a waste branch; one of its
    collinear vertices happens to fall within snap distance of the branch. Same path:
    not a drafter's joint, so no 'cross' fitting (it depended on the vertex phase)."""
    for x0 in (400.0, 411.7):
        pb = PageBuilder()
        pts = [(x0 + k * (1930 - x0) / 42, 780.0) for k in range(43)]
        pb.add_polyline(pts, VENT)
        pb.add_line((580, 510), (580, 825), SAN)
        pb.add_line((300, 825), (1000, 825), SAN)
        labels = [label(pb, '3"V', (700, 774.4)), label(pb, '4"S', (585.6, 600), angle=90),
                  label(pb, '6"S', (800, 819.4))]
        res = _run(pb, labels, views=[plan_view((0, 0, 2400, 1200))])
        assert "cross" not in _types(res), (x0, _types(res))
        assert _types(res) == Counter({"tee": 1})
    # two vent BRANCHES (separate polylines) meeting the waste branch from both sides are a cross
    pb = PageBuilder()
    pb.add_polyline([(400, 780), (500, 780), (580, 780)], VENT)
    pb.add_polyline([(580, 780), (700, 780), (800, 780)], VENT)
    pb.add_line((580, 510), (580, 825), SAN)
    res = _run(pb, [label(pb, '3"V', (700, 774.4)), label(pb, '4"S', (585.6, 600), angle=90)],
               views=[plan_view((0, 0, 2400, 1200))])
    assert _types(res) == Counter({"cross": 1})


def test_pen_hint_describes_the_line_in_plain_words():
    """Warnings name a pen as the Line styles panel does ("thin dashed gray line", frontend
    lineStyles.ts ``describeLineStyle``), never "0.50 pt #7a7a7a"."""
    from app.pipeline.pipe_network import _color_name, _weight_name, describe_pen
    assert [_weight_name(w) for w in (0.25, 0.5, 1.0, 2.0, 0.0)] == ["fine", "thin", "medium", "heavy", "thin"]
    assert [_color_name(c) for c in ("#7a7a7a", "#000000", "", "#ff0000", "#0000ff", "#00a000", "bad")] == [
        "gray", "", "", "red", "blue", "green", ""]
    # the panel's hue / lightness cut-offs: dark orange is brown, dark yellow olive, cyan teal
    assert [_color_name(c) for c in ("#e0e0e0", "#7a4a10", "#e08020", "#6b6b10", "#00a0a0", "#ff00ff",
                                     "#ff0040")] == ["light gray", "brown", "orange", "olive", "teal",
                                                     "magenta", "red"]
    assert describe_pen(0.5, "", "#7a7a7a") == "thin solid gray line"
    assert describe_pen(1.0, "8 3 0 3", "#0000ff") == "medium dashed blue line"


def test_a_label_never_names_a_stroke_whose_layer_says_it_is_not_pipe():
    """A leader or a wall face drawn next to a pipe label (a scan's SCAN-ANNO leader, a CAD
    A-WALL line) is not what the label names: its vote goes to the pipe beside it."""
    for layer in ("A-WALL", "SCAN-ANNO"):
        pb = PageBuilder()
        pb.add_line((100, 300), (700, 300), PEN)
        pb.add_line((100, 291), (700, 291), style_key(0.35, "#000000", "", layer))
        res = _run(pb, [label(pb, '1"CW', (400, 294.5))])
        assert _pipe_near(res, (600, 300)).system == "CW", layer
        assert all(abs(p.points[0][1] - 291) > 1 for p in res.pipes)


def test_a_leader_points_past_a_scrap_at_its_tip():
    """A scrap shorter than the text at a leader's tip (an arrowhead piece, a traced leg of a
    bent leader) is not what the label names; the pipe the tip lands on is."""
    pb = PageBuilder()
    pb.add_line((100, 300), (700, 300), PEN)
    pb.add_line((420, 256), (420, 297), style_key(0.25))  # the leader, down from the label
    pb.add_line((418, 297), (421, 297.5), style_key(0.5, "#7a7a7a"))  # a scrap at its tip
    res = _run(pb, [label(pb, '1"CW', (420, 251))])
    assert _pipe_near(res, (600, 300)).system == "CW"


def test_leader_at_a_line_end_does_not_change_the_system_of_an_unbroken_line():
    """A leader whose arrow lands at the very end of a line labels what is drawn there (a
    stack, a riser), not the line, when a label along the line names another system and
    no joint lies between them: an unbroken stretch cannot change system. With a tee
    between them, the line still changes at the tee."""
    pb = PageBuilder()
    pb.add_line((300, 300), (420, 300), PEN)
    on_line = label(pb, '1"ID', (360, 294.4))  # the drain's own label, along it
    pb.add_arrow((446, 270), (420.2, 299.6))  # '2"V' leader, arrow at the drain's end
    labels = [on_line, label(pb, '2"V', (452, 266))]
    res = _run(pb, labels)
    assert [(p.system, p.size_in) for p in res.pipes] == [("ID", 1.0)]
    assert not [f for f in res.fittings if f.type == "reducer"]
    # with a tee between the leader's tip and the label, the change has a joint to sit at
    pb.add_line((400, 300), (400, 380), PEN)
    res = _run(pb, labels + [label(pb, '1"ID', (406, 340), 90)])
    assert _pipe_near(res, (310, 300)).system == "ID"
    assert _pipe_near(res, (415, 300)).system == "VENT"


def test_leader_at_a_branch_end_labels_the_main_through_that_corner():
    """The leader's arrow lands where a branch (with its own label along it) meets a main:
    it labels the main, not the end of the branch."""
    pb = PageBuilder()
    pb.add_line((300, 300), (420, 300), PEN)  # 3" waste branch ...
    pb.add_line((420, 220), (420, 380), PEN)  # ... ending on a vent stack drawn in plan
    branch = label(pb, '3"W', (360, 294.4))
    pb.add_arrow((446, 270), (419.7, 299.95))  # '2"V' leader at the corner, nearer the branch
    res = _run(pb, [branch, label(pb, '2"V', (452, 266))])
    assert (_pipe_near(res, (310, 300)).system, _pipe_near(res, (310, 300)).size_in) == ("SAN", 3.0)
    assert (_pipe_near(res, (415, 300)).system, _pipe_near(res, (415, 300)).size_in) == ("SAN", 3.0)
    assert (_pipe_near(res, (420, 240)).system, _pipe_near(res, (420, 240)).size_in) == ("VENT", 2.0)
