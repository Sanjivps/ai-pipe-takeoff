"""Riser marks, floor levels and floor-to-floor riser runs (app.pipeline.risers).

Scored against the extended synthetic set's truth (``extra.riser_marks``,
``extended.vertical_lf_by_system_size``): every plan riser mark found with its tag, level,
kind (turn / pass), direction, system and size, and the vertical LF per system / size exact.
"""
from __future__ import annotations

from collections import defaultdict

import pytest
from extended_helpers import analyze_set, pages_of

from app.pipeline import risers
from app.pipeline.types import PageData, TextSpan



# ----------------------------------------------------------------------------- levels

@pytest.mark.parametrize("text,expected", [
    ("PLUMBING PLAN - LEVEL 1", "LEVEL 1"),
    ("ENLARGED RESTROOM PLAN - LEVEL 2", "LEVEL 2"),
    ("SECOND FLOOR PLUMBING PLAN", "LEVEL 2"),
    ("3RD FLOOR PLAN", "LEVEL 3"),
    ("FLOOR 4 WASTE AND VENT", "LEVEL 4"),
    ("GROUND FLOOR", "LEVEL 1"),
    ("ROOF PLAN", "ROOF"),
    ("ROOF EL 28'-0\"", "ROOF"),
    ("BASEMENT PLUMBING PLAN", "BASEMENT"),
    ("MEZZANINE", "MEZZANINE"),
    ("PLUMBING PLAN", None),
    ("", None),
])
def test_level_name(text, expected):
    assert risers.level_name(text) == expected


@pytest.mark.parametrize("text,expected", [
    ("LEVEL 2 FF EL 14'-0\"", 14.0),
    ("FF EL. 114'-6\"", 114.5),
    ("EL: +100'-0\"", 100.0),
    ("EL -4'-3\"", -4.25),
    ("ELEV 12.5'", 12.5),
    ("EL 10'-6 1/2\"", 10.0 + 6.5 / 12.0),
    ("ROOF", None),
])
def test_parse_elevation(text, expected):
    got = risers.parse_elevation(text)
    assert (got is None) if expected is None else got == pytest.approx(expected)


def test_format_elevation():
    assert risers.format_elevation(14.0) == "14'-0\""
    assert risers.format_elevation(-2.5) == "-2'-6\""
    assert risers.format_elevation(None) == "?"


def _page(texts: list[tuple[str, tuple[float, float, float, float]]], size: float = 7.0) -> PageData:
    return PageData(index=0, width=1224, height=792, rotation=0, has_vector=True, is_raster=False, image="",
                    image_dpi=150, thumb="",
                    texts=[TextSpan(i, t, b, size, 0.0) for i, (t, b) in enumerate(texts)])


def test_find_levels_same_line_and_stacked_and_ignores_sentences():
    page = _page([
        ("LEVEL 2 FF EL 14'-0\"", (100, 100, 180, 107)),
        ("ROOF", (100, 50, 120, 57)),  # name over elevation
        ("EL 28'-0\"", (100, 59, 130, 66)),
        ("ALL PIPING ON LEVEL 1 IS BELOW GRADE AT EL 0'-0\" UNLESS NOTED OTHERWISE IN THE SPECS", (100, 300, 500, 307)),
    ])
    got = {d["name"]: d["elevation_ft"] for d in risers.find_levels(page)}
    assert got == {"LEVEL 2": 14.0, "ROOF": 28.0}


# ----------------------------------------------------------------------------- the extended set

def _extended() -> tuple[list[PageData], dict]:
    return pages_of("set_extended")


def test_levels_read_on_the_riser_diagram():
    pages, truth = _extended()
    p21 = next(i for i, tp in enumerate(truth["pages"]) if tp["sheet_number"] == "P2.1")
    got = {d["name"]: d["elevation_ft"] for d in risers.find_levels(pages[p21])}
    assert got == {lv["name"]: lv["elevation_ft"] for lv in truth["extended"]["levels"]}
    labels = risers.find_diagram_labels(pages[p21])
    assert {k: v for k, v in labels.items()} == {
        r["tag"]: r["label"] for r in truth["pages"][p21]["extra"]["riser_diagram"]["risers"]}
    for i, tp in enumerate(truth["pages"]):  # no level / diagram text on the other sheets
        if i != p21:
            assert risers.find_levels(pages[i]) == []
            assert risers.find_diagram_labels(pages[i]) == {}


def _found_marks() -> dict[str, list]:
    truth, analyses = analyze_set("set_extended")
    return {tp["sheet_number"]: [f for f in analyses[tp["sheet_number"]].fittings if f.type == "riser"]
            for tp in truth["pages"] if tp["extra"].get("riser_marks")}


def test_every_plan_riser_mark_is_found_with_its_facts():
    _, truth = _extended()
    found = _found_marks()
    for tp in truth["pages"]:
        marks = tp["extra"].get("riser_marks") or []
        if not marks:
            continue
        got = found[tp["sheet_number"]]
        assert len(got) == len(marks), tp["sheet_number"]
        for m in marks:
            hit = [f for f in got if abs(f.x - m["x"]) < 1.0 and abs(f.y - m["y"]) < 1.0]
            assert len(hit) == 1, (tp["sheet_number"], m["tag"])
            f = hit[0]
            r = f.meta["riser"]
            assert f.meta["tag"] == m["tag"]
            assert r["level"] == m["level"] and r["kind"] == m["kind"] and r["note"] == m["note"]
            assert f.system == m["system"] and f.size_in == m["size_in"]
            assert r["direction"] == ("down" if " DN" in m["note"] else "up")
            assert r["roof"] == ("ROOF" in m["note"])


def test_vertical_lf_matches_the_truth_exactly():
    _, truth = _extended()
    p21 = next(tp for tp in truth["pages"] if tp["sheet_number"] == "P2.1")
    levels, warnings = risers.resolve_levels(
        [("P2.1", {"name": lv["name"], "elevation_ft": lv["elevation_ft"]})
         for lv in p21["extra"]["riser_diagram"]["levels"]])
    marks = []
    for sheet, fits in _found_marks().items():
        for k, f in enumerate(fits):
            r = f.meta["riser"]
            marks.append(risers.RiserMark(
                id=f"{sheet}:{k}", sheet_id=sheet, sheet_label=sheet, x=f.x, y=f.y, tag=f.meta["tag"],
                level=r["level"], direction=r["direction"], kind=r["kind"], roof=r["roof"], system=f.system,
                size_in=f.size_in, page_size=(2448.0, 1584.0)))
    runs, more = risers.riser_runs(marks, levels)
    assert not warnings and not more
    got: dict[str, float] = defaultdict(float)
    for run in runs:
        assert run.problem is None and run.vertical_ft is not None
        got[f"{run.system}|{run.size_in:g}"] += run.vertical_ft
    assert dict(got) == truth["extended"]["vertical_lf_by_system_size"]
    by_tag = {r.tag: r for r in runs}
    for r in truth["extended"]["risers"]:
        run = by_tag[r["tag"]]
        assert (run.bottom_level, run.top_level) == (r["bottom_level"], r["top_level"])
        assert run.vertical_ft == r["vertical_lf"]
        assert "LF" in run.basis and r["tag"] in run.basis


# ----------------------------------------------------------------------------- riser_runs rules

LEVELS3 = [("P2.1", {"name": "LEVEL 1", "elevation_ft": 0.0}), ("P2.1", {"name": "LEVEL 2", "elevation_ft": 14.0}),
           ("P2.1", {"name": "ROOF", "elevation_ft": 28.0})]


def _mark(i: int, level, direction=None, kind="turn", tag=None, roof=False, **kw) -> risers.RiserMark:
    return risers.RiserMark(id=f"m{i}", sheet_id=f"s{i}", sheet_label=f"P{i}", x=100.0, y=100.0, tag=tag, level=level,
                            direction=direction, kind=kind, roof=roof, system=kw.pop("system", "SAN"),
                            size_in=kw.pop("size_in", 4.0), page_size=(1224.0, 792.0), **kw)


def _runs(marks, sheet_levels=LEVELS3, settings=(), typical=None):
    levels, w = risers.resolve_levels(sheet_levels, settings, typical)
    runs, w2 = risers.riser_runs(marks, levels)
    return runs, w + w2


def test_up_from_the_lowest_and_down_from_the_next_level_is_one_floor():
    runs, warnings = _runs([_mark(1, "LEVEL 1", "up", tag="WS-1"), _mark(2, "LEVEL 2", "down", tag="WS-1")])
    assert [r.vertical_ft for r in runs] == [14.0] and not warnings


def test_pass_and_up_to_roof():
    runs, _ = _runs([_mark(1, "LEVEL 1", "up", tag="VS-1"), _mark(2, "LEVEL 2", "up", "pass", "VS-1", roof=True)])
    assert runs[0].vertical_ft == 28.0 and runs[0].top_level == "ROOF"


def test_untagged_marks_at_the_same_place_on_adjacent_levels_are_one_riser():
    runs, _ = _runs([_mark(1, "LEVEL 1", "up"), _mark(2, "LEVEL 2", "down")])
    assert len(runs) == 1 and runs[0].vertical_ft == 14.0
    far = _mark(2, "LEVEL 2", "down")
    far.x = 900.0
    runs, _ = _runs([_mark(1, "LEVEL 1", "up"), far])
    assert sorted(r.vertical_ft for r in runs) == [14.0, 14.0]  # two risers, one floor each


def test_unknown_elevations_are_not_guessed():
    runs, warnings = _runs([_mark(1, "LEVEL 1", "up", tag="WS-1")], sheet_levels=[])
    assert runs[0].vertical_ft is None and runs[0].problem == "no elevation"
    assert any("Enter the floor elevations in Settings" in w for w in warnings)


def test_settings_levels_win_and_the_typical_height_fills_gaps():
    runs, _ = _runs([_mark(1, "LEVEL 1", "up", tag="WS-1")], settings=[{"name": "SECOND FLOOR", "elevation_ft": 13.5}])
    assert runs[0].vertical_ft == 13.5 and "project settings" in runs[0].basis
    runs, _ = _runs([_mark(1, "LEVEL 2", "up", tag="VS-1", roof=True)], sheet_levels=[], typical=12.0)
    assert runs[0].vertical_ft == 12.0 and (runs[0].bottom_level, runs[0].top_level) == ("LEVEL 2", "ROOF")


def test_typical_height_fills_from_the_nearest_known_level_not_level_1_at_zero():
    """A set drawn to a 100 ft datum (LEVEL 2 EL 114'-0", ROOF 128'-0") without LEVEL 1."""
    datum = [("P2.1", {"name": "LEVEL 2", "elevation_ft": 114.0}), ("P2.1", {"name": "ROOF", "elevation_ft": 128.0})]
    runs, _ = _runs([_mark(1, "LEVEL 1", "up", tag="WS-1"), _mark(2, "LEVEL 2", "down", tag="WS-1")],
                    sheet_levels=datum, typical=14.0)
    assert [r.vertical_ft for r in runs] == [14.0] and runs[0].bottom_elevation_ft == 100.0
    upper = [("P2.1", {"name": "LEVEL 2", "elevation_ft": 114.0}), ("P2.1", {"name": "LEVEL 3", "elevation_ft": 128.0})]
    runs, _ = _runs([_mark(1, "LEVEL 3", "up", tag="WS-2"), _mark(2, "LEVEL 4", "down", tag="WS-2")],
                    sheet_levels=upper, typical=14.0)
    assert [(r.vertical_ft, r.problem) for r in runs] == [(14.0, None)]
    tall_first = [("P2.1", {"name": "LEVEL 1", "elevation_ft": 0.0}), ("P2.1", {"name": "LEVEL 2", "elevation_ft": 18.0})]
    runs, _ = _runs([_mark(1, "LEVEL 2", "up", tag="WS-3"), _mark(2, "LEVEL 3", "down", tag="WS-3")],
                    sheet_levels=tall_first, typical=13.0)
    assert [r.vertical_ft for r in runs] == [13.0]


def test_typical_height_with_no_numbered_level_keeps_level_1_at_zero_or_above_a_basement():
    runs, _ = _runs([_mark(1, "LEVEL 1", "up", tag="WS-1"), _mark(2, "LEVEL 2", "down", tag="WS-1")],
                    sheet_levels=[], typical=12.0)
    assert runs[0].vertical_ft == 12.0 and runs[0].bottom_elevation_ft == 0.0
    base = [("P2.0", {"name": "BASEMENT", "elevation_ft": 88.0})]
    runs, _ = _runs([_mark(1, "BASEMENT", "up", tag="WS-4"), _mark(2, "LEVEL 1", "down", tag="WS-4")],
                    sheet_levels=base, typical=12.0)
    assert runs[0].vertical_ft == 12.0 and runs[0].top_elevation_ft == 100.0
    below = [("P2.0", {"name": "BASEMENT", "elevation_ft": -10.0})]
    runs, _ = _runs([_mark(1, "BASEMENT", "up", tag="WS-5"), _mark(2, "LEVEL 1", "down", tag="WS-5")],
                    sheet_levels=below, typical=12.0)
    assert runs[0].vertical_ft == 10.0  # LEVEL 1 stays at 0 above a basement printed below it


def test_down_from_the_lowest_level_is_flagged_not_counted():
    runs, warnings = _runs([_mark(1, "LEVEL 1", "down", tag="WS-9")])
    assert runs[0].vertical_ft is None and runs[0].problem == "no bottom"
    assert any("below the lowest level" in w for w in warnings)


def test_a_mark_without_direction_on_one_level_asks_for_levels():
    runs, warnings = _runs([_mark(1, "LEVEL 2", None, tag="X-1")])
    assert runs[0].problem == "one level" and warnings


def test_estimator_overrides():
    runs, _ = _runs([_mark(1, "LEVEL 1", "up", tag="WS-1", length_ft=9.5)])
    assert runs[0].vertical_ft == 9.5 and "entered by the estimator" in runs[0].basis
    runs, _ = _runs([_mark(1, "LEVEL 1", "up", tag="WS-1", top_level="ROOF")])
    assert runs[0].vertical_ft == 28.0


def test_conflicting_printed_elevations_warn():
    levels, warnings = risers.resolve_levels(
        [*LEVELS3, ("P1.0", {"name": "LEVEL 2", "elevation_ft": 14.0}), ("M1.0", {"name": "LEVEL 2", "elevation_ft": 15.0})])
    assert levels["LEVEL 2"].elevation_ft == 14.0 and any("more than one elevation" in w for w in warnings)


def test_no_riser_marks_on_the_base_sets():
    """The older synthetic sets have VTR notes in sentences and riser circles without notes:
    nothing there is a plan riser mark (their isometric riser diagrams give single-storey drops,
    tests/test_iso_risers.py)."""
    for name in ("set_basic", "plan_halfsize"):
        _, analyses = analyze_set(name)
        for sheet, analysis in analyses.items():
            assert not [f for f in analysis.fittings if f.type == "riser"
                        and (f.meta.get("riser") or {}).get("kind") != "drop"], (name, sheet)
            assert analysis.levels == []


def test_level_names_are_display_cased():
    from app.pipeline.risers import display_level

    assert display_level("LEVEL 1") == "Level 1"
    assert display_level("ROOF") == "Roof"
    assert display_level("SECOND FLOOR") == "Second Floor"
    assert display_level("LEVEL 2 FF") == "Level 2 FF"
    assert display_level("2ND FLOOR") == "2ND Floor"
    assert display_level("Mezzanine") == "Mezzanine"  # typed by the estimator: kept
