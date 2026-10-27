"""In-line components on the traced pipes (app.pipeline.components).

Scored against the extended synthetic set's truth (``extra.components``): every counted
valve / union / strainer / P/T port found ON its pipe with the right type, system and size;
nothing invented; in-line cleanouts stay fixtures and take the pipe's system and size; the
valve fixtures the legend / tags produced are folded into the components (counted once).
"""
from __future__ import annotations

import math
from collections import Counter

import pytest
from extended_helpers import analyze_set

from app.pipeline import components
from app.systems import COMPONENT_TYPES, FITTING_TYPES, VALVE_TYPES



def _run(name: str):
    return analyze_set(name)


def test_vocabulary():
    assert set(COMPONENT_TYPES) <= set(FITTING_TYPES) and VALVE_TYPES <= set(COMPONENT_TYPES)
    assert components.type_from_words("BALANCING VALVE (CIRCUIT SETTER)") == "balancing_valve"
    assert components.type_from_words("CHECK VALVE (CV)") == "check_valve"
    assert components.type_from_words("Y-STRAINER") == "strainer"
    assert components.type_from_words("P/T PORT") == "pt_port"
    assert components.type_from_words("SHUT-OFF VALVE") == "valve"
    assert components.type_from_words("FLOOR DRAIN") is None


def test_every_counted_component_is_found_on_its_pipe():
    truth, out = _run("set_extended")
    want: Counter = Counter()
    got: Counter = Counter()
    for tp in truth["pages"]:
        analysis = out.get(tp["sheet_number"])
        found = [f for f in (analysis.fittings if analysis else []) if f.type in COMPONENT_TYPES]
        counted = {v["index"] for v in tp["views"] if v.get("counted")}
        truth_comps = [c for c in tp["extra"].get("components", []) if not c["fixture"]]
        for c in truth_comps:
            if c["counted"]:
                want[f"{c['type']}|{c['system']}|{c['size_in']:g}"] += 1
            hit = [f for f in found if abs(f.x - c["x"]) < 3.0 and abs(f.y - c["y"]) < 3.0]
            if c["counted"]:
                assert len(hit) == 1, (tp["sheet_number"], c["type"], c["x"], c["y"])
                f = hit[0]
                assert (f.type, f.system, f.size_in) == (c["type"], c["system"], c["size_in"])
                if c["tag"]:
                    assert f.meta.get("tag") == c["tag"]
                got[f"{f.type}|{f.system}|{f.size_in:g}"] += 1
        for f in found:  # nothing invented
            assert any(abs(f.x - c["x"]) < 3.0 and abs(f.y - c["y"]) < 3.0 for c in truth_comps), (
                tp["sheet_number"], f.type, f.x, f.y)
        assert counted or not found
    truth_tss = {k: v for k, v in truth["extended"]["components_by_type_system_size"].items()
                 if not k.startswith("cleanout|")}
    assert dict(want) == truth_tss
    assert dict(got) == truth_tss


def test_inline_cleanouts_take_the_pipe_and_valve_fixtures_are_folded_in():
    truth, out = _run("set_extended")
    cleanouts: Counter = Counter()
    for tp in truth["pages"]:
        analysis = out.get(tp["sheet_number"])
        if analysis is None:
            continue
        assert not [fx for fx in analysis.fixtures if fx.type == "valve"], tp["sheet_number"]
        for fx in analysis.fixtures:
            if fx.type == "cleanout" and fx.meta.get("on_pipe"):
                cleanouts[f"cleanout|{fx.system}|{fx.meta['size_in']:g}"] += 1
    assert dict(cleanouts) == {k: v for k, v in truth["extended"]["components_by_type_system_size"].items()
                               if k.startswith("cleanout|")}


@pytest.mark.parametrize("name", ["set_basic", "plan_rotated", "plan_halfsize", "plan_exploded", "plan_samestyle"])
def test_no_components_on_sets_without_valves(name):
    _, out = _run(name)
    for sheet, analysis in out.items():
        assert not [f for f in analysis.fittings if f.type in COMPONENT_TYPES], sheet


def test_no_pipes_no_components():
    res = components.detect_components(_empty_page(), [], [], [])
    assert res.components == [] and res.fixtures == []


def _empty_page():
    from app.pipeline.types import PageData

    return PageData(index=0, width=100, height=100, rotation=0, has_vector=False, is_raster=False, image="",
                    image_dpi=150, thumb="")


def test_cad_block_valves_on_a_reduced_print():
    """Tiny CAD valve blocks (end bars with a ball / a check flap between) on a reduced print,
    with the traced pipe a little off the drawn line: found from their bars; a pump circle
    between bars is not a valve."""
    from pipe_helpers import PageBuilder, plan_view

    from app.pipeline.types import DetectedPipe

    pb = PageBuilder()
    pen = "w0.50|#000000||"
    for k in range(6):
        pb.add_text("1/2\"CW", (300.0 + 30 * k, 400.0), size=3.4)
    xs = [(100.0, 128.8), (131.2, 158.8), (161.2, 178.8), (181.2, 200.0)]
    for a, b in xs:
        pb.add_line((a, 200.0), (b, 200.0), pen)

    def bars(x: float) -> None:
        pb.add_line((x - 1.2, 199.4), (x - 1.2, 200.6), pen)
        pb.add_line((x + 1.2, 199.4), (x + 1.2, 200.6), pen)

    def filled(pts) -> None:
        pid = pb.add_polyline(pts, "w0.40|#000000||", closed=True)
        pb.paths[pid].fill = "#000000"

    bars(130.0)  # ball valve: a filled ball and a lever
    filled([(130.0 + 0.6 * math.cos(t), 200.0 + 0.6 * math.sin(t)) for t in [k * math.pi / 4 for k in range(8)]])
    pb.add_polyline([(130.0, 199.4), (130.0, 198.8), (131.4, 198.8)], pen)
    bars(160.0)  # check valve: a flap across with a filled arrowhead
    pb.add_line((158.9, 199.45), (161.1, 200.55), pen)
    filled([(160.3, 200.45), (161.1, 200.55), (160.6, 199.85)])
    bars(180.0)  # pump: a circle bigger than the bars with a triangle in it
    pb.add_circle((180.0, 200.0), 1.3, pen)
    filled([(179.4, 199.4), (180.8, 200.0), (179.4, 200.6)])

    pipe = DetectedPipe(points=[(100.0, 199.0), (200.0, 199.0)], system="CW", size_in=0.75, style=pen, view_id=0)
    res = components.detect_components(pb.page(), [pipe], [], [plan_view()])
    got = sorted((round(c.x), c.type, c.system, c.size_in) for c in res.components)
    assert got == [(130, "ball_valve", "CW", 0.75), (160, "check_valve", "CW", 0.75)]


def test_a_valve_chained_to_its_neighbours_is_still_found():
    """A shutoff valve (bow-tie) right after a check valve on a small pipe, a leader landing
    on it and a row of another pipe's symbols just above: one cluster wider than a symbol.
    Its pieces on the pipe are read again, each symbol on its own: the bow-tie is a shutoff
    (gate) valve and the check valve beside it stays a check valve."""
    from pipe_helpers import PageBuilder, plan_view

    from app.pipeline.types import DetectedPipe

    pb = PageBuilder()
    pen = "w0.50|#000000||"
    for k in range(6):
        pb.add_text("1/2\"HWR", (300.0 + 30 * k, 400.0), size=3.4)
    for a, b in ((100.0, 120.0), (123.24, 124.56), (127.92, 160.0)):
        pb.add_line((a, 200.0), (b, 200.0), pen)
    lo, hi = 199.22, 200.78
    pb.add_line((120.0, lo), (120.0, hi), pen)  # check valve: two bars, a flap and an arrowhead
    pb.add_line((123.24, lo), (123.24, hi), pen)
    pb.add_line((120.0, lo), (123.24, hi), pen)
    pid = pb.add_polyline([(123.24, hi), (121.0, 200.2), (121.3, 199.4)], "w0.40|#000000||", closed=True)
    pb.paths[pid].fill = "#000000"
    for x in (124.56, 127.92):  # bow-tie: two bars joined corner to corner
        pb.add_line((x, lo), (x, hi), pen)
    pb.add_line((124.56, lo), (127.92, hi), pen)
    pb.add_line((124.56, hi), (127.92, lo), pen)
    pb.add_line((126.2, 194.0), (126.2, 198.9), "w0.35|#000000||")  # a leader landing on it
    for k in range(16):  # another pipe's symbols just above
        x = 112.0 + 1.5 * k
        pb.add_line((x, 192.8), (x, 194.0), pen)
    pipe = DetectedPipe(points=[(100.0, 200.0), (160.0, 200.0)], system="HWR", size_in=0.5, style=pen, view_id=0)
    res = components.detect_components(pb.page(), [pipe], [], [plan_view()])
    got = sorted((round(c.x), c.type) for c in res.components)
    assert got == [(122, "check_valve"), (126, "gate_valve")], got


def _text_page(n: int = 20, size: float = 4.0):
    """A page whose only content is lettering of ``size`` (sets the text height em)."""
    from app.pipeline.types import PageData, TextSpan

    texts = [TextSpan(i, "NOTE", (10.0, 10.0 + 8 * i, 30.0, 10.0 + 8 * i + size), size, 0.0) for i in range(n)]
    return PageData(index=0, width=600, height=400, rotation=0, has_vector=True, is_raster=False, image="",
                    image_dpi=150, thumb="", texts=texts)


@pytest.mark.parametrize("system, kept", [("CW", True), ("HW", True), ("VENT", False), ("CD", False),
                                          ("SAN", False)])
def test_untagged_hose_bibb_needs_a_water_pipe_end(system, kept):
    """A legend-symbol hit of a terminal device is a hose bibb only at the end of a pipe it
    serves: the same graphic at a vent or condensate end is another mark."""
    from app.pipeline.types import DetectedFixture, DetectedPipe

    pipe = DetectedPipe(points=[(100.0, 200.0), (200.0, 200.0)], system=system, size_in=0.75)
    hb = DetectedFixture(bbox=(201.0, 196.0, 207.0, 204.0), type="hose_bibb", source="symbol", confidence=0.8)
    far = DetectedFixture(bbox=(400.0, 300.0, 406.0, 308.0), type="hose_bibb", source="symbol", confidence=0.8)
    tagged = DetectedFixture(bbox=(400.0, 100.0, 406.0, 108.0), type="hose_bibb", tag="HB", source="tag")
    res = components.detect_components(_text_page(), [pipe], [hb, far, tagged], [])
    got = [f for f in res.fixtures if f.type == "hose_bibb"]
    assert (hb in got) is kept
    assert far not in got  # no pipe anywhere near it
    assert tagged in got  # a tagged one is never second-guessed


def test_cleanout_takes_the_drain_it_sits_on_not_a_vent_or_its_own_strokes():
    from app.pipeline.types import DetectedFixture, DetectedPipe

    pipes = [DetectedPipe(points=[(100.0, 200.0), (300.0, 200.0)], system="VENT", size_in=2.0),
             DetectedPipe(points=[(200.0, 201.2), (200.0, 300.0)], system="SAN", size_in=3.0),
             DetectedPipe(points=[(199.0, 200.5), (201.0, 200.5)], system="UNKNOWN", size_in=None)]  # the symbol's tick
    co = DetectedFixture(bbox=(199.0, 199.0, 201.5, 201.5), type="cleanout", tag="WCO", source="tag")
    res = components.detect_components(_text_page(), pipes, [co], [])
    [out] = [f for f in res.fixtures if f.type == "cleanout"]
    assert out.system == "SAN" and out.meta.get("size_in") == 3.0


def test_one_symbol_box_is_one_valve():
    """A valve found twice from two touching runs, its two centres more than half a letter
    apart but the same symbol box, counts once; two valves side by side stay two."""
    ball = (421.06, 255.1, 423.63, 257.06)
    assert components._same_box(ball, (421.07, 255.11, 423.62, 257.05))
    check = (423.58, 255.56, 427.82, 257.21)  # the check valve drawn right after it
    assert not components._same_box(ball, check)
    assert not components._same_box(ball, (430.0, 255.1, 432.6, 257.1))
