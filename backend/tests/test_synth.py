"""Tests for the synthetic drawing generator (tests/fixtures/synth) and its committed outputs.

The generator is the oracle for the whole pipeline, so these tests check that the
truth is (1) deterministic and identical to the committed files, (2) internally
consistent (lengths, aggregates, vocabularies, fitting rules), and (3) faithful to the
PDF actually drawn (rendered pixels, extracted text, layers, pens, page geometry).
"""
from __future__ import annotations

import json
import random
from collections import Counter
from pathlib import Path

import pikepdf
import pytest

from app.systems import FITTING_TYPES, FIXTURE_TYPES, SYSTEMS, TAG_TO_FIXTURE, size_label
from tests.fixtures.synth import VARIANTS, aggregate, dumps, render_variant
from tests.fixtures.synth.model import View
from tests.fixtures.synth.network import Network
from tests import pdf_testkit as kit
from tests.synth_helpers import (GENERATED, StrokeIndex, bbox_center, dark_hits, distance_to_polyline,
                                 polyline_length, render_gray, sample_along, text_spans)

SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "scan_set.pdf"
PIPE_LAYERS = {"SAN": "P-SANR-PIPE", "VENT": "P-VENT-PIPE", "CW": "P-DOMW-CPIP", "HW": "P-DOMW-HPIP",
               "HWR": "P-DOMW-RPIP", "GAS": "P-NGAS-PIPE", "CD": "P-COND-PIPE"}


# ============================================================================ fixtures

@pytest.fixture(scope="session")
def built() -> dict[str, tuple[bytes, dict]]:
    """Every variant rendered in memory once per session: name -> (pdf bytes, truth)."""
    return {name: render_variant(v) for name, v in VARIANTS.items()}


@pytest.fixture(scope="session")
def basic(built) -> dict:
    return built["set_basic"][1]


def _page(truth: dict, sheet: str) -> dict:
    return next(p for p in truth["pages"] if p["sheet_number"] == sheet)


def _open(built, name: str) -> kit.Document:
    return kit.Document(built[name][0])


# ============================================================================ determinism

def test_generation_is_deterministic(built):
    for name in ("set_basic", "plan_exploded"):
        pdf, truth = render_variant(VARIANTS[name])
        assert pdf == built[name][0], f"{name}: PDF bytes differ between runs"
        assert dumps(truth) == dumps(built[name][1]), f"{name}: truth differs between runs"


# PDFium draws the outlined and scanned variants (glyph outlines, page images): its floating point
# and JPEG output differ in the last bits between platforms (macOS / Linux, ARM / x86), so when
# their bytes differ those files are compared as rendered pages instead.
PDFIUM_MADE = {n for n, v in VARIANTS.items() if v.raster_dpi or v.opts.outlined}


def _rendered_pages(pdf: bytes, dpi: int = 36) -> list:
    doc = kit.Document(pdf)
    return [render_gray(page, dpi).astype("int16") for page in doc]


@pytest.mark.parametrize("name", list(VARIANTS))
def test_committed_files_regenerate_identically(built, name):
    pdf_path, truth_path = GENERATED / f"{name}.pdf", GENERATED / f"{name}.truth.json"
    assert pdf_path.exists() and truth_path.exists(), "run backend/scripts/generate_samples.py"
    pdf, truth = built[name]
    assert truth_path.read_text(encoding="utf-8") == dumps(truth), f"{truth_path.name} is stale: regenerate"
    committed = pdf_path.read_bytes()
    if committed == pdf:
        return
    assert name in PDFIUM_MADE, f"{pdf_path.name} is stale: regenerate"
    old, new = _rendered_pages(committed), _rendered_pages(pdf)
    assert [p.shape for p in old] == [p.shape for p in new], f"{pdf_path.name} is stale: regenerate"
    for i, (a, b) in enumerate(zip(old, new)):
        diff = abs(a - b)
        # last-bit differences only (measured macOS vs Linux ARM / x86: mean <= 0.09 grey levels,
        # <= 0.002 % of pixels off by more than 64); a drawing that changed moves lines and labels
        assert diff.mean() < 0.3 and (diff > 64).mean() < 0.0002, \
            f"{pdf_path.name} page {i + 1} is stale: regenerate (mean {diff.mean():.2f}, {(diff > 64).mean():.4%} px)"


def test_committed_size_budget():
    total = sum(p.stat().st_size for p in GENERATED.iterdir() if p.is_file())
    assert total < 15 * 1024 * 1024, total


def test_build_set_writes_every_variant(tmp_path):
    from tests.fixtures.synth import build_set

    paths = build_set(tmp_path, ["plan_rotated", "plan_halfsize"])
    assert set(paths) == {"plan_rotated", "plan_halfsize"}
    for name, pdf in paths.items():
        assert pdf.exists() and pdf.with_name(f"{name}.truth.json").exists()
        assert pdf.read_bytes() == (GENERATED / f"{name}.pdf").read_bytes()


def test_cli_lists_and_generates(tmp_path, capsys):
    import importlib.util

    spec = importlib.util.spec_from_file_location("generate_samples",
                                                  Path(__file__).resolve().parents[1] / "scripts" /
                                                  "generate_samples.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    assert mod.main(["--list"]) == 0
    assert "set_raster" in capsys.readouterr().out
    assert mod.main(["--out", str(tmp_path), "plan_samestyle"]) == 0
    assert (tmp_path / "plan_samestyle.pdf").read_bytes() == (GENERATED / "plan_samestyle.pdf").read_bytes()


# ============================================================================ truth consistency

def _counts(view: dict) -> bool:
    """Items in a plan view count, except on a reference-only (landlord) sheet."""
    return view["kind"] == "plan" and not view.get("reference_only", False)


@pytest.mark.parametrize("name", list(VARIANTS))
def test_truth_vocabularies_and_schema(built, name):
    truth = built[name][1]
    assert truth["schema_version"] == 1 and truth["page_count"] == len(truth["pages"])
    for pg in truth["pages"]:
        assert pg["sheet_number"] and pg["title"] and pg["discipline"] and pg["sheet_type"]
        for v in pg["views"]:
            assert v["kind"] in ("plan", "riser", "detail", "other")
            assert (v["pts_per_ft"] is None) == v["nts"]
            x0, y0, x1, y1 = v["bbox"]
            assert 0 <= x0 < x1 <= pg["page_width"] + 1e-6 and 0 <= y0 < y1 <= pg["page_height"] + 1e-6
        for p in pg["pipes"]:
            assert p["system"] in SYSTEMS and p["size_in"] > 0 and p["size_label"] == size_label(p["size_in"])
            assert len(p["points"]) >= 2
        for f in pg["fittings"]:
            assert f["type"] in FITTING_TYPES and f["system"] in SYSTEMS and f["size_in"] > 0
            if f["type"] in ("tee", "wye", "cross", "reducer"):
                assert f["size2_in"] is not None, f
            if f["type"] in ("cross", "reducer"):
                assert f["size2_in"] < f["size_in"] or (f["type"] == "cross" and f["size2_in"] == f["size_in"])
            assert f["counted"] == _counts(pg["views"][f["view_index"]])
        for fx in pg["fixtures"]:
            assert fx["type"] in FIXTURE_TYPES and TAG_TO_FIXTURE.get(fx["tag"]) == fx["type"], fx
            assert fx["counted"] == _counts(pg["views"][fx["view_index"]])
        for lab in pg["labels"]:
            assert lab["system"] in SYSTEMS and all(s in SYSTEMS for s in lab["systems"])


@pytest.mark.parametrize("name", list(VARIANTS))
def test_lengths_match_polylines_and_scale(built, name):
    truth = built[name][1]
    for pg in truth["pages"]:
        views = pg["views"]
        for p in pg["pipes"]:
            v = views[p["view_index"]]
            if v["pts_per_ft"] is None:
                assert p["length_ft"] is None and not p["counted"]
                continue
            expected = polyline_length(p["points"]) / v["pts_per_ft"]
            assert p["length_ft"] == pytest.approx(expected, abs=0.02), p["id"]
            assert p["counted"] == _counts(v)


@pytest.mark.parametrize("name", list(VARIANTS))
def test_aggregates_recompute(built, name):
    truth = built[name][1]
    for pg in truth["pages"]:
        assert pg["aggregates"] == aggregate(pg["pipes"], pg["fittings"], pg["fixtures"])
    all_p = [x for pg in truth["pages"] for x in pg["pipes"]]
    all_f = [x for pg in truth["pages"] for x in pg["fittings"]]
    all_x = [x for pg in truth["pages"] for x in pg["fixtures"]]
    assert truth["aggregates"] == aggregate(all_p, all_f, all_x)
    agg = truth["aggregates"]
    assert sum(agg["lf_by_system"].values()) == pytest.approx(agg["total_lf"], abs=0.01)
    assert sum(agg["lf_by_size"].values()) == pytest.approx(agg["total_lf"], abs=0.01)
    assert sum(agg["fittings_by_type"].values()) == agg["fitting_count"]


def test_scale_invariance_of_takeoff(built):
    """Rotation / pens / half-size printing change the drawing, never the takeoff."""
    ref = _page(built["set_basic"][1], "P1.0A")
    for name in ("plan_rotated", "plan_layers", "plan_exploded", "plan_samestyle", "plan_halfsize", "plan_shx"):
        pg = built[name][1]["pages"][0]
        for key in ("lf_by_system_size", "fittings_by_type_size", "fixtures_by_type", "lf_by_existing"):
            a, b = pg["aggregates"][key], ref["aggregates"][key]
            assert a.keys() == b.keys(), (name, key)
            for k in a:
                assert a[k] == pytest.approx(b[k], abs=0.01), (name, key, k)
    raster = built["set_raster"][1]["aggregates"]
    for k, v in built["set_basic"][1]["aggregates"]["lf_by_system_size"].items():
        assert raster["lf_by_system_size"][k] == pytest.approx(v, abs=0.02)


def test_basic_set_content(basic):
    """The set exercises what the task asks for (numbers are a floor, not exact)."""
    sheets = [p["sheet_number"] for p in basic["pages"]]
    assert sheets == ["G0.0", "MP1.0", "P1.0A", "P1.0B", "P1.1", "P2.0", "M1.0"]
    p10a = _page(basic, "P1.0A")
    types = Counter(f["type"] for f in p10a["fittings"])
    for t in ("elbow_90", "elbow_45", "tee", "wye", "cross", "reducer"):
        assert types[t] >= 1, t
    assert 30 <= len(p10a["labels"]) <= 80
    assert len(p10a["pipes"]) >= 40
    assert {p["system"] for p in p10a["pipes"]} >= {"SAN", "VENT", "CW", "HW", "HWR", "GAS", "CD"}
    texts = {lab["text"] for lab in p10a["labels"]}
    for t in ('4"S', '3"W', '2"W', '(E)4"S', '2"V', '1"CW', '3/4"CW', '3/4"HW', '1/2"HW', '1/2"HWR', '(E)1"G',
              '3/4"CD', '1/2"T', '(E)1 1/4"CW'):
        assert t in texts, t
    assert any(lab["extra"] == "(84.5 CFH)" for lab in p10a["labels"])
    assert any(c["broken"] for c in p10a["crossings"]) and any(not c["broken"] for c in p10a["crossings"])
    assert any(p["riser_end"] or p["riser_start"] for p in p10a["pipes"])
    assert any(p["existing"] for p in p10a["pipes"])
    assert {lab["mode"] for lab in p10a["labels"]} >= {"break", "above", "below", "leader"}
    # scale and NTS views
    assert p10a["views"][0]["pts_per_ft"] == 18.0 and p10a["views"][0]["scale_text"] == "1/4\" = 1'-0\""
    p11 = _page(basic, "P1.1")
    kinds = Counter(v["kind"] for v in p11["views"])
    assert kinds == {"plan": 1, "riser": 2}
    assert p11["views"][0]["pts_per_ft"] == 36.0
    riser_fx = [f for f in p11["fixtures"] if p11["views"][f["view_index"]]["kind"] == "riser"]
    assert riser_fx and not any(f["counted"] for f in riser_fx)
    assert any(lab["systems"] == ["CW", "HW"] for lab in p11["labels"])
    # mechanical plan: ducts are not pipe, gas/CD are
    m10 = _page(basic, "M1.0")
    assert {p["system"] for p in m10["pipes"]} == {"GAS", "CD"}
    # legend / schedule oracles
    legend = _page(basic, "MP1.0")["extra"]["legend"]
    assert {lt["system"] for lt in legend["line_types"]} >= {"SAN", "VENT", "CW", "HW", "HWR", "GAS", "CD", "STORM"}
    assert legend["abbreviations"]["HWR"] == "HOT WATER RETURN"
    sched = _page(basic, "P2.0")["extra"]["schedule"]
    assert {r["tag"] for r in sched} >= {"WC", "LV", "UR", "FD", "JS", "EWC", "SINK", "WH"}


def test_set_never_double_counts(basic):
    """P1.0B piping stays outside the enlarged area detailed on P1.1."""
    from tests.fixtures.synth.building_b import ENLARGED_ORIGIN, ENLARGED_SIZE

    p10b = _page(basic, "P1.0B")
    v = p10b["views"][0]
    ox, oy = 150.0, 215.0  # sheet_p10b.ORIGIN
    k = v["pts_per_ft"]
    x0, y0 = ox + ENLARGED_ORIGIN[0] * k, oy + ENLARGED_ORIGIN[1] * k
    x1, y1 = x0 + ENLARGED_SIZE[0] * k, y0 + ENLARGED_SIZE[1] * k
    for p in p10b["pipes"]:
        for pt in sample_along(p["points"], 4.0, margin=1.0):
            assert not (x0 + 1 < pt[0] < x1 - 1 and y0 + 1 < pt[1] < y1 - 1), p["id"]


def test_labels_sit_on_their_pipes(basic):
    """Inline labels are centred on their own pipe; side labels hug it; leaders stay close."""
    for pg in basic["pages"]:
        pipes = {p["id"]: p for p in pg["pipes"]}
        for lab in pg["labels"]:
            if lab["pipe_id"] is None:
                continue
            d = distance_to_polyline(bbox_center(lab["bbox"]), pipes[lab["pipe_id"]]["points"])
            half_w = (lab["bbox"][2] - lab["bbox"][0]) / 2.0
            limit = {"break": 2.2, "above": 7.5, "below": 7.5, "leader": 34.0 + half_w}[lab["mode"]]
            assert d <= limit, (pg["sheet_number"], lab["text"], lab["mode"], d)
            if lab["mode"] == "break":  # no other pipe runs through an inline label
                for other in pg["pipes"]:
                    if other["id"] != lab["pipe_id"] and other["view_index"] == lab["view_index"]:
                        assert distance_to_polyline(bbox_center(lab["bbox"]), other["points"]) > 3.0, lab["text"]


# ============================================================================ fitting rules (unit)

def _net() -> Network:
    return Network(View(0, "t", "plan", (0.0, 0.0), pts_per_ft=1.0), random.Random(0))


def _types(net: Network) -> Counter:
    return Counter(f.type for f in net.fittings())


def test_fitting_rules_elbows_tee_wye_cross_reducer():
    net = _net()
    net.add("SAN", 4, [(0, 0), (10, 0), (10, 10), (15, 15)])  # 90 then 45
    net.add("SAN", 2, [(5, -6), (5, 0)])  # tee into interior
    net.add("SAN", 2, [(0, 8), (0, 0)])  # meets the main's START at 90 deg: 2 arms -> (reducing) elbow
    net.add("SAN", 3, [(10, 3), (13, 3)])  # tee from the east into the vertical
    net.add("SAN", 3, [(7, 3), (10, 3)])  # with the west one: cross at (10, 3)
    net.add("SAN", 2, [(12, 7), (10, 5)])  # 45-degree branch -> wye
    net.add("SAN", 4, [(15, 15), (20, 20)])  # collinear continuation with same size -> nothing
    net.add("SAN", 3, [(20, 20), (25, 25)])  # size change at a straight joint -> reducer
    t = _types(net)
    assert t == Counter({"elbow_90": 2, "elbow_45": 1, "tee": 1, "cross": 1, "wye": 1, "reducer": 1})
    red = next(f for f in net.fittings() if f.type == "reducer")
    assert (red.size_in, red.size2_in) == (4, 3)
    cross = next(f for f in net.fittings() if f.type == "cross")
    assert (cross.size_in, cross.size2_in) == (4, 3)


def test_fitting_rules_dead_ends_risers_crossings():
    net = _net()
    net.add("CW", 1, [(0, 0), (10, 0)], riser_start=True)  # riser at start -> elbow_90; open end -> nothing
    net.add("HW", 1, [(5, -5), (5, 5)])  # crosses CW without a node -> no fitting
    fits = net.fittings()
    assert [(f.type, f.pos) for f in fits] == [("elbow_90", (0.0, 0.0))]
    assert len(net.crossings()) == 1


def test_fitting_rules_cross_system_branch_and_existing():
    net = _net()
    net.add("HW", 0.75, [(0, 0), (10, 0)], existing=True)
    net.add("HWR", 0.5, [(4, 0), (4, 5)])  # return branch off the hot water main
    (tee,) = net.fittings()
    assert (tee.type, tee.system, tee.size_in, tee.size2_in, tee.existing) == ("tee", "HW", 0.75, 0.5, False)


@pytest.mark.parametrize("runs", [
    [("SAN", [(0, 0), (10, 0)]), ("CW", [(10, 0), (20, 0)])],  # two systems end to end
    [("SAN", [(0, 0), (10, 0), (10, 10)]), ("SAN", [(10, 0), (20, 0)])],  # branch at an elbow vertex
    [("SAN", [(0, 0), (5, 0), (10, 0)])],  # collinear interior vertex
])
def test_fitting_rules_reject_ambiguous_topology(runs):
    net = _net()
    for system, pts in runs:
        net.add(system, 2, pts)
    with pytest.raises(ValueError):
        net.fittings()


def test_iso_fittings_are_3d():
    view = View(0, "riser", "riser", (500.0, 500.0), iso_unit=10.0)
    net = Network(view, random.Random(0))
    net.add("SAN", 3, [(0, -3, 1.5), (0, -3, 0), (0, 0, 0)])  # rise + arm
    net.add("SAN", 4, [(-5, 0, 0), (5, 0, 0)])
    t = _types(net)
    assert t == Counter({"elbow_90": 1, "tee": 1})


# ============================================================================ faithful to the PDF

def _pipe_pixel_coverage(page: kit.Page, pipes: list[dict], dpi: int = 100,
                         page_truth: dict | None = None) -> float:
    """Fraction of points sampled along truth pipes that land on dark pixels. With
    ``page_truth``, points inside inline-label gaps and crossing breaks are skipped
    (those are intentionally not drawn), so a faithful drawing scores ~1.0."""
    holes: list[tuple[float, float, float, float]] = []
    if page_truth is not None:
        holes += [(b[0] - 4, b[1] - 4, b[2] + 4, b[3] + 4) for b in (lab["bbox"] for lab in page_truth["labels"])]
        holes += [(c["x"] - 6, c["y"] - 6, c["x"] + 6, c["y"] + 6) for c in page_truth["crossings"]]

    def keep(pt: tuple[float, float]) -> bool:
        return not any(h[0] <= pt[0] <= h[2] and h[1] <= pt[1] <= h[3] for h in holes)

    img = render_gray(page, dpi)
    hits = total = 0
    for p in pipes:
        pts = [pt for pt in sample_along(p["points"], 6.0, margin=4.0) if keep(pt)]
        h, t = dark_hits(img, dpi, pts)
        hits, total = hits + h, total + t
    return hits / max(total, 1)


def test_rotated_variant_truth_is_in_display_space(built):
    doc = _open(built, "plan_rotated")
    page = doc[0]
    pg = built["plan_rotated"][1]["pages"][0]
    assert page.rotation == 90 and pg["rotation"] == 90
    assert (page.rect.width, page.rect.height) == (pg["page_width"], pg["page_height"]) == (2592.0, 1728.0)
    assert page.unrotated_size[0] == 1728.0  # really a portrait page turned by /Rotate
    pipes = [p for p in pg["pipes"] if polyline_length(p["points"]) > 30]
    covered = _pipe_pixel_coverage(page, pipes)
    assert covered > 0.85, covered
    # control: the same points interpreted in unrotated space land mostly on blank paper
    swapped = [{"points": [(y, page.rect.width - x) for x, y in p["points"]]} for p in pipes]
    assert _pipe_pixel_coverage(page, swapped) < 0.5


@pytest.mark.parametrize("name", ["set_basic", "plan_halfsize", "plan_exploded", "plan_samestyle", "set_raster"])
def test_pipes_are_drawn_where_truth_says(built, name):
    doc = _open(built, name)
    for pg in built[name][1]["pages"]:
        pipes = [p for p in pg["pipes"] if polyline_length(p["points"]) > 20]
        if pipes:
            dpi = 200 if pg["page_width"] < 1300 else 120  # thin half-size pens need more pixels
            cov = _pipe_pixel_coverage(doc[pg["index"]], pipes, dpi=dpi, page_truth=pg)
            assert cov > 0.97, (name, pg["sheet_number"], cov)


@pytest.mark.parametrize("name", ["set_basic", "plan_rotated", "plan_halfsize", "plan_shx", "plan_layers"])
def test_labels_are_real_text_at_truth_bbox(built, name):
    doc = _open(built, name)
    for pg in built[name][1]["pages"]:
        spans = text_spans(doc[pg["index"]])
        for lab in pg["labels"]:
            lb = kit.Rect(lab["bbox"])
            ok = [s for s, r in spans if s.strip() == lab["text"] and (r & lb).get_area() > 0.6 * lb.get_area()]
            assert ok, (pg["sheet_number"], lab["text"], lab["bbox"])
            if lab["extra"]:
                eb = kit.Rect(lab["extra_bbox"])
                assert any(s.strip() == lab["extra"] and (r & eb).get_area() > 0.6 * eb.get_area() for s, r in spans)


def test_sheet_numbers_and_titles_in_title_block(built):
    """The title block reads exactly the truth's sheet number and title (bottom right)."""
    doc = _open(built, "set_basic")
    for pg in built["set_basic"][1]["pages"]:
        page = doc[pg["index"]]
        W, H = page.rect.width, page.rect.height
        spans = text_spans(page)
        number_zone = kit.Rect(W - 230, H - 96, W, H)
        title_zone = kit.Rect(W - 230, H - 174, W, H - 96)
        assert [s for s, r in spans if r.intersects(number_zone) and len(s) < 8][-1] == pg["sheet_number"]
        title_lines = [s for s, r in sorted(spans, key=lambda t: t[1].y0) if r.intersects(title_zone)]
        assert " ".join(t for t in title_lines if t != "SHEET TITLE:") == pg["title"]


def test_halfsize_scale_text_lies(built):
    pg = built["plan_halfsize"][1]["pages"][0]
    assert (pg["page_width"], pg["page_height"]) == (1224.0, 792.0)
    v = pg["views"][0]
    assert v["scale_text"] == "1/4\" = 1'-0\"" and v["pts_per_ft"] == 9.0  # printed text says 18


def test_layers_variant_puts_pipes_on_aia_layers(built):
    doc = _open(built, "plan_layers")
    page = doc[0]
    names = {o["name"] for o in doc.get_ocgs().values()}
    assert names >= set(PIPE_LAYERS.values()) | {"P-ANNO-TEXT", "A-WALL", "A-DOOR", "A-GRID", "A-ANNO-DIMS"}
    idx = StrokeIndex(page)
    checked = 0
    for p in built["plan_layers"][1]["pages"][0]["pipes"]:
        for pt in sample_along(p["points"], 9.0, margin=6.0):
            layers = {idx.attrs[i]["layer"] for i in idx.near(pt, 0.3)}
            if PIPE_LAYERS[p["system"]] in layers:
                checked += 1
                break
        else:
            pytest.fail(f"no {PIPE_LAYERS[p['system']]} linework found along {p['id']}")
    assert checked == len(built["plan_layers"][1]["pages"][0]["pipes"])


def test_samestyle_variant_uses_one_pen(built):
    page = _open(built, "plan_samestyle")[0]
    idx = StrokeIndex(page)
    pens = Counter()
    for p in built["plan_samestyle"][1]["pages"][0]["pipes"]:
        for pt in sample_along(p["points"], 9.0, margin=8.0):
            for i in idx.near(pt, 0.2):
                a = idx.attrs[i]
                pens[(a["width"], a["color"], p["system"] == "VENT", a["dashes"] != "")] += 1
    pipe_pens = {(w, c) for (w, c, vent, dashed), n in pens.items() if n > 20 and vent == dashed}
    assert pipe_pens == {(0.7, (0.0, 0.0, 0.0))}, pens.most_common(8)


def test_exploded_variant_has_no_dash_attributes_on_pipes(built):
    basic_page = _open(built, "set_basic")[2]
    page = _open(built, "plan_exploded")[0]
    idx = StrokeIndex(page)
    pg = built["plan_exploded"][1]["pages"][0]
    dashed_on_pipes = 0
    for p in pg["pipes"]:
        for pt in sample_along(p["points"], 9.0, margin=6.0):
            dashed_on_pipes += sum(1 for i in idx.near(pt, 0.3) if idx.attrs[i]["dashes"] != ""
                                   and idx.attrs[i]["width"] >= 0.55)
    assert dashed_on_pipes == 0
    assert len(idx) > 1.3 * len(StrokeIndex(basic_page))
    # joints are sloppy: pipe pieces end 0.3-1.5 pt short of / past each other
    assert _near_miss_joints(built, "plan_exploded", page) >= 40
    assert _near_miss_joints(built, "set_basic", basic_page) <= 2


def _near_miss_joints(built, name: str, page: kit.Page) -> int:
    """Endpoints of (non-vent) pipe line items whose nearest other endpoint is 0.05-3 pt away."""
    import numpy as np

    idx = StrokeIndex(page)
    truth = next(p for p in built[name][1]["pages"] if p["sheet_number"] == "P1.0A")
    items: set[int] = set()
    for p in truth["pipes"]:
        if p["system"] != "VENT":
            for pt in sample_along(p["points"], 3.0, margin=0.0):
                items.update(i for i in idx.near(pt, 0.2) if idx.attrs[i]["width"] >= 0.55)
    sel = sorted(items)
    ends = np.vstack([idx.a[sel], idx.b[sel]])
    d = np.hypot(ends[:, None, 0] - ends[None, :, 0], ends[:, None, 1] - ends[None, :, 1])
    np.fill_diagonal(d, np.inf)
    nearest = d.min(axis=1)
    return int(((nearest > 0.05) & (nearest <= 3.0)).sum())


def test_shx_variant_text_layer_is_only_pipe_labels(built):
    page = _open(built, "plan_shx")[0]
    text = page.get_text()
    assert "PLUMBING GENERAL NOTES" not in text and "P1.0A" not in text and "MENS" not in text
    labels = {lab["text"] for lab in built["plan_shx"][1]["pages"][0]["labels"]}
    words = {s.strip() for s, _ in text_spans(page)}
    assert labels <= words
    basic_page = _open(built, "set_basic")[2]
    assert len(StrokeIndex(page)) > 2 * len(StrokeIndex(basic_page))  # glyph strokes


def test_raster_variant_is_image_only(built):
    doc = _open(built, "set_raster")
    assert len(doc) == 7
    for page in doc:
        assert (page.rect.width, page.rect.height) == (1224.0, 792.0)
        assert page.get_text().strip() == "" and not page.get_drawings()
        (img,) = page.pike.images.values()
        image = pikepdf.PdfImage(img)
        assert (image.width, image.height) == (2890, 1870)
        assert image.filters == ["/DCTDecode"]
        assert image.colorspace == "/DeviceGray"  # grayscale, like a scan


def test_raster_variant_matches_client_set_format(built):
    """Our flattened pages have the same page/image geometry as the client's raster set."""
    if not SAMPLE.exists():
        pytest.skip("client sample not present")
    client = kit.Document(SAMPLE)
    ours = _open(built, "set_raster")
    cp, op = client[0], ours[0]
    assert (cp.rect.width, cp.rect.height) == (op.rect.width, op.rect.height)
    (cimg,), (oimg,) = cp.pike.images.values(), op.pike.images.values()
    assert (cimg.Width, cimg.Height) == (oimg.Width, oimg.Height)


def test_truth_json_is_byte_stable_text():
    for name in VARIANTS:
        raw = (GENERATED / f"{name}.truth.json").read_text(encoding="utf-8")
        assert raw.endswith("\n") and dumps(json.loads(raw)) == raw
        assert "NaN" not in raw and "-0.0," not in raw
