"""Tests for app.pipeline.pdf_extract (vector/raster PDF -> PageData + renders)."""
from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path

import numpy as np
import pymupdf
import pytest

from app.pipeline import pdf_extract as pe
from app.pipeline.types import PageData, page_from_json, to_json

try:
    from pdf_extract_helpers import (
        add_raw_shx_annots,
        cubic,
        darkest_in_bbox,
        darkest_near,
        draw_scene,
        gray_render,
        image_page_doc,
        random_lines_content,
        raw_page_doc,
        reopen,
        save,
        segments_polyline_distance,
    )
except ImportError:  # tests/ became a package
    from tests.pdf_extract_helpers import (  # type: ignore[no-redef]
        add_raw_shx_annots,
        cubic,
        darkest_in_bbox,
        darkest_near,
        draw_scene,
        gray_render,
        image_page_doc,
        random_lines_content,
        raw_page_doc,
        reopen,
        save,
        segments_polyline_distance,
    )

BACKEND = Path(__file__).resolve().parents[1]
SCAN_SET = BACKEND.parent / "samples" / "scan_set.pdf"
GENERATED = BACKEND / "tests" / "fixtures" / "generated"
STYLE_KEY_RE = r"^w\d+\.\d{2}\|(#[0-9a-f]{6}|none)\|[0-9. ]*\|[^|]*$"


def seg_array(page: PageData, ids=None) -> np.ndarray:
    segs = page.segments if ids is None else [page.segments[i] for i in ids]
    return np.array([[s.x1, s.y1, s.x2, s.y2] for s in segs], dtype=float).reshape(-1, 4)


def check_invariants(page: PageData) -> None:
    """Structural invariants every PageData must satisfy."""
    for i, s in enumerate(page.segments):
        assert s.id == i
        assert 0 <= s.path_id < len(page.paths)
        assert s.style in page.styles
        assert (s.x1, s.y1) != (s.x2, s.y2)
    covered = []
    for i, p in enumerate(page.paths):
        assert p.id == i
        assert p.seg_ids, "paths without segments must be dropped"
        assert p.seg_ids == list(range(p.seg_ids[0], p.seg_ids[-1] + 1))
        covered.extend(p.seg_ids)
        x0, y0, x1, y1 = p.bbox
        assert x0 <= x1 and y0 <= y1
        arr = seg_array(page, p.seg_ids)
        assert np.isclose(arr[:, [0, 2]].min(), x0) and np.isclose(arr[:, [0, 2]].max(), x1)
        assert np.isclose(arr[:, [1, 3]].min(), y0) and np.isclose(arr[:, [1, 3]].max(), y1)
        for sid in p.seg_ids:
            assert page.segments[sid].path_id == i
        if p.style:
            assert p.style in page.styles and not p.style.startswith("fill|")
        else:
            assert p.fill is not None or page.segments[p.seg_ids[0]].style.startswith("fill|none")
    assert covered == list(range(len(page.segments)))
    for key, st in page.styles.items():
        assert st.key == key
        if key.startswith("fill|"):
            assert key == f"fill|{st.color}|{st.layer}"
        else:
            assert key == f"w{st.width:.2f}|{st.color}|{st.dashes}|{st.layer}"
    used = {s.style for s in page.segments}
    assert used == set(page.styles)
    for t in page.texts:
        assert t.text == t.text.strip() and t.text
        assert t.bbox[0] <= t.bbox[2] and t.bbox[1] <= t.bbox[3]
        assert -180 < t.angle <= 180
    assert [t.id for t in page.texts] == list(range(len(page.texts)))


# ------------------------------------------------------------------ style helpers


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("[ 6 3 ] 0", "6 3"),
        ("[] 0", ""),
        (None, ""),
        ("", ""),
        ("[ 3.9999998 1.9999999 ] .99999997", "4 2"),
        ("[ 0.5 0.25 ] 0", "0.5 0.25"),
        ("[ 1.234 5 ] 2", "1.23 5"),
        ("[ 12 3 1.5 3 ] 4.5", "12 3 1.5 3"),
        ("[ 0 3 ] 0", "0 3"),  # dotted line with round caps is a real pattern
        ("[ 0 0 ] 0", ""),  # invalid -> solid
        ("[ -1 2 ] 0", ""),  # invalid -> solid
        ("[ 1e1 5 ] 0", "10 5"),
        ([6, 3], "6 3"),
        ("garbage", ""),
    ],
)
def test_normalize_dashes(raw, expected):
    assert pe.normalize_dashes(raw) == expected


@pytest.mark.parametrize(
    "color, expected",
    [
        ((0, 0, 0), "#000000"),
        ((1, 0, 0), "#ff0000"),
        ((0.49996, 0.50004, 0.49993), "#808080"),  # ICC noise on gray
        ((0.5,), "#808080"),
        (0.0, "#000000"),
        ((0, 0, 0, 1), "#000000"),  # CMYK
        ((0, 1, 1, 0), "#ff0000"),
        ((1.2, -0.1, 0.5), "#ff0080"),  # clamped
        (None, None),
        ((0.1, 0.2), None),
        (("x", 1, 2), None),
    ],
)
def test_color_to_hex(color, expected):
    assert pe.color_to_hex(color) == expected


@pytest.mark.parametrize(
    "width, expected",
    [(1.4, "w1.40"), (1.3999999, "w1.40"), (0.33, "w0.35"), (0.32, "w0.30"), (0, "w0.00"), (None, "w0.00"),
     (float("nan"), "w0.00"), (2.0, "w2.00"), (0.024, "w0.00"), (0.026, "w0.05")],
)
def test_stroke_style_key_width_rounding(width, expected):
    assert pe.stroke_style_key(width, "#000000", "6 3", "P-SANR-PIPE") == f"{expected}|#000000|6 3|P-SANR-PIPE"


def test_style_key_helpers_none_color_and_fill():
    assert pe.stroke_style_key(0.5, None, "", "") == "w0.50|none||"
    assert pe.fill_style_key("#0000ff", "A-WALL") == "fill|#0000ff|A-WALL"
    assert pe.fill_style_key(None, "") == "fill|none|"


# ------------------------------------------------------------------ basic geometry


def _scene_page(rotation: int = 0, cropbox: pymupdf.Rect | None = None) -> pymupdf.Page:
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    draw_scene(page)
    if cropbox is not None:
        page.set_cropbox(cropbox)
    page.set_rotation(rotation)
    return reopen(doc)[0]


def test_lines_rect_curve_circle_geometry():
    page = _scene_page()
    data = pe.extract_page(page, 0)
    check_invariants(data)
    assert (data.width, data.height, data.rotation) == (600, 400, 0)
    assert data.image == data.thumb == "" and data.image_dpi == 0

    by_bbox = {p.bbox: p for p in data.paths}
    line = by_bbox[(40.0, 40.0, 240.0, 40.0)]
    assert len(line.seg_ids) == 1 and not line.closed and line.n_curves == 0
    s = data.segments[line.seg_ids[0]]
    assert (s.x1, s.y1, s.x2, s.y2) == (40, 40, 240, 40) and not s.curve
    assert s.style == "w1.50|#000000||"

    rect = by_bbox[(300.0, 40.0, 420.0, 100.0)]
    assert len(rect.seg_ids) == 4 and rect.closed
    rect_segs = seg_array(data, rect.seg_ids)
    corners = {tuple(r) for r in rect_segs[:, :2]}
    assert corners == {(300, 40), (420, 40), (420, 100), (300, 100)}

    curve = next(p for p in data.paths if p.n_curves == 1)
    segs = seg_array(data, curve.seg_ids)
    assert all(data.segments[i].curve for i in curve.seg_ids)
    assert len(segs) >= 4
    assert np.allclose(segs[1:, :2], segs[:-1, 2:]), "flattened pieces must chain"
    assert tuple(segs[0, :2]) == (80, 340) and tuple(segs[-1, 2:]) == (260, 330)
    dense = cubic((80, 340), (140, 280), (200, 390), (260, 330), np.linspace(0, 1, 2001))
    assert segments_polyline_distance(dense, segs).max() <= pe.BEZIER_TOLERANCE_PT + 2e-3

    circle = next(p for p in data.paths if p.n_curves == 4)
    assert circle.closed
    csegs = seg_array(data, circle.seg_ids)
    radii = np.hypot(csegs[:, 0] - 500, csegs[:, 1] - 300)
    assert np.allclose(radii, 30, atol=0.02)
    mids = (csegs[:, :2] + csegs[:, 2:]) / 2
    sagitta = 30 - np.hypot(mids[:, 0] - 500, mids[:, 1] - 300)
    assert sagitta.max() <= pe.BEZIER_TOLERANCE_PT + 0.02
    assert circle.bbox == pytest.approx((470, 270, 530, 330), abs=0.05)

    # 4 lines + rect + bezier + circle; tiny page -> not enough linework for detection
    assert len(data.paths) == 7
    assert not data.has_vector and not data.is_raster


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("cropped", [False, True], ids=["full", "cropbox"])
def test_display_space_matches_render(rotation, cropped):
    """Every segment midpoint and text box must land on ink in the rendered sheet."""
    cropbox = pymupdf.Rect(20, 25, 590, 390) if cropped else None
    page = _scene_page(rotation, cropbox)
    data = pe.extract_page(page, 0)
    check_invariants(data)
    dpi = 144
    img = gray_render(page, dpi)
    assert img.shape == (round(data.height * 2), round(data.width * 2))
    if rotation in (90, 270):
        assert data.width < data.height
    assert data.rotation == rotation

    assert len(data.segments) > 20
    for s in data.segments:
        mx, my = (s.x1 + s.x2) / 2, (s.y1 + s.y2) / 2
        assert 0 <= mx <= data.width and 0 <= my <= data.height
        assert darkest_near(img, mx, my, dpi) < 110, f"no ink at midpoint of {s}"
        # and endpoints too (they are corners / joints of drawn strokes)
        assert darkest_near(img, s.x1, s.y1, dpi, radius_px=2) < 110

    texts = {t.text: t for t in data.texts}
    assert set(texts) == {'HWHW 2"V', "UPWARD"}
    for t in data.texts:
        assert darkest_in_bbox(img, t.bbox, dpi, shrink=0.5) < 100, f"no ink inside {t}"
        assert t.size == 14 and t.font
    expected_normal = {0: 0.0, 90: -90.0, 180: 180.0, 270: 90.0}[rotation]
    expected_up = {0: 90.0, 90: 0.0, 180: -90.0, 270: 180.0}[rotation]
    assert texts['HWHW 2"V'].angle == expected_normal
    assert texts["UPWARD"].angle == expected_up
    # reading direction = long side of the bbox
    for t, ang in ((texts['HWHW 2"V'], expected_normal), (texts["UPWARD"], expected_up)):
        w, h = t.bbox[2] - t.bbox[0], t.bbox[3] - t.bbox[1]
        assert (w > h) == (ang in (0.0, 180.0))


def test_segments_outside_cropbox_are_dropped():
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    shape = page.new_shape()
    shape.draw_line((10, 10), (100, 10))  # outside the crop below
    shape.draw_line((200, 200), (300, 200))  # inside
    shape.draw_line((150, 200), (250, 250))  # crosses the crop edge -> trimmed
    shape.finish(color=(0, 0, 0), width=1, closePath=False)
    shape.commit()  # Shape content is clipped to the page area
    page.set_cropbox(pymupdf.Rect(160, 100, 500, 350))
    data = pe.extract_page(reopen(doc)[0], 0)
    check_invariants(data)
    segs = seg_array(data)
    assert {tuple(r) for r in segs} == {(40, 100, 140, 100), (0, 105, 90, 150)}

    # raw content without clip paths: MuPDF clips to the CropBox itself (like the render)
    content = "0 0 0 RG 1 w 10 390 m 100 390 l S 150 200 m 250 150 l S"
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    doc.update_stream(_new_stream(doc, page), content.encode())
    page.set_cropbox(pymupdf.Rect(160, 100, 500, 350))
    data = pe.extract_page(reopen(doc)[0], 0)
    assert {tuple(r) for r in seg_array(data)} == {(0, 105, 90, 150)}


def _new_stream(doc: pymupdf.Document, page: pymupdf.Page) -> int:
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, b" ")
    doc.xref_set_key(page.xref, "Contents", f"{xref} 0 R")
    return xref


VIEWPORT_CONTENT = "\n".join(
    [
        "0 0 0 RG 1.5 w",
        # viewport 1: model space clipped to (100,100)-(300,300) [PDF space]
        "q 100 100 200 200 re W n",
        "0 0 m 600 400 l S",  # long diagonal -> trimmed to the viewport
        "20 380 m 580 380 l S",  # entirely outside -> dropped
        "120 120 m 280 120 l S",  # entirely inside -> unchanged
        "150 150 300 300 re S",  # rectangle cut by the viewport -> 2 edges left, not closed
        "q 150 150 20 20 re W n 0 300 m 600 0 l S Q",  # nested clip: misses -> dropped
        "q 150 150 100 100 re W n 150 260 m 400 260 l S Q",  # nested clip outside parent -> dropped
        "Q",
        # unclipped title-block line
        "10 10 m 590 10 l S",
        # viewport 2: an elbow arc partially inside (400,200)-(550,350)
        "q 400 200 150 150 re W n 380 220 m 380 300 420 340 500 340 c S Q",
    ]
)


@pytest.mark.parametrize("rotation", [0, 90, 270])
def test_clip_paths_hide_linework_outside_viewports(rotation):
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    _new_stream(doc, page)
    doc.update_stream(page.get_contents()[0], VIEWPORT_CONTENT.encode())
    page.set_rotation(rotation)
    page = reopen(doc)[0]
    data = pe.extract_page(page, 0)
    check_invariants(data)
    dpi = 144
    img = gray_render(page, dpi)
    for s in data.segments:
        mx, my = (s.x1 + s.x2) / 2, (s.y1 + s.y2) / 2
        assert darkest_near(img, mx, my, dpi) < 110, f"segment {s} is not visible in the render"

    # undo the rotation to compare against PDF-space expectations
    inv = ~page.rotation_matrix
    unrot = []
    for s in data.segments:
        p1 = pymupdf.Point(s.x1, s.y1) * inv
        p2 = pymupdf.Point(s.x2, s.y2) * inv
        # back to PDF space (y up) for readability
        a = (round(p1.x, 2), round(400 - p1.y, 2))
        b = (round(p2.x, 2), round(400 - p2.y, 2))
        unrot.append((*min(a, b), *max(a, b), s.curve))
    straight = {u[:4] for u in unrot if not u[4]}
    assert straight == {
        (150.0, 100.0, 300.0, 200.0),  # diagonal trimmed at the viewport edges
        (120.0, 120.0, 280.0, 120.0),  # inside: untouched
        (10.0, 10.0, 590.0, 10.0),  # unclipped
        (150.0, 150.0, 150.0, 300.0),  # rectangle left edge, trimmed
        (150.0, 150.0, 300.0, 150.0),  # rectangle bottom edge, trimmed
    }
    rect_path = next(p for p in data.paths if len(p.seg_ids) == 2 and p.n_curves == 0)
    assert not rect_path.closed
    arc = [u for u in unrot if u[4]]
    assert arc and all(400 - 0.01 <= min(u[0], u[2]) and max(u[1], u[3]) <= 350 + 0.01 for u in arc)


def test_form_xobject_shown_with_clip_only_yields_visible_part():
    src = pymupdf.open()
    sp = src.new_page(width=600, height=400)
    shape = sp.new_shape()
    for y in range(20, 400, 40):
        shape.draw_line((10, y), (590, y))
    shape.finish(color=(0, 0, 0), width=1, closePath=False)
    shape.commit()
    src = reopen(src)
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    # place the left half of the source sheet, like a viewport onto model space
    page.show_pdf_page(pymupdf.Rect(0, 0, 300, 400), src, 0, clip=pymupdf.Rect(0, 0, 300, 400))
    page = reopen(doc)[0]
    data = pe.extract_page(page, 0)
    segs = seg_array(data)
    assert len(segs) == 10
    assert segs[:, [0, 2]].max() <= 300.01 and segs[:, [0, 2]].min() >= 9.99
    img = gray_render(page, 144)
    for x1, y1, x2, y2 in segs:
        assert darkest_near(img, (x1 + x2) / 2, (y1 + y2) / 2, 144) < 110


def test_clip_segments_unit():
    segs = np.array(
        [
            [0, 200, 600, 200],  # crosses -> trimmed both ends
            [100, 150, 100, 250],  # on the left edge -> kept as is
            [99.999, 0, 99.999, 400],  # float-noise outside the edge -> kept, trimmed in y
            [50, 50, 60, 60],  # outside -> invisible
            [150, 150, 160, 160],  # inside -> bit-identical
            [300, 300, 400, 400],  # touches the corner
        ],
        dtype=float,
    )
    rects = np.tile([100, 100, 300, 300], (len(segs), 1)).astype(float)
    out, visible = pe.clip_segments(segs, rects)
    assert visible.tolist() == [True, True, True, False, True, True]
    assert out[0].tolist() == [100, 200, 300, 200]
    assert out[1].tolist() == [100, 150, 100, 250]
    assert out[2] == pytest.approx([99.999, 99.99, 99.999, 300.01])
    assert out[4].tolist() == [150, 150, 160, 160]
    assert out[5].tolist() == [300, 300, 300, 300]
    unbounded = np.tile([-np.inf, -np.inf, np.inf, np.inf], (len(segs), 1))
    out, visible = pe.clip_segments(segs, unbounded)
    assert visible.all() and (out == segs).all()


def test_clip_stack_tracking():
    stack: list = []
    entries = [
        {"type": "clip", "level": 0, "scissor": (0, 0, 100, 100)},
        {"type": "s", "level": 1},
        {"type": "group", "level": 1},
        {"type": "clip", "level": 2, "scissor": (50, 50, 200, 200)},
        {"type": "s", "level": 3},
        {"type": "s", "level": 1},
        {"type": "clip", "level": 1, "scissor": (float("nan"), 0, 1, 1)},  # junk: inherits parent
        {"type": "s", "level": 2},
        {"type": "s", "level": 0},
    ]
    seen = []
    for d in entries:
        if not pe._update_clip_stack(d, stack):
            seen.append(stack[-1][1] if stack else None)
    assert seen == [(0, 0, 100, 100), (50, 50, 100, 100), (0, 0, 100, 100), (0, 0, 100, 100), None]


# ------------------------------------------------------------- dedupe & filtering


def test_closepath_line_and_duplicates_are_deduped():
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    shape = page.new_shape()
    shape.draw_line((10, 20), (110, 20))
    shape.finish(color=(0, 0, 0), width=1)  # closePath=True default -> A->B + B->A
    shape.commit()
    data = pe.extract_page(reopen(doc)[0], 0)
    check_invariants(data)
    assert len(data.segments) == 1 and len(data.paths) == 1

    content = "\n".join(
        [
            "0 0 0 RG 1 w",
            # one path: same line 3x (forward, forward, reversed) + a distinct one + zero-length
            "10 10 m 100 10 l 10 10 m 100 10 l 100 10 m 10 10 l 100 10 m 100 50 l 30 30 m 30 30 l S",
            # a second path repeating the same line: kept (dedupe is per path)
            "10 10 m 100 10 l S",
            # a path consisting only of a zero-length segment: dropped entirely
            "50 50 m 50 50 l S",
            # sub-1/1000 pt jitter counts as the same line
            "200 200 m 300 200 l 300.0002 200.0001 m 200.0001 200 l S",
        ]
    )
    data = pe.extract_page(raw_page_doc(content)[0], 0)
    check_invariants(data)
    assert [len(p.seg_ids) for p in data.paths] == [2, 1, 1]
    first = seg_array(data, data.paths[0].seg_ids)
    # PDF y-up: y_display = 400 - y
    assert first.tolist() == [[10, 390, 100, 390], [100, 390, 100, 350]]


def test_invisible_and_degenerate_paths_are_ignored():
    content = "\n".join(
        [
            "q /GS0 gs 0 0 0 RG 1 w 10 10 m 100 10 l S Q",  # stroke opacity 0
            "q 0 0 0 RG 1 w 10 30 m 100 30 l n Q",  # no paint ('n')
            "q 0 0 0 RG 1 w 10 50 m 100 50 l S Q",  # visible
            "q 0 0 0 RG 1 w 1e9 1e9 m 2e9 2e9 l S Q",  # far off page
        ]
    )
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, content.encode())
    doc.xref_set_key(page.xref, "Contents", f"{xref} 0 R")
    doc.xref_set_key(page.xref, "Resources", "<</ExtGState <</GS0 <</CA 0>>>>>>")
    data = pe.extract_page(reopen(doc)[0], 0)
    check_invariants(data)
    assert seg_array(data).tolist() == [[10, 350, 100, 350]]


# ------------------------------------------------------------- styles and layers


def test_style_keys_layers_and_dashes():
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    san = doc.add_ocg("P-SANR-PIPE")
    vent = doc.add_ocg("P-VENT|PIPE")  # '|' must not break the key format
    hidden = doc.add_ocg("A-HIDDEN", on=False)
    shape = page.new_shape()
    specs = [
        ((10, 20), (200, 20), dict(color=(0, 0, 0), width=1.4, oc=san)),
        ((10, 40), (200, 40), dict(color=(0, 0.5, 0), width=0.7, dashes="[6 3] 0", oc=vent)),
        ((10, 60), (200, 60), dict(color=(1, 0, 0), width=0.33, dashes="[12 3 2 3] 5")),
        ((10, 80), (200, 80), dict(color=(0, 0, 0), width=1.4, oc=hidden)),
    ]
    for p, q, kw in specs:
        shape.draw_line(p, q)
        shape.finish(closePath=False, **kw)
    shape.commit()
    data = pe.extract_page(reopen(doc)[0], 0)
    check_invariants(data)
    keys = [s.style for s in data.segments]
    assert keys == [
        "w1.40|#000000||P-SANR-PIPE",
        "w0.70|#008000|6 3|P-VENT/PIPE",
        "w0.35|#ff0000|12 3 2 3|",
    ], "hidden layer content must not be extracted (it is not rendered either)"
    assert all(re.match(STYLE_KEY_RE, k) for k in keys)
    assert data.layers == ["P-SANR-PIPE", "P-VENT/PIPE"]
    st = data.styles["w0.70|#008000|6 3|P-VENT/PIPE"]
    assert (st.width, st.color, st.dashes, st.layer) == (0.7, "#008000", "6 3", "P-VENT/PIPE")
    assert [p.style for p in data.paths] == keys


def test_fill_only_and_fill_stroke_paths():
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    layer = doc.add_ocg("P-FIXT")
    shape = page.new_shape()
    shape.draw_rect(pymupdf.Rect(150, 50, 200, 80))
    shape.finish(color=None, fill=(0, 0, 1), oc=layer)  # fill only
    shape.draw_rect(pymupdf.Rect(50, 50, 100, 80))
    shape.finish(color=(1, 0, 0), fill=(0, 1, 0), width=0.5)  # fill + stroke
    shape.draw_polyline([(300, 300), (350, 300), (325, 340)])
    shape.finish(color=None, fill=(0.2, 0.2, 0.2))  # filled triangle (arrow head)
    shape.commit()
    data = pe.extract_page(reopen(doc)[0], 0)
    check_invariants(data)
    fill_only, fill_stroke, tri = data.paths
    assert fill_only.style == "" and fill_only.fill == "#0000ff" and fill_only.closed
    assert {data.segments[i].style for i in fill_only.seg_ids} == {"fill|#0000ff|P-FIXT"}
    assert data.styles["fill|#0000ff|P-FIXT"].color == "#0000ff"
    assert len(fill_only.seg_ids) == 4, "fill-only outlines are still emitted"
    assert fill_stroke.style == "w0.50|#ff0000||" and fill_stroke.fill == "#00ff00"
    assert tri.style == "" and tri.fill == "#333333" and tri.closed and len(tri.seg_ids) == 3
    assert data.layers == ["P-FIXT"]


def test_seqno_and_drawing_order_preserved():
    content = "0 0 0 RG 1 w " + " ".join(
        f"{10 + i * 5} 10 m {10 + i * 5} 100 l {10 + i * 5} 100 {12 + i * 5} 110 {14 + i * 5} 90 {16 + i * 5} 100 c S"
        for i in range(20)
    )
    data = pe.extract_page(raw_page_doc(content)[0], 0)
    check_invariants(data)
    seqnos = [p.seqno for p in data.paths]
    assert seqnos == sorted(seqnos)
    for p in data.paths:
        segs = seg_array(data, p.seg_ids)
        # line first, then the curve pieces, chained
        assert not data.segments[p.seg_ids[0]].curve
        assert all(data.segments[i].curve for i in p.seg_ids[1:])
        assert np.allclose(segs[1:, :2], segs[:-1, 2:])


def test_build_geometry_accepts_both_drawing_formats_and_quads():
    """``get_cdrawings`` tuples and ``get_drawings`` objects give the same result."""
    tuple_drawings = [
        {"items": [("qu", ((10, 10), (60, 20), (5, 40), (55, 50)))], "type": "s", "color": (0, 0, 0),
         "width": 1.0, "dashes": "[] 0", "layer": "", "seqno": 0, "closePath": False},
        {"items": [("re", (100, 100, 150, 120), 1)], "type": "f", "fill": (1, 0, 0), "layer": "L1", "seqno": 1},
        {"items": [("l", (0, 0), (10, 0)), ("c", (10, 0), (12, 5), (18, 5), (20, 0))], "type": "s",
         "color": (0, 0, 1), "width": 0.25, "dashes": "[ 2 1 ] 0", "layer": "L2", "seqno": 2, "closePath": True},
    ]
    object_drawings = [
        {**tuple_drawings[0], "items": [("qu", pymupdf.Quad((10, 10), (60, 20), (5, 40), (55, 50)))]},
        {**tuple_drawings[1], "items": [("re", pymupdf.Rect(100, 100, 150, 120), 1)]},
        {**tuple_drawings[2], "items": [("l", pymupdf.Point(0, 0), pymupdf.Point(10, 0)),
                                        ("c", pymupdf.Point(10, 0), pymupdf.Point(12, 5), pymupdf.Point(18, 5),
                                         pymupdf.Point(20, 0))]},
    ]
    identity = (1, 0, 0, 1, 0, 0)
    g1 = pe._build_geometry(tuple_drawings, identity, 600, 400)
    g2 = pe._build_geometry(object_drawings, identity, 600, 400)
    assert g1 == g2
    quad = seg_array(PageData(0, 600, 400, 0, False, False, "", 0, "", g1.styles, g1.paths, g1.segments),
                     g1.paths[0].seg_ids)
    # ul -> ur -> lr -> ll -> ul
    assert quad.tolist() == [[10, 10, 60, 20], [60, 20, 55, 50], [55, 50, 5, 40], [5, 40, 10, 10]]
    assert g1.paths[0].closed and g1.paths[1].closed and g1.paths[2].closed
    assert g1.paths[2].n_curves == 1
    assert g1.layers == ["L1", "L2"]
    assert set(g1.styles) == {"w1.00|#000000||", "fill|#ff0000|L1", "w0.25|#0000ff|2 1|L2"}


def test_build_geometry_skips_malformed_drawings():
    good = {"items": [("l", (0, 0), (10, 0))], "type": "s", "color": (0, 0, 0), "width": 1, "seqno": 0}
    drawings = [
        good,
        {"items": [("l", (0, 0), (10, 0)), ("l", None, (5, 5))], "type": "s", "color": (0, 0, 0), "seqno": 1},
        {"items": [("c", (0, 0), (1, 1))], "type": "s", "seqno": 2},  # too few points
        {"items": None, "type": "s"},
        {"items": [("zz", 1, 2)], "type": "s"},  # unknown operator only
        {"items": [("l", (float("nan"), 0), (10, 0)), ("l", (0, 50), (10, 50))], "type": "s", "color": [0, 0, 0],
         "seqno": 3},
        {**good, "items": [("l", (0, 20), (10, 20))], "seqno": 4},
    ]
    g = pe._build_geometry(drawings, (1, 0, 0, 1, 0, 0), 600, 400)
    assert [p.seqno for p in g.paths] == [0, 3, 4]
    assert [(s.x1, s.y1, s.x2, s.y2) for s in g.segments] == [(0, 0, 10, 0), (0, 50, 10, 50), (0, 20, 10, 20)]
    assert [s.path_id for s in g.segments] == [0, 1, 2]


def test_flatten_beziers_degenerate_inputs():
    segs, cidx, piece = pe.flatten_beziers(np.zeros((0, 8)))
    assert segs.shape == (0, 4) and len(cidx) == len(piece) == 0
    # a "curve" whose control points coincide -> one (zero-length) piece, later dropped
    segs, cidx, piece = pe.flatten_beziers(np.array([[5, 5, 5, 5, 5, 5, 5, 5]], dtype=float))
    assert segs.shape == (1, 4)
    # absurd control points are capped
    segs, _, _ = pe.flatten_beziers(np.array([[0, 0, 1e7, 1e7, -1e7, 1e7, 0, 1]], dtype=float))
    assert len(segs) == pe.BEZIER_MAX_PIECES
    # straight "curve" stays one piece
    segs, _, _ = pe.flatten_beziers(np.array([[0, 0, 10, 0, 20, 0, 30, 0]], dtype=float))
    assert segs.tolist() == [[0, 0, 30, 0]]


# ---------------------------------------------------------------------------- text


def test_text_spans_split_on_padding_runs():
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    page.insert_text((50, 50), 'HELLO   WORLD', fontsize=10)
    page.insert_text((50, 80), '2" V', fontsize=10)  # one space: one span
    page.insert_text((50, 110), '(E)4"S  3/4"HW', fontsize=10)  # two spaces: one span
    page.insert_text((50, 140), '1/2"CW      1/2"HWR     3/4"HW', fontsize=8)
    page.insert_text((50, 170), "   PADDED   ", fontsize=10)
    page.insert_text((50, 200), "    ", fontsize=10)  # blank span: skipped
    page = reopen(doc)[0]
    data = pe.extract_page(page, 0)
    check_invariants(data)
    assert [t.text for t in data.texts] == [
        "HELLO", "WORLD", '2" V', '(E)4"S  3/4"HW', '1/2"CW', '1/2"HWR', '3/4"HW', "PADDED",
    ]
    words = {w[4]: w[:4] for w in page.get_text("words")}
    for t in data.texts:
        if t.text in words:  # split pieces get exact (character) bboxes
            assert t.bbox == pytest.approx(words[t.text], abs=0.01)
    hello, world = data.texts[0], data.texts[1]
    assert hello.bbox[2] < world.bbox[0]
    assert data.texts[7].bbox[0] > 50 + 2 * 2.5  # leading blanks are not part of the bbox
    assert all(t.size == 10 for t in data.texts[:4]) and data.texts[4].size == 8


def test_text_split_on_glyph_gap():
    # The second string is positioned (TJ offset) far from the first inside one text object.
    content = "BT /F1 10 Tf 1 0 0 1 100 300 Tm [(2\"V) -2500 (4\"S)] TJ ET " \
              "BT /F1 10 Tf 1 0 0 1 100 200 Tm [(1/2) -150 (\"CW)] TJ ET"
    data = pe.extract_page(raw_page_doc(content, font=True)[0], 0)
    check_invariants(data)
    texts = [t.text for t in data.texts]
    assert texts[:2] == ['2"V', '4"S']
    assert "".join(texts[2:]).replace(" ", "") == '1/2"CW'


def test_text_outside_clip_paths_is_dropped():
    content = (
        "q 100 100 200 200 re W n "
        "BT /F1 10 Tf 1 0 0 1 150 150 Tm (2\"V) Tj ET "  # inside the viewport
        "BT /F1 10 Tf 1 0 0 1 20 20 Tm (4\"S) Tj ET "  # outside: hidden
        "Q BT /F1 10 Tf 1 0 0 1 20 40 Tm (TITLE) Tj ET"  # unclipped
    )
    data = pe.extract_page(raw_page_doc(content, font=True)[0], 0)
    assert [t.text for t in data.texts] == ['2"V', "TITLE"]


def test_split_span_chars_unit():
    def chars(spec):
        out, x = [], 0.0
        for ch, adv in spec:
            out.append({"c": ch, "bbox": (x, 0.0, x + adv, 10.0)})
            x += adv
        return out

    cs = chars([("A", 5), ("B", 5), (" ", 2), ("C", 5)])
    assert pe.split_span_chars(cs, 1, 0, 10) == [(0, 3)]
    cs = chars([("A", 5), (" ", 2), (" ", 2), (" ", 2), ("C", 5), (" ", 2), ("D", 5)])
    assert pe.split_span_chars(cs, 1, 0, 10) == [(0, 0), (4, 6)]
    cs = chars([("A", 5), (" ", 16), ("C", 5)])  # one very wide (synthetic) space
    assert pe.split_span_chars(cs, 1, 0, 10) == [(0, 0), (2, 2)]
    cs = chars([(" ", 3), (" ", 3)])
    assert pe.split_span_chars(cs, 1, 0, 10) == []
    # vertical text (dir = (0, -1)): gaps measured along y, going up
    vert = [{"c": "A", "bbox": (0, 90, 10, 100)}, {"c": "B", "bbox": (0, 80, 10, 90)},
            {"c": "C", "bbox": (0, 40, 10, 50)}]
    assert pe.split_span_chars(vert, 0, -1, 10) == [(0, 1), (2, 2)]
    # overlapping glyphs (fake bold) never split
    over = [{"c": "A", "bbox": (0, 0, 5, 10)}, {"c": "A", "bbox": (0.3, 0, 5.3, 10)}]
    assert pe.split_span_chars(over, 1, 0, 10) == [(0, 1)]


def _chars(text: str, x0: float = 0.0, adv: float = 5.0, y0: float = 0.0, h: float = 10.0) -> list[dict]:
    return [{"c": ch, "bbox": (x0 + i * adv, y0, x0 + (i + 1) * adv, y0 + h)} for i, ch in enumerate(text)]


def test_control_characters_count_as_blanks():
    # CID fonts without ToUnicode often surface CID 3 (space) as "\x03"
    assert pe.split_span_chars(_chars("A\x03\x03\x03B"), 1, 0, 10) == [(0, 0), (4, 4)]
    out: list = []
    line = {"dir": (1.0, 0.0)}
    pe._append_span_pieces(out, line, {"chars": _chars('2"\x03V'), "size": 10, "font": "F"},
                           (1, 0, 0, 1, 0, 0), 600, 400)
    assert [t.text for t in out] == ['2" V']


def test_text_extraction_isolates_malformed_spans():
    class FakePage:
        def get_text(self, *args, **kwargs):
            good = {"chars": _chars("4\"S", x0=10, y0=20), "size": 8, "font": "Helv"}
            bad = {"chars": [{"c": "X", "bbox": ("a", "b")}], "size": 8}
            rotated = {"chars": [{"c": "U", "bbox": (100, 90, 110, 100)}, {"c": "P", "bbox": (100, 80, 110, 90)}],
                       "size": 9}
            return {"blocks": [
                {"type": 1},  # image block
                {"type": 0, "lines": [{"dir": (1, 0), "spans": [bad, good]},
                                      {"dir": (0, -1), "spans": [rotated]}]},
            ]}

    texts = pe._extract_texts(FakePage(), (0, 1, -1, 0, 400, 0), 400, 600)  # /Rotate 90
    assert [(t.text, t.angle, t.size, t.font) for t in texts] == [('4"S', -90.0, 8.0, "Helv"), ("UP", 0.0, 9.0, "")]
    # (10..25, 20..30) unrotated -> x' = 400 - y, y' = x
    assert texts[0].bbox == (370.0, 10.0, 380.0, 25.0)
    assert [t.id for t in texts] == [0, 1]


@pytest.mark.parametrize("rotation", [0, 90])
def test_autocad_shx_text_comments_become_spans(rotation):
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    page.insert_text((50, 50), "REAL TEXT", fontsize=10)
    horiz = page.add_rect_annot(pymupdf.Rect(100, 100, 130, 108))
    horiz.set_border(width=0)
    vert = page.add_polygon_annot([(200, 200), (200, 150), (208, 150), (208, 200)])  # reads upwards
    dup = page.add_rect_annot(pymupdf.Rect(50, 41, 110, 53))  # duplicates real text: skipped
    note = page.add_rect_annot(pymupdf.Rect(300, 300, 340, 320))  # reviewer comment: ignored
    for annot, content, title in (
        (horiz, '2"V', "AutoCAD SHX Text"),
        (vert, '4"S\n', "AutoCAD SHX Text"),
        (dup, "REAL TEXT", "AutoCAD SHX Text"),
        (note, "check slope", "J. Reviewer"),
    ):
        annot.set_info(content=content, title=title, subject=title)
        annot.set_opacity(0)
        annot.update()
    page.set_rotation(rotation)
    data = pe.extract_page(reopen(doc)[0], 0)
    check_invariants(data)
    by_text = {t.text: t for t in data.texts}
    assert set(by_text) == {"REAL TEXT", '2"V', '4"S'}
    assert by_text["REAL TEXT"].font != "SHX"
    shx_h, shx_v = by_text['2"V'], by_text['4"S']
    assert shx_h.font == shx_v.font == "SHX"
    m = reopen(doc)[0].rotation_matrix
    expect_h = pymupdf.Rect(100, 100, 130, 108) * m
    expect_v = pymupdf.Rect(200, 150, 208, 200) * m
    assert shx_h.bbox == pytest.approx(tuple(expect_h), abs=0.01)
    assert shx_v.bbox == pytest.approx(tuple(expect_v), abs=0.01)
    assert shx_h.size == pytest.approx(8) and shx_v.size == pytest.approx(8)
    assert (shx_h.angle, shx_v.angle) == ((0.0, 90.0) if rotation == 0 else (-90.0, 0.0))


@pytest.mark.parametrize("mediabox", ["[0 0 600 400]", "[-100 -50 500 350]"])
@pytest.mark.parametrize("cropbox", [None, "[60 70 400 330]"])
@pytest.mark.parametrize("rotation", [0, 90, 270])
def test_shx_text_bbox_matches_annotation_rect(mediabox, cropbox, rotation):
    """Raw xref reads must map PDF space exactly like PyMuPDF's own Annot.rect."""
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    lo = -100 if mediabox.startswith("[-100") else 0
    add_raw_shx_annots(doc, page, [('3/4"HW', (lo + 150, 200, lo + 190, 208))])
    doc.xref_set_key(page.xref, "MediaBox", mediabox)
    if cropbox:
        doc.xref_set_key(page.xref, "CropBox", cropbox if lo == 0 else "[-60 -20 300 300]")
    doc.xref_set_key(page.xref, "Rotate", str(rotation))
    page = reopen(doc)[0]
    data = pe.extract_page(page, 0)
    (span,) = data.texts
    expected = next(page.annots()).rect * page.rotation_matrix
    assert span.text == '3/4"HW' and span.font == "SHX"
    assert span.bbox == pytest.approx(tuple(expected), abs=1e-3)
    assert span.size == pytest.approx(8)
    assert span.angle == {0: 0.0, 90: -90.0, 270: 90.0}[rotation]


def test_many_shx_comments_are_fast():
    doc = pymupdf.open()
    page = doc.new_page(width=2592, height=1728)
    rng = np.random.default_rng(1)
    specs = [(f'{i % 4 + 1}"V', (x, y, x + 30, y + 8)) for i, (x, y) in
             enumerate(zip(rng.uniform(0, 2500, 5000), rng.uniform(0, 1700, 5000)))]
    add_raw_shx_annots(doc, page, specs)
    page = reopen(doc)[0]
    t0 = time.perf_counter()
    data = pe.extract_page(page, 0)
    assert time.perf_counter() - t0 < 3.0
    assert len(data.texts) == 5000 and all(t.font == "SHX" for t in data.texts)


# ------------------------------------------------------------- page classification


def test_has_vector_threshold_and_border():
    border = "0 0 0 RG 2 w 10 10 1204 772 re S 20 20 1184 752 re S"
    data = pe.extract_page(raw_page_doc(border, 1224, 792)[0], 0)
    assert not data.has_vector and not data.is_raster and len(data.segments) == 8

    few = border + "\n" + random_lines_content(100, 1224, 792)
    data = pe.extract_page(raw_page_doc(few, 1224, 792)[0], 0)
    assert not data.has_vector

    many = border + "\n" + random_lines_content(pe.VECTOR_MIN_LINEWORK, 1224, 792)
    data = pe.extract_page(raw_page_doc(many, 1224, 792)[0], 0)
    assert data.has_vector and not data.is_raster
    check_invariants(data)

    # circles: each bezier counts once, not once per flattened chord
    circles = "0 0 0 RG 1 w " + " ".join(
        f"{x} 100 m {x} 111 {x + 9} 120 {x + 20} 120 c {x + 31} 120 {x + 40} 111 {x + 40} 100 c S"
        for x in range(10, 1100, 50)
    )
    data = pe.extract_page(raw_page_doc(circles, 1224, 792)[0], 0)
    assert len(data.segments) > pe.VECTOR_MIN_LINEWORK and not data.has_vector


def test_raster_detection_image_only_page():
    data = pe.extract_page(image_page_doc()[0], 0)
    assert data.is_raster and not data.has_vector
    assert data.segments == [] and data.paths == []

    # two images tiling the page -> union coverage counts
    halves = [pymupdf.Rect(0, 0, 612, 792), pymupdf.Rect(612, 0, 1224, 792)]
    data = pe.extract_page(image_page_doc(rects=halves)[0], 0)
    assert data.is_raster

    # image on half the page only -> not a scan
    data = pe.extract_page(image_page_doc(rects=[pymupdf.Rect(0, 0, 612, 792)])[0], 0)
    assert not data.is_raster

    # scanned background with real CAD linework on top -> vector, not raster
    lines = random_lines_content(400, 1224, 792)
    data = pe.extract_page(image_page_doc(extra_content=lines)[0], 0)
    assert data.has_vector and not data.is_raster


def test_rotated_raster_page():
    doc = image_page_doc(width=792, height=1224)
    doc[0].set_rotation(90)
    data = pe.extract_page(reopen(doc)[0], 0)
    assert (data.width, data.height) == (1224, 792)
    assert data.is_raster and not data.has_vector


# ------------------------------------------------------------ extract_document


def _three_page_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    p0 = doc.new_page(width=1224, height=792)
    draw_scene(p0)
    content = random_lines_content(300, 1224, 792, seed=3)
    doc.update_stream(p0.get_contents()[0], doc.xref_stream(p0.get_contents()[0]) + b"\n" + content.encode())
    p1 = doc.new_page(width=600, height=400)
    draw_scene(p1)
    p1.set_rotation(90)
    p2 = doc.new_page(width=612, height=792)
    p2.insert_text((72, 72), "GENERAL NOTES", fontsize=12)
    return save(doc, path)


def test_extract_document_outputs_and_cache(tmp_path):
    pdf = _three_page_pdf(tmp_path / "set.pdf")
    out = tmp_path / "doc"
    calls: list[tuple[float, str]] = []
    pages = pe.extract_document(str(pdf), str(out), render_dpi=100, thumb_width=200,
                                progress=lambda f, m: calls.append((f, m)))
    assert len(pages) == 3
    assert [p.index for p in pages] == [0, 1, 2]
    assert pages[0].has_vector and not pages[1].has_vector and not pages[2].has_vector
    assert pages[1].rotation == 90 and (pages[1].width, pages[1].height) == (400, 600)
    for i, page in enumerate(pages):
        check_invariants(page)
        assert page.image == f"pages/page_{i:03d}.png" and page.thumb == f"pages/thumb_{i:03d}.png"
        assert page.image_dpi == 100
        img = pymupdf.Pixmap(str(out / page.image))
        assert abs(img.w - page.width * 100 / 72) <= 1 and abs(img.h - page.height * 100 / 72) <= 1
        thumb = pymupdf.Pixmap(str(out / page.thumb))
        assert thumb.w == 200 and abs(thumb.h - 200 * page.height / page.width) <= 1
        assert (out / "cache" / f"page_{i:03d}.json.gz").is_file()
        assert pe.load_page(str(out), i) == page == page_from_json(to_json(page))
    # rendered PNG of the rotated page is in display space: segment midpoints are inked
    gray = np.asarray(cv2_gray(out / pages[1].image))
    for s in pages[1].segments:
        assert darkest_near(gray, (s.x1 + s.x2) / 2, (s.y1 + s.y2) / 2, 100) < 140
    fractions = [f for f, _ in calls]
    assert fractions[0] == 0.0 and fractions[-1] == 1.0 and fractions == sorted(fractions)
    assert len(calls) == 4 and all(isinstance(m, str) and m for _, m in calls)
    assert not list(out.rglob("*.tmp")), "temp files must not be left behind"


def cv2_gray(path: Path) -> np.ndarray:
    import cv2

    return cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)


def test_columnar_cache_round_trips_and_reads_the_reference_layout():
    page = _scene_page(90)
    data = pe.extract_page(page, 0)
    doc = json.loads(pe._page_to_json(data))
    assert doc["format"] == pe.CACHE_FORMAT
    assert doc["segments"].keys() == {"id", "x1", "y1", "x2", "y2", "style", "path_id", "curve"}
    assert len(doc["segments"]["x1"]) == len(data.segments) > 0
    assert page_from_json(pe._page_to_json(data)) == data == page_from_json(to_json(data))


def test_page_cache_is_compressed_and_legacy_json_still_loads(tmp_path):
    import gzip

    data = pe.extract_page(_scene_page(0), 0)
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / "page_000.json").write_text(to_json(data))  # written by an earlier version
    assert pe.load_page(str(tmp_path), 0) == data
    gz = tmp_path / "cache" / "page_000.json.gz"
    gz.write_bytes(gzip.compress(pe._page_to_json(data).encode()))
    (tmp_path / "cache" / "page_000.json").write_text("{not json")  # the new cache wins
    assert pe.load_page(str(tmp_path), 0) == data
    assert gz.stat().st_size < 0.5 * len(to_json(data))


def test_extract_document_without_geometry_returns_stubs(tmp_path):
    src = GENERATED / "set_basic.pdf"
    if not src.exists():
        pytest.skip("generated fixtures missing")
    full = pe.extract_document(str(src), str(tmp_path / "a"), render_dpi=20)
    stubs = pe.extract_document(str(src), str(tmp_path / "b"), render_dpi=20, keep_geometry=False)
    assert len(stubs) == len(full) > 1
    for s, f in zip(stubs, full):
        assert not (s.segments or s.paths or s.texts or s.styles or s.layers)
        assert (s.index, s.width, s.height, s.rotation, s.has_vector, s.is_raster, s.image, s.thumb, s.image_dpi,
                s.warnings) == (f.index, f.width, f.height, f.rotation, f.has_vector, f.is_raster, f.image, f.thumb,
                                f.image_dpi, f.warnings)
        assert pe.load_page(str(tmp_path / "b"), s.index) == f


def test_too_complex_page_keeps_no_geometry(monkeypatch):
    page = _scene_page(0)
    assert pe.extract_page(page, 0).segments
    monkeypatch.setattr(pe, "MAX_DRAWINGS_PER_PAGE", 3)
    data = pe.extract_page(page, 0)
    assert not data.segments and not data.paths and not data.has_vector and not data.is_raster
    assert data.warnings == [pe.WARN_TOO_COMPLEX] and data.texts  # text is still read
    monkeypatch.setattr(pe, "MAX_DRAWINGS_PER_PAGE", 10**9)
    monkeypatch.setattr(pe, "MAX_SEGMENTS_PER_PAGE", 5)
    data = pe.extract_page(page, 0)
    assert not data.segments and data.warnings == [pe.WARN_TOO_COMPLEX]


def test_page_with_too_much_text_keeps_the_first_spans(monkeypatch):
    page = _scene_page(0)
    full = pe.extract_page(page, 0)
    assert len(full.texts) == 2 and not full.warnings
    monkeypatch.setattr(pe, "MAX_TEXTS_PER_PAGE", 1)
    data = pe.extract_page(page, 0)
    assert data.texts == full.texts[:1] and data.segments == full.segments  # linework is untouched
    assert data.warnings == [pe.WARN_TOO_MUCH_TEXT]


def test_load_page_missing_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        pe.load_page(str(tmp_path), 0)


def test_render_page(tmp_path):
    pdf = _three_page_pdf(tmp_path / "set.pdf")
    out = tmp_path / "x" / "p1.png"
    dpi = pe.render_page(str(pdf), 1, str(out), 72)
    assert dpi == 72
    pix = pymupdf.Pixmap(str(out))
    assert (pix.w, pix.h) == (400, 600)  # rotated page -> display space
    with pytest.raises(IndexError):
        pe.render_page(str(pdf), 3, str(out), 72)


def test_huge_sheet_render_is_capped(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "MAX_RENDER_PIXELS", 400_000)
    doc = pymupdf.open()
    page = doc.new_page(width=2592, height=1728)  # 36x24 in
    draw_scene(page)
    pdf = save(doc, tmp_path / "big.pdf")
    (page_data,) = pe.extract_document(str(pdf), str(tmp_path / "o"), render_dpi=150)
    assert page_data.image_dpi < 150
    pix = pymupdf.Pixmap(str(tmp_path / "o" / page_data.image))
    assert pix.w * pix.h <= 400_000
    assert abs(pix.w - page_data.width * page_data.image_dpi / 72) <= 1


# ------------------------------------------------------------------ robustness


def test_open_errors(tmp_path):
    with pytest.raises(FileNotFoundError):
        pe.extract_document(str(tmp_path / "missing.pdf"), str(tmp_path / "o"))

    empty = tmp_path / "empty.pdf"
    empty.write_bytes(b"")
    junk = tmp_path / "junk.pdf"
    junk.write_bytes(np.random.default_rng(0).integers(0, 256, 4000, dtype=np.uint8).tobytes())
    html = tmp_path / "page.pdf"
    html.write_bytes(b"<html><body>not a drawing</body></html>")
    ok = pymupdf.open()
    ok.new_page()
    truncated = tmp_path / "trunc.pdf"
    truncated.write_bytes(ok.tobytes()[:60])
    locked = tmp_path / "locked.pdf"
    d = pymupdf.open()
    d.new_page().insert_text((50, 50), "secret")
    d.save(str(locked), encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="user")
    for bad in (empty, junk, html, truncated, locked):
        with pytest.raises(ValueError) as exc:
            pe.extract_document(str(bad), str(tmp_path / "o"))
        msg = str(exc.value)  # a sentence for the estimator: no internal file name, no MuPDF detail
        assert "PDF" in msg and msg.endswith(".") and bad.name not in msg
    with pytest.raises(ValueError, match="password"):
        pe.render_page(str(locked), 0, str(tmp_path / "x.png"), 72)


def test_owner_password_only_pdf_is_readable(tmp_path):
    path = tmp_path / "restricted.pdf"
    d = pymupdf.open()
    page = d.new_page(width=600, height=400)
    draw_scene(page)
    d.save(str(path), encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="", permissions=0)
    (data,) = pe.extract_document(str(path), str(tmp_path / "o"))
    assert len(data.segments) > 20 and data.texts


def test_broken_page_degrades_without_failing_the_document(tmp_path, monkeypatch):
    pdf = _three_page_pdf(tmp_path / "set.pdf")
    real = pe.extract_page

    def flaky(page, index):
        if index == 1:
            raise RuntimeError("simulated broken page")
        return real(page, index)

    monkeypatch.setattr(pe, "extract_page", flaky)
    pages = pe.extract_document(str(pdf), str(tmp_path / "o"), render_dpi=50)
    assert len(pages) == 3
    broken = pages[1]
    assert not broken.has_vector and not broken.is_raster and broken.segments == [] and broken.texts == []
    assert (broken.width, broken.height, broken.rotation) == (400, 600, 90)
    assert (tmp_path / "o" / broken.image).is_file() and (tmp_path / "o" / broken.thumb).is_file()
    assert pages[0].has_vector


def test_render_failure_writes_placeholder(tmp_path, monkeypatch):
    pdf = _three_page_pdf(tmp_path / "set.pdf")

    def boom(page, dpi):
        raise RuntimeError("simulated render failure")

    monkeypatch.setattr(pe, "_render_pixmap", boom)
    pages = pe.extract_document(str(pdf), str(tmp_path / "o"), render_dpi=50, thumb_width=64)
    for p in pages:
        pix = pymupdf.Pixmap(str(tmp_path / "o" / p.image))
        assert abs(pix.w - p.width * 50 / 72) <= 1
        assert set(pix.samples) == {255}
        assert pymupdf.Pixmap(str(tmp_path / "o" / p.thumb)).w == 64
    assert pages[0].has_vector  # geometry is unaffected by the render failure


def test_garbage_content_streams_do_not_crash(tmp_path):
    doc = pymupdf.open()
    garbage = [
        b"q 1 0 0 RG BT /F9 12 Tf (x) Tj ]]] << /Foo 10 10 m 100 l S Q",
        b"0 0 0 RG 1 w 10 10 m 100 100 l S BI /W 10 /H 10 /BPC 8 /CS /G ID \x00\x01 EI",
        b"\x00\xff\xfe" * 300,
        b"0 0 0 RG 1 w 10 10 m 100 100 l S q q q q 1e400 0 0 1 0 0 cm 5 5 m 50 50 l S",
    ]
    for content in garbage:
        page = doc.new_page(width=300, height=300)
        xref = doc.get_new_xref()
        doc.update_object(xref, "<<>>")
        doc.update_stream(xref, content)
        doc.xref_set_key(page.xref, "Contents", f"{xref} 0 R")
    page = doc.new_page(width=300, height=300)
    doc.xref_set_key(page.xref, "Contents", "999 0 R")  # dangling reference
    page = doc.new_page(width=300, height=300)
    doc.xref_set_key(page.xref, "MediaBox", "[0 0 0 0]")  # degenerate size
    pdf = save(doc, tmp_path / "garbage.pdf")
    pages = pe.extract_document(str(pdf), str(tmp_path / "o"), render_dpi=36)
    assert len(pages) == 6
    for p in pages:
        check_invariants(p)
        assert p.width > 0 and p.height > 0
        assert (tmp_path / "o" / p.image).is_file()
        assert all(math.isfinite(v) for s in p.segments for v in (s.x1, s.y1, s.x2, s.y2))


def test_progress_exceptions_propagate(tmp_path):
    pdf = _three_page_pdf(tmp_path / "set.pdf")

    class Cancelled(Exception):
        pass

    def cancel(fraction, message):
        if fraction > 0.5:
            raise Cancelled

    with pytest.raises(Cancelled):
        pe.extract_document(str(pdf), str(tmp_path / "o"), render_dpi=36, progress=cancel)


# ------------------------------------------------------------------ performance


def test_performance_100k_lines():
    content = random_lines_content(100_000, 2592, 1728, seed=7)
    page = raw_page_doc(content, 2592, 1728)[0]
    t0 = time.perf_counter()
    data = pe.extract_page(page, 0)
    elapsed = time.perf_counter() - t0
    assert len(data.segments) == 100_000 and len(data.paths) == 100_000
    assert data.has_vector
    assert elapsed < 6.0, f"100k-line page took {elapsed:.2f}s"
    t0 = time.perf_counter()
    encoded = pe._page_to_json(data)
    assert time.perf_counter() - t0 < 3.0
    assert len(encoded) < 300 * 100_000  # ~270 bytes per segment + its path


# ---------------------------------------------------------------- real-world data


@pytest.mark.skipif(not SCAN_SET.is_file(), reason="client sample set not available")
def test_scan_set_raster_set(tmp_path):
    doc = pymupdf.open(str(SCAN_SET))
    try:
        first = pe.extract_page(doc[0], 0)
        assert first.is_raster and not first.has_vector
        assert (first.width, first.height, first.rotation) == (1224, 792, 0)
        for i in range(1, doc.page_count):
            data = pe.extract_page(doc[i], i)
            assert data.is_raster and not data.has_vector
    finally:
        doc.close()
    out = tmp_path / "scan_set.png"  # rendered only into pytest's temp dir
    assert pe.render_page(str(SCAN_SET), 0, str(out), 150) == 150
    pix = pymupdf.Pixmap(str(out))
    assert (pix.w, pix.h) == (2550, 1650)


GENERATED_PDFS = sorted(GENERATED.glob("*.pdf")) if GENERATED.is_dir() else []


@pytest.mark.skipif(not GENERATED_PDFS, reason="no generated fixtures yet")
@pytest.mark.parametrize("pdf", GENERATED_PDFS, ids=[p.name for p in GENERATED_PDFS])
def test_generated_fixtures_smoke(pdf, tmp_path):
    """Synthetic CAD sets (rotated / half-size / OCG / SHX variants): sane and aligned."""
    pages = pe.extract_document(str(pdf), str(tmp_path / "o"), render_dpi=72, thumb_width=120)
    assert pages
    rng = np.random.default_rng(0)
    doc = pymupdf.open(str(pdf))
    for p in pages:
        check_invariants(p)
        assert (tmp_path / "o" / p.image).is_file()
        stroked = [s for s in p.segments if not s.style.startswith("fill|")
                   and math.hypot(s.x2 - s.x1, s.y2 - s.y1) > 3 and not p.styles[s.style].color == "#ffffff"]
        if not stroked:
            continue
        dpi = 288  # thin gray background pens (0.15 pt at half size) vanish at lower resolutions
        img = gray_render(doc[p.index], dpi)
        sample = [stroked[i] for i in rng.choice(len(stroked), size=min(300, len(stroked)), replace=False)]
        inked = sum(darkest_near(img, (s.x1 + s.x2) / 2, (s.y1 + s.y2) / 2, dpi, radius_px=2) < 200 for s in sample)
        assert inked >= 0.95 * len(sample), f"page {p.index}: only {inked}/{len(sample)} midpoints on ink"
    # a CAD export has detectable linework somewhere; a flattened (scanned) set is all raster
    assert any(p.has_vector for p in pages) or all(p.is_raster for p in pages)


@pytest.mark.skipif(not (GENERATED / "plan_rotated.pdf").is_file() or not (GENERATED / "set_basic.pdf").is_file(),
                    reason="generated rotated/basic variants not available")
def test_generated_rotated_variant_matches_unrotated_plan():
    """The /Rotate 90 variant displays exactly like the plain plan: so must its extraction."""
    from scipy.spatial import cKDTree

    rotated = pe.extract_page(pymupdf.open(str(GENERATED / "plan_rotated.pdf"))[0], 0)
    basic_doc = pymupdf.open(str(GENERATED / "set_basic.pdf"))
    candidates = (pe.extract_page(page, page.number) for page in basic_doc)
    plain = next(
        (p for p in candidates if (len(p.segments), len(p.texts)) == (len(rotated.segments), len(rotated.texts))),
        None,
    )
    if plain is None:
        pytest.skip("no page of set_basic corresponds to plan_rotated")
    assert rotated.rotation % 180 == 90 and (rotated.width, rotated.height) == (plain.width, plain.height)

    def canon(page: PageData) -> np.ndarray:
        arr = seg_array(page)
        swap = (arr[:, 0] > arr[:, 2]) | ((arr[:, 0] == arr[:, 2]) & (arr[:, 1] > arr[:, 3]))
        arr[swap] = arr[swap][:, [2, 3, 0, 1]]
        return arr

    a, b = canon(rotated), canon(plain)
    assert len(a) == len(b)
    dist, _ = cKDTree(b).query(a)
    assert dist.max() < 0.01
    ta = np.array([t.bbox for t in rotated.texts])
    tb = np.array([t.bbox for t in plain.texts])
    dist, idx = cKDTree(tb).query(ta)
    assert dist.max() < 0.01
    assert all(rotated.texts[i].text == plain.texts[k].text and rotated.texts[i].angle == plain.texts[k].angle
               for i, k in enumerate(idx))
