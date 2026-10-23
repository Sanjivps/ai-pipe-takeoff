"""Tests for app.pipeline.sheet_meta (title block -> sheet number / title / discipline / type)."""
from __future__ import annotations

import math
import random
import time
from pathlib import Path

import pytest

from app.pipeline import sheet_meta as sm
from app.pipeline.sheet_meta import (
    analyze_sheet_meta,
    analyze_title_block,
    classify_title,
    discipline_from_title,
    match_sheet_number,
    sheet_layout,
    text_lines,
)
from app.pipeline.types import PageData, Segment, SheetMeta, TextSpan

from sheet_meta_helpers import (
    ARCH_D,
    HALF_11X17,
    PageBuilder,
    corner_box_sheet,
    extract_generated_page,
    generated_pages,
    has_text_layer,
    plan_linework,
)
from tests.timing import budget

SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "scan_set.pdf"


# =============================================================================
# Text lines
# =============================================================================

def test_text_lines_merges_split_spans_on_one_baseline():
    pb = PageBuilder()
    pb.text('2"', 100, 100, size=8)
    pb.text("V", 100 + 0.6 * 8 * 2 + 0.3, 100, size=8)  # glued: no space
    pb.text("PLUMBING", 300, 200, size=10)
    pb.text("PLAN", 300 + 0.6 * 10 * 8 + 3.0, 200, size=10)  # word gap
    lines = text_lines(pb.build())
    texts = sorted(L.text for L in lines)
    assert texts == ['2"V', "PLUMBING PLAN"]


def test_text_lines_keeps_table_columns_and_rows_apart():
    pb = PageBuilder()
    pb.text("WC-1", 100, 100, size=8)
    pb.text("WATER CLOSET", 200, 100, size=8)  # far: another column
    pb.text("LV-1", 100, 112, size=8)  # next row
    lines = text_lines(pb.build())
    assert sorted(L.text for L in lines) == ["LV-1", "WATER CLOSET", "WC-1"]


def test_text_lines_handles_rotated_text():
    pb = PageBuilder()
    # two spans reading bottom-to-top, the second above the first
    pb.texts.append(TextSpan(id=0, text="MONTEREY", bbox=(500, 300, 512, 357.6), size=12, angle=90.0))
    pb.texts.append(TextSpan(id=1, text="PARK", bbox=(500, 267.2, 512, 296.0), size=12, angle=90.0))
    lines = text_lines(pb.build())
    assert [L.text for L in lines] == ["MONTEREY PARK"]
    assert lines[0].angle == 90.0


def test_text_lines_skips_junk_spans():
    pb = PageBuilder()
    pb.texts.append(TextSpan(id=0, text="", bbox=(0, 0, 10, 10), size=8, angle=0))
    pb.texts.append(TextSpan(id=1, text="   ", bbox=(0, 0, 10, 10), size=8, angle=0))
    pb.texts.append(TextSpan(id=2, text="OK", bbox=(float("nan"), 0, 10, 10), size=8, angle=0))
    pb.texts.append(TextSpan(id=3, text="FINE", bbox=(20, 20, 44, 28), size=0.0, angle=float("nan")))
    lines = text_lines(pb.build())
    assert [L.text for L in lines] == ["FINE"]


# =============================================================================
# Vocabulary
# =============================================================================

@pytest.mark.parametrize("token,prefix", [
    ("P1.0A", "P"), ("P-101", "P"), ("P101", "P"), ("M2.01", "M"), ("MP1.0", "MP"), ("MEP2.0", "MEP"),
    ("P-1.1", "P"), ("FP-1", "FP"), ("A101", "A"), ("E2.1", "E"), ("G0.0", "G"), ("T24", "T"),
    ("p1.0b", "P"), ("M-201.", "M"), ("(P2.0)", "P"), ("PL-301", "PL"), ("C1.1", "C"), ("S-201", "S"),
    ("M-101A", "M"), ("P1.0-B", "P"),
])
def test_sheet_number_pattern_accepts(token, prefix):
    m = match_sheet_number(token)
    assert m is not None, token
    assert m.group("prefix") == prefix


@pytest.mark.parametrize("token", [
    "WC-1", "12'-0\"", "PLAN", '2"V', "LV", "1", "ABC123", "P", "P-", "1/4\"", "EF-1", "RTU-2", "P1.0.0.0",
    "PLUMBING", "AB-12", "",
])
def test_sheet_number_pattern_rejects(token):
    assert match_sheet_number(token) is None


@pytest.mark.parametrize("title,expected", [
    ("PLUMBING PLAN", "plan"),
    ("PLUMBING FLOOR PLAN", "plan"),
    ("MECHANICAL PLAN", "plan"),
    ("ROOF PLAN", "plan"),
    ("PLUMBING PLAN AND RISER DIAGRAMS", "plan"),
    ("MECHANICAL ENLARGED PLAN", "enlarged_plan"),
    ("ENLARGED PLUMBING PLANS", "enlarged_plan"),
    ("PARTIAL PLANS AND RISERS", "enlarged_plan"),
    ("PLUMBING RISER DIAGRAMS", "riser"),
    ("WASTE AND VENT ISOMETRICS", "riser"),
    ("PLUMBING RISERS AND DETAILS", "detail"),
    ("PLUMBING DETAILS", "detail"),
    ("SECTIONS", "detail"),
    ("PLUMBING SCHEDULES AND DETAILS", "schedule"),
    ("DETAILS AND SCHEDULES", "detail"),
    ("PLUMBING FIXTURE SCHEDULE", "schedule"),
    ("PLUMBING LEGEND AND ABBREVIATIONS", "legend"),
    ("MECHANICAL SYMBOLS", "legend"),
    ("PLUMBING SPECIFICATIONS", "specs"),
    ("MECHANICAL TITLE 24 COMPLIANCE", "specs"),
    ("TITLE-24 ENERGY COMPLIANCE", "specs"),
    ("PLUMBING GENERAL NOTES", "specs"),
    ("COVER SHEET", "cover"),
    ("TITLE SHEET", "cover"),
    ("SHEET INDEX", "cover"),
    ("ELECTRICAL ONE-LINE DIAGRAM", "detail"),
    ("TENANT IMPROVEMENTS", None),
    (None, None),
    ("", None),
])
def test_classify_title(title, expected):
    assert classify_title(title) == expected


@pytest.mark.parametrize("title,expected", [
    ("PLUMBING PLAN", "plumbing"),
    ("MECHANICAL ENLARGED PLAN", "mechanical"),
    ("HVAC PLAN", "mechanical"),
    ("MECHANICAL AND PLUMBING PLAN", "mep"),
    ("MEP COORDINATION PLAN", "mep"),
    ("FIRE PROTECTION PLAN", "fire"),
    ("LIGHTING PLAN", "electrical"),
    ("REFLECTED CEILING PLAN", "architectural"),
    ("FOUNDATION PLAN", "structural"),
    ("GRADING PLAN", "civil"),
    ("FLOOR PLAN", None),
    (None, None),
])
def test_discipline_from_title(title, expected):
    assert discipline_from_title(title) == expected


# =============================================================================
# Title-block layouts
# =============================================================================

def _right_strip(sheet_no, title_lines, size=ARCH_D, **kw) -> PageData:
    pb = PageBuilder(*size)
    da = pb.right_title_block(sheet_no, title_lines, **kw)
    plan_linework(pb, da[0] + 60, da[1] + 60, da[0] + 0.6 * (da[2] - da[0]), da[1] + 0.6 * (da[3] - da[1]))
    # Drawing-area noise that must not be mistaken for the sheet number / title.
    pb.text("P-1", da[0] + 200, da[1] + 200, size=7)
    pb.text("WC-1", da[0] + 260, da[1] + 220, size=7)
    pb.text("1", da[0] + 70, da[3] - 120, size=12)
    pb.text("PLUMBING PLAN NOTES:", da[0] + 100, da[3] - 90, size=9)
    pb.text("1. ALL WORK SHALL COMPLY WITH THE CALIFORNIA PLUMBING CODE.", da[0] + 100, da[3] - 78, size=7)
    return pb.build()


@pytest.mark.parametrize("number,title_lines,exp_title,discipline,sheet_type,analyze", [
    ("P1.0A", ["PLUMBING PLAN"], "PLUMBING PLAN", "plumbing", "plan", True),
    ("P1.0B", ["PLUMBING PLAN"], "PLUMBING PLAN", "plumbing", "plan", True),
    ("M1.0A", ["MECHANICAL PLAN"], "MECHANICAL PLAN", "mechanical", "plan", True),
    ("M2.0", ["MECHANICAL", "ENLARGED PLAN"], "MECHANICAL ENLARGED PLAN", "mechanical", "enlarged_plan", True),
    ("P2.0", ["PLUMBING SCHEDULES", "AND DETAILS"], "PLUMBING SCHEDULES AND DETAILS", "plumbing", "schedule", False),
    ("P3.0", ["PLUMBING", "PARTIAL PLANS", "AND RISERS"], "PLUMBING PARTIAL PLANS AND RISERS", "plumbing",
     "enlarged_plan", True),
    ("M5.1", ["MECHANICAL", "TITLE 24", "COMPLIANCE"], "MECHANICAL TITLE 24 COMPLIANCE", "mechanical", "specs", False),
    ("P0.1", ["PLUMBING LEGEND", "AND ABBREVIATIONS"], "PLUMBING LEGEND AND ABBREVIATIONS", "plumbing", "legend", False),
    ("MP-101", ["PLUMBING RISER", "DIAGRAMS"], "PLUMBING RISER DIAGRAMS", "plumbing", "riser", True),
    ("MEP2.0", ["MEP PLAN"], "MEP PLAN", "mep", "plan", True),
    ("FP-1", ["FIRE PROTECTION PLAN"], "FIRE PROTECTION PLAN", "fire", "plan", False),
    ("A101", ["FLOOR PLAN"], "FLOOR PLAN", "architectural", "plan", False),
    ("E2.1", ["LIGHTING PLAN"], "LIGHTING PLAN", "electrical", "plan", False),
    ("G0.0", ["TITLE SHEET"], "TITLE SHEET", "other", "cover", False),
    ("T24", ["MECHANICAL", "TITLE 24", "COMPLIANCE"], "MECHANICAL TITLE 24 COMPLIANCE", "mechanical", "specs", False),
    ("P-1.1", ["PLUMBING DETAILS"], "PLUMBING DETAILS", "plumbing", "detail", False),
    ("M2.01", ["MECHANICAL SPECIFICATIONS"], "MECHANICAL SPECIFICATIONS", "mechanical", "specs", False),
    ("P101", ["PLUMBING COVER SHEET"], "PLUMBING COVER SHEET", "plumbing", "cover", False),
])
def test_right_strip_title_block(number, title_lines, exp_title, discipline, sheet_type, analyze):
    meta = analyze_sheet_meta(_right_strip(number, title_lines))
    assert meta.sheet_number == number
    assert meta.title == exp_title
    assert meta.discipline == discipline
    assert meta.sheet_type == sheet_type
    assert meta.analyze is analyze
    assert meta.confidence >= 0.8


def _spread_title(gap_sizes: float, shift_sizes: float = 0.0) -> PageData:
    """The two-line title of a right strip with its second line ``gap_sizes`` text sizes
    below the first (box to box) and moved ``shift_sizes`` sizes to the right."""
    page = _right_strip("P2.0", ["PLUMBING", "SCHEDULES"])
    first = next(t for t in page.texts if t.text == "PLUMBING")
    second = next(t for t in page.texts if t.text == "SCHEDULES")
    dx = shift_sizes * second.size
    top = first.bbox[3] + gap_sizes * second.size
    second.bbox = (second.bbox[0] + dx, top, second.bbox[2] + dx, top + second.bbox[3] - second.bbox[1])
    return page


def test_double_spaced_title_lines_in_one_stack_are_one_title():
    """Title lines lettered alike and centered on each other join even when further apart than
    one text size (double spacing; lettering read from strokes is sized by its cap height)."""
    meta = analyze_sheet_meta(_spread_title(1.4))
    assert (meta.title, meta.sheet_type) == ("PLUMBING SCHEDULES", "schedule")
    # ... but not lines that are not aligned, nor lines further apart than that
    assert analyze_sheet_meta(_spread_title(1.4, shift_sizes=3.0)).title in {"PLUMBING", "SCHEDULES"}
    assert analyze_sheet_meta(_spread_title(2.0)).title in {"PLUMBING", "SCHEDULES"}


def test_right_strip_on_half_size_page():
    meta = analyze_sheet_meta(_right_strip("P1.0A", ["PLUMBING PLAN"], size=HALF_11X17, strip_w=150,
                                           number_size=20, title_size=9))
    assert (meta.sheet_number, meta.title, meta.sheet_type) == ("P1.0A", "PLUMBING PLAN", "plan")


@pytest.mark.parametrize("number,title_lines,exp_title,discipline,sheet_type", [
    ("M-201", ["MECHANICAL ENLARGED PLAN"], "MECHANICAL ENLARGED PLAN", "mechanical", "enlarged_plan"),
    ("P-101", ["PLUMBING FLOOR PLAN", "LEVEL 1"], "PLUMBING FLOOR PLAN LEVEL 1", "plumbing", "plan"),
    ("P-501", ["PLUMBING SCHEDULES"], "PLUMBING SCHEDULES", "plumbing", "schedule"),
])
def test_bottom_band_title_block(number, title_lines, exp_title, discipline, sheet_type):
    pb = PageBuilder()
    da = pb.bottom_title_block(number, title_lines)
    plan_linework(pb, 200, 200, 1800, 1200)
    pb.text("P-1", 600, 500, size=7)
    page = pb.build()
    info = analyze_title_block(page)
    assert info.layout.title_block_side == "bottom"
    assert info.layout.drawing_area == pytest.approx(da)
    meta = info.meta
    assert (meta.sheet_number, meta.title, meta.discipline, meta.sheet_type) == (
        number, exp_title, discipline, sheet_type)


def test_corner_box_title_block():
    pb = corner_box_sheet()
    plan_linework(pb, 100, 100, 1500, 1200)
    info = analyze_title_block(pb.build())
    assert info.layout.title_block_side == "corner"
    assert info.layout.title_block == pytest.approx((ARCH_D[0] - 36 - 420, ARCH_D[1] - 36 - 260,
                                                     ARCH_D[0] - 36, ARCH_D[1] - 36))
    m = info.meta
    assert (m.sheet_number, m.title, m.discipline, m.sheet_type, m.analyze) == (
        "P-101", "PLUMBING FLOOR PLAN", "plumbing", "plan", True)


def test_title_block_without_rules_uses_position_and_size():
    """No border or title-block lines at all: big number near the bottom-right corner."""
    pb = PageBuilder()
    pb.text("PLUMBING FLOOR PLAN", 2150, 1560, size=16)
    pb.text("P-101", 2250, 1620, size=40)
    pb.text("P-1", 900, 700, size=8)  # pump tag in the drawing
    pb.text("M-1", 400, 300, size=8)
    pb.text("ADDENDUM 1", 2150, 1500, size=7)
    meta = analyze_sheet_meta(pb.build(has_vector=True))
    assert meta.sheet_number == "P-101"
    assert meta.title == "PLUMBING FLOOR PLAN"
    assert (meta.discipline, meta.sheet_type, meta.analyze) == ("plumbing", "plan", True)


def test_same_line_title_label():
    pb = PageBuilder()
    x0, y0, x1, y1 = pb.border()
    sx = x1 - 288
    pb.line(sx, y0, sx, y1, width=1.4)
    pb.text("SHEET TITLE: PLUMBING LEGEND AND ABBREVIATIONS", sx + 8, y1 - 200, size=9)
    pb.text("SHEET NO. P0.1", sx + 8, y1 - 80, size=24)
    meta = analyze_sheet_meta(pb.build())
    assert meta.sheet_number == "P0.1"
    assert meta.title == "PLUMBING LEGEND AND ABBREVIATIONS"
    assert meta.sheet_type == "legend"
    assert meta.analyze is False


def test_title_without_keywords_found_under_label():
    meta = analyze_sheet_meta(_right_strip("P4.0", ["TENANT IMPROVEMENTS"]))
    assert meta.sheet_number == "P4.0"
    assert meta.title == "TENANT IMPROVEMENTS"
    assert meta.discipline == "plumbing"
    assert meta.sheet_type == "other"
    assert meta.analyze is True  # plumbing sheet of unknown type: analyze, estimator can exclude


def test_cover_sheet_index_does_not_confuse_number():
    pb = PageBuilder()
    da = pb.right_title_block("G0.0", ["COVER SHEET"])
    y = 200
    for no, t in [("P1.0A", "PLUMBING PLAN"), ("P1.0B", "PLUMBING PLAN"), ("P2.0", "PLUMBING SCHEDULES"),
                  ("M1.0A", "MECHANICAL PLAN"), ("M5.1", "MECHANICAL TITLE 24 COMPLIANCE")]:
        pb.text(no, 200, y, size=10)
        pb.text(t, 300, y, size=10)
        y += 16
    meta = analyze_sheet_meta(pb.build())
    assert (meta.sheet_number, meta.title, meta.sheet_type, meta.analyze) == ("G0.0", "COVER SHEET", "cover", False)


def test_title_block_rule_stops_title_growth():
    """A project-name line right above the title but across a cell rule is not part of it."""
    pb = PageBuilder()
    x0, y0, x1, y1 = pb.border()
    sx = x1 - 288
    pb.line(sx, y0, sx, y1, width=1.4)
    pb.text("GUITAR CENTER STORE", sx + 40, y1 - 250, size=14)
    pb.line(sx, y1 - 232, x1, y1 - 232)
    pb.text("PLUMBING PLAN", sx + 40, y1 - 225, size=14)
    pb.line(sx, y1 - 90, x1, y1 - 90)
    pb.text("P1.0A", sx + 80, y1 - 70, size=36)
    meta = analyze_sheet_meta(pb.build())
    assert meta.title == "PLUMBING PLAN"


def test_layout_detects_right_strip_and_border():
    pb = PageBuilder()
    da = pb.right_title_block("P1.0A", ["PLUMBING PLAN"])
    lay = sheet_layout(pb.build())
    assert lay.title_block_side == "right"
    assert lay.drawing_area == pytest.approx(da)
    assert lay.frame == pytest.approx((36.0, 36.0, ARCH_D[0] - 36.0, ARCH_D[1] - 36.0))


def test_layout_ignores_long_wall_that_does_not_span_the_sheet():
    pb = PageBuilder()
    pb.border()
    pb.line(1900, 300, 1900, 1500, width=0.7)  # long wall, but not border to border
    lay = sheet_layout(pb.build())
    assert lay.title_block is None
    assert lay.drawing_area == lay.frame


# =============================================================================
# Raster / empty / junk pages
# =============================================================================

def test_raster_page_without_text():
    page = PageData(index=3, width=1224, height=792, rotation=0, has_vector=False, is_raster=True,
                    image="pages/page_003.png", image_dpi=150, thumb="pages/thumb_003.png")
    meta = analyze_sheet_meta(page)
    assert meta == SheetMeta(sheet_number=None, title=None, discipline="unknown", sheet_type="other",
                             confidence=0.0, analyze=False)


def test_vector_page_without_any_text_is_still_analyzed():
    """SHX-only CAD exports have no text layer but are perfectly good vector plans."""
    pb = PageBuilder()
    plan_linework(pb, 100, 100, 1500, 1200)
    meta = analyze_sheet_meta(pb.build(has_vector=True))
    assert (meta.sheet_number, meta.discipline, meta.confidence, meta.analyze) == (None, "unknown", 0.0, True)


def test_vector_page_without_title_block_is_analyzed_by_default():
    pb = PageBuilder()
    plan_linework(pb, 100, 100, 1500, 1200)
    pb.text("TOILET ROOM", 400, 400, size=8)
    meta = analyze_sheet_meta(pb.build())
    assert meta.sheet_number is None
    assert meta.discipline == "unknown"
    assert meta.analyze is True
    assert meta.confidence < 0.3


def test_junk_input_never_raises():
    rng = random.Random(7)
    pb = PageBuilder(1224, 792)
    for i in range(300):
        txt = "".join(rng.choice("P1.-0AM ÿ½’”⁄\x00") for _ in range(rng.randint(0, 9)))
        x, y = rng.uniform(-100, 1400), rng.uniform(-100, 900)
        pb.texts.append(TextSpan(id=i, text=txt, bbox=(x, y, x + rng.uniform(-5, 50), y + rng.uniform(-5, 20)),
                                 size=rng.choice([0, -3, 6, 1e9, float("nan")]), angle=rng.choice([0, 33.3, 90, 1e9])))
    for i in range(300):
        pb.segments.append(Segment(id=i, x1=rng.uniform(-50, 1300), y1=rng.uniform(-50, 850),
                                   x2=rng.choice([float("nan"), rng.uniform(0, 1224)]), y2=rng.uniform(0, 792),
                                   style="", path_id=0))
    meta = analyze_sheet_meta(pb.build())
    assert isinstance(meta, SheetMeta)


def test_analyze_sheet_meta_swallows_internal_errors(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("bad page")

    monkeypatch.setattr(sm, "analyze_title_block", boom)
    pb = PageBuilder()
    plan_linework(pb, 100, 100, 500, 500)
    meta = analyze_sheet_meta(pb.build())
    assert meta.confidence == 0.0 and meta.discipline == "unknown" and meta.analyze is True


def test_large_sheet_is_fast():
    rng = random.Random(1)
    pb = PageBuilder()
    da = pb.right_title_block("P1.0A", ["PLUMBING PLAN"])
    for _ in range(100_000):
        x, y = rng.uniform(60, 2200), rng.uniform(60, 1650)
        a = rng.choice([0.0, math.pi / 2, math.pi / 4])
        L = rng.uniform(2, 30)
        pb.segments.append(Segment(id=len(pb.segments), x1=x, y1=y, x2=x + L * math.cos(a), y2=y + L * math.sin(a),
                                   style="w0.25|#000000||", path_id=0))
    for _ in range(10_000):
        pb.text(rng.choice(['2"V', "WC", "3/4\"CW", "4\"S", "TOILET", "12'-0\""]), rng.uniform(60, 2200),
                rng.uniform(60, 1650), size=rng.choice([6.0, 7.0, 8.0]))
    page = pb.build()
    t0 = time.perf_counter()
    meta = analyze_sheet_meta(page)
    elapsed = time.perf_counter() - t0
    assert meta.sheet_number == "P1.0A" and meta.title == "PLUMBING PLAN"
    assert elapsed < budget(5.0), elapsed


# =============================================================================
# Real client set (raster-only): must degrade gracefully
# =============================================================================

@pytest.mark.skipif(not SAMPLE.exists(), reason="client sample not present")
def test_client_raster_set_degrades_gracefully():
    pdf_extract = pytest.importorskip("app.pipeline.pdf_extract")
    doc = pdf_extract.open_pdf(str(SAMPLE))
    try:
        for i in range(doc.page_count):
            with pdf_extract.PDF_LOCK:
                page = pdf_extract.extract_page(doc.load_page(i), i)
            meta = analyze_sheet_meta(page)
            assert meta.confidence == 0.0
            assert meta.discipline == "unknown"
            assert meta.analyze is False
    finally:
        doc.close()


# =============================================================================
# Generated synthetic sets (tests/fixtures/generated, built by tests/fixtures/synth)
# =============================================================================

GENERATED = generated_pages()


def _norm(t):
    return " ".join((t or "").upper().split())


@pytest.mark.skipif(not GENERATED, reason="no generated synthetic sets")
@pytest.mark.parametrize("pdf,index,truth", GENERATED, ids=[f"{p.stem}-p{i}" for p, i, _ in GENERATED])
def test_generated_sets_match_truth(pdf, index, truth):
    page = extract_generated_page(pdf, index)
    meta = analyze_sheet_meta(page)
    if not has_text_layer(truth):
        # Raster / SHX text: nothing to read; must degrade (the LLM step fills these in).
        assert meta.sheet_number in (None, truth["sheet_number"])
        if page.is_raster:
            assert meta.analyze is False and meta.confidence == 0.0
        return
    if any(L.text.strip().upper() == "TBD" for L in text_lines(page)) and _norm(truth["title"]) != "TBD":
        pytest.skip("generator placeholder sheet (title not drawn yet)")
    assert meta.sheet_number == truth["sheet_number"]
    assert _norm(meta.title) == _norm(truth["title"])
    assert meta.discipline == truth["discipline"]
    assert meta.sheet_type == truth["sheet_type"]
    expect_analyze = truth["discipline"] in ("plumbing", "mechanical", "mep") and truth["sheet_type"] in (
        "plan", "enlarged_plan", "riser")
    assert meta.analyze is expect_analyze
