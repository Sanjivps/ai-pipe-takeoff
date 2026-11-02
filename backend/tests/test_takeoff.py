"""Tests for the takeoff engine (catalog, compute) and the CSV / XLSX / marked-PDF exports."""
from __future__ import annotations

import csv
import io
import math
import time
from pathlib import Path

import numpy as np
import pytest
from openpyxl import load_workbook

from app.schemas import MaterialRule, ScaleOut, Takeoff
from app.systems import SYSTEMS
from app.takeoff.catalog import default_materials, find_rule_by_material, material_for
from app.takeoff.compute import build_takeoff, natural_sort_key, sheet_label
from app.takeoff.export import CSV_COLUMNS, MarkedPage, _lf, to_csv, to_marked_pdf, to_xlsx
from tests import pdf_testkit as kit
from tests.takeoff_helpers import (
    NO_SCALE,
    NTS,
    fitting,
    fixture,
    make_source_pdf,
    pipe,
    settings,
    sheet,
    view,
)
from tests.timing import budget

SCAN_SET = Path(__file__).resolve().parents[2] / "samples" / "scan_set.pdf"


def _lines(t: Takeoff, category: str) -> list:
    return [line for line in t.lines if line.category == category]


def _one(t: Takeoff, category: str, **match) -> object:
    found = [ln for ln in _lines(t, category) if all(getattr(ln, k) == v for k, v in match.items())]
    assert len(found) == 1, f"expected one {category} line matching {match}, got {found}"
    return found[0]


# ====================================================================== catalog

class TestCatalog:
    def test_every_system_has_a_default_material(self):
        rules = default_materials()
        for code in SYSTEMS:
            for size in (None, 0.5, 2.0, 2.5, 6.0):
                rule = material_for(code, size, rules)
                assert rule is not None, (code, size)
                assert rule.stick_length_ft > 0
                assert rule.unit_cost_per_ft == 0  # defaults are unpriced

    def test_defaults_are_fresh_copies(self):
        first = default_materials()
        first[0].material = "changed"
        assert default_materials()[0].material != "changed"

    def test_documented_defaults(self):
        assert material_for("SAN", 4.0).material == "PVC DWV Sch 40"
        assert material_for("CW", 0.75).material == "Copper Type L (ASTM B88)"
        gas = material_for("GAS", 1.0)
        assert gas.material == "Black Steel Sch 40 (ASTM A53)" and gas.stick_length_ft == 21
        assert material_for("UNKNOWN", None).material == "Unspecified"

    def test_size_split_is_inclusive_and_contiguous(self):
        rules = default_materials()
        assert material_for("HHW", 2.0, rules).material.startswith("Copper")
        assert material_for("HHW", 2.25, rules).material.startswith("Black Steel")
        assert material_for("CHW", 4.0, rules).material.startswith("Black Steel")
        assert material_for("HHW", None, rules).material.startswith("Copper")  # unsized -> first rule

    def test_first_match_wins_and_matching_is_case_insensitive(self):
        rules = [
            MaterialRule(system="san", max_size_in=3.0, material="PVC", stick_length_ft=20),
            MaterialRule(system="SAN", material="Cast Iron No-Hub", stick_length_ft=10),
            MaterialRule(system="SAN", material="Never reached"),
        ]
        assert material_for("SAN", 2.0, rules).material == "PVC"
        assert material_for(" san ", 4.0, rules).material == "Cast Iron No-Hub"
        assert material_for("VENT", 2.0, rules) is None
        assert material_for("SAN", 2.0, []) is None

    def test_invalid_size_is_treated_as_unsized(self):
        rules = [MaterialRule(system="SAN", min_size_in=3.0, material="Big")]
        assert material_for("SAN", float("nan"), rules).material == "Big"
        assert material_for("SAN", -1.0, rules).material == "Big"
        assert material_for("SAN", 2.0, rules) is None

    def test_find_rule_by_material_prefers_system(self):
        rules = [
            MaterialRule(system="CW", material="Copper Type L", stick_length_ft=20),
            MaterialRule(system="HHW", material="copper type l", stick_length_ft=12),
        ]
        assert find_rule_by_material("COPPER TYPE L", rules, "HHW").stick_length_ft == 12
        assert find_rule_by_material("Copper Type L", rules, "GAS").stick_length_ft == 20
        assert find_rule_by_material("PEX", rules) is None
        assert find_rule_by_material("  ", rules) is None


# ====================================================================== compute

class TestPipeLines:
    def test_grouping_waste_and_sticks(self):
        s = sheet("P1.0")
        t = build_takeoff(
            "proj", [s],
            [pipe(s.id, 30.0, "SAN", 4.0), pipe(s.id, 12.5, "SAN", 4.0), pipe(s.id, 10.0, "SAN", 3.0)],
            [], [], settings(waste_factor_pct=10.0),
        )
        line = _one(t, "pipe", size_in=4.0)
        assert line.description == '4" PVC DWV Sch 40 — Sanitary / Waste'
        assert line.system == "SAN" and line.system_name == "Sanitary / Waste"
        assert line.material == "PVC DWV Sch 40"
        assert line.quantity == pytest.approx(42.5)
        assert line.unit == "LF" and line.waste_pct == 10.0
        assert line.quantity_with_waste == pytest.approx(46.75)
        assert line.sticks == 3
        assert line.size_label == '4"'
        assert line.sheets == ["P1.0"]
        assert len(_lines(t, "pipe")) == 2

    def test_sticks_ignore_float_noise_at_exact_multiples(self):
        s = sheet()
        third = 40.0 / 3.0
        t = build_takeoff("p", [s], [pipe(s.id, third, "CW", 1.0) for _ in range(3)], [], [], settings())
        line = _one(t, "pipe")
        assert line.quantity == pytest.approx(40.0)
        assert line.sticks == 2

    def test_material_override_gets_its_own_line_and_catalog_data(self):
        s = sheet()
        rules = default_materials() + [
            MaterialRule(system="SAN", material="Cast Iron No-Hub (CISPI 301)", stick_length_ft=10, unit_cost_per_ft=9.5)
        ]
        t = build_takeoff(
            "p", [s],
            [
                pipe(s.id, 20.0, "SAN", 4.0),
                pipe(s.id, 25.0, "SAN", 4.0, material="Cast Iron No-Hub (CISPI 301)"),
                pipe(s.id, 5.0, "SAN", 4.0, material="Mystery Pipe"),
                pipe(s.id, 7.0, "SAN", 4.0, material="pvc dwv sch 40"),  # same as rule -> merges
            ],
            [], [], settings(materials=rules),
        )
        ci = _one(t, "pipe", material="Cast Iron No-Hub (CISPI 301)")
        assert ci.sticks == 3 and ci.unit_cost == 9.5 and ci.extended_cost == pytest.approx(237.5)
        mystery = _one(t, "pipe", material="Mystery Pipe")
        assert mystery.sticks == 1 and mystery.unit_cost is None  # stick length falls back to the system rule
        assert _one(t, "pipe", material="PVC DWV Sch 40").quantity == pytest.approx(27.0)

    def test_unsized_and_unknown_pipe(self):
        s = sheet()
        t = build_takeoff("p", [s], [pipe(s.id, 7.0, "UNKNOWN", None), pipe(s.id, 3.0, "CW", None)], [], [], settings())
        unknown = _one(t, "pipe", system="UNKNOWN")
        assert unknown.description == "Unspecified, no size — No system"
        assert unknown.size_in is None and unknown.size_label is None
        assert "1 pipe (7.0 LF) on P1.0 has no system. Set the system before you export." in t.warnings
        assert "2 pipes (10.0 LF) on P1.0 have no size. Set the size before you export." in t.warnings


class TestExistingPipe:
    def _data(self):
        s = sheet("P1.0")
        pipes = [pipe(s.id, 40.0, "CW", 0.75), pipe(s.id, 15.0, "CW", 0.75, existing=True)]
        return s, pipes

    def test_excluded_by_default_with_note(self):
        s, pipes = self._data()
        t = build_takeoff("p", [s], pipes, [], [], settings())
        assert [ln.existing for ln in _lines(t, "pipe")] == [False]
        assert t.summary.total_pipe_ft == pytest.approx(40.0)
        assert "1 existing pipe (15.0 LF) is not included." in t.warnings

    def test_included_as_separate_flagged_lines(self):
        s, pipes = self._data()
        t = build_takeoff("p", [s], pipes, [], [], settings(hanger_spacing_ft=8.0), include_existing=True)
        new = _one(t, "pipe", existing=False)
        old = _one(t, "pipe", existing=True)
        assert new.quantity == pytest.approx(40.0) and old.quantity == pytest.approx(15.0)
        assert old.description == '(E) 3/4" Copper Type L (ASTM B88) — Domestic Cold Water'
        assert t.summary.total_pipe_ft == pytest.approx(55.0)
        assert t.summary.by_system_ft == {"CW": pytest.approx(55.0)}
        assert _one(t, "hanger", existing=True).quantity == 2
        assert not any("Existing (E)" in w or "existing pipe" in w.lower() for w in t.warnings)

    def test_argument_overrides_project_setting(self):
        s, pipes = self._data()
        on = settings(include_existing=True)
        assert len(_lines(build_takeoff("p", [s], pipes, [], [], on), "pipe")) == 2
        assert len(_lines(build_takeoff("p", [s], pipes, [], [], on, include_existing=False), "pipe")) == 1


class TestExistingFittings:
    def test_excluded_by_default_and_flagged_when_included(self):
        s = sheet("P1.0")
        fits = [fitting(s.id, "tee", "SAN", 4.0), fitting(s.id, "tee", "SAN", 4.0, existing=True)]
        t = build_takeoff("p", [s], [], fits, [], settings())
        assert [ln.existing for ln in _lines(t, "fitting")] == [False] and t.summary.fittings == 1
        assert "1 existing fitting is not included." in t.warnings
        t = build_takeoff("p", [s], [], fits, [], settings(), include_existing=True)
        old = _one(t, "fitting", existing=True)
        assert old.description == '(E) 4" Combination wye & 1/8 bend — Sanitary / Waste' and old.quantity == 1
        assert t.summary.fittings == 2


class TestBySheet:
    def test_quantities_per_sheet_add_up(self):
        a, b = sheet("P1.0"), sheet("P1.1", page_index=1)
        t = build_takeoff(
            "p", [a, b],
            [pipe(a.id, 30.0, "CW", 1.0), pipe(b.id, 12.5, "CW", 1.0), pipe(b.id, 5.0, "SAN", 4.0)],
            [fitting(a.id, "elbow_90", "CW", 1.0), fitting(b.id, "elbow_90", "CW", 1.0), fitting(b.id, "elbow_90", "CW", 1.0)],
            [fixture(a.id, "water_closet", "WC-1"), fixture(b.id, "water_closet", "WC-1")],
            settings(hanger_spacing_ft=8.0),
        )
        cw = _one(t, "pipe", system="CW")
        assert cw.by_sheet == {"P1.0": 30.0, "P1.1": 12.5}
        assert _one(t, "fitting", item_type="elbow_90").by_sheet == {"P1.0": 1.0, "P1.1": 2.0}
        wc = _one(t, "fixture", item_type="water_closet")
        assert wc.tag == "WC-1" and wc.by_sheet == {"P1.0": 1.0, "P1.1": 1.0}
        for line in t.lines:  # hangers are apportioned so sheets add up exactly
            assert sum(line.by_sheet.values()) == pytest.approx(line.quantity)
        hanger = _one(t, "hanger", system="CW")
        assert hanger.quantity == 6 and all(float(v).is_integer() for v in hanger.by_sheet.values())


class TestSheetsAndWarnings:
    def test_unmeasured_pipe_gives_one_warning_per_sheet(self):
        plan = sheet("P1.1", views=[view(1), view(2, "riser", scale=NTS)])
        t = build_takeoff(
            "p", [plan],
            [pipe(plan.id, None, "SAN", 3.0, view_id=2) for _ in range(6)] + [pipe(plan.id, 10.0, "SAN", 3.0)],
            [], [], settings(),
        )
        assert [w for w in t.warnings if w.startswith("P1.1")] == [
            "P1.1: 6 pipes are in not-to-scale views (risers, details) and have no length."
        ]
        assert t.summary.total_pipe_ft == pytest.approx(10.0)

    def test_sheet_without_scale(self):
        unscaled = sheet("P2.0", scale=NO_SCALE)
        empty_plan = sheet("P2.1", scale=NO_SCALE)
        schedule = sheet("P0.1", scale=NO_SCALE, sheet_type="schedule")
        riser = sheet("P3.0", scale=NTS, sheet_type="riser")
        t = build_takeoff(
            "p", [unscaled, empty_plan, schedule, riser],
            [pipe(unscaled.id, None) for _ in range(3)], [], [], settings(),
        )
        assert t.warnings == [
            "P2.0 has no scale, so 3 pipes have no length. Set the sheet scale to include them.",
            "P2.1 has no scale. Set the sheet scale before measuring pipe.",
        ]

    def test_view_level_scale_counts_as_scaled(self):
        s = sheet("P1.0", scale=NO_SCALE, views=[view(1)])
        assert build_takeoff("p", [s], [], [], [], settings()).warnings == []

    def test_scale_warning_is_surfaced_until_calibrated(self):
        note = "This page is 11x17, which is often a half-size print. Check the scale by calibrating a known dimension."
        half = ScaleOut(pts_per_ft=18.0, source="text", warning=note)
        calibrated = ScaleOut(pts_per_ft=9.0, source="calibrated", warning=note)
        t = build_takeoff("p", [sheet("P1.0", scale=half), sheet("P1.1", scale=calibrated)], [], [], [], settings())
        assert t.warnings == [f"P1.0: {note}"]

    def test_raster_sheet_without_items_is_flagged_once(self):
        scanned = sheet("P1.0", is_raster=True, scale=NO_SCALE)
        worked = sheet("P1.1", is_raster=True)
        cover = sheet("G0.0", is_raster=True, scale=NO_SCALE, sheet_type="cover")
        t = build_takeoff("p", [scanned, worked, cover], [pipe(worked.id, 12.0)], [], [], settings())
        assert t.warnings == [
            "P1.0 is a scanned sheet with no takeoff items yet. Set its scale and take it off with the manual tools."
        ]

    def test_many_untouched_scans_are_summarized(self):
        scans = [sheet(f"P{i}", is_raster=True, scale=NO_SCALE, page_index=i) for i in range(1, 9)]
        t = build_takeoff("p", scans, [], [], [], settings())
        assert t.warnings == [
            "8 scanned sheets have no takeoff items yet (P1, P2, P3, P4, P5, P6 and 2 more). Set their scale and "
            "take them off with the manual tools."
        ]

    def test_excluded_and_unknown_sheets_do_not_count(self):
        inc = sheet("P1.0")
        exc = sheet("P0.0", included=False, scale=NO_SCALE)
        t = build_takeoff(
            "p", [exc, inc],
            [pipe(inc.id, 10.0), pipe(exc.id, 99.0), pipe("ghost", 50.0), pipe(exc.id, None)],
            [fitting(exc.id), fitting("ghost")],
            [fixture(exc.id), fixture("ghost")],
            settings(),
        )
        assert t.summary.total_pipe_ft == pytest.approx(10.0)
        assert t.summary.fittings == 0 and t.summary.fixtures == 0
        assert t.sheets_included == ["P1.0"]
        assert t.warnings == []

    def test_sheet_labels_are_natural_sorted_with_page_fallback(self):
        sheets = [sheet("P1.10"), sheet("P1.2"), sheet(None, page_index=2), sheet("P1.1")]
        t = build_takeoff("p", sheets, [pipe(s.id, 5.0) for s in sheets], [], [], settings())
        assert _one(t, "pipe").sheets == ["P1.1", "P1.2", "P1.10", "Sheet 3 (unnumbered)"]
        assert t.sheets_included == ["P1.10", "P1.2", "Sheet 3 (unnumbered)", "P1.1"]  # input (set) order
        assert sorted(["P-101", "P-9", "P-10"], key=natural_sort_key) == ["P-9", "P-10", "P-101"]
        assert sheet_label(sheet("  ", page_index=0)) == "Sheet 1 (unnumbered)"


class TestHangers:
    def test_ceil_per_system_and_size(self):
        s = sheet()
        t = build_takeoff(
            "p", [s],
            [pipe(s.id, 42.5, "SAN", 4.0), pipe(s.id, 8.0, "SAN", 2.0), pipe(s.id, 16.0, "CW", 0.5)],
            [], [], settings(hanger_spacing_ft=8.0, waste_factor_pct=25.0),
        )
        assert _one(t, "hanger", system="SAN", size_in=4.0).quantity == 6  # ceil(42.5 / 8), no waste
        assert _one(t, "hanger", system="SAN", size_in=2.0).quantity == 1
        cw = _one(t, "hanger", system="CW")
        assert cw.quantity == 2 and cw.unit == "EA" and cw.item_type == "hanger"
        assert cw.description == '1/2" Pipe hanger / support — Domestic Cold Water'

    def test_disabled_when_spacing_is_zero(self):
        s = sheet()
        assert _lines(build_takeoff("p", [s], [pipe(s.id, 50.0)], [], [], settings()), "hanger") == []
        none = settings(hanger_spacing_ft=0.0, hanger_rules=None)  # 0 turns the material rules off too
        assert _lines(build_takeoff("p", [s], [pipe(s.id, 50.0)], [], [], none), "hanger") == []

    def test_spacing_per_material_and_size_by_default(self):
        s = sheet()
        pipes = [
            pipe(s.id, 30.0, "VENT", 2.0, material="Cast Iron No-Hub (CISPI 301)"),  # 10 ft -> 3
            pipe(s.id, 13.0, "CW", 0.5),  # Copper Type L (default catalog), 1/2": 6 ft -> 3
            pipe(s.id, 21.0, "CW", 2.0),  # copper 2": 10 ft -> 3
            pipe(s.id, 9.0, "SAN", 3.0),  # PVC DWV (default catalog): 4 ft -> 3
            pipe(s.id, 25.0, "GAS", 1.0),  # steel: 12 ft -> 3
            pipe(s.id, 5.0, "UNKNOWN", None),  # Unspecified: the project's 8 ft -> 1
        ]
        t = build_takeoff("p", [s], pipes, [], [], settings(hanger_spacing_ft=8.0, hanger_rules=None))
        got = {(ln.system, ln.size_in): ln.quantity for ln in _lines(t, "hanger")}
        assert got == {("VENT", 2.0): 3, ("CW", 0.5): 3, ("CW", 2.0): 3, ("SAN", 3.0): 3, ("GAS", 1.0): 3,
                       ("UNKNOWN", None): 1}
        vent = _one(t, "hanger", system="VENT")
        assert vent.material == "Cast Iron No-Hub (CISPI 301)"
        assert vent.basis == "30.00 LF at 1 per 10 ft (Cast iron), rounded up"
        assert _one(t, "hanger", system="UNKNOWN").basis == "5.00 LF at 1 per 8 ft (project spacing), rounded up"

    def test_no_hangers_below_the_slab(self):
        s = sheet()
        hub = "Cast Iron Hub & Spigot (ASTM A74)"
        below = pipe(s.id, 40.0, "SAN", 4.0, material=hub).model_copy(update={"location": "below_grade"})
        above = pipe(s.id, 12.0, "SAN", 4.0, material=hub)
        t = build_takeoff("p", [s], [below, above], [], [], settings(hanger_spacing_ft=8.0, hanger_rules=None))
        h = _one(t, "hanger", system="SAN")
        assert h.quantity == 2 and h.basis == ("12.00 LF at 1 per 10 ft (Cast iron), rounded up; 40.00 LF below "
                                               "the slab not hung")
        only_below = build_takeoff("p", [s], [below], [], [], settings(hanger_spacing_ft=8.0, hanger_rules=None))
        assert _lines(only_below, "hanger") == []
        hung = build_takeoff("p", [s], [below], [], [],
                             settings(hanger_spacing_ft=8.0, hanger_rules=None, hangers_below_slab=True))
        assert _one(hung, "hanger", system="SAN").quantity == 4

    def test_estimator_rules_win_and_an_empty_list_means_one_spacing(self):
        from app.schemas import HangerRule

        s = sheet()
        cw = [pipe(s.id, 13.0, "CW", 0.5)]
        mine = [HangerRule(name="Copper per spec", match=["COPPER"], spacing_ft=5.0)]
        assert _one(build_takeoff("p", [s], cw, [], [], settings(hanger_spacing_ft=8.0, hanger_rules=mine)),
                    "hanger").quantity == 3
        assert _one(build_takeoff("p", [s], cw, [], [], settings(hanger_spacing_ft=8.0, hanger_rules=[])),
                    "hanger").quantity == 2


    def test_a_project_from_before_per_material_spacing_counts_hangers_as_it_did(self):
        """What alembic revision 0002 writes into an existing project (one spacing, below-slab
        pipe hung): hangers per system and size over every material, as release 1 counted them."""
        s = sheet()
        hub, nohub = "Cast Iron Hub & Spigot (ASTM A74)", "Cast Iron No-Hub (CISPI 301)"
        pipes = [pipe(s.id, 41.0, "SAN", 4.0, material=hub).model_copy(update={"location": "below_grade"}),
                 pipe(s.id, 12.0, "SAN", 4.0, material=nohub)]
        t = build_takeoff("p", [s], pipes, [], [],
                          settings(hanger_spacing_ft=8.0, hanger_rules=[], hangers_below_slab=True))
        h = _one(t, "hanger", system="SAN")
        assert h.quantity == 7 and h.material is None  # ceil(53 / 8), both materials on one line


class TestFittingsAndFixtures:
    def test_fitting_grouping_and_descriptions(self):
        s = sheet()
        t = build_takeoff(
            "p", [s], [],
            [
                fitting(s.id, "tee", "SAN", 3.0, 2.0), fitting(s.id, "tee", "SAN", 3.0, 2.0),
                fitting(s.id, "tee", "SAN", 3.0, None), fitting(s.id, "elbow_90", "VENT", 2.0),
                fitting(s.id, "tee", "CW", None), fitting(s.id, "flange_adapter", "GAS", 1.0),
            ],
            [], settings(),
        )
        tee = _one(t, "fitting", item_type="tee", system="SAN", size2_label='2"')
        assert tee.description == '3" x 2" Combination wye & 1/8 bend — Sanitary / Waste' and tee.quantity == 2 and tee.unit == "EA"
        assert _one(t, "fitting", item_type="elbow_90").description == '2" 1/4 bend — Vent'
        assert _one(t, "fitting", item_type="tee", system="CW").description == "Tee — Domestic Cold Water"
        assert _one(t, "fitting", item_type="flange_adapter").description == '1" Flange Adapter — Natural Gas'
        assert t.summary.fittings == 6
        # no pipe at them: the project's material for their system and size (default catalog)
        assert tee.material == "PVC DWV Sch 40" and _one(t, "fitting", item_type="tee", system="CW").material == (
            "Copper Type L (ASTM B88)")

    def test_fittings_take_the_material_of_the_pipe_they_join(self):
        s = sheet()
        hub, nohub = "Cast Iron Hub & Spigot (ASTM A74)", "Cast Iron No-Hub (CISPI 301)"
        pipes = [pipe(s.id, 10.0, "SAN", 4.0, material=hub, points=((0.0, 0.0), (100.0, 0.0))),
                 pipe(s.id, 10.0, "SAN", 4.0, material=nohub, points=((0.0, 50.0), (100.0, 50.0)))]
        fits = [fitting(s.id, "elbow_90", "SAN", 4.0, x=100.0, y=0.0), fitting(s.id, "elbow_90", "SAN", 4.0, x=100.0,
                                                                                 y=50.0),
                fitting(s.id, "ball_valve", "SAN", 4.0, x=50.0, y=50.0)]
        t = build_takeoff("p", [s], pipes, fits, [], settings())
        bends = {ln.material: ln for ln in _lines(t, "fitting") if ln.item_type == "elbow_90"}
        assert set(bends) == {hub, nohub} and all(ln.quantity == 1 for ln in bends.values())
        assert _one(t, "fitting", item_type="ball_valve").material is None  # valves are bought by type

    def test_descriptions_are_unique(self):
        s = sheet()
        hub, nohub = "Cast Iron Hub & Spigot (ASTM A74)", "Cast Iron No-Hub (CISPI 301)"
        pipes = [pipe(s.id, 10.0, "SAN", 4.0, material=hub, points=((0.0, 0.0), (100.0, 0.0))),
                 pipe(s.id, 10.0, "SAN", 4.0, material=nohub, points=((0.0, 50.0), (100.0, 50.0)))]
        fits = [fitting(s.id, "elbow_90", "SAN", 4.0, x=100.0, y=0.0),
                fitting(s.id, "elbow_90", "SAN", 4.0, x=100.0, y=50.0)]
        t = build_takeoff("p", [s], pipes, fits, [], settings())
        assert sorted(ln.description for ln in _lines(t, "fitting")) == [
            f'4" 1/4 bend, {hub} — Sanitary / Waste', f'4" 1/4 bend, {nohub} — Sanitary / Waste']
        assert len({ln.description for ln in t.lines}) == len(t.lines)

    def test_drainage_fittings_are_named_by_flow(self):
        s = sheet()
        fits = [fitting(s.id, "tee", "SAN", 4.0, 2.0, x=10.0, y=10.0),  # horizontal branch: combination
                fitting(s.id, "tee", "SAN", 4.0, 2.0, x=200.0, y=10.0),  # at a stack: sanitary tee
                fitting(s.id, "riser", "SAN", 4.0, x=203.0, y=12.0),
                fitting(s.id, "tee", "VENT", 2.0, x=300.0, y=10.0),
                fitting(s.id, "elbow_45", "STORM", 4.0, x=400.0, y=10.0),
                fitting(s.id, "cross", "SAN", 4.0, 2.0, x=500.0, y=10.0),
                fitting(s.id, "elbow_45", "CW", 1.0, x=600.0, y=10.0)]
        t = build_takeoff("p", [s], [], fits, [], settings())
        names = sorted(ln.description for ln in _lines(t, "fitting"))
        assert names == ['1" 45° elbow — Domestic Cold Water', '2" Sanitary tee — Vent',
                         '4" 1/8 bend — Storm / Roof Drain',
                         '4" x 2" Combination wye & 1/8 bend — Sanitary / Waste',
                         '4" x 2" Double combination wye & 1/8 bend — Sanitary / Waste',
                         '4" x 2" Sanitary tee — Sanitary / Waste']

    def test_elbows_of_other_angles_are_snapped_or_flagged(self):
        s = sheet()
        # a 22-1/2 degree turn at (100, 0); a 30 degree turn at (100, 100)
        pipes = [pipe(s.id, 5.0, "SAN", 3.0, points=((0.0, 0.0), (100.0, 0.0), (192.39, 38.27))),
                 pipe(s.id, 5.0, "SAN", 3.0, points=((0.0, 100.0), (100.0, 100.0), (186.6, 150.0)))]
        fits = [fitting(s.id, "elbow_other", "SAN", 3.0, x=100.0, y=0.0),
                fitting(s.id, "elbow_other", "SAN", 3.0, x=100.0, y=100.0)]
        t = build_takeoff("p", [s], pipes, fits, [], settings())
        names = sorted(ln.description for ln in _lines(t, "fitting"))
        assert names == ['3" 1/16 bend — Sanitary / Waste', '3" Elbow (other angle) — Sanitary / Waste']
        assert any("1 elbow on P1.0 turns at an angle no standard fitting makes" in w for w in t.warnings)
        assert _one(t, "fitting", description='3" Elbow (other angle) — Sanitary / Waste').needs_data == \
            "angle not standard"

    def test_an_elbow_whose_angle_cannot_be_measured_is_not_called_non_standard(self):
        """No pipe arms at it (or more than two): the angle is not known, which is not the same as
        a turn no standard fitting makes; no warning claims one."""
        s = sheet()
        t = build_takeoff("p", [s], [], [fitting(s.id, "elbow_other", "SAN", 3.0, x=100.0, y=0.0)], [], settings())
        line = _one(t, "fitting")
        assert line.description == '3" Elbow (other angle) — Sanitary / Waste'
        assert line.needs_data == "angle not known"
        assert not any("no standard fitting makes" in w for w in t.warnings)

    def test_fitting_with_only_a_branch_size_names_no_run_size(self):
        """A tee whose run size is unknown but whose branch is 2": the description does not
        claim a 2" run ('Tee', not '2" Tee'); the size labels keep the export keys."""
        s = sheet()
        t = build_takeoff("p", [s], [], [fitting(s.id, "tee", "SAN", None, 2.0)], [], settings())
        tee = _one(t, "fitting", item_type="tee")
        assert tee.description == "Combination wye & 1/8 bend — Sanitary / Waste"
        assert tee.size_label is None and tee.size2_label == '2"'

    def test_fixtures_grouped_by_type_and_tag(self):
        s = sheet()
        t = build_takeoff(
            "p", [s], [], [],
            [fixture(s.id, "water_closet", "WC"), fixture(s.id, "water_closet", " wc "),
             fixture(s.id, "water_closet", "WC-1"), fixture(s.id, "floor_drain", None)],
            settings(),
        )
        assert _one(t, "fixture", description="Water closet (WC)").quantity == 2
        assert _one(t, "fixture", description="Water closet (WC-1)").quantity == 1
        drain = _one(t, "fixture", item_type="floor_drain")
        assert drain.description == "Floor drain" and drain.system is None
        assert t.summary.fixtures == 4

    def test_fixture_name_that_says_its_tag_does_not_repeat_it(self):
        s = sheet()
        t = build_takeoff(
            "p", [s], [], [],
            [fixture(s.id, "sink", "SINK"), fixture(s.id, "drinking_fountain", "ewc"),
             fixture(s.id, "sink", "S-1"), fixture(s.id, "drinking_fountain", "EW")],
            settings(),
        )
        assert _one(t, "fixture", tag="SINK").description == "Sink"
        assert _one(t, "fixture", tag="EWC").description == "Drinking fountain / EWC"
        assert _one(t, "fixture", tag="S-1").description == "Sink (S-1)"
        assert _one(t, "fixture", tag="EW").description == "Drinking fountain / EWC (EW)"

    def test_riser_and_detail_view_items_are_not_counted_unless_manual(self):
        s = sheet("P1.0", views=[view(1, "plan"), view(2, "riser", scale=NTS), view(3, "detail", scale=NTS)])
        fixtures = [
            fixture(s.id, "floor_drain", "FD", view_id=1),
            fixture(s.id, "floor_drain", "FD", view_id=2),
            fixture(s.id, "floor_drain", "FD", view_id=3),
            fixture(s.id, "floor_drain", "FD", view_id=2, source="manual"),
            fixture(s.id, "floor_drain", "FD", view_id=None),
        ]
        fittings = [fitting(s.id, view_id=1), fitting(s.id, view_id=2), fitting(s.id, view_id=2, source="manual")]
        t = build_takeoff("p", [s], [], fittings, fixtures, settings())
        assert _one(t, "fixture").quantity == 3
        assert _one(t, "fitting").quantity == 2

    def test_view_ids_are_per_sheet(self):
        riser_sheet = sheet("P2.0", views=[view(2, "riser", scale=NTS)])
        plan_sheet = sheet("P1.0", views=[view(2, "plan")])
        t = build_takeoff("p", [riser_sheet, plan_sheet], [], [],
                          [fixture(riser_sheet.id, view_id=2), fixture(plan_sheet.id, view_id=2)], settings())
        assert _one(t, "fixture").sheets == ["P1.0"]


class TestCostsSortAndSummary:
    def test_costs_only_where_priced(self):
        s = sheet()
        rules = [MaterialRule(system="SAN", material="PVC DWV Sch 40", unit_cost_per_ft=4.0)]
        t = build_takeoff(
            "p", [s],
            [pipe(s.id, 100.0, "SAN", 4.0), pipe(s.id, 10.0, "CW", 1.0)],
            [fitting(s.id, "tee"), fitting(s.id, "tee"), fitting(s.id, "elbow_90")],
            [fixture(s.id, "water_closet", "WC")],
            settings(materials=rules, waste_factor_pct=10.0, fitting_unit_cost={"tee": 12.5, "elbow_90": 0.0},
                     fixture_unit_cost={"water_closet": 450.0}),
        )
        san = _one(t, "pipe", system="SAN")
        assert san.unit_cost == 4.0 and san.extended_cost == pytest.approx(440.0)  # priced on LF incl. waste
        cw = _one(t, "pipe", system="CW")
        assert cw.material is None and cw.unit_cost is None and cw.extended_cost is None
        assert cw.description == '1" Pipe — Domestic Cold Water'
        assert _one(t, "fitting", item_type="tee").extended_cost == pytest.approx(25.0)
        assert _one(t, "fitting", item_type="elbow_90").extended_cost is None
        assert _one(t, "fixture").extended_cost == pytest.approx(450.0)
        assert t.summary.total_cost == pytest.approx(915.0)

    def test_total_cost_is_none_when_nothing_priced(self):
        s = sheet()
        t = build_takeoff("p", [s], [pipe(s.id, 10.0)], [fitting(s.id)], [fixture(s.id)], settings())
        assert t.summary.total_cost is None
        assert all(line.extended_cost is None for line in t.lines)

    def test_sort_order(self):
        s = sheet()
        pipes = [
            pipe(s.id, 1.0, "GAS", 1.0), pipe(s.id, 1.0, "CW", 2.0), pipe(s.id, 1.0, "CW", 0.5),
            pipe(s.id, 1.0, "VENT", 2.0), pipe(s.id, 1.0, "SAN", None), pipe(s.id, 1.0, "SAN", 4.0),
            pipe(s.id, 1.0, "ZZZ", 1.0),
        ]
        t = build_takeoff("p", [s], pipes, [fitting(s.id, "tee", "CW", 1.0), fitting(s.id, "elbow_90", "SAN", 4.0)],
                          [fixture(s.id, "floor_drain", "FD"), fixture(s.id, "water_closet", "WC")],
                          settings(hanger_spacing_ft=10.0))
        assert [ln.category for ln in t.lines] == ["pipe"] * 7 + ["fitting"] * 2 + ["fixture"] * 2 + ["hanger"] * 7
        assert [(ln.system, ln.size_in) for ln in _lines(t, "pipe")] == [
            ("SAN", 4.0), ("SAN", None), ("VENT", 2.0), ("CW", 0.5), ("CW", 2.0), ("GAS", 1.0), ("ZZZ", 1.0)
        ]
        assert [ln.system for ln in _lines(t, "fitting")] == ["SAN", "CW"]
        assert [ln.item_type for ln in _lines(t, "fixture")] == ["water_closet", "floor_drain"]
        assert _one(t, "pipe", system="ZZZ").system_name == "ZZZ"

    def test_summary_totals(self):
        s = sheet()
        t = build_takeoff(
            "p", [s],
            [pipe(s.id, 10.0, "CW", 1.0), pipe(s.id, 20.0, "SAN", 4.0), pipe(s.id, 5.0, "CW", 0.5)],
            [fitting(s.id), fitting(s.id, "tee")], [fixture(s.id)] * 3,
            settings(waste_factor_pct=20.0),
        )
        assert t.summary.total_pipe_ft == pytest.approx(35.0)
        assert t.summary.total_pipe_ft_with_waste == pytest.approx(42.0)
        assert list(t.summary.by_system_ft.items()) == [("SAN", 20.0), ("CW", 15.0)]
        assert (t.summary.fittings, t.summary.fixtures) == (2, 3)
        assert t.project_id == "p" and t.generated_at.tzinfo is not None


class TestRobustness:
    def test_junk_values_never_raise(self):
        s = sheet("P1.0", views=[view(1)])
        pipes = [
            pipe(s.id, float("nan"), "SAN", 2.0),
            pipe(s.id, -5.0, "SAN", 2.0),
            pipe(s.id, float("inf"), "SAN", 2.0),
            pipe(s.id, 0.0, "SAN", 2.0),
            pipe(s.id, 12.0, "", float("nan")),
            pipe(s.id, 3.0, "san", -2.0),
            pipe(s.id, 4.0, "san", 2.0),
        ]
        fittings = [fitting(s.id, "", "", float("inf"), float("nan"))]
        fixtures = [fixture(s.id, "", "")]
        t = build_takeoff("p", [s], pipes, fittings, fixtures,
                          settings(waste_factor_pct=float("nan"), hanger_spacing_ft=float("inf")))
        assert "P1.0: 3 pipes are in not-to-scale views (risers, details) and have no length." in t.warnings
        assert _one(t, "pipe", system="SAN", size_in=2.0).quantity == pytest.approx(4.0)
        assert _one(t, "pipe", system="SAN", size_in=None).quantity == pytest.approx(3.0)
        assert _one(t, "pipe", system="UNKNOWN").quantity == pytest.approx(12.0)
        assert all(line.waste_pct == 0.0 for line in t.lines)
        assert _lines(t, "hanger") == []
        assert _one(t, "fitting").description == "Other — No system"
        assert _one(t, "fixture").description == "Other"

    def test_large_project_is_fast(self):
        sheets = [sheet(f"P{i}.0") for i in range(20)]
        systems = list(SYSTEMS)
        pipes = [
            pipe(sheets[i % 20].id, 1.0 + (i % 7), systems[i % len(systems)], (0.5, 1.0, 2.0, 4.0)[i % 4])
            for i in range(20_000)
        ]
        fittings = [fitting(sheets[i % 20].id, "tee", "SAN", 2.0) for i in range(5_000)]
        start = time.perf_counter()
        t = build_takeoff("p", sheets, pipes, fittings, [], settings(hanger_spacing_ft=8.0))
        assert time.perf_counter() - start < budget(5.0)
        assert t.summary.total_pipe_ft == pytest.approx(sum(p.length_ft for p in pipes))
        assert t.summary.fittings == 5_000


# ======================================================================= exports

@pytest.fixture()
def sample():
    """A small but varied project: two sheets, existing pipe, unmeasured pipe, prices."""
    s1 = sheet("P1.0", page_index=0, title="PLUMBING PLAN")
    s2 = sheet("P1.1", page_index=1, title="WASTE & VENT", views=[view(1), view(2, "riser", scale=NTS)])
    pipes = [
        pipe(s1.id, 30.0, "SAN", 4.0), pipe(s1.id, 12.5, "VENT", 2.0), pipe(s2.id, 22.0, "VENT", 2.0),
        pipe(s1.id, 40.0, "CW", 0.75, existing=True), pipe(s2.id, None, "SAN", 3.0, view_id=2),
    ]
    fittings = [fitting(s1.id, "tee", "SAN", 4.0, 2.0), fitting(s2.id, "elbow_90", "VENT", 2.0)]
    fixtures = [fixture(s1.id, "water_closet", "WC"), fixture(s2.id, "floor_drain", "FD")]
    st = settings(waste_factor_pct=10.0, hanger_spacing_ft=8.0, fitting_unit_cost={"tee": 12.5})
    t = build_takeoff("proj", [s1, s2], pipes, fittings, fixtures, st, include_existing=True)
    return {"sheets": [s1, s2], "pipes": pipes, "fittings": fittings, "fixtures": fixtures, "takeoff": t}


class TestCsv:
    def test_round_trip(self, sample):
        t = sample["takeoff"]
        data = to_csv(t)
        assert data.startswith(b"\xef\xbb\xbf")
        rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
        assert tuple(rows[0]) == CSV_COLUMNS
        assert len(rows) == len(t.lines) + 1
        records = [dict(zip(rows[0], r)) for r in rows[1:]]
        # The workbook's words: Category "Pipe", System the name, System Code the code.
        san = next(r for r in records if r["Category"] == "Pipe" and r["System Code"] == "SAN")
        assert san["System"] == "Sanitary / Waste"
        assert san["Description"] == '4" PVC DWV Sch 40 — Sanitary / Waste'
        assert float(san["Quantity"]) == pytest.approx(30.0)
        assert float(san["Quantity w/ Waste"]) == pytest.approx(33.0)
        assert san["Sticks"] == "2" and san["Unit"] == "LF" and san["Existing"] == "No"
        vent = next(r for r in records if r["Category"] == "Pipe" and r["System Code"] == "VENT")
        assert vent["System"] == "Vent"
        assert vent["Sheets"] == "P1.0, P1.1"
        existing = next(r for r in records if r["Existing"] == "Yes" and r["Category"] == "Pipe")
        assert existing["Description"].startswith("(E) ")
        tee = next(r for r in records if r["Item Type"] == "tee")
        assert tee["Size 2"] == '2"' and tee["Quantity"] == "1" and tee["Unit"] == "EA"
        assert tee["Extended Cost"] == "12.50"

    def test_formula_injection_is_neutralized(self):
        s = sheet("=HYPERLINK(\"http://x\")")
        t = build_takeoff("p", [s], [pipe(s.id, 10.0)], [], [], settings())
        rows = list(csv.reader(io.StringIO(to_csv(t).decode("utf-8-sig"))))
        assert rows[1][CSV_COLUMNS.index("Sheets")].startswith("'=")

    def test_empty_takeoff_has_header_only(self):
        t = build_takeoff("p", [], [], [], [], settings())
        assert to_csv(t).decode("utf-8-sig").strip() == ",".join(CSV_COLUMNS)


class TestXlsx:
    def test_workbook_structure_and_values(self, sample):
        t = sample["takeoff"]
        wb = load_workbook(io.BytesIO(to_xlsx(t, "Redwood TI", sample["sheets"])))
        assert wb.sheetnames == ["Summary", "Pipe", "Fittings", "Valves & Specialties", "Fixtures", "Hangers", "By Sheet", "Sheets"]

        pipe_ws = wb["Pipe"]
        headers = [c.value for c in pipe_ws[1]]
        assert headers[:7] == ["System", "System Code", "Size", "Material", "Description", "Existing", "LF"]
        assert pipe_ws["A1"].font.bold and pipe_ws["A1"].fill.fgColor.rgb.endswith("1F2937")
        assert pipe_ws.freeze_panes == "A2"
        pipe_lines = _lines(t, "pipe")
        assert pipe_ws.auto_filter.ref == f"A1:M{len(pipe_lines) + 1}"
        lf_col = headers.index("LF") + 1
        for r, line in enumerate(pipe_lines, start=2):
            assert pipe_ws.cell(row=r, column=5).value == line.description
            cell = pipe_ws.cell(row=r, column=lf_col)
            assert cell.value == pytest.approx(line.quantity) and cell.number_format == "#,##0.0"
        total_row = len(pipe_lines) + 2
        assert pipe_ws.cell(row=total_row, column=1).value == "Total"
        assert pipe_ws.cell(row=total_row, column=lf_col).value == pytest.approx(sum(ln.quantity for ln in pipe_lines))
        assert not any(isinstance(c.value, str) and c.value.startswith("=") for ws in wb for row in ws.iter_rows()
                       for c in row)  # no formulas: previews must show real numbers
        assert pipe_ws.column_dimensions["E"].width > 20

        fit_ws = wb["Fittings"]
        qty_col = [c.value for c in fit_ws[1]].index("Qty (EA)") + 1
        assert fit_ws.cell(row=2, column=qty_col).number_format == "#,##0"
        assert {fit_ws.cell(row=r, column=3).value for r in (2, 3)} == {"Tee", "90° elbow"}
        assert wb["Fixtures"].cell(row=2, column=1).value in {"Water closet (WC)", "Floor drain (FD)"}
        assert wb["Hangers"].max_row == len(_lines(t, "hanger")) + 2

        summary = wb["Summary"]
        values = {row[0]: row[1] for row in summary.iter_rows(min_col=1, max_col=2, values_only=True) if row[0]}
        assert values["Project"] == "Redwood TI"
        assert values["Measured pipe (LF)"] == pytest.approx(t.summary.total_pipe_ft)
        assert values["Fittings (EA)"] == t.summary.fittings
        assert values["Total priced cost"] == pytest.approx(12.5)
        assert "Sanitary / Waste" in values and "Vent" in values  # LF by system table
        assert any(isinstance(k, str) and "not-to-scale views" in k for k in values)  # review notes

        index = wb["Sheets"]
        assert [index.cell(row=r, column=1).value for r in (2, 3)] == ["P1.0", "P1.1"]
        assert index.cell(row=2, column=4).value == "Yes"

        by_sheet = wb["By Sheet"]
        assert [c.value for c in by_sheet[1]] == [
            "Sheet", "Sheet Title", "Category", "System", "Description", "Size", "Existing", "Qty", "Unit"]
        rows = [r for r in by_sheet.iter_rows(min_row=2, values_only=True) if r[0]]
        expected = sum(len(line.by_sheet) for line in t.lines)
        assert len(rows) == expected
        for line in t.lines:  # per-sheet rows add up to each line's quantity
            got = sum(r[7] for r in rows if r[4] == line.description and r[2].lower() == line.category)
            assert got == pytest.approx(sum(line.by_sheet.values()))

    def test_untrusted_text_is_stored_as_text(self):
        s = sheet("=1+1")
        t = build_takeoff("p", [s], [pipe(s.id, 10.0)], [], [], settings())
        wb = load_workbook(io.BytesIO(to_xlsx(t, "=evil()", [s])))
        assert wb["Summary"]["A2"].data_type == "s" and wb["Summary"]["A2"].value == "=evil()"
        assert wb["By Sheet"]["A2"].data_type == "s" and wb["Sheets"]["A2"].data_type == "s"

    def test_empty_takeoff_still_has_every_tab(self):
        t = build_takeoff("p", [], [], [], [], settings())
        wb = load_workbook(io.BytesIO(to_xlsx(t, "Empty", [])))
        assert wb.sheetnames == ["Summary", "Pipe", "Fittings", "Valves & Specialties", "Fixtures", "Hangers", "By Sheet", "Sheets"]
        assert wb["Pipe"]["A2"].value == "No items"


# --------------------------------------------------------------------- marked PDF

def _render(page: kit.Page, dpi: int = 144) -> tuple[np.ndarray, float]:
    return page.get_pixmap(dpi=dpi).array.astype(int), dpi / 72.0


def _rgb_at(img: np.ndarray, zoom: float, x: float, y: float) -> tuple[int, int, int]:
    r, g, b = img[int(round(y * zoom)), int(round(x * zoom))]
    return int(r), int(g), int(b)


class TestMarkedPdf:
    def test_overlay_lands_at_display_coordinates_on_rotated_page(self, tmp_path):
        # Unrotated 600 x 400 page rotated 90 deg -> displayed as 400 wide x 600 tall.
        src = make_source_pdf(tmp_path / "src.pdf", [(600, 400, 90)])
        s = sheet("P1.0", width=400, height=600, rotation=90)
        cw = pipe(s.id, 20.0, "CW", 4.0, points=[(60.0, 300.0), (340.0, 300.0)])  # horizontal on screen
        fx = fixture(s.id, bbox=(150.0, 450.0, 200.0, 500.0))
        t = build_takeoff("p", [s], [cw], [], [fx], settings())
        out = kit.Document(to_marked_pdf([MarkedPage(str(src), 0, s, [cw], [], [fx])], t, "Rotation test"))
        page = out[1]
        assert page.rotation == 90 and (page.rect.width, page.rect.height) == (400, 600)
        img, zoom = _render(page)

        r, g, b = _rgb_at(img, zoom, 200, 300)  # on the pipe: CW blue (#2563EB) blended
        assert b > 200 and b - r > 60 and b - g > 50
        for x, y in ((200, 285), (200, 315), (300, 200)):  # off the pipe: paper white
            assert min(_rgb_at(img, zoom, x, y)) > 235
        # Without the derotation the line would sit at unrotated (60..340, 300) = display x=100.
        assert min(_rgb_at(img, zoom, 100, 150)) > 235

        r, g, b = _rgb_at(img, zoom, 175, 475)  # fixture highlight: yellow tint
        assert r > 235 and r - b > 25

        footer = page.get_text()
        assert "P1.0 — PLUMBING PLAN" in footer and "Pipe 20.0 LF (1 pipe)" in footer

    @pytest.mark.parametrize("include_existing", [False, True])
    def test_footer_separates_existing_pipe(self, tmp_path, include_existing):
        src = make_source_pdf(tmp_path / "src.pdf", [(600, 400, 0)])
        s = sheet("P1.0")
        new = pipe(s.id, 20.0, "CW", 1.0, points=[(60.0, 100.0), (340.0, 100.0)])
        old = pipe(s.id, 5.0, "CW", 1.0, points=[(60.0, 200.0), (130.0, 200.0)], existing=True)
        t = build_takeoff("p", [s], [new, old], [], [], settings(), include_existing=include_existing)
        out = kit.Document(to_marked_pdf([MarkedPage(str(src), 0, s, [new, old])], t, "E",
                                         include_existing=include_existing))
        footer = " ".join(out[1].get_text().split())
        if include_existing:
            assert "Pipe 25.0 LF (2 pipes, incl. 5.0 LF existing)" in footer and "not counted" not in footer
        else:
            assert "Pipe 20.0 LF (1 pipe)" in footer and "Existing 5.0 LF not counted" in footer

    def test_footer_leaves_riser_marks_out_of_the_fittings(self, tmp_path):
        """A riser mark on a plan (a DOWN WALL note's drop, an UP) is vertical pipe: neither a
        fitting nor an existing fitting in the page footer."""
        src = make_source_pdf(tmp_path / "src.pdf", [(600, 400, 0)])
        s = sheet("P1.0")
        new = pipe(s.id, 20.0, "CW", 1.0, points=[(60.0, 100.0), (340.0, 100.0)])
        tee = fitting(s.id, "tee", "CW", 1.0, x=200.0, y=100.0)
        mark = fitting(s.id, "riser", "CD", 0.75, x=300.0, y=200.0)
        t = build_takeoff("p", [s], [new], [tee, mark], [], settings())
        out = kit.Document(to_marked_pdf([MarkedPage(str(src), 0, s, [new], [tee, mark])], t, "R"))
        footer = " ".join(out[1].get_text().split())
        assert "Fittings 1" in footer and "Existing fittings" not in footer, footer

    @pytest.mark.parametrize("rotation", [0, 90, 180, 270])
    def test_overlay_follows_source_linework_on_cropped_rotated_pages(self, tmp_path, rotation):
        """CropBox not at the origin + /Rotate: the overlay must follow the page transform."""
        doc = kit.Document()
        page = doc.new_page(width=800, height=600)
        page.draw_line((200, 200), (400, 200), color=(0, 0, 0), width=1)  # the 'pipe' in the source
        page.set_cropbox(kit.Rect(100, 50, 700, 550))
        page.set_rotation(rotation)
        path = tmp_path / "cropped.pdf"
        doc.save(path)

        src = kit.Document(path)[0]  # display coords exactly as the pipeline computes them
        item = src.get_drawings()[0]["items"][0]
        a, b = item[1] * src.rotation_matrix, item[2] * src.rotation_matrix
        s = sheet("P1.0", width=src.rect.width, height=src.rect.height, rotation=rotation)
        cw = pipe(s.id, 10.0, "CW", 2.0, points=[(a.x, a.y), (b.x, b.y)])
        t = build_takeoff("p", [s], [cw], [], [], settings())
        out = kit.Document(to_marked_pdf([MarkedPage(str(path), 0, s, [cw])], t, "Crop"))
        assert out[1].rotation == rotation
        img, zoom = _render(out[1])
        mid = (a + b) / 2
        r, g, bl = _rgb_at(img, zoom, mid.x, mid.y)
        assert bl - r > 60, (rotation, (r, g, bl))  # blue overlay sits on the source line

    def test_document_structure(self, tmp_path, sample):
        src = make_source_pdf(tmp_path / "set.pdf", [(1224, 792, 0), (1224, 792, 0)])
        s1, s2 = sample["sheets"]
        pages = [
            MarkedPage(str(src), 0, s1, [p for p in sample["pipes"] if p.sheet_id == s1.id],
                       [f for f in sample["fittings"] if f.sheet_id == s1.id],
                       [f for f in sample["fixtures"] if f.sheet_id == s1.id]),
            MarkedPage(str(src), 1, s2, [p for p in sample["pipes"] if p.sheet_id == s2.id],
                       [f for f in sample["fittings"] if f.sheet_id == s2.id],
                       [f for f in sample["fixtures"] if f.sheet_id == s2.id]),
        ]
        out = kit.Document(to_marked_pdf(pages, sample["takeoff"], "Redwood TI"))
        assert out.page_count == 3
        assert [entry[1:] for entry in out.get_toc()] == [
            ["Takeoff summary", 1], ["P1.0 — PLUMBING PLAN", 2], ["P1.1 — WASTE & VENT", 3]
        ]
        summary = out[0].get_text()
        assert "Piping Quantity Takeoff" in summary and "Redwood TI" in summary
        assert '4" PVC DWV Sch 40 — Sanitary / Waste' in summary
        assert '(E) 3/4" Copper Type L (ASTM B88) — Domestic Cold Water' in summary
        assert "P1.1: 1 pipe is in not-to-scale views (risers, details) and has no length." in summary
        # numbered against the whole file, drawings included
        assert "Page 1 of 3" in summary
        assert "Page 2 of 3" in out[1].get_text()
        sheet_text = out[2].get_text()
        assert "Page 3 of 3" in sheet_text
        assert "TAKEOFF MARKUP" in sheet_text and "BACKGROUND TEXT" in sheet_text
        assert "No length (not to scale)  1 pipe" in sheet_text
        assert "Riser / detail view items" not in sheet_text  # riser pipe is unmeasured, not a counted item

    def test_unreadable_sources_are_reported_not_raised(self, tmp_path):
        good = make_source_pdf(tmp_path / "good.pdf", [(612, 792, 0)])
        junk = tmp_path / "junk.pdf"
        junk.write_bytes(b"not a pdf at all")
        s_ok, s_missing, s_junk, s_range = sheet("P1.0"), sheet("P9.9"), sheet("P8.8"), sheet("P7.7")
        t = build_takeoff("p", [s_ok], [], [], [], settings())
        pages = [
            MarkedPage(str(good), 0, s_ok),
            MarkedPage(str(tmp_path / "missing.pdf"), 0, s_missing),
            MarkedPage(str(junk), 0, s_junk),
            MarkedPage(str(good), 5, s_range),
        ]
        out = kit.Document(to_marked_pdf(pages, t, "Robust"))
        assert out.page_count == 2
        text = out[0].get_text()
        assert "P9.9 is not in this PDF: the uploaded drawing file is missing." in text
        assert "P8.8 is not in this PDF: the uploaded drawing file could not be opened." in text
        assert "P7.7 is not in this PDF: page 6 is not in the uploaded drawing file." in text
        assert str(tmp_path) not in text  # never leak server paths

    def test_junk_geometry_does_not_break_the_page(self, tmp_path):
        src = make_source_pdf(tmp_path / "src.pdf", [(1224, 792, 0)])
        s = sheet("P1.0", scale=NO_SCALE)
        pipes = [
            pipe(s.id, 5.0, points=[(float("nan"), 1.0), (10.0, 10.0)]),
            pipe(s.id, 5.0, "NOPE", 1e9, points=[(1e7, 1e7), (-1e7, 5.0)]),
            pipe(s.id, None, points=[(10.0, 10.0), (20.0, 20.0)]),
        ]
        fittings = [fitting(s.id, "mystery", "??", x=float("inf"), y=3.0), fitting(s.id, "cap", x=50, y=50)]
        fixtures = [fixture(s.id, bbox=(500.0, 500.0, 400.0, 400.0), tag="=X"), fixture(s.id, bbox=(1, 1, 1, 1), tag=None)]
        t = build_takeoff("p", [s], pipes, fittings, fixtures, settings())
        out = kit.Document(to_marked_pdf([MarkedPage(str(src), 0, s, pipes, fittings, fixtures)], t, "Junk"))
        assert out.page_count == 2
        assert "Scale not set" in out[1].get_text()

    def test_legend_goes_to_an_empty_corner(self, tmp_path):
        path = tmp_path / "busy.pdf"
        doc = kit.Document()
        page = doc.new_page(width=1224, height=792)
        page.draw_rect(kit.Rect(0, 0, 612, 396), color=(0, 0, 0), fill=(0, 0, 0))  # top-left busy
        page.draw_rect(kit.Rect(0, 396, 612, 792), color=(0, 0, 0), fill=(0.2, 0.2, 0.2))  # bottom-left busy
        page.draw_rect(kit.Rect(900, 500, 1224, 792), color=(0, 0, 0), fill=(0, 0, 0))  # title block
        doc.save(path)
        s = sheet("P1.0")
        t = build_takeoff("p", [s], [], [], [], settings())
        out = kit.Document(to_marked_pdf([MarkedPage(str(path), 0, s)], t, "Legend"))
        hits = out[1].search_for("TAKEOFF MARKUP")
        assert hits, "legend title not found"
        assert hits[0].x0 > 612 and hits[0].y1 < 396  # top-right is the only clean corner

    def test_pages_from_one_source_share_resources(self, tmp_path):
        path = tmp_path / "img.pdf"
        noise = np.random.default_rng(0).integers(0, 255, size=(300, 400), dtype=np.uint8)  # incompressible
        doc = kit.Document()
        image = doc.new_page(width=1224, height=792).insert_image(kit.Rect(0, 0, 1224, 792), noise)
        for _ in range(2):
            doc.new_page(width=1224, height=792).insert_image(kit.Rect(0, 0, 1224, 792), xobject=image)
        doc.save(path)
        sheets = [sheet(f"P{i}.0", page_index=i) for i in range(3)]
        t = build_takeoff("p", sheets, [], [], [], settings())
        data = to_marked_pdf([MarkedPage(str(path), i, s) for i, s in enumerate(sheets)], t, "Images")
        out = kit.Document(data)
        assert len({img[0] for page in out for img in page.get_images()}) == 1
        assert len(data) < 2 * path.stat().st_size

    def test_long_takeoff_paginates_summary(self, tmp_path):
        s = sheet("P1.0")
        pipes = [pipe(s.id, 10.0 + i, "SAN", 2.0, material=f"Material {i:03d}") for i in range(150)]
        t = build_takeoff("p", [s], pipes, [], [], settings())
        out = kit.Document(to_marked_pdf([], t, "Big"))
        assert out.page_count >= 3
        texts = [page.get_text() for page in out]
        assert f"Page 1 of {out.page_count}" in texts[0]
        joined = "".join(texts)
        assert all(f"Material {i:03d}" in joined for i in range(150))
        assert "Description" in texts[1]  # table header repeated on continuation pages

    def test_lf_rounds_like_the_screen(self):
        """Half away from zero from the shortest decimal, as Intl.NumberFormat does in the app."""
        assert [_lf(v) for v in (5.55, 8.25, 1.45, 0.05, -5.55)] == ["5.6", "8.3", "1.5", "0.1", "-5.6"]
        assert _lf(249.35) == "249.4" and _lf(12345.65) == "12,345.7" and _lf(3) == "3.0"

    def test_summary_lf_matches_the_takeoff_screen(self):
        """The API rounds LF to 2 dp; 5.55 shows as 5.6 in the app, so the PDF must too
        (``f"{5.55:.1f}"`` is "5.5")."""
        s = sheet("P1.0")
        pipes = [pipe(s.id, 5.0, "GAS", 1.0), pipe(s.id, 8.0, "VENT", 2.0), pipe(s.id, 249.0, "SAN", 4.0)]
        t = build_takeoff("p", [s], pipes, [], [], settings())
        quantities = {"GAS": (5.55, 6.05), "VENT": (8.25, 9.15), "SAN": (249.35, 274.25)}
        for line in t.lines:
            if line.category == "pipe":
                line.quantity, line.quantity_with_waste = quantities[line.system]
        text = kit.Document(to_marked_pdf([], t, "Rounding"))[0].get_text()
        for shown in ("5.6", "6.1", "8.3", "9.2", "249.4", "274.3"):
            assert shown in text, shown
        for wrong in ("5.5\n", "8.2\n", "249.3", "274.2"):
            assert wrong not in text, wrong

    def test_many_pipes_render_quickly(self, tmp_path):
        src = make_source_pdf(tmp_path / "big.pdf", [(2592, 1728, 0)])
        s = sheet("M1.0", width=2592, height=1728)
        rng = np.random.default_rng(1)
        pts = rng.uniform(50, 1700, size=(4000, 2, 2))
        pipes = [pipe(s.id, 5.0, list(SYSTEMS)[i % 13], 2.0, points=[tuple(p[0]), tuple(p[1])]) for i, p in enumerate(pts)]
        fittings = [fitting(s.id, "tee", x=float(x), y=float(y)) for x, y in pts[:2000, 0]]
        t = build_takeoff("p", [s], pipes, fittings, [], settings())
        start = time.perf_counter()
        data = to_marked_pdf([MarkedPage(str(src), 0, s, pipes, fittings, [])], t, "Perf")
        assert time.perf_counter() - start < budget(10.0)
        assert kit.Document(data).page_count == 2


@pytest.mark.skipif(not SCAN_SET.exists(), reason="client sample set not available")
def test_marked_pdf_on_raster_client_set():
    """The real set is raster-only: manual items must still mark up cleanly."""
    src = kit.Document(SCAN_SET)
    rect = src[0].rect
    sheets = [sheet(f"P{i}.0", page_index=i, is_raster=True, width=rect.width, height=rect.height, scale=NO_SCALE)
              for i in range(2)]
    pipes = [pipe(s.id, None, "SAN", 4.0, points=[(300.0, 300.0), (700.0, 300.0)], source="manual") for s in sheets]
    t = build_takeoff("p", sheets, pipes, [], [], settings())
    assert t.warnings[0].startswith("P0.0 has no scale, so 1 pipe has no length.")
    out = kit.Document(to_marked_pdf(
        [MarkedPage(str(SCAN_SET), i, s, [pipes[i]]) for i, s in enumerate(sheets)], t, "Client set"))
    assert out.page_count == 3
    img, zoom = _render(out[1], dpi=72)
    r, g, b = _rgb_at(img, zoom, 500, 300)
    assert r > g and r > b  # sanitary brown, faded (unmeasured) but visible
    assert not math.isclose(r, g, abs_tol=10)


# ================================================================ review checks

def _with(item, **kw):
    return item.model_copy(update=kw)


class TestDuplicateSheets:
    def _two_copies(self):
        a = [sheet("P1.0A", document_id="d1", page_index=0), sheet("P1.1", document_id="d1", page_index=1)]
        b = [sheet("P1.0A", document_id="d2", page_index=0), sheet("P1.1", document_id="d2", page_index=1)]
        pipes = [pipe(s.id, 10.0, "SAN", 2.0) for s in a + b]
        return a + b, pipes

    def test_labels_stay_distinct_and_the_duplicate_is_flagged(self):
        sheets, pipes = self._two_copies()
        names = {"d1": "Set.pdf", "d2": "Set rev A.pdf"}
        t = build_takeoff("p", sheets, pipes, [], [], settings(), filenames=names)
        line = _one(t, "pipe", system="SAN")
        assert line.by_sheet == {"P1.0A (Set rev A.pdf)": 10.0, "P1.0A (Set.pdf)": 10.0,
                                 "P1.1 (Set rev A.pdf)": 10.0, "P1.1 (Set.pdf)": 10.0}
        assert len(t.sheets_included) == 4 == len(set(t.sheets_included))
        assert t.warnings[:2] == [
            "Sheet P1.0A is included 2 times (in Set.pdf, Set rev A.pdf), so its quantities are counted 2 times. "
            "Turn off In takeoff on the copy you don’t need on the Sheets tab.",
            "Sheet P1.1 is included 2 times (in Set.pdf, Set rev A.pdf), so its quantities are counted 2 times. "
            "Turn off In takeoff on the copy you don’t need on the Sheets tab.",
        ]
        wb = load_workbook(io.BytesIO(to_xlsx(t, "Dup", sheets, names)))
        rows = [r for r in wb["By Sheet"].iter_rows(min_row=2, values_only=True) if r[0]]
        assert sorted(r[0] for r in rows) == sorted(line.by_sheet)
        assert [r[0] for r in wb["Sheets"].iter_rows(min_row=2, values_only=True)] == [
            "P1.0A (Set.pdf)", "P1.1 (Set.pdf)", "P1.0A (Set rev A.pdf)", "P1.1 (Set rev A.pdf)"]

    def test_same_file_name_or_no_names_fall_back_to_numbers(self):
        sheets, pipes = self._two_copies()
        t = build_takeoff("p", sheets, pipes, [], [], settings())
        assert set(_one(t, "pipe").by_sheet) == {"P1.0A (file 1)", "P1.0A (file 2)", "P1.1 (file 1)", "P1.1 (file 2)"}
        assert t.warnings[0].startswith("Sheet P1.0A is included 2 times, so its quantities are counted 2 times.")
        # excluding one copy clears the warning and the suffix
        sheets[2] = _with(sheets[2], included=False)
        sheets[3] = _with(sheets[3], included=False)
        t = build_takeoff("p", sheets, pipes, [], [], settings())
        assert set(_one(t, "pipe").by_sheet) == {"P1.0A", "P1.1"} and t.warnings == []


class TestReviewWarnings:
    def test_flagged_items_are_listed_until_verified(self):
        s = sheet("P1.0A")
        inferred = _with(pipe(s.id, 12.0, "CW", 1.0), notes="size from an identical labeled branch")
        low = _with(fitting(s.id, "tee", "CW", 1.0, x=100.0, y=100.0), confidence=0.4)
        other = fixture(s.id, "other", None)
        t = build_takeoff("p", [s], [inferred, pipe(s.id, 5.0, "CW", 1.0)], [low], [other], settings())
        assert t.warnings[0] == ("3 items still need review (P1.0A: 3). Open the sheet and check them "
                                 "before you export.")
        done = [_with(inferred, status="verified"), _with(low, status="verified"), _with(other, status="verified")]
        t = build_takeoff("p", [s], [done[0], pipe(s.id, 5.0, "CW", 1.0)], [done[1]], [done[2]], settings())
        assert not any("need review" in w or "needs review" in w for w in t.warnings)

    def test_excluded_items_are_not_counted_as_flagged(self):
        s = sheet("P1.0", views=[view(1), view(2, "riser", scale=NTS)])
        old = _with(pipe(s.id, 12.0, "UNKNOWN", None, existing=True), notes="size from x")
        riser = fitting(s.id, "tee", "UNKNOWN", 1.0, view_id=2)
        t = build_takeoff("p", [s], [old], [riser], [], settings())
        assert not any("need review" in w or "needs review" in w for w in t.warnings)

    def test_unreviewed_sheets_in_the_takeoff(self):
        # A sheet with nothing found on it still needs a look (the project's "Sheets reviewed" counts it).
        a, b, c = sheet("P1.0", reviewed=False), sheet("P1.1", page_index=1), sheet("P2.0", page_index=2, reviewed=False)
        t = build_takeoff("p", [a, b, c], [pipe(a.id, 10.0), pipe(b.id, 10.0)], [], [], settings())
        assert "2 sheets in the takeoff are not marked reviewed yet (P1.0, P2.0)." in t.warnings


class TestRiserAndDetailPipe:
    def test_measured_auto_pipe_in_repeat_views_is_left_out(self):
        s = sheet("P1.1", views=[view(1), view(2, "riser"), view(3, "detail")])
        pipes = [
            pipe(s.id, 30.0, "SAN", 4.0, view_id=1),
            pipe(s.id, 12.0, "SAN", 4.0, view_id=2),
            pipe(s.id, 3.5, "SAN", 4.0, view_id=3),
            pipe(s.id, 9.0, "SAN", 4.0, view_id=2, existing=True),
            pipe(s.id, 8.0, "SAN", 4.0, view_id=2, source="manual"),  # drawn by hand: counts
        ]
        t = build_takeoff("p", [s], pipes, [], [], settings())
        assert t.summary.total_pipe_ft == pytest.approx(38.0)
        assert ("P1.1: 3 pipes (24.5 LF) in riser or detail views are not counted because those views repeat "
                "the plans. Vertical pipe is counted from the riser marks on the plans.") in t.warnings
        assert not any("existing pipe" in w.lower() for w in t.warnings)


class TestReferenceOnlyPipe:
    def test_enlarged_area_pipe_is_reported_as_counted_on_the_enlarged_sheet(self):
        """Pipe in an enlarged-callout area is counted on the enlarged sheet: the checklist must
        say so, not blame riser/detail views and ask for it to be drawn by hand."""
        from app.schemas_views import ViewReference

        area = view(1).model_copy(update={"title": "Enlarged plan area (see P1.1)",
                                          "reference": ViewReference(kind="enlarged", sheet="P1.1")})
        level = sheet("P1.0", views=[area, view(2)])
        enlarged = sheet("P1.1", page_index=1, views=[view(1)])
        pipes = [pipe(level.id, 28.0, "SAN", 4.0, view_id=1), pipe(level.id, 9.9, "VENT", 2.0, view_id=1),
                 pipe(level.id, 50.0, "SAN", 4.0, view_id=2), pipe(enlarged.id, 37.9, "SAN", 4.0, view_id=1)]
        t = build_takeoff("p", [level, enlarged], pipes, [], [], settings())
        assert t.summary.total_pipe_ft == pytest.approx(87.9)
        assert ("P1.0: 2 pipes (37.9 LF) are in reference-only areas (drawn enlarged on P1.1) and are counted "
                "there, not here.") in t.warnings
        assert not any("riser or detail" in w for w in t.warnings)

        # without the enlarged sheet the area counts on the level plan: no note at all
        t = build_takeoff("p", [level], pipes[:3], [], [], settings())
        assert t.summary.total_pipe_ft == pytest.approx(87.9)
        assert not any("reference-only" in w for w in t.warnings)


class TestFittingsOnPipes:
    def test_stale_and_orphaned_fittings_are_reported(self):
        s = sheet("P1.0A")
        run = pipe(s.id, 10.0, "CW", 2.0, points=[(100.0, 100.0), (300.0, 100.0)])
        ok = fitting(s.id, "elbow_90", "CW", 2.0, x=100.0, y=100.0)
        stale = fitting(s.id, "elbow_90", "CW", 1.0, x=300.0, y=100.0)
        wrong_system = fitting(s.id, "tee", "HW", 2.0, x=200.0, y=100.0)
        orphan = fitting(s.id, "elbow_90", "CW", 2.0, x=700.0, y=700.0)
        riser_centre = fitting(s.id, "elbow_90", "CW", 2.0, x=305.0, y=104.0)
        edited = _with(fitting(s.id, "elbow_90", "CW", 3.0, x=150.0, y=100.0), status="edited")
        manual = fitting(s.id, "elbow_90", "CW", 3.0, x=160.0, y=100.0, source="manual")
        t = build_takeoff("p", [s], [run], [ok, stale, wrong_system, orphan, riser_centre, edited, manual], [],
                          settings())
        assert ("2 detected fittings do not match the size or system of the pipe they sit on (P1.0A). "
                "Check them on the drawing.") in t.warnings
        assert "1 detected fitting is no longer on any pipe (P1.0A). Delete it or redraw the pipe." in t.warnings
        assert t.summary.fittings == 7  # a check, never a change to the counts


class TestCorruptData:
    def test_absurd_lengths_are_left_out_not_crashing(self):
        s = sheet("P1.0")
        t = build_takeoff("p", [s], [pipe(s.id, 1e300), pipe(s.id, 10.0)], [], [],
                          settings(hanger_spacing_ft=8.0))
        assert t.summary.total_pipe_ft == pytest.approx(10.0)
        assert any(w.startswith("1 pipe was left out") for w in t.warnings)


class TestXlsxText:
    def test_control_characters_never_break_the_workbook(self):
        s = sheet("P1.0\x01", title="PLAN\x01 LEVEL 1")
        t = build_takeoff("p", [s], [pipe(s.id, 10.0)], [], [fixture(s.id, "water_closet", "WC\x0b1")], settings())
        wb = load_workbook(io.BytesIO(to_xlsx(t, "Proj\x02", [s])))
        assert wb["Sheets"]["B2"].value == "PLAN LEVEL 1" and wb["Summary"]["A2"].value == "Proj"
        assert wb["Sheets"]["C2"].value == "Plan"  # the type in words, not its code

    def test_sheets_tab_shows_takeoff_quantities_next_to_detected_counts(self):
        s = sheet("P1.0", views=[view(1), view(2, "riser")], counts={"pipes": 3, "pipe_ft": 45.0,
                                                                       "existing_pipe_ft": 10.0, "fittings": 3,
                                                                       "fixtures": 1})
        pipes = [pipe(s.id, 30.0, view_id=1), pipe(s.id, 10.0, view_id=1, existing=True),
                 pipe(s.id, 15.0, view_id=2)]
        fits = [fitting(s.id, x=100.0, y=100.0, view_id=1), fitting(s.id, x=300.0, y=100.0, view_id=1, existing=True),
                fitting(s.id, x=100.0, y=100.0, view_id=2)]
        t = build_takeoff("p", [s], pipes, fits, [fixture(s.id)], settings())
        ws = load_workbook(io.BytesIO(to_xlsx(t, "P", [s])))["Sheets"]
        row = {ws.cell(row=1, column=c).value: ws.cell(row=2, column=c).value for c in range(1, ws.max_column + 1)}
        assert row["Takeoff Pipe LF"] == pytest.approx(t.summary.total_pipe_ft) == pytest.approx(30.0)
        assert row["Takeoff Fittings"] == t.summary.fittings == 1
        assert row["Takeoff Fixtures"] == 1
        assert row["Detected New Pipe LF"] == pytest.approx(45.0) and row["Detected Fittings (all)"] == 3
        assert row["Detected Existing Pipe LF"] == pytest.approx(10.0)


# ------------------------------------------------------------------ fixtures across disciplines (Track F)

def test_the_same_mark_on_two_disciplines_is_one_unit():
    """HU-1 drawn on the mechanical plan and again on the plumbing plan is one humidifier;
    WC-1 on two plumbing sheets is two water closets (the sum within a discipline)."""
    m = sheet("M1.0B").model_copy(update={"discipline": "mechanical"})
    p1, p2 = sheet("P1.1"), sheet("P1.2")
    fx = [fixture(m.id, "humidifier", "HU-1"), fixture(p1.id, "humidifier", "HU-1"),
          fixture(p1.id, "water_closet", "WC-1"), fixture(p2.id, "water_closet", "WC-1"),
          fixture(m.id, "other", "EF-1"), fixture(m.id, "other", "EF-1")]
    t = build_takeoff("p", [m, p1, p2], [], [], fx, settings())
    hu = _one(t, "fixture", tag="HU-1")
    assert hu.quantity == 1 and hu.by_sheet == {"P1.1": 1.0}  # ties: the plumbing sheet carries it
    assert {r.sheet_label for r in hu.item_refs} == {"M1.0B", "P1.1"}  # both occurrences traceable
    assert any("HU-1" in w and "M1.0B" in w for w in t.warnings)
    assert _one(t, "fixture", tag="WC-1").quantity == 2
    assert _one(t, "fixture", tag="EF-1").quantity == 2  # twice on one discipline's plan: two units
    # the discipline that shows more of them sets the quantity
    fx2 = fx + [fixture(m.id, "humidifier", "HU-1")]
    assert _one(build_takeoff("p", [m, p1, p2], [], [], fx2, settings()), "fixture", tag="HU-1").quantity == 2


def test_fixtures_on_sheets_of_unknown_discipline_add_up_with_plumbing():
    """A second floor whose title block was not read (discipline unknown) or a combined MEP
    sheet is not 'another discipline': its WC-1s add to the plumbing plan's."""
    p1 = sheet("P1.1").model_copy(update={"discipline": "plumbing"})
    p2 = sheet("P2.1").model_copy(update={"discipline": "unknown"})
    p3 = sheet("MP3.1").model_copy(update={"discipline": "mep"})
    fx = [fixture(p1.id, "water_closet", "WC-1"), fixture(p1.id, "water_closet", "WC-1"),
          fixture(p2.id, "water_closet", "WC-1"), fixture(p3.id, "water_closet", "WC-1")]
    t = build_takeoff("p", [p1, p2, p3], [], [], fx, settings())
    assert _one(t, "fixture", tag="WC-1").quantity == 4
    assert not any("another discipline" in w for w in t.warnings)


def test_inline_cleanouts_are_listed_by_system_and_size():
    s = sheet("P1.1")
    fx = [fixture(s.id, "cleanout", "WCO", system="SAN").model_copy(update={"size_in": size})
          for size in (2.0, 2.0, 4.0)] + [fixture(s.id, "cleanout", "WCO")]
    t = build_takeoff("p", [s], [], [], fx, settings())
    got = sorted((ln.system or "", ln.size_label or "", ln.quantity) for ln in _lines(t, "fixture"))
    assert got == [("", "", 1.0), ("SAN", '2"', 2.0), ("SAN", '4"', 1.0)]
    assert all("Cleanout" in ln.description for ln in _lines(t, "fixture"))


class TestEstimatorOutput:
    """Track I: fixture lines from the schedule, valves & specialties, confirmed vs needs data."""

    @pytest.mark.parametrize("text, name", [
        ("WATER HAMMER ARRESTER", "Water hammer arrester"),
        ("TIME SWITCH INTERMATIC #ET1705CSPST, 7 DAY, ONE CIRCUIT", "Time switch"),
        ("RECIRCULATION PUMP: BELL & GOSSETT # NBF-9U", "Recirculation pump"),
        ("DOUBLE CHECK VALVE BACKFLOW PREVENTER", "Double check valve backflow preventer"),
        ("A.O. SMITH # DEL-10", None),
        ("NORTEC NH-EL 010", None),
        ("", None),
    ])
    def test_schedule_names(self, text, name):
        from app.takeoff.compute import schedule_name

        assert schedule_name(text) == name

    def test_fixture_lines_read_like_an_estimators_list(self):
        s = sheet()
        fx = [fixture(s.id, "other", "WHA", bbox=(i * 50.0, 0.0, i * 50.0 + 10, 10.0)) for i in range(3)]
        fx += [fixture(s.id, "other", "TS"), fixture(s.id, "water_heater", "WH"), fixture(s.id, "humidifier", "HU-1"),
               fixture(s.id, "lavatory", "LV"), fixture(s.id, "other", "XYZ"), fixture(s.id, "pump", "P-1")]
        fx[0] = fx[0].model_copy(update={"size_code": '"A"'})
        fx[1] = fx[1].model_copy(update={"size_code": '"A"'})
        fx[2] = fx[2].model_copy(update={"size_code": '"B"'})
        desc = {"WHA": "WATER HAMMER ARRESTER", "TS": "TIME SWITCH INTERMATIC #ET1705", "WH": "A.O. SMITH # DEL-10",
                "LV": "LAVATORY", "P-1": "SUMP PUMP, FURNISHED BY OWNER"}
        t = build_takeoff("p", [s], [], [], fx, settings(), fixture_descriptions=desc)
        got = {ln.description: (ln.quantity, ln.subcategory, ln.group, ln.needs_data) for ln in _lines(t, "fixture")}
        assert got == {
            "Water hammer arrester (WHA), size A": (2.0, "specialty", "valves_specialties", None),
            "Water hammer arrester (WHA), size B": (1.0, "specialty", "valves_specialties", None),
            "Time switch (TS)": (1.0, "specialty", "valves_specialties", None),
            "Water heater (WH)": (1.0, "equipment", None, None),
            "Humidifier (HU-1)": (1.0, "by_others", None, None),
            "Lavatory (LV)": (1.0, "fixture", None, None),
            "Other (XYZ)": (1.0, "specialty", "valves_specialties", "type not known"),
            "Sump pump (P-1)": (1.0, "by_others", None, None),
        }
        assert t.summary.fixtures == 9 and t.summary.valves_specialties == 5

    @pytest.mark.parametrize("description, by_others", [
        ("SUMP PUMP, FURNISHED BY OWNER", True),
        ("RECIRCULATION PUMP, INSTALLED BY DIV 23", True),
        ("BOOSTER PUMP (N.I.C.)", True),
        ("SUMP PUMP, FURNISHED BY PLUMBING CONTRACTOR", False),  # this trade's own
        ("SUMP PUMP, FURNISHED AND INSTALLED BY DIV 22", False),
        ("SUMP PUMP, PROVIDED BY P.C.", False),
        ("SUMP PUMP: ZOELLER", False),
    ])
    def test_only_someone_else_furnishing_it_makes_a_connection_by_others(self, description, by_others):
        s = sheet()
        t = build_takeoff("p", [s], [], [], [fixture(s.id, "pump", "P-1")], settings(),
                          fixture_descriptions={"P-1": description})
        assert _one(t, "fixture").subcategory == ("by_others" if by_others else "equipment")

    def test_valves_are_listed_with_the_specialties(self):
        s = sheet()
        fits = [fitting(s.id, "ball_valve", "CW", 0.75, x=10.0), fitting(s.id, "union", "CW", 0.75, x=20.0),
                fitting(s.id, "elbow_90", "CW", 0.75, x=30.0)]
        t = build_takeoff("p", [s], [], fits, [fixture(s.id, "cleanout", "WCO")], settings())
        groups = {ln.item_type: ln.group for ln in t.lines}
        assert groups == {"ball_valve": "valves_specialties", "union": "valves_specialties", "elbow_90": None,
                          "cleanout": "valves_specialties"}
        assert t.summary.fittings == 3 and t.summary.valves_specialties == 3  # still counted as fittings

    def test_confirmed_and_needs_data_totals(self):
        s = sheet()
        pipes = [pipe(s.id, 10.0, "CW", 0.5), pipe(s.id, 4.0, "UNKNOWN", 1.0), pipe(s.id, 3.0, "SAN", None)]
        t = build_takeoff("p", [s], pipes, [fitting(s.id, "tee", "UNKNOWN", None)], [], settings())
        need = {(ln.category, ln.system): ln.needs_data for ln in t.lines}
        assert need == {("pipe", "CW"): None, ("pipe", "UNKNOWN"): "no system", ("pipe", "SAN"): "no size",
                        ("fitting", "UNKNOWN"): "no system"}
        assert (t.summary.confirmed_pipe_ft, t.summary.needs_data_pipe_ft, t.summary.needs_data_lines) == (
            10.0, 7.0, 3)
