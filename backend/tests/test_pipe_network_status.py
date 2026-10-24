"""Track E of docs/realset/PLAN.md on hand-built pages: new vs existing from the line weight
(pen status), the point of connection, and leader resolution (gray leaders, straight landings,
arrows across terminal symbols, leaders landing on junctions, (E) leaders on the wrong pen)."""
from __future__ import annotations

import math

import pytest

from app.pdfdraw import text_width
from app.pipeline.pipe_network import detect_pipes
from app.pipeline.types import PipeDetectionResult
from tests.pipe_helpers import PageBuilder, label, plan_view, style_key

THIN = style_key(0.25)  # existing work
HEAVY = style_key(0.7)  # new work
LEADER = style_key(0.35)
GAS = style_key(0.7, "#bf9f00")


def _run(pb: PageBuilder, labels, views=None) -> PipeDetectionResult:
    return detect_pipes(pb.page(), labels, views if views is not None else [plan_view()])


def _length(points) -> float:
    return sum(math.dist(points[i], points[i + 1]) for i in range(len(points) - 1))


def _pipes_near(res: PipeDetectionResult, p, tol: float = 1.0):
    out = []
    for pipe in res.pipes:
        for a, b in zip(pipe.points[:-1], pipe.points[1:]):
            dx, dy = b[0] - a[0], b[1] - a[1]
            L2 = dx * dx + dy * dy
            t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2))
            if math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy)) <= tol:
                out.append(pipe)
                break
    return out


def _pipe_near(res: PipeDetectionResult, p, tol: float = 1.0):
    found = _pipes_near(res, p, tol)
    assert found, f"no pipe at {p}: {[x.points for x in res.pipes]}"
    return found[0]


def _existing_mains(pb: PageBuilder, y0: float = 600.0) -> list:
    """Three labelled existing mains in the thin pen, three systems (a status pen)."""
    labels = []
    for k, text in enumerate(['(E)4"S', '(E)2"CW', '(E)1"G']):
        y = y0 + 40 * k
        pb.add_line((100, y), (500, y), THIN)
        labels.append(label(pb, text, (300, y - 5.6)))
    return labels


def _new_mains(pb: PageBuilder, y0: float = 600.0) -> list:
    """Three labelled new pipes in the heavy pen."""
    labels = []
    for k, text in enumerate(['2"CW', '1"HW', '3"S']):
        y = y0 + 40 * k
        pb.add_line((700, y), (1100, y), HEAVY)
        labels.append(label(pb, text, (900, y - 5.6)))
    return labels


# =========================================================================== pen status

def test_existing_pen_marks_unlabelled_runs_existing_and_new_tie_ins_stay_new():
    pb = PageBuilder()
    labels = _existing_mains(pb) + _new_mains(pb)
    pb.add_line((100, 300), (700, 300), THIN)  # existing main ...
    labels.append(label(pb, '(E)4"S', (150, 294.4)))
    pb.add_line((300, 100), (600, 100), HEAVY)  # ... a new main ...
    labels.append(label(pb, '3"S', (500, 94.4)))
    pb.add_line((400, 100), (400, 300), HEAVY)  # ... tied into it by an unlabelled new branch
    pb.add_line((900, 150), (900, 400), THIN)  # unlabelled linework in the existing weight
    res = _run(pb, labels)
    tie_in = _pipe_near(res, (400, 200))
    assert (tie_in.system, tie_in.existing) == ("SAN", False)
    assert _pipe_near(res, (900, 300)).existing is True
    assert "existing-work line weight" in _pipe_near(res, (900, 300)).notes
    assert _pipe_near(res, (600, 300)).existing is True


def test_one_pen_per_system_is_not_a_status_pen():
    """Three (E) gas labels on the gas pen do not make the gas pen 'existing': unlabelled gas
    elsewhere stays new (a status pen must carry two or more systems)."""
    pb = PageBuilder()
    labels = []
    for k in range(3):
        y = 200 + 60 * k
        pb.add_line((100, y), (500, y), GAS)
        labels.append(label(pb, '(E)1"G', (300, y - 5.6)))
    labels += _new_mains(pb)
    pb.add_line((700, 200), (1000, 200), GAS)  # unlabelled new gas
    res = _run(pb, labels)
    assert _pipe_near(res, (850, 200)).existing is False


def test_many_new_labels_on_one_pen_do_not_make_an_existing_mains_branches_new():
    """One pen draws everything; ten new labels and a single (E) main. 91 % new labels do not
    make it the new-work pen while no other pen carries the existing work: the unlabelled branch
    off the (E) main stays existing, as before Track E."""
    pb = PageBuilder()
    pb.add_line((100, 100), (1100, 100), HEAVY)
    labels = [label(pb, '(E)2"CW', (200, 94.4))]
    pb.add_line((500, 100), (500, 250), HEAVY)  # unlabelled existing branch
    for k in range(10):
        x, y = 100 + 520 * (k // 5), 400 + 60 * (k % 5)
        pb.add_line((x, y), (x + 400, y), HEAVY)
        labels.append(label(pb, '3/4"CW', (x + 200, y - 5.6)))
    res = _run(pb, labels)
    assert _pipe_near(res, (500, 200)).existing is True
    assert _pipe_near(res, (150, 400)).existing is False

def test_mixed_pen_existing_propagates_through_two_unlabelled_branches():
    pb = PageBuilder()
    pb.add_line((100, 300), (700, 300), HEAVY)
    labels = [label(pb, '(E)4"S', (200, 294.4)), label(pb, '2"CW', (300, 494.4))]
    pb.add_line((100, 500), (600, 500), HEAVY)
    pb.add_line((400, 300), (400, 150), HEAVY)  # unlabelled branch off the existing main ...
    pb.add_line((400, 200), (550, 200), HEAVY)  # ... and a branch off that branch
    res = _run(pb, labels)
    assert _pipe_near(res, (400, 250)).existing is True
    assert _pipe_near(res, (500, 200)).existing is True
    assert _pipe_near(res, (500, 500)).existing is False


def test_new_and_existing_labels_cut_at_the_line_weight_change():
    """New 2"CW continuing into the existing 2"CW: the run changes where the line weight
    does (the point of connection), not at a drawn joint or halfway between the labels."""
    pb = PageBuilder()
    labels = _existing_mains(pb) + _new_mains(pb)
    pb.add_line((100, 300), (250, 300), HEAVY)
    pb.add_line((250, 300), (400, 300), HEAVY)  # a drawn joint at x=250
    pb.add_line((400, 300), (700, 300), THIN)
    labels += [label(pb, '2"CW', (150, 294.4)), label(pb, '(E)2"CW', (450, 294.4))]
    res = _run(pb, labels)
    new, old = _pipe_near(res, (300, 300)), _pipe_near(res, (500, 300))
    assert (new.existing, old.existing) == (False, True)
    assert _length(new.points) == pytest.approx(300, abs=0.5)
    assert _length(old.points) == pytest.approx(300, abs=0.5)


def test_unlabelled_stretch_in_the_existing_weight_is_split_off_a_new_run():
    pb = PageBuilder()
    labels = _existing_mains(pb) + _new_mains(pb)
    pb.add_line((100, 300), (400, 300), HEAVY)
    pb.add_line((400, 300), (700, 300), THIN)  # no label on the existing part
    labels.append(label(pb, '2"CW', (150, 294.4)))
    res = _run(pb, labels)
    new, old = _pipe_near(res, (300, 300)), _pipe_near(res, (500, 300))
    assert (new.existing, old.existing) == (False, True)
    assert (old.system, old.size_in) == ("CW", 2.0)
    assert _length(old.points) == pytest.approx(300, abs=0.5)


def test_pen_status_is_per_view():
    """The thin pen draws existing work in one view and new work in another (a riser view
    drawn with other pens): each view reads its own."""
    pb = PageBuilder()
    labels = _existing_mains(pb, 100)
    pb.add_line((100, 400), (500, 400), THIN)  # unlabelled, view 0
    for k, text in enumerate(['2"CW', '1"HW', '3"S']):
        y = 100 + 40 * k
        pb.add_line((700, y), (1100, y), THIN)
        labels.append(label(pb, text, (900, y - 5.6)))
    pb.add_line((700, 400), (1100, 400), THIN)  # unlabelled, view 1
    views = [plan_view((0, 0, 600, 792), vid=0), plan_view((620, 0, 1224, 792), vid=1)]
    res = _run(pb, labels, views)
    assert _pipe_near(res, (300, 400)).existing is True
    assert _pipe_near(res, (900, 400)).existing is False


def test_new_pipe_labelled_by_leaders_keeps_the_pen_from_reading_existing():
    """One pen draws existing and new water: the (E) mains are labelled along the pipe, the new
    branches by leaders. The leaders' new labels count against the pen's status, so an
    unlabelled branch in that pen stays new (the soil pen elsewhere carries new labels only)."""
    pb = PageBuilder()
    labels = _existing_mains(pb)
    for k, text in enumerate(['3"S', '4"S', '2"S']):
        y = 100 + 40 * k
        pb.add_line((700, y), (1100, y), HEAVY)
        labels.append(label(pb, text, (900, y - 5.6)))
    for k, (x, text) in enumerate([(200, '3/4"CW'), (300, '1"HW'), (400, '1/2"CW')]):
        pb.add_line((x, 300), (x, 450), THIN)  # new branches in the same pen ...
        pb.add_arrow((x + 30, 330), (x + 0.5, 380), LEADER)  # ... labelled by leaders
        labels.append(label(pb, text, (x + 30 + 0.5 * text_width(text, 7.0) + 2.0, 327)))
    pb.add_line((900, 300), (900, 450), THIN)  # unlabelled new branch
    res = _run(pb, labels)
    assert _pipe_near(res, (900, 400)).existing is False
    assert _pipe_near(res, (300, 420)).existing is False


def test_a_view_whose_own_labels_contradict_the_sheet_does_not_take_its_status():
    """The sheet's labels make the thin pen 'existing' (the overall plan), but the enlarged plan's
    only label on it is new: that view does not borrow the sheet's reading."""
    pb = PageBuilder()
    labels = _existing_mains(pb, 100) + _existing_mains(pb, 250) + _existing_mains(pb, 400) + _new_mains(pb, 100)
    pb.add_line((700, 600), (1100, 600), THIN)
    labels.append(label(pb, '2"CW', (900, 594.4)))
    pb.add_line((700, 700), (1100, 700), THIN)  # unlabelled, enlarged plan
    views = [plan_view((0, 0, 600, 792), vid=0), plan_view((620, 0, 1224, 792), vid=1)]
    pb.add_line((100, 700), (500, 700), THIN)  # unlabelled, overall plan
    res = _run(pb, labels, views)
    assert _pipe_near(res, (300, 700)).existing is True
    assert _pipe_near(res, (900, 700)).existing is False


# =========================================================================== leaders

def test_existing_leader_on_the_new_pen_moves_to_the_existing_pipe_beside_it():
    pb = PageBuilder()
    labels = _existing_mains(pb) + _new_mains(pb)
    pb.add_line((100, 300), (700, 300), THIN)
    pb.add_line((100, 306), (700, 306), HEAVY)
    labels += [label(pb, '(E)2"CW', (200, 294.4)), label(pb, '1"HW', (200, 317.0))]
    pb.add_arrow((520, 340), (500, 305.0), LEADER)  # lands between them, nearer the new pipe
    lead = label(pb, '(E)2"CW', (540, 346))
    res = _run(pb, labels + [lead])
    assert _pipe_near(res, (600, 300)).existing is True
    assert _pipe_near(res, (600, 306)).existing is False


def test_screened_gray_stroke_is_not_a_leader():
    """A light-gray background stroke from the text to another pipe (a wall, a fixture) is
    not the label's leader: the label names the pipe it sits on."""
    pb = PageBuilder()
    pb.add_line((100, 300), (700, 300), HEAVY)
    pb.add_line((100, 340), (700, 340), HEAVY)
    labels = [label(pb, '2"CW', (300, 294.4)), label(pb, '1"HW', (300, 334.4))]
    pb.add_arrow((310.5, 296), (340, 339.5), style_key(0.25, "#999999"))
    res = _run(pb, labels)
    assert (_pipe_near(res, (600, 300)).system, _pipe_near(res, (600, 300)).size_in) == ("CW", 2.0)


def test_gray_leaders_are_read_where_they_are_the_sheets_leader_pen():
    """A sheet that draws every leader in a light gray: arrowed gray strokes start at three or
    more labels, so gray is its leader pen and each label names the pipe its arrow touches."""
    pb = PageBuilder()
    gray = style_key(0.25, "#999999")
    labels = []
    for k, (x, text) in enumerate([(200, '3/4"CW'), (400, '1"HW'), (600, '1/2"CW')]):
        pb.add_line((x, 300), (x, 450), HEAVY)
        pb.add_line((x - 50, 470), (x + 50, 470), HEAVY)  # another pipe the text sits beside
        pb.add_arrow((x + 30, 462), (x + 0.5, 400), gray)
        labels.append(label(pb, text, (x + 30 + 0.5 * text_width(text, 7.0) + 2.0, 464)))
    labels += [label(pb, '2"S', (300, 465.0))]
    res = _run(pb, labels)
    for x, size in ((200, 0.75), (400, 1.0), (600, 0.5)):
        assert _pipe_near(res, (x, 350)).size_in == size

def test_straight_landing_with_an_arrowhead_is_a_leader():
    """A leader drawn straight out of the text's middle line (no bend) to an arrowhead on a
    pipe: the label names that pipe, not the one it happens to sit beside."""
    pb = PageBuilder()
    pb.add_line((100, 300), (700, 300), HEAVY)  # main the text sits beside
    pb.add_line((480, 200), (480, 400), HEAVY)
    labels = [label(pb, '2"CW', (600, 306))]
    w = text_width('3/4"CW', 7.0, "helv")
    lead = label(pb, '3/4"CW', (300, 294.0))
    x0 = 300 + w / 2 + 3.0
    pb.add_polyline([(x0, 294.0), (x0 + 12, 294.0), (478.5, 294.0)], LEADER)
    pb.add_polyline([(478.5, 294.0), (474.5, 292.6), (474.5, 295.4)], LEADER, closed=True)
    res = _run(pb, labels + [lead])
    assert _pipe_near(res, (480, 220)).size_in == 0.75
    assert _pipe_near(res, (200, 300)).size_in == 2.0


def test_arrow_on_a_terminal_symbol_reaches_the_pipe_ending_there():
    """A multileader's arrow on a fixture-connection circle at a pipe's end labels that pipe."""
    pb = PageBuilder()
    pb.add_line((100, 300), (500, 300), HEAVY)
    pb.add_line((300, 300), (300, 201), HEAVY)
    labels = [label(pb, '2"CW', (200, 294.4))]
    pb.add_circle((300.0, 195.5), 1.6, HEAVY, n=8)  # connection circle beyond the branch end
    tip = (301.7, 193.3)
    pb.add_polyline([tip, (330, 170), (340, 170)], LEADER)
    u = (330 - tip[0], 170 - tip[1])
    n = math.hypot(*u)
    u = (u[0] / n, u[1] / n)
    base = (tip[0] + 4.0 * u[0], tip[1] + 4.0 * u[1])
    pb.add_polyline([tip, (base[0] - 1.4 * u[1], base[1] + 1.4 * u[0]), (base[0] + 1.4 * u[1], base[1] - 1.4 * u[0])],
                    LEADER, closed=True)
    lead = label(pb, '1/2"CW', (340 + 7.0 + text_width('1/2"CW', 7.0, "helv") / 2, 170))
    res = _run(pb, labels + [lead])
    assert _pipe_near(res, (300, 250)).size_in == 0.5


def test_leader_on_a_junction_names_the_pipe_no_other_label_claims():
    """A vent label's arrow on the tee where the vent leaves the waste main: the main is
    claimed by its own waste label, so the label names the vent."""
    pb = PageBuilder()
    pb.add_line((100, 300), (700, 300), HEAVY)
    pb.add_line((400, 300), (400, 150), HEAVY)
    labels = [label(pb, '4"S', (200, 294.4)), label(pb, '4"S', (600, 294.4))]
    for y in (500, 600):  # vents in the same pen: the pen itself names no one system
        pb.add_line((100, y), (700, y), HEAVY)
        labels.append(label(pb, '2"V', (300, y - 5.6)))
    pb.add_polyline([(401.0, 301.0), (430, 330), (440, 330)], LEADER)
    pb.add_polyline([(401.0, 301.0), (401.0 + 3.8, 301.0 + 1.9), (401.0 + 1.9, 301.0 + 3.8)], LEADER, closed=True)
    lead = label(pb, '2"V', (440 + 7.0 + text_width('2"V', 7.0, "helv") / 2, 330))
    res = _run(pb, labels + [lead])
    vent = _pipe_near(res, (400, 200))
    assert (vent.system, vent.size_in) == ("VENT", 2.0)
    assert _pipe_near(res, (650, 300)).system == "SAN"
