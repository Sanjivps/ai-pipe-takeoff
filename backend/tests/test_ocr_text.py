"""Tests for app.pipeline.ocr_text (reading text drawn as glyph outlines back with OCR).

The OCR tests build small vector pages whose text has been converted to filled glyph
outlines (``outline_text``, the same conversion as the ``plan_outlined`` fixture, i.e.
what "Microsoft Print to PDF" produces) and compare the recovered spans with the spans of
the original text layer.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from app.pipeline import ocr_text, orchestrator, pdf_engine
from app.pipeline import pdf_extract as pe
from app.pipeline.types import PageData, Segment, Style, TextSpan, VPath
from tests import pdf_testkit as kit
from tests.fixtures.synth.build import outline_text

GENERATED = Path(__file__).resolve().parent / "fixtures" / "generated"

#: (text, insertion point, rotate) of the labels on the test page; rotate 90 reads
#: bottom-to-top (angle 90), 270 top-to-bottom (angle -90).
LABELS = [
    ('2"V', (60, 60), 0),
    ('3/4"CW', (140, 60), 0),
    ('1 1/4"CD', (240, 60), 0),
    ("WC", (60, 120), 0),
    ('1/2"HWR', (330, 150), 90),
    ('4"S', (370, 90), 270),
    ('3"V', (157, 177), 0),  # inlaid in a dashed vent line (see _labels_pdf)
]
NOTES = [
    "1. CONNECT NEW 4\" SANITARY PIPE TO EXISTING MAIN. FIELD VERIFY EXACT SIZE.",
    "2. PROVIDE CLEANOUTS AT THE BASE OF ALL STACKS AND AT CHANGES OF DIRECTION.",
]


def _labels_pdf(outlined: bool) -> bytes:
    doc = kit.Document()
    page = doc.new_page(width=420, height=260)
    for text, (x, y), rotate in LABELS:
        page.insert_text((x, y), text, fontsize=7, fontname="helv", rotate=rotate)
    for k, line in enumerate(NOTES):
        page.insert_text((20, 220 + 10 * k), line, fontsize=6, fontname="helv")
    # a pipe running into the side of a label, and a dashed vent line with the label in a gap
    page.draw_line((20, 57.5), (59, 57.5), color=(0, 0, 0), width=0.6)
    page.draw_line((40, 175), (155, 175), color=(0, 0, 0), width=0.6, dashes="[3 1.5] 0")
    page.draw_line((172, 175), (300, 175), color=(0, 0, 0), width=0.6, dashes="[3 1.5] 0")
    for x in range(20, 400, 40):  # enough linework for a vector page
        for y in range(20, 200, 30):
            page.draw_line((x, y), (x + 4, y), color=(0.6, 0.6, 0.6), width=0.2)
    pdf = doc.tobytes()
    return outline_text(pdf, "ocr-test") if outlined else pdf


def _extract(source) -> PageData:
    """``pdf_extract.extract_page`` of the first page of a PDF (path or bytes)."""
    with pe.PDF_LOCK, pdf_engine.PdfFile(source) as pdf:
        page = pdf.load_page(0)
        try:
            return pe.extract_page(page, 0)
        finally:
            page.close()


@pytest.fixture(scope="module")
def pages(tmp_path_factory) -> tuple[PageData, PageData, Path]:
    """(original page with text, outlined page after OCR, outlined pdf path)."""
    folder = tmp_path_factory.mktemp("ocr")
    original = _extract(_labels_pdf(False))
    path = folder / "outlined.pdf"
    path.write_bytes(_labels_pdf(True))
    page = _extract(str(path))
    assert not page.texts and ocr_text.needs_ocr(page)
    ocr_text.recover_page_text(str(path), page, dpi=300)
    return original, page, path


def _find(page: PageData, text: str) -> TextSpan:
    hits = [t for t in page.texts if t.text == text]
    assert hits, (text, sorted(t.text for t in page.texts))
    return hits[0]


# ============================================================================= OCR

@pytest.mark.parametrize("text", [lab[0] for lab in LABELS])
def test_labels_are_read_with_angle_box_and_size(pages, text):
    original, page, _ = pages
    want, got = _find(original, text), _find(page, text)
    assert got.font == "OCR"
    assert got.angle == pytest.approx(want.angle)
    assert got.size == pytest.approx(want.size, rel=0.2)
    # same place: centers within a point, length along the text within 15 %
    for k in (0, 1):
        assert (got.bbox[k] + got.bbox[k + 2]) / 2 == pytest.approx((want.bbox[k] + want.bbox[k + 2]) / 2, abs=1.0)
    along = 0 if want.angle == 0 else 1
    assert got.bbox[along + 2] - got.bbox[along] == pytest.approx(want.bbox[along + 2] - want.bbox[along], rel=0.15)


def test_pipe_running_into_a_label_is_not_part_of_it(pages):
    _, page, _ = pages
    span = _find(page, '2"V')  # the pipe ends right at the "2"
    assert span.bbox[0] > 58.0


def test_notes_are_read(pages):
    _, page, _ = pages
    texts = [t.text for t in page.texts]
    assert any(t.startswith("1. CONNECT NEW 4\" SANITARY PIPE") for t in texts), texts
    assert any("CLEANOUTS" in t for t in texts), texts


def test_recovered_text_replaces_the_glyph_outlines(pages):
    _, page, _ = pages
    assert ocr_text.glyph_outline_count(page) < 10
    assert not ocr_text.needs_ocr(page)
    assert ocr_text.WARN_OCR_USED in page.warnings
    _check_geometry(page)


def test_extraction_hook_caches_the_recovered_text(pages, tmp_path, data_dir):
    _, _, path = pages
    messages: list[str] = []
    from app.config import reset_settings

    reset_settings()  # DATA_DIR from the data_dir fixture
    reader = orchestrator._page_reader(path, tmp_path, lambda f, m=None: messages.append(m or ""))
    try:
        (stub,) = pe.extract_document(str(path), str(tmp_path / "o"), render_dpi=36, keep_geometry=False,
                                      page_hook=reader.hook)
        reader.finish([stub])
    finally:
        reader.close()
    assert "Reading the text on sheet 1 of 1" in messages
    assert list((data_dir / "ocr_cache").rglob("*.json.gz")), "the reading is remembered for the next upload"
    assert ocr_text.WARN_OCR_USED in stub.warnings
    cached = pe.load_page(str(tmp_path / "o"), 0)
    assert {'2"V', "WC"} <= {t.text for t in cached.texts}
    assert not list((tmp_path).glob("ocr-*")), "the OCR render must not be left behind"


def test_text_layer_pages_are_left_alone(tmp_path):
    path = tmp_path / "text.pdf"
    path.write_bytes(_labels_pdf(False))
    page = _extract(str(path))
    before = [t.text for t in page.texts]
    assert ocr_text.recover_drawn_text(str(path), page) is None
    assert [t.text for t in page.texts] == before and not page.warnings


def test_disabled_or_failing_ocr_becomes_a_sheet_warning(pages, monkeypatch):
    _, _, path = pages
    page = _extract(str(path))
    assert ocr_text.recover_drawn_text(str(path), page, enabled=False) is None
    assert page.warnings == [ocr_text.WARN_OCR_OFF] and not page.texts

    def boom(*_a, **_k):
        raise RuntimeError("engine exploded")

    monkeypatch.setattr(ocr_text, "recover_page_text", boom)
    page = _extract(str(path))
    assert ocr_text.recover_drawn_text(str(path), page) is None
    assert page.warnings == [ocr_text.WARN_OCR_FAILED]


def test_existing_text_is_not_duplicated():
    page = PageData(index=0, width=100, height=100, rotation=0, has_vector=True, is_raster=False, image="",
                    image_dpi=0, thumb="", texts=[TextSpan(id=7, text="WC", bbox=(10, 10, 20, 15), size=4, angle=0)])
    spans = [TextSpan(0, "WC", (10.2, 10.1, 20.1, 15.2), 4.1, 0, "OCR"), TextSpan(1, "LV", (40, 10, 48, 15), 4, 0, "OCR")]
    assert ocr_text.merge_spans(page, spans) == 1
    assert [(t.id, t.text) for t in page.texts] == [(7, "WC"), (8, "LV")]


def test_self_check():
    assert "WC 2 SAN@0" in ocr_text.self_check()


# ========================================================================= helpers

@pytest.mark.parametrize("raw, clean", [
    ('1/2"HWR—', '1/2"HWR'),
    ('—11/2"CW', '1 1/2"CW'),
    ('+1/2"CW', '1/2"CW'),
    ('3/4°CW', '3/4"CW'),
    ('314"HW', '3/4"HW'),
    ('112"HW', '1/2"HW'),
    ('2"\'\'V', '2"V'),
    ("wC", "WC"),
    ('4"ST Cl', '4"ST CI'),  # sans-serif I read as l inside capitals
    ('4"Cl', '4"CI'),
    ("lAV", "IAV"),
    ("Clean", "Clean"),  # a lowercase word keeps its l
    ("l", "l"),
    ("P2.0", "P2.0"),
    ("1.", "1."),
    ("NOTES:", "NOTES:"),
    ('(12\'-6" AFF)', '(12\'-6" AFF)'),
    ('13/16"', '13/16"'),
    ("11/2/2018", "11/2/2018"),
    ("SCALE：1/4\"＝1'-0\"", "SCALE:1/4\"=1'-0\""),
    ("SCALE: 1/4° = 1'-0°", "SCALE: 1/4\" = 1'-0\""),
    ("SCALE: 1/2* = 1'-0*", "SCALE: 1/2\" = 1'-0\""),
    ("1/2*CW", "1/2*CW"),
    ("45°", "45°"),
    ("南", ""),
    ("--", ""),
    ("mmm", "mmm"),
])
def test_clean_text(raw, clean):
    assert ocr_text.clean_text(raw) == clean


def _page_with_paths(boxes, texts=(), fill="#000000", raster=False) -> PageData:
    paths, segs = [], []
    for k, (x0, y0, x1, y1) in enumerate(boxes):
        start = len(segs)
        for a, b in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
            segs.append(Segment(len(segs), a[0], a[1], b[0], b[1], f"fill|{fill}|", k))
        paths.append(VPath(k, (x0, y0, x1, y1), "", fill, True, list(range(start, len(segs))), 0, k))
    # one stroked pipe that must survive
    segs.append(Segment(len(segs), 0, 90, 100, 90, "w0.70|#000000||", len(paths)))
    paths.append(VPath(len(paths), (0, 90, 100, 90), "w0.70|#000000||", None, False, [len(segs) - 1], 0, len(paths)))
    styles = {f"fill|{fill}|": Style(f"fill|{fill}|", 0, "none", ""),
              "w0.70|#000000||": Style("w0.70|#000000||", 0.7, "#000000", "")}
    return PageData(index=0, width=200, height=100, rotation=0, has_vector=True, is_raster=raster, image="",
                    image_dpi=0, thumb="", styles=styles, paths=paths, segments=segs, texts=list(texts))


def _glyph_row(n, x=10.0, y=10.0, step=3.0):
    return [(x + k * step, y, x + k * step + 2.0, y + 3.0) for k in range(n)]


def _check_geometry(page: PageData) -> None:
    for i, p in enumerate(page.paths):
        assert p.id == i
        for sid in p.seg_ids:
            assert page.segments[sid].path_id == i
    assert [s.id for s in page.segments] == list(range(len(page.segments)))
    assert {s.style for s in page.segments} <= set(page.styles)


def test_needs_ocr_counts_glyph_outlines_against_real_text():
    glyphs = _glyph_row(150)
    assert ocr_text.needs_ocr(_page_with_paths(glyphs))
    assert not ocr_text.needs_ocr(_page_with_paths(glyphs[:50]))  # a few filled symbols
    assert not ocr_text.needs_ocr(_page_with_paths(glyphs, raster=True))
    assert not ocr_text.needs_ocr(_page_with_paths(glyphs, fill="#ffffff"))  # white masks
    text = [TextSpan(k, "PLUMBING NOTE", (0, 0, 1, 1), 4, 0) for k in range(5)]  # 60 real characters
    assert not ocr_text.needs_ocr(_page_with_paths(glyphs, text))


def test_strip_text_outlines_renumbers_geometry():
    glyphs = _glyph_row(5) + _glyph_row(4, y=40)
    covered = TextSpan(0, "ABCDE", (9, 9, 26, 14), 4, 0, "OCR")
    page = _page_with_paths(glyphs, [covered])
    assert ocr_text.strip_text_outlines(page) == 5
    assert len(page.paths) == 5 and page.paths[-1].style == "w0.70|#000000||"
    assert [p.bbox for p in page.paths[:4]] == glyphs[5:]
    _check_geometry(page)
    real = _page_with_paths(glyphs, [TextSpan(0, "ABCDE", (9, 9, 26, 14), 4, 0, "helv")])
    assert ocr_text.strip_text_outlines(real) == 0  # only OCR text replaces outlines


def test_glyph_lines_groups_rows_and_columns():
    row = _glyph_row(4)  # horizontal: 2 x 3 pt glyphs, 1 pt apart
    col = [(100.0, 50.0 + 3.0 * k, 103.0, 52.0 + 3.0 * k) for k in range(3)]  # vertical text
    lone = [(150.0, 80.0, 152.0, 83.0)]
    stacked = _glyph_row(3, y=20.0, x=40.0) + _glyph_row(3, y=24.5, x=40.0)  # two lines, 1.5 pt apart
    boxes = np.array(row + col + lone + stacked, dtype=float)
    lines = sorted((sorted(idx.tolist()), vertical) for idx, vertical in ocr_text.glyph_lines(boxes))
    assert lines == [([0, 1, 2, 3], False), ([4, 5, 6], True), ([8, 9, 10], False), ([11, 12, 13], False)]


def test_strips_cover_the_page_with_overlap():
    for length in (100, 1280, 1281, 3300, 5100, 13000):
        windows = ocr_text._cover(length, ocr_text.STRIP_PX, ocr_text.STRIP_OVERLAP_PX)
        assert windows[0][0] == 0 and windows[-1][1] == length
        for (a0, a1), (b0, b1) in zip(windows, windows[1:]):
            assert a1 - b0 >= ocr_text.STRIP_OVERLAP_PX and b1 - b0 <= ocr_text.STRIP_PX


@pytest.mark.parametrize("raw, snapped", [(0.4, 0.0), (-3.0, 0.0), (89.0, 90.0), (-91.5, -90.0), (179.0, 180.0),
                                          (-178.0, 180.0), (30.0, 30.0), (61.2, 61.2)])
def test_snap_angle(raw, snapped):
    assert ocr_text._snap_angle(raw) == snapped


def test_plan_outlined_fixture_has_no_text_layer():
    page = _extract(str(GENERATED / "plan_outlined.pdf"))
    assert not page.texts and page.has_vector and ocr_text.needs_ocr(page)
    halfsize = _extract(str(GENERATED / "plan_halfsize.pdf"))
    assert not ocr_text.needs_ocr(halfsize)


def test_lone_wide_capitals_are_read_from_their_glyph_outlines(tmp_path, monkeypatch):
    """A lone letter the detector skips (a schedule's 'W' waste column header) is read from its
    outline; W and M are wider than they are tall and must not be taken for symbols."""
    doc = kit.Document()
    page = doc.new_page(width=200, height=120)
    for text, x in (("W", 40), ("M", 90), ("V", 140)):
        page.insert_text((x, 60), text, fontsize=6, fontname="helv")
    for x in range(10, 190, 20):  # some linework, like a sheet
        page.draw_line((x, 100), (x + 6, 100), color=(0.6, 0.6, 0.6), width=0.2)
    path = tmp_path / "lone.pdf"
    path.write_bytes(outline_text(doc.tobytes(), "lone-test"))
    p = _extract(str(path))
    glyphs = np.asarray([(*p.paths[i].bbox, len(p.paths[i].seg_ids)) for i in ocr_text.glyph_outlines(p)],
                        dtype=float).reshape(-1, 5)
    assert len(glyphs) == 3
    png = tmp_path / "lone.png"
    dpi = pe.render_page(str(path), 0, str(png), 300)
    import cv2
    gray = cv2.imread(str(png), cv2.IMREAD_GRAYSCALE)
    cap = float(np.median(glyphs[:, 3] - glyphs[:, 1]))
    with ocr_text._ENGINE_LOCK:
        reads = ocr_text._read_glyph_lines(ocr_text._engine(), gray, dpi / 72.0, glyphs, cap)
    assert sorted(r.text for r in reads) == ["M", "V", "W"]
    assert all(r.lone for r in reads)
