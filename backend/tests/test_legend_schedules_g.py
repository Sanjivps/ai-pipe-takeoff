"""Fixture connection schedules drawn the ways the client's sets draw them (Track G):
without rules, with tag and description in one 'FIXTURE' column, with a header word OCR
read with a letter missing ('FXTURE'), and beside a paragraph tag list. Built with the
synthetic generator's options; the committed variants are not involved."""
from __future__ import annotations

from dataclasses import replace

import pytest

from app.pipeline import legend as L
from app.pipeline import pdf_engine
from app.pipeline import pdf_extract as pe
from app.pipeline.types import PageData, TextSpan
from tests.fixtures.synth.build import Variant, render_variant
from tests.fixtures.synth.sheet_p20 import PARAGRAPH_TAGS, SCHEDULE
from tests.fixtures.synth.styles import RenderOptions


def _p20(**opts) -> PageData:
    pdf, _truth = render_variant(Variant("p20", "P2.0", ("P2.0",), RenderOptions(**opts)))
    with pe.PDF_LOCK, pdf_engine.PdfFile(pdf) as doc:
        page = doc.load_page(0)
        try:
            return pe.extract_page(page, 0)
        finally:
            page.close()


WANT = {tag: conn for tag, _t, _d, conn in SCHEDULE}


@pytest.mark.parametrize("opts", [
    {},
    {"schedule_style": "rulefree"},
    {"schedule_combined": True, "schedule_header_typo": True},
    {"schedule_style": "rulefree", "schedule_combined": True, "schedule_header_typo": True},
    {"schedule_style": "rulefree", "schedule_combined": True, "schedule_header_typo": True, "schedule_paragraph": True},
    # two halves side by side 60 pt apart; a tag column headed "ID" (variants beyond the ones tuned on)
    {"schedule_style": "rulefree", "schedule_split": True},
    {"schedule_split": True, "schedule_tag_header": "ID"},
    {"schedule_style": "rulefree", "schedule_tag_header": "ID"},
    {"schedule_style": "rulefree", "schedule_split": True, "schedule_tag_header": "ID", "schedule_header_typo": True},
    {"schedule_style": "rulefree", "schedule_split": True, "schedule_tag_header": "MARK", "schedule_paragraph": True},
    {"schedule_style": "rulefree", "schedule_split": True, "schedule_combined": True, "schedule_header_typo": True},
], ids=["ruled", "rulefree", "combined-typo", "rulefree-combined-typo", "all", "rulefree-split", "split-id",
        "rulefree-id", "rulefree-split-id-typo", "rulefree-split-mark-paragraph", "rulefree-split-combined-typo"])
def test_connection_schedule_is_read(opts):
    recs = L.parse_schedule_page(_p20(**opts))
    got = {t: r.connections for t, r in recs.items() if t in WANT}
    assert got == WANT
    assert all(recs[t].sizes_minimum for t, c in WANT.items() if c)  # 'PIPE SIZES SHOWN ARE MINIMUM ...'
    extra = set(recs) - set(WANT) - {"WH-1"}  # the water heater schedule's mark
    if opts.get("schedule_paragraph"):
        assert extra == {t for t, _f, _d in PARAGRAPH_TAGS} - set(WANT)  # nothing lost, nothing invented
    else:
        assert not extra


def test_header_words_tolerate_one_lost_letter():
    assert L._fix_header_words("FXTURE") == "FIXTURE"
    assert L._fix_header_words("DESCRIPTON") == "DESCRIPTION"
    assert L._fix_header_words("COLD WATER") == "COLD WATER"
    # short words and words already right are never changed; ambiguity keeps the word
    assert L._fix_header_words("VNT") == "VNT"
    assert L._fix_header_words("HEATER") == "HEATER"


def _texts(page: PageData, items) -> PageData:
    texts = [TextSpan(i, t, (x, y, x + 2.2 * len(t) * h / 3.5, y + h * 1.2), h, 0.0)
             for i, (t, x, y, h) in enumerate(items)]
    return replace(page, texts=texts, paths=[], segments=[])


def test_system_names_in_a_row_without_tags_are_no_table():
    """A line of system names (a legend, a note) with nothing tag-like under it is not a schedule."""
    base = PageData(0, 1224, 792, 0, True, False, "", 150, "")
    page = _texts(base, [("COLD WATER", 100, 100, 3.5), ("HOT WATER", 150, 100, 3.5), ("WASTE", 200, 100, 3.5),
                         ("CONNECT ALL FIXTURES PER CODE.", 100, 110, 3.5),
                         ("ROUTE PIPING ABOVE CEILING.", 100, 117, 3.5)])
    assert not any(r.connections for r in L.parse_schedule_page(page).values())


def test_rule_free_header_walk_stops_at_a_paragraph():
    """The header walk stops at a gap well beyond the header's own column gaps."""
    base = PageData(0, 1224, 792, 0, True, False, "", 150, "")
    page = _texts(base, [("FOR WATER AND WASTE PIPES.", 100, 100, 3.5), ("FIXTURE", 230, 100, 3.5),
                         ("COLD WATER", 270, 100, 3.5), ("HOT WATER", 300, 100, 3.5), ("WASTE", 330, 100, 3.5),
                         ("VENT", 355, 100, 3.5),
                         ("WC - WATER CLOSET", 230, 108, 3.5), ('1"', 278, 108, 3.5), ('3"', 335, 108, 3.5),
                         ('2"', 357, 108, 3.5),
                         ("LV - LAVATORY", 230, 115, 3.5), ('1/2"', 277, 115, 3.5), ('1/2"', 307, 115, 3.5),
                         ('2"', 335, 115, 3.5), ('2"', 357, 115, 3.5),
                         ("NOTE:", 230, 125, 3.5), ("ITEM", 230, 140, 3.5)])
    recs = L.parse_schedule_page(page)
    assert {t: r.connections for t, r in recs.items()} == {
        "WC": {"CW": 1.0, "SAN": 3.0, "VENT": 2.0}, "LV": {"CW": 0.5, "HW": 0.5, "SAN": 2.0, "VENT": 2.0}}


@pytest.mark.parametrize("note, minimum", [
    ("PIPE SIZES SHOWN ARE MINIMUM BRANCH SIZES TO EACH FIXTURE.", True),
    ("CONNECTION SIZES INDICATED ARE MINIMUMS.", True),
    ("MIN. BRANCH SIZE", True),
    ("VERIFY SIZES OF EXISTING PIPING, MIN. 18 INCH COVER.", False),  # a minimum of something else
    ("SIZE PER CODE. SLOPE AT MINIMUM 1/4 INCH PER FOOT.", False),  # another sentence
])
def test_minimum_note_is_about_the_sizes(note, minimum):
    assert bool(L._MINIMUM_RE.search(note)) is minimum


def test_wide_first_column_under_a_centred_header():
    """Rule-free table whose 'FIXTURE' header is centred over a wide left-aligned column: the
    short cells ('HB - HOSE BIBB'), which end left of the header, are still rows."""
    base = PageData(0, 1224, 792, 0, True, False, "", 150, "")
    page = _texts(base, [("FIXTURE", 120, 100, 3.5), ("CW", 200, 100, 3.5), ("HW", 230, 100, 3.5),
                         ("W", 260, 100, 3.5), ("V", 290, 100, 3.5),
                         ("WC - WATER CLOSET - FLOOR MOUNTED FLUSH VALVE", 50, 110, 3.5),
                         ('1"', 200, 110, 3.5), ('3"', 260, 110, 3.5), ('2"', 290, 110, 3.5),
                         ("UR - URINAL - WALL HUNG FLUSH VALVE", 50, 120, 3.5), ('3/4"', 200, 120, 3.5),
                         ('2"', 260, 120, 3.5),
                         ("HB - HOSE BIBB", 50, 130, 3.5), ('3/4"', 200, 130, 3.5)])
    recs = L.parse_schedule_page(page)
    assert {t: r.connections for t, r in recs.items()} == {
        "WC": {"CW": 1.0, "SAN": 3.0, "VENT": 2.0}, "UR": {"CW": 0.75, "SAN": 2.0}, "HB": {"CW": 0.75}}


def test_two_rule_free_schedules_side_by_side_keep_their_own_columns():
    """Two schedules 40 pt apart (closer than the header walk's reach): each header stops at the
    other's tag column, so neither takes the other's columns or rows."""
    base = PageData(0, 1224, 792, 0, True, False, "", 150, "")
    page = _texts(base, [("TAG", 100, 100, 3.5), ("DESCRIPTION", 130, 100, 3.5), ("CW", 200, 100, 3.5),
                         ("W", 225, 100, 3.5),
                         ("TAG", 265, 100, 3.5), ("DESCRIPTION", 295, 100, 3.5), ("HW", 365, 100, 3.5),
                         ("V", 390, 100, 3.5),
                         ("WC", 100, 110, 3.5), ("WATER CLOSET", 130, 110, 3.5), ('1"', 200, 110, 3.5),
                         ('3"', 225, 110, 3.5),
                         ("LV", 265, 110, 3.5), ("LAVATORY", 295, 110, 3.5), ('1/2"', 365, 110, 3.5),
                         ('2"', 390, 110, 3.5)])
    recs = L.parse_schedule_page(page)
    assert {t: r.connections for t, r in recs.items()} == {"WC": {"CW": 1.0, "SAN": 3.0}, "LV": {"HW": 0.5, "VENT": 2.0}}


def test_id_heads_the_tag_column_only_on_the_left():
    """'ID' is the tag column when it is the table's first column; after the tag column it is
    the indirect-drain connection; on its own beside a pipe label it is no table at all."""
    base = PageData(0, 1224, 792, 0, True, False, "", 150, "")
    first = _texts(base, [("ID", 100, 100, 3.5), ("DESCRIPTION", 130, 100, 3.5), ("CW", 220, 100, 3.5),
                          ("W", 245, 100, 3.5),
                          ("P-1", 100, 110, 3.5), ("WATER CLOSET", 130, 110, 3.5), ('1"', 220, 110, 3.5),
                          ('4"', 245, 110, 3.5)])
    assert {t: r.connections for t, r in L.parse_schedule_page(first).items()} == {"P-1": {"CW": 1.0, "SAN": 4.0}}
    last = _texts(base, [("TAG", 100, 100, 3.5), ("DESCRIPTION", 130, 100, 3.5), ("CW", 220, 100, 3.5),
                         ("ID", 245, 100, 3.5),
                         ("IM", 100, 110, 3.5), ("ICE MAKER", 130, 110, 3.5), ('1/2"', 220, 110, 3.5),
                         ('1"', 245, 110, 3.5)])
    assert {t: r.connections for t, r in L.parse_schedule_page(last).items()} == {"IM": {"CW": 0.5, "ID": 1.0}}
    # a leftmost "ID" over sizes is the indirect drain of a table whose tags have no header
    sizes = _texts(base, [("ID", 140, 100, 3.5), ("CW", 170, 100, 3.5),
                          ("IM", 100, 110, 3.5), ('1"', 140, 110, 3.5), ('1/2"', 170, 110, 3.5),
                          ("DF", 100, 120, 3.5), ('1"', 140, 120, 3.5), ('1/2"', 170, 120, 3.5)])
    assert {t: r.connections for t, r in L.parse_schedule_page(sizes).items()} == {
        "IM": {"ID": 1.0, "CW": 0.5}, "DF": {"ID": 1.0, "CW": 0.5}}
