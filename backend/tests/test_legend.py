"""Tests for app.pipeline.legend: line types, symbols, abbreviations, aliases and schedules."""
from __future__ import annotations

import json
import random
import re
import time
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pytest

from app.pipeline.labels import find_pipe_labels
from app.pipeline.legend import (
    build_legend,
    classify_fixture_text,
    classify_system_text,
    merge_legends,
    parse_legend_page,
    parse_schedule_page,
)
from app.pipeline.types import (
    FixtureTagInfo,
    Legend,
    LegendLineType,
    LegendSymbol,
    PageData,
    Segment,
    SheetMeta,
    Style,
    TextSpan,
    VPath,
    legend_from_dict,
)
from tests import pdf_testkit as kit
from tests.legend_helpers import (
    abbreviation_rows,
    draw_legend_sheet,
    draw_schedule_sheet,
    extract,
    line_type,
    new_page,
    put_text,
    table,
)

# ======================================================================== classifiers


@pytest.mark.parametrize(
    "text,expected",
    [
        ("DOMESTIC COLD WATER", "CW"),
        ("SOFTENED COLD WATER (SCW)", "CW"),
        ("NON POTABLE WATER (NPW)", "NPW"),
        ("WATER SERVICE (WS)", "CW"),
        ("TRAP PRIMER LINE (T)", "CW"),
        ("DOMESTIC HOT WATER", "HW"),
        ("140° DOMESTIC HOT WATER (140°)", "HW"),
        ("TEMPERED WATER", "HW"),
        ("DOMESTIC HOT WATER RECIRC.", "HWR"),
        ("HOT WATER RETURN", "HWR"),
        ("SOIL PIPING - ABOVE FLOOR (S)", "SAN"),
        ("WASTE PIPING - BELOW FLOOR (W)", "SAN"),
        ("GREASE WASTE - ABOVE FLOOR (GW)", "SAN"),
        ("INDIRECT DRAIN (ID)", "ID"),
        ("INDIRECT WASTE (IW)", "ID"),
        ("SUMP OR SEWAGE PUMP DISCHARGE (SPD)", "SAN"),
        ("ACID WASTE (AW)", "SAN"),
        ("VENT PIPING (V)", "VENT"),
        ("VENT BELOW GRADE (VBG)", "VENT"),
        ("ACID VENT (AV)", "VENT"),
        ("STORM DRAIN - ABOVE FLOOR (ST)", "STORM"),
        ("OVERFLOW STORM DRAIN - ABOVE FLOOR (OST)", "STORM"),
        ("ROOF DRAIN", "STORM"),
        ("NATURAL GAS (G)", "GAS"),
        ("MEDIUM PRESSURE NATURAL GAS ON ROOF (MPG)", "GAS"),
        ("LIQUIFIED PETROLEUM GAS (LPG)", "GAS"),
        ("CONDENSATE DRAIN (CD)", "CD"),
        ("CONDENSATE PUMP DISCHARGE (PD)", "CD"),
        ("AUXILIARY CONDENSATE DRAIN (ACD)", "CD"),
        ("HEATING HOT WATER SUPPLY (HWS)", "HHW"),
        ("HEATING HOT WATER RETURN (HWR)", "HHW"),
        ("CHILLED WATER SUPPLY (CWS)", "CHW"),
        ("CONDENSER WATER RETURN (CR)", "CNDW"),
        ("REFRIGERANT LIQUID (RL)", "RL"),
        ("REFRIGERANT DISCHARGE (HOT GAS) (RD)", "RL"),
        ("REFRIGERANT VENT (RV)", "RL"),
        # not one of our systems / ambiguous
        ("FIRE PROTECTION (FP)", None),
        ("FUEL OIL VENT (FOV)", None),
        ("MEDICAL VACUUM EXHAUST (VE)", None),
        ("COMPRESSED AIR (CA)", None),
        ("HIGH PRESSURE STEAM CONDENSATE (HPC)", "STEAMC"),
        ("LOW PRESSURE STEAM SUPPLY (LPS)", "STEAM"),
        ("MEDIUM PRESSURE STEAM CONDENSATE (MPC)", "STEAMC"),
        ("CARBON DIOXIDE (CO)", None),
        ("HOT/CHILLED WATER SUPPLY (HCS)", None),
        ("HEAT PUMP SUPPLY (HS)", None),
        ("DIRECTION OF FLOW", None),
        ("EXISTING PIPING TO BE REMOVED", None),
        ("DRAIN", None),
        ("", None),
    ],
)
def test_classify_system_text(text, expected):
    assert classify_system_text(text) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("WASTE", "SAN"),
        ("VENT", "VENT"),
        ("TRAP PRIMER", "CW"),
        ("HOT WATER SUPPLY", "HW"),
        ("ROOF DRAIN", "STORM"),
        ("VOLT", None),
        ("WIRE", None),
        ("GROUND", None),
        ("CANDELA", None),
        ("HEATING WATER PUMP", None),
        ("WATER HEATER", None),
        ("GAS WATER HEATER", None),
        ("ELECTRIC WATER COOLER", None),
        ("FLOOR DRAIN", None),
        ("WALL CLEANOUT", None),
        ("RETURN DUCT", None),
        ("TIME SWITCH", None),
        ("STEAM", "STEAM"),
        ("STEAM TRAP", None),
        ("AUTOMATIC AIR VENT", None),
        ("GAS COCK", None),
    ],
)
def test_classify_system_text_abbreviation_mode(text, expected):
    assert classify_system_text(text, device_check=True) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("TANK TYPE WATER CLOSET & TYPE", "water_closet"),
        ("WALL MOUNTED FLUSH VALVE WATER CLOSET & TYPE", "water_closet"),
        ("FLOOR-MOUNTED WATER CLOSET (ADA ACCESSIBLE)", "water_closet"),
        ("URINAL & TYPE", "urinal"),
        ("WALL-MOUNTED LAVATORY", "lavatory"),
        ("JANITOR'S SINK", "mop_sink"),
        ("JANITOR SINK", "mop_sink"),
        ("SERVICE SINK", "mop_sink"),
        ("BREAK SINK", "sink"),
        ("FLOOR SINK", "floor_sink"),
        ("SQUARE FLOOR DRAIN", "floor_drain"),
        ("SHOWER DRAIN", "floor_drain"),
        ("ROOF DRAIN (RD), SIZE & TYPE", "roof_drain"),
        ("WALL CLEANOUT (WCO)", "cleanout"),
        ("FLOOR CLEANOUT (FCO)", "cleanout"),
        ("ELECTRIC WATER COOLER", "drinking_fountain"),
        ("BOTTLE FILLER", "drinking_fountain"),
        ("ELECTRIC WATER HEATER 50 GAL", "water_heater"),
        ("EXPANSION TANK", "expansion_tank"),
        ("NONFREEZE WALL HYDRANT (NW)", "hose_bibb"),
        ("HOSE BIBB (HB)", "hose_bibb"),
        ("TRAP PRIMER WITH DISTRIBUTION UNIT", "trap_primer"),
        ("DOUBLE CHECK VALVE BACKFLOW PREVENTER", "backflow_preventer"),
        ("THERMOSTATIC MIXING VALVE", "mixing_valve"),
        ("RECIRCULATION PUMP", "pump"),
        ("HUMIDIFIER", "humidifier"),
        ("BALL VALVE", "valve"),
        ("CHECK VALVE", "valve"),
        ("WATER HAMMER ARRESTER", "arrester"),
        ("SHOCK ARRESTOR, PDI SIZE B", "arrester"),
        # fire protection is out of the plumbing takeoff's scope
        ("FIRE PUMP TEST HEADER", None),
        ("FIRE DEPARTMENT CONNECTION", None),
        ("INSPECTOR'S TEST CONNECTION", None),
        ("SPRINKLER HEAD - PENDENT", None),
        ("STANDPIPE HOSE VALVE", None),
        ("SIAMESE CONNECTION", None),
        ("DIRECTION OF FLOW", None),
        ("ELBOW DOWN", None),
        ("", None),
    ],
)
def test_classify_fixture_text(text, expected):
    assert classify_fixture_text(text) == expected


# ========================================================================= legend sheet


@pytest.fixture(scope="module")
def legend_page() -> PageData:
    doc = kit.Document()
    draw_legend_sheet(new_page(doc))
    return extract(doc[0], 0)


@pytest.fixture(scope="module")
def legend(legend_page) -> Legend:
    return parse_legend_page(legend_page)


def test_line_types(legend):
    got = {(lt.abbreviation, lt.system) for lt in legend.line_types}
    assert got == {
        ("CW", "CW"), ("HW", "HW"), ("HWR", "HWR"), ("S", "SAN"), ("W", "SAN"), ("V", "VENT"), ("G", "GAS"),
        ("CD", "CD"), ("T", "CW"), ("SCW", "CW"), ("ST", "STORM"),
    }


def test_line_type_details(legend):
    by_abbr = {lt.abbreviation: lt for lt in legend.line_types}
    cw = by_abbr["CW"]
    assert cw.label == "DOMESTIC COLD WATER"
    assert cw.bbox[0] == pytest.approx(60.0) and cw.bbox[2] == pytest.approx(130.0)
    assert cw.bbox[1] <= 70.0 <= cw.bbox[3]
    # the matched pen is the sample's own style key, including its dash pattern
    assert by_abbr["HW"].style.split("|")[2] == "4 2"
    assert by_abbr["V"].style.split("|")[2] == "6 3"
    assert by_abbr["CW"].style.split("|")[2] == ""
    # without inline text the abbreviation comes from the trailing parenthesis
    assert by_abbr["ST"].label == "STORM DRAIN (ST)" and by_abbr["ST"].style.split("|")[2] == "8 3"


def test_non_system_line_types_are_skipped(legend):
    labels = {lt.label for lt in legend.line_types}
    assert "FIRE PROTECTION (FP)" not in labels and "MEDICAL AIR (MA)" not in labels


def test_symbols(legend):
    got = {s.label: s for s in legend.symbols}
    assert set(got) == {"FLOOR DRAIN (FD)", "CLEANOUT", "WALL CLEANOUT (WCO)", "BALL VALVE",
                        "TANK TYPE WATER CLOSET & TYPE"}
    assert (got["FLOOR DRAIN (FD)"].fixture_type, got["FLOOR DRAIN (FD)"].abbreviation) == ("floor_drain", "FD")
    assert got["CLEANOUT"].fixture_type == "cleanout" and got["CLEANOUT"].abbreviation is None
    assert got["WALL CLEANOUT (WCO)"].abbreviation == "WCO"
    assert got["TANK TYPE WATER CLOSET & TYPE"].abbreviation == "WC-1"
    assert got["TANK TYPE WATER CLOSET & TYPE"].fixture_type == "water_closet"
    # the floor drain circle is r=5 around (358, 70)
    fd = got["FLOOR DRAIN (FD)"].bbox
    assert fd == pytest.approx((353.0, 65.0, 363.0, 75.0), abs=0.6)
    # pipe stubs drawn through the valve glyph are trimmed from its bbox
    valve = got["BALL VALVE"]
    assert valve.fixture_type == "valve"
    assert valve.bbox[2] - valve.bbox[0] <= 12.0


def test_abbreviations(legend):
    ab = legend.abbreviations
    assert ab["AFF"] == "ABOVE FINISHED FLOOR"
    assert ab["DCW"] == "DOMESTIC COLD WATER"  # 'TOKEN - DEF' in one span
    assert ab["IW"] == "INDIRECT WASTE"  # 'TOKEN = DEF'
    assert ab["GW"] == "GREASE WASTE"  # 'TOKEN: DEF'
    assert ab["RD"] == "ROOF DRAIN"  # the piping meaning wins over 'RETURN DUCT'
    assert ab["G"] == "NATURAL GAS"  # line type outranks 'G GROUND'
    assert ab["SCW"] == "SOFTENED COLD WATER"
    assert ab["FP"] == "FIRE PROTECTION"
    assert ab["WH"] == "WATER HEATER"
    # wrapped definitions, list markers and note numbers never become tokens
    assert "DRAIN" not in ab and "A." not in ab and "A" not in ab and "1" not in ab


def test_system_aliases(legend):
    al = legend.system_aliases
    assert al["S"] == "SAN" and al["W"] == "SAN" and al["V"] == "VENT" and al["T"] == "CW"
    assert al["G"] == "GAS" and al["SCW"] == "CW" and al["IW"] == "ID" and al["GW"] == "SAN"
    assert al["CWS"] == "CHW"  # legend overrides the condenser-water default
    assert al["TW"] == "HW" and al["RD"] == "STORM" and al["DCW"] == "CW"
    assert al["HWR"] == "HWR"  # 'HEATING HOT WATER RETURN' in the list must not re-map the plumbing token
    for token in ("D", "WH", "EWC", "HWP", "AFF", "FP", "MA"):
        assert token not in al, token


def test_source_pages(legend):
    assert legend.source_pages == [0]


def test_plumbing_tokens_never_remapped_to_hydronic():
    doc = kit.Document()
    page = new_page(doc)
    put_text(page, 60, 50, "ABBREVIATIONS", 8)
    abbreviation_rows(page, 60, 70, [("HWR", "HEATING HOT WATER RETURN"), ("RD", "REFRIGERANT DISCHARGE"),
                                     ("CWS", "CHILLED WATER SUPPLY"), ("HWS", "HOT WATER SUPPLY"),
                                     ("T", "TEMPERED WATER")])
    lg = parse_legend_page(extract(doc[0], 0))
    assert "HWR" not in lg.system_aliases and "RD" not in lg.system_aliases
    assert lg.system_aliases["CWS"] == "CHW"  # hydronic default -> other hydronic: allowed
    assert lg.system_aliases["HWS"] == "HW"  # hydronic default -> plumbing: allowed
    assert lg.system_aliases["T"] == "HW"  # plumbing -> plumbing: the legend wins
    assert lg.abbreviations["HWR"] == "HEATING HOT WATER RETURN"


def test_abbreviation_list_needs_rows_or_header():
    doc = kit.Document()
    page = new_page(doc)
    abbreviation_rows(page, 60, 70, [("CW", "COLD WATER"), ("HW", "HOT WATER")])  # 2 rows, no header
    abbreviation_rows(page, 400, 300, [("SS", "SANITARY SEWER")])  # 1 row under a header
    put_text(page, 400, 280, "LEGEND", 8)
    lg = parse_legend_page(extract(doc[0], 0))
    assert set(lg.abbreviations) == {"SS"}
    assert lg.system_aliases == {"SS": "SAN"}


def test_exploded_dashes_and_masked_inline_text():
    doc = kit.Document()
    page = new_page(doc)
    # a vent sample drawn as loose 5 pt dashes broken by 'V'
    for x in range(60, 85, 7):
        page.draw_line((x, 70), (x + 5, 70), width=0.8)
    for x in range(100, 125, 7):
        page.draw_line((x, 70), (x + 5, 70), width=0.8)
    put_text(page, 89, 70, "V")
    put_text(page, 140, 70, "VENT")
    # a continuous gas line with 'G' drawn on a white mask
    page.draw_line((60, 90), (130, 90), width=0.8)
    page.draw_rect(kit.Rect(90, 86, 100, 94), color=None, fill=(1, 1, 1))
    put_text(page, 92.5, 90, "G")
    put_text(page, 140, 90, "GAS PIPING")
    # a long rule and a boxed sample are not line types
    page.draw_line((60, 120), (400, 120), width=0.8)
    put_text(page, 408, 120, "COLD WATER")
    page.draw_rect(kit.Rect(60, 135, 130, 145), width=0.5)
    put_text(page, 138, 140, "HOT WATER")
    lg = parse_legend_page(extract(doc[0], 0))
    got = {(lt.abbreviation, lt.system) for lt in lg.line_types}
    assert got == {("V", "VENT"), ("G", "GAS")}
    vent = next(lt for lt in lg.line_types if lt.system == "VENT")
    assert vent.bbox[0] == pytest.approx(60.0) and vent.bbox[2] == pytest.approx(125.0, abs=1.0)


def test_legend_aliases_drive_label_parsing(legend):
    doc = kit.Document()
    page = new_page(doc)
    put_text(page, 100, 100, '3/4"SCW')
    put_text(page, 100, 200, '3/4"CWS')
    plan = extract(doc[0], 0)
    plain = {lb.raw: lb.system for lb in find_pipe_labels(plan)}
    with_legend = {lb.raw: lb.system for lb in find_pipe_labels(plan, legend)}
    assert plain == {'3/4"CWS': "CNDW"}
    assert with_legend == {'3/4"SCW': "CW", '3/4"CWS': "CHW"}


# ========================================================================== schedules


@pytest.fixture(scope="module")
def schedule_tags() -> dict[str, FixtureTagInfo]:
    doc = kit.Document()
    draw_schedule_sheet(new_page(doc))
    return parse_schedule_page(extract(doc[0], 0))


def test_mark_description_schedule(schedule_tags):
    wc = schedule_tags["WC-1"]
    assert wc.fixture_type == "water_closet"
    assert wc.description.startswith("WATER CLOSET, FLOOR MOUNTED")
    assert wc.connections == {"CW": 1.0, "SAN": 4.0, "VENT": 2.0}  # '–' means no hot water
    lv = schedule_tags["LV-1"]
    assert lv.connections == {"CW": 0.5, "HW": 0.5, "SAN": 1.5, "VENT": 1.5}
    assert "ADA COMPLIANT" in lv.description  # wrapped description line joined
    assert schedule_tags["MS-1"].fixture_type == "mop_sink"
    assert schedule_tags["FD-1"].connections == {"SAN": 3.0, "VENT": 2.0}
    assert schedule_tags["WH-1"].fixture_type == "water_heater"
    assert schedule_tags["EWC-1"].connections == {"CW": 0.5, "SAN": 1.25, "VENT": 1.25}


def test_branch_connection_schedule_with_combined_cells(schedule_tags):
    expected = {
        "EWC": ("drinking_fountain", {"CW": 0.5, "SAN": 2.0, "VENT": 2.0}),
        "FD": ("floor_drain", {"SAN": 3.0, "VENT": 2.0}),
        "JS": ("mop_sink", {"CW": 0.75, "HW": 0.75, "SAN": 3.0, "VENT": 2.0}),
        "LV": ("lavatory", {"CW": 0.5, "HW": 0.5, "SAN": 2.0, "VENT": 2.0}),
        "SINK": ("sink", {"CW": 0.5, "HW": 0.5, "SAN": 2.0, "VENT": 2.0}),
        "WC": ("water_closet", {"CW": 1.25, "SAN": 4.0, "VENT": 3.0}),
    }
    for tag, (ftype, conns) in expected.items():
        info = schedule_tags[tag]
        assert (info.fixture_type, info.connections) == (ftype, conns), tag
    assert schedule_tags["SINK"].description.startswith("BREAK SINK")


def test_equipment_schedules_use_title_and_tag(schedule_tags):
    assert schedule_tags["WH"].fixture_type == "water_heater"
    assert "A.O. SMITH" in schedule_tags["WH"].description
    assert schedule_tags["ET"].fixture_type == "expansion_tank"


def test_paragraph_tag_list(schedule_tags):
    assert schedule_tags["DCV"].fixture_type == "backflow_preventer"
    assert schedule_tags["DCV"].description == "DOUBLE CHECK VALVE BACKFLOW PREVENTER"
    assert schedule_tags["TP"].fixture_type == "trap_primer"
    assert schedule_tags["TS"].fixture_type == "other"
    assert schedule_tags["WHA"].fixture_type == "arrester"
    # tags already known from a table keep their connections
    assert schedule_tags["WC"].connections == {"CW": 1.25, "SAN": 4.0, "VENT": 3.0}


def test_non_fixture_tables_and_notes_ignored(schedule_tags):
    for bogus in ("GAS METER", "WATER METER", "ITEM", "NOTE", "NOTE:", "PIPE", "FAUCET-", "MARK", "FIXTURE"):
        assert bogus not in schedule_tags
    assert set(schedule_tags) == {"WC-1", "LV-1", "MS-1", "FD-1", "WH-1", "EWC-1", "EWC", "FD", "JS", "LV", "SINK",
                                  "WC", "WH", "ET", "DCV", "TP", "TS", "WHA"}


def test_text_only_table_with_stacked_headers():
    doc = kit.Document()
    page = new_page(doc)
    put_text(page, 60, 50, "FIXTURE CONNECTION SCHEDULE", 8)
    for x, top, bottom in [(60, "", "TAG"), (100, "", "DESCRIPTION"), (260, "COLD", "WATER"), (300, "HOT", "WATER"),
                           (340, "", "WASTE"), (380, "", "VENT")]:
        if top:
            put_text(page, x, 70, top)
        put_text(page, x, 78, bottom)
    rows = [("P-1", "WATER CLOSET", '1"', "-", '4"', '2"'), ("P-2", "LAVATORY", '1/2"', '1/2"', '1-1/2"', '1-1/2"'),
            ("P-3", "URINAL", '3/4"', "-", '2"', '1-1/2"')]
    for i, row in enumerate(rows):
        for x, cell in zip((60, 100, 260, 300, 340, 380), row):
            put_text(page, x, 92 + 10 * i, cell)
    tags = parse_schedule_page(extract(doc[0], 0))
    assert tags["P-1"].fixture_type == "water_closet" and tags["P-1"].connections == {"CW": 1.0, "SAN": 4.0, "VENT": 2.0}
    assert tags["P-2"].connections == {"CW": 0.5, "HW": 0.5, "SAN": 1.5, "VENT": 1.5}
    assert tags["P-3"].fixture_type == "urinal"
    assert set(tags) == {"P-1", "P-2", "P-3"}


def test_group_header_and_mark_beats_fixture_column():
    doc = kit.Document()
    page = new_page(doc)
    table(page, 60, 80, "PLUMBING FIXTURE SCHEDULE", [], [
        ["P-1", "LAVATORY", '1/2"', '1/2"', '2"', '1-1/2"'],
        ["P-2", "SERVICE SINK", '3/4"', '3/4"', '3"', '2"'],
    ], [40, 100, 30, 30, 30, 30], header_lines=[["", "", "CONNECTIONS", "", "", ""], ["MARK", "FIXTURE", "CW", "HW", "W", "V"]])
    tags = parse_schedule_page(extract(doc[0], 0))
    assert tags["P-1"].fixture_type == "lavatory"
    assert tags["P-1"].connections == {"CW": 0.5, "HW": 0.5, "SAN": 2.0, "VENT": 1.5}
    assert tags["P-2"].fixture_type == "mop_sink"


# ======================================================================== build / merge


def _image_page(doc: "kit.Document") -> None:
    page = new_page(doc)
    page.insert_image(page.rect, np.full((130, 200), 200, dtype=np.uint8))


@pytest.fixture(scope="module")
def drawing_set() -> tuple[list[PageData], list[SheetMeta]]:
    doc = kit.Document()
    plan = new_page(doc)  # 0: a plan with labels and a note pointing at the legend
    put_text(plan, 100, 100, '2"V')
    put_text(plan, 100, 120, '3/4"SCW')
    put_text(plan, 300, 300, "SEE LEGEND ON SHEET MP1.0 FOR ABBREVIATIONS")
    abbreviation_rows(plan, 600, 600, [("XX", "SOMETHING ELSE"), ("YY", "ANOTHER THING")])
    draw_legend_sheet(new_page(doc))  # 1
    draw_schedule_sheet(new_page(doc))  # 2
    _image_page(doc)  # 3: raster
    corner = new_page(doc)  # 4: plan sheet with a small legend block in a corner
    put_text(corner, 900, 600, "PLUMBING LEGEND", 8)
    line_type(corner, 900, 620, "GREASE WASTE (GW)", "GW")
    abbreviation_rows(corner, 900, 640, [("NG", "NATURAL GAS")])
    line_type(corner, 100, 100, "VENT", None)  # a stray plan line far from the legend block
    pages = [extract(doc[i], i) for i in range(len(doc))]
    metas = [SheetMeta(sheet_type=t) for t in ("plan", "legend", "schedule", "plan", "plan")]
    return pages, metas


def test_build_legend_whole_set(drawing_set):
    pages, metas = drawing_set
    lg = build_legend(pages, metas)
    assert lg.source_pages == [1, 2, 4]
    assert lg.system_aliases["SCW"] == "CW" and lg.system_aliases["NG"] == "GAS"
    assert any(lt.abbreviation == "GW" and lt.system == "SAN" for lt in lg.line_types)
    assert not any(lt.label == "VENT" for lt in lg.line_types)  # outside the corner legend region
    assert "XX" not in lg.abbreviations  # plan sheet without a legend header
    assert lg.fixture_tags["WC-1"].connections["SAN"] == 4.0
    assert len(lg.symbols) == 5
    # the merged legend drives label parsing on the plan
    assert {lb.raw: lb.system for lb in find_pipe_labels(pages[0], lg)} == {'2"V': "VENT", '3/4"SCW': "CW"}


def test_build_legend_detects_sheets_without_meta(drawing_set):
    pages, _ = drawing_set
    lg = build_legend(pages, [])
    assert {1, 2}.issubset(lg.source_pages)
    assert lg.fixture_tags and lg.abbreviations


def test_build_legend_is_json_round_trippable(drawing_set):
    pages, metas = drawing_set
    lg = build_legend(pages, metas)
    again = legend_from_dict(json.loads(json.dumps(asdict(lg))))
    assert again == lg


def test_build_legend_survives_bad_pages(drawing_set):
    pages, metas = drawing_set

    class Exploding(PageData):
        @property  # type: ignore[override]
        def texts(self):  # noqa: D401
            raise RuntimeError("corrupt cache")

        @texts.setter
        def texts(self, value):
            pass

    bad = Exploding(index=9, width=100, height=100, rotation=0, has_vector=False, is_raster=False, image="",
                    image_dpi=150, thumb="")
    junk = PageData(index=8, width=100, height=100, rotation=0, has_vector=True, is_raster=False, image="",
                    image_dpi=150, thumb="", segments=[Segment(0, float("nan"), 0, 1, 1, "x", 0)],
                    texts=[TextSpan(0, "LEGEND", (0, 0, 10, 5), 6, 0), TextSpan(1, "", (0, 0, 0, 0), 0, 0),
                           TextSpan(2, "CW", (float("inf"), 0, 1, 1), 6, 0)])
    lg = build_legend([bad, junk, pages[1]], [SheetMeta(sheet_type="legend")] * 3)
    assert lg.source_pages == [1]
    assert build_legend([], []) == Legend()


def test_parsers_never_raise_on_junk():
    junk = PageData(index=0, width=0, height=0, rotation=0, has_vector=False, is_raster=True, image="", image_dpi=0,
                    thumb="", styles={}, segments=[Segment(0, 1, 1, 1, 1, "", 0), Segment(1, 0, 0, 50, 0, "w|bad", 0)],
                    texts=[TextSpan(0, "MARK", (0, 0, 10, 8), 6, 0), TextSpan(1, "DESCRIPTION", (20, 0, 60, 8), 6, 0),
                           TextSpan(2, "WC-1", (0, 10, 10, 18), 0, 0), TextSpan(3, "ABBREVIATIONS", (0, 0, 0, 0), 6, 45)])
    assert isinstance(parse_legend_page(junk), Legend)
    assert isinstance(parse_schedule_page(junk), dict)
    empty = PageData(index=0, width=10, height=10, rotation=0, has_vector=False, is_raster=True, image="",
                     image_dpi=0, thumb="")
    assert parse_legend_page(empty) == Legend()
    assert parse_schedule_page(empty) == {}


def test_merge_legends_precedence_and_immutability():
    a = Legend(
        abbreviations={"CW": "COLD WATER"},
        system_aliases={"T": "CW"},
        line_types=[LegendLineType("CW", "COLD WATER", (0, 0, 10, 1), "w1.00|#000000||", "CW")],
        symbols=[LegendSymbol("FLOOR DRAIN", (0, 0, 5, 5), "floor_drain", "FD")],
        fixture_tags={"WC-1": FixtureTagInfo("WC-1", "other", "", {"CW": 1.0})},
        source_pages=[3],
    )
    b = Legend(
        abbreviations={"CW": "DOMESTIC COLD WATER", "HW": "HOT WATER"},
        system_aliases={"T": "HW", "SCW": "CW"},
        line_types=[LegendLineType("CW", "COLD WATER", (5, 5, 15, 6), "w1.00|#000000||", "CW"),
                    LegendLineType("HW", "HOT WATER", (0, 0, 10, 1), "w1.00|#ff0000||", "HW")],
        symbols=[LegendSymbol("FLOOR DRAIN", (9, 9, 12, 12), "floor_drain", "FD")],
        fixture_tags={"WC-1": FixtureTagInfo("WC-1", "water_closet", "WATER CLOSET", {"CW": 1.25, "SAN": 4.0}),
                      "LV-1": FixtureTagInfo("LV-1", "lavatory")},
        source_pages=[1, 3],
    )
    snapshot = (asdict(a), asdict(b))
    m = merge_legends(a, b)
    assert m.abbreviations == {"CW": "COLD WATER", "HW": "HOT WATER"}
    assert m.system_aliases == {"T": "CW", "SCW": "CW"}
    assert [lt.system for lt in m.line_types] == ["CW", "HW"]
    assert len(m.symbols) == 1
    wc = m.fixture_tags["WC-1"]
    assert wc.connections == {"CW": 1.0, "SAN": 4.0} and wc.fixture_type == "water_closet"
    assert wc.description == "WATER CLOSET" and "LV-1" in m.fixture_tags
    assert m.source_pages == [1, 3]
    assert (asdict(a), asdict(b)) == snapshot  # inputs untouched
    m.fixture_tags["WC-1"].connections["HW"] = 1.0
    assert "HW" not in a.fixture_tags["WC-1"].connections
    assert merge_legends(Legend(), Legend()) == Legend()


def test_merge_legends_keeps_each_pages_line_type_samples():
    """Two plan sheets carrying the same legend: both keep their sample boxes, so pipe
    detection can skip the samples on each sheet; same-page duplicates still collapse."""
    def sheet(page: int) -> Legend:
        return Legend(line_types=[LegendLineType("CW", "COLD WATER", (1960, 160, 2020, 172), "w0.50|#000000||", None, page),
                                  LegendLineType("SAN", "SANITARY", (1960, 180, 2020, 192), "w1.00|#000000||", None, page)])

    m = merge_legends(merge_legends(sheet(0), sheet(1)), sheet(1))
    assert sorted((lt.page, lt.system) for lt in m.line_types) == [(0, "CW"), (0, "SAN"), (1, "CW"), (1, "SAN")]


def test_dense_page_performance():
    rng = random.Random(3)
    styles = {k: Style(k, 0.5, "#000000", d, "") for k, d in (("w0.50|#000000||", ""), ("w0.50|#000000|6 3|", "6 3"))}
    keys = list(styles)
    segs = []
    for i in range(40_000):
        x, y = rng.uniform(0, 3000), rng.uniform(0, 2000)
        horiz = rng.random() < 0.5
        segs.append(Segment(i, x, y, x + (rng.uniform(5, 150) if horiz else 0), y + (0 if horiz else rng.uniform(5, 150)),
                            rng.choice(keys), i))
    vocab = ["LEGEND", "PLUMBING FIXTURE SCHEDULE", "MARK", "DESCRIPTION", "CW", "COLD WATER", '2"V', "FLOOR DRAIN",
             "WC-1", "SEE NOTE 3", "DOMESTIC HOT WATER", "SYMBOLS"]
    texts = []
    for i in range(5_000):
        t = rng.choice(vocab)
        x, y = rng.uniform(0, 3000), rng.uniform(0, 2000)
        texts.append(TextSpan(i, t, (x, y, x + len(t) * 3.6, y + 8.2), 6.0, 0.0))
    page = PageData(0, 3000, 2000, 0, True, False, "", 150, "", styles, [], segs, texts)
    t0 = time.perf_counter()
    build_legend([page], [SheetMeta(sheet_type="legend")])
    assert time.perf_counter() - t0 < 8.0


# ===================================================================== real / generated sets

REPO = Path(__file__).resolve().parents[2]
GENERATED = Path(__file__).resolve().parent / "fixtures" / "generated"


def test_client_raster_set_yields_empty_legend():
    sample = REPO / "samples" / "scan_set.pdf"
    if not sample.exists():
        pytest.skip("client sample not present")
    doc = kit.Document(sample)
    pages = [extract(doc[i], i) for i in range(len(doc))]
    metas = [SheetMeta(sheet_type="legend" if i == 10 else "schedule" if i == 15 else "plan") for i in range(len(doc))]
    assert build_legend(pages, metas) == Legend()


def _synthetic_doc(tmp_dir: Path) -> tuple["kit.Document", dict]:
    pdf, truth = GENERATED / "set_basic.pdf", GENERATED / "set_basic.truth.json"
    if not (pdf.exists() and truth.exists()):
        try:
            from tests.fixtures.synth import build_variant

            pdf = build_variant("set_basic", tmp_dir)
            truth = pdf.with_name("set_basic.truth.json")
        except Exception as exc:  # the generator is owned elsewhere; never fail on its account
            pytest.skip(f"synthetic set unavailable: {exc}")
    return kit.Document(pdf), json.loads(truth.read_text())


def _sheet_index(truth: dict, number: str) -> int | None:
    return next((p["index"] for p in truth.get("pages", []) if p.get("sheet_number") == number), None)


def test_synthetic_set_legend_and_schedule(tmp_path):
    doc, truth = _synthetic_doc(tmp_path)
    mp, p2 = _sheet_index(truth, "MP1.0"), _sheet_index(truth, "P2.0")
    if mp is None or p2 is None:
        pytest.skip("synthetic set has no MP1.0 / P2.0")
    pages = [extract(doc[i], i) for i in range(len(doc))]
    metas = [SheetMeta(sheet_type=p.get("sheet_type", "other")) for p in truth["pages"]]
    legend = build_legend(pages, metas)  # must run cleanly on every sheet, placeholders included
    for token in ("DATE", "DRAWN", "CHECKED", "JOB"):
        assert token not in legend.abbreviations  # title-block fields are not abbreviations
    if "TBD" in doc[mp].get_text() or "TBD" in doc[p2].get_text():
        pytest.skip("MP1.0 / P2.0 are still placeholders in the generator")
    systems = {lt.system for lt in legend.line_types}
    assert {"SAN", "VENT", "CW", "HW"} <= systems, systems
    assert legend.system_aliases.get("V", "VENT") == "VENT" and legend.system_aliases.get("W", "SAN") == "SAN"
    assert legend.fixture_tags, "no fixture schedule rows found on P2.0"
    truth_tags = {str(fx.get("tag")).upper() for p in truth["pages"] if p.get("sheet_type") in ("plan", "enlarged_plan")
                  for fx in p.get("fixtures", []) if isinstance(fx, dict) and fx.get("tag")}
    scheduled = {t for t in truth_tags if re.fullmatch(r"[A-Z]{1,4}(?:-\d+)?", t)}
    if scheduled:
        found = scheduled & set(legend.fixture_tags)
        assert len(found) >= 0.8 * len(scheduled), (sorted(scheduled - found))


def test_merge_sanitizes_aliases_from_any_source():
    llm_read = Legend(system_aliases={"hwr": "HHW", "RD": "RL", "CWS": "CHW", "SCW": "CW", "X": "NOT_A_SYSTEM",
                                      "V": "UNKNOWN"})
    merged = merge_legends(Legend(), llm_read)
    assert merged.system_aliases == {"CWS": "CHW", "SCW": "CW"}
    assert merge_legends(llm_read, Legend()).system_aliases == {"CWS": "CHW", "SCW": "CW"}


def test_symbol_header_and_tag_fallback():
    doc = kit.Document()
    page = new_page(doc)
    table(page, 60, 80, "PLUMBING FIXTURE SCHEDULE", ["SYMBOL", "DESCRIPTION", "COLD WATER", "WASTE", "VENT"], [
        ["HB-1", "FROST PROOF, KEYED", '3/4"', "", ""],  # no keyword: the tag decides (hose bibb)
        ["RP", "WATTS LF909, 2 INCH", '2"', "", ""],  # backflow preventer by tag
        ["SH-1", "SHOWER, ADA, PRESSURE BALANCE", '1/2"', '2"', '1-1/2"'],
        ["UR-1", "URINAL, WALL HUNG, 0.125 GPF", '3/4"', '2"', '1-1/2"'],
        ["BF-1", "BOTTLE FILLER WITH EWC", '1/2"', '1-1/4"', '1-1/4"'],
        ["XQ-9", "SPECIAL ITEM", "", "", ""],
    ], [40, 150, 50, 40, 40])
    tags = parse_schedule_page(extract(doc[0], 0))
    assert {k: v.fixture_type for k, v in tags.items()} == {
        "HB-1": "hose_bibb", "RP": "backflow_preventer", "SH-1": "shower", "UR-1": "urinal",
        "BF-1": "drinking_fountain", "XQ-9": "other",
    }
    assert tags["RP"].connections == {"CW": 2.0}
    assert tags["UR-1"].connections == {"CW": 0.75, "SAN": 2.0, "VENT": 1.5}


def test_reduced_pitch_rows_crop_each_sample_to_its_own_row():
    """On a reduced print the rows sit 1.5 text heights apart: the vacuum relief's caret and stem
    reach up into the wall-hydrant row; neither row's sample may take the other's strokes."""
    st = "w0.50|#000000||"
    segs, texts = [], []

    def seg(a, b):
        segs.append(Segment(len(segs), a[0], a[1], b[0], b[1], st, len(segs)))

    def text(t, x, cy, size=3.9):
        texts.append(TextSpan(len(texts), t, (x, cy - size / 2, x + 0.6 * size * len(t), cy + size / 2), size, 0.0))

    text("PLUMBING SYMBOLS LEGEND", 730.0, 250.0, 5.0)
    rows = [("HOSE BIBB (HB)", 266.64), ("NONFREEZE WALL HYDRANT (NW)", 272.4), ("VACUUM RELIEF VALVE", 278.16),
            ("CLEANOUT", 283.92)]
    for label, cy in rows:
        text(label, 762.0, cy)
    seg((730.56, 266.64), (754.68, 266.64)); seg((754.08, 265.8), (754.08, 267.36))  # hose bibb
    seg((730.56, 272.4), (755.76, 272.4)); seg((754.08, 270.84), (754.08, 273.96))  # wall hydrant: two ticks
    seg((755.16, 271.56), (755.16, 273.12))
    seg((746.76, 275.88), (748.32, 274.44)); seg((748.32, 274.44), (749.76, 275.88))  # caret ...
    seg((748.32, 274.44), (748.32, 280.2)); seg((730.56, 280.2), (755.76, 280.2))  # ... its stem and line
    seg((730.56, 283.92), (752.0, 283.92))  # cleanout
    seg((752.0, 282.6), (752.0, 285.2)); seg((752.0, 282.6), (754.0, 283.92)); seg((754.0, 283.92), (752.0, 285.2))
    seg((730.56, 255.0), (730.56, 300.0))  # the column rule every sample starts on (runs past all rows)
    styles = {st: Style(st, 0.5, "#000000", "", "")}
    paths = [VPath(i, (min(s.x1, s.x2), min(s.y1, s.y2), max(s.x1, s.x2), max(s.y1, s.y2)), st, None, False, [i], 0, i)
             for i, s in enumerate(segs)]
    page = PageData(10, 1224, 792, 0, True, False, "", 150, "", styles=styles, paths=paths, segments=segs, texts=texts)
    syms = {s.label: s.bbox for s in parse_legend_page(page).symbols}
    nw = syms.get("NONFREEZE WALL HYDRANT (NW)")
    assert nw is not None and nw[3] <= 274.2 and nw[0] >= 750.0, nw  # its ticks only, no caret
    assert "HOSE BIBB (HB)" in syms and "CLEANOUT" in syms  # a rule past every row cuts no sample out
