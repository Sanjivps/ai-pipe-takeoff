"""Glyph accounting (``ocr_text.second_read``): reads the page OCR cut short or read without
their inch mark are read again over all of their glyph outlines; nothing else changes.

Each case draws the text with a real text layer, outlines it like "Microsoft Print to PDF"
(``outline_text``), and hands ``second_read`` a deliberately incomplete first read: the
text layer's span cut down to the outlines the detector would have returned, so the test
does not depend on what the detector happens to miss.
"""
from __future__ import annotations

from dataclasses import replace

import cv2
import numpy as np
import pytest

from app.pipeline import ocr_text, pdf_engine
from app.pipeline import pdf_extract as pe
from app.pipeline.types import PageData, TextSpan
from tests import pdf_testkit as kit
from tests.fixtures.synth.build import outline_text

#: (text, insertion point, rotate, outlines the first read left out at the start, the
#: first read's text, expected text after the second read)
CASES = {
    # a leading '1' the pipe runs into, on vertical text (reads bottom to top)
    "mixed_number": ('1 1/2"CW', (80, 150), 90, 1, '1/2"CW', '1 1/2"CW'),
    # the detector saw only the last letter of a vertical '1"ID'
    "lone_letter": ('1"ID', (160, 150), 90, 3, "D", '1"ID'),
    # '1 1/4"CD' read without its whole number, horizontal
    "horizontal": ('1 1/4"CD', (220, 60), 0, 1, '1/4"CD', '1 1/4"CD'),
}


def _page(text, at, rotate, tmp_path, name):
    """(text-layer page, outlined page, render, px/pt)."""
    doc = kit.Document()
    page = doc.new_page(width=320, height=200)
    page.insert_text(at, text, fontsize=7, fontname="helv", rotate=rotate)
    page.draw_line((10, 190), (310, 190), color=(0, 0, 0), width=0.6)
    for gx in range(20, 300, 40):  # a little linework, like a sheet
        page.draw_line((gx, 15), (gx + 4, 15), color=(0.6, 0.6, 0.6), width=0.2)
    pdf = doc.tobytes()
    plain = _extract(pdf)
    path = tmp_path / f"{name}.pdf"
    path.write_bytes(outline_text(pdf, name))
    outlined = _extract(str(path))
    png = tmp_path / f"{name}.png"
    dpi = pe.render_page(str(path), 0, str(png), 300)
    gray = cv2.imread(str(png), cv2.IMREAD_GRAYSCALE)
    return plain, outlined, gray, dpi / 72.0


def _extract(source) -> PageData:
    with pe.PDF_LOCK, pdf_engine.PdfFile(source) as pdf:
        page = pdf.load_page(0)
        try:
            return pe.extract_page(page, 0)
        finally:
            page.close()


def _glyphs(page: PageData) -> np.ndarray:
    return np.asarray([(*page.paths[i].bbox, len(page.paths[i].seg_ids)) for i in ocr_text.glyph_outlines(page)],
                      dtype=float).reshape(-1, 5)


def _as_read(span: TextSpan, text: str) -> TextSpan:
    return replace(span, text=text, font=ocr_text.FONT)


def _cut(span: TextSpan, glyphs: np.ndarray, skip: int, text: str) -> TextSpan:
    """``span`` as a read of ``text`` covering its outlines but the first ``skip``."""
    if span.angle == 90.0:  # reads bottom to top
        order = np.argsort(-(glyphs[:, 1] + glyphs[:, 3]))
        kept = glyphs[order[skip:]]
        box = (span.bbox[0], kept[:, 1].min() - 0.2, span.bbox[2], kept[:, 3].max() + 0.2)
    else:
        order = np.argsort(glyphs[:, 0] + glyphs[:, 2])
        kept = glyphs[order[skip:]]
        box = (kept[:, 0].min() - 0.2, span.bbox[1], kept[:, 2].max() + 0.2, span.bbox[3])
    return replace(span, text=text, bbox=box, font=ocr_text.FONT)


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_read_cut_short_is_completed(case, tmp_path):
    text, at, rotate, skip, first, want = CASES[case]
    plain, outlined, gray, scale = _page(text, at, rotate, tmp_path, case)
    g = _glyphs(outlined)
    label = g[(g[:, 1] + g[:, 3]) / 2 < 185]  # not the sheet linework
    (span,) = [t for t in plain.texts if t.text.strip()]
    out = ocr_text.second_read(gray, scale, g, [_cut(span, label, skip, first)])
    assert [s.text for s in out] == [want]
    assert out[0].angle == (90.0 if rotate == 90 else 0.0)
    # the new box covers every outline of the label
    x0, y0, x1, y1 = out[0].bbox
    cx, cy = (label[:, 0] + label[:, 2]) / 2, (label[:, 1] + label[:, 3]) / 2
    assert ((cx >= x0) & (cx <= x1) & (cy >= y0) & (cy <= y1)).all()


def test_inch_mark_is_restored_only_when_the_outlines_show_it(tmp_path):
    """'2V' over the outlines of '2"V' becomes '2"V'; '2V' drawn without a mark stays."""
    doc = kit.Document()
    page = doc.new_page(width=200, height=120)
    page.insert_text((40, 60), '2"V', fontsize=7, fontname="helv")
    page.insert_text((120, 60), "2V", fontsize=7, fontname="helv")
    page.draw_line((10, 100), (190, 100), color=(0, 0, 0), width=0.6)
    pdf = doc.tobytes()
    plain = _extract(pdf)
    path = tmp_path / "mark.pdf"
    path.write_bytes(outline_text(pdf, "mark"))
    outlined = _extract(str(path))
    glyphs = _glyphs(outlined)
    reads = [_as_read(t, "2V") for t in plain.texts]
    out = ocr_text._inch_mark_evidence  # the rule on its own
    owner = ocr_text._owners(glyphs, reads)
    cap = reads[0].size * ocr_text.CAP_HEIGHT_EM
    with_mark = out("2V", 0.0, glyphs[owner == 0], cap)
    without = out("2V", 0.0, glyphs[owner == 1], cap)
    assert (with_mark, without) == ('2"V', None)
    # never in free text or for a fraction (labels.py restores those)
    assert out("2 V", 0.0, glyphs[owner == 0], cap) is None
    assert out("PIPE", 0.0, glyphs[owner == 0], cap) is None


def test_numbers_already_read_are_not_changed(tmp_path):
    """A dimension read '1356' is never re-read as "135'-6\"" (nothing is inserted inside a
    number), and a lone letter stacked over another line ('N' over 'O') stays one letter."""
    assert not ocr_text._keeps_numbers("1356", "135'-6\"")
    assert ocr_text._keeps_numbers('1/2"CW', '1 1/2"CW')
    assert ocr_text._keeps_numbers("2V", '2"V')
    assert not ocr_text._keeps_numbers("2", "2$")  # noise characters are never added
    assert not ocr_text._keeps_numbers("70 LF", "70 LF (")  # nor an unbalanced parenthesis
    assert not ocr_text._keeps_numbers("1/2CW", "1/4CW")
    doc = kit.Document()
    page = doc.new_page(width=200, height=120)
    page.insert_text((60, 50), "N", fontsize=7, fontname="helv")
    page.insert_text((60, 58), "O", fontsize=7, fontname="helv")
    page.draw_line((10, 100), (190, 100), color=(0, 0, 0), width=0.6)
    pdf = doc.tobytes()
    plain = _extract(pdf)
    path = tmp_path / "stack.pdf"
    path.write_bytes(outline_text(pdf, "stack"))
    outlined = _extract(str(path))
    png = tmp_path / "stack.png"
    dpi = pe.render_page(str(path), 0, str(png), 300)
    gray = cv2.imread(str(png), cv2.IMREAD_GRAYSCALE)
    n = next(t for t in plain.texts if t.text == "N")
    out = ocr_text.second_read(gray, dpi / 72.0, _glyphs(outlined), [_as_read(n, "N")])
    assert [s.text for s in out] == ["N"]


def test_complete_reads_are_left_alone(tmp_path):
    text, at, rotate, _skip, _first, _want = CASES["horizontal"]
    plain, outlined, gray, scale = _page(text, at, rotate, tmp_path, "whole")
    (span,) = [t for t in plain.texts if t.text.strip()]
    read = replace(span, font=ocr_text.FONT)
    assert ocr_text.second_read(gray, scale, _glyphs(outlined), [read]) == [read]


def _part(span: TextSpan, glyphs: np.ndarray, i0: int, i1: int, text: str) -> TextSpan:
    """``span`` as a read of ``text`` over its outlines i0..i1-1 in reading order."""
    if span.angle == 90.0:
        order = np.argsort(-(glyphs[:, 1] + glyphs[:, 3]))
        g = glyphs[order[i0:i1]]
        box = (span.bbox[0], g[:, 1].min() - 0.2, span.bbox[2], g[:, 3].max() + 0.2)
    else:
        order = np.argsort(glyphs[:, 0] + glyphs[:, 2])
        g = glyphs[order[i0:i1]]
        box = (g[:, 0].min() - 0.2, span.bbox[1], g[:, 2].max() + 0.2, span.bbox[3])
    return replace(span, text=text, bbox=box, font=ocr_text.FONT)


@pytest.mark.parametrize("rotate", [0, 90])
def test_one_label_read_as_two_pieces_is_joined(rotate, tmp_path):
    """'(E)' and ')3/4"CD' read separately (the detector cut the label at the ')') are one
    label; two words a space apart stay two reads."""
    plain, outlined, gray, scale = _page('(E)3/4"CD  RISER', (60, 120) if rotate == 0 else (150, 170), rotate,
                                         tmp_path, f"seam{rotate}")
    g = _glyphs(outlined)
    label = g[(g[:, 1] + g[:, 3]) / 2 < 185]
    (span,) = [t for t in plain.texts if t.text.strip()]
    n_label = 9  # ( E ) 3 / 4 " C D: the inch mark is one outline in this font
    pieces = [_part(span, label, 0, 3, "(E)"), _part(span, label, 2, n_label, ')3/4"CD'),
              _part(span, label, n_label, len(label), "RISER")]
    out = ocr_text.second_read(gray, scale, g, pieces)
    assert sorted(s.text for s in out) == ['(E)3/4"CD', "RISER"]


def test_pasted_raster_images_are_read_at_their_own_resolution(tmp_path, monkeypatch):
    """A schedule pasted as a 600 dpi picture on an outline sheet: with OCR_IMAGE_REGIONS the
    page reads inside it are replaced by a read of the picture at its own resolution; reads
    outside it, small pictures (logos) and pictures no sharper than the page render stay."""
    doc = kit.Document()
    page = doc.new_page(width=792, height=612)
    page.insert_text((40, 40), "PLUMBING SCHEDULES", fontsize=7, fontname="helv")
    sharp = np.full((int(2.0 * 600 / 72 * 100), int(3.0 * 600 / 72 * 100)), 255, np.uint8)  # 300 x 200 pt
    page.insert_image((400, 300, 700, 500), sharp)
    logo = np.full((300, 300), 255, np.uint8)  # 36 pt square: a logo
    page.insert_image((700, 40, 736, 76), logo)
    path = tmp_path / "pasted.pdf"
    path.write_bytes(doc.tobytes())
    p = _extract(str(path))
    regions = ocr_text.image_regions(str(path), p, 300)
    assert len(regions) == 1
    (box, dpi), = regions
    assert box == pytest.approx((400, 300, 700, 500), abs=1.0) and 500 <= dpi <= 600
    assert ocr_text.image_regions(str(path), p, 600) == []  # the page render is as sharp already

    def fake_read(gray, px_per_pt, glyphs=None, cache_dir=None):
        assert px_per_pt == pytest.approx(dpi / 72.0)
        return [TextSpan(0, "COLD WATER", (10.0, 10.0, 40.0, 14.0), 3.5, 0.0, ocr_text.FONT)]

    monkeypatch.setattr(ocr_text, "read_page_image_cached", fake_read)
    first = [TextSpan(0, "C0LD WATFR", (410.0, 310.0, 440.0, 314.0), 3.5, 0.0, ocr_text.FONT),
             TextSpan(1, "PLUMBING SCHEDULES", (40.0, 35.0, 110.0, 42.0), 7.0, 0.0, ocr_text.FONT)]
    out = ocr_text.read_image_regions(str(path), p, first, 300)
    assert sorted(t.text for t in out) == ["COLD WATER", "PLUMBING SCHEDULES"]
    moved = next(t for t in out if t.text == "COLD WATER")
    assert moved.bbox[0] == pytest.approx(410.0, abs=0.2) and moved.bbox[1] == pytest.approx(310.0, abs=0.2)
