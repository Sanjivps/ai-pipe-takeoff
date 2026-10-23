"""Tests for app.pipeline.fixtures: tag finding, fixture counting, count-by-example."""
from __future__ import annotations

import json
import math
import time
from collections import Counter
from pathlib import Path
from typing import Optional

import numpy as np
import pytest

from app.pipeline import fixtures as fx
from app.pipeline.fixtures import (
    build_symbol_library,
    detect_fixtures,
    find_fixture_tags,
    find_similar,
    find_similar_scored,
    parse_multiplier,
    resolve_fixture_type,
)
from app.pipeline.types import (
    FixtureTag,
    FixtureTagInfo,
    Legend,
    LegendLineType,
    LegendSymbol,
    PageData,
    Segment,
    TextSpan,
    View,
    VPath,
)
from tests import pdf_testkit as kit
from tests.fixtures_helpers import (
    build_tag_sheet,
    tag_rounded,
    chiral_block,
    page_data_from_pdf,
    tag_circle,
    tag_oval,
    text_centered,
)
from tests.timing import budget

BACKEND = Path(__file__).resolve().parents[1]
SCAN_SET = BACKEND.parent / "samples" / "scan_set.pdf"


def _contains(outer, inner, tol=0.5) -> bool:
    return (
        outer[0] - tol <= inner[0] and outer[1] - tol <= inner[1] and outer[2] + tol >= inner[2] and outer[3] + tol >= inner[3]
    )


def _center(b):
    return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)


def _near(a, b, tol=1.0) -> bool:
    return all(abs(x - y) <= tol for x, y in zip(a, b))


# ----------------------------------------------------------------------------- vocabulary


@pytest.mark.parametrize(
    "text,n",
    [("TYP. 3", 3), ("TYP 3", 3), ("(TYP. OF 4)", 4), ("x3", 3), ("X 2", 2), ("3X", 3), ("(3)", 3),
     ("3 TOTAL", 3), ("(2 TOTAL)", 2), ("typ (5)", 5)],
)
def test_parse_multiplier(text, n):
    assert parse_multiplier(text) == n


@pytest.mark.parametrize("text", ["TYP", "(TYP)", "3", "WC", "", "x0", "(300)", '2"V'])
def test_parse_multiplier_rejects(text):
    assert parse_multiplier(text) is None


def test_resolve_fixture_type_vocabulary():
    assert resolve_fixture_type("WC") == "water_closet"
    assert resolve_fixture_type("WC-1") == "water_closet"
    assert resolve_fixture_type("wc1") == "water_closet"
    assert resolve_fixture_type("W.C.") == "water_closet"
    assert resolve_fixture_type("FCO") == "cleanout"
    assert resolve_fixture_type("EWC") == "drinking_fountain"
    assert resolve_fixture_type("HU-1") == "humidifier"
    assert resolve_fixture_type("L-2") == "lavatory"
    assert resolve_fixture_type("P-1") is None  # generic plumbing-fixture designation, not a pump
    assert resolve_fixture_type("RTU") is None


def test_resolve_fixture_type_schedule_and_abbreviations_first():
    legend = Legend(
        fixture_tags={
            "LV": FixtureTagInfo("LV", "sink", "BAR SINK"),
            "P-1": FixtureTagInfo("P-1", "water_closet", "WATER CLOSET, FLOOR MOUNTED"),
            "WC": FixtureTagInfo("WC", "water_closet"),
        },
        abbreviations={"WHA": "WALL HYDRANT TYPE A"},
    )
    assert resolve_fixture_type("LV", legend) == "sink"  # schedule beats the default vocabulary
    assert resolve_fixture_type("P-1", legend) == "water_closet"
    assert resolve_fixture_type("WC-3", legend) == "water_closet"  # suffix stripped to the schedule row
    assert resolve_fixture_type("WHA", legend) == "hose_bibb"  # via abbreviation meaning


# ----------------------------------------------------------------------------- tag sheet


@pytest.fixture(scope="module")
def sheet(tmp_path_factory):
    path = str(tmp_path_factory.mktemp("fixtures") / "tags.pdf")
    truth = build_tag_sheet(path)
    doc = kit.Document(path)
    pd = page_data_from_pdf(doc[0])
    doc.close()
    legend = Legend(symbols=[LegendSymbol("FLOOR DRAIN", truth.legend_fd_bbox, "floor_drain")], source_pages=[0])
    views = [
        View(1, truth.plan_bbox, "PLUMBING PLAN", "1", "plan"),
        View(2, truth.riser_bbox, "WASTE & VENT RISER DIAGRAM", "2", "riser"),
    ]
    return {"path": path, "truth": truth, "page": pd, "legend": legend, "views": views}


def test_find_fixture_tags_exact_set(sheet):
    tags = find_fixture_tags(sheet["page"])
    assert Counter(t.tag for t in tags) == Counter(sheet["truth"].tags)


def test_tag_details(sheet):
    tags = find_fixture_tags(sheet["page"])
    by = {}
    for t in tags:
        by.setdefault(t.tag, []).append(t)
    hu = by["HU-1"][0]
    assert hu.fixture_type == "humidifier" and len(hu.text_ids) == 2 and hu.raw == "HU 1"
    assert hu.enclosure_bbox is not None and _contains(hu.enclosure_bbox, hu.bbox)
    assert by["CO"][0].fixture_type == "cleanout"  # rotated 90 deg
    assert by["S"][0].fixture_type == "sink"  # single letter in a small circle
    assert by["WHA"][0].fixture_type is None  # unknown equipment tag: found, untyped
    assert by["WC-1"][0].fixture_type == "water_closet"
    for t in tags:
        assert t.enclosure_bbox is not None
        assert _contains(t.enclosure_bbox, t.bbox, tol=1.0)
        w, h = t.enclosure_bbox[2] - t.enclosure_bbox[0], t.enclosure_bbox[3] - t.enclosure_bbox[1]
        assert max(w, h) < 40  # proportionate to the text, never a room or a view


def test_tags_with_schedule(sheet):
    legend = Legend(fixture_tags={"LV": FixtureTagInfo("LV", "sink"), "WHA": FixtureTagInfo("WHA", "hose_bibb")})
    tags = find_fixture_tags(sheet["page"], legend)
    types = {t.tag: t.fixture_type for t in tags}
    assert types["LV"] == "sink" and types["WHA"] == "hose_bibb" and types["WC"] == "water_closet"


def test_unenclosed_schedule_tags(tmp_path):
    doc = kit.Document()
    page = doc.new_page(width=800, height=600)
    text_centered(page, 100, 100, "WC-1")  # isolated schedule tag
    text_centered(page, 200, 150, "LV-2")  # isolated but not in the schedule
    page.insert_text((100, 200), "SEE", fontsize=6, fontname="helv")  # schedule tag inside a sentence
    page.insert_text((114, 200), "WC-1", fontsize=6, fontname="helv")
    page.insert_text((132, 200), "FOR MOUNTING", fontsize=6, fontname="helv")
    page.insert_text((300, 300), "WC-1", fontsize=6, fontname="helv")  # followed by a long note span
    page.insert_text((318, 300), "SHALL BE WALL HUNG WITH CARRIER", fontsize=6, fontname="helv")
    text_centered(page, 300, 250, "(FD)")  # parenthesised tag text
    text_centered(page, 400, 350, "WC")  # bare short tag: needs an enclosure
    text_centered(page, 100, 400, "WC-1")  # the schedule's own row: MARK | TYPE | ...
    text_centered(page, 180, 400, "GAS")
    text_centered(page, 260, 400, "50")
    pd = page_data_from_pdf(page)
    legend = Legend(fixture_tags={"WC-1": FixtureTagInfo("WC-1", "water_closet")})
    tags = find_fixture_tags(pd, legend)
    assert sorted((t.tag, round(_center(t.bbox)[1])) for t in tags) == [("FD", 250), ("WC-1", 100)]
    assert all(t.enclosure_bbox is None for t in tags)
    assert [t.tag for t in find_fixture_tags(pd)] == ["FD"]  # without the schedule only '(FD)' remains


def test_stacked_tags_sharing_an_edge_keep_their_own_enclosures():
    doc = kit.Document()
    page = doc.new_page(width=200, height=200)
    page.draw_rect(kit.Rect(40, 40, 64, 51), width=0.5)
    page.draw_rect(kit.Rect(40, 51, 64, 62), width=0.5)
    text_centered(page, 52, 45.5, "WH")
    text_centered(page, 52, 56.5, "ET")
    tags = {t.tag: t for t in find_fixture_tags(page_data_from_pdf(page))}
    assert set(tags) == {"WH", "ET"}
    assert tags["WH"].enclosure_bbox[3] < 52 and tags["ET"].enclosure_bbox[1] > 50


def test_text_wipeouts_are_not_enclosures():
    doc = kit.Document()
    page = doc.new_page(width=200, height=200)
    for x, t in ((40, "V"), (80, "FD"), (120, "S")):
        page.draw_rect(kit.Rect(x - 6, 44, x + 6, 56), color=None, fill=(1, 1, 1))  # wipeout
        text_centered(page, x, 50, t)
    tag_oval(page, 160, 50, "WC")
    page.draw_rect(kit.Rect(154, 46, 166, 54), color=None, fill=(1, 1, 1))
    text_centered(page, 160, 50, "WC")
    pd = page_data_from_pdf(page)
    assert any(s.style.startswith("fill|#ffffff") for s in pd.segments)
    assert [t.tag for t in find_fixture_tags(pd)] == ["WC"]


def test_schedule_table_cells_are_not_tags():
    doc = kit.Document()
    page = doc.new_page(width=400, height=200)
    xs, ys = [40, 100, 160, 220], [40, 60, 80]
    for x in xs:
        page.draw_line((x, ys[0]), (x, ys[-1]), width=0.5)
    for y in ys:
        page.draw_line((xs[0], y), (xs[-1], y), width=0.5)
    for (x, y, t) in [(70, 50, "MARK"), (130, 50, "TYPE"), (70, 70, "WH"), (130, 70, "GAS"), (190, 70, "50")]:
        text_centered(page, x, y, t)
    # and the same with each cell drawn as its own rectangle
    for k, t in enumerate(["WC", "FLUSH VALVE"]):
        page.draw_rect(kit.Rect(40 + 60 * k, 120, 100 + 60 * k, 140), width=0.5)
        text_centered(page, 70 + 60 * k, 130, t)
    tag_rounded(page, 300, 130, "WH")  # a real rectangular tag
    tags = find_fixture_tags(page_data_from_pdf(page))
    assert [(t.tag, round(_center(t.bbox)[0])) for t in tags] == [("WH", 300)]


def test_duplicate_spans_are_merged():
    # CAD exports often emit 'bold' text twice at (almost) the same spot.
    spans = [TextSpan(0, "(WC)", (10, 10, 22, 17), 6.0, 0.0), TextSpan(1, "(WC)", (10.2, 10, 22.2, 17), 6.0, 0.0)]
    pd = PageData(0, 100, 100, 0, False, False, "", 0, "", texts=spans)
    assert len(find_fixture_tags(pd)) == 1
    doc = kit.Document()
    page = doc.new_page(width=200, height=200)
    tag_oval(page, 50, 50, "LV")
    text_centered(page, 50.2, 50, "LV")
    pd = page_data_from_pdf(page)
    # the PDF engine already reports an exact overprint once; either way one tag results
    assert len(pd.texts) in (1, 2) and [t.tag for t in find_fixture_tags(pd)] == ["LV"]
    assert len(detect_fixtures(pd, find_fixture_tags(pd), None, [])) == 1


# ----------------------------------------------------------------------------- detect_fixtures


def test_detect_fixtures_counts(sheet):
    pd, legend, views = sheet["page"], sheet["legend"], sheet["views"]
    tags = find_fixture_tags(pd, legend)
    fixtures = detect_fixtures(pd, tags, legend, views)
    assert Counter(f.type for f in fixtures) == Counter(sheet["truth"].plan_fixtures)
    riser = sheet["truth"].riser_bbox
    assert not any(_contains(riser, f.bbox) for f in fixtures), "riser tags must not be counted"
    assert all(f.view_id == 1 for f in fixtures)
    assert all(0 < f.confidence <= 1 for f in fixtures)


def test_detect_fixtures_leader_points_to_symbol(sheet):
    pd = sheet["page"]
    fixtures = detect_fixtures(pd, find_fixture_tags(pd), None, sheet["views"])
    t = sheet["truth"].toilet_bbox
    hits = [f for f in fixtures if f.type == "water_closet" and _near(f.bbox, (t.x0, t.y0, t.x1, t.y1), 1.0)]
    assert len(hits) == 1 and hits[0].tag == "WC" and hits[0].source == "tag"


def test_leader_stopping_short_of_the_symbol():
    from tests.fixtures_helpers import toilet

    doc = kit.Document()
    page = doc.new_page(width=400, height=300)
    t = toilet(page, 200, 100)  # tank 200..227 x 100..110, bowl ellipse below
    tag_oval(page, 120, 150, "WC")
    page.draw_line((129.8, 150), (198.0, 128.0), width=0.35)  # stops short of the bowl's bbox
    pd = page_data_from_pdf(page)
    out = detect_fixtures(pd, find_fixture_tags(pd), None, [])
    assert len(out) == 1 and _near(out[0].bbox, (t.x0, t.y0, t.x1, t.y1), 1.0), out


def test_detect_fixtures_multipliers(sheet):
    pd = sheet["page"]
    fixtures = detect_fixtures(pd, find_fixture_tags(pd), None, sheet["views"])
    groups = Counter((f.tag, f.bbox) for f in fixtures)
    multiplied = sorted((tag, n) for (tag, _), n in groups.items() if n > 1)
    assert multiplied == [("FD", 2), ("LV", 3), ("MS", 3), ("UR", 2)]
    single = [f for f in fixtures if groups[(f.tag, f.bbox)] == 1 and f.source == "tag"]
    multi = [f for f in fixtures if groups[(f.tag, f.bbox)] > 1]
    assert max(f.confidence for f in multi) < min(f.confidence for f in single if f.type != "other")


def test_detect_fixtures_symbols_and_dedup(sheet):
    pd, legend, views = sheet["page"], sheet["legend"], sheet["views"]
    fixtures = detect_fixtures(pd, find_fixture_tags(pd), legend, views)
    drains = sheet["truth"].fd_symbols
    for d in drains:
        on = [f for f in fixtures if _near(f.bbox, (d.x0, d.y0, d.x1, d.y1), 1.0)]
        assert len(on) == 1 and on[0].type == "floor_drain"
    sym = [f for f in fixtures if f.source == "symbol"]
    assert len(sym) == 2 and all(f.tag is None for f in sym)
    tagged = [f for f in fixtures if _near(f.bbox, (drains[2].x0, drains[2].y0, drains[2].x1, drains[2].y1), 1.0)]
    assert tagged[0].tag == "FD" and tagged[0].source == "tag"  # tag type + symbol bbox
    # the legend's own sample is not a fixture
    lb = sheet["truth"].legend_fd_bbox
    assert not any(_contains(lb, f.bbox, 1.0) for f in fixtures)


def test_legend_symbol_drawn_as_tag_does_not_double_count(sheet):
    pd, views = sheet["page"], sheet["views"]
    tags = find_fixture_tags(pd)
    legend_wc = (1204.0, 413.0, 1226.0, 427.0)  # the legend's 'WC' oval (tag + description row)
    lib = build_symbol_library(Legend(symbols=[LegendSymbol("WATER CLOSET", legend_wc, "water_closet", "WC")]), [pd])
    assert len(lib) == 1 and lib[0].signature.texts == frozenset({"WC"})
    hits = fx.match_signature(lib[0].signature, pd)
    assert len(hits) >= 4  # every WC oval on the sheet (plan, leader tag, riser, legend)
    base = Counter(f.type for f in detect_fixtures(pd, tags, None, views))
    assert Counter(f.type for f in detect_fixtures(pd, tags, None, views, symbol_library=lib)) == base


def test_detect_fixtures_with_prebuilt_symbol_library(sheet):
    pd, legend, views = sheet["page"], sheet["legend"], sheet["views"]
    lib = build_symbol_library(Legend(symbols=legend.symbols, source_pages=[]), [pd])
    assert len(lib) == 1 and lib[0].fixture_type == "floor_drain" and lib[0].page_index == 0
    plain = Legend()  # legend not on this page: symbols come only from the library
    fixtures = detect_fixtures(pd, find_fixture_tags(pd), plain, views, symbol_library=lib)
    assert Counter(f.type for f in fixtures)["floor_drain"] == sheet["truth"].plan_fixtures["floor_drain"]


def test_detect_fixtures_without_views_counts_riser_tags(sheet):
    pd = sheet["page"]
    fixtures = detect_fixtures(pd, find_fixture_tags(pd), None, [])
    expected = dict(sheet["truth"].plan_fixtures)
    expected["floor_drain"] -= 2  # no legend symbols
    for k in ("water_closet", "lavatory", "floor_drain"):
        expected[k] += 1  # riser view repeats WC, LV, FD
    assert Counter(f.type for f in fixtures) == Counter(expected)
    assert all(f.view_id is None for f in fixtures)


def test_detect_fixtures_excludes_schedule_and_detail_views(sheet):
    pd = sheet["page"]
    tags = find_fixture_tags(pd)
    views = [
        View(1, (100, 100, 1150, 1200), "PLUMBING PLAN", kind="plan"),
        View(3, (1150, 250, 1500, 520), "PLUMBING FIXTURE SCHEDULE", kind="other"),
        View(4, (1600, 100, 2400, 900), "DETAIL", kind="detail"),
    ]
    fixtures = detect_fixtures(pd, tags, None, views)
    assert all(not (1150 <= _center(f.bbox)[0] <= 1500 and 250 <= _center(f.bbox)[1] <= 520) for f in fixtures)
    assert all(f.view_id == 1 for f in fixtures)


def test_unknown_and_generic_tags():
    doc = kit.Document()
    page = doc.new_page(width=400, height=300)
    tag_oval(page, 50, 50, "RTU")
    tag_oval(page, 120, 50, "P-1")
    pd = page_data_from_pdf(page)
    tags = find_fixture_tags(pd)
    assert sorted(t.tag for t in tags) == ["P-1", "RTU"]
    out = detect_fixtures(pd, tags, None, [])
    assert [(f.tag, f.type) for f in out] == [("P-1", "other")]
    try:
        fx.INCLUDE_UNKNOWN_TAGS = True
        assert sorted(f.tag for f in detect_fixtures(pd, tags, None, [])) == ["P-1", "RTU"]
    finally:
        fx.INCLUDE_UNKNOWN_TAGS = False


# ----------------------------------------------------------------------------- find_similar (vector)


def _block_page(offset=(0.0, 0.0)):
    doc = kit.Document()
    page = doc.new_page(width=1224, height=792)
    ox, oy = offset
    truth = []
    for mirror in (False, True):
        for k, rot in enumerate((0, 90, 180, 270)):
            truth.append(chiral_block(page, ox + 130 + 90 * k, oy + 200 + (150 if mirror else 0), rot=rot, mirror=mirror))
    chiral_block(page, ox + 130, oy + 500, variant="body")  # look-alike part
    chiral_block(page, ox + 230, oy + 500, scale=1.3)  # same shape, 30% bigger
    chiral_block(page, ox + 330, oy + 500, rot=90, variant="body")
    page.draw_line((0, oy + 206), (1224, oy + 206), width=1.0)  # a pipe running through a row
    for i in range(4):
        tag_oval(page, 700 + 40 * i, 600, "LV")
        tag_oval(page, 700 + 40 * i, 640, "WC")
    return page_data_from_pdf(page), [(r.x0, r.y0, r.x1, r.y1) for r in truth]


def _same_set(found, truth, tol=1.0):
    if len(found) != len(truth):
        return False
    return all(any(_near(f, t, tol) for f in found) for t in truth)


def test_find_similar_vector_rotations_and_mirror():
    pd, truth = _block_page()
    ex = truth[0]
    found = find_similar(pd, (ex[0] - 2, ex[1] - 2, ex[2] + 2, ex[3] + 2))
    assert _same_set(found, truth), found
    # every rotation/mirror can serve as the example
    ex = truth[5]
    assert _same_set(find_similar(pd, (ex[0] - 1, ex[1] - 1, ex[2] + 1, ex[3] + 1)), truth)


def test_find_similar_vector_other_page():
    src, truth = _block_page()
    tgt, tgt_truth = _block_page(offset=(37.0, 11.0))
    ex = truth[2]
    found = find_similar(src, (ex[0] - 2, ex[1] - 2, ex[2] + 2, ex[3] + 2), target_page=tgt)
    assert _same_set(found, tgt_truth)


def test_find_similar_vector_requires_same_text():
    pd, _ = _block_page()
    lv = find_similar_scored(pd, (688, 593, 712, 607))
    assert len(lv) == 4 and all(abs(_center(b)[1] - 600) < 1 for b, _ in lv)
    assert all(s >= 0.8 for _, s in lv)


def test_find_similar_text_only_example():
    doc = kit.Document()
    page = doc.new_page(width=600, height=400)
    for x in (50, 150, 250):
        text_centered(page, x, 100, "CO-1")
    text_centered(page, 350, 100, "CO-2")
    pd = page_data_from_pdf(page)
    found = find_similar(pd, (40, 92, 60, 108))
    assert len(found) == 3 and all(abs(_center(b)[1] - 100) < 3 for b in found)


def test_find_similar_vector_is_fast_on_dense_pages():
    rng = np.random.default_rng(7)
    n = 100_000
    x, y = rng.uniform(0, 3400, n), rng.uniform(0, 2500, n)
    ln, hor = rng.uniform(2, 60, n), rng.random(n) < 0.5
    segs = [
        Segment(i, x[i], y[i], x[i] + (ln[i] if hor[i] else 0), y[i] + (0 if hor[i] else ln[i]), "w0.50|#000000||", i // 5)
        for i in range(n)
    ]
    paths = []
    for p in range(n // 5):
        ss = segs[p * 5 : p * 5 + 5]
        xs = [c for s in ss for c in (s.x1, s.x2)]
        ys = [c for s in ss for c in (s.y1, s.y2)]
        paths.append(VPath(p, (min(xs), min(ys), max(xs), max(ys)), "w0.50|#000000||", None, False, [s.id for s in ss], 0, p))
    words = ["WC", "LV", "S", "CO", "NOTE", '2"V', "PROVIDE", "MENS", "TYP", "A", "1", "(3)", "P-1"]
    texts = [
        TextSpan(i, w, (tx, ty, tx + 3.3 * len(w), ty + 7), 6.0, 0.0)
        for i, (tx, ty, w) in enumerate(zip(rng.uniform(0, 3400, 8000), rng.uniform(0, 2500, 8000), rng.choice(words, 8000)))
    ]
    pd = PageData(0, 3456, 2592, 0, True, False, "", 150, "", {}, paths, segs, texts)
    t0 = time.monotonic()
    tags = find_fixture_tags(pd)
    detect_fixtures(pd, tags, None, [View(1, (0, 0, 3456, 2592))])
    t_tags = time.monotonic() - t0
    t0 = time.monotonic()
    found = find_similar(pd, (1000, 1000, 1100, 1060))
    t_sim = time.monotonic() - t0
    assert len(found) >= 1
    assert t_tags < 6.0 and t_sim < 4.0, (t_tags, t_sim)


# ----------------------------------------------------------------------------- find_similar (raster)


def _raster_sheet(tmp_path: Path, dpi: int = 300):
    """Image-only PDF (18x12 in) of blocks at 4 rotations, tag ovals and clutter.

    Layout is in points; ``dpi`` only sets the scan resolution (300 dpi = 5400x3600 px).
    """
    import cv2

    s = dpi / 72.0
    W, H = int(round(1296 * s)), int(round(864 * s))
    lw = max(1, int(round(0.7 * s)))  # ~0.7 pt strokes
    img = np.full((H, W), 255, np.uint8)
    centres = [(144 + i * 264 + j * 36, 168 + j * 144) for i in range(4) for j in range(3)] + [(72, 576)]
    rng = np.random.default_rng(3)
    for _ in range(300):  # clutter lines (walls, pipes) that do not run through the symbols
        x0, y0, L = rng.uniform(0, 1296), rng.uniform(0, 600), rng.uniform(12, 170)
        horizontal = rng.random() < 0.5
        x1, y1 = (x0 + L, y0) if horizontal else (x0, min(610.0, y0 + L))
        if any(
            math.hypot(cx - min(max(cx, min(x0, x1)), max(x0, x1)), cy - min(max(cy, min(y0, y1)), max(y0, y1))) < 22
            for cx, cy in centres
        ):
            continue
        cv2.line(img, (int(x0 * s), int(y0 * s)), (int(x1 * s), int(y1 * s)), 0, lw)

    def block(cx, cy, rot, sc=1.0):
        def T(p):
            x, y = (p[0] - 12) * sc, (p[1] - 6) * sc
            for _ in range(rot // 90):
                x, y = -y, x
            return (int(round((cx + x) * s)), int(round((cy + y) * s)))

        cv2.polylines(img, [np.array([T(p) for p in [(0, 2), (16, 2), (16, 10), (0, 10)]])], True, 0, lw)
        cv2.polylines(img, [np.array([T(p) for p in [(16, 0), (24, 6), (16, 12)]])], True, 0, lw)
        cv2.circle(img, T((4, 6)), int(round(1.5 * s * sc)), 0, lw)

    truth = []
    for i, rot in enumerate((0, 90, 180, 270)):
        for j in range(3):
            cx, cy = 144 + i * 264 + j * 36, 168 + j * 144
            block(cx, cy, rot)
            truth.append((cx, cy))
    block(72, 576, 0, 1.35)  # scaled look-alike

    def oval(cx, cy, txt):
        c = (int(cx * s), int(cy * s))
        cv2.ellipse(img, c, (int(13 * s), int(7 * s)), 0, 0, 360, 0, lw)
        fs = 0.29 * s
        (tw, th), _ = cv2.getTextSize(txt, cv2.FONT_HERSHEY_SIMPLEX, fs, lw)
        cv2.putText(img, txt, (c[0] - tw // 2, c[1] + th // 2), cv2.FONT_HERSHEY_SIMPLEX, fs, 0, lw)

    lv = []
    for k in range(5):
        oval(120 + k * 216, 720, "LV")
        oval(120 + k * 216, 780, "WC")
        lv.append((120 + k * 216, 720))
    png = tmp_path / "scan.png"
    cv2.imwrite(str(png), img)
    pdf = tmp_path / "scan.pdf"
    doc = kit.Document()
    page = doc.new_page(width=1296, height=864)
    page.insert_image(page.rect, cv2.imread(str(png), cv2.IMREAD_GRAYSCALE))
    doc.save(pdf)
    doc.close()
    render = tmp_path / "page_000.png"
    kit.Document(pdf)[0].get_pixmap(dpi=dpi).save(render)
    pd = PageData(0, 1296.0, 864.0, 0, False, True, "pages/page_000.png", dpi, "")
    return pd, str(pdf), str(render), truth, lv


def test_find_similar_raster_rotations(tmp_path):
    pd, _, render, truth, _ = _raster_sheet(tmp_path)
    cx, cy = truth[0]
    t0 = time.monotonic()
    found = find_similar(pd, (cx - 14, cy - 8, cx + 14, cy + 8), image_path=render)
    elapsed = time.monotonic() - t0
    assert elapsed < budget(3.0), elapsed
    centres = [_center(b) for b in found]
    assert len(found) == len(truth)
    for tx, ty in truth:
        assert any(math.hypot(tx - x, ty - y) < 2.0 for x, y in centres)


def test_find_similar_raster_tag_text(tmp_path):
    pd, _, render, _, lv = _raster_sheet(tmp_path)
    cx, cy = lv[2]
    found = find_similar(pd, (cx - 16, cy - 9, cx + 16, cy + 9), image_path=render)
    assert len(found) == 5
    assert all(abs(_center(b)[1] - cy) < 2 for b in found)  # LV row only, never the WC row


def test_find_similar_raster_cross_resolution_target(tmp_path):
    pd, pdf, render, truth, _ = _raster_sheet(tmp_path)
    low = tmp_path / "low.png"
    kit.Document(pdf)[0].get_pixmap(dpi=150).save(low)
    cx, cy = truth[4]  # rotated 90 deg: 12 x 24 pt
    other = PageData(1, pd.width, pd.height, 0, False, True, "", 150, "")
    found = find_similar(pd, (cx - 8, cy - 14, cx + 8, cy + 14), image_path=render, target_page=other, target_image_path=str(low))
    assert len(found) == len(truth)


def test_find_similar_raster_degrades_gracefully(tmp_path):
    pd = PageData(0, 1000, 800, 0, False, True, "", 150, "")
    box = (10, 10, 40, 30)
    assert find_similar(pd, box) == [box]  # nothing to search: just the example
    assert find_similar(pd, box, image_path=str(tmp_path / "missing.png")) == [box]
    other = PageData(1, 1000, 800, 0, False, True, "", 150, "")
    assert find_similar(pd, box, target_page=other, target_image_path=None) == []
    blank = tmp_path / "blank.png"
    kit.Pixmap(np.zeros((160, 200), dtype=np.uint8)).save(blank)
    assert find_similar(pd, box, image_path=str(blank)) == [box]


# ----------------------------------------------------------------------------- robustness


def test_junk_input_never_crashes():
    nan = float("nan")
    segs = [
        Segment(0, nan, 0, 1, 1, "s", 0),
        Segment(1, 5, 5, 5, 5, "s", 0),
        Segment(2, 0, 0, 1e9, 1e9, "s", 99),  # path id out of range
        Segment(3, 1, 1, 2, 2, "s", -1),
    ]
    paths = [VPath(0, (nan, 0, 1, 1), "s", None, False, [0, 1], 0, 0)]
    texts = [
        TextSpan(0, "WC", (nan, 0, 1, 1), 6, 0),
        TextSpan(1, "LV", (10, 10, 20, 17), nan, nan),
        TextSpan(2, "", (0, 0, 0, 0), 0, 0),
        TextSpan(3, "S" * 500, (0, 0, 10, 10), 6, 33),
        TextSpan(4, "(WC)", (30, 30, 40, 37), -5, 400),
    ]
    pd = PageData(0, 100, 100, 0, True, False, "", 0, "", {}, paths, segs, texts)
    tags = find_fixture_tags(pd, Legend(fixture_tags={"WC": FixtureTagInfo("WC", "bogus_type")}))
    bad_tags = tags + [
        FixtureTag("X", "X", [], (nan, nan, 1, 1)),
        FixtureTag("WC", "WC", [999], (1, 1, 5, 5), enclosure_bbox=(0, 0, 0, 0)),
    ]
    out = detect_fixtures(pd, bad_tags, Legend(symbols=[LegendSymbol("FD", (nan, 0, 1, 1))], source_pages=[0]),
                          [View(1, (nan, 0, 5, 5))])
    assert isinstance(out, list)
    assert find_similar(pd, (nan, 0, 1, 1)) == []
    assert isinstance(find_similar(pd, (50, 50, 0, 0)), list)  # inverted box
    assert isinstance(find_similar(pd, (-500, -500, 5000, 5000), threshold=float("nan")), list)
    empty = PageData(0, 0, 0, 0, False, False, "", 0, "")
    assert find_fixture_tags(empty) == [] and detect_fixtures(empty, [], None, []) == []
    assert find_similar(empty, (0, 0, 10, 10)) == [(0.0, 0.0, 10.0, 10.0)]


def test_raster_page_has_no_tags_but_count_by_example_works(tmp_path):
    pd, _, render, truth, _ = _raster_sheet(tmp_path, dpi=150)
    assert find_fixture_tags(pd) == [] and detect_fixtures(pd, [], None, []) == []
    cx, cy = truth[1]
    assert len(find_similar(pd, (cx - 14, cy - 8, cx + 14, cy + 8), image_path=render)) == len(truth)


# ----------------------------------------------------------------------------- the real extractor


def test_with_real_extractor_when_available(sheet):
    pdf_extract = pytest.importorskip("app.pipeline.pdf_extract")
    with pdf_extract.PDF_LOCK, pdf_extract.open_pdf(sheet["path"]) as doc:
        pd = pdf_extract.extract_page(doc.load_page(0), 0)
    tags = find_fixture_tags(pd)
    assert Counter(t.tag for t in tags) == Counter(sheet["truth"].tags)
    fixtures = detect_fixtures(pd, tags, sheet["legend"], sheet["views"])
    assert Counter(f.type for f in fixtures) == Counter(sheet["truth"].plan_fixtures)


# ----------------------------------------------------------------------------- client set (raster)


@pytest.mark.skipif(not SCAN_SET.exists(), reason="client sample set not available")
def test_scan_set_p11_count_by_example(tmp_path):
    doc = kit.Document(SCAN_SET)
    page = doc[14]  # P1.1, raster only
    img = tmp_path / "p11.png"
    page.get_pixmap(dpi=170, colorspace=kit.GRAY).save(img)
    pd = PageData(14, page.rect.width, page.rect.height, page.rotation, False, True, "p11.png", 170, "")
    doc.close()
    assert find_fixture_tags(pd) == []  # raster: no text -> no automatic tags, no crash
    lv_oval = (309.5, 178.0, 323.0, 184.8)  # the 'LV' tag oval in the partial water plan
    for box in (lv_oval, (308.0, 176.5, 324.5, 186.5)):
        t0 = time.monotonic()
        scored = find_similar_scored(pd, box, image_path=str(img))
        assert time.monotonic() - t0 < 3.0
        assert len(scored) >= 5, scored
        # the other LV ovals sit at the same tag size; the matches must be tag-sized
        for b, sc in scored:
            assert 12 < b[2] - b[0] < 18 and 5 < b[3] - b[1] < 11 and sc >= 0.8


# ----------------------------------------------------------------------------- generated truth (if present)


def _truth_files() -> list[Path]:
    gen = BACKEND / "tests" / "fixtures" / "generated"
    return sorted(gen.glob("*.truth.json")) if gen.exists() else []


@pytest.mark.parametrize("truth_path", _truth_files(), ids=lambda p: p.name)
def test_generated_set_fixture_accuracy(truth_path):
    """Precision/recall of plan-view fixtures against the synthetic generator's truth."""
    pdf_extract = pytest.importorskip("app.pipeline.pdf_extract")
    pdf = truth_path.with_name(truth_path.name.replace(".truth.json", ".pdf"))
    if not pdf.exists():
        pytest.skip("generated PDF missing")
    truth = json.loads(truth_path.read_text())
    pages = truth.get("pages", truth if isinstance(truth, list) else [])
    doc = pdf_extract.open_pdf(str(pdf))
    tp = fp = fn = 0
    try:
        for pt in pages:
            with pdf_extract.PDF_LOCK:
                pd = pdf_extract.extract_page(doc.load_page(pt["index"]), pt["index"])
            views = [
                View(i, tuple(v["bbox"]), v.get("title"), v.get("number"), v.get("kind", "plan"))
                for i, v in enumerate(pt.get("views", []))
            ]
            got = detect_fixtures(pd, find_fixture_tags(pd), None, views)
            want = [f for f in pt.get("fixtures", []) if f.get("counted")]
            used: set[int] = set()
            for g in got:
                gx, gy = _center(g.bbox)
                match = None
                for k, w in enumerate(want):
                    if k in used:
                        continue
                    zones = [w["bbox"]] + ([w["tag_bbox"]] if w.get("tag_bbox") else [])
                    if any(z[0] - 2 <= gx <= z[2] + 2 and z[1] - 2 <= gy <= z[3] + 2 for z in zones) and g.type == w["type"]:
                        match = k
                        break
                if match is None:
                    fp += 1
                else:
                    used.add(match)
                    tp += 1
            fn += len(want) - len(used)
    finally:
        doc.close()
    if tp + fn == 0:
        pytest.skip("no counted fixtures in this set")
    precision, recall = tp / max(tp + fp, 1), tp / max(tp + fn, 1)
    print(f"{truth_path.name}: fixtures P={precision:.3f} R={recall:.3f} (tp={tp} fp={fp} fn={fn})")
    if "basic" in truth_path.name:
        assert precision >= 0.95 and recall >= 0.95, (precision, recall)


def test_project_schedule_overrides_default_tag_vocabulary():
    """On the client set 'RP' is a recirculation pump (fixture schedule), not the default
    backflow preventer: the schedule read from the drawings always wins."""
    from app.pipeline.types import FixtureTagInfo, Legend
    from app.systems import TAG_TO_FIXTURE

    assert TAG_TO_FIXTURE["RP"] == "backflow_preventer"
    assert fx.resolve_fixture_type("RP") == "backflow_preventer"
    legend = Legend(fixture_tags={"RP": FixtureTagInfo(tag="RP", fixture_type="pump", description="RECIRC PUMP")})
    assert fx.resolve_fixture_type("RP", legend) == "pump"
    assert fx.resolve_fixture_type("RP-1", legend) == "pump"


def _split_bubble(page, cx, cy, top, bottom, r=13.0, rule: float = 0.0, top_size=8.0, bottom_size=5.5):
    """Revit / AutoCAD reference bubble: circle split by a horizontal divider, a view or
    detail number on top, a sheet number below; optionally on a long title rule."""
    page.draw_circle((cx, cy), r, color=(0, 0, 0), width=0.6)
    page.draw_line((cx - r, cy), (cx + r, cy), width=0.4)
    if rule:
        page.draw_line((cx + r, cy), (cx + r + rule, cy), width=1.0)
    text_centered(page, cx, cy - 0.45 * r, top, top_size)
    text_centered(page, cx, cy + 0.45 * r, bottom, bottom_size)


def test_split_reference_bubbles_are_not_fixture_tags():
    """View titles ('1' over 'P-101') and detail / section callouts ('3' over 'P-501')
    are sheet references; split-circle fixture tags and circled schedule tags still count."""
    doc = kit.Document()
    page = doc.new_page(width=800, height=600)
    _split_bubble(page, 100, 500, "1", "P-101", rule=330.0)  # view title on its title rule
    page.insert_text((134, 496), "LEVEL 1 PLUMBING PLAN", fontsize=11, fontname="helv")
    _split_bubble(page, 600, 120, "3", "P-501")  # detail callout to another sheet
    _split_bubble(page, 700, 120, "A", "P-2")  # lettered section callout
    _split_bubble(page, 300, 200, "WC", "1", r=9.0, top_size=6.0, bottom_size=6.0)  # split-circle fixture tag
    tag_circle(page, 400, 300, "P-2", 9.0)  # circled schedule tag
    text_centered(page, 200, 330, "101")  # room number above an oval tag
    tag_oval(page, 200, 350, "WC-1")
    pd = page_data_from_pdf(page)
    legend = Legend(fixture_tags={"P-2": FixtureTagInfo("P-2", "lavatory"), "WC-1": FixtureTagInfo("WC-1", "water_closet")})
    tags = sorted(t.tag for t in find_fixture_tags(pd, legend))
    assert tags == ["P-2", "WC-1", "WC-1"], tags
    fixtures = detect_fixtures(pd, find_fixture_tags(pd, legend), legend, [])
    assert sorted(f.type for f in fixtures) == ["lavatory", "water_closet", "water_closet"]


# ----------------------------------------------------------------------------- real-set conventions (Track F)

from tests.fixtures_helpers import ANNO, PIPE, SCREEN, RawSheet, stadium_edge  # noqa: E402


def _schedule_legend(**extra) -> Legend:
    tags = {"WHA": FixtureTagInfo("WHA", "other", "WATER HAMMER ARRESTER"),
            "LV": FixtureTagInfo("LV", "lavatory", "LAVATORY"),
            "TP": FixtureTagInfo("TP", "trap_primer", "TRAP PRIMER"),
            "WC": FixtureTagInfo("WC", "water_closet", "WATER CLOSET")}
    return Legend(fixture_tags=tags, **extra)


def _arrester_sheet(short: bool = False, connector: bool = False, foreign: Optional[str] = None,
                    n_arrows: int = 2, text: str = "WHA") -> tuple[PageData, list[tuple]]:
    s = RawSheet()
    tb = s.tag(200.0, 200.0, text)
    s.text('"A"', tb[0] - 12.0, 197.0, 6.0)
    squares = []
    for k in range(n_arrows):
        if short:  # the squares right above the tag: leaders shorter than 0.8 text heights
            sq = s.square(193.0 + 14.0 * k, tb[1] - 4.0)
        else:
            sq = s.square(230.0 + 6.0 * k, 170.0 + 18.0 * k)
        squares.append(sq)
        tip = ((sq[0] + sq[2]) / 2, sq[3] if short else (sq[1] + sq[3]) / 2)
        s.arrow(stadium_edge(tb, tip), tip, head=1.6 if short else 2.5)
        s.path([((sq[0] + sq[2]) / 2, sq[1] - 0.2), ((sq[0] + sq[2]) / 2, sq[1] - 30.0)], PIPE)  # its pipe stub
    if connector:  # a detail half-bubble ('3' over 'P2.0') joined to the tag by its divider
        left = (tb[0] + 0.1, 200.0)
        c = (left[0] - 14.0, 200.0)
        s.path([(c[0] - 9.0, 200.0), left], ANNO)
        s.path([(c[0] + 9.0 * math.cos(math.radians(a)), 200.0 - 9.0 * math.sin(math.radians(a)))
                for a in range(0, 181, 15)], ANNO, curve=True)
        s.text("3", c[0], 195.5, 5.0, center=True)
        s.text("P2.0", c[0], 205.0, 5.0, center=True)
    if foreign:  # a line of another pen ending on the outline (a screened wall, a pipe)
        s.path([(tb[2] - 0.2, 200.0), (tb[2] + 40.0, 200.0)], foreign)
    return s.page(), squares


@pytest.mark.parametrize("short", [False, True])
def test_one_tag_two_arrow_leaders_is_two_items(short):
    pd, squares = _arrester_sheet(short=short)
    out = detect_fixtures(pd, find_fixture_tags(pd, _schedule_legend()), _schedule_legend(), [])
    assert [f.tag for f in out] == ["WHA", "WHA"]
    for f, sq in zip(sorted(out, key=lambda f: f.bbox[0]), squares):
        assert _near(f.bbox, sq, 1.0), (f.bbox, sq)  # each item on its own arrester
        assert f.meta.get("size_code") == "A" and f.meta.get("leaders") == 2


def test_detail_connector_and_foreign_lines_are_not_leaders():
    for kw in ({"connector": True}, {"foreign": SCREEN}, {"foreign": PIPE}):
        pd, squares = _arrester_sheet(n_arrows=1, **kw)
        out = detect_fixtures(pd, find_fixture_tags(pd, _schedule_legend()), _schedule_legend(), [])
        assert len(out) == 1, kw
        assert _near(out[0].bbox, squares[0], 1.0), kw  # the one arrow still gives the item its place


def test_one_lv_tag_with_two_leaders_counts_two_lavatories():
    pd, _ = _arrester_sheet(text="LV")
    out = detect_fixtures(pd, find_fixture_tags(pd, _schedule_legend()), _schedule_legend(), [])
    assert [(f.type, f.tag) for f in out] == [("lavatory", "LV")] * 2


def test_quoted_size_code_merged_into_the_tag_span():
    """OCR reads '"A"' and 'WHA' as one span when they sit close: still the WHA tag."""
    s = RawSheet()
    tb = s.stadium(200.0, 200.0, 0.6 * 6 * 3 + 9.0)
    w = 0.6 * 6.0 * 6
    s.texts.append(TextSpan(0, '"A"WHA', (200.0 + 0.6 * 6 * 1.5 - w, 197.0, 200.0 + 0.6 * 6 * 1.5, 203.0), 6.0, 0.0))
    pd = s.page()
    out = detect_fixtures(pd, find_fixture_tags(pd, _schedule_legend()), _schedule_legend(), [])
    assert [(f.tag, f.meta.get("size_code")) for f in out] == [("WHA", "A")]
    assert tb[0] < out[0].bbox[0] + 1.0


def _keynote_sheet(listed: tuple[str, ...], bubbles: tuple[str, ...]) -> PageData:
    s = RawSheet(800.0, 600.0)
    s.text("PLUMBING NOTES:", 500.0, 400.0, 7.0)
    for k, key in enumerate(listed):
        s.text(f"{key} CONNECT NEW 2\" CW TO EXISTING 2\" CW MAIN.", 500.0, 412.0 + 9.0 * k, 5.0)
    for k, key in enumerate(bubbles):  # circles with 'P-1' ... on the plan, arrows to the pipe
        cx, cy = 100.0 + 60.0 * k, 100.0
        s.text(key, cx, cy, 4.0, center=True)
        s.path([(cx + 4.0 * math.cos(math.radians(a)), cy + 4.0 * math.sin(math.radians(a))) for a in range(0, 361, 15)],
               ANNO, curve=True)
        s.arrow((cx, cy + 4.0), (cx + 10.0, cy + 20.0))
    return s.page()


def test_prefixed_keynote_markers_are_not_fixtures():
    pd = _keynote_sheet(("P1", "P2", "P3"), ("P-1", "P-2", "P-3", "P-4"))  # P-4: not in the list (same series)
    tags = find_fixture_tags(pd)
    assert sorted(t.tag for t in tags) == ["P-1", "P-2", "P-3", "P-4"]
    assert detect_fixtures(pd, tags, None, []) == []
    # a lone unlisted P-n (no listed series member beside it) stays the generic fixture designation
    pd2 = _keynote_sheet(("P1",), ("P-7",))
    assert [f.tag for f in detect_fixtures(pd2, find_fixture_tags(pd2), None, [])] == ["P-7"]


def test_scheduled_p_tags_beside_p_keynotes_stay_fixtures():
    """The schedule lists P-1 (water closet) and P-2 (lavatory) in ovals while the sheet's notes
    are keyed P1..P3 in circles: the ovals are fixtures, the circles are notes."""
    s = RawSheet(800.0, 600.0)
    s.text("PLUMBING NOTES:", 500.0, 400.0, 7.0)
    for k, key in enumerate(("P1", "P2", "P3")):
        s.text(f"{key} CONNECT NEW 2\" CW TO EXISTING 2\" CW MAIN.", 500.0, 412.0 + 9.0 * k, 5.0)
    for k, key in enumerate(("P-3", "P-2")):  # note circles
        cx, cy = 100.0 + 60.0 * k, 100.0
        s.text(key, cx, cy, 4.0, center=True)
        s.path([(cx + 4.0 * math.cos(math.radians(a)), cy + 4.0 * math.sin(math.radians(a))) for a in range(0, 361, 15)],
               ANNO, curve=True)
        s.arrow((cx, cy + 4.0), (cx + 10.0, cy + 20.0))
    for k, key in enumerate(("P-1", "P-1", "P-2")):  # fixture tags
        s.tag(100.0 + 80.0 * k, 250.0, key)
    pd = s.page()
    legend = Legend(fixture_tags={"P-1": FixtureTagInfo("P-1", "water_closet", "WATER CLOSET"),
                                  "P-2": FixtureTagInfo("P-2", "lavatory", "LAVATORY")})
    got = sorted((f.tag, f.type) for f in detect_fixtures(pd, find_fixture_tags(pd, legend), legend, []))
    assert got == [("P-1", "water_closet"), ("P-1", "water_closet"), ("P-2", "lavatory")]


def test_generic_p_tags_need_no_schedule_or_a_p_schedule():
    doc = kit.Document()
    page = doc.new_page(width=400, height=300)
    tag_oval(page, 120, 50, "P-1")
    pd = page_data_from_pdf(page)
    tags = find_fixture_tags(pd)
    other = Legend(fixture_tags={"WC": FixtureTagInfo("WC", "water_closet", "WATER CLOSET")})
    assert detect_fixtures(pd, tags, other, []) == []  # a schedule without P-n rows: not a fixture tag
    p_rows = Legend(fixture_tags={"P-1": FixtureTagInfo("P-1", "water_closet", "WATER CLOSET")})
    assert [(f.tag, f.type) for f in detect_fixtures(pd, tags, p_rows, [])] == [("P-1", "water_closet")]


def test_text_never_encloses_text():
    """A stray tiny letter OCR read inside a screened glyph outline is not a tag."""
    s = RawSheet()
    for r in ((100, 100, 101.2, 106), (104.8, 100, 106, 106), (100, 100, 106, 101.2), (100, 104.8, 106, 106)):
        s.path([(r[0], r[1]), (r[2], r[1]), (r[2], r[3]), (r[0], r[3])], "", closed=True, fill="#7f7f7f")  # an 'O'
    for k in range(30):  # the sheet's own lettering sets the median text size
        s.text("NOTE", 300.0, 20.0 + 8.0 * k, 4.0)
    s.texts.append(TextSpan(len(s.texts), "L", (102.6, 102.6, 103.0, 103.0), 0.34, 0.0))
    legend = Legend(abbreviations={})
    assert find_fixture_tags(s.page(), legend) == []
    # the same letter at the sheet's lettering size inside a drawn circle stays a candidate
    s2 = RawSheet()
    for k in range(30):
        s2.text("NOTE", 300.0, 20.0 + 8.0 * k, 4.0)
    s2.text("L", 103.0, 103.0, 4.0, center=True)
    s2.path([(103 + 4.0 * math.cos(math.radians(a)), 103 + 4.0 * math.sin(math.radians(a))) for a in range(0, 361, 15)],
            ANNO, curve=True)
    assert [t.tag for t in find_fixture_tags(s2.page())] == ["L"]


def test_project_vocabulary_wins():
    lt = [LegendLineType(system="CW", label="TRAP PRIMER LINE (T)", bbox=(0, 0, 50, 1), style=PIPE, abbreviation="T"),
          LegendLineType(system="SAN", label="SOIL (S)", bbox=(0, 0, 50, 1), style=PIPE, abbreviation="S")]
    legend = Legend(abbreviations={"L": "LOUVER", "T": "TRAP PRIMER LINE", "FD": "FIRE DAMPER"}, line_types=lt)
    assert resolve_fixture_type("T", legend) is None  # a line type, not a device
    assert resolve_fixture_type("S", legend) is None
    assert resolve_fixture_type("L", legend) is None  # L = LOUVER here
    assert resolve_fixture_type("L", Legend()) == "lavatory"  # the default vocabulary otherwise
    assert resolve_fixture_type("FD", legend) == "floor_drain"  # multi-letter tags keep the default
    # a line-type abbreviation the legend also gives a symbol keeps the symbol's meaning
    both = Legend(line_types=[LegendLineType(system="STORM", label="ROOF DRAIN (RD)", bbox=(0, 0, 1, 1), style=PIPE,
                                             abbreviation="RD")],
                  symbols=[LegendSymbol(label="ROOF DRAIN (RD)", bbox=(0, 0, 9, 9), fixture_type="roof_drain",
                                        abbreviation="RD")])
    assert resolve_fixture_type("RD", both) == "roof_drain"
    # only lone letters: a line lettered like the device it serves keeps the device's tag
    for abbr, system, tag, ftype in (("RD", "STORM", "RD-1", "roof_drain"), ("RD", "STORM", "RD", "roof_drain"),
                                     ("TP", "CW", "TP", "trap_primer"), ("SS", "SAN", "SS-1", "mop_sink"),
                                     ("S", "SAN", "S-1", "sink")):
        lines = Legend(line_types=[LegendLineType(system=system, label=abbr, bbox=(0, 0, 1, 1), style=PIPE,
                                                  abbreviation=abbr)])
        assert resolve_fixture_type(tag, lines) == ftype, tag


def test_fire_protection_is_not_a_fixture_type():
    from app.pipeline.fixtures import _type_from_words

    for words in ("FIRE PUMP TEST HEADER", "SPRINKLER HEAD", "STANDPIPE HOSE VALVE", "FDC", "SIAMESE CONNECTION",
                  "INSPECTOR'S TEST CONNECTION"):
        assert _type_from_words(words) is None, words
    assert _type_from_words("NONFREEZE WALL HYDRANT") == "hose_bibb"
    assert _type_from_words("RECIRCULATION PUMP") == "pump"


def test_lone_letter_typed_like_a_scheduled_tag_goes_to_review():
    s = RawSheet()
    s.text("T", 100.0, 100.0, 6.0, center=True)
    s.path([(100 + 5.0 * math.cos(math.radians(a)), 100 + 5.0 * math.sin(math.radians(a))) for a in range(0, 361, 15)],
           ANNO, curve=True)
    pd = s.page()
    legend = Legend(fixture_tags={"TP": FixtureTagInfo("TP", "trap_primer", "TRAP PRIMER")},
                    abbreviations={"T": "TRAP PRIMER"})
    out = detect_fixtures(pd, find_fixture_tags(pd, legend), legend, [])
    assert [(f.type, f.meta.get("suggestion")) for f in out] == [("trap_primer", "detector")]


def test_screened_legend_shape_is_not_a_fixture():
    s = RawSheet(800.0, 600.0)

    def glyph(x, y, style):
        s.path([(x, y), (x + 10, y), (x + 10, y + 6), (x, y + 6)], style, closed=True)
        s.path([(x + 5 + 3 * math.cos(math.radians(a)), y + 10 + 3 * math.sin(math.radians(a))) for a in range(0, 361, 15)],
               style, curve=True)
        return (x, y, x + 10, y + 13)

    sample = glyph(600.0, 100.0, "w0.45|#3c3c3c||")
    s.text("HOSE BIBB (HB)", 630.0, 103.0, 7.0)
    glyph(100.0, 300.0, "w0.45|#3c3c3c||")  # a real one
    glyph(300.0, 300.0, SCREEN)  # the screened background's copy
    pd = s.page()
    legend = Legend(symbols=[LegendSymbol(label="HOSE BIBB (HB)", bbox=sample, fixture_type="hose_bibb",
                                          abbreviation="HB", page=0)], source_pages=[0])
    lib = build_symbol_library(legend, [pd])
    out = detect_fixtures(pd, [], legend, [], symbol_library=lib)
    assert [(f.type, round(f.bbox[0])) for f in out] == [("hose_bibb", 100)]


def test_keyed_note_marker_is_not_a_symbol_hit():
    """A keyed-note hexagon looks like a legend glyph drawn the same size (read back from an
    outlined print its number is only a digit): it is the note's marker, not a fixture."""
    s = RawSheet(800.0, 600.0)

    def hexa(cx, cy, r=7.0):
        s.path([(cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))) for a in range(0, 360, 60)],
               "w0.45|#3c3c3c||", closed=True)
        return (cx - r, cy - r * 0.87, cx + r, cy + r * 0.87)

    sample = hexa(620.0, 100.0)
    s.text("FLOOR DRAIN (FD)", 640.0, 97.0, 7.0)
    s.text("KEYED NOTES:", 600.0, 300.0, 7.0)
    s.text("1. CONNECT TO EXISTING 4\" SANITARY.", 600.0, 312.0, 5.0)
    hexa(200.0, 200.0)
    s.text("1", 200.0, 200.0, 5.0, center=True)  # the plan's keyed note 1
    hexa(300.0, 200.0)  # an untagged symbol of the legend's shape
    pd = s.page()
    legend = Legend(symbols=[LegendSymbol(label="FLOOR DRAIN (FD)", bbox=sample, fixture_type="floor_drain",
                                          abbreviation="FD", page=0)], source_pages=[0])
    out = detect_fixtures(pd, [], legend, [], symbol_library=build_symbol_library(legend, [pd]))
    assert [(f.type, round(f.bbox[0])) for f in out] == [("floor_drain", 293)]


def test_symbols_at_the_ends_of_a_multi_leader_tag_are_not_counted_again():
    """One FD tag with an arrow to each of three floor drains drawn with the legend's glyph:
    three floor drains, not three tagged plus the glyphs matched again as untagged ones."""
    s = RawSheet(800.0, 600.0)
    glyph = "w0.45|#3c3c3c||"

    def drain(cx, cy, r=6.0):
        s.path([(cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))) for a in range(0, 361, 15)],
               glyph, curve=True)
        s.path([(cx - 0.6 * r, cy - 0.6 * r), (cx + 0.6 * r, cy + 0.6 * r)], glyph)
        s.path([(cx - 0.6 * r, cy + 0.6 * r), (cx + 0.6 * r, cy - 0.6 * r)], glyph)
        return (cx - r, cy - r, cx + r, cy + r)

    sample = drain(620.0, 100.0)
    s.text("FLOOR DRAIN (FD)", 640.0, 97.0, 7.0)
    tb = s.tag(260.0, 240.0, "FD")
    drains = [drain(x, 300.0) for x in (200.0, 260.0, 320.0)]
    for d in drains:
        tip = ((d[0] + d[2]) / 2, d[1])
        s.arrow(stadium_edge(tb, tip), tip)
    drain(450.0, 300.0)  # an untagged one: still found from the legend glyph
    pd = s.page()
    legend = Legend(symbols=[LegendSymbol(label="FLOOR DRAIN (FD)", bbox=sample, fixture_type="floor_drain",
                                          abbreviation="FD", page=0)], source_pages=[0])
    out = detect_fixtures(pd, find_fixture_tags(pd, legend), legend, [], symbol_library=build_symbol_library(legend, [pd]))
    assert sorted((f.type, f.tag or "") for f in out) == [("floor_drain", "")] + [("floor_drain", "FD")] * 3
