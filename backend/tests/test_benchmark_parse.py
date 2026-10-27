"""Reading estimator manual takeoffs (app.benchmark.parse / vocab): files, headers, lines."""
from __future__ import annotations

import io

import pytest
from openpyxl import Workbook

from app.benchmark import vocab
from app.benchmark.parse import (
    Grid,
    ParseError,
    detect_mapping,
    detect_mappings,
    parse_quantity,
    previews,
    read_file,
    read_lines,
    size_from_cell,
    sizes_in_text,
    stats,
)


def _lines(rows, name="Takeoff"):
    grid = Grid(name, rows)
    mapping = detect_mapping(grid)
    return mapping, read_lines([grid], [mapping])


def _one(desc, qty=10, unit=None, **cols):
    """Read one description row under a plain Description / Qty / Unit header."""
    header = ["Description", "Qty", "Unit"] + list(cols)
    row = [desc, qty, unit] + list(cols.values())
    _, lines = _lines([header, row])
    assert len(lines) == 1, lines
    return lines[0]


def _xlsx(sheets: dict[str, list[list]]) -> bytes:
    wb = Workbook()
    first = True
    for name, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet(name)
        if first:
            ws.title = name
            first = False
        for row in rows:
            ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ================================================================ quantities & sizes

@pytest.mark.parametrize(
    "value, expected",
    [
        (125.5, (125.5, None)),
        (12, (12.0, None)),
        ("1,234.5", (1234.5, None)),
        ("85'-3\"", (85.25, "LF")),
        ("85' 3 1/2\"", (85 + 3.5 / 12, "LF")),
        ("12'", (12.0, "LF")),
        ('6"', (0.5, "LF")),
        ("12 LF", (12.0, "LF")),
        ("12lf", (12.0, "LF")),
        ("3 EA", (3.0, "EA")),
        ("3 each", (3.0, "EA")),
        ("4 m", (4.0, "M")),
        ("1 LS", (1.0, "LOT")),
        ("-5", (-5.0, None)),
        ("", (None, None)),
        ("n/a", (None, None)),
        (None, (None, None)),
        (True, (None, None)),
    ],
)
def test_parse_quantity(value, expected):
    got = parse_quantity(value)
    assert got[1] == expected[1]
    if expected[0] is None:
        assert got[0] is None
    else:
        assert got[0] == pytest.approx(expected[0])


@pytest.mark.parametrize(
    "value, expected",
    [(2, 2.0), (1.5, 1.5), ('1-1/2"', 1.5), ("1 1/2", 1.5), ("3/4", 0.75), ('3/4"', 0.75), ("2 IN", 2.0),
     ("½\"", 0.5), ('4" x 2"', 4.0), (7.3, None), ("big", None), (None, None)],
)
def test_size_from_cell(value, expected):
    assert size_from_cell(value) == expected


def test_sizes_in_text():
    assert sizes_in_text('2" CW TYPE L COPPER') == [2.0]
    assert sizes_in_text('1-1/4" X 1" TEE') == [1.25, 1.0]
    assert sizes_in_text('4"X3" REDUCER') == [4.0, 3.0]
    assert sizes_in_text("12'-6\" FROM WALL") == []  # a dimension, not a size
    assert sizes_in_text("1/4 BEND") == []  # a bend angle, not a size


# ======================================================================== vocabulary

def test_system_vocabulary():
    assert vocab.system_from_cell("Domestic Cold Water") == "CW"
    assert vocab.system_from_cell("S") == "SAN"  # single letters only as a whole System cell
    assert vocab.system_from_cell("DHWR") == "HWR"
    assert vocab.system_from_cell("Waste & Vent") is None  # two systems
    assert vocab.systems_in(vocab.words("HOT WATER RETURN")) == ["HWR"]  # longest phrase wins
    assert vocab.systems_in(vocab.words("BALL VALVE")) == []  # VALVE is not V
    assert vocab.systems_in(vocab.without_fitting_names(vocab.words("SANITARY TEE"))) == []


def test_unit_vocabulary():
    assert vocab.unit_of("L.F.") == "LF"
    assert vocab.unit_of("lin ft") == "LF"
    assert vocab.unit_of("ea.") == "EA"
    assert vocab.unit_of("PCS") == "EA"
    assert vocab.unit_of("LOT") == "LOT"
    assert vocab.unit_of("bananas") is None


def test_total_rows():
    for text in ("TOTAL", "Subtotal CW", "Sub-total", "GRAND TOTAL", "Domestic water total", "Totals:"):
        assert vocab.is_total_row(text), text
    assert not vocab.is_total_row('2" CW TOTAL FLOW PIPE RISER')


# =========================================================== the scope's examples

def test_reads_the_scope_examples():
    cw = _one('2" CW TYPE L COPPER', 84, "LF")
    assert (cw.category, cw.system, cw.size_in, cw.unit, cw.quantity) == ("pipe", "CW", 2.0, "LF", 84)
    assert cw.material == "Copper Type L"

    san = _one('4" NH CI SANITARY', 250, "LF")
    assert (san.category, san.system, san.size_in, san.material) == ("pipe", "SAN", 4.0, "Cast iron")

    valve = _one('3/4" BALL VALVE', 4, "EA")
    assert (valve.category, valve.item_type, valve.size_in, valve.quantity, valve.unit) == ("valve", "valve", 0.75, 4, "EA")
    assert any("ball valve" in n for n in valve.notes)

    wc = _one("WATER CLOSET WC-1", 9, "EA")
    assert (wc.category, wc.item_type, wc.tag, wc.system, wc.size_in) == ("fixture", "water_closet", "WC-1", None, None)


@pytest.mark.parametrize(
    "desc, unit, category, system, size, item",
    [
        ('2"V', "LF", "pipe", "VENT", 2.0, None),
        ('(E)4"S', "LF", "pipe", "SAN", 4.0, None),
        ('1-1/2" DHW', "LF", "pipe", "HW", 1.5, None),
        ('4" STORM DRAIN PVC', "LF", "pipe", "STORM", 4.0, None),
        ('3/4" A/C CONDENSATE', "LF", "pipe", "CD", 0.75, None),
        ('1" NATURAL GAS BLACK STEEL', "LF", "pipe", "GAS", 1.0, None),
        ('4" 90 ELL', "EA", "fitting", None, 4.0, "elbow_90"),
        ('4" 1/4 BEND', "EA", "fitting", None, 4.0, "elbow_90"),
        ('2" 1/8 BEND', "EA", "fitting", None, 2.0, "elbow_45"),
        ('4" x 2" SANITARY TEE', "EA", "fitting", None, 4.0, "tee"),
        # an estimator's combo wye is the takeoff's "Combination wye & 1/8 bend" (a tee), however written
        ('4" COMBO WYE', "EA", "fitting", None, 4.0, "tee"),
        ('4" x 2" COMBO', "EA", "fitting", None, 4.0, "tee"),
        ('4" WYE & 1/8 BEND', "EA", "fitting", None, 4.0, "tee"),
        ('4" x 2" Combination wye & 1/8 bend', "EA", "fitting", None, 4.0, "tee"),  # the takeoff's DWV names
        ('4" DOUBLE COMBO WYE', "EA", "fitting", None, 4.0, "cross"),
        ('4" x 2" WYE', "EA", "fitting", None, 4.0, "wye"),
        ('4" LATERAL', "EA", "fitting", None, 4.0, "wye"),
        ('4" x 2" Double combination wye & 1/8 bend', "EA", "fitting", None, 4.0, "cross"),
        ('4" Sanitary tee', "EA", "fitting", None, 4.0, "tee"),
        ('4" 1/4 bend', "EA", "fitting", None, 4.0, "elbow_90"),
        ('2" x 1-1/2" REDUCER', "EA", "fitting", None, 2.0, "reducer"),
        ('1" COUPLING', "EA", "fitting", None, 1.0, "coupling"),
        ('4" TEST CAP', "EA", "fitting", None, 4.0, "cap"),
        ('2" GATE VALVE', "EA", "valve", None, 2.0, "valve"),
        ("REDUCED PRESSURE BACKFLOW PREVENTER", "EA", "fixture", None, None, "backflow_preventer"),
        ("THERMOSTATIC MIXING VALVE", "EA", "fixture", None, None, "mixing_valve"),
        ("FLOOR DRAIN FD-1 W/ TRAP PRIMER", "EA", "fixture", None, None, "floor_drain"),
        ("LAVATORY", "EA", "fixture", None, None, "lavatory"),
        ("ROOF DRAIN", "EA", "fixture", None, None, "roof_drain"),
        ('4" ROOF DRAIN', "LF", "pipe", "STORM", 4.0, None),  # in LF it is the storm pipe
        ("EWC-2", "EA", "fixture", None, None, "drinking_fountain"),
        # a combination waste and vent system is sanitary pipe, not a combination wye
        ('4" COMBINATION WASTE & VENT', "LF", "pipe", "SAN", 4.0, None),
        ('3" Combination waste and vent - PVC', "LF", "pipe", "SAN", 3.0, None),
        ('4" COMBO WASTE & VENT', "LF", "pipe", "SAN", 4.0, None),
        ('4" COMBINATION WASTE/VENT', "LF", "pipe", "SAN", 4.0, None),
        ('3" COMBO WASTE / VENT', "LF", "pipe", "SAN", 3.0, None),
        ('4" x 2" COMBINATION', "EA", "fitting", None, 4.0, "tee"),  # the fitting alone still reads as one
        ('4" VENT THRU ROOF', "EA", "fitting", None, 4.0, "vtr"),
    ],
)
def test_reads_descriptions(desc, unit, category, system, size, item):
    line = _one(desc, 3, unit)
    assert line.compared, (line.reason, line.notes)
    assert (line.category, line.system, line.size_in, line.item_type) == (category, system, size, item)


def test_existing_work_is_marked():
    assert _one('(E) 4" SAN', 10, "LF").existing
    assert _one('EXISTING 2" CW', 10, "LF").existing
    assert not _one('4" SAN', 10, "LF").existing


def test_elbow_without_angle_is_a_90_with_a_note():
    line = _one('2" ELBOW', 3, "EA")
    assert line.item_type == "elbow_90"
    assert any("90°" in n for n in line.notes)


@pytest.mark.parametrize(
    "desc, unit, reason",
    [
        ('1" PIPE INSULATION', "LF", "insulation"),
        ("HANGERS", "EA", "hangers"),
        ("LABOR - PLUMBER", "EA", "labor_pricing"),
        ("12x10 SUPPLY DUCT", "LF", "ductwork"),
        ("SPRINKLER HEADS", "EA", "fire"),
        ("CORE DRILLING", "EA", "site_work"),
        ("TESTING AND FLUSHING", "LOT", "lump_sum"),
        ("MISC PARTS", "EA", "not_recognized"),
        ('2" CW COPPER', "EA", "pipe_in_pieces"),
        ('4" 90 ELL', "LF", "count_in_lf"),
    ],
)
def test_lines_not_compared_keep_a_reason(desc, unit, reason):
    line = _one(desc, 5, unit)
    assert not line.compared
    assert line.reason_code == reason
    assert line.reason


def test_site_words_do_not_hide_a_pipe_line():
    line = _one('4" SAN BELOW SLAB IN TRENCH', 20, "LF")
    assert line.compared and line.system == "SAN"


def test_zero_negative_and_meters():
    assert _one('2" CW', 0, "LF").reason_code == "zero"
    assert _one('2" CW', -3, "LF").reason_code == "negative"
    meters = _one('2" CW', 10, "M")
    assert meters.quantity == pytest.approx(32.8084)
    assert any("meters" in n for n in meters.notes)


def test_unit_assumed_for_a_sized_pipe_without_unit():
    line = _one('2" CW COPPER', 40, None)
    assert (line.category, line.unit) == ("pipe", "LF")
    assert any("Unit not stated" in n for n in line.notes)


# =========================================================================== headers

def test_header_below_title_rows_and_pricing_ignored():
    rows = [
        ["ACME MECHANICAL — PLUMBING TAKEOFF"],
        ["Project: Clinic", None, "Date: 2026-10-01"],
        [],
        ["Item #", "Description", "Size", "System", "Material", "Qty", "Unit", "Unit Cost", "Total $"],
        [1, "COPPER PIPE", '2"', "CW", "TYPE L", 84, "LF", 12.5, 1050],
    ]
    mapping, lines = _lines(rows)
    assert mapping.header_row == 4
    assert mapping.columns == {"description": 1, "size": 2, "system": 3, "material": 4, "quantity": 5, "unit": 6}
    assert lines[0].quantity == 84 and lines[0].system == "CW" and lines[0].size_in == 2.0


def test_header_vocabulary_variants():
    rows = [["Material Description", "Dia.", "Service", "Takeoff Qty", "U/M", "Material $"],
            ["TYPE L COPPER", 1.5, "DCW", 103, "LF", 0]]
    mapping, lines = _lines(rows)
    assert mapping.columns == {"description": 0, "size": 1, "system": 2, "quantity": 3, "unit": 4}
    assert (lines[0].system, lines[0].size_in, lines[0].quantity) == ("CW", 1.5, 103)


def test_unit_in_the_quantity_header():
    mapping, lines = _lines([["Description", "Qty (LF)"], ['2" CW', 40]])
    assert mapping.columns["length"] == 1
    assert lines[0].unit == "LF"
    mapping, _ = _lines([["Description", "Quantity EA"], ["LAVATORY", 4]])
    assert mapping.columns["count"] == 1


def test_length_and_count_columns_like_a_markup_export():
    rows = [
        ["Subject", "Page Label", "Length", "Count", "Layer"],
        ['2" CW TYPE L COPPER', "P1.0A", "85'-3\"", None, "P-CW"],
        ['2" 90 ELBOW', "P1.0A", None, 4, "P-FIT"],
        ["WATER CLOSET", "P1.0B", None, 3, "P-FIX"],
    ]
    mapping, lines = _lines(rows)
    assert mapping.columns == {"description": 0, "sheet": 1, "length": 2, "count": 3, "notes": 4}
    pipe, fitting, fixture = lines
    assert (pipe.category, pipe.quantity, pipe.unit, pipe.sheet_ref) == ("pipe", 85.25, "LF", "P1.0A")
    assert (fitting.category, fitting.quantity, fitting.unit) == ("fitting", 4, "EA")
    assert (fixture.item_type, fixture.quantity, fixture.sheet_ref) == ("water_closet", 3, "P1.0B")


def test_type_column_holding_materials_is_material():
    rows = [["Description", "Type", "Qty", "Unit"], ['2" CW', "TYPE L COPPER", 10, "LF"], ['3" SAN', "PVC DWV", 5, "LF"]]
    mapping, lines = _lines(rows)
    assert mapping.columns.get("material") == 1 and "category" not in mapping.columns
    assert lines[0].material == "TYPE L COPPER"


def test_category_column_decides():
    rows = [["Category", "Description", "Qty", "Unit"], ["Valves", '2" BRONZE', 2, "EA"], ["Fixtures", "WC-1", 3, "EA"]]
    _, lines = _lines(rows)
    assert lines[0].category == "valve" and lines[0].size_in == 2.0
    assert lines[1].category == "fixture" and lines[1].item_type == "water_closet"


def test_no_header_row_guesses_from_contents():
    rows = [['2" CW TYPE L COPPER', 84, "LF"], ['4" NH CI SANITARY', 250, "LF"], ["LAVATORY", 8, "EA"]]
    mapping, lines = _lines(rows)
    assert mapping.header_row is None
    assert mapping.columns["description"] == 0 and mapping.columns["quantity"] == 1 and mapping.columns["unit"] == 2
    assert mapping.note and "guessed" in mapping.note
    assert [line.category for line in lines] == ["pipe", "pipe", "fixture"]


def test_repeated_header_rows_are_skipped():
    rows = [["Description", "Qty", "Unit"], ['2" CW', 10, "LF"], ["Description", "Qty", "Unit"], ['3" SAN', 5, "LF"]]
    _, lines = _lines(rows)
    assert [line.text for line in lines] == ['2" CW', '3" SAN']


# ==================================================================== context rows

def test_headings_give_system_and_category():
    rows = [
        ["Description", "Size", "Qty", "Unit"],
        ["DOMESTIC COLD WATER"],
        ["TYPE L COPPER", '1"', 50, "LF"],
        ["FITTINGS"],
        ["90 ELL", '1"', 4, "EA"],
        ["VALVES"],
        ["BALL", '1"', 2, "EA"],
        ["SANITARY & VENT"],
        ["PVC DWV", '2"', 10, "LF"],
        ["LEVEL 2"],  # a location heading keeps the context
        ['4" SAN', None, 30, "LF"],
    ]
    _, lines = _lines(rows)
    pipe, ell, valve, ambiguous, san = lines
    assert (pipe.system, pipe.category) == ("CW", "pipe")
    assert any("heading" in n for n in pipe.notes)
    assert (ell.system, ell.category, ell.item_type) == ("CW", "fitting", "elbow_90")
    assert (valve.category, valve.system, valve.size_in) == ("valve", "CW", 1.0)
    assert ambiguous.system is None and any("several systems" in n for n in ambiguous.notes)
    assert san.system == "SAN"


def test_worksheet_name_gives_the_system():
    grid = Grid("Storm", [["Description", "Size", "Qty", "Unit"], ["PVC DWV", 6, 113, "LF"], ["SANITARY TEE", 6, 5, "EA"]])
    lines = read_lines([grid], [detect_mapping(grid)])
    assert [line.system for line in lines] == ["STORM", "STORM"]  # 'SANITARY TEE' is a fitting name


def test_subtotals_and_item_rows_without_quantity():
    rows = [
        ["Description", "Qty", "Unit"],
        ['2" CW', 10, "LF"],
        ["SUBTOTAL", 10, "LF"],
        ["WATER CLOSET", None, "EA"],  # an item without its quantity
        ["NOTE: ALL PIPING PER SPECIFICATION SECTION 22 11 16 AND LOCAL CODE"],
        ["GRAND TOTAL", 10],
    ]
    _, lines = _lines(rows)
    assert [(line.row, line.reason_code) for line in lines] == [(2, None), (3, "subtotal"), (4, "no_quantity"), (6, "subtotal")]


def test_stats_counts_by_category_and_reason():
    _, lines = _lines([["Description", "Qty", "Unit"], ['2" CW', 10, "LF"], ["LAVATORY", 2, "EA"], ["HANGERS", 4, "EA"], ["TOTAL", 16]])
    s = stats(lines, rows_read=4)
    assert s == {
        "rows_read": 4, "lines": 4, "compared": 2, "not_compared": 2,
        "by_category": {"pipe": 1, "fixture": 1}, "not_compared_by_reason": {"hangers": 1, "subtotal": 1},
    }


# ============================================================================= files

def test_reads_xlsx_with_several_worksheets_and_skips_the_summary():
    data = _xlsx({
        "Summary": [["System", "Total LF"], ["DOMESTIC WATER", 500]],
        "Domestic Water": [["Description", "Size", "Service", "Qty", "Unit"], ["COPPER", 1, "CW", 50, "LF"]],
        "Notes": [["Everything per spec."]],
    })
    grids, warnings = read_file(data, "takeoff.xlsx")
    assert [g.name for g in grids] == ["Summary", "Domestic Water", "Notes"] and not warnings
    mappings = detect_mappings(grids)
    assert [m.included for m in mappings] == [False, True, False]
    assert "summary" in (mappings[0].note or "").lower()
    lines = read_lines(grids, mappings)
    assert len(lines) == 1 and lines[0].worksheet == "Domestic Water"
    pv = previews(grids, mappings)
    assert pv[1].rows[1] == ["COPPER", "1", "CW", "50", "LF"] and pv[1].n_cols == 5


def test_summary_is_read_when_nothing_else_qualifies():
    data = _xlsx({"Summary": [["Description", "Qty", "Unit"], ['2" CW', 10, "LF"]]})
    grids, _ = read_file(data, "t.xlsx")
    assert detect_mappings(grids)[0].included


def test_formula_without_saved_value_is_reported():
    data = _xlsx({"Takeoff": [["Description", "Qty", "Unit"], ['2" CW', "=10*2", "LF"]]})
    grids, _ = read_file(data, "t.xlsx")
    lines = read_lines(grids, detect_mappings(grids))
    assert lines[0].reason_code == "formula"


def test_reads_csv_with_semicolons_and_cp1252():
    data = 'Description;Qty;Unit\n2" CW TYPE L COPPER;84;LF\nLAVATORY – WALL HUNG;8;EA\n'.encode("cp1252")
    grids, _ = read_file(data, "takeoff.csv")
    assert grids[0].name == "takeoff"
    lines = read_lines(grids, detect_mappings(grids))
    assert [(line.category, line.quantity) for line in lines] == [("pipe", 84), ("fixture", 8)]


@pytest.mark.parametrize(
    "data, name, message",
    [
        (b"", "t.csv", "empty"),
        (b"\xd0\xcf\x11\xe0 old excel", "t.xls", ".xls"),
        (b"%PDF-1.7", "t.pdf", "Excel"),
        (b"PK\x03\x04 not really a zip", "t.xlsx", "Couldn’t read this Excel file"),
        (b"\n\n\n", "t.csv", "No rows"),
    ],
)
def test_unreadable_files(data, name, message):
    with pytest.raises(ParseError, match=message):
        read_file(data, name)


def test_long_files_are_capped(monkeypatch):
    from app.benchmark import parse

    monkeypatch.setattr(parse, "MAX_ROWS", 5)
    data = ("Description,Qty,Unit\n" + "".join(f'2" CW,{i},LF\n' for i in range(1, 20))).encode()
    grids, warnings = read_file(data, "t.csv")
    assert len(grids[0].rows) == 5 and warnings and "first 5" in warnings[0]


# ===================================================================== workbooks

def _grid(name, rows):
    return Grid(name, [["Description", "Qty", "Unit"]] + rows)


def test_worksheets_repeating_others_are_left_out():
    pipe = _grid("Pipe", [['2" CW', 10, "LF"], ['3" SAN', 20, "LF"], ['4" SAN', 30, "LF"]])
    fixtures = _grid("Fixtures", [["WATER CLOSET", 3, "EA"], ["LAVATORY", 2, "EA"]])
    by_sheet = _grid("By sheet", [
        ['2" CW', 4, "LF"], ['2" CW', 6, "LF"], ['3" SAN', 20, "LF"], ['4" SAN', 30, "LF"],
        ["WATER CLOSET", 3, "EA"], ["LAVATORY", 2, "EA"],
    ])
    mappings = detect_mappings([pipe, fixtures, by_sheet])
    assert [m.included for m in mappings] == [True, True, False]
    assert "Repeats the quantities of Pipe, Fixtures" in (mappings[2].note or "")


def test_floor_by_floor_worksheets_are_all_read():
    level1 = _grid("Level 1", [['2" CW', 10, "LF"], ['3" SAN', 20, "LF"], ['4" SAN', 30, "LF"]])
    level2 = _grid("Level 2", [['2" CW', 12, "LF"], ['3" SAN', 25, "LF"], ['4" SAN', 30, "LF"]])
    assert [m.included for m in detect_mappings([level1, level2])] == [True, True]


def test_a_smaller_typical_floor_worksheet_is_still_read():
    """Level 2 repeats most of Level 1 and has less of the rest: a floor of its own, not a repeat."""
    level1 = _grid("Level 1", [['2" CW', 10, "LF"], ['3" SAN', 20, "LF"], ['4" SAN', 30, "LF"],
                               ["WATER CLOSET", 3, "EA"]])
    level2 = _grid("Level 2", [['2" CW', 10, "LF"], ['3" SAN', 18, "LF"], ['4" SAN', 30, "LF"],
                               ["WATER CLOSET", 3, "EA"]])
    assert [m.included for m in detect_mappings([level1, level2])] == [True, True]


def test_an_item_listing_without_the_calculated_lines_is_a_repeat():
    """The app's own Items tab lists drawn items only: vertical pipe worked out from heights is
    in the takeoff tab's pipe totals but has no item row."""
    takeoff = _grid("Takeoff", [['2" CW', 14, "LF"], ['3" SAN', 26, "LF"], ['4" SAN', 30, "LF"],
                                ["WATER CLOSET", 3, "EA"], ["LAVATORY", 2, "EA"]])
    items = Grid("Items", [["Item ID", "Description", "Qty", "Unit"],
                           ["p1", '2" CW', 10, "LF"], ["p2", '3" SAN', 20, "LF"], ["p3", '4" SAN', 30, "LF"],
                           ["x1", "WATER CLOSET", 3, "EA"], ["x2", "LAVATORY", 2, "EA"]])
    mappings = detect_mappings([takeoff, items])
    assert [m.included for m in mappings] == [True, False]


def test_worksheets_with_nothing_to_compare_are_left_out():
    takeoff = _grid("Takeoff", [['2" CW', 10, "LF"]])
    sheets = _grid("Drawings", [["PLUMBING PLAN", 120, "LF"], ["MECHANICAL PLAN", 40, "LF"]])
    mappings = detect_mappings([takeoff, sheets])
    assert [m.included for m in mappings] == [True, False]
    assert "No line on this worksheet can be compared" in (mappings[1].note or "")
    # Alone, the worksheet is still read so its reasons can be seen.
    assert detect_mappings([_grid("Drawings", [["PLUMBING PLAN", 120, "LF"]])])[0].included


def test_a_length_needs_something_that_says_pipe():
    assert _one("PLUMBING PLAN", 120, "LF").reason_code == "not_recognized"
    assert _one("COPPER", 120, "LF").category == "pipe"
    assert _one("MAIN", 120, "LF").category == "pipe"


def test_fittings_named_with_a_system_that_sounds_like_a_fixture():
    tee = _one('6" x 4" Tee — Storm / Roof Drain', 5, "EA")
    assert (tee.category, tee.item_type, tee.system, tee.size_in) == ("fitting", "tee", "STORM", 6.0)
    assert _one("ROOF DRAIN RD-1", 7, "EA").item_type == "roof_drain"
