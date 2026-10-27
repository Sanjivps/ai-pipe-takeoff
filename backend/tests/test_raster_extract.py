"""Tests for app.pipeline.raster_extract (tracing scanned sheets into the PageData contract)
and the parallel page reading in app.pipeline.ocr_text.

Synthetic scans are drawn with known geometry (``_scan``: lines of several weights, a
dashed line, isometric lines, a tag circle and a hexagon on paper with uneven lighting,
noise and JPEG artefacts at 170 dpi, like the client's scanned set) and traced without
OCR, so the geometry is checked exactly. One test reads a crop of the ``set_raster``
fixture with the real OCR. Tests on the client's scanned set skip when ``samples/`` is
absent (client data is never committed) and assert numbers only.
"""
from __future__ import annotations

import math
import sys
import types
from pathlib import Path

import cv2
import numpy as np
import pytest

from app.pipeline import ocr_text, orchestrator, pdf_extract, raster_extract as rx
from app.pipeline.types import (
    DetectedFixture,
    DetectedPipe,
    PageData,
    ScaleInfo,
    SheetAnalysis,
    SheetMeta,
    TextSpan,
)

GENERATED = Path(__file__).resolve().parent / "fixtures" / "generated"
SAMPLES = Path(__file__).resolve().parents[2] / "samples"

DPI = 170.0
W_PT, H_PT = 360.0, 240.0
S = DPI / 72.0

#: (p1, p2, width pt, dash pattern pt or None) drawn on the synthetic scan.
LINES = [
    ((20, 40), (300, 40), 1.4, None),  # heavy main
    ((20, 80), (300, 80), 0.5, None),  # thin pipe
    ((20, 120), (300, 120), 0.6, (3.0, 1.5)),  # dashed vent
    ((330, 20), (330, 220), 0.5, None),  # vertical
    ((40, 220), (40 + 120 * math.cos(math.radians(30)), 220 - 120 * math.sin(math.radians(30))), 0.5, None),  # iso 30
]
CIRCLE = ((200, 180), 7.0)  # tag circle: center, radius (pt)
HEXAGON = ((260, 180), 7.0)


def _draw_line(img: np.ndarray, p1, p2, width: float, dash) -> None:
    x1, y1 = p1
    x2, y2 = p2
    length = math.hypot(x2 - x1, y2 - y1)
    pieces = [(0.0, length)]
    if dash:
        on, off = dash
        pieces, t = [], 0.0
        while t < length:
            pieces.append((t, min(length, t + on)))
            t += on + off
    ux, uy = (x2 - x1) / length, (y2 - y1) / length
    thick = max(1, int(round(width * S)))
    for a, b in pieces:
        pa = (int(round((x1 + ux * a) * S * 8)), int(round((y1 + uy * a) * S * 8)))
        pb = (int(round((x1 + ux * b) * S * 8)), int(round((y1 + uy * b) * S * 8)))
        cv2.line(img, pa, pb, 0, thick, cv2.LINE_AA, shift=3)


def _scan(skew_deg: float = 0.0, seed: int = 1) -> np.ndarray:
    """A 170 dpi grayscale 'scan' of the test drawing (paper tone, gradient, noise, JPEG)."""
    h, w = int(round(H_PT * S)), int(round(W_PT * S))
    img = np.full((h, w), 255, np.uint8)
    for p1, p2, width, dash in LINES:
        _draw_line(img, p1, p2, width, dash)
    (cx, cy), r = CIRCLE
    cv2.circle(img, (int(cx * S * 8), int(cy * S * 8)), int(r * S * 8), 0, max(1, int(round(0.5 * S))), cv2.LINE_AA,
               shift=3)
    (hx, hy), hr = HEXAGON
    for y in (134, 141, 148):  # a field of short ticks: enough linework for a sheet
        for x in range(20, 320, 12):
            _draw_line(img, (x, y), (x + 4, y), 0.5, None)
    hexa = np.array([[(hx + hr * math.cos(math.radians(60 * k))) * S, (hy + hr * math.sin(math.radians(60 * k))) * S]
                     for k in range(6)], np.int32)
    cv2.polylines(img, [hexa], True, 0, max(1, int(round(0.5 * S))), cv2.LINE_AA)
    if skew_deg:
        m = cv2.getRotationMatrix2D((w / 2, h / 2), skew_deg, 1.0)
        img = cv2.warpAffine(img, m, (w, h), borderValue=255)
    rng = np.random.default_rng(seed)
    paper = 235 + 15 * np.linspace(0, 1, w)[None, :]  # uneven lighting / tinted paper
    out = img.astype(np.float32) / 255.0 * paper + rng.normal(0, 4, img.shape)
    out = np.clip(out, 0, 255).astype(np.uint8)
    ok, jpg = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 72])
    assert ok
    return cv2.imdecode(jpg, cv2.IMREAD_GRAYSCALE)


@pytest.fixture(scope="module")
def traced() -> rx.TraceResult:
    return rx.trace_image(_scan(), W_PT, H_PT, dpi=DPI, spans=[])


def _strokes_near(result: rx.TraceResult, p1, p2, tol: float = 1.2) -> list:
    """Open strokes lying along the segment p1-p2 (within ``tol`` pt, same direction)."""
    (x1, y1), (x2, y2) = p1, p2
    ang = math.atan2(y2 - y1, x2 - x1)
    length = math.hypot(x2 - x1, y2 - y1)
    out = []
    for seg in result.segments:
        if result.paths[seg.path_id].closed:
            continue
        a = math.atan2(seg.y2 - seg.y1, seg.x2 - seg.x1)
        if abs((a - ang + math.pi / 2) % math.pi - math.pi / 2) > 0.05:
            continue
        mx, my = (seg.x1 + seg.x2) / 2, (seg.y1 + seg.y2) / 2
        t = ((mx - x1) * (x2 - x1) + (my - y1) * (y2 - y1)) / length
        d = abs((mx - x1) * (y2 - y1) - (my - y1) * (x2 - x1)) / length
        if -tol <= t <= length + tol and d <= tol:
            out.append(seg)
    return out


def _covered(segs: list, p1, p2) -> float:
    (x1, y1), (x2, y2) = p1, p2
    length = math.hypot(x2 - x1, y2 - y1)
    ux, uy = (x2 - x1) / length, (y2 - y1) / length
    iv = sorted(sorted(((s.x1 - x1) * ux + (s.y1 - y1) * uy, (s.x2 - x1) * ux + (s.y2 - y1) * uy)) for s in segs)
    total, end = 0.0, -1e9
    for a, b in iv:
        a, b = max(a, end, 0.0), min(b, length)
        if b > a:
            total += b - a
            end = b
    return total / length


# ============================================================================ geometry

@pytest.mark.parametrize("k", range(len(LINES)))
def test_lines_are_traced_in_place(traced, k):
    p1, p2, _w, _d = LINES[k]
    segs = _strokes_near(traced, p1, p2)
    assert segs, f"line {k} not traced"
    assert _covered(segs, p1, p2) >= 0.95
    # one stroke (dashes merged into one dashed stroke, no fragmentation)
    assert len(segs) <= 2


def test_dashed_line_gets_a_dashed_pen_and_solid_lines_do_not(traced):
    dashed = _strokes_near(traced, *LINES[2][:2])
    assert all(traced.styles[s.style].dashes for s in dashed)
    for k in (0, 1, 3):
        assert not any(traced.styles[s.style].dashes for s in _strokes_near(traced, *LINES[k][:2]))


def test_stroke_weights_separate_heavy_from_thin(traced):
    heavy = {traced.styles[s.style].width for s in _strokes_near(traced, *LINES[0][:2])}
    thin = {traced.styles[s.style].width for s in _strokes_near(traced, *LINES[1][:2])}
    assert min(heavy) > max(thin)
    assert {s.style for s in _strokes_near(traced, *LINES[1][:2])} == {s.style for s in _strokes_near(traced, *LINES[3][:2])}


def test_tag_circle_and_hexagon_become_closed_paths(traced):
    closed = [p for p in traced.paths if p.closed]
    for (cx, cy), r in (CIRCLE, HEXAGON):
        hits = [p for p in closed if p.bbox[0] <= cx <= p.bbox[2] and p.bbox[1] <= cy <= p.bbox[3]]
        assert len(hits) == 1, (cx, cy, [p.bbox for p in closed])
        x0, y0, x1, y1 = hits[0].bbox
        assert x1 - x0 == pytest.approx(2 * r, abs=1.2)
        assert y1 - y0 == pytest.approx(2 * r * (1.0 if (cx, cy) == CIRCLE[0] else math.sin(math.radians(60))), abs=1.2)
    circle = next(p for p in closed if p.bbox[0] <= CIRCLE[0][0] <= p.bbox[2] and p.bbox[1] <= CIRCLE[0][1] <= p.bbox[3])
    assert circle.n_curves > 0  # round: fixture-tag enclosure


def test_paths_and_segments_follow_the_contract(traced):
    for i, p in enumerate(traced.paths):
        assert p.id == i and p.seqno == i and p.style in traced.styles and p.fill is None
        for sid in p.seg_ids:
            seg = traced.segments[sid]
            assert seg.id == sid and seg.path_id == i and seg.style == p.style
            assert 0 <= seg.x1 <= W_PT and 0 <= seg.y1 <= H_PT
    for key, st in traced.styles.items():
        assert key == f"w{st.width:.2f}|{st.color}|{st.dashes}|{st.layer}"
        assert st.layer in ("", rx.LAYER_GRID, rx.LAYER_WALL, rx.LAYER_OUTLINE, rx.LAYER_DUCT, rx.LAYER_SYMBOL,
                            rx.LAYER_ANNO)


def test_text_ink_is_not_traced_as_strokes():
    img = _scan()
    cv2.putText(img, "WC 4", (int(100 * S), int(160 * S)), cv2.FONT_HERSHEY_SIMPLEX, 0.9, 0, 2, cv2.LINE_AA)
    box = (98.0, 150.0, 150.0, 162.0)
    span = TextSpan(id=0, text="WC 4", bbox=box, size=8.0, angle=0.0, font="OCR")
    with_text = rx.trace_image(img, W_PT, H_PT, dpi=DPI, spans=[span])
    inside = [s for s in with_text.segments
              if box[0] <= (s.x1 + s.x2) / 2 <= box[2] and box[1] <= (s.y1 + s.y2) / 2 <= box[3]]
    assert not inside
    assert [t.text for t in with_text.texts] == ["WC 4"] and with_text.texts[0].font == "OCR"


def test_skew_is_estimated_and_coordinates_stay_on_the_image():
    img = _scan(skew_deg=0.8)
    from app.pipeline.raster_extract import darkness

    ink = darkness(img, S) >= rx.INK_DARKNESS
    assert rx.estimate_skew(ink) == pytest.approx(0.8, abs=0.15)
    assert rx.estimate_skew(darkness(_scan(), S) >= rx.INK_DARKNESS) == 0.0
    res = rx.trace_image(img, W_PT, H_PT, dpi=DPI, spans=[])
    # the heavy main, rotated about the image centre, is still found where the image shows it
    m = cv2.getRotationMatrix2D((W_PT / 2, H_PT / 2), 0.8, 1.0)
    p1, p2 = (m @ np.array([*LINES[0][0], 1.0]), m @ np.array([*LINES[0][1], 1.0]))
    assert _covered(_strokes_near(res, tuple(p1), tuple(p2), tol=1.5), tuple(p1), tuple(p2)) >= 0.9


def test_blank_page_traces_nothing():
    res = rx.trace_image(np.full((200, 300), 240, np.uint8), 300 / S, 200 / S, dpi=DPI, spans=[])
    assert not res.segments and not res.paths


# ========================================================================== page entry

def _raster_pdf(tmp_path: Path, dpi: int = 170) -> Path:
    """A one-page PDF holding only the synthetic scan (a 'scanned' sheet)."""
    import pikepdf

    from app import pdfdraw

    img = _scan()
    ok, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])
    out = pikepdf.new()
    page = pdfdraw.new_page(out, W_PT, H_PT)
    image = out.make_stream(jpg.tobytes(), Type=pikepdf.Name.XObject, Subtype=pikepdf.Name.Image,
                            Width=img.shape[1], Height=img.shape[0], ColorSpace=pikepdf.Name.DeviceGray,
                            BitsPerComponent=8, Filter=pikepdf.Name.DCTDecode)
    page.obj.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=image))
    page.obj.Contents = out.make_stream(f"q\n{W_PT} 0 0 {H_PT} 0 0 cm\n/Im0 Do\nQ\n".encode())
    path = tmp_path / "scan.pdf"
    out.save(str(path))
    return path


def _extract(path: Path) -> PageData:
    with pdf_extract.PDF_LOCK, pdf_extract.open_pdf(str(path)) as pdf:
        pg = pdf.load_page(0)
        try:
            return pdf_extract.extract_page(pg, 0)
        finally:
            pg.close()


def test_scanned_page_is_traced_in_place(tmp_path):
    path = _raster_pdf(tmp_path)
    page = _extract(path)
    assert page.is_raster and not page.has_vector and not page.segments
    has_image, dpi = rx.scan_info(str(path), 0)
    assert has_image and dpi == pytest.approx(DPI, rel=0.01)
    stats = rx.trace_raster_page(str(path), page, ocr=lambda img, s: [])
    assert stats is not None and stats.dpi == pytest.approx(DPI, rel=0.01)
    assert page.is_raster and page.has_vector and rx.is_traced(page)
    assert rx.WARN_RASTER_TRACED in page.warnings
    assert not rx.as_vector(page).is_raster and page.is_raster  # a view, the page keeps its flag
    segs = _strokes_near(rx.TraceResult(page.styles, page.paths, page.segments, [], stats), *LINES[0][:2])
    assert _covered(segs, *LINES[0][:2]) >= 0.95


def test_pages_without_a_scan_are_left_alone(tmp_path):
    path = _raster_pdf(tmp_path)
    vector = PageData(index=0, width=W_PT, height=H_PT, rotation=0, has_vector=True, is_raster=False, image="",
                      image_dpi=0, thumb="")
    assert rx.trace_raster_page(str(path), vector) is None
    assert rx.trace_raster_page(str(path), _extract(path), enabled=False) is None
    # flagged raster but nothing placed on it (e.g. a fake page in API tests): untouched
    from tests import pdf_testkit as kit

    doc = kit.Document()
    doc.new_page(width=200, height=200).draw_line((10, 10), (100, 10), width=1)
    blank = tmp_path / "blank.pdf"
    blank.write_bytes(doc.tobytes())
    page = PageData(index=0, width=200, height=200, rotation=0, has_vector=False, is_raster=True, image="",
                    image_dpi=0, thumb="")
    assert rx.trace_raster_page(str(blank), page) is None and not page.warnings


def test_failing_trace_becomes_a_warning(tmp_path, monkeypatch):
    path = _raster_pdf(tmp_path)
    page = _extract(path)

    def boom(*_a, **_k):
        raise RuntimeError("tracer exploded")

    monkeypatch.setattr(rx, "trace_image", boom)
    assert rx.trace_raster_page(str(path), page) is None
    assert page.warnings == [rx.WARN_RASTER_FAILED] and not page.has_vector


def test_confidence_is_lowered_and_the_sheet_says_why():
    analysis = SheetAnalysis(meta=SheetMeta(), views=[], scale=ScaleInfo(),
                             pipes=[DetectedPipe(points=[(0, 0), (10, 0)], system="SAN", confidence=0.9)],
                             fixtures=[DetectedFixture(bbox=(0, 0, 5, 5), type="water_closet", confidence=0.95)])
    rx.adjust_analysis(analysis)
    assert analysis.pipes[0].confidence <= rx.CONFIDENCE_CAP and analysis.fixtures[0].confidence <= rx.CONFIDENCE_CAP
    assert analysis.warnings[0] == rx.WARN_RASTER_TRACED
    assert analysis.warnings[0].startswith("Detected from a scanned image — check sizes and runs")
    rx.adjust_analysis(analysis)
    assert analysis.warnings.count(rx.WARN_RASTER_TRACED) == 1


def test_symbol_detector_hook_is_optional_and_defensive(monkeypatch):
    page = PageData(index=0, width=100, height=100, rotation=0, has_vector=True, is_raster=True, image="", image_dpi=0,
                    thumb="")

    def analysis() -> SheetAnalysis:
        return SheetAnalysis(meta=SheetMeta(), views=[], scale=ScaleInfo(),
                             pipes=[DetectedPipe(points=[(0, 50), (100, 50)], system="CW", size_in=0.75, view_id=1)],
                             fixtures=[DetectedFixture(bbox=(10, 10, 20, 20), type="water_closet", tag="WC")])

    monkeypatch.delitem(sys.modules, "app.pipeline.symbol_detector", raising=False)
    a = analysis()
    if rx._symbol_detector() is None:  # not installed: nothing happens
        assert rx.add_detected_symbols(a, "x.png", page) == 0 and len(a.fixtures) == 1
    calls = []

    def detect_symbols(image_path, pg):
        calls.append((image_path, pg.index))
        return [
            {"bbox_pt": (11, 11, 19, 19), "type": "water_closet", "score": 0.9},  # duplicate of the tagged WC
            {"bbox_pt": (60, 10, 70, 20), "type": "floor_drain", "score": 0.8},
            {"bbox_pt": (40, 47, 46, 53), "type": "tee", "score": 0.7},  # on the CW pipe
            {"bbox_pt": (40, 80, 46, 86), "type": "tee", "score": 0.7},  # off every pipe
            {"bbox_pt": (80, 80, 90, 90), "type": "lavatory", "score": 0.2},  # too unsure
            {"bbox_pt": (1, 2), "type": "sink", "score": 0.9},  # malformed
            {"bbox_pt": (5, 80, 9, 84), "type": "spaceship", "score": 0.9},  # unknown type
        ]

    monkeypatch.setitem(sys.modules, "app.pipeline.symbol_detector",
                        types.SimpleNamespace(detect_symbols=detect_symbols))
    a = analysis()
    assert rx.add_detected_symbols(a, "sheet.png", page) == 2
    assert calls == [("sheet.png", 0)]
    # by default every find is a suggestion: source "detector", low confidence, not counted until accepted
    assert [(f.type, f.source) for f in a.fixtures] == [("water_closet", "tag"), ("floor_drain", "detector")]
    drain = a.fixtures[1]
    assert drain.meta["suggestion"] == rx.SUGGESTION and drain.confidence <= rx.CONFIDENCE_CAP
    (tee,) = a.fittings
    assert (tee.type, tee.system, tee.size_in, tee.view_id) == ("tee", "CW", 0.75, 1)
    assert tee.meta["suggestion"] == rx.SUGGESTION and tee.confidence <= rx.CONFIDENCE_CAP

    # DETECTOR_AUTO_COUNT: ordinary (low-confidence) detections
    a = analysis()
    assert rx.add_detected_symbols(a, "sheet.png", page, suggest=False) == 2
    assert [(f.type, f.source) for f in a.fixtures] == [("water_closet", "tag"), ("floor_drain", "symbol")]
    assert "suggestion" not in a.fixtures[1].meta and "suggestion" not in a.fittings[0].meta

    def broken(image_path, pg):
        raise RuntimeError("no model")

    monkeypatch.setitem(sys.modules, "app.pipeline.symbol_detector", types.SimpleNamespace(detect_symbols=broken))
    assert rx.add_detected_symbols(analysis(), "sheet.png", page) == 0


# ============================================================================ real OCR

@pytest.mark.slow
def test_set_raster_crop_reads_labels_and_tags():
    """A crop of the synthetic scan (170 dpi, 11x17 half-size) read with the real OCR."""
    path = GENERATED / "set_raster.pdf"
    page = _extract(path)
    page.index = 2
    with pdf_extract.PDF_LOCK, pdf_extract.open_pdf(str(path)) as pdf:
        pg = pdf.load_page(2)
        try:
            page = pdf_extract.extract_page(pg, 2)
        finally:
            pg.close()
    gray, dpi = rx.load_page_image(str(path), page)
    assert dpi == pytest.approx(170, abs=2)
    s = dpi / 72.0
    x0, y0, x1, y1 = (int(v * s) for v in (60, 60, 560, 420))  # a part of the plan with labels
    crop = gray[y0:y1, x0:x1]
    res = rx.trace_image(crop, crop.shape[1] / s, crop.shape[0] / s, dpi=dpi)
    texts = [t.text for t in res.texts]
    from app.pipeline.labels import parse_pipe_label

    labels = [t for t in texts if parse_pipe_label(t) is not None]
    assert len(labels) >= 3, texts
    assert res.stats.ocr_dpi == pytest.approx(2 * dpi, abs=1)


# ===================================================================== parallel reading

def _outlined_two_page_pdf(tmp_path: Path) -> Path:
    from tests import pdf_testkit as kit
    from tests.fixtures.synth.build import outline_text

    doc = kit.Document()
    for k in range(2):
        page = doc.new_page(width=300, height=200)
        for i, label in enumerate(['2"V', '3/4"CW', '4"S', "WC"]):
            page.insert_text((30 + 60 * i, 50 + 30 * k), label, fontsize=8, fontname="helv")
        for i in range(3):  # enough drawn glyphs for the page to need OCR
            page.insert_text((20, 20 + 8 * i), f"{i + 1}. PROVIDE CLEANOUTS AT THE BASE OF ALL STACKS {k}",
                             fontsize=6, fontname="helv")
        for x in range(10, 290, 20):
            for y in range(100, 190, 15):
                page.draw_line((x, y), (x + 6, y), width=0.3)
    path = tmp_path / "outlined2.pdf"
    path.write_bytes(outline_text(doc.tobytes(), "par-test"))
    return path


def _texts(out: Path, n: int) -> list[list[tuple]]:
    pages = [pdf_extract.load_page(str(out), i) for i in range(n)]
    return [[(t.text, t.bbox, t.size, t.angle) for t in p.texts] for p in pages]


@pytest.mark.slow
def test_parallel_reading_gives_the_serial_result(tmp_path):
    path = _outlined_two_page_pdf(tmp_path)
    opts = ocr_text.ReadOptions(ocr_dpi=300)
    results, stubs_by = [], []
    for workers in (1, 2):
        out = tmp_path / f"w{workers}"
        reader = ocr_text.PageReader(str(path), str(out), opts, workers=workers)
        try:
            stubs = pdf_extract.extract_document(str(path), str(out), render_dpi=36, keep_geometry=False,
                                                 page_hook=reader.hook)
            reader.finish(stubs)
        finally:
            reader.close()
        assert sorted(reader.done) == [0, 1]
        results.append(_texts(out, 2))
        stubs_by.append(stubs)
    assert results[0] == results[1]
    assert any(t[0] == "WC" for t in results[1][0])
    for stubs in stubs_by:
        assert all(ocr_text.WARN_OCR_USED in s.warnings for s in stubs)
        assert all(not s.segments for s in stubs)  # stubs stay light


def test_ocr_results_are_cached_on_disk(tmp_path, monkeypatch):
    img = np.full((120, 400), 255, np.uint8)
    cv2.putText(img, "WC 2 SAN", (20, 80), cv2.FONT_HERSHEY_SIMPLEX, 1.4, 0, 3, cv2.LINE_AA)
    first = ocr_text.read_page_image_cached(img, 1.0, None, str(tmp_path))
    assert any("WC 2 SAN" in s.text for s in first)
    assert list(tmp_path.rglob("*.json.gz"))

    def boom(*_a, **_k):
        raise AssertionError("must come from the cache")

    monkeypatch.setattr(ocr_text, "read_page_image", boom)
    again = ocr_text.read_page_image_cached(img, 1.0, None, str(tmp_path))
    assert [(s.text, s.bbox, s.size, s.angle, s.font) for s in again] == \
        [(s.text, tuple(s.bbox), s.size, s.angle, s.font) for s in first]
    img[0, 0] = 0  # another image: read again (and the engine is asked)
    with pytest.raises(AssertionError):
        ocr_text.read_page_image_cached(img, 1.0, None, str(tmp_path))


def test_default_workers(monkeypatch):
    monkeypatch.setenv("OCR_WORKERS", "3")
    assert ocr_text.default_workers() == 3
    monkeypatch.setenv("OCR_WORKERS", "")
    assert 1 <= ocr_text.default_workers() <= 4


def test_orchestrator_reader_traces_scans_and_reports(tmp_path, data_dir):
    path = _raster_pdf(tmp_path)
    messages: list[str] = []
    from app.config import reset_settings

    reset_settings()  # DATA_DIR from the data_dir fixture
    reader = orchestrator._page_reader(path, tmp_path / "doc", lambda f, m=None: messages.append(m or ""))
    reader.options.ocr_enabled = False  # geometry only here (OCR is covered above)
    try:
        (stub,) = pdf_extract.extract_document(str(path), str(tmp_path / "doc"), render_dpi=36,
                                               keep_geometry=False, page_hook=reader.hook)
        reader.finish([stub])
    finally:
        reader.close()
    assert "Tracing scanned sheet 1 of 1" in messages
    assert stub.is_raster and stub.has_vector and rx.WARN_RASTER_TRACED in stub.warnings
    cached = pdf_extract.load_page(str(tmp_path / "doc"), 0)
    assert rx.is_traced(cached) and len(cached.segments) >= 5
    assert orchestrator._skip_reason(cached, SheetMeta(analyze=True)) is None


# ====================================================================== client scan

@pytest.mark.skipif(not (SAMPLES / "scan_set.pdf").is_file(), reason="client samples not available")
def test_client_scan_page_traces_with_bounded_cost():
    """P1.0A of the client's 170 dpi scan, geometry only (numbers, no imagery kept)."""
    import time

    path = SAMPLES / "scan_set.pdf"
    with pdf_extract.PDF_LOCK, pdf_extract.open_pdf(str(path)) as pdf:
        pg = pdf.load_page(12)
        try:
            page = pdf_extract.extract_page(pg, 12)
        finally:
            pg.close()
    assert page.is_raster
    t0 = time.perf_counter()
    stats = rx.trace_raster_page(str(path), page, ocr=lambda img, s: [])
    assert stats is not None and 150 <= stats.dpi <= 200
    assert rx.is_traced(page) and len(page.segments) > 1000
    assert time.perf_counter() - t0 < 60


# ========================================================================= text repair

@pytest.mark.parametrize("raw, fixed", [
    ("3W", '3"W'), ("4'S", '4"S'), ('1 1/4"°CW', '1 1/4"CW'), ('2"V.', '2"V'), ('34"CW', '3/4"CW'),
    ('12"CW', '1/2"CW'), ('12"ST', '12"ST'), ("1/2T", '1/2"T'), ("11/2CW", '1 1/2"CW'),
    ('12"NPW', '1/2"NPW'), ('12"ID', '1/2"ID'), ('12"LPC', '1/2"LPC'),
    ('34"CW/HW', '3/4"CW/HW'), ('(E)4"S', '(E)4"S'), ('1"G (84.5 CFH)', '1"G (84.5 CFH)'),
    ("WC", "WC"), ("P1.0A", "P1.0A"), ("12", "12"), ("LAV-1", "LAV-1"), ("MZ", "MZ"), ("2XY", "2XY"),
    ("2VCl", '2"V CI'), ('2"VCI', '2"V CI'), ("4SCI", '4"S CI'), ('4" Cl', '4" Cl'), ("Wall", "Wall"), ("2VXQ", "2VXQ"),
])
def test_repair_label_text(raw, fixed):
    assert rx.repair_label_text(raw) == fixed


@pytest.mark.parametrize("raw, fixed", [
    ('SCALE: 1/8" = 1-0°', 'SCALE: 1/8" = 1\'-0"'), ('SCALE: 1/4 = 1-0"', 'SCALE: 1/4" = 1\'-0"'),
    ("SCALE: 1/4° = 1'-0°", 'SCALE: 1/4" = 1\'-0"'), ("SCALE:NONE", "SCALE:NONE"), ("12 = 3-4", "12 = 3-4"),
    ("SCALE: 1/2* = 1-0*", 'SCALE: 1/2" = 1\'-0"'),
])
def test_repair_scale_text(raw, fixed):
    from app.pipeline.scale_views import parse_scale_text

    assert rx.repair_scale_text(raw) == fixed
    if fixed != raw and "NONE" not in raw:
        assert parse_scale_text(fixed) is not None


def test_pen_classes_follow_the_drawing():
    # three pens: walls ~0.21, thin pipes ~0.30, mains ~0.70 (ink widths, pt), with noise
    rng = np.random.default_rng(3)
    inks = np.concatenate([rng.normal(0.21, 0.01, 300), rng.normal(0.30, 0.012, 200), rng.normal(0.70, 0.03, 100)])
    pens = rx.PenClasses(inks.tolist(), [10.0] * len(inks))
    assert len(pens.values) == 3
    assert len({pens.width(v) for v in rng.normal(0.30, 0.012, 50)}) == 1
    assert pens.width(0.21) < pens.width(0.30) < pens.width(0.70)
    assert rx.PenClasses([0.3] * 5, [1.0] * 5).width(0.3) == rx.width_class(0.3)  # too little: fixed ladder


# ============================================================== background linework

def _ln(x1, y1, x2, y2, *, ink=0.25, dash=""):
    """A traced stroke in px at 170 dpi (S px per pt), given in pt."""
    angle = 0.0 if abs(y2 - y1) <= abs(x2 - x1) else 90.0
    return rx._Line(x1 * S, y1 * S, x2 * S, y2 * S, angle, 1.2, dash, ink=ink)


def _tags(lines, shapes=(), texts=(), w_pt=800.0, h_pt=600.0):
    rx.tag_background(lines, list(shapes), list(texts), S, 2.0, int(w_pt * S), int(h_pt * S))
    return [ln.layer for ln in lines]


def test_double_lines_are_walls_but_a_labelled_pair_is_pipe():
    wall = [_ln(100, 100, 400, 100), _ln(100, 104, 400, 104)]  # 4 pt apart, side by side
    pipes = [_ln(100, 300, 400, 300), _ln(100, 305, 400, 305)]  # hot / cold pair, labelled
    lone = [_ln(100, 400, 400, 400)]
    labels = [TextSpan(id=0, text='3/4"CW', bbox=(200, 307, 215, 311), size=4.0, angle=0.0),
              TextSpan(id=1, text='3/4"HW', bbox=(250, 294, 265, 298), size=4.0, angle=0.0)]
    tags = _tags(wall + pipes + lone, texts=labels)
    assert tags == [rx.LAYER_WALL] * 2 + [""] * 3


def test_grid_line_from_a_bubble_is_background_across_the_sheet():
    bubble = rx._Shape(np.array([[(50 + 6 * math.cos(a)) * S, (40 + 6 * math.sin(a)) * S]
                                 for a in np.linspace(0, 2 * math.pi, 24, endpoint=False)]), True, 0.2, 1.0)
    grid = [_ln(50, 46, 50, 200, dash="12 3 2 3"), _ln(50, 205, 50, 420), _ln(50, 425, 50, 560, dash="12 3 2 3")]
    pipe = [_ln(56, 100, 56, 200), _ln(56, 430, 56, 550)]  # a pipe beside the dash-dot grid line
    tags = _tags(grid + pipe, shapes=[bubble])
    assert tags == [rx.LAYER_GRID] * 3 + ["", ""]


def test_closed_outlines_and_boxes_against_a_wall_are_background():
    box = [_ln(100, 100, 130, 100), _ln(130, 100, 130, 120), _ln(130, 120, 100, 120), _ln(100, 120, 100, 100)]
    wall = [_ln(200, 300, 500, 300), _ln(200, 304, 500, 304)]
    lav = [_ln(250, 304, 250, 280), _ln(250, 280, 280, 280), _ln(280, 280, 280, 304)]  # three sides on the wall
    run = [_ln(130, 110, 300, 110), _ln(300, 110, 300, 200)]  # a pipe from the box, with an elbow: open
    tags = _tags(box + wall + lav + run)
    assert tags[:4] == [rx.LAYER_OUTLINE] * 4
    assert tags[4:6] == [rx.LAYER_WALL] * 2
    assert tags[6:9] == [rx.LAYER_OUTLINE] * 3
    assert tags[9:] == ["", ""]


def test_duct_sides_with_a_size_callout_are_ductwork():
    duct = [_ln(100, 100, 400, 100, ink=0.3), _ln(100, 118, 418, 118, ink=0.3)]  # 18 pt wide: no wall
    turn = [_ln(400, 100, 400, 50, ink=0.3), _ln(418, 118, 418, 50, ink=0.3)]  # the duct turning up
    pipe = [_ln(100, 200, 400, 200, ink=0.3), _ln(100, 218, 400, 218, ink=0.3)]  # same spacing, no callout
    size = TextSpan(id=0, text="18x12", bbox=(240, 107, 256, 111), size=4.0, angle=0.0)
    tags = _tags(duct + turn + pipe, texts=[size])
    assert tags == [rx.LAYER_DUCT] * 4 + ["", ""]


def test_background_filter_can_be_turned_off(monkeypatch):
    monkeypatch.setattr(rx, "BACKGROUND_FILTER", False)
    assert _tags([_ln(100, 100, 400, 100), _ln(100, 104, 400, 104)]) == ["", ""]


# ======================================================= dense / half-size scans (set_extended_raster)

def _pen(x1, y1, x2, y2, *, ink=0.19, tone=0.32, dash=""):
    """A traced stroke with a measured pen (ink width, darkness), given in pt."""
    ln = _ln(x1, y1, x2, y2, ink=ink, dash=dash)
    ln.tone = tone
    return ln


def test_pipe_running_along_a_wall_is_not_its_other_face():
    wall = [_pen(100, 100, 400, 100), _pen(100, 106, 400, 106)]  # one gray pen, 6 pt apart
    pipe = [_pen(100, 111, 400, 111, ink=0.27, tone=0.45)]  # a darker, heavier pen 5 pt from a face
    vent = [_pen(100, 200, 400, 200, ink=0.34, tone=0.87, dash="3 1.5"), _pen(100, 205, 400, 205)]
    tags = _tags(wall + pipe + vent)
    assert tags[:2] == [rx.LAYER_WALL] * 2
    assert tags[2] == ""  # the face's closest pen is the other face, not the pipe
    assert tags[3] == ""  # a dashed line is never a wall face (and a lone face is no wall)


def test_wall_face_on_a_grid_axis_partners_the_inner_face():
    bubble = rx._Shape(np.array([[(50 + 6 * math.cos(a)) * S, (40 + 6 * math.sin(a)) * S]
                                 for a in np.linspace(0, 2 * math.pi, 24, endpoint=False)]), True, 0.2, 1.0)
    grid = [_pen(50, 46, 50, 90, dash="12 3 2 3"), _pen(50, 95, 50, 500)]  # the solid part runs on the outer face
    inner = [_pen(56, 95, 56, 500)]
    tags = _tags(grid + inner, shapes=[bubble])
    assert tags == [rx.LAYER_GRID, rx.LAYER_GRID, rx.LAYER_WALL]


def test_a_label_between_a_wall_and_its_pipe_names_the_pipe():
    wall = [_pen(100, 100, 400, 100), _pen(100, 104, 400, 104)]
    pipe = [_pen(100, 110, 400, 110, ink=0.27, tone=0.45)]
    label = TextSpan(id=0, text='3/4"CW', bbox=(200, 105.5, 215, 109.5), size=4.0, angle=0.0)
    assert _tags(wall + pipe, texts=[label]) == [rx.LAYER_WALL, rx.LAYER_WALL, ""]


def test_a_label_on_a_leader_names_the_pipe_the_leader_lands_on():
    wall = [_pen(100, 100, 400, 100), _pen(100, 104, 400, 104)]
    leader = [_pen(207, 110.5, 207, 125, ink=0.36, tone=1.0)]
    pipe = [_pen(150, 126, 300, 126, ink=0.27, tone=0.45), _pen(150, 132, 300, 132, ink=0.27, tone=0.45)]
    label = TextSpan(id=0, text='3/4"G', bbox=(200, 106, 214, 110), size=4.0, angle=0.0)
    tags = _tags(wall + leader + pipe, texts=[label])
    assert tags[:2] == [rx.LAYER_WALL] * 2  # the wall face beside the label is not protected
    assert tags[3] == ""  # the leader lands on this pipe: it is kept although it has a twin beside it


def _ring(cx, cy, r, n=6):
    return rx._Shape(np.array([[(cx + r * math.cos(2 * math.pi * k / n)) * S, (cy + r * math.sin(2 * math.pi * k / n)) * S]
                               for k in range(n)]), False, 0.2, 1.0)


def test_strokes_drawn_to_a_tag_are_leaders():
    tags_ = [_ring(300, 300, 5), _ring(400, 300, 5)]
    texts = [TextSpan(id=0, text="4", bbox=(299, 298, 301.5, 302), size=3.0, angle=0.0),
             TextSpan(id=1, text="CV", bbox=(397, 298, 403, 302), size=3.0, angle=0.0)]
    leader = [_pen(300, 305.5, 300, 318, ink=0.3, tone=1.0)]
    pipe = [_pen(400, 305.5, 400, 330, ink=0.3, tone=1.0), _pen(400, 335, 400, 380, ink=0.3, tone=1.0)]
    stub = [_pen(500, 300, 500, 318, ink=0.3, tone=1.0)]  # no tag here
    tags = _tags(leader + pipe + stub, shapes=tags_, texts=texts)
    assert tags[0] == rx.LAYER_ANNO
    assert tags[1:] == ["", "", ""]  # a run passing a valve tag goes on in line with itself


def test_scalloped_edges_are_clouds_and_dashed_lines_are_not():
    w, h = int(300 * S), int(200 * S)
    ink = np.zeros((h, w), np.uint8)
    for x in np.arange(20, 280, 4.5):  # dashed pen: 3 on, 1.5 off
        cv2.line(ink, (int(x * S), int(50 * S)), (int((x + 3) * S), int(50 * S)), 1, 1)
    r = 3.0
    for x in np.arange(20 + r, 280, 2 * r):  # a revision cloud edge: arcs hanging under y = 100
        cv2.ellipse(ink, (int(x * S), int((100 + r) * S)), (int(r * S), int(r * S)), 0, 180, 360, 1, 1)
    lines = [rx._Line(20 * S, 50 * S, 280 * S, 50 * S, 0.0, 1.0, "3 1.5"),
             rx._Line(20 * S, 100 * S, 280 * S, 100 * S, 0.0, 1.0, "3 1.5"),
             rx._Line(20 * S, 150 * S, 280 * S, 150 * S, 0.0, 1.0, "")]
    assert rx._scalloped(lines, ink.astype(bool), S).tolist() == [False, True, False]


def _octagon(img, cx, cy, r, extend=0.0):
    pts = [(cx + r * math.cos(math.radians(22.5 + 45 * k)), cy + r * math.sin(math.radians(22.5 + 45 * k))) for k in range(8)]
    for k in range(8):
        (x1, y1), (x2, y2) = pts[k], pts[(k + 1) % 8]
        ux, uy = x2 - x1, y2 - y1
        e = extend if k % 2 == 0 else 0.0
        cv2.line(img, (int((x1 - ux * e) * S), int((y1 - uy * e) * S)), (int((x2 + ux * e) * S), int((y2 + uy * e) * S)),
                 1, max(1, int(round(0.4 * S))))


def test_cells_of_crossing_linework_are_not_symbols_but_small_circles_are_round():
    w, h = int(200 * S), int(100 * S)
    img = np.zeros((h, w), np.uint8)
    _octagon(img, 40, 50, 5)  # a lone symbol
    _octagon(img, 120, 50, 5, extend=2.0)  # the same outline with its sides running on (a cell between pipes)
    cv2.circle(img, (int(170 * S), int(50 * S)), int(round(1.25 * S)), 1, 1)  # a riser circle (3 pt across)
    mask = img.astype(bool)
    shapes = rx._closed_shapes(mask.copy(), mask.astype(np.float32), S, 2.0)
    centres = sorted(round(float(sh.pts[:, 0].mean()) / S) for sh in shapes)
    assert len(centres) == 2 and abs(centres[0] - 40) <= 2 and abs(centres[1] - 170) <= 2
    small = [sh for sh in shapes if sh.pts[:, 0].mean() / S > 150]
    assert small[0].curved


def test_short_unlabelled_fragments_joined_to_nothing_are_dropped():
    from app.pipeline.types import DetectedFitting, View

    view = View(id=0, bbox=(0, 0, 400, 400), title="PLAN", kind="plan", scale=ScaleInfo(pts_per_ft=10.0))
    pipes = [
        DetectedPipe(points=[(0, 0), (200, 0)], system="CW", size_in=2.0, view_id=0, style="w0.3|#000000||"),
        DetectedPipe(points=[(50, 50), (60, 50)], system="UNKNOWN", view_id=0, style="w0.3|#000000||"),  # lone, 1 ft
        DetectedPipe(points=[(100, 0), (100, 8)], system="CW", view_id=0, style="w0.3|#000000||"),  # 0.8 ft stub
        DetectedPipe(points=[(150, 0), (150, 25)], system="CW", view_id=0, style="w0.3|#000000||"),  # 2.5 ft branch
        DetectedPipe(points=[(50, 80), (60, 80)], system="VENT", view_id=0, style="w0.4|#000000|3 1.5|"),  # dashed
        DetectedPipe(points=[(50, 120), (60, 120)], system="CW", view_id=0, style="w0.3|#000000||", label_ids=[3]),
        DetectedPipe(points=[(300, 300), (300, 360)], system="UNKNOWN", view_id=0, style="w0.3|#000000||"),  # 6 ft
    ]
    fittings = [DetectedFitting(x=100, y=0, type="tee", system="CW"), DetectedFitting(x=200, y=0, type="elbow_90",
                system="CW"), DetectedFitting(x=55, y=50, type="riser", system="CW")]
    analysis = SheetAnalysis(meta=SheetMeta(), views=[view], scale=ScaleInfo(pts_per_ft=10.0), pipes=pipes,
                             fittings=fittings)
    assert rx.drop_fragments(analysis) == 2
    assert [p.points[0] for p in analysis.pipes] == [(0, 0), (150, 0), (50, 80), (50, 120), (300, 300)]
    assert [f.type for f in analysis.fittings] == ["elbow_90", "riser"]


def test_callout_outlines_group_one_pen_whatever_layer_the_scan_guessed():
    from app.pipeline.scale_views import _pen_of

    assert _pen_of("w0.35|#000000|3 1.5|SCAN-ANNO") == _pen_of("w0.35|#000000|3 1.5|") == "w0.35|#000000|3 1.5|"
    assert _pen_of("w0.50|#000000||SCAN-WALL#pieces") == "w0.50|#000000||#pieces"
    assert _pen_of("w0.50|#000000||A-ANNO-DIMS") == "w0.50|#000000||A-ANNO-DIMS"


def test_curves_and_shallow_slants_do_not_become_straight_strokes():
    w, h = int(300 * S), int(200 * S)
    mask = np.zeros((h, w), np.uint8)
    cv2.line(mask, (int(20 * S), int(40 * S)), (int(280 * S), int(40 * S)), 1, 1)  # a pipe
    cv2.ellipse(mask, (int(150 * S), int(160 * S)), (int(60 * S), int(40 * S)), 0, 200, 340, 1, 1)  # a bowl's rim
    cv2.line(mask, (int(20 * S), int(100 * S)), (int(120 * S), int(110 * S)), 1, 1)  # a leader at 6 degrees
    pieces = rx._trace_strokes(mask.astype(bool), S, 0.0)
    long_axis = [p for p in pieces if p.angle in (0.0, 90.0) and math.hypot(p.x2 - p.x1, p.y2 - p.y1) >= 8 * S]
    assert len(long_axis) == 1 and abs(long_axis[0].y1 / S - 40) < 1.0


@pytest.mark.parametrize("dpi", [150.0, 200.0, 300.0])
def test_a_long_pipe_on_a_bowed_scan_stays_whole(dpi):
    """Paper waves bend a long straight line by a fraction of a millimetre over its length; the
    drift tolerances are sheet distances, so the same bow is judged alike at every resolution."""
    s = dpi / 72.0
    for sag_mm in (0.4, 0.6):
        d = sag_mm / 25.4 * dpi  # px
        mask = np.zeros((int(100 * s), int(800 * s)), np.uint8)
        xs = np.arange(int(20 * s), int(780 * s))
        u = (xs - xs[0]) / (xs[-1] - xs[0]) * 2 - 1
        pts = np.stack([xs, np.round(50 * s + d * (1 - u ** 2))], 1).astype(np.int32)
        cv2.polylines(mask, [pts], False, 1, max(1, int(round(0.35 * s))))
        pieces = rx._trace_strokes(mask.astype(bool), s, 0.0)
        level = sum(math.hypot(p.x2 - p.x1, p.y2 - p.y1) for p in pieces if p.angle == 0.0) / s
        assert level >= 0.97 * 760, (dpi, sag_mm, level)
        merged = rx._merge_pieces(pieces, s, 2.5)
        assert sum(math.hypot(ln.x2 - ln.x1, ln.y2 - ln.y1) for ln in merged if ln.angle == 0.0) / s >= 0.97 * 760


def test_a_slanted_stroke_from_a_pipe_label_is_its_leader():
    """A leader is drawn at whatever angle suits the drafter; one a few degrees off the traced
    directions is kept when it starts at a pipe label (the label needs it to find its pipe),
    on the annotation layer, and dropped as a slanted line anywhere else."""
    w, h = int(300 * S), int(200 * S)
    mask = np.zeros((h, w), np.uint8)
    cv2.line(mask, (int(40 * S), int(60 * S)), (int(60 * S), int(62 * S)), 1, 1)  # 6 degrees, from the label
    cv2.line(mask, (int(40 * S), int(140 * S)), (int(60 * S), int(142 * S)), 1, 1)  # the same, no label
    label = np.array([[20 * S, 54 * S, 41 * S, 62 * S]])  # the label's box (px), grown by the leader reach

    def slanted(anchors):
        pieces = rx._trace_strokes(mask.astype(bool), S, 0.0, anchors)
        return sorted(round((p.y1 + p.y2) / 2 / S) for p in pieces if p.angle == 0.0)

    assert slanted(None) == []
    assert slanted(label) == [61]
    # it is annotation: the label follows it to its pipe, but it is never pipe itself
    pieces = rx._trace_strokes(mask.astype(bool), S, 0.0, label)
    assert [p.leader for p in pieces if p.angle == 0.0] == [True]
    assert [ln.layer for ln in rx._merge_pieces(pieces, S, 2.0) if ln.angle == 0.0] == [rx.LAYER_ANNO]


def _oval(img, cx, cy, rx_, ry):
    cv2.ellipse(img, (int(cx * S), int(cy * S)), (int(rx_ * S), int(ry * S)), 0, 0, 360, 1, max(1, int(round(0.35 * S))))


def test_a_tag_among_other_linework_is_still_a_symbol():
    """On a real sheet a fixture tag sits among fixture outlines, walls and its leader, so many
    strokes leave its ring; text written in it the way a tag's is (centred, filling it) says it
    is a tag, while a cell of linework with stray text in a corner is not one."""
    w, h = int(240 * S), int(100 * S)
    img = np.zeros((h, w), np.uint8)
    for cx in (60, 160):
        _oval(img, cx, 50, 6, 3)
        for x0, x1 in ((cx - 30, cx - 5), (cx + 5, cx + 30)):  # strokes running into the ring
            cv2.line(img, (int(x0 * S), int(50 * S)), (int(x1 * S), int(50 * S)), 1, 1)
        for dx in (-3, 3):
            cv2.line(img, (int((cx + dx) * S), int(52 * S)), (int((cx + dx) * S), int(80 * S)), 1, 1)
            cv2.line(img, (int((cx + dx) * S), int(20 * S)), (int((cx + dx) * S), int(48 * S)), 1, 1)
    texts = [TextSpan(id=0, text="WH", bbox=(57.5, 48.2, 62.5, 51.8), size=3.6, angle=0.0),  # centred, fills it
             TextSpan(id=1, text="12", bbox=(161.5, 51.4, 163.5, 52.4), size=1.0, angle=0.0)]  # small, off centre
    mask = img.astype(bool)
    shapes = rx._closed_shapes(mask.copy(), mask.astype(np.float32), S, 2.0, texts)
    centres = sorted(round(float(sh.pts[:, 0].mean()) / S) for sh in shapes)
    assert len(centres) == 1 and abs(centres[0] - 60) <= 2
    assert rx._closed_shapes(mask.copy(), mask.astype(np.float32), S, 2.0) == []  # no text: cells


def test_a_dashed_vent_along_a_wall_is_no_cloud_and_its_label_keeps_it():
    """A dashed line drawn 1-2 pt off a wall face has ink beside its breaks like a revision
    cloud, but beside its dashes too: it is not scalloped. A dashed line crowded by other
    linework is set aside only when no pipe label names it."""
    for dpi in (200.0, 300.0):
        s = dpi / 72.0
        for gap in (1.0, 1.5, 1.9):
            ink = np.zeros((int(100 * s), int(300 * s)), np.uint8)
            for x in np.arange(20, 280, 6.0):  # a dashed pen: 4 on, 2 off
                cv2.line(ink, (int(x * s), int(50 * s)), (int((x + 4) * s), int(50 * s)), 1, 1)
            cv2.line(ink, (int(10 * s), int((50 + gap) * s)), (int(290 * s), int((50 + gap) * s)), 1, 1)  # wall face
            vent = rx._Line(20 * s, 50 * s, 280 * s, 50 * s, 0.0, 1.0, "4 2")
            assert not rx._scalloped([vent], ink.astype(bool), s)[0], (dpi, gap)
    lines = [_pen(100, 100, 400, 100, dash="3 1.5"), _pen(100, 300, 400, 300, dash="3 1.5")]
    label = TextSpan(id=0, text='2"V', bbox=(200, 94, 210, 98), size=4.0, angle=0.0)
    rx.tag_background(lines, [], [label], S, 2.0, int(800 * S), int(600 * S), crowded=np.array([True, True]))
    assert [ln.layer for ln in lines] == ["", rx.LAYER_CLOUD]


def test_text_inside_a_wall_names_neither_face():
    """A note written in a wall's poche is bracketed by the two faces, clear of both; it is no
    pipe label beside a pipe, so the faces stay a wall. A label in the gap of one of two
    close parallel pipes still names its pipe."""
    wall = [_pen(100, 100, 400, 100), _pen(100, 106, 400, 106)]
    note = TextSpan(id=0, text='(E)1"G', bbox=(200, 100.9, 212, 105.1), size=4.2, angle=0.0)
    assert _tags(wall, texts=[note]) == [rx.LAYER_WALL] * 2
    pair = [_pen(100, 200, 190, 200), _pen(210, 200, 400, 200), _pen(100, 203.6, 400, 203.6)]
    inline = TextSpan(id=1, text='3/4"HW', bbox=(191, 197.6, 209, 202.4), size=4.8, angle=0.0)
    assert _tags(pair, texts=[inline])[:2] == ["", ""]
    # a label set close beside one pipe of a tight bundle is off the middle of the band
    bundle = [_pen(100, 300, 400, 300), _pen(100, 307.5, 400, 307.5)]  # a wall's spacing, one pen
    beside = TextSpan(id=2, text='3/4"HW', bbox=(200, 300.3, 212, 305.1), size=4.8, angle=0.0)
    assert _tags(bundle, texts=[beside])[0] == ""


def test_a_pipe_drawn_on_a_grid_line_is_not_the_grid():
    """Storm leaders run down column lines: a heavy solid run on a grid axis is pipe, while the
    grid line's own dashes (and a face drawn with its pen) stay grid."""
    bubble = rx._Shape(np.array([[(50 + 6 * math.cos(a)) * S, (40 + 6 * math.sin(a)) * S]
                                 for a in np.linspace(0, 2 * math.pi, 24, endpoint=False)]), True, 0.2, 1.0)
    grid = [_ln(50, y, 50, y + 14, ink=0.15) for y in [*range(46, 290, 20), *range(430, 590, 20)]]  # its dashes
    storm = [_ln(50, 300, 50, 420, ink=0.6)]  # a storm leader drawn on the axis
    tags = _tags(grid + storm, shapes=[bubble])
    assert tags[:-1] == [rx.LAYER_GRID] * len(grid) and tags[-1] == ""


def test_paper_outline_of_a_fitted_print_is_kept_and_a_border_is_not():
    W, H = 2890, 1870  # 11 x 17 at 170 dpi

    def v(x: float, y0: float = 0.0, y1: float = float(H)) -> "rx._Line":
        return rx._Line(x, y0, x, y1, 90.0, 2.0)

    plan = [rx._Line(300, 400, 1500, 400, 0.0, 2.0), rx._Line(300, 900, 1500, 900, 0.0, 2.0)]
    # a 30 x 42 sheet fitted to the page: two edge-to-edge rules, centred
    outline = rx._paper_outline([v(136), v(2754), *plan], W, H)
    assert [round(ln.x1) for ln in outline] == [136, 2754]
    assert rx._paper_outline([v(30, 30, H - 30), v(W - 30, 30, H - 30), *plan], W, H) == []  # a border
    assert rx._paper_outline([v(136), v(2600), *plan], W, H) == []  # not centred
    assert rx._paper_outline(plan, W, H) == []


def test_paper_outline_layer_is_never_pipe():
    from app.pipeline.pipe_styles import classify_layer

    assert classify_layer(rx.LAYER_FRAME) == (False, None)
