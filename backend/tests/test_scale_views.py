"""Tests for app.pipeline.scale_views (scale parsing, viewports, dimension checks)."""
from __future__ import annotations

import math
import random
import time
from pathlib import Path

import numpy as np
import pytest

from app.pipeline import scale_views as sv
from app.pipeline.scale_views import (
    calibrate,
    describe_scale,
    detect_views,
    half_size_format,
    infer_scale_from_dimensions,
    normalize_measure_text,
    parse_dimension_text,
    parse_scale_text,
    primary_scale,
)
from app.pipeline.types import BBox, PageData, ScaleInfo, Segment, TextSpan, View

from sheet_meta_helpers import (
    ARCH_D,
    HALF_11X17,
    PageBuilder,
    corner_box_sheet,
    extract_generated_page,
    generated_pages,
    has_text_layer,
    plan_linework,
    riser_linework,
    write_vector_pdf,
)
from tests.timing import budget

SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "scan_set.pdf"
QUARTER = 'SCALE: 1/4" = 1\'-0"'


# =============================================================================
# parse_scale_text
# =============================================================================

@pytest.mark.parametrize("text,pts,canonical", [
    ('SCALE: 1/4" = 1\'-0"', 18.0, '1/4" = 1\'-0"'),
    ('1/4"=1\'-0"', 18.0, '1/4" = 1\'-0"'),
    # OCR reads the inch marks as '*' on some outlined prints
    ("SCALE: 1/2* = 1'-0*", 36.0, '1/2" = 1\'-0"'),
    ('SCALE: 1/2* = 1\'-0"', 36.0, '1/2" = 1\'-0"'),
    ("SCALE: 3/8\"=1'-0*", 27.0, '3/8" = 1\'-0"'),
    ('1/8" = 1\'-0"', 9.0, '1/8" = 1\'-0"'),
    ('3/16"=1\'-0"', 13.5, '3/16" = 1\'-0"'),
    ('3/32"=1\'-0"', 6.75, '3/32" = 1\'-0"'),
    ('SCALE: 3/32"', 6.75, '3/32" = 1\'-0"'),
    ('1/2" = 1\'-0"', 36.0, '1/2" = 1\'-0"'),
    ('3/8" = 1\'-0"', 27.0, '3/8" = 1\'-0"'),
    ('3/4" = 1\'-0"', 54.0, '3/4" = 1\'-0"'),
    ('1 1/2" = 1\'-0"', 108.0, '1-1/2" = 1\'-0"'),
    ('1-1/2"=1\'-0"', 108.0, '1-1/2" = 1\'-0"'),
    ('3" = 1\'-0"', 216.0, '3" = 1\'-0"'),
    ('1" = 1\'-0"', 72.0, '1" = 1\'-0"'),
    ('1"=10\'', 7.2, '1" = 10\'-0"'),
    ('1" = 20\'-0"', 3.6, '1" = 20\'-0"'),
    ('SCALE 1" = 30\'', 2.4, '1" = 30\'-0"'),
    ('1:50', 17.28, "1:50"),
    ('1:100', 8.64, "1:100"),
    ('SCALE 1:50', 17.28, "1:50"),
    ('SCALE: 1 : 20', 43.2, "1:20"),
    # typography and unicode
    ('SCALE: ¼" = 1’-0”', 18.0, '1/4" = 1\'-0"'),
    ('SCALE: 1/4” = 1’–0”', 18.0, '1/4" = 1\'-0"'),
    ('SCALE: 1/8″ = 1′-0″', 9.0, '1/8" = 1\'-0"'),
    ('SCALE: 3⁄16" = 1\'-0"', 13.5, '3/16" = 1\'-0"'),
    ('½" = 1\'-0"', 36.0, '1/2" = 1\'-0"'),
    ('1½" = 1\'-0"', 108.0, '1-1/2" = 1\'-0"'),
    ('⅛"=1\'-0"', 9.0, '1/8" = 1\'-0"'),
    ("1/4'' = 1'-0''", 18.0, '1/4" = 1\'-0"'),
    ('SCALE: 1/4 IN = 1 FT', 18.0, '1/4" = 1\'-0"'),
    ('scale: 1/4" = 1\'-0"', 18.0, '1/4" = 1\'-0"'),
    ('SCALE: 1/4" = 1\'0"', 18.0, '1/4" = 1\'-0"'),
    ('SCALE:1/4"=1\'-0"', 18.0, '1/4" = 1\'-0"'),
    ('PLUMBING PLAN SCALE: 1/8"=1\'-0"', 9.0, '1/8" = 1\'-0"'),
    ('1/4" = 1\'-0" (22x34)', 18.0, '1/4" = 1\'-0"'),
])
def test_parse_scale_numeric(text, pts, canonical):
    s = parse_scale_text(text)
    assert s is not None, text
    assert s.pts_per_ft == pytest.approx(pts)
    assert s.text == canonical
    assert s.source == "text" and not s.nts
    assert 0.7 <= s.confidence <= 1.0


@pytest.mark.parametrize("text", [
    "NTS", "N.T.S.", "N.T.S", "NOT TO SCALE", "SCALE: NONE", "SCALE NONE", "SCALE: N.T.S.", "NO SCALE",
    "SCALE: NTS", "not to scale",
])
def test_parse_scale_nts(text):
    s = parse_scale_text(text)
    assert s is not None
    assert s.nts and s.pts_per_ft is None and s.source == "text" and s.text == "NTS"


@pytest.mark.parametrize("text", [
    "AS NOTED", "SCALE: AS NOTED", "SCALE: AS SHOWN", "AS INDICATED", "SCALE: VARIES",
    '12\'-0"', '24\'-6"', '1/2" CW', '2"V', '(E)4"S', '3/4" HW', '1 1/4"CD', '1/2"', '4" SAN',
    "SLOPE 1:12", "MEETING AT 1:30 PM", "ELEV = 102'-6\"", "SEE SCALE BAR", "GRAPHIC SCALE",
    "ACCOUNTS", "COMPONENTS", "WC = 2", "", "   ", "1/4\" =", "= 1'-0\"", "SCALE:",
    "1/2*CW", "(E)4*S", "*NOTE 1",
])
def test_parse_scale_rejects(text):
    assert parse_scale_text(text) is None


@pytest.mark.parametrize("junk", [None, 42, b"1/4", ["1/4\""], "\x00\x01", "ÿ" * 500])
def test_parse_scale_junk(junk):
    assert parse_scale_text(junk) is None  # type: ignore[arg-type]


def test_normalize_measure_text():
    assert normalize_measure_text("1½” = 1’–0”") == '1 1/2" = 1\'-0"'
    assert normalize_measure_text("3⁄16″") == '3/16"'
    assert normalize_measure_text("  scale:  nts ") == "SCALE: NTS"


# =============================================================================
# Dimensions, describe, half-size, calibrate
# =============================================================================

@pytest.mark.parametrize("text,feet", [
    ('24\'-0"', 24.0), ("12'-6\"", 12.5), ('8\'-10 1/2"', 8.875), ("10'", 10.0), ('±24\'-0"', 24.0),
    ('3\'-4 3/4"', 3 + 4.75 / 12), ('0\'-6"', 0.5), ("12' - 6\"", 12.5), ("12’-6”", 12.5), ('8\'-10½"', 8.875),
])
def test_parse_dimension_text(text, feet):
    assert parse_dimension_text(text) == pytest.approx(feet)


@pytest.mark.parametrize("text", ['8\'-0" AFF', '12"', "12'-13\"", "0'", "PLAN", '1/4" = 1\'-0"', "", "EL. 102'-0\""])
def test_parse_dimension_text_rejects(text):
    assert parse_dimension_text(text) is None


@pytest.mark.parametrize("pts,label", [
    (18.0, '1/4" = 1\'-0"'), (9.0, '1/8" = 1\'-0"'), (17.8, '1/4" = 1\'-0"'), (7.2, '1" = 10\'-0"'),
    (13.5, '3/16" = 1\'-0"'), (12.3, "12.30 pt/ft"), (0.0, "unknown scale"),
])
def test_describe_scale(pts, label):
    assert describe_scale(pts) == label


@pytest.mark.parametrize("w,h,fmt", [
    (1224, 792, "11x17"), (792, 1224, "11x17"), (1225.5, 791, "11x17"), (864, 1296, "12x18"),
    (1080, 1512, "15x21"), (2592, 1728, None), (2448, 1584, None), (612, 792, None), (0, 0, None),
])
def test_half_size_format(w, h, fmt):
    assert half_size_format(w, h) == fmt


def test_calibrate():
    assert calibrate((0, 0), (18, 0), 1.0) == pytest.approx(18.0)
    assert calibrate((10, 10), (10 + 30, 10 + 40), 10.0) == pytest.approx(5.0)
    for bad in [((0, 0), (0, 0), 1.0), ((0, 0), (1, 0), 0.0), ((0, 0), (1, 0), -2.0),
                ((0, 0), (1, 0), float("nan")), ((0, 0), (float("inf"), 0), 1.0), ((0,), (1, 0), 1.0)]:
        with pytest.raises(ValueError):
            calibrate(*bad)  # type: ignore[arg-type]


# =============================================================================
# Dimension-based scale inference
# =============================================================================

def _dims_page(ppf: float, style: str = "tick", break_line: bool = False, size=HALF_11X17,
               values=(24, 12.5, 8.875, 30, 16), vertical: bool = True) -> PageData:
    pb = PageBuilder(*size)
    labels = {24: "24'-0\"", 12.5: "12'-6\"", 8.875: "8'-10 1/2\"", 30: "30'-0\"", 16: "16'", 20: "20'-0\"",
              10: "10'-0\""}
    x = 100.0
    for ft in values:
        pb.dimension(x, 120, x + ft * ppf, 120, labels[ft], style=style, break_line=break_line)
        x += ft * ppf + 10
    if vertical:
        pb.dimension(80, 150, 80, 150 + 20 * ppf, labels[20])
    plan_linework(pb, 100, 150, 100 + 60 * ppf, 150 + 40 * ppf)
    return pb.build()


@pytest.mark.parametrize("style", ["tick", "arrow"])
@pytest.mark.parametrize("break_line", [False, True])
@pytest.mark.parametrize("ppf", [9.0, 18.0])
def test_infer_scale_from_dimensions(style, break_line, ppf):
    page = _dims_page(ppf if ppf == 9.0 else ppf / 2, style, break_line)  # keep it on the page
    expect = ppf if ppf == 9.0 else ppf / 2
    assert infer_scale_from_dimensions(page) == pytest.approx(expect, rel=0.005)


def test_infer_scale_needs_three_agreeing():
    assert infer_scale_from_dimensions(_dims_page(9.0, values=(24, 12.5), vertical=False)) is None
    # three dims drawn at three different scales -> no consensus
    pb = PageBuilder(*HALF_11X17)
    pb.dimension(100, 120, 100 + 24 * 9, 120, "24'-0\"")
    pb.dimension(100, 200, 100 + 24 * 12, 200, "24'-0\"")
    pb.dimension(100, 280, 100 + 24 * 15, 280, "24'-0\"")
    assert infer_scale_from_dimensions(pb.build()) is None


def test_infer_scale_is_robust_to_an_outlier():
    pb = PageBuilder(*HALF_11X17)
    for k, ft in enumerate((24, 10, 16, 20)):
        pb.dimension(100, 100 + 60 * k, 100 + ft * 9, 100 + 60 * k, f"{ft}'-0\"")
    pb.dimension(700, 100, 700 + 300, 100, "12'-0\"")  # "N.T.S." dimension: text overridden
    assert infer_scale_from_dimensions(pb.build()) == pytest.approx(9.0)


def test_infer_scale_region_filter():
    pb = PageBuilder()
    for k, ft in enumerate((24, 10, 16)):
        pb.dimension(100, 100 + 60 * k, 100 + ft * 18, 100 + 60 * k, f"{ft}'-0\"")
    for k, ft in enumerate((24, 10, 16)):
        pb.dimension(1300, 100 + 60 * k, 1300 + ft * 36, 100 + 60 * k, f"{ft}'-0\"")
    page = pb.build()
    assert infer_scale_from_dimensions(page, (0, 0, 1000, 800)) == pytest.approx(18.0)
    assert infer_scale_from_dimensions(page, (1200, 0, 2592, 800)) == pytest.approx(36.0)
    assert infer_scale_from_dimensions(page, (0, 1000, 500, 1500)) is None


def test_infer_scale_ignores_text_without_dimension_line():
    pb = PageBuilder(*HALF_11X17)
    for k in range(5):
        pb.text("24'-0\"", 100, 100 + 40 * k, size=6)  # floating text, no line
    pb.line(50, 500, 900, 500)
    assert infer_scale_from_dimensions(pb.build()) is None


def test_infer_scale_on_empty_and_raster_pages():
    raster = PageData(index=0, width=1224, height=792, rotation=0, has_vector=False, is_raster=True,
                      image="", image_dpi=150, thumb="")
    assert infer_scale_from_dimensions(raster) is None
    pb = PageBuilder(*HALF_11X17)
    pb.text("24'-0\"", 100, 100)
    assert infer_scale_from_dimensions(pb.build()) is None


# =============================================================================
# detect_views
# =============================================================================

def _contains(outer: BBox, inner: BBox, tol: float = 1.0) -> bool:
    return (outer[0] <= inner[0] + tol and outer[1] <= inner[1] + tol
            and outer[2] >= inner[2] - tol and outer[3] >= inner[3] - tol)


def _iou(a: BBox, b: BBox) -> float:
    inter = sv._inter_area(a, b)
    return inter / max(sv._area(a) + sv._area(b) - inter, 1e-9)


def _drawn_extent(pb: PageBuilder, since: int) -> BBox:
    segs = pb.segments[since:]
    return (min(min(s.x1, s.x2) for s in segs), min(min(s.y1, s.y2) for s in segs),
            max(max(s.x1, s.x2) for s in segs), max(max(s.y1, s.y2) for s in segs))


def _plan_and_two_risers(size=ARCH_D) -> tuple[PageData, dict[str, BBox]]:
    pb = PageBuilder(*size)
    pb.right_title_block("P1.0A", ["PLUMBING PLAN"])
    truth: dict[str, BBox] = {}
    k = len(pb.segments)
    plan_linework(pb, 100, 100, 1500, 1200)
    truth["1"] = _drawn_extent(pb, k)
    pb.view_title(100, 1240, "1", "PLUMBING PLAN", QUARTER)
    k = len(pb.segments)
    riser_linework(pb, 1700, 150, 2100, 700)
    truth["2"] = _drawn_extent(pb, k)
    pb.view_title(1700, 740, "2", "WASTE AND VENT RISER", "SCALE: NONE")
    k = len(pb.segments)
    riser_linework(pb, 1700, 900, 2100, 1400)
    truth["3"] = _drawn_extent(pb, k)
    pb.view_title(1700, 1440, "3", "WATER RISER DIAGRAM", "SCALE: NONE")
    return pb.build(), truth


def test_plan_and_two_iso_risers():
    page, truth = _plan_and_two_risers()
    views = detect_views(page)
    assert len(views) == 3
    by_no = {v.number: v for v in views}
    assert set(by_no) == {"1", "2", "3"}
    plan, r1, r2 = by_no["1"], by_no["2"], by_no["3"]
    assert (plan.title, plan.kind) == ("PLUMBING PLAN", "plan")
    assert plan.scale.pts_per_ft == pytest.approx(18.0) and plan.scale.source == "text"
    assert (r1.title, r1.kind, r1.scale.nts, r1.scale.pts_per_ft) == ("WASTE AND VENT RISER", "riser", True, None)
    assert (r2.title, r2.kind, r2.scale.nts) == ("WATER RISER DIAGRAM", "riser", True)
    for no, v in by_no.items():
        assert _contains(v.bbox, truth[no]), (no, v.bbox)
        assert _iou(v.bbox, truth[no]) > 0.85, (no, v.bbox)
    for a in views:
        for b in views:
            if a is not b:
                assert sv._inter_area(a.bbox, b.bbox) == 0.0
    assert [v.id for v in views] == list(range(3))
    ps = primary_scale(views, page)
    assert ps.pts_per_ft == pytest.approx(18.0) and ps.text == '1/4" = 1\'-0"'


def test_single_plan_title_covers_the_drawing_area():
    pb = PageBuilder()
    da = pb.right_title_block("P1.0B", ["PLUMBING PLAN"])
    plan_linework(pb, 300, 200, 1400, 1000)
    pb.view_title(300, 1100, "1", "PLUMBING PLAN", QUARTER)
    pb.text("PLUMBING PLAN NOTES:", 300, 1200, size=12)  # notes heading is not a view
    pb.text("1. VERIFY ALL INVERTS IN FIELD.", 300, 1216, size=8)
    views = detect_views(pb.build())
    assert len(views) == 1
    v = views[0]
    assert v.bbox == pytest.approx(da)
    assert (v.title, v.number, v.kind) == ("PLUMBING PLAN", "1", "plan")
    assert v.scale.pts_per_ft == pytest.approx(18.0)
    assert v.scale.warning is None  # full-size sheet, no dimensions to contradict it


def test_sheet_title_in_title_block_is_not_a_view():
    pb = PageBuilder()
    da = pb.right_title_block("P1.0A", ["PLUMBING PLAN"])
    plan_linework(pb, 100, 100, 1500, 1200)
    # title block also carries a sheet-level scale
    pb.text(QUARTER, da[2] + 20, 1600, size=8)
    views = detect_views(pb.build())
    assert len(views) == 1
    assert views[0].title is None and views[0].kind == "plan"
    assert views[0].bbox == pytest.approx(da)
    assert views[0].scale.pts_per_ft == pytest.approx(18.0)


def test_corner_box_title_block_fields_are_not_views():
    pb = corner_box_sheet()
    plan_linework(pb, 100, 100, 1300, 1100)
    pb.view_title(100, 1140, "1", "PLUMBING FLOOR PLAN", 'SCALE: 1/8" = 1\'-0"')
    riser_linework(pb, 1500, 200, 1900, 700)
    pb.view_title(1500, 740, "2", "WATER RISER DIAGRAM", "SCALE: NONE")
    views = {v.number: v for v in detect_views(pb.build())}
    assert set(views) == {"1", "2"}
    assert views["1"].scale.pts_per_ft == pytest.approx(9.0)
    assert views["2"].scale.nts


@pytest.mark.parametrize("title,scale,kind", [
    (["PLUMBING LEGEND"], "SCALE: NONE", "other"),
    (["PLUMBING DETAILS"], "SCALE: NONE", "detail"),
    (["PLUMBING RISER DIAGRAMS"], "SCALE: NONE", "riser"),
    (["ENLARGED PLUMBING PLAN"], 'SCALE: 1/2" = 1\'-0"', "plan"),
    (["TENANT IMPROVEMENTS"], 'SCALE: 1/8" = 1\'-0"', "plan"),
])
def test_untitled_sheet_view_kind_follows_sheet_type(title, scale, kind):
    pb = PageBuilder()
    da = pb.right_title_block("P9.0", title)
    pb.text(scale, da[2] + 20, 1560, size=8)
    plan_linework(pb, 100, 100, 900, 700)
    views = detect_views(pb.build())
    assert len(views) == 1 and views[0].kind == kind and views[0].title is None


def test_no_titles_and_no_scale_gives_no_views():
    pb = PageBuilder()
    pb.right_title_block("P1.0A", ["PLUMBING PLAN"])
    plan_linework(pb, 100, 100, 1500, 1200)
    page = pb.build()
    assert detect_views(page) == []
    assert primary_scale([], page) == ScaleInfo(source="none")


def test_no_scale_text_but_dimensions_measure_one():
    pb = PageBuilder()
    da = pb.right_title_block("P1.0A", ["PLUMBING PLAN"])
    plan_linework(pb, 100, 200, 1500, 1200)
    for k, ft in enumerate((24, 10, 16, 30)):
        pb.dimension(100 + 600 * (k % 2), 120 + 30 * (k // 2), 100 + 600 * (k % 2) + ft * 18,
                     120 + 30 * (k // 2), f"{ft}'-0\"")
    views = detect_views(pb.build())
    assert len(views) == 1
    s = views[0].scale
    assert s.pts_per_ft == pytest.approx(18.0)
    assert s.source == "default" and s.text == '1/4" = 1\'-0"'
    assert s.warning == ("No scale note was found, so the scale (1/4\" = 1'-0\") was measured from the "
                         "dimensions. Check it by calibrating a known dimension.")


def test_same_line_title_and_scale():
    pb = PageBuilder()
    pb.right_title_block("P1.2", ["PLUMBING PLAN"])
    plan_linework(pb, 100, 100, 1500, 1200)
    pb.text('PLUMBING PLAN   SCALE: 1/4"=1\'-0"', 100, 1240, size=12)
    views = detect_views(pb.build())
    assert len(views) == 1
    assert views[0].title == "PLUMBING PLAN"
    assert views[0].scale.pts_per_ft == pytest.approx(18.0)


def test_leading_bubble_number_merged_into_title_line():
    pb = PageBuilder()
    pb.right_title_block("P1.2", ["PLUMBING PLAN"])
    plan_linework(pb, 100, 100, 1500, 1200)
    pb.text("1 PLUMBING PLAN", 100, 1240, size=12)
    pb.text(QUARTER, 100, 1256, size=8)
    views = detect_views(pb.build())
    assert [(v.number, v.title) for v in views] == [("1", "PLUMBING PLAN")]


def test_stacked_plans_with_different_scales():
    pb = PageBuilder()
    pb.right_title_block("P2.1", ["ENLARGED PLUMBING PLANS"])
    plan_linework(pb, 100, 100, 1000, 650)
    pb.view_title(100, 690, "1", "ENLARGED TOILET ROOM PLAN", 'SCALE: 1/2" = 1\'-0"')
    plan_linework(pb, 100, 850, 1000, 1400)
    pb.view_title(100, 1440, "2", "ENLARGED KITCHEN PLAN", QUARTER)
    plan_linework(pb, 1200, 100, 2100, 650)
    pb.view_title(1200, 690, "3", "ENLARGED JANITOR PLAN", 'SCALE: 3/8" = 1\'-0"')
    views = detect_views(pb.build())
    got = {v.number: (v.title, v.scale.pts_per_ft, v.bbox) for v in views}
    assert got["1"][:2] == ("ENLARGED TOILET ROOM PLAN", 36.0)
    assert got["2"][:2] == ("ENLARGED KITCHEN PLAN", 18.0)
    assert got["3"][:2] == ("ENLARGED JANITOR PLAN", 27.0)
    assert _iou(got["1"][2], (100, 100, 1000, 650)) > 0.9
    assert _iou(got["2"][2], (100, 850, 1000, 1400)) > 0.9
    assert _iou(got["3"][2], (1200, 100, 2100, 650)) > 0.9
    # primary = largest plan; all equal size here -> any plan, but a plan's scale
    assert primary_scale(views, None).pts_per_ft in (36.0, 18.0, 27.0)


def test_multi_line_detail_titles_without_view_keywords():
    pb = PageBuilder()
    pb.right_title_block("P2.0", ["PLUMBING SCHEDULES", "AND DETAILS"])
    for k, (l1, l2) in enumerate([("ELECTRIC WATER HEATER OVERHEAD", "WITH RECIRCULATION PUMP SYSTEM"),
                                  ("SMALL EXPANSION TANK", None)]):
        x = 100 + 700 * k
        riser_linework(pb, x, 150, x + 400, 600)
        pb.circle(x + 13, 655, 13)
        pb.text(str(k + 1), x + 13, 655, size=12, center=True)
        pb.text(l1, x + 40, 640, size=12)
        y = 656
        if l2:
            pb.text(l2, x + 40, 656, size=12)
            y = 672
        pb.text("NO SCALE", x + 40, y + 3, size=8)
    views = detect_views(pb.build())
    titles = {v.number: v for v in views}
    assert titles["1"].title == "ELECTRIC WATER HEATER OVERHEAD WITH RECIRCULATION PUMP SYSTEM"
    assert titles["2"].title == "SMALL EXPANSION TANK"
    assert all(v.scale.nts for v in views)


def test_titles_without_scale_inherit_sheet_scale_and_risers_are_nts():
    pb = PageBuilder()
    da = pb.right_title_block("P1.1", ["PLUMBING PLAN"])
    pb.text('SCALE: 1/8" = 1\'-0"', da[2] + 20, 1560, size=8)
    plan_linework(pb, 100, 100, 1500, 1200)
    pb.view_title(100, 1240, "1", "FIRST FLOOR PLAN", None, size=14)
    riser_linework(pb, 1700, 300, 2100, 900)
    pb.view_title(1700, 940, "2", "GAS RISER", None, size=14)
    views = {v.number: v for v in detect_views(pb.build())}
    assert views["1"].scale.pts_per_ft == pytest.approx(9.0)
    assert views["1"].scale.source == "text" and views["1"].scale.confidence <= 0.75
    assert views["2"].scale.nts and views["2"].scale.source == "default"
    assert views["2"].kind == "riser"


def test_nts_sentence_in_notes_is_not_a_scale_note():
    pb = PageBuilder()
    pb.right_title_block("P1.1", ["PLUMBING PLAN"])
    plan_linework(pb, 100, 100, 1500, 1200)
    pb.view_title(100, 1240, "1", "PLUMBING PLAN", QUARTER)
    pb.text("2. DRAWINGS ARE DIAGRAMMATIC.", 1700, 300, size=8)
    pb.text("3. DRAWINGS ARE NOT TO SCALE.", 1700, 312, size=8)
    pb.text("WATER RISER DIAGRAM  NTS", 1700, 900, size=10)
    riser_linework(pb, 1700, 500, 2100, 860)
    views = detect_views(pb.build())
    assert sorted((v.title, v.scale.nts) for v in views) == [("PLUMBING PLAN", False), ("WATER RISER DIAGRAM", True)]


def test_keyword_text_without_cues_is_not_a_view():
    pb = PageBuilder()
    pb.right_title_block("P1.1", ["PLUMBING PLAN"])
    plan_linework(pb, 100, 100, 1500, 1200)
    pb.view_title(100, 1240, "1", "PLUMBING PLAN", QUARTER)
    pb.text("SEE ENLARGED PLAN 2/P2.1", 600, 500, size=8)
    pb.text("RISER", 900, 300, size=8)
    pb.text("KEY PLAN", 1600, 1500, size=14)
    views = detect_views(pb.build())
    assert [v.title for v in views] == ["PLUMBING PLAN"]


def test_riser_in_notch_of_l_shaped_plan_is_listed_first():
    pb = PageBuilder()
    pb.right_title_block("P1.0A", ["PLUMBING PLAN"])
    pb.polyline([(100, 100), (800, 100), (800, 900), (2000, 900), (2000, 1300), (100, 1300), (100, 100)], width=0.7)
    for x in range(200, 800, 150):
        pb.line(x, 100, x, 1300, width=0.35)
    for x in range(900, 2000, 200):
        pb.line(x, 900, x, 1300, width=0.35)
    pb.view_title(100, 1340, "1", "PLUMBING PLAN", QUARTER)
    riser_linework(pb, 1200, 150, 1700, 700)
    pb.view_title(1200, 740, "2", "WATER RISER DIAGRAM", "SCALE: NONE")
    views = detect_views(pb.build())
    assert [v.number for v in views] == ["2", "1"]
    riser, plan = views
    assert _iou(riser.bbox, (1200, 150, 1700, 700)) > 0.85
    assert _contains(plan.bbox, (100, 100, 2000, 1300))
    # the first view containing a riser point is the riser
    p = (1450, 400)
    first = next(v for v in views if v.bbox[0] <= p[0] <= v.bbox[2] and v.bbox[1] <= p[1] <= v.bbox[3])
    assert first.kind == "riser"


def test_north_arrow_and_note_boxes_do_not_inflate_views():
    page_b = PageBuilder()
    da = page_b.right_title_block("P1.0A", ["PLUMBING PLAN"])
    k = len(page_b.segments)
    plan_linework(page_b, 100, 100, 1300, 1150)
    plan_box = _drawn_extent(page_b, k)
    page_b.view_title(100, 1190, "1", "PLUMBING PLAN", QUARTER, north=True, underline_extra=36.0)
    k = len(page_b.segments)
    riser_linework(page_b, 1600, 300, 2000, 900)
    riser_box = _drawn_extent(page_b, k)
    page_b.view_title(1600, 940, "2", "WATER RISER DIAGRAM", "SCALE: NONE")
    # boxed contractor note in the drawing area's bottom-right corner, near the riser
    bx0, by0, bx1, by1 = da[2] - 330, da[3] - 76, da[2] - 14, da[3] - 12
    page_b.rect(bx0, by0, bx1, by1)
    page_b.text("NOTE TO CONTRACTORS", bx0 + 6, by0 + 6, size=9)
    for i in range(4):
        page_b.text("ALL SUBCONTRACTORS SHALL RECEIVE A COMPLETE SET OF DOCUMENTS", bx0 + 6, by0 + 20 + 9 * i, size=5)
    views = {v.number: v for v in detect_views(page_b.build())}
    assert _iou(views["1"].bbox, plan_box) > 0.95
    assert _iou(views["2"].bbox, riser_box) > 0.85


def _schedule_table(pb: PageBuilder, x0: float, y0: float, title: str, rows: int = 8, cols: int = 6) -> None:
    pb.text(title, x0, y0 - 16, size=9)
    pb.line(x0, y0 - 3, x0 + 150, y0 - 3)
    for r in range(rows + 1):
        pb.line(x0, y0 + r * 14, x0 + cols * 60, y0 + r * 14, width=0.35)
    for c in range(cols + 1):
        pb.line(x0 + c * 60, y0, x0 + c * 60, y0 + rows * 14, width=0.35)
    for r in range(rows):
        for c in range(cols):
            pb.text(["WH-1", "A.O. SMITH", "50 GAL", '3/4"', "120V", "GAS"][c], x0 + c * 60 + 4, y0 + r * 14 + 4, size=6)


def test_schedule_tables_next_to_details_stay_out_of_views():
    pb = PageBuilder()
    pb.right_title_block("P2.0", ["PLUMBING SCHEDULES", "AND DETAILS"])
    truth = {}
    for k, t in enumerate(["ELECTRIC WATER HEATER", "SMALL EXPANSION TANK"]):
        x = 100 + 420 * k
        n0 = len(pb.segments)
        riser_linework(pb, x, 120, x + 300, 500)
        truth[str(k + 1)] = _drawn_extent(pb, n0)
        pb.view_title(x, 540, str(k + 1), t, "NO SCALE")
    _schedule_table(pb, 840, 160, "WATER HEATER SCHEDULE")  # 35 pt from detail 2
    _schedule_table(pb, 840, 380, "EXPANSION TANK SCHEDULE", rows=4)
    views = {v.number: v for v in detect_views(pb.build())}
    assert set(views) == {"1", "2"}
    for no, v in views.items():
        assert _iou(v.bbox, truth[no]) > 0.85, (no, v.bbox)
        assert v.scale.nts and v.kind == "other"


def test_overlapping_boxes_are_cut_back():
    """A plan whose stray linework reaches under a neighbouring view gets trimmed."""
    pb = PageBuilder()
    pb.right_title_block("P1.0A", ["PLUMBING PLAN"])
    plan_linework(pb, 100, 100, 1300, 1200, rooms=8)
    for k in range(12):  # dense plan
        pb.line(100, 150 + 80 * k, 1300, 150 + 80 * k, width=0.25)
    pb.line(1300, 600, 1650, 600, width=0.25)  # one long stray line into the riser area
    pb.view_title(100, 1240, "1", "PLUMBING PLAN", QUARTER)
    riser_linework(pb, 1500, 300, 1900, 900)
    pb.view_title(1500, 940, "2", "WATER RISER DIAGRAM", "SCALE: NONE")
    views = {v.number: v for v in detect_views(pb.build())}
    a, b = views["1"].bbox, views["2"].bbox
    assert sv._inter_area(a, b) <= 0.15 * min(sv._area(a), sv._area(b))


# ------------------------------------------------------------------ half-size sets

def _half_size_plan(dims_ppf: float | None, note: str = QUARTER) -> PageData:
    pb = PageBuilder(*HALF_11X17)
    pb.right_title_block("P1.0A", ["PLUMBING PLAN"], strip_w=150, number_size=20, title_size=9, project=False)
    plan_linework(pb, 80, 150, 800, 600)
    pb.view_title(80, 640, "1", "PLUMBING PLAN", note, size=9, scale_size=6)
    if dims_ppf:
        x = 80.0
        for ft in (24, 10, 16, 20):
            pb.dimension(x, 110, x + ft * dims_ppf, 110, f"{ft}'-0\"")
            x += ft * dims_ppf + 12
    return pb.build()


def test_half_size_page_without_dimensions_warns():
    views = detect_views(_half_size_plan(None))
    s = views[0].scale
    assert s.pts_per_ft == pytest.approx(18.0)
    assert s.warning == ("This page is 11x17, which is often a half-size print. Check the scale by "
                         "calibrating a known dimension.")
    assert s.confidence <= 0.6
    assert primary_scale(views, None).warning == s.warning


def test_half_size_page_dimensions_override_the_note():
    s = detect_views(_half_size_plan(9.0))[0].scale
    assert s.pts_per_ft == pytest.approx(9.0)
    assert s.source == "measured" and s.text == '1/4" = 1\'-0"'
    assert s.warning == ('The scale note says 1/4" = 1\'-0", but the dimensions measure 1/8" = 1\'-0" '
                         "(a half-size print), so the measured scale is used. Check it by calibrating a known "
                         "dimension.")


def test_half_size_page_drawn_true_to_scale_has_no_warning():
    s = detect_views(_half_size_plan(18.0 * 0.5, note='SCALE: 1/8" = 1\'-0"'))[0].scale
    assert s.pts_per_ft == pytest.approx(9.0)
    assert s.warning is None
    assert s.confidence >= 0.97


def test_dimensions_disagreeing_by_another_factor():
    s = detect_views(_half_size_plan(13.5))[0].scale  # drawn at 3/16"
    assert s.pts_per_ft == pytest.approx(13.5) and s.source == "measured"
    assert s.warning == ('The scale note says 1/4" = 1\'-0", but the dimensions measure 3/16" = 1\'-0", so the '
                         "measured scale is used. Check it by calibrating a known dimension.")


def test_full_size_sheet_agreeing_dimensions_raise_confidence():
    pb = PageBuilder()
    pb.right_title_block("P1.0A", ["PLUMBING PLAN"])
    plan_linework(pb, 100, 200, 1500, 1200)
    pb.view_title(100, 1240, "1", "PLUMBING PLAN", QUARTER)
    x = 100.0
    for ft in (24, 10, 16, 20):
        pb.dimension(x, 150, x + ft * 18, 150, f"{ft}'-0\"")
        x += ft * 18 + 12
    s = detect_views(pb.build())[0].scale
    assert s.pts_per_ft == pytest.approx(18.0) and s.confidence >= 0.97 and s.warning is None


# ------------------------------------------------------------------ primary_scale

def _v(i, kind, bbox, scale) -> View:
    return View(id=i, bbox=bbox, title=None, kind=kind, scale=scale)


def test_primary_scale_rules():
    s18 = ScaleInfo(pts_per_ft=18.0, text='1/4" = 1\'-0"', source="text", confidence=0.95)
    s36 = ScaleInfo(pts_per_ft=36.0, text='1/2" = 1\'-0"', source="text", confidence=0.95)
    s9 = ScaleInfo(pts_per_ft=9.0, text='1/8" = 1\'-0"', source="text", confidence=0.95)
    nts = ScaleInfo(nts=True, text="NTS", source="text", confidence=0.95)
    # largest plan wins even if a detail is larger
    views = [_v(0, "plan", (0, 0, 100, 100), s36), _v(1, "plan", (0, 0, 500, 500), s18),
             _v(2, "detail", (0, 0, 900, 900), s9)]
    assert primary_scale(views, None).pts_per_ft == 18.0
    # no plan: most common scale among scaled views
    views = [_v(0, "detail", (0, 0, 10, 10), s36), _v(1, "detail", (0, 0, 20, 20), s36),
             _v(2, "other", (0, 0, 900, 900), s9)]
    assert primary_scale(views, None).pts_per_ft == 36.0
    # only NTS
    assert primary_scale([_v(0, "riser", (0, 0, 10, 10), nts)], None).nts
    # nothing at all
    assert primary_scale([], None) == ScaleInfo(source="none")
    # returns a copy
    out = primary_scale([_v(0, "plan", (0, 0, 10, 10), s18)], None)
    out.pts_per_ft = 1.0
    assert s18.pts_per_ft == 18.0


def test_primary_scale_page_fallback_with_half_size_warning():
    pb = PageBuilder(*HALF_11X17)
    pb.text('SCALE: 1/4" = 1\'-0"', 1100, 700, size=6)
    s = primary_scale([], pb.build())
    assert s.pts_per_ft == 18.0 and "11x17" in (s.warning or "")


# ------------------------------------------------------------------ robustness

def test_raster_page_has_no_views():
    page = PageData(index=0, width=1224, height=792, rotation=0, has_vector=False, is_raster=True,
                    image="", image_dpi=150, thumb="")
    assert detect_views(page) == []
    assert primary_scale([], page) == ScaleInfo(source="none")


def test_detect_views_survives_junk():
    rng = random.Random(3)
    pb = PageBuilder(1224, 792)
    for i in range(400):
        txt = rng.choice(['SCALE: 1/4" = 1\'-0"', "PLAN", "1", "NTS", "24'-0\"", "RISER DIAGRAM", "", "½”"])
        x, y = rng.uniform(-50, 1300), rng.uniform(-50, 850)
        pb.texts.append(TextSpan(id=i, text=txt, bbox=(x, y, x + rng.uniform(-5, 80), y + rng.uniform(-5, 15)),
                                 size=rng.choice([0, 6, 12, float("nan"), -1]), angle=rng.choice([0, 90, 45, 1e12])))
    for i in range(2000):
        x, y = rng.uniform(-50, 1300), rng.uniform(-50, 850)
        pb.segments.append(Segment(id=i, x1=x, y1=y, x2=rng.choice([x, x + rng.uniform(-60, 60), float("inf")]),
                                   y2=rng.choice([y, y + rng.uniform(-60, 60), float("nan")]),
                                   style="", path_id=0, curve=rng.random() < 0.1))
    views = detect_views(pb.build())
    assert isinstance(views, list)
    for v in views:
        assert all(math.isfinite(c) for c in v.bbox)
    primary_scale(views, pb.build())


def test_detect_views_swallows_internal_errors(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(sv._ViewDetector, "run", boom)
    page, _ = _plan_and_two_risers()
    assert detect_views(page) == []


def test_zero_size_page():
    page = PageData(index=0, width=0, height=0, rotation=0, has_vector=False, is_raster=False,
                    image="", image_dpi=150, thumb="", texts=[TextSpan(0, "PLAN", (0, 0, 0, 0), 8, 0)])
    assert detect_views(page) == []


def test_large_sheet_is_fast():
    rng = random.Random(5)
    page, _ = _plan_and_two_risers()
    segs = list(page.segments)
    texts = list(page.texts)
    for _ in range(100_000):
        x, y = rng.uniform(110, 1490), rng.uniform(110, 1190)
        a = rng.choice([0.0, math.pi / 2, math.pi / 4])
        L = rng.uniform(2, 30)
        segs.append(Segment(id=len(segs), x1=x, y1=y, x2=x + L * math.cos(a), y2=y + L * math.sin(a),
                            style="w0.25|#000000||", path_id=0))
    for _ in range(10_000):
        x, y = rng.uniform(110, 1490), rng.uniform(110, 1190)
        t = rng.choice(['2"V', "WC", '3/4"CW', '4"S', "TOILET", "12'-0\""])
        texts.append(TextSpan(id=len(texts), text=t, bbox=(x, y, x + 4 * len(t), y + 7), size=7.0, angle=0.0))
    page.segments, page.texts = segs, texts
    t0 = time.perf_counter()
    views = detect_views(page)
    elapsed = time.perf_counter() - t0
    assert len(views) == 3
    assert elapsed < budget(10.0), elapsed


@pytest.mark.skipif(not SAMPLE.exists(), reason="client sample not present")
def test_client_raster_set_has_no_views():
    pdf_extract = pytest.importorskip("app.pipeline.pdf_extract")
    doc = pdf_extract.open_pdf(str(SAMPLE))
    try:
        for i, pg in enumerate(doc):
            page = pdf_extract.extract_page(pg, i)
            views = detect_views(page)
            assert views == []
            assert primary_scale(views, page) == ScaleInfo(source="none")
    finally:
        doc.close()


# =============================================================================
# Generated synthetic sets (tests/fixtures/generated, built by tests/fixtures/synth)
# =============================================================================

GENERATED = generated_pages()


def _norm(t):
    return " ".join((t or "").upper().split())


def _coverage(outer: BBox, inner: BBox) -> float:
    return sv._inter_area(outer, inner) / max(sv._area(inner), 1e-9)


@pytest.mark.skipif(not GENERATED, reason="no generated synthetic sets")
@pytest.mark.parametrize("pdf,index,truth", GENERATED, ids=[f"{p.stem}-p{i}" for p, i, _ in GENERATED])
def test_generated_view_scales_match_truth(pdf, index, truth):
    page = extract_generated_page(pdf, index)
    views = detect_views(page)
    primary = primary_scale(views, page)
    if not has_text_layer(truth):
        for v in views:
            assert all(math.isfinite(c) for c in v.bbox)
        if page.is_raster:
            assert views == [] and primary.source == "none"
        return
    if any(t.text.strip().upper() == "TBD" for t in page.texts) and _norm(truth["title"]) != "TBD":
        pytest.skip("generator placeholder sheet (title not drawn yet)")
    for tv in truth["views"]:
        match = next((v for v in views if _norm(v.title) == _norm(tv["title"])), None)
        if match is None and tv.get("number"):
            match = next((v for v in views if v.number == str(tv["number"])), None)
        assert match is not None, f"view {tv['title']!r} not found in {[v.title for v in views]}"
        if tv["nts"]:
            assert match.scale.pts_per_ft is None and match.scale.nts
        else:
            got, want = match.scale.pts_per_ft, tv["pts_per_ft"]
            half_flagged = bool(match.scale.warning) and "half-size" in match.scale.warning
            assert got is not None
            assert got == pytest.approx(want, rel=0.01) or (half_flagged and got == pytest.approx(2 * want, rel=0.01))
        if tv["kind"] in ("plan", "riser"):
            assert match.kind == tv["kind"]
        else:
            assert match.kind in ("detail", "other")
        assert _coverage(match.bbox, tuple(tv["bbox"])) >= 0.85, (match.bbox, tv["bbox"])


# =============================================================================
# Through the real extractor (PDF engine -> pdf_extract -> scale_views)
# =============================================================================

def test_real_pdf_through_extractor_including_rotated_page(tmp_path):
    pdf_extract = pytest.importorskip("app.pipeline.pdf_extract")
    from app.pipeline.sheet_meta import analyze_sheet_meta

    path = tmp_path / "sheet.pdf"
    write_vector_pdf(path, rotations=(0, 90))
    doc = pdf_extract.open_pdf(str(path))
    try:
        results = []
        for i, pg in enumerate(doc):
            page = pdf_extract.extract_page(pg, i)
            meta = analyze_sheet_meta(page)
            views = detect_views(page)
            results.append((meta, views))
            assert (meta.sheet_number, meta.title, meta.sheet_type) == ("P1.0A", "PLUMBING PLAN", "plan")
            by_no = {v.number: v for v in views}
            assert set(by_no) == {"1", "2"}
            plan, riser = by_no["1"], by_no["2"]
            assert plan.kind == "plan" and riser.kind == "riser" and riser.scale.nts
            assert plan.scale.pts_per_ft == pytest.approx(9.0, rel=0.01)
            assert "a half-size print" in (plan.scale.warning or "")
            assert _contains(plan.bbox, (60, 60, 700, 500), tol=2.0)
            assert _contains(riser.bbox, (820, 100, 980, 450), tol=2.0)
        # display space makes the rotated page identical
        (_, v0), (_, v1) = results
        assert len(v0) == len(v1)
        assert all(_iou(a.bbox, b.bbox) > 0.98 for a, b in zip(v0, v1))
    finally:
        doc.close()


@pytest.mark.parametrize(
    "title, kind",
    [
        ("PLUMBING PLAN - SECTION A", "plan"),
        ("FLOOR PLAN SECTION", "plan"),
        ("LEVEL 2 PLUMBING PLAN - SECTION B", "plan"),
        ("ENLARGED PLAN AND ELEVATION", "plan"),
        ("PARTIAL PLANS - SECTIONS 1-3", "plan"),
        ("SECTION A-A", "detail"),
        ("WALL SECTION", "detail"),
        ("TYPICAL DETAILS", "detail"),
        ("DETAIL 3", "detail"),
        ("SHOWER PAN PLAN DETAIL", "detail"),
        ("PLUMBING ELEVATION", "detail"),
        ("WASTE AND VENT RISER DIAGRAM", "riser"),
        ("ONE-LINE DIAGRAM", "other"),
        ("KEYED NOTES", "other"),
        (None, "other"),
    ],
)
def test_view_kind_only_standalone_sections_and_details_are_details(title, kind):
    assert sv._view_kind(title) == kind


def test_scanned_half_size_warning_only_for_half_size_formats():
    w = sv.scanned_half_size_warning(17 * 72, 11 * 72)
    assert w is not None and w.startswith("This scanned sheet is 11x17") and "Calibrate" in w
    assert sv.scanned_half_size_warning(12 * 72, 18 * 72).startswith("This scanned sheet is 12x18")
    assert sv.scanned_half_size_warning(36 * 72, 24 * 72) is None  # full-size ARCH D


# =============================================================================
# Print reduction from the drawn paper outline (a sheet printed fit to smaller paper)
# =============================================================================

def _arc(pb: PageBuilder, cx: float, cy: float, r: float, a0: float = 0.0, sweep: float = 90.0, n: int = 8,
         width: float = 0.25) -> None:
    """A stroked arc as one path of ``n`` flattened curve segments (like a door swing)."""
    from app.pipeline.types import VPath

    key = pb._style(width)
    pid = len(pb.paths)
    pts = [(cx + r * math.cos(math.radians(a0 + sweep * k / n)), cy - r * math.sin(math.radians(a0 + sweep * k / n)))
           for k in range(n + 1)]
    ids = []
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        ids.append(len(pb.segments))
        pb.segments.append(Segment(id=len(pb.segments), x1=x1, y1=y1, x2=x2, y2=y2, style=key, path_id=pid, curve=True))
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    pb.paths.append(VPath(id=pid, bbox=(min(xs), min(ys), max(xs), max(ys)), style=key, fill=None, closed=False,
                          seg_ids=ids, n_curves=n, seqno=pid))


def _fitted_print(sheet_in: tuple[float, float] = (42.0, 30.0), note: str = 'SCALE: 1/4" = 1\'-0"',
                  label_size: float = 3.2, door_ft: float | None = 3.0, outline: bool = True,
                  page: tuple[float, float] = HALF_11X17, shift: float = 0.0,
                  inset: float = 0.0, titled: bool = True) -> tuple[PageData, float]:
    """A plan drawn on a ``sheet_in`` sheet and printed fit to ``page``, centred (``shift``
    moves it off centre), ``inset`` pt inside the page edges: the paper outline, a border with
    a right title strip, a plan with many short labels, door swings of ``door_ft`` and a 1/4"
    scale note under a view title (``titled``) or, without one, in the title strip. Returns the
    page and the reduction factor."""
    W, H = page
    k = min((W - 2 * inset) / (sheet_in[0] * 72.0), (H - 2 * inset) / (sheet_in[1] * 72.0))
    fw, fh = sheet_in[0] * 72.0 * k, sheet_in[1] * 72.0 * k
    x0, y0 = (W - fw) / 2.0 + shift, (H - fh) / 2.0
    pb = PageBuilder(W, H)
    if outline:
        pb.rect(x0, y0, x0 + fw, y0 + fh, width=0.25)
    m = 0.03 * fh
    bx0, by0, bx1, by1 = x0 + m, y0 + m, x0 + fw - m, y0 + fh - m
    pb.rect(bx0, by0, bx1, by1, width=1.0)
    sx = bx1 - 0.12 * fw
    pb.line(sx, by0, sx, by1, width=1.0)
    pb.text("P1.0A", sx + 10, by1 - 40, size=12)
    pb.text("PLUMBING PLAN", sx + 6, by1 - 70, size=5)
    plan_linework(pb, bx0 + 30, by0 + 40, sx - 200, by1 - 120)
    for i in range(40):
        pb.text(f'{(i % 3) + 1}"CW', bx0 + 40 + 18 * (i % 20), by0 + 60 + 40 * (i // 20), size=label_size)
    if door_ft:
        ppf = 18.0 * k
        for i in range(5):
            _arc(pb, bx0 + 60 + 70 * i, by1 - 160, door_ft * ppf)
    if titled:
        pb.view_title(bx0 + 30, by1 - 100, "1", "PLUMBING PLAN", note, size=6, scale_size=4)
    else:
        pb.text(note, sx + 6, by1 - 85, size=4)
    return pb.build(), k


@pytest.mark.parametrize("w,h,name,k", [
    (1108.8, 792.0, "ARCH E1", 11.0 / 30.0),   # the client's set: 30 x 42 on 11 x 17
    (1188.0, 792.0, "ARCH D", 11.0 / 24.0),
    (1056.0, 792.0, "ARCH E", 11.0 / 36.0),
    (792.0, 1108.8, "ARCH E1", 11.0 / 30.0),   # portrait reads the same
    (1182.3, 836.0, "ISO A1", 836.0 / (594 / 25.4 * 72)),
])
def test_paper_outline_names_the_sheet_and_the_factor(w, h, name, k):
    paper, factor = sv.paper_for_frame(w, h, cap=6.75 * k)  # 3/32" lettering on the original
    assert paper.name == name and factor == pytest.approx(k, rel=1e-3)


def test_paper_outline_of_no_standard_shape_is_ignored():
    assert sv.paper_for_frame(1000.0, 792.0, cap=2.4) is None  # aspect 1.263


def test_lettering_picks_the_size_within_a_family():
    # 11 x 17 is ANSI B full size or ANSI D at half size: small lettering means half size
    assert sv.paper_for_frame(1224.0, 792.0, cap=2.4)[0].name == "ANSI D"
    assert sv.paper_for_frame(1224.0, 792.0, cap=6.5)[0].name == "ANSI B"
    assert sv.paper_for_frame(1224.0, 792.0, cap=None) is None  # several sizes, nothing to choose with


def test_lettering_ratio_is_a_continuous_estimate():
    assert sv.lettering_ratio(2.48, 11 / 30) == pytest.approx(1.0, abs=0.01)
    assert sv.lettering_ratio(None, 0.5) is None


def test_fitted_print_outline_is_found_and_border_alone_is_not():
    page, k = _fitted_print()
    xy, _ = sv.page_segments(page)
    frame = sv._paper_frame(xy, page.width, page.height)
    assert frame is not None and frame[1] == pytest.approx(0.0) and frame[3] == pytest.approx(792.0)
    assert (frame[2] - frame[0]) == pytest.approx(42 * 72 * k)
    page, _ = _fitted_print(outline=False)  # only the border (margins all round): not a paper outline
    xy, _ = sv.page_segments(page)
    assert sv._paper_frame(xy, page.width, page.height) is None
    page, _ = _fitted_print(shift=60.0)  # off centre: not a fitted print
    xy, _ = sv.page_segments(page)
    assert sv._paper_frame(xy, page.width, page.height) is None


def test_fitted_print_corrects_the_scale_with_a_warning():
    page, k = _fitted_print()
    s = detect_views(page)[0].scale
    assert s.pts_per_ft == pytest.approx(18.0 * k, rel=1e-3)
    assert s.source == "inferred" and s.confidence == pytest.approx(0.9)
    assert s.text == '1/4" = 1\'-0"'
    assert s.warning.startswith("This 11 × 17 sheet is a 30 × 42 (ARCH E1) drawing printed to fit the page "
                                "(reduced to 0.367)")
    assert "The lettering height and the door swings agree." in s.warning


@pytest.mark.parametrize("sheet_in,k", [((36.0, 24.0), 11 / 24), ((48.0, 36.0), 11 / 36)])
def test_other_fitted_prints(sheet_in, k):
    page, _ = _fitted_print(sheet_in, label_size=3.2 * k / (11 / 30))
    assert detect_views(page)[0].scale.pts_per_ft == pytest.approx(18.0 * k, rel=1e-3)


@pytest.mark.parametrize("sheet_in,margin_in", [((42.0, 30.0), 0.5), ((42.0, 30.0), 0.9), ((44.0, 34.0), 0.5),
                                                ((24.0, 18.0), 0.4)])
def test_full_size_sheet_with_a_centred_border_is_not_a_fitted_print(sheet_in, margin_in):
    # a border drawn on the sheet keeps a margin all round; its shape can be another sheet's
    # (30 x 42 with 0.5" margins is ISO A0's shape, 34 x 44 with 0.5" x 1" ARCH E's), but the
    # page is the sheet and the printed scale holds
    W, H = sheet_in[0] * 72.0, sheet_in[1] * 72.0
    for mx, my in ((margin_in, margin_in), (margin_in, 2 * margin_in), (2 * margin_in, margin_in)):
        x0, y0 = mx * 72.0, my * 72.0
        xy = np.array([[x0, y0, W - x0, y0], [W - x0, y0, W - x0, H - y0], [W - x0, H - y0, x0, H - y0],
                       [x0, H - y0, x0, y0]])
        assert sv._paper_frame(xy, W, H) is None, (mx, my)
    page, _ = _fitted_print(sheet_in, page=(W, H), outline=False, label_size=8.7)  # 0.9" border, full-size text
    s = detect_views(page)[0].scale
    assert s.pts_per_ft == pytest.approx(18.0) and "printed to fit" not in (s.warning or "")


def test_half_size_print_without_an_outline_keeps_the_half_size_rule():
    page, _ = _fitted_print(sheet_in=(34.0, 22.0), label_size=2.9, door_ft=None)  # fills the page: page = sheet
    s = detect_views(page)[0].scale
    assert s.pts_per_ft == pytest.approx(9.0) and s.warning.startswith("Lengths here are provisional")
    assert s.needs_calibration and s.printed_pts_per_ft == pytest.approx(18.0)


@pytest.mark.parametrize("label_size,flagged", [(2.9, True), (6.0, False)])
def test_half_size_print_without_view_titles_follows_the_same_rule(label_size, flagged):
    # no view title: one view over the drawing area takes the title strip's scale note; with
    # small lettering, no outline and no dimensions its print size is not known either
    page, _ = _fitted_print(sheet_in=(34.0, 22.0), label_size=label_size, door_ft=None, titled=False)
    views = detect_views(page)
    assert len(views) == 1 and views[0].title is None
    s = views[0].scale
    assert s.text == '1/4" = 1\'-0"' and s.needs_calibration is flagged
    if flagged:
        assert s.pts_per_ft == pytest.approx(9.0) and s.warning.startswith("Lengths here are provisional")
        assert s.printed_pts_per_ft == pytest.approx(18.0) and any(o["factor"] == 0.5 for o in s.print_sizes)
    else:  # full-size lettering: the printed scale holds (with the soft half-size check)
        assert s.pts_per_ft == pytest.approx(18.0) and not s.printed_pts_per_ft


def test_door_swings_read_at_another_factor_flag_the_scale():
    # outline says 30 x 42 (0.367), but the doors are drawn 3'-0" at half size
    page, k = _fitted_print(door_ft=3.0 * 0.5 / (11 / 30))
    s = detect_views(page)[0].scale
    assert s.pts_per_ft == pytest.approx(18.0 * k, rel=1e-3)
    assert s.confidence <= 0.35 and "door swings read 3'-0\" only at 0.500" in s.warning
    assert s.needs_calibration and s.printed_pts_per_ft == pytest.approx(18.0)
    assert any(o["factor"] == 0.5 for o in s.print_sizes)


@pytest.mark.parametrize("inset,label_size,door_ft,flagged", [
    (8.0, 5.4, None, True),    # just inside the edge, lettering 1.6x CAD size, no doors: unconfirmed
    (8.0, 3.2, None, False),   # ... the lettering agrees
    (8.0, 5.4, 3.0, False),    # ... the door swings agree
    (0.0, 5.4, None, False),   # flush with the page edge: printed fit to the page
])
def test_an_outline_just_inside_the_edge_needs_a_check(inset, label_size, door_ft, flagged):
    # a full-size sheet's own border within 0.2" of the page edge looks like a fitted print's
    # outline: the reduction is kept, but unconfirmed it is provisional
    page, k = _fitted_print(inset=inset, label_size=label_size, door_ft=door_ft)
    s = detect_views(page)[0].scale
    assert s.pts_per_ft == pytest.approx(18.0 * k, rel=1e-3) and "ARCH E1" in (s.warning or "")
    assert s.needs_calibration is flagged
    if flagged:
        assert "sits just inside the page edge" in s.warning and s.printed_pts_per_ft == pytest.approx(18.0)


def test_lettering_far_from_the_outline_factor_rules_it_out():
    page, _ = _fitted_print(label_size=12.0, door_ft=None)  # full-size lettering on a "0.367" print
    s = detect_views(page)[0].scale
    assert "ARCH E1" not in (s.warning or "") and s.pts_per_ft == pytest.approx(18.0)


def test_door_radii_and_reading():
    arcs = np.array([[0, 0, 14.85], [10, 0, 14.9], [20, 0, 14.8], [30, 0, 6.0], [40, 0, 30.0]])
    radii = sv.door_radii(arcs)
    assert radii == [(pytest.approx(14.85), 3)]
    assert sv.door_reading(radii, 4.95) == pytest.approx(3.0, abs=0.01)
    assert sv.door_radii(arcs, region=(100, 100, 200, 200)) == []


def test_quarter_arcs_are_found_and_other_curves_are_not():
    pb = PageBuilder(*HALF_11X17)
    _arc(pb, 100, 100, 15.0)
    _arc(pb, 200, 100, 15.0, sweep=180.0, n=12)  # half circle
    _arc(pb, 300, 100, 15.0, sweep=30.0, n=4)
    arcs = sv._quarter_arcs(pb.build())
    assert len(arcs) == 1 and arcs[0][2] == pytest.approx(15.0, rel=1e-3)


# =============================================================================
# Matchlines
# =============================================================================

def _matchline_page(label: str = "MATCHLINE", far: float = 40.0, side: str = "right",
                    text_angle: float = 90.0) -> PageData:
    """A plan whose building continues past a heavy rule labelled ``label``; ``far`` points
    of it are drawn beyond the line."""
    pb = PageBuilder()
    pb.right_title_block("P1.0A", ["PLUMBING PLAN"])
    if side == "right":
        x0, xm = 150.0, 1300.0
        plan_linework(pb, x0, 200, xm + far, 1100)
    else:
        xm = 400.0
        plan_linework(pb, xm - far, 200, 1700, 1100)
    pb.line(xm, 160, xm, 1140, width=1.4)
    pb.text(label, xm - 14 if side == "right" else xm + 2, 160, size=12, angle=text_angle)
    pb.view_title(150, 1240, "1", "PLUMBING PLAN", QUARTER)
    return pb.build()


def test_matchline_strip_becomes_a_reference_view():
    views = detect_views(_matchline_page())
    strip = next(v for v in views if v.reference)
    plan = next(v for v in views if v.title == "PLUMBING PLAN")
    assert strip.reference["kind"] == "matchline" and strip.reference["sheet"] is None
    assert strip.bbox[0] == pytest.approx(1300.0, abs=1.0) and 1338 <= strip.bbox[2] <= 1360
    assert views.index(strip) < views.index(plan)  # found first for points inside it
    assert plan.id == 0 and strip.id == 1  # the plan keeps its number
    assert strip.scale.pts_per_ft == plan.scale.pts_per_ft


def test_matchline_side_away_from_the_bulk_and_the_named_sheet():
    views = detect_views(_matchline_page("MATCH LINE - SEE SHEET P1.0B", side="left"))
    strip = next(v for v in views if v.reference)
    assert strip.reference["sheet"] == "P1.0B"
    assert strip.bbox[2] == pytest.approx(400.0, abs=1.0) and 345 <= strip.bbox[0] <= 360


def test_plan_drawn_far_past_its_matchline_has_no_strip():
    # an overall plan with the split marked: both sides drawn here
    assert not any(v.reference for v in detect_views(_matchline_page(far=900.0)))


def test_text_about_matching_is_not_a_matchline():
    assert not any(v.reference for v in detect_views(_matchline_page("PAINT TO MATCH ADJACENT SURFACES")))


# =============================================================================
# Print sizes to pick when the print size is not known
# =============================================================================

def test_print_size_options_for_an_11x17_page():
    opts = sv.print_size_options(17 * 72.0, 11 * 72.0)
    assert [o["label"] for o in opts] == [
        "Full size (11 × 17)", "Half size (22 × 34)", "24 × 36 (ARCH D) fitted to the page",
        "30 × 42 (ARCH E1) fitted to the page", "34 × 44 (ANSI E) fitted to the page",
        "36 × 48 (ARCH E) fitted to the page"]
    assert [o["factor"] for o in opts] == [1.0, 0.5, 0.4583, 0.3667, 0.3235, 0.3056]


def test_print_size_options_leave_out_sizes_that_read_the_same():
    # ISO A1 on 11 x 17 is within 3 % of ARCH D, ISO A0 of ANSI E: one choice each
    for w, h in ((17 * 72.0, 11 * 72.0), (11 * 72.0, 17 * 72.0), (18 * 72.0, 12 * 72.0), (36 * 72.0, 24 * 72.0)):
        f = [o["factor"] for o in sv.print_size_options(w, h)]
        assert f == sorted(f, reverse=True) and f[0] == 1.0 and 0.5 in f
        assert all(abs(a / b - 1) > 0.03 for a, b in zip(f, f[1:])), f
    assert sv.print_size_options(0, 0) == [] and sv.print_size_options("x", 3) == []  # type: ignore[arg-type]
