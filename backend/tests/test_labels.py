"""Tests for app.pipeline.labels: the pipe-label grammar and the on-sheet label finder."""
from __future__ import annotations

import json
import math
import random
import time
from pathlib import Path

import pytest

from app.pipeline.labels import (
    build_text_runs,
    find_pipe_labels,
    normalize_label_text,
    parse_load_extras,
    parse_pipe_label,
    parse_size,
    snap_to_nominal,
)
from app.pipeline.types import Legend, PipeLabel, TextSpan
from tests.labels_helpers import SpanFactory, make_page, make_span, text_len
from tests.timing import budget

# ============================================================================ grammar

# (text, size_in, system, existing, extra subset)
POSITIVE = [
    # --- exact strings from the client's set (docs/ARCHITECTURE.md "Drawing conventions")
    ('2"V', 2.0, "VENT", False, {}),
    ('3"W', 3.0, "SAN", False, {}),
    ('4"S', 4.0, "SAN", False, {}),
    ('(E)4"S', 4.0, "SAN", True, {}),
    ('1 1/4"CD', 1.25, "CD", False, {}),
    ('(E)1"G', 1.0, "GAS", True, {}),
    ('1/2"CW', 0.5, "CW", False, {}),
    ('3/4"HW', 0.75, "HW", False, {}),
    ('1/2"HWR', 0.5, "HWR", False, {}),
    ('1/2"T', 0.5, "CW", False, {}),
    ('3/4"CW/HW', 0.75, "CW", False, {"alt_systems": ["CW", "HW"]}),
    ('2" V', 2.0, "VENT", False, {}),
    ('4" SAN', 4.0, "SAN", False, {}),
    ('1-1/2"', 1.5, None, False, {}),
    ('1½"', 1.5, None, False, {}),
    ('(E)1"G (84.5 CFH)', 1.0, "GAS", True, {"cfh": 84.5}),
    ('(E)3/4"CD (7.5 TON)', 0.75, "CD", True, {"tons": 7.5}),
    ('1 1/2"CW', 1.5, "CW", False, {}),
    # --- size notations
    ('4"', 4.0, None, False, {}),
    ('4 "', 4.0, None, False, {}),
    ("4in", 4.0, None, False, {}),
    ("4 IN", 4.0, None, False, {}),
    ("4 INCH", 4.0, None, False, {}),
    ('1-1/4"', 1.25, None, False, {}),
    ('1 - 1/4"', 1.25, None, False, {}),
    ('1/2"', 0.5, None, False, {}),
    ('½"', 0.5, None, False, {}),
    ('1 ½"', 1.5, None, False, {}),
    ('3⁄4"', 0.75, None, False, {}),
    ('2"Ø', 2.0, None, False, {}),
    ('Ø2"', 2.0, None, False, {}),
    ("Ø2", 2.0, None, False, {}),
    ('2"φ', 2.0, None, False, {}),
    ('2"⌀', 2.0, None, False, {}),
    ('2" DIA', 2.0, None, False, {}),
    ('2"DIA.', 2.0, None, False, {}),
    ("2”V", 2.0, "VENT", False, {}),
    ("2″ V", 2.0, "VENT", False, {}),
    ("2''V", 2.0, "VENT", False, {}),
    ('2.5"CW', 2.5, "CW", False, {}),
    ('0.75"CW', 0.75, "CW", False, {}),
    ('10"S', 10.0, "SAN", False, {}),
    ('3/8"CW', 0.375, "CW", False, {}),
    ('２"V', 2.0, "VENT", False, {}),  # full-width digit
    # --- existing / new / demolition prefixes
    ('(E) 4"S', 4.0, "SAN", True, {}),
    ('E-4"S', 4.0, "SAN", True, {}),
    ('EX.4"S', 4.0, "SAN", True, {}),
    ('EX. 4"S', 4.0, "SAN", True, {}),
    ('EXIST 4"S', 4.0, "SAN", True, {}),
    ('EXIST. 4"S', 4.0, "SAN", True, {}),
    ('EXISTING 4" SAN', 4.0, "SAN", True, {}),
    ('(EXIST) 4"S', 4.0, "SAN", True, {}),
    ('(EX)2"V', 2.0, "VENT", True, {}),
    ('(N) 2"V', 2.0, "VENT", False, {}),
    ('(N)2"V', 2.0, "VENT", False, {}),
    ('NEW 2"V', 2.0, "VENT", False, {}),
    ('(D) 2"V', 2.0, "VENT", True, {"demolish": True}),
    # --- system tokens
    ('2"CW', 2.0, "CW", False, {}),
    ('2"G', 2.0, "GAS", False, {}),
    ('2"CD', 2.0, "CD", False, {}),
    ('4"SAN', 4.0, "SAN", False, {}),
    ('2"VENT', 2.0, "VENT", False, {}),
    ('1" GAS', 1.0, "GAS", False, {}),
    ('4"ST', 4.0, "STORM", False, {}),
    ('4"SD', 4.0, "STORM", False, {}),
    ('4"RD', 4.0, "STORM", False, {}),
    ('2"IW', 2.0, "ID", False, {}),
    ('1"ID', 1.0, "ID", False, {}),  # indirect drain (its own system)
    ('3/4"LPS', 0.75, "STEAM", False, {}),
    ('1/2"LPC', 0.5, "STEAMC", False, {}),
    ('1/2"NPW', 0.5, "NPW", False, {}),
    ('1/2"T', 0.5, "CW", False, {}),  # trap primer stays with cold water (client question)
    ('3"GW', 3.0, "SAN", False, {}),
    ('1"NG', 1.0, "GAS", False, {}),
    ('2"CHWS', 2.0, "CHW", False, {}),
    ('2"HHWR', 2.0, "HHW", False, {}),
    ('3/4"RL', 0.75, "RL", False, {}),
    ('3/4"CWS', 0.75, "CNDW", False, {}),  # exact-token only: CWS is condenser water, not CW
    ('1/2"HW/HWR', 0.5, "HW", False, {"alt_systems": ["HW", "HWR"]}),
    ('1/2" COLD WATER', 0.5, "CW", False, {}),
    ('3" GREASE WASTE', 3.0, "SAN", False, {}),
    ('4" ROOF DRAIN', 4.0, "STORM", False, {}),
    ('2"v', 2.0, "VENT", False, {}),
    ('CW 3/4"', 0.75, "CW", False, {}),
    ('V 2"', 2.0, "VENT", False, {}),
    # --- trailing extras
    ('2"V UP', 2.0, "VENT", False, {"direction": "up"}),
    ('2"V DN', 2.0, "VENT", False, {"direction": "down"}),
    ('2"V DOWN', 2.0, "VENT", False, {"direction": "down"}),
    ('4"V VTR', 4.0, "VENT", False, {"vtr": True}),
    ('4" VTR', 4.0, "VENT", False, {"vtr": True}),
    ('2"V UP TO ROOF', 2.0, "VENT", False, {"direction": "up"}),
    ('2"V TO ROOF', 2.0, "VENT", False, {}),
    ('4"S BELOW', 4.0, "SAN", False, {}),
    ('4"S BELOW FLOOR', 4.0, "SAN", False, {}),
    ('3/4"CW ABOVE CLG', 0.75, "CW", False, {}),
    ('2"CW @ 12\'-0" AFF', 2.0, "CW", False, {}),
    ('4"S @ 1/4"/FT', 4.0, "SAN", False, {}),
    ('4"S @ 1/8" PER FT', 4.0, "SAN", False, {}),
    ('4"S 1% SLOPE', 4.0, "SAN", False, {}),
    ('4"S (TYP)', 4.0, "SAN", False, {}),
    ('4"S TYP.', 4.0, "SAN", False, {}),
    ('2"V,', 2.0, "VENT", False, {}),
    ('(E)1" G (84.5 CFH)', 1.0, "GAS", True, {"cfh": 84.5}),
    ('(E)1"G (1,200 CFH)', 1.0, "GAS", True, {"cfh": 1200.0}),
    ('1"G 84.5CFH', 1.0, "GAS", False, {"cfh": 84.5}),
    ('3/4"CD (7.5 TONS)', 0.75, "CD", False, {"tons": 7.5}),
    ('2"CW (12 GPM)', 2.0, "CW", False, {"gpm": 12.0}),
    ('4" CI', 4.0, None, False, {"material": "CI"}),
    ('2" SAN PVC', 2.0, "SAN", False, {"material": "PVC"}),
    ('2" PVC SAN', 2.0, "SAN", False, {"material": "PVC"}),
    ('1" CW TYPE L', 1.0, "CW", False, {"material": "L"}),
    ('4"S PIPE', 4.0, "SAN", False, {}),
]

NEGATIVE = [
    "2V",  # a whole number glued to a system without its inch mark: restored only by OCR evidence
    "4S",
    # dimensions
    "12'-0\"",
    "12’-0”",
    "3'-6 1/2\"",
    "24'",
    "6'-0\" O.C.",
    # scales
    "1/4\" = 1'-0\"",
    "1/8\"=1'-0\"",
    "SCALE: 1/4\" = 1'-0\"",
    "3/16\" = 1'-0\"",
    # elevations / heights
    "+12'-6\" AFF",
    "(12'-6\" AFF)",
    "18\" AFF",
    "@ 10'-0\"",
    "INV EL 98.5'",
    # notes / spec text
    "PROVIDE 4\" CO AT BASE OF STACK",
    "CONNECT NEW 4\" SAN TO EXISTING SEWER MAIN",
    "SEE SPEC SECTION 22 11 16",
    "ALL PIPING SHALL BE 2\" MIN",
    # architectural / structural sizes
    '4" CONC SLAB',
    '6" CURB',
    '4" THK',
    '36" CLR',
    '2" MIN',
    # duct sizes
    "24x12",
    '12"x10"',
    '12" x 10"',
    '12"Ø SA',
    '12"Ø SUPPLY AIR',
    '10"Ø FLEX DUCT',
    '8"Ø EXHAUST',
    '10"Ø (450 CFM)',
    '4"x2" RED',
    # sheet references / tags / bare system tokens
    "3/P2.0",
    "P2.0",
    "CW",
    "V",
    "(E)",
    "HWR",
    "WC-1",
    "P-1",
    "1",
    "2",
    "10/12/24",
    # loads alone are not labels
    "(84.5 CFH)",
    "100 CFH",
    # non-nominal / unknown
    '1/8"CW',
    '7"S',
    '5/8"RL',
    '2"CWX',
    '2"SCW',
    '2" WC',
    '4" FLOOR DRAIN',
    '4" FCO',
    '2"V V',
    # two labels in one string (find_pipe_labels splits these)
    '2"V 3"S',
    '3/4"CW 1/2"HW',
    # junk
    "",
    "   ",
    '"',
    "Ø",
    "4" * 80,
    '2"V' + " X" * 40,
]


@pytest.mark.parametrize("text,size,system,existing,extra", POSITIVE, ids=[p[0] for p in POSITIVE])
def test_parse_positive(text, size, system, existing, extra):
    lab = parse_pipe_label(text)
    assert lab is not None, text
    assert lab.size_in == pytest.approx(size)
    assert lab.system == system
    assert lab.existing is existing
    for k, v in extra.items():
        assert lab.extra.get(k) == v, (k, lab.extra)
    assert lab.text_ids == [] and lab.bbox == (0.0, 0.0, 0.0, 0.0) and lab.angle == 0.0
    assert lab.raw == " ".join(text.split())


@pytest.mark.parametrize("text", NEGATIVE)
def test_parse_negative(text):
    assert parse_pipe_label(text) is None


def test_case_counts():
    assert len(POSITIVE) + len(NEGATIVE) >= 80


def test_size_label_matches_systems_format():
    assert parse_pipe_label('1 1/4"CD').size_label == '1-1/4"'
    assert parse_pipe_label('3/4"CW').size_label == '3/4"'
    assert parse_pipe_label('4"S').size_label == '4"'


def test_alias_overrides_take_precedence():
    assert parse_pipe_label('2"D').system == "CD"  # default
    assert parse_pipe_label('2"D', {"D": "SAN"}).system == "SAN"
    assert parse_pipe_label('3/4"CWS', {"CWS": "CHW"}).system == "CHW"
    assert parse_pipe_label('2"SCW', {"SCW": "CW"}).system == "CW"
    assert parse_pipe_label('2"scw', {"scw": "CW"}).system == "CW"  # alias keys are case-insensitive
    # an alias pointing at an unknown system code is ignored (falls back to defaults)
    assert parse_pipe_label('2"V', {"V": "NOT_A_SYSTEM"}).system == "VENT"
    # never prefix-matched: 'CWS' alias must not make 'CW' resolve differently
    assert parse_pipe_label('2"CW', {"CWS": "CHW"}).system == "CW"


@pytest.mark.parametrize("text, size, system", [
    ('3/4"0 HW', 0.75, "HW"), ('1/2"0 HWR', 0.5, "HWR"), ('2"O CW', 2.0, "CW"), ('1" 0 HW', 1.0, "HW"),
])
def test_diameter_sign_read_as_zero_after_the_inch_mark(text, size, system):
    """SHX writes the diameter sign (%%c) as a slashed circle; OCR reads it as 0 or O."""
    lab = parse_pipe_label(text)
    assert lab is not None and lab.size_in == size and lab.system == system


@pytest.mark.parametrize("text", ['4"0 SCALE', '3/4"0', '3/4"0 NOTE 2'])
def test_zero_after_the_inch_mark_needs_a_system_after_it(text):
    assert parse_pipe_label(text) is None
    assert parse_pipe_label('4" OD').size_in == 4.0  # 'OD' is a word, not a lone O


def test_extras_are_not_shared_between_calls():
    a = parse_pipe_label('(E)1"G (84.5 CFH)')
    b = parse_pipe_label('(E)1"G')
    assert a.extra == {"cfh": 84.5} and b.extra == {}


def test_normalize_label_text():
    assert normalize_label_text("1½”cw") == '1 1/2"CW'
    assert normalize_label_text("3⁄4″  hw") == '3/4" HW'
    assert normalize_label_text("12’-0”") == "12'-0\""
    assert normalize_label_text("ø2") == "Ø2"
    assert normalize_label_text("CW ½\"") == 'CW 1/2"'
    assert normalize_label_text("") == ""


@pytest.mark.parametrize(
    "text,require_unit,expected",
    [
        ('1/2"', True, 0.5),
        ("1/2", False, 0.5),
        ("1/2", True, None),
        ('1-1/4"', True, 1.25),
        ("2", False, 2.0),
        ("–", False, None),
        ("N/A", False, None),
        ('5/8"', True, None),
        ('3/4" CW', True, None),
        ("", False, None),
    ],
)
def test_parse_size(text, require_unit, expected):
    assert parse_size(text, require_unit=require_unit) == expected


def test_snap_to_nominal():
    assert snap_to_nominal(1.25) == 1.25
    assert snap_to_nominal(1.26) == 1.25
    assert snap_to_nominal(1.4) is None
    assert snap_to_nominal(0) is None
    assert snap_to_nominal(float("nan")) is None


def test_parse_load_extras():
    assert parse_load_extras("(84.5 CFH)") == {"cfh": 84.5}
    assert parse_load_extras("(7.5 TON)") == {"tons": 7.5}
    assert parse_load_extras("nothing") == {}


def test_parse_never_raises_on_weird_input():
    for t in [None, 42, "\x00\x01", "((((", '""""', "Ø" * 100, "1/0\"", "0\"", '1 0/0"', "9" * 1000]:
        assert parse_pipe_label(t) is None  # type: ignore[arg-type]


# ===================================================================== span merging


def _one(labels: list[PipeLabel]) -> PipeLabel:
    assert len(labels) == 1, [lb.raw for lb in labels]
    return labels[0]


def test_merges_size_and_system_spans():
    f = SpanFactory()
    a, b = f.line(['2"', "V"], 100, 100, gaps_em=0.3)
    lab = _one(find_pipe_labels(f.page()))
    assert (lab.size_in, lab.system) == (2.0, "VENT")
    assert lab.text_ids == [a.id, b.id]
    assert lab.bbox[0] == pytest.approx(a.bbox[0]) and lab.bbox[2] == pytest.approx(b.bbox[2])
    assert lab.angle == 0.0


def test_merges_touching_spans_without_space():
    f = SpanFactory()
    f.line(['1/2"', "CW"], 100, 100, gaps_em=0.0)
    lab = _one(find_pipe_labels(f.page()))
    assert (lab.size_in, lab.system, lab.raw) == (0.5, "CW", '1/2"CW')


def test_merges_existing_prefix_span():
    f = SpanFactory()
    f.line(["(E)", '4"S'], 50, 60, gaps_em=0.2)
    lab = _one(find_pipe_labels(f.page()))
    assert lab.existing and lab.system == "SAN" and lab.size_in == 4.0 and len(lab.text_ids) == 2


def test_merges_split_mixed_fraction():
    f = SpanFactory()
    f.line(["1", '1/4"CD'], 300, 200, gaps_em=0.3)
    lab = _one(find_pipe_labels(f.page()))
    assert (lab.size_in, lab.system) == (1.25, "CD")


def test_splits_one_span_holding_several_labels():
    f = SpanFactory()
    sp = f.add('3/4"CW 1/2"HW', 100, 100)
    labels = sorted(find_pipe_labels(f.page()), key=lambda lb: lb.bbox[0])
    assert [(lb.size_in, lb.system) for lb in labels] == [(0.75, "CW"), (0.5, "HW")]
    left, right = labels
    assert left.text_ids == right.text_ids == [sp.id]
    assert left.bbox[0] == pytest.approx(sp.bbox[0]) and right.bbox[2] == pytest.approx(sp.bbox[2])
    assert left.bbox[2] <= right.bbox[0] + 0.5  # each label covers only its part of the span
    assert left.bbox[1] == pytest.approx(sp.bbox[1]) and left.bbox[3] == pytest.approx(sp.bbox[3])


def test_splits_three_labels_in_word_spans():
    f = SpanFactory()
    f.line(['1/2"CW', '1/2"HW', '1/2"HWR'], 100, 100, gaps_em=0.5)
    labels = find_pipe_labels(f.page())
    assert sorted(lb.system for lb in labels) == ["CW", "HW", "HWR"]


@pytest.mark.parametrize("angle", [90.0, -90.0, 180.0, 45.0, 30.0])
def test_rotated_labels_merge(angle):
    f = SpanFactory()
    a, b = f.line(['1/2"', "CW"], 400, 400, angle=angle, gaps_em=0.3)
    lab = _one(find_pipe_labels(f.page()))
    assert (lab.size_in, lab.system) == (0.5, "CW")
    assert lab.text_ids == [a.id, b.id]
    assert lab.angle == pytest.approx(angle)


def test_vertical_neighbours_do_not_merge():
    f = SpanFactory()
    f.add('2"', 100, 100)
    f.add("V", 100, 108)  # next line down, not the same baseline
    labels = find_pipe_labels(f.page())
    assert [(lb.size_in, lb.system) for lb in labels] == [(2.0, None)]


def test_far_apart_spans_do_not_merge():
    f = SpanFactory()
    f.line(['2"', "V"], 100, 100, gaps_em=3.0)
    labels = find_pipe_labels(f.page())
    assert [(lb.size_in, lb.system) for lb in labels] == [(2.0, None)]


def test_two_labels_on_one_baseline():
    f = SpanFactory()
    f.add('2"V', 100, 100)
    f.add('4"S', 200, 100)
    assert sorted(lb.system for lb in find_pipe_labels(f.page())) == ["SAN", "VENT"]


def test_gas_load_on_next_line_is_attached():
    f = SpanFactory()
    lab_spans = f.line(["(E)", '1"G'], 100, 100, gaps_em=0.0)
    load = f.add("(84.5 CFH)", 100, 108)
    lab = _one(find_pipe_labels(f.page()))
    assert lab.system == "GAS" and lab.existing and lab.extra["cfh"] == 84.5
    assert lab.text_ids == [s.id for s in lab_spans] + [load.id]
    assert lab.bbox[3] == pytest.approx(load.bbox[3])


def test_tonnage_on_same_line_with_gap_is_attached():
    f = SpanFactory()
    f.add('(E)3/4"CD', 100, 100)
    f.add("(7.5 TON)", 100 + text_len('(E)3/4"CD', 6) + 6.0 * 1.5, 100)
    lab = _one(find_pipe_labels(f.page()))
    assert lab.system == "CD" and lab.extra["tons"] == 7.5


def test_load_is_attached_only_once():
    f = SpanFactory()
    f.add('1"G', 100, 100)
    f.add('1"G', 160, 100)
    f.add("(84.5 CFH)", 100, 108)
    labels = sorted(find_pipe_labels(f.page()), key=lambda lb: lb.bbox[0])
    assert [lb.extra.get("cfh") for lb in labels] == [84.5, None]


def test_load_inside_same_span_parsed_directly():
    f = SpanFactory()
    f.add('(E)1"G (84.5 CFH)', 100, 100)
    lab = _one(find_pipe_labels(f.page()))
    assert lab.extra == {"cfh": 84.5}


@pytest.mark.parametrize(
    "pieces",
    [
        ['4"', "CONC", "SLAB"],
        ['6"', "CURB"],
        ["3'-6", '1/2"'],
        ['1/4"', "=", "1'-0\""],
        ["PROVIDE", '4"', "SAN", "TO", "EXISTING", "MAIN"],
        ['12"Ø', "SA"],
        ["MIN", '2"'],
    ],
)
def test_rejects_inch_shaped_phrases(pieces):
    f = SpanFactory()
    f.line(pieces, 100, 100, gaps_em=0.3)
    assert find_pipe_labels(f.page()) == []


@pytest.mark.parametrize(
    "note",
    [
        'CONNECT NEW 4"S TO (E)4"S SEWER LINE',
        'ROUTE 2" V UP THRU ROOF PER DETAIL',
        'CONNECT NEW 1 1/4" CW TO EXISTING 1 1/4" CW MAIN ABOVE CEILING.',
        '3/4" CONDENSATE FROM RTU-1 ABOVE. ROUTE DOWN IN WALL AND TERMINATE AT JANITOR SINK WITH AIR GAP.',
        'CONNECT NEW 4" SANITARY TO EXISTING 4" BUILDING SEWER. FIELD VERIFY EXACT LOCATION, SIZE AND INVERT.',
        '3" VENT UP THROUGH ROOF (VTR). TERMINATE 12" ABOVE ROOF.',
        'EXTEND 2"V UP TO 6" ABOVE FLOOD RIM.',
    ],
)
def test_rejects_note_sentences(note):
    f = SpanFactory()
    f.add(note, 100, 100)
    assert find_pipe_labels(f.page()) == []


def test_short_leader_phrases_keep_their_label():
    f = SpanFactory()
    f.add('CONNECT TO (E)4"S', 100, 100)
    f.add('2"V UP TO ROOF', 100, 130)
    labels = sorted(find_pipe_labels(f.page()), key=lambda lb: lb.bbox[1])
    assert [(lb.size_in, lb.system, lb.existing) for lb in labels] == [(4.0, "SAN", True), (2.0, "VENT", False)]


def test_bare_size_kept_when_isolated():
    f = SpanFactory()
    sp = f.add('2"', 500, 300)
    lab = _one(find_pipe_labels(f.page()))
    assert (lab.size_in, lab.system, lab.text_ids) == (2.0, None, [sp.id])


def test_label_next_to_fixture_tag_survives():
    f = SpanFactory()
    f.line(['1/2"CW', "LV"], 100, 100, gaps_em=0.5)
    lab = _one(find_pipe_labels(f.page()))
    assert lab.system == "CW" and len(lab.text_ids) == 1


def test_character_level_spans_are_glued():
    f = SpanFactory()
    x = 100.0
    for ch in '1/2"CW':
        f.add(ch, x, 100)
        x += text_len(ch, 6)
    lab = _one(find_pipe_labels(f.page()))
    assert (lab.size_in, lab.system) == (0.5, "CW") and len(lab.text_ids) == 6


def test_duplicate_overdrawn_spans_count_once():
    f = SpanFactory()
    f.add('2"V', 100, 100)
    f.add('2"V', 100.1, 100.1)
    lab = _one(find_pipe_labels(f.page()))
    assert len(lab.text_ids) == 1


def test_schedule_cells_are_not_labels_but_plan_sizes_are():
    f = SpanFactory()
    for r, row in enumerate([['1/2"', '–', '2"', '2"'], ['3/4"', '3/4"', '3"', '2"'], ['1/2"', '1/2"', '2"', '2"']]):
        for c, cell in enumerate(row):
            f.add(cell, 600 + 60 * c, 500 + 12 * r)
    keep = f.add('2"', 100, 100)
    lab = _one(find_pipe_labels(f.page()))
    assert lab.text_ids == [keep.id]


def test_legend_aliases_are_used():
    f = SpanFactory()
    f.add('3/4"SCW', 100, 100)
    page = f.page()
    assert find_pipe_labels(page) == []
    lab = _one(find_pipe_labels(page, Legend(system_aliases={"SCW": "CW"})))
    assert lab.system == "CW"


def test_empty_and_raster_pages():
    assert find_pipe_labels(make_page([])) == []
    page = make_page([])
    page.is_raster, page.has_vector = True, False
    assert find_pipe_labels(page) == []


def test_junk_spans_never_crash():
    spans = [
        TextSpan(id=0, text="", bbox=(0, 0, 0, 0), size=0, angle=0),
        TextSpan(id=1, text='2"V', bbox=(float("nan"), 0, 1, 1), size=6, angle=0),
        TextSpan(id=2, text='2"V', bbox=(10, 10, 10, 10), size=6, angle=0),
        TextSpan(id=3, text='4"S', bbox=(50, 50, 60, 57), size=0, angle=float("inf")),
        TextSpan(id=4, text="X" * 5000, bbox=(0, 0, 900, 8), size=6, angle=0),
        TextSpan(id=5, text='1/2"CW', bbox=(200, 200, 216, 207), size=-3, angle=720.0),
        TextSpan(id=6, text="   ", bbox=(5, 5, 9, 9), size=6, angle=0),
    ]
    labels = find_pipe_labels(make_page(spans))
    assert [lb.text_ids for lb in labels] == [[5]]
    assert labels[0].angle == 0.0  # 720 degrees normalized


def test_find_never_raises_on_broken_page():
    class Broken:
        index = 3

        @property
        def texts(self):
            raise RuntimeError("boom")

    assert find_pipe_labels(Broken()) == []  # type: ignore[arg-type]


def test_output_is_sorted_and_serializable():
    f = SpanFactory()
    f.add('4"S', 300, 300)
    f.add('2"V', 100, 100)
    labels = find_pipe_labels(f.page())
    assert [lb.system for lb in labels] == ["VENT", "SAN"]
    from dataclasses import asdict

    json.dumps([asdict(lb) for lb in labels])


def test_build_text_runs_frames():
    f = SpanFactory()
    f.line(["DOMESTIC", "COLD", "WATER"], 100, 100, gaps_em=0.3)
    f.line(["CW"], 40, 100)
    runs = build_text_runs(f.spans, max_gap_em=1.0)
    texts = sorted(r.text for r in runs)
    assert texts == ["CW", "DOMESTIC COLD WATER"]
    run = next(r for r in runs if r.text.startswith("DOM"))
    assert run.u1 - run.u0 == pytest.approx(run.bbox[2] - run.bbox[0], rel=0.05)


def test_performance_ten_thousand_spans():
    rng = random.Random(7)
    f = SpanFactory()
    vocab = ['2"V', '4"S', '1/2"CW', "(E)", '3"W', "12'-0\"", "MENS", "128", "SEE NOTE 4", '1 1/4"CD', "CW", '4" CONC SLAB']
    for _ in range(10_000):
        f.add(rng.choice(vocab), rng.uniform(0, 3000), rng.uniform(0, 2000), size=rng.choice([4.0, 6.0, 8.0]),
              angle=rng.choice([0.0, 0.0, 90.0]))
    t0 = time.perf_counter()
    labels = find_pipe_labels(f.page(3000, 2000))
    elapsed = time.perf_counter() - t0
    assert labels and elapsed < budget(5.0), elapsed


# ======================================================================= synthetic sets

GENERATED = Path(__file__).resolve().parent / "fixtures" / "generated"


def _synthetic_set(name: str, tmp_dir: Path) -> tuple[Path, dict]:
    """The committed generated fixture if present, else a fresh build from tests.fixtures.synth."""
    pdf, truth = GENERATED / f"{name}.pdf", GENERATED / f"{name}.truth.json"
    if not (pdf.exists() and truth.exists()):
        try:
            from tests.fixtures.synth import build_variant

            pdf = build_variant(name, tmp_dir)
            truth = pdf.with_name(f"{name}.truth.json")
        except Exception as exc:  # the generator is owned elsewhere; never fail on its account
            pytest.skip(f"synthetic set {name!r} unavailable: {exc}")
    return pdf, json.loads(truth.read_text())


def _overlaps(a, b, tol: float) -> bool:
    return not (a[2] + tol < b[0] or b[2] + tol < a[0] or a[3] + tol < b[1] or b[3] + tol < a[1])


@pytest.mark.parametrize("variant", ["set_basic", "plan_rotated", "plan_exploded", "plan_layers"])
def test_synthetic_set_label_precision_recall(variant, tmp_path):
    extract = pytest.importorskip("app.pipeline.pdf_extract")

    pdf, truth = _synthetic_set(variant, tmp_path)
    doc = extract.open_pdf(str(pdf))
    tp = fp = fn = 0
    for page_truth in truth.get("pages", []):
        expected = page_truth.get("labels") or []
        i = page_truth["index"]
        got = find_pipe_labels(extract.extract_page(doc[i], i))
        unmatched = list(got)
        for e in expected:
            hit = next((g for g in unmatched if _overlaps(g.bbox, e["bbox"], 2.0) and g.size_in == e["size_in"]
                        and g.system == e["system"] and g.existing == e["existing"]), None)
            if hit is None:
                fn += 1
            else:
                tp += 1
                unmatched.remove(hit)
        fp += len(unmatched)
    if tp + fn == 0:
        pytest.skip("no labels in the synthetic truth")
    precision, recall = tp / max(tp + fp, 1), tp / max(tp + fn, 1)
    assert precision >= 0.95 and recall >= 0.95, (precision, recall, tp, fp, fn)


def test_client_raster_set_yields_no_labels_and_no_crash():
    sample = Path(__file__).resolve().parents[2] / "samples" / "scan_set.pdf"
    if not sample.exists():
        pytest.skip("client sample not present")
    extract = pytest.importorskip("app.pipeline.pdf_extract")

    doc = extract.open_pdf(str(sample))
    for i in range(min(len(doc), 4)):
        page = extract.extract_page(doc[i], i)
        assert find_pipe_labels(page) == []
