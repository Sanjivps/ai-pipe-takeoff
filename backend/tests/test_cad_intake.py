"""CAD intake: DXF extraction (pipeline/dxf_extract.py), upload of DXF / DWG / IFC, and
the real pipeline end to end on synthetic DXF plans with ground truth
(tests/fixtures/cad/plumbing_dxf.py).

End-to-end thresholds are the PDF pipeline's (tests/test_e2e.py): total LF within 3 %,
>= 97 % recall, >= 95 % of LF on the right system, >= 90 % on the right size, fittings
within 10 % per type, fixtures >= 95 % precision / recall; and the scale is EXACT.
"""
from __future__ import annotations

import io
import math
import os
import stat
from collections import Counter
from pathlib import Path

import ezdxf
import numpy as np
import pytest
from fastapi.testclient import TestClient

import sandbox_faults as F
from app import jobs, sandbox
from app.main import create_app
from app.pipeline import dwg_convert, dxf_extract
from app.pipeline.pdf_extract import load_page
from app.pipeline.types import ScaleInfo, View, page_from_json
from app.services import cad_intake
from e2e_helpers import score_sheet, wait_job
from fixtures.cad import plumbing_dxf

pytestmark = pytest.mark.filterwarnings("ignore::ResourceWarning", "ignore::DeprecationWarning")


@pytest.fixture(scope="module")
def cad_dir(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("cad")
    for v in plumbing_dxf.VARIANTS:
        plumbing_dxf.write(v, out)
    return out


@pytest.fixture(scope="module")
def pages(cad_dir, tmp_path_factory):
    """Extracted sheets per variant (real files: renders, cache, source.pdf)."""
    out = {}
    for v in plumbing_dxf.VARIANTS:
        target = tmp_path_factory.mktemp(f"x-{v}")
        out[v] = (target, dxf_extract.extract_document(str(cad_dir / f"cad_{v}.dxf"), str(target)))
    return out


def _seg_len(page, layer: str) -> float:
    keys = {k for k, s in page.styles.items() if s.layer == layer and not k.startswith("fill|")}
    return sum(math.dist((s.x1, s.y1), (s.x2, s.y2)) for s in page.segments if s.style in keys)


# ====================================================================== sniffing

@pytest.mark.parametrize("head,name,fmt", [
    (b"%PDF-1.7\n...", "set.pdf", "pdf"),
    (b"junk before %PDF-1.4", "set.pdf", "pdf"),
    (b"  0\r\nSECTION\r\n  2\r\nHEADER\r\n", "plan.dxf", "dxf"),
    (b"999\nDXF created by ezdxf\n  0\nSECTION\n", "plan.dxf", "dxf"),
    (b"\xef\xbb\xbf0\nSECTION\n2\nHEADER", None, "dxf"),
    (b"AutoCAD Binary DXF\r\n\x1a\x00", "plan.dxf", "dxf"),
    (b"AC1032\x00\x00\x00", "plan.dwg", "dwg"),
    (b"AC1015", None, "dwg"),
    (b"ISO-10303-21;\nHEADER;", "model.ifc", "ifc"),
    (b"PK\x03\x04", "model.ifczip", "ifc"),
    (b"hello world", "notes.txt", None),
    (b"", "empty.dxf", None),
])
def test_sniff_format(head, name, fmt):
    assert dxf_extract.sniff_format(head, name) == fmt


def test_source_format_refusals(monkeypatch):
    monkeypatch.setattr(dxf_extract, "dwg_converter", lambda: None)
    with pytest.raises(cad_intake.UnsupportedDrawing) as e:
        cad_intake.source_format(b"AC1032....", "a.dwg")
    assert str(e.value) == dxf_extract.NO_DWG_CONVERTER and str(e.value).startswith("DWG files can’t be read here yet.")
    # R13 and older: refused at upload when Estimator's converter is the only one installed.
    monkeypatch.setattr(dxf_extract, "dwg_converter", lambda: ("estimator", "/x/estimator-dwg2dxf"))
    monkeypatch.setattr(dwg_convert, "available", lambda: [dwg_convert.Converter("estimator", "/x/estimator-dwg2dxf")])
    with pytest.raises(cad_intake.UnsupportedDrawing) as e:
        cad_intake.source_format(b"AC1012....", "old.dwg")
    assert str(e.value) == dxf_extract.OLD_DWG
    assert cad_intake.source_format(b"AC1014....", "r14.dwg") == "dwg"
    monkeypatch.setattr(dwg_convert, "available", lambda: [dwg_convert.Converter("estimator", "/x/estimator-dwg2dxf"),
                                                           dwg_convert.Converter("oda", "/x/ODAFileConverter")])
    assert cad_intake.source_format(b"AC1012....", "old.dwg") == "dwg"  # ODA reads R13
    monkeypatch.setattr(dxf_extract, "dwg_converter", lambda: None)
    with pytest.raises(cad_intake.UnsupportedDrawing) as e:
        cad_intake.source_format(b"ISO-10303-21;", "m.ifc")
    assert str(e.value) == "IFC models can’t be taken off yet. Export the sheets as PDF or DXF and upload those."
    with pytest.raises(cad_intake.UnsupportedDrawing, match="isn’t a valid DXF"):
        cad_intake.source_format(b"random text", "a.dxf")
    with pytest.raises(cad_intake.UnsupportedDrawing, match="isn’t a PDF, DXF or DWG drawing"):
        cad_intake.source_format(b"random text", "a.txt")
    assert cad_intake.source_format(b"%PDF-1.4", "a.dxf") == "pdf"  # content wins over the name


def test_dwg_converter_detection(monkeypatch, tmp_path):
    from app.pipeline import dwg_convert

    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.delenv("DWG_CONVERTER", raising=False)
    monkeypatch.setattr(os.path, "isfile", lambda p: False)
    monkeypatch.setattr(dwg_convert, "_repo_build", lambda: [])  # a tools/dwg2dxf build in this checkout
    monkeypatch.setattr(dwg_convert, "ESTIMATOR_PATHS", ())
    assert dxf_extract.dwg_converter() is None
    monkeypatch.undo()
    exe = tmp_path / "ODAFileConverter"
    exe.write_text("#!/bin/sh\n")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("DWG_CONVERTER", str(exe))
    assert dxf_extract.dwg_converter() == ("oda", str(exe))
    lib = tmp_path / "dwg2dxf"
    lib.write_text("#!/bin/sh\n")
    lib.chmod(lib.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("DWG_CONVERTER", str(lib))
    assert dxf_extract.dwg_converter() == ("libredwg", str(lib))


# ====================================================================== extraction: layout sheet

def test_layout_sheet_geometry_and_exact_scale(pages):
    out, (page,) = pages["layout"]
    assert (page.width, page.height) == (2592.0, 1728.0)  # ARCH D in points
    assert page.has_vector and not page.is_raster and page.rotation == 0
    assert (out / page.image).is_file() and (out / page.thumb).is_file()
    assert (out / "source.pdf").read_bytes().startswith(b"%PDF-")
    (view,) = page.cad_views
    assert view.scale.pts_per_ft == 18.0 and view.scale.confidence == 1.0 and view.scale.source == "text"
    assert view.scale.text == '1/4" = 1\'-0"'
    # viewport rect: centre (13, 13.5) in, 22 x 15 in, on a 24 in tall sheet (y down)
    assert view.bbox == (144.0, 216.0, 1728.0, 1296.0)
    for layer in ("P-SANR-PIPE", "P-VENT-PIPE", "P-DOMW-CPIP", "P-DOMW-HPIP", "A-WALL", "P-FIXT", "G-ANNO-TTLB"):
        assert layer in page.layers
    vent = [s for s in page.styles.values() if s.layer == "P-VENT-PIPE"]
    assert len(vent) == 1 and vent[0].dashes == "9 4.5"  # linetype 3/16" pattern in paper points
    assert all(s.dashes == "" for s in page.styles.values() if s.layer == "P-SANR-PIPE")
    san = next(s for s in page.styles.values() if s.layer == "P-SANR-PIPE")
    assert san.color == "#ff0000" and san.width == 1.4  # ACI 1 BYLAYER, 0.50 mm
    assert san.key == f"w1.40|#ff0000||P-SANR-PIPE"


def test_layout_text_spans(pages):
    _, (page,) = pages["layout"]
    by_text = Counter(t.text for t in page.texts)
    assert by_text["WC"] == 3 and by_text["LV"] == 4 and by_text["FD"] == 1  # ATTRIB tags
    assert by_text['4"S'] == 1 and by_text['3"W'] == 3 and by_text['3/4"CW'] == 1 and by_text['2"V'] == 2
    assert by_text["P1.01"] == 1 and by_text["PLUMBING PLAN"] == 2
    vertical = [t for t in page.texts if t.text == '3"W']
    assert all(t.angle == 90.0 for t in vertical)
    for t in vertical:  # rotated text: tall, narrow box
        assert t.bbox[3] - t.bbox[1] > t.bbox[2] - t.bbox[0]
    lab = next(t for t in page.texts if t.text == '4"S')
    assert lab.angle == 0.0 and 6.5 < lab.size < 7.5  # 3.33" cap at 1/4" -> 5 pt cap, ~7 pt font
    rotated = next(t for t in page.texts if t.text.startswith("MERIDIAN"))
    assert rotated.angle == 90.0
    # MTEXT: one span per (wrapped) line
    notes = [t for t in page.texts if t.text.startswith(("PLUMBING GENERAL NOTES", "1. ", "2. ", "3. "))]
    assert len(notes) >= 4
    assert len({round(t.bbox[1]) for t in notes}) == len(notes)


def test_label_positions_match_truth(pages, cad_dir):
    """Pipe labels sit on their pipe in display space (the viewport transform is exact)."""
    _, (page,) = pages["layout"]
    import json

    truth = json.loads((cad_dir / "cad_layout.truth.json").read_text())["pages"][0]
    lab = next(t for t in page.texts if t.text == '4"S')
    cy = (lab.bbox[1] + lab.bbox[3]) / 2
    main = next(p for p in truth["pipes"] if p["id"] == "san_main")
    assert abs(cy - main["points"][0][1]) < 1.0


def test_pipe_linework_lengths_in_display_space(pages):
    _, (page,) = pages["layout"]
    # SAN drawn = truth LF minus the label gaps and nothing else (SAN is never broken at crossings)
    truth_ft = 52.0 + 3 * 8.7 + 4.0
    drawn_ft = _seg_len(page, "P-SANR-PIPE") / 18.0
    assert truth_ft - 6 * 1.2 < drawn_ft < truth_ft


def test_page_cache_round_trip(pages):
    out, (page,) = pages["layout"]
    again = load_page(str(out), 0)
    assert again.cad_views == page.cad_views
    assert isinstance(again.cad_views[0], View) and isinstance(again.cad_views[0].scale, ScaleInfo)
    assert len(again.segments) == len(page.segments) and len(again.texts) == len(page.texts)
    assert again.styles == page.styles
    assert page_from_json(dxf_extract.page_to_json(page)).segments == page.segments


def test_stubs_without_geometry(cad_dir, tmp_path):
    (stub,) = dxf_extract.extract_document(str(cad_dir / "cad_layout.dxf"), str(tmp_path), keep_geometry=False)
    assert stub.segments == [] and stub.texts == [] and stub.cad_views
    assert stub.image == "pages/page_000.png" and stub.image_dpi == 150


def test_progress_messages(cad_dir, tmp_path):
    seen = []
    dxf_extract.extract_document(str(cad_dir / "cad_layout.dxf"), str(tmp_path), progress=lambda f, m: seen.append((f, m)))
    assert seen[0] == (0.0, "Opened drawing (1 sheet)") and seen[-1][0] == 1.0


# ====================================================================== extraction: model space only

def test_model_only_is_fitted_on_a_sheet_with_exact_scale(pages):
    _, (page,) = pages["model_only"]
    assert (page.width, page.height) == (2592.0, 1728.0)
    (view,) = page.cad_views
    assert view.scale.pts_per_ft == 36.0 and view.scale.text == '1/2" = 1\'-0"'  # largest scale that fits
    assert any("no plot layouts" in w for w in page.warnings)
    drawn_ft = _seg_len(page, "P-SANR-PIPE") / 36.0
    assert 82.1 - 6 * 1.2 < drawn_ft < 82.1
    vent = next(s for s in page.styles.values() if s.layer == "P-VENT-PIPE")
    # LTSCALE 48 in model space: 0.125" dash x 48 = 6" = 0.5 ft at 36 pt/ft
    assert vent.dashes == "18 9"


def test_model_fit_scale_choice_metric_and_huge():
    doc = ezdxf.new(units=6)  # meters
    doc.header["$MEASUREMENT"] = 1
    msp = doc.modelspace()
    for i in range(30):
        msp.add_line((0, i), (40, i))  # 40 m wide
    (page,) = dxf_extract.extract_pages(doc)
    ppf = page.cad_views[0].scale.pts_per_ft
    # 1:N metric scale on A1 landscape: 40 m must fit into (33.1 - 2) in
    n = 12.0 * 72.0 / ppf
    assert n in (50, 75, 100, 125, 200) and 40 / 0.3048 * ppf <= (841 / 25.4 - 2) * 72
    assert math.isclose(page.width, 841 / 25.4 * 72, rel_tol=1e-6)

    big = ezdxf.new(units=2)  # feet
    big.modelspace().add_line((0, 0), (100000, 0))
    big.modelspace().add_line((0, 0), (0, 10))
    (p2,) = dxf_extract.extract_pages(big)
    seg = max(p2.segments, key=lambda s: abs(s.x2 - s.x1))
    assert abs(seg.x2 - seg.x1) / p2.cad_views[0].scale.pts_per_ft == pytest.approx(100000, rel=1e-6)


def test_unitless_drawing_assumes_inches_and_warns():
    doc = ezdxf.new()
    doc.header["$INSUNITS"] = 0
    doc.header["$MEASUREMENT"] = 0
    for i in range(25):
        doc.modelspace().add_line((0, i * 12), (240, i * 12))
    (page,) = dxf_extract.extract_pages(doc)
    assert any("no units set, so inches were assumed" in w for w in page.warnings)


# ====================================================================== blocks / transforms

def _nested_doc():
    doc = ezdxf.new(units=1)
    doc.layers.add("P-SANR-PIPE", color=1)
    doc.layers.add("P-FIXT", color=3)
    inner = doc.blocks.new("INNER")
    inner.add_line((0, 0), (10, 0), dxfattribs={"layer": "0", "color": 0})  # BYBLOCK color, layer 0
    inner.add_text("A", height=2, dxfattribs={"layer": "0"}).set_placement((2, 1))
    outer = doc.blocks.new("OUTER", base_point=(1, 1))
    outer.add_blockref("INNER", (6, 1), dxfattribs={"rotation": 90, "color": 0, "layer": "0"})
    outer.add_circle((1, 1), 3, dxfattribs={"layer": "P-FIXT"})
    msp = doc.modelspace()
    msp.add_blockref("OUTER", (100, 100), dxfattribs={"xscale": -1, "color": 5, "layer": "P-SANR-PIPE"})
    msp.add_blockref("OUTER", (200, 0), dxfattribs={"rotation": 30, "layer": "P-SANR-PIPE"})
    ref = msp.add_blockref("OUTER", (300, 0), dxfattribs={"xscale": 2, "yscale": 0.5, "layer": "P-SANR-PIPE"})
    ref.add_attrib("TAG", "WC", (300, -10), dxfattribs={"height": 2})
    m = msp.add_blockref("INNER", (0, 300), dxfattribs={"layer": "P-SANR-PIPE", "row_count": 2, "column_count": 3,
                                                        "row_spacing": 20, "column_spacing": 30})
    assert m.mcount == 6
    return doc


def _model_geom(doc):
    reader = dxf_extract._Reader(doc)
    g = reader.model_geom(0.001)
    return reader, g


def test_nested_rotated_mirrored_inserts():
    _, g = _model_geom(_nested_doc())
    arr = g.np()
    segs = [(tuple(np.round(a, 6)), tuple(np.round(b, 6)), g.pens[g.path_pen[p]])
            for a, b, p in zip(arr["a"], arr["b"], arr["path"]) if g.pens[g.path_pen[p]].layer == "P-SANR-PIPE"
            and not arr["curve"][list(arr["path"]).index(p)]]
    lines = {(a, b) for a, b, _ in segs}
    # INNER line (0,0)-(10,0) at (6,1) rotated 90 in OUTER -> (6,1)-(6,11); OUTER base (1,1) -> (5,0)-(5,10)
    # mirrored insert at (100,100): x -> -x
    assert ((95.0, 100.0), (95.0, 110.0)) in lines
    # rotated 30 deg at (200, 0)
    c, s = math.cos(math.radians(30)), math.sin(math.radians(30))
    exp_a = (round(200 + 5 * c, 6), round(5 * s, 6))
    exp_b = (round(200 + 5 * c - 10 * s, 6), round(5 * s + 10 * c, 6))
    assert (exp_a, exp_b) in lines
    # non-uniform scale (2, 0.5) at (300, 0)
    assert ((310.0, 0.0), (310.0, 5.0)) in lines
    # MINSERT: 2 rows x 3 columns of INNER
    starts = {a for a, b in lines if a[1] in (300.0, 320.0)}
    assert starts == {(0.0, 300.0), (30.0, 300.0), (60.0, 300.0), (0.0, 320.0), (30.0, 320.0), (60.0, 320.0)}
    # BYBLOCK color through two levels: blue (ACI 5) in the mirrored insert, layer red elsewhere
    colors = {a: pen.color for a, b, pen in segs}
    assert colors[(95.0, 100.0)] == "#0000ff"
    assert colors[exp_a] == "#ff0000"
    # entities on layer 0 take the INSERT's layer; P-FIXT entity keeps its own
    assert {p.layer for p in g.pens} == {"P-SANR-PIPE", "P-FIXT"}


def test_nested_text_and_attribs():
    _, g = _model_geom(_nested_doc())
    texts = [(t[0], t[1]) for t in g.texts]
    assert sum(1 for s, _ in texts if s == "A") == 3 + 6
    assert any(s == "WC" for s, _ in texts)
    # mirrored block text: the box is mirrored but reported upright (angle 0) on the sheet
    doc = _nested_doc()
    (page,) = dxf_extract.extract_pages(doc)
    a_angles = sorted(round(t.angle) for t in page.texts if t.text == "A")
    assert a_angles.count(90) >= 2  # rotated 90 inside OUTER: reads bottom-to-top
    assert all(-180 < t.angle <= 180 for t in page.texts)


def test_mirrored_text_reads_upright():
    doc = ezdxf.new(units=1)
    blk = doc.blocks.new("T")
    blk.add_text("WC", height=3).set_placement((0, 0))
    for i in range(25):
        doc.modelspace().add_line((0, i), (100, i))
    doc.modelspace().add_blockref("T", (50, 50), dxfattribs={"xscale": -1})
    (page,) = dxf_extract.extract_pages(doc)
    (t,) = [t for t in page.texts if t.text == "WC"]
    assert t.angle == 0.0


def test_block_reference_cycle_is_cut():
    doc = ezdxf.new()
    a = doc.blocks.new("A")
    b = doc.blocks.new("B")
    a.add_line((0, 0), (1, 0))
    a.add_blockref("B", (0, 0))
    b.add_blockref("A", (1, 0))
    doc.modelspace().add_blockref("A", (0, 0))
    _, g = _model_geom(doc)
    assert 1 <= len(g.x1) <= 3


# ====================================================================== junk + layer states

def test_junk_is_ignored_gracefully(pages):
    _, (junk,) = pages["junk"]
    _, (clean,) = pages["layout"]
    assert any("XREF" in w for w in junk.warnings)
    assert any("images or PDF underlays" in w for w in junk.warnings)
    for layer in ("P-SANR-PIPE-OLD", "P-DOMW-CPIP-DEMO", "Z-NOPLOT"):  # off, frozen, not plotted
        assert layer not in junk.layers
    for layer in ("P-SANR-PIPE", "P-VENT-PIPE", "P-DOMW-CPIP", "P-DOMW-HPIP"):
        assert _seg_len(junk, layer) == pytest.approx(_seg_len(clean, layer))
    # the solid hatch is a fill-only path, the pattern hatch draws nothing
    assert "fill|#808080|A-WALL" in junk.styles  # solid hatch (dimension arrowheads are fills too)
    assert _seg_len(junk, "A-WALL") == pytest.approx(_seg_len(clean, "A-WALL"))  # no hatch pattern lines
    # the dimension's text and lines come through (from its geometry block)
    assert any(t.text.startswith("60'") or "720" in t.text for t in junk.texts)


def test_viewport_frozen_layers_and_polygon_clip():
    doc = ezdxf.new(units=1)
    doc.layers.add("A-WALL")
    doc.layers.add("P-SANR-PIPE")
    msp = doc.modelspace()
    for i in range(30):
        msp.add_line((0, i * 10), (480, i * 10), dxfattribs={"layer": "A-WALL"})
    msp.add_line((0, 150), (480, 150), dxfattribs={"layer": "P-SANR-PIPE"})
    msp.add_text("HIDDEN", height=5, dxfattribs={"layer": "A-WALL"}).set_placement((100, 100))
    ps = doc.layouts.get("Layout1")
    ps.page_setup(size=(36, 24), units="inch")
    vp = ps.add_viewport(center=(18, 12), size=(10, 6), view_center_point=(240, 150), view_height=6 * 48)
    vp.dxf.status = 2
    vp.frozen_layers = ["A-WALL"]
    (page,) = dxf_extract.extract_pages(doc)
    assert "A-WALL" not in page.layers and not any(t.text == "HIDDEN" for t in page.texts)
    san = [s for s in page.segments if "P-SANR-PIPE" in s.style]
    assert len(san) == 1
    # clipped to the 10" wide viewport: 10" = 720 pt, centred at x = 18"
    assert san[0].x1 == pytest.approx(13 * 72) and san[0].x2 == pytest.approx(23 * 72)
    # polygon clipping (non-rectangular clip boundary)
    a = np.array([[0.0, 0.0], [0.0, 5.0]])
    b = np.array([[10.0, 0.0], [10.0, 5.0]])
    tri = np.array([[0.0, -1.0], [8.0, -1.0], [0.0, 7.0]])
    na, nb, idx = dxf_extract._clip_segments(a, b, tri)
    lens = np.hypot(*(nb - na).T)
    assert sorted(idx.tolist()) == [0, 1]
    assert lens[idx.tolist().index(0)] == pytest.approx(7.0) and lens[idx.tolist().index(1)] == pytest.approx(2.0)


def test_with_cad_views_merges_titles_and_keeps_nts():
    cad = [View(0, (0, 0, 100, 100), scale=ScaleInfo(pts_per_ft=18.0, source="text", confidence=1.0)),
           View(1, (200, 0, 300, 100), scale=ScaleInfo(pts_per_ft=9.0, source="text", confidence=1.0)),
           View(2, (400, 0, 500, 100), scale=ScaleInfo(pts_per_ft=36.0, source="text", confidence=1.0))]
    detected = [
        View(0, (10, 10, 90, 95), "PLUMBING PLAN", "1", "plan", ScaleInfo(pts_per_ft=9.0, source="text")),
        View(1, (210, 10, 290, 90), "WATER RISER", "2", "riser", ScaleInfo(nts=True, source="text")),
        View(2, (600, 0, 700, 50), "DETAIL", "3", "detail", ScaleInfo(nts=True)),
    ]
    out = dxf_extract.with_cad_views(cad, detected)
    assert [v.id for v in out] == [0, 1, 2, 3]
    assert out[0].title == "PLUMBING PLAN" and out[0].bbox == (0, 0, 100, 100) and out[0].scale.pts_per_ft == 18.0
    assert out[1].kind == "riser" and out[1].scale.nts  # the drawing says NTS
    assert out[2].title is None and out[2].scale.pts_per_ft == 36.0  # viewport without a title
    assert out[3].title == "DETAIL"  # outside every viewport: kept as found


def test_damaged_and_empty_dxf(tmp_path):
    bad = tmp_path / "bad.dxf"
    bad.write_bytes(b"  0\nSECTION\n  2\nENTITIES\n  0\nLINE\n 10\nnot-a-number\n")
    with pytest.raises(ValueError):
        dxf_extract.extract_document(str(bad), str(tmp_path / "o1"))
    empty = tmp_path / "empty.dxf"
    ezdxf.new().saveas(empty)
    with pytest.raises(ValueError, match="no drawing content"):
        dxf_extract.extract_document(str(empty), str(tmp_path / "o2"))
    with pytest.raises(FileNotFoundError):
        dxf_extract.extract_document(str(tmp_path / "missing.dxf"), str(tmp_path / "o3"))


def test_binary_dxf(cad_dir, tmp_path):
    doc, _ = plumbing_dxf.build("layout")
    path = tmp_path / "binary.dxf"
    doc.saveas(path, fmt="bin")
    assert dxf_extract.sniff_format(path.read_bytes()[:1024], "binary.dxf") == "dxf"
    (page,) = dxf_extract.extract_document(str(path), str(tmp_path / "o"))
    assert page.cad_views[0].scale.pts_per_ft == 18.0


# ====================================================================== API end to end

@pytest.fixture(scope="module")
def client(tmp_path_factory):
    data = tmp_path_factory.mktemp("cad-data")
    env = {"DATA_DIR": str(data), "DATABASE_URL": f"sqlite:///{data}/app.db", "LLM_DISABLED": "1",
           "ANTHROPIC_API_KEY": "", "FRONTEND_DIST": str(data / "no-dist"), "AUTH_REQUIRED": "0"}
    with pytest.MonkeyPatch.context() as mp:
        for k, v in env.items():
            mp.setenv(k, v)
        with TestClient(create_app()) as c:
            yield c
        jobs.wait_all(30)
        jobs.shutdown(wait=True)


def _upload(client, path: Path, name: str | None = None, content: bytes | None = None, project: str | None = None):
    pid = project or client.post("/api/projects", json={"name": f"CAD {name or path.name}"}).json()["id"]
    body = content if content is not None else path.read_bytes()
    r = client.post(f"/api/projects/{pid}/documents",
                    files={"file": (name or path.name, io.BytesIO(body), "application/octet-stream")})
    return pid, r


_RUNS: dict[str, dict] = {}


def _run(client, cad_dir, variant: str) -> dict:
    if variant not in _RUNS:
        pid, r = _upload(client, cad_dir / f"cad_{variant}.dxf")
        assert r.status_code == 201, r.text
        body = r.json()
        job = wait_job(client, body["job"]["id"], 300)
        sheets = client.get(f"/api/projects/{pid}/sheets").json()
        details = {s["id"]: client.get(f"/api/sheets/{s['id']}").json() for s in sheets}
        takeoff = client.get(f"/api/projects/{pid}/takeoff").json()
        _RUNS[variant] = {"pid": pid, "upload": body, "job": job, "sheets": sheets, "details": details,
                          "takeoff": takeoff}
    return _RUNS[variant]


@pytest.mark.parametrize("variant", ["layout", "junk"])
def test_dxf_upload_end_to_end_meets_pdf_thresholds(client, cad_dir, variant):
    import json

    run = _run(client, cad_dir, variant)
    assert run["upload"]["document"]["source_format"] == "dxf"
    assert run["upload"]["document"]["page_count"] == 1  # known at upload for a small DXF
    assert run["job"]["status"] == "done", run["job"]
    assert run["job"]["message"].startswith("Analysis finished: 1 sheet, ")
    (sheet,) = run["sheets"]
    assert sheet["sheet_number"] == "P1.01" and sheet["title"] == "PLUMBING PLAN" and sheet["sheet_type"] == "plan"
    assert sheet["scale"]["pts_per_ft"] == 18.0 and sheet["scale"]["source"] == "text"
    assert not sheet["scale"].get("warning")
    truth = json.loads((cad_dir / f"cad_{variant}.truth.json").read_text())
    m = score_sheet(truth["pages"][0], sheet, run["details"][sheet["id"]])
    assert m["scale_ok"], m["scale"]
    assert abs(m["lf_err"]) <= 0.03, m
    assert m["recall"] >= 0.97 and m["sys_acc"] >= 0.95 and m["size_acc"] >= 0.90, m
    for kind, n in truth["fittings_by_type"].items():
        assert abs(m["det_fittings"].get(kind, 0) - n) <= 0.1 * n, (kind, m["det_fittings"])
    assert m["fixture_precision"] >= 0.95 and m["fixture_recall"] >= 0.95, m
    # takeoff: LF per system (new pipe) within 3 %, fixtures exact
    t = run["takeoff"]
    for system, lf in truth["lf_by_system"].items():
        assert t["summary"]["by_system_ft"][system] == pytest.approx(lf, rel=0.03), system
    fixtures = Counter()
    for line in t["lines"]:
        if line["category"] == "fixture":
            fixtures[line["item_type"]] += int(round(line["quantity"]))
    assert dict(fixtures) == truth["fixtures_by_type"]


def test_dxf_model_only_end_to_end(client, cad_dir):
    import json

    run = _run(client, cad_dir, "model_only")
    assert run["job"]["status"] == "done", run["job"]
    (sheet,) = run["sheets"]
    assert sheet["scale"]["pts_per_ft"] == 36.0
    assert any("no plot layouts" in w for w in sheet["warnings"])
    truth = json.loads((cad_dir / "cad_model_only.truth.json").read_text())
    t = run["takeoff"]
    assert t["summary"]["total_pipe_ft"] == pytest.approx(truth["total_lf"], rel=0.03)
    for system, lf in truth["lf_by_system"].items():
        assert t["summary"]["by_system_ft"][system] == pytest.approx(lf, rel=0.03), system
    detail = run["details"][sheet["id"]]
    assert dict(Counter(f["type"] for f in detail["fittings"])) == truth["fittings_by_type"]
    assert dict(Counter(f["type"] for f in detail["fixtures"])) == truth["fixtures_by_type"]


def test_dxf_documents_serve_images_pdf_and_exports(client, cad_dir):
    run = _run(client, cad_dir, "layout")
    did, pid = run["upload"]["document"]["id"], run["pid"]
    (sheet,) = run["sheets"]
    img = client.get(f"/api/sheets/{sheet['id']}/image")
    assert img.status_code == 200 and img.content.startswith(b"\x89PNG")
    assert client.get(f"/api/sheets/{sheet['id']}/thumb").status_code == 200
    f = client.get(f"/api/documents/{did}/file")
    assert f.status_code == 200 and f.content.startswith(b"%PDF-")
    assert "cad_layout.pdf" in f.headers["content-disposition"]
    docs = client.get(f"/api/projects/{pid}/documents").json()
    assert docs[0]["source_format"] == "dxf" and docs[0]["page_count"] == 1
    pdf = client.get(f"/api/projects/{pid}/export.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF-")
    assert client.get(f"/api/projects/{pid}/export.xlsx").status_code == 200


def test_dxf_sheet_reanalysis_keeps_exact_scale(client, cad_dir):
    run = _run(client, cad_dir, "layout")
    (sheet,) = run["sheets"]
    r = client.post(f"/api/sheets/{sheet['id']}/reanalyze", json={})
    assert r.status_code == 202, r.text
    assert wait_job(client, r.json()["id"], 120)["status"] == "done"
    again = client.get(f"/api/sheets/{sheet['id']}").json()
    assert again["sheet"]["scale"]["pts_per_ft"] == 18.0
    assert len(again["pipes"]) == len(run["details"][sheet["id"]]["pipes"])


def test_dxf_duplicate_upload_is_refused(client, cad_dir):
    run = _run(client, cad_dir, "layout")
    _, r = _upload(client, cad_dir / "cad_layout.dxf", project=run["pid"])
    assert r.status_code == 409


def test_upload_refusals(client, cad_dir, monkeypatch):
    monkeypatch.setattr(dxf_extract, "dwg_converter", lambda: None)
    _, r = _upload(client, Path("x.dwg"), "plan.dwg", b"AC1032" + b"\x00" * 2000)
    assert r.status_code == 415
    assert r.json()["detail"] == dxf_extract.NO_DWG_CONVERTER
    _, r = _upload(client, Path("m.ifc"), "model.ifc", b"ISO-10303-21;\nHEADER;\n" + b" " * 2000)
    assert r.status_code == 415 and r.json()["detail"] == cad_intake.IFC_UNSUPPORTED
    _, r = _upload(client, Path("n.txt"), "notes.txt", b"hello" * 500)
    assert r.status_code == 415 and r.json()["detail"] == cad_intake.NOT_A_DRAWING
    _, r = _upload(client, Path("bad.dxf"), "bad.dxf",
                   b"  0\nSECTION\n  2\nENTITIES\n  0\nLINE\n 10\nnot-a-number\n")
    assert r.status_code == 422 and ("could not be read" in r.json()["detail"]
                                     or "no drawing content" in r.json()["detail"])
    doc = ezdxf.new()
    stream = io.StringIO()
    doc.write(stream)
    _, r = _upload(client, Path("empty.dxf"), "empty.dxf", stream.getvalue().encode())
    assert r.status_code == 422 and "no drawing content" in r.json()["detail"]


def test_dxf_sheet_limit(client, cad_dir, monkeypatch):
    # the DXF is read in a child process at upload (app.sandbox): count there
    monkeypatch.setattr(sandbox, "CHILD_HOOKS", [(F.set_attr, ("app.pipeline.dxf_extract", "count_sheets", F.many_sheets))])
    _, r = _upload(client, cad_dir / "cad_layout.dxf", "big.dxf")
    assert r.status_code == 413 and "sheets" in r.json()["detail"]


def test_dwg_upload_through_converter(client, cad_dir, tmp_path, monkeypatch):
    """A DWG is converted by the installed converter (here a stand-in for LibreDWG's dwg2dxf)."""
    src = cad_dir / "cad_layout.dxf"
    exe = tmp_path / "dwg2dxf"
    exe.write_text(f'#!/bin/sh\n# dwg2dxf -y -o OUT IN\ncp "{src}" "$3"\n')
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("DWG_CONVERTER", str(exe))
    pid, r = _upload(client, Path("plan.dwg"), "plan.dwg", b"AC1032" + os.urandom(4096))
    assert r.status_code == 201, r.text
    doc = r.json()["document"]
    assert doc["source_format"] == "dwg" and doc["page_count"] == 0  # known after conversion
    job = wait_job(client, r.json()["job"]["id"], 300)
    assert job["status"] == "done", job
    (sheet,) = client.get(f"/api/projects/{pid}/sheets").json()
    assert sheet["sheet_number"] == "P1.01" and sheet["scale"]["pts_per_ft"] == 18.0
    docs = client.get(f"/api/projects/{pid}/documents").json()
    assert docs[0]["page_count"] == 1 and docs[0]["status"] == "ready"


def test_dwg_conversion_failure_is_a_readable_job_error(client, tmp_path, monkeypatch):
    exe = tmp_path / "dwg2dxf"
    exe.write_text("#!/bin/sh\nexit 1\n")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("DWG_CONVERTER", str(exe))
    pid, r = _upload(client, Path("plan.dwg"), "broken.dwg", b"AC1032" + os.urandom(2048))
    assert r.status_code == 201
    job = wait_job(client, r.json()["job"]["id"], 120)
    assert job["status"] == "error"
    assert job["error"].startswith("The DWG file could not be converted.")
    docs = client.get(f"/api/projects/{pid}/documents").json()
    assert docs[0]["status"] == "error"
