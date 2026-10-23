"""Tests for app.pipeline.stroke_text (reading text drawn as single-stroke SHX linework).

The pages are built by hand: text is drawn with a single-stroke font (one polyline per
pen-down stroke, like an AutoCAD SHX export) next to pipe, a tag oval, a curved fixture
symbol and hatching. Two fonts: the synthetic sets' own (``tests/fixtures/synth/shxfont``)
and a romans-like one the reader was not developed on (``tests/fixtures/synth/romans``:
proportional, polygon arcs, small capitals, square full stops).
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from app.pipeline import ocr_text, stroke_text
from app.pipeline import pdf_extract as pe
from app.pipeline import pdf_engine
from app.pipeline.types import PageData, TextSpan
from tests.fixtures.synth import romans, shxfont
from tests.pipe_helpers import PageBuilder

GENERATED = Path(__file__).resolve().parent / "fixtures" / "generated"

TEXT = "w0.45|#000000||"
PIPE = "w1.40|#000000||"
FIXT = "w0.45|#3c3c3c||"

NOTE = "ALL PIPING SHALL BE CONCEALED IN WALLS UNLESS NOTED OTHERWISE."
SCALE = "SCALE: 1/4\" = 1'-0\""


def shx(pb: PageBuilder, text: str, base: tuple[float, float], size: float = 6.5, angle: float = 0.0,
        font: str = "shx", pen: str = TEXT) -> list[int]:
    """Draw ``text`` as strokes from its baseline start; returns the segment ids drawn."""
    a = math.radians(angle)
    u, v = (math.cos(a), -math.sin(a)), (-math.sin(a), -math.cos(a))  # along the text, up (y down)
    first = len(pb.segments)
    strokes = shxfont.layout(text, 0.72 * size) if font == "shx" else romans.layout(text, size)
    for stroke in strokes:
        pts = [(base[0] + u[0] * x + v[0] * y, base[1] + u[1] * x + v[1] * y) for x, y in stroke]
        pb.add_polyline(pts, pen)
    return list(range(first, len(pb.segments)))


def _oval(pb: PageBuilder, c: tuple[float, float], rx: float, ry: float, n: int = 24) -> int:
    pts = [(c[0] + rx * math.cos(2 * math.pi * k / n), c[1] + ry * math.sin(2 * math.pi * k / n)) for k in range(n)]
    return pb.add_polyline(pts, TEXT, closed=True)  # straight pieces, like a flattened CAD ellipse


def _page(font: str = "shx") -> tuple[PageData, dict[str, list[int]]]:
    """A page of stroked text: notes, a scale note, a tag in an oval, vertical text, and the
    linework that must stay: pipe, a curved fixture symbol, hatching."""
    pb = PageBuilder(width=900, height=600)
    ids: dict[str, list[int]] = {}
    for k in range(6):
        ids.setdefault("notes", []).extend(shx(pb, f"{k + 1}. {NOTE}", (40, 60 + 12 * k), size=6.0, font=font))
    ids["scale"] = shx(pb, SCALE, (40, 200), font=font)
    ids["title"] = shx(pb, "PLUMBING PLAN", (40, 185), size=11.0, font=font)
    ids["tag"] = shx(pb, "WC", (400, 303), font=font)
    ids["oval"] = list(pb.paths[_oval(pb, (405.4, 300.7), 11, 6)].seg_ids)
    ids["co"] = shx(pb, "CO", (200, 503), font=font)  # a short tag the text detector boxes badly
    _oval(pb, (205.4, 500.7), 11, 6)
    ids["vertical"] = shx(pb, "SANITARY RISER", (600, 400), size=8.0, angle=90.0, font=font)
    ids["pipe"] = [pb.paths[pb.add_polyline([(300, 330), (700, 330), (700, 500)], PIPE)].seg_ids[0]]
    pb.add_line((360, 330), (360, 340), PIPE)  # a short pipe stub: letter-sized, straight
    ids["symbol"] = list(pb.paths[pb.add_circle((450, 360), 8, FIXT)].seg_ids)
    for k in range(12):  # hatching: a row of parallel strokes
        pb.add_line((100 + 4 * k, 400), (106 + 4 * k, 410), FIXT)
    pb.add_text('4"S', (500, 326), 7.0)  # a real pipe label (the only real text)
    return pb.page(), ids


@pytest.fixture(scope="module")
def read_page() -> tuple[PageData, PageData, dict[str, list[int]], int]:
    """(page before, page after reading, segment ids by role (before), spans added)."""
    before, ids = _page()
    page, _ = _page()
    added = stroke_text.recover_stroked_text(page)
    return before, page, ids, added


def _kept(before: PageData, after: PageData, seg_ids: list[int]) -> int:
    """How many of ``seg_ids`` (ids in ``before``) are still in ``after``."""
    left = {(s.x1, s.y1, s.x2, s.y2) for s in after.segments}
    return sum((before.segments[i].x1, before.segments[i].y1, before.segments[i].x2, before.segments[i].y2) in left
               for i in seg_ids)


# ---------------------------------------------------------------------------- grouping


def test_strokes_group_into_glyphs_and_lines():
    page, ids = _page()
    g = stroke_text.stroke_glyphs(page)
    assert g is not None
    seg_glyph = dict(zip(g.seg_ids.tolist(), g.chain_glyph[g.seg_chain].tolist()))
    # the oval around the tag is a frame, not a letter; the curved symbol is no letter
    assert all(seg_glyph[i] == -1 for i in ids["oval"])
    assert all(seg_glyph.get(i, -1) == -1 for i in ids["symbol"])
    in_line = {int(k) for idx, _v in g.lines for k in idx}
    # both letters of the tag stand in one line, the vertical text in a vertical line
    assert {seg_glyph[i] for i in ids["tag"]} <= in_line
    vertical = {int(k) for idx, v in g.lines if v for k in idx}
    assert {seg_glyph[i] for i in ids["vertical"]} <= vertical
    # hatching (a row of single straight strokes) is no text line
    hatch = [k for k in range(len(g.glyph_boxes)) if 100 <= g.glyph_boxes[k, 0] <= 150 and 400 <= g.glyph_boxes[k, 1]]
    assert hatch and not set(hatch) & in_line
    assert g.cap == pytest.approx(0.72 * 6.0, rel=0.25)


def test_needs_stroke_ocr_counts_stroked_glyphs_against_real_text():
    page, _ = _page()
    assert stroke_text.needs_stroke_ocr(page)
    page.texts *= 400  # a real text layer: left alone
    assert not stroke_text.needs_stroke_ocr(page)
    pb = PageBuilder()
    for k in range(200):  # linework only
        pb.add_line((10, 10 + 3 * k), (500, 10 + 3 * k), PIPE)
    assert not stroke_text.needs_stroke_ocr(pb.page())
    raster, _ = _page()
    raster.is_raster = True
    assert not stroke_text.needs_stroke_ocr(raster)


def test_committed_shx_plan_needs_it_and_its_text_layer_twin_does_not():
    def first(name: str) -> PageData:
        with pe.PDF_LOCK, pdf_engine.PdfFile(str(GENERATED / f"{name}.pdf")) as pdf:
            p = pdf.load_page(0)
            try:
                return pe.extract_page(p, 0)
            finally:
                p.close()

    assert stroke_text.needs_stroke_ocr(first("plan_shx"))
    for name in ("plan_layers", "plan_exploded", "plan_outlined"):
        assert not stroke_text.needs_stroke_ocr(first(name)), name


# ------------------------------------------------------------------------------ reading


def _by_text(page: PageData) -> dict[str, list]:
    out: dict[str, list] = {}
    for t in page.texts:
        if t.font == ocr_text.FONT:
            out.setdefault(t.text, []).append(t)
    return out


def test_scale_note_title_and_tag_are_read(read_page):
    _before, page, _ids, added = read_page
    spans = _by_text(page)
    assert added >= 9
    assert SCALE in spans, sorted(spans)
    assert "PLUMBING PLAN" in spans and "WC" in spans and "CO" in spans
    (scale,), (tag,) = spans[SCALE], spans["WC"]
    assert scale.angle == 0.0 and scale.size == pytest.approx(6.5, rel=0.15)
    assert tag.bbox[0] == pytest.approx(400, abs=2.0) and tag.bbox[1] < 303 - 0.72 * 6.5 < tag.bbox[3]
    assert spans["PLUMBING PLAN"][0].size == pytest.approx(11.0, rel=0.15)


def test_vertical_text_is_read_with_its_angle(read_page):
    _before, page, _ids, _added = read_page
    (span,) = _by_text(page)["SANITARY RISER"]
    assert span.angle == 90.0
    x0, y0, x1, y1 = span.bbox
    assert x0 < 600 < x1 and y1 == pytest.approx(400, abs=3.0) and y1 - y0 > 60


def test_notes_are_read(read_page):
    _before, page, _ids, _added = read_page
    texts = " ".join(t.text for t in page.texts if t.font == ocr_text.FONT)
    assert texts.count("CONCEALED IN WALLS") == 6


def test_read_strokes_leave_the_geometry_and_the_rest_stays(read_page):
    before, page, ids, _added = read_page
    for role in ("notes", "scale", "title", "tag", "co", "vertical"):
        assert _kept(before, page, ids[role]) <= 0.02 * len(ids[role]), role
    for role in ("oval", "pipe", "symbol"):
        assert _kept(before, page, ids[role]) == len(ids[role]), role
    assert ocr_text.WARN_OCR_USED in page.warnings
    # geometry stays consistent: ids are list indices, every path's segments point back to it
    assert [s.id for s in page.segments] == list(range(len(page.segments)))
    for p in page.paths:
        assert all(page.segments[i].path_id == p.id for i in p.seg_ids)
    # the real label is kept once
    assert sum(t.text == '4"S' for t in page.texts) == 1


def test_disabled_or_failing_reading_becomes_a_sheet_warning(monkeypatch):
    page, _ = _page()
    n = len(page.segments)
    assert stroke_text.recover_stroked_text(page, enabled=False) is None
    assert ocr_text.WARN_OCR_OFF in page.warnings and len(page.segments) == n

    def boom(*_a, **_k):
        raise RuntimeError("engine missing")

    monkeypatch.setattr(stroke_text, "read_stroked_text", boom)
    page, _ = _page()
    assert stroke_text.recover_stroked_text(page) is None
    assert ocr_text.WARN_OCR_FAILED in page.warnings and len(page.segments) == n


def test_page_reader_dispatches_stroked_pages(read_page, tmp_path):
    page, _ = _page()
    options = ocr_text.ReadOptions(cache_dir=str(tmp_path / "cache"))
    assert ocr_text.page_work(page, options) == ocr_text.WORK_OCR
    ocr_text.complete_page("unused.pdf", page, options)  # no PDF needed: read from the geometry
    _before, expected, _ids, _added = read_page
    assert sorted(t.text for t in page.texts) == sorted(t.text for t in expected.texts)
    assert ocr_text.page_work(page, options) is None  # read: nothing left to do


def test_single_letters_do_not_erase_linework():
    """A one-letter read (here the T of a pipe tee drawn as two short strokes) is kept as
    text at most; its strokes are never consumed."""
    pb = PageBuilder(width=600, height=400)
    for k in range(8):
        shx(pb, NOTE, (30, 40 + 12 * k), size=6.0)
    tee = [pb.paths[pb.add_line((300, 300), (318, 300), PIPE)].seg_ids[0],
           pb.paths[pb.add_line((309, 300), (309, 318), PIPE)].seg_ids[0]]
    before = pb.page()
    page = pb.page()
    page.segments = [type(s)(**vars(s)) for s in page.segments]
    stroke_text.recover_stroked_text(page)
    assert _kept(before, page, tee) == 2


def test_letters_holding_a_stroke_are_not_frames():
    """A crossbar stopping just short of its letter (A, R, Q's tail) is not text in a frame."""
    pb = PageBuilder()
    ids = shx(pb, "QUARTER AREA", (40, 60), size=24.0)
    g = stroke_text.stroke_glyphs(pb.page())
    seg_glyph = g.chain_glyph[g.seg_chain]
    assert (seg_glyph >= 0).all() and len(g.seg_ids) == len(ids)
    assert g.line_glyphs == len(set(seg_glyph.tolist()))


def test_a_sheet_of_mostly_lettering_is_no_vector_drawing_once_read():
    """The stroked letters counted as linework at extraction; once they are text, a sheet with
    little else on it (a riser diagram, a cover) is judged on its remaining linework."""
    pb = PageBuilder(width=600, height=400)
    for k in range(10):
        shx(pb, NOTE, (30, 40 + 12 * k), size=6.0)
    for k in range(20):
        pb.add_line((50 + 10 * k, 300), (50 + 10 * k, 380), PIPE)
    page = pb.page()
    assert stroke_text.linework(page) > 1000
    page.has_vector = True
    stroke_text.recover_stroked_text(page)
    assert stroke_text.linework(page) < 150 and not page.has_vector


@pytest.mark.parametrize("text, weak", [
    ("WC", True), ("1", True), ("XXXX", True), ("II", True), ("88", True), ("- -", True),
    ("128", True), ('3/4"CW', True), ("RTU-1", True), ("LEH", True), ("11...1..1", True), ("IXIXIXIX", True),
    ("SCALE: 1/4\" = 1'-0\"", False), ("PLUMBING", False), ("SEE P1.1", False),
])
def test_weak_reads(text, weak):
    """Reads of fewer than six letters / digits (tags, room numbers, symbols read as "88" or
    "LEH") and reads of one or two characters repeated need corroboration."""
    assert stroke_text.weak_read(text) is weak


def test_drop_segments_renumbers_and_shrinks_paths():
    pb = PageBuilder()
    pb.add_polyline([(0, 0), (10, 0), (10, 10)], PIPE)
    pb.add_line((20, 20), (30, 20), TEXT)
    pb.add_line((40, 40), (50, 40), PIPE)
    page = pb.page()
    assert stroke_text.drop_segments(page, {1, 2}) == 2
    assert [(p.id, p.seg_ids) for p in page.paths] == [(0, [0]), (1, [1])]
    assert page.paths[0].bbox == (0, 0, 10, 0)
    assert [s.path_id for s in page.segments] == [0, 1]
    assert set(page.styles) == {PIPE}


def test_regions_are_packed_without_overlap():
    page, _ = _page()
    g = stroke_text.stroke_glyphs(page)
    regions = stroke_text._regions(g)
    h, w = stroke_text._layout(regions)
    rects = [(r.origin[0], r.origin[1], r.origin[0] + r.shape[1], r.origin[1] + r.shape[0]) for r in regions]
    for i, a in enumerate(rects):
        assert 0 <= a[0] and 0 <= a[1] and a[2] <= w and a[3] <= h
        for b in rects[i + 1:]:
            assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]
    # every glyph read belongs to one region only
    owned = np.concatenate([r.glyphs for r in regions])
    assert len(owned) == len(set(owned.tolist()))


# ------------------------------------------------------------- a second font (romans-like)


@pytest.fixture(scope="module")
def read_romans() -> tuple[PageData, PageData, dict[str, list[int]], int]:
    """:func:`read_page` with every string drawn in the romans-like font."""
    before, ids = _page("romans")
    page, _ = _page("romans")
    added = stroke_text.recover_stroked_text(page)
    return before, page, ids, added


def test_a_second_font_is_read_like_the_first(read_romans):
    before, page, ids, added = read_romans
    spans = _by_text(page)
    assert added >= 9
    assert SCALE in spans and "PLUMBING PLAN" in spans and "WC" in spans, sorted(spans)
    assert "SANITARY RISER" in spans and spans["SANITARY RISER"][0].angle == 90.0
    texts = " ".join(t.text for t in page.texts if t.font == ocr_text.FONT)
    assert texts.count("CONCEALED IN WALLS") == 6
    # its strokes leave the linework, the rest stays
    for role in ("notes", "scale", "title", "tag", "vertical"):
        assert _kept(before, page, ids[role]) <= 0.02 * len(ids[role]), role
    for role in ("oval", "pipe", "symbol"):
        assert _kept(before, page, ids[role]) == len(ids[role]), role
    # sized by the drawn capitals (romans letters a nominal 6.5 pt with 0.82 caps)
    (scale,) = spans[SCALE]
    assert scale.size * ocr_text.CAP_HEIGHT_EM == pytest.approx(romans.CAP_SHARE * 6.5, rel=0.15)


def _sheet_number_page(font: str) -> tuple[PageData, list[int]]:
    """Notes lettered small (3 pt) and a sheet number lettered large (40 pt): the full stop of
    the number is about as large as a letter of the notes."""
    pb = PageBuilder(width=900, height=600)
    for k in range(12):
        shx(pb, NOTE, (30, 40 + 6 * k), size=3.0, font=font)
    ids = shx(pb, "P1.0", (600, 500), size=40.0, font=font)
    return pb.page(), ids


@pytest.mark.parametrize("font", ["shx", "romans"])
def test_the_point_of_large_text_stays_with_its_text(font):
    page, ids = _sheet_number_page(font)
    g = stroke_text.stroke_glyphs(page)
    seg_glyph = dict(zip(g.seg_ids.tolist(), g.chain_glyph[g.seg_chain].tolist()))
    number = {seg_glyph[i] for i in ids}
    assert len(number) == 4  # P, 1, the point, 0
    point = min(number, key=lambda k: stroke_text._size(g.glyph_boxes[k:k + 1])[0])
    # letter-sized next to the notes: it would have been read on its own ("P1" and "0")
    assert stroke_text._size(g.glyph_boxes[point:point + 1])[0] >= stroke_text.LONE_SIZE_RANGE[0] * g.cap
    assert point not in set(g.lone.tolist())
    assert any(point in idx for idx, _v in g.lines)  # punctuation of the "P1" line
    (region,) = [r for r in stroke_text._regions(g) if number & set(r.glyphs.tolist())]
    assert number <= set(region.glyphs.tolist())  # read as one: "P1.0"


def test_the_point_of_a_large_sheet_number_is_read():
    page, _ids = _sheet_number_page("romans")
    stroke_text.recover_stroked_text(page)
    assert "P1.0" in _by_text(page)


def test_letters_next_to_a_large_line_are_not_its_punctuation():
    """A small tag beside large lettering (or beside two long strokes of linework that pass
    for a line of large glyphs) keeps its own letters: alike in size, close to each other."""
    pb = PageBuilder(width=600, height=400)
    for k in range(8):
        shx(pb, NOTE, (30, 40 + 12 * k), size=6.0)
    big = shx(pb, "LEVEL", (100, 300), size=40.0)
    tag = shx(pb, "VS-1", (240, 290), size=4.0)  # in the band of the large line, past its end
    g = stroke_text.stroke_glyphs(pb.page())
    seg_glyph = dict(zip(g.seg_ids.tolist(), g.chain_glyph[g.seg_chain].tolist()))
    big_glyphs = {seg_glyph[i] for i in big}
    (big_line,) = [set(idx.tolist()) for idx, _v in g.lines if big_glyphs & set(idx.tolist())]
    assert not {seg_glyph[i] for i in tag} & big_line


def _span(text: str, size: float) -> TextSpan:
    return TextSpan(id=0, text=text, bbox=(0.0, 0.0, 10.0, size), size=size, angle=0.0, font=ocr_text.FONT)


def test_reads_consume_only_at_a_lettering_height_the_sheet_uses():
    notes = [_span("ALL PIPING SHALL BE CONCEALED", 4.0), _span("UNLESS NOTED OTHERWISE", 4.2)]
    reads = notes + [
        _span("WC", 4.1),  # a tag at the notes' height
        _span("LEH", 40.0), _span("TY31", 42.0),  # linework read as short words, far larger
        _span("MERIDIAN", 7.0),  # a word within COMMON_FAR_RATIO of the notes
        _span("ENGINEERS", 9.5),  # ... and one further away
        _span("100", 3.5),  # a room number a little smaller than the notes
    ]
    consumes = stroke_text._corroborated(reads, [True] * len(reads))
    assert consumes == [True, True, True, False, False, True, False, True]
    # a sheet with no common lettering height (linework read as text, a logo): nothing goes
    lone = [_span("HENDERSON", 5.5), _span("ENGINEERS", 3.4), _span("IIT", 8.9), _span("4Q1", 10.4)]
    assert stroke_text._corroborated(lone, [True] * 4) == [False] * 4
    # one-letter reads were never allowed to consume
    assert stroke_text._corroborated(notes + [_span("A", 4.0)], [True, True, False]) == [True, True, False]


def test_short_reads_take_strokes_only_drawn_with_the_sheets_lettering_pens():
    """Room numbers or dimensions in a pen of their own still consume when that pen letters
    enough of the sheet; a short read in a pen that draws little text keeps its strokes."""
    dim_pen, symbol_pen = "w0.30|#000000||DIM", "w0.60|#0000ff||"

    def spans_of(pb: PageBuilder, ids: list[int], text: str) -> TextSpan:
        xs = [v for i in ids for v in (pb.segments[i].x1, pb.segments[i].x2)]
        ys = [v for i in ids for v in (pb.segments[i].y1, pb.segments[i].y2)]
        cap = max(ys) - min(ys)
        return TextSpan(id=0, text=text, bbox=(min(xs), min(ys), max(xs), max(ys)),
                        size=cap / ocr_text.CAP_HEIGHT_EM, angle=0.0, font=ocr_text.FONT)

    pb = PageBuilder(width=600, height=400)
    spans: list[TextSpan] = []
    roles: dict = {}
    for k in range(3):
        ids = shx(pb, "CONCEALED IN WALLS", (30, 40 + 12 * k), size=6.0)
        spans.append(spans_of(pb, ids, "CONCEALED IN WALLS"))
    roles["dims"] = [shx(pb, "28'-0\"", (30 + 60 * k, 150), size=6.0, pen=dim_pen) for k in range(5)]
    for ids in roles["dims"]:
        spans.append(spans_of(pb, ids, "28'-0\""))
    roles["symbol"] = shx(pb, "XI", (30, 250), size=6.0, pen=symbol_pen)
    spans.append(spans_of(pb, roles["symbol"], "XI"))
    before = pb.page()
    page = pb.page()
    page.segments = [type(s)(**vars(s)) for s in page.segments]
    g = stroke_text.stroke_glyphs(page)
    stroke_text.strip_text_strokes(page, g, spans)
    assert all(_kept(before, page, ids) == 0 for ids in roles["dims"])  # 5 x 3 digits in the DIM pen
    assert _kept(before, page, roles["symbol"]) == len(roles["symbol"])


def _spaced_read(text: str, read: str, font: str, stretch: float) -> str:
    """``read`` as the OCR's reading of ``text`` drawn ``stretch`` times as wide as the font
    sets it, with the word spaces put back from the geometry (``stroke_text._spaced``)."""
    pb = PageBuilder(width=600, height=400)
    for k in range(6):
        shx(pb, NOTE, (30, 40 + 12 * k), size=6.0, font=font)
    size = 8.0
    if font == "romans":
        width = stretch * romans.nominal_width(text) * romans.CAP_SHARE * size
        strokes = romans.layout(text, size, target_width=width)
    else:
        width = stretch * shxfont.nominal_width(text) * 0.72 * size / shxfont.CAP_UNITS
        strokes = shxfont.layout(text, 0.72 * size, target_width=width)
    for st in strokes:
        pb.add_polyline([(100 + x, 300 - y) for x, y in st], TEXT)
    g = stroke_text.stroke_glyphs(pb.page())
    (r,) = [r for r in stroke_text._regions(g) if r.box[1] < 300 < r.box[3]]
    xs = [x for st in strokes for x, _y in st]
    cap = 0.72 * size if font == "shx" else romans.CAP_SHARE * size
    span = TextSpan(id=0, text=read, bbox=(100 + min(xs) - 1, 300 - 0.9 * size, 100 + max(xs) + 1, 301),
                    size=cap / ocr_text.CAP_HEIGHT_EM, angle=0.0, font=ocr_text.FONT)
    return stroke_text._spaced(span, g, r).text


def test_word_spaces_the_ocr_dropped_are_put_back_from_the_gaps():
    """Widely spaced lettering reads as one word; the drawn letters show where the words end."""
    assert _spaced_read("HOT WATER RETURN", "HOTWATERRETURN", "romans", 2.2) == "HOT WATER RETURN"
    # ... but a narrow letter (I, 1) in a fixed-pitch font is no word gap, and a read that
    # already has its spaces, or whose letters do not match the glyphs one to one, is kept
    assert _spaced_read("PIPING 1/2", "PIPING1/2", "shx", 1.0) == "PIPING 1/2"
    assert _spaced_read("MINIMUM", "MINIMUM", "shx", 1.0) == "MINIMUM"
    assert _spaced_read("HOT WATER", "HOT WATER", "romans", 2.2) == "HOT WATER"
    assert _spaced_read("HOT WATER", "HOTWATR", "romans", 2.2) == "HOTWATR"


def test_widely_spaced_large_lettering_is_read_whole():
    """Large letters spaced too widely to form a line (a project name with wide tracking) are
    still lettering: each has a letter of its size next to it, so all are read, in one region."""
    pb = PageBuilder(width=600, height=400)
    for k in range(8):
        shx(pb, NOTE, (30, 40 + 6 * k), size=3.0, font="romans")
    text = "MUSIC"
    width = 1.6 * romans.nominal_width(text) * romans.CAP_SHARE * 20.0
    ids = []
    for st in romans.layout(text, 20.0, target_width=width):
        first = len(pb.segments)
        pb.add_polyline([(100 + x, 300 - y) for x, y in st], TEXT)
        ids += list(range(first, len(pb.segments)))
    g = stroke_text.stroke_glyphs(pb.page())
    seg_glyph = dict(zip(g.seg_ids.tolist(), g.chain_glyph[g.seg_chain].tolist()))
    letters = {seg_glyph[i] for i in ids}
    in_line = {int(k) for idx, _v in g.lines for k in idx}
    loose = letters - in_line
    assert len(letters) == 5 and len(loose) >= 2  # M, U, S too far apart for a line
    assert loose <= set(g.lone.tolist())  # far larger than the notes, still letters
    (region,) = [r for r in stroke_text._regions(g) if letters & set(r.glyphs.tolist())]
    assert letters <= set(region.glyphs.tolist())


def test_no_space_is_put_beside_a_point():
    """In a fixed-pitch font the point of "P1.1" stands in a cell as wide as a letter's."""
    assert _spaced_read("SHEET P1.1", "SHEET P1.1", "shx", 1.0) == "SHEET P1.1"
    assert _spaced_read("SEE 1/P1.1.", "SEE 1/P1.1.", "shx", 1.0) == "SEE 1/P1.1."
