"""Pipe materials from labels, specification prose, levels and the resolution order."""
from __future__ import annotations

import pytest

from app.pipeline import materials as mat
from app.pipeline.types import DetectedPipe, PageData, TextSpan


@pytest.mark.parametrize("text, code", [
    ('4"S PVC', "PVC"),
    ('4" PVC SCH 40', "PVC_SCH40"),
    ('2" PVC SCH80', "PVC_SCH80"),
    ('2" CPVC', "CPVC"),
    ('3/4" CU', "CU"),
    ('1 1/4"CW CU', "CU"),
    ('2" CW TYPE L', "CU_L"),
    ('1" HW CU K', "CU_K"),
    ('1/2"HW TYPE M', "CU_M"),
    ('4" CI', "CI"),
    ('2"V CI', "CI"),
    ('4" SAN NH', "CI_NOHUB"),
    ('4" NHCI', "CI_NOHUB"),
    ('4" SAN NO-HUB', "CI_NOHUB"),
    ('2"G BLK STL', "STEEL_SCH40"),
    ('1"G BLACK STEEL SCH 80', "STEEL_SCH80"),
    ('1" GALV', "GALV"),
    ('3/4" PEX', "PEX"),
    ('3" ABS', "ABS"),
    ('6" DIP', "DI"),
    ('4"S', None),
    ('2"V', None),
    ('1/2"L', None),  # a single letter is a material only after TYPE / with copper
])
def test_label_materials(text, code):
    assert mat.parse_label_material(text) == code


@pytest.mark.parametrize("text, code", [
    ("SERVICE WEIGHT CAST IRON SOIL PIPE AND FITTINGS, NO-HUB, ASTM A888 / CISPI 301", "CI_NOHUB"),
    ("CAST IRON HUB AND SPIGOT SOIL PIPE, ASTM A74", "CI_HUB"),
    ("COPPER TUBE, ASTM B88, TYPE L, HARD DRAWN, WROUGHT COPPER FITTINGS", "CU_L"),
    ("Type K copper tube, annealed", "CU_K"),
    ("PVC SCHEDULE 40 DWV, ASTM D2665, SOLVENT CEMENT JOINTS", "PVC_SCH40"),
    ("BLACK STEEL PIPE, ASTM A53, SCHEDULE 40, WITH THREADED MALLEABLE IRON FITTINGS", "STEEL_SCH40"),
    ("COPPER TUBE TYPE L WITH CAST IRON VALVES", "CU_L"),  # first family named wins
    ("COPPER DWV TUBE, ASTM B306, WITH NO-HUB ADAPTERS", "CU_DWV"),
    ("BRONZE BODY, FULL PORT, CHROME PLATED BALL", None),
    ("CROSS-LINKED POLYETHYLENE (PEX-A) TUBING", "PEX"),
])
def test_spec_material_phrases(text, code):
    assert mat.parse_material_phrase(text) == code


def test_names_and_codes_round_trip():
    for code in mat.MATERIALS:
        assert mat.material_code(mat.material_name(code)) == code
    assert mat.material_name("PVC_SCH40", "SAN") == "PVC DWV Sch 40"  # the catalog's name on drainage
    assert mat.material_code("PVC DWV Sch 40") == "PVC_SCH40"
    assert mat.material_code("Copper Type L (ASTM B88)") == "CU_L"
    assert mat.stick_length_ft("CI_NOHUB") == 10.0 and mat.stick_length_ft("STEEL_SCH40") == 21.0
    assert mat.material_code(None) is None and mat.material_code("Unobtainium") is None


@pytest.mark.parametrize("title, rank", [
    ("PLUMBING PLAN - LEVEL 1", 1), ("ENLARGED RESTROOM PLAN - LEVEL 2", 2), ("FIRST FLOOR PLUMBING PLAN", 1),
    ("2ND FLOOR PLAN", 2), ("BASEMENT PLUMBING PLAN", 0), ("ROOF PLAN", 99), ("PLUMBING PLAN", None),
    ("GROUND FLOOR", 1), ("LEVEL TWO PLAN", 2),
])
def test_levels(title, rank):
    lv = mat.level_of(title)
    assert (lv[0] if lv else None) == rank


def test_location_rules():
    assert mat.pipe_location("SAN", ["PLUMBING PLAN - LEVEL 1"])[0] == "below_grade"
    assert mat.pipe_location("STORM", [None, "PLUMBING PLAN - LEVEL 1"])[0] == "below_grade"
    assert mat.pipe_location("VENT", ["PLUMBING PLAN - LEVEL 1"])[0] == "above_grade"
    assert mat.pipe_location("CW", ["PLUMBING PLAN - LEVEL 1"])[0] == "above_grade"
    assert mat.pipe_location("SAN", ["PLUMBING PLAN - LEVEL 2"])[0] == "above_grade"
    # with a basement, level 1 drainage hangs above it
    assert mat.pipe_location("SAN", ["PLUMBING PLAN - LEVEL 1"], lowest_rank=0)[0] == "above_grade"
    assert mat.pipe_location("SAN", ["BASEMENT PLAN"], lowest_rank=0)[0] == "below_grade"
    assert mat.pipe_location("CW", ["UNDERGROUND PLUMBING PLAN"])[0] == "below_grade"
    assert mat.pipe_location("SAN", ["PLUMBING PLAN"])[0] is None


SPEC = [
    {"key": "a", "system": "SAN", "location": "below_grade", "min_size_in": 0, "max_size_in": 99,
     "material_code": "PVC_SCH40", "material": "PVC DWV Sch 40", "section": "22 13 16", "paragraph": "2.2", "sheet": "P3.0"},
    {"key": "b", "system": "SAN", "location": "above_grade", "min_size_in": 0, "max_size_in": 99,
     "material_code": "CI_NOHUB", "material": "Cast Iron No-Hub (CISPI 301)", "section": "22 13 16",
     "paragraph": "2.1", "sheet": "P3.0"},
    {"key": "c", "system": "CW", "location": None, "min_size_in": 0, "max_size_in": 2,
     "material_code": "CU_L", "material": "Copper Type L (ASTM B88)", "section": "22 11 16", "paragraph": "2.1",
     "sheet": "P3.0"},
    {"key": "d", "system": "CW", "location": None, "min_size_in": 2, "max_size_in": 99,
     "material_code": "STEEL_SCH40", "material": "Black Steel Sch 40 (ASTM A53)", "section": "22 11 16",
     "paragraph": "2.2", "sheet": "P3.0"},
]


def test_resolution_order():
    # spec by location
    r = mat.resolve_material("SAN", 4, "below_grade", None, None, SPEC)
    assert r.code == "PVC_SCH40" and r.source == "Spec 22 13 16 2.2 (P3.0)" and r.rule_key == "a"
    assert mat.resolve_material("SAN", 4, "above_grade", None, None, SPEC).code == "CI_NOHUB"
    # unknown location: above grade, and the basis says so
    r = mat.resolve_material("SAN", 4, None, None, None, SPEC)
    assert r.code == "CI_NOHUB" and "assumed above grade" in r.source
    # size ranges
    assert mat.resolve_material("CW", 1.0, None, None, None, SPEC).code == "CU_L"
    assert mat.resolve_material("CW", 3.0, None, None, None, SPEC).code == "STEEL_SCH40"
    # a label naming a material wins over the spec
    r = mat.resolve_material("SAN", 4, "above_grade", "PVC", '4"S PVC', SPEC)
    assert r.code == "PVC" and r.source == 'Label "4"S PVC"'
    # a family-only label takes the spec's member of that family
    r = mat.resolve_material("SAN", 4, "above_grade", "CI", '4" CI', SPEC)
    assert r.code == "CI_NOHUB" and r.source.startswith('Label "4" CI" + Spec 22 13 16')
    # ... or the default catalog's
    r = mat.resolve_material("HW", 0.75, None, "CU", '3/4" CU', [], "Copper Type L (ASTM B88)")
    assert r.code == "CU_L" and r.source.endswith("+ default catalog")
    # nothing on the drawing: the catalog decides
    assert mat.resolve_material("GAS", 1, None, None, None, SPEC) is None


def _span(i, text, x, y, size=6.0):
    return TextSpan(i, text, (x, y, x + 0.6 * size * len(text), y + size), size, 0.0)


def test_annotate_pipes_reads_the_label_text():
    page = PageData(0, 1000, 800, 0, True, False, "", 150, "",
                    texts=[_span(1, '4"S', 100, 100), _span(2, "PVC", 112, 100), _span(3, '4"S', 400, 100),
                           _span(4, '2"V', 100, 300), _span(5, '2" CW TYPE L', 100, 500)])
    pipes = [DetectedPipe([(0, 106), (500, 106)], "SAN", 4, label_ids=[1, 2, 3]),
             DetectedPipe([(0, 306), (500, 306)], "VENT", 2, label_ids=[4]),
             DetectedPipe([(0, 506), (500, 506)], "CW", 2, label_ids=[5]),
             DetectedPipe([(0, 706), (500, 706)], "CW", 2)]
    assert mat.annotate_pipes(pipes, page) == 2
    assert pipes[0].meta == {"material_label": "PVC", "material_text": '4"S PVC'}
    assert pipes[1].meta == {} and pipes[3].meta == {}
    assert pipes[2].meta["material_label"] == "CU_L"


def test_catalog_knows_drawing_material_stick_lengths():
    from app.takeoff import catalog

    ci = catalog.known_material_rule("Cast Iron No-Hub (CISPI 301)", "SAN")
    assert ci is not None and ci.stick_length_ft == 10.0 and ci.unit_cost_per_ft == 0.0 and ci.system == "SAN"
    assert catalog.known_material_rule("Unobtainium", "SAN") is None
    # the catalog lookup itself is unchanged: only listed materials
    assert catalog.find_rule_by_material("Cast Iron No-Hub (CISPI 301)", catalog.default_materials(), "SAN") is None


# ============================================================ below-floor line types (Track I)

def _legend_page_with_loose_dashes():
    """A legend sheet: SOIL ABOVE FLOOR solid, SOIL BELOW FLOOR printed as loose dashes (every
    dash its own stroke, 9 pt dashes with 1.2 pt breaks), VENT PIPING solid, each broken by its
    letter."""
    from tests import pdf_testkit as kit
    from tests.legend_helpers import extract, put_centered, put_text, text_width

    doc = kit.Document()
    page = doc.new_page(width=1224.0, height=792.0)

    def sample(y, desc, abbr, dashed):
        x, length = 60.0, 70.0
        tw = text_width(abbr)
        g0, g1 = x + (length - tw) / 2.0 - 2.5, x + (length + tw) / 2.0 + 2.5
        for a, b in ((x, g0), (g1, x + length)):
            if not dashed:
                page.draw_line((a, y), (b, y), width=0.6)
                continue
            t = a
            while t < b - 0.5:
                page.draw_line((t, y), (min(b, t + 9.0), y), width=0.6)
                t += 10.2
        put_centered(page, x + length / 2.0, y, abbr)
        put_text(page, x + length + 8.0, y, desc)

    put_text(page, 60, 50, "PIPING", 8)
    sample(70, "SOIL PIPING - ABOVE FLOOR (S)", "S", False)
    sample(82, "SOIL PIPING - BELOW FLOOR (S)", "S", True)
    sample(94, "VENT PIPING (V)", "V", False)
    return extract(page, 0)


def test_legend_records_the_break_pattern_of_loose_dash_samples():
    from app.pipeline.legend import parse_legend_page

    lg = parse_legend_page(_legend_page_with_loose_dashes())
    by_label = {lt.label: lt for lt in lg.line_types}
    above, below = by_label["SOIL PIPING - ABOVE FLOOR (S)"], by_label["SOIL PIPING - BELOW FLOOR (S)"]
    assert above.dash_gaps == [] and below.dash_gaps and all(abs(g - 1.2) < 0.05 for g in below.dash_gaps)
    assert above.style == below.style  # same pen: only the breaks tell them apart
    pats = mat.below_floor_patterns(lg)
    assert [(p.system, p.label) for p in pats] == [("SAN", "SOIL PIPING - BELOW FLOOR (S)")]
    assert abs(pats[0].gap - 1.2) < 0.05


def _plan(pipes_spec):
    """PageData with loose-dash or solid runs (pen w0.60) and DetectedPipes on them."""
    from app.pipeline.types import Segment, Style

    style = "w0.60|#000000||"
    segs, pipes = [], []
    for system, pts, dashed in pipes_spec:
        for a, b in zip(pts, pts[1:]):
            length = ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5
            ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
            if dashed:
                t = 0.0
                while t < length - 0.5:
                    e = min(length, t + 7.4)
                    segs.append(Segment(len(segs), a[0] + ux * t, a[1] + uy * t, a[0] + ux * e, a[1] + uy * e, style, 0))
                    t += 8.6
            else:
                segs.append(Segment(len(segs), a[0], a[1], b[0], b[1], style, 0))
        pipes.append(DetectedPipe(points=list(pts), system=system, style=style))
    page = PageData(index=0, width=1000, height=800, rotation=0, has_vector=True, is_raster=False, image="",
                    image_dpi=0, thumb="", styles={style: Style(key=style, width=0.6, color="#000000", dashes="")},
                    segments=segs)
    return page, pipes


def _below_legend():
    from app.pipeline.types import Legend, LegendLineType

    pen = "w0.60|#000000||"
    return Legend(line_types=[
        LegendLineType("SAN", "WASTE PIPING - ABOVE FLOOR (W)", (0, 0, 70, 1), pen, "W", 0, [], [32.0, 32.0]),
        LegendLineType("SAN", "WASTE PIPING - BELOW FLOOR (W)", (0, 10, 70, 11), pen, "W", 0, [1.2, 1.2],
                       [9.4, 5.6, 9.4, 5.6]),
        LegendLineType("VENT", "VENT PIPING (V)", (0, 20, 70, 21), pen, "V", 0, [], [32.0, 32.0]),
    ])


def test_dashed_runs_in_the_below_floor_linetype_are_marked_below_floor():
    page, pipes = _plan([
        ("SAN", [(100, 100), (300, 100)], True),  # dashed: below floor
        ("SAN", [(100, 200), (300, 200)], False),  # solid: above floor
        ("SAN", [(300, 100), (300, 108)], False),  # a stub off the dashed main (too short to tell)
        ("SAN", [(100, 200), (100, 208)], False),  # a stub off the solid run stays above
        ("VENT", [(100, 300), (300, 300)], True),  # dashed vent: no below-floor vent type in the legend
    ])
    assert mat.mark_below_floor(pipes, page, _below_legend()) == 2
    assert [bool(p.meta.get("below_floor")) for p in pipes] == [True, False, True, False, False]
    assert pipes[0].meta["below_floor"] == "WASTE PIPING - BELOW FLOOR (W)"


def test_a_solid_run_broken_where_it_crosses_other_pipes_stays_above_floor():
    """Drafters break a pipe where it crosses another; breaks as wide as the below-floor
    pattern's do not make a solid run dashed: the pieces between them are far longer than a dash."""
    from app.pipeline.types import Segment, Style

    style = "w0.60|#000000||"
    segs, x = [], 100.0
    for cut in (150.0, 220.0, 300.0, 350.0):  # four crossings, 1.2 pt breaks like the legend's
        segs.append(Segment(len(segs), x, 100, cut, 100, style, 0))
        x = cut + 1.2
    segs.append(Segment(len(segs), x, 100, 400, 100, style, 0))
    page = PageData(index=0, width=1000, height=800, rotation=0, has_vector=True, is_raster=False, image="",
                    image_dpi=0, thumb="", styles={style: Style(key=style, width=0.6, color="#000000", dashes="")},
                    segments=segs)
    pipes = [DetectedPipe(points=[(100, 100), (400, 100)], system="SAN", style=style)]
    assert mat.mark_below_floor(pipes, page, _below_legend()) == 0
    assert not pipes[0].meta.get("below_floor")


def test_below_floor_needs_a_legend_that_tells_the_linetypes_apart():
    from app.pipeline.types import Legend, LegendLineType

    page, pipes = _plan([("SAN", [(100, 100), (300, 100)], True)])
    pen = "w0.60|#000000||"
    same = Legend(line_types=[  # the above-floor type has the same break: ambiguous
        LegendLineType("SAN", "WASTE PIPING - ABOVE FLOOR (W)", (0, 0, 70, 1), pen, "W", 0, [1.2], [9.0, 9.0]),
        LegendLineType("SAN", "WASTE PIPING - BELOW FLOOR (W)", (0, 10, 70, 11), pen, "W", 0, [1.2], [9.0, 9.0]),
    ])
    assert mat.mark_below_floor(pipes, page, same) == 0
    unmeasured = Legend(line_types=[  # an AI-read legend: no pattern measured
        LegendLineType("SAN", "WASTE PIPING - BELOW FLOOR (W)", (0, 10, 70, 11), pen, "W", 0),
    ])
    assert mat.mark_below_floor(pipes, page, unmeasured) == 0
    assert mat.mark_below_floor(pipes, page, None) == 0


def test_a_pen_with_its_own_dash_array_is_the_below_floor_pen():
    from app.pipeline.types import Legend, LegendLineType

    dashed, solid = "w0.60|#000000|6 2|", "w0.60|#000000||"
    lg = Legend(line_types=[
        LegendLineType("SAN", "SANITARY ABOVE FLOOR", (0, 0, 70, 1), solid, None, 0, [], [70.0]),
        LegendLineType("SAN", "SANITARY BELOW GRADE", (0, 10, 70, 11), dashed, None, 0, [], [70.0]),
    ])
    pipes = [DetectedPipe(points=[(0, 0), (100, 0)], system="SAN", style=dashed),
             DetectedPipe(points=[(0, 50), (100, 50)], system="SAN", style=solid)]
    page = PageData(index=0, width=10, height=10, rotation=0, has_vector=True, is_raster=False, image="",
                    image_dpi=0, thumb="")
    assert mat.mark_below_floor(pipes, page, lg) == 1 and pipes[0].meta["below_floor"] == "SANITARY BELOW GRADE"


def _synth_below_floor(**opts):
    """MP1.0 + P1.1 of the synthetic set with ``RenderOptions(**opts)``: (P1.1 pipes, page, legend)."""
    from app.pipeline import pdf_engine
    from app.pipeline import pdf_extract as pe
    from app.pipeline.labels import find_pipe_labels
    from app.pipeline.legend import build_legend
    from app.pipeline.pipe_network import detect_pipes
    from app.pipeline.scale_views import detect_views
    from app.pipeline.sheet_meta import analyze_sheet_meta
    from tests.fixtures.synth.build import Variant, render_variant
    from tests.fixtures.synth.styles import RenderOptions

    pdf, _truth = render_variant(Variant("below_floor", "MP1.0 + P1.1", ("MP1.0", "P1.1"), RenderOptions(**opts)))
    with pe.PDF_LOCK, pdf_engine.PdfFile(pdf) as doc:
        pages = [pe.extract_page(doc.load_page(i), i) for i in range(doc.page_count)]
    legend = build_legend(pages, [analyze_sheet_meta(p) for p in pages])
    plan = pages[1]
    res = detect_pipes(plan, find_pipe_labels(plan, legend), list(detect_views(plan)), legend)
    return list(res.pipes), plan, legend


@pytest.mark.parametrize("exploded", [True, False], ids=["loose-dashes", "dash-array"])
def test_synthetic_below_floor_linetype(exploded):
    """The generator's below-floor convention (a dashed WASTE PIPING - BELOW FLOOR next to its
    solid ABOVE FLOOR twin in one pen; printed as loose dashes or with a dash array): every
    sanitary run is read below the floor, no vent or water run is."""
    pipes, plan, legend = _synth_below_floor(below_floor_linetype=True, exploded=exploded)
    assert mat.mark_below_floor(pipes, plan, legend) > 0
    lf = {}
    for p in pipes:
        length = sum(((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 for a, b in zip(p.points, p.points[1:]))
        key = (p.system == "SAN", bool(p.meta.get("below_floor")))
        lf[key] = lf.get(key, 0.0) + length
    san = lf.get((True, True), 0.0) + lf.get((True, False), 0.0)
    assert san > 0 and lf.get((True, True), 0.0) / san >= 0.9, lf
    assert lf.get((False, True), 0.0) == 0.0, lf


def test_synthetic_set_without_the_convention_has_no_below_floor_pipe():
    pipes, plan, legend = _synth_below_floor(exploded=True)
    assert mat.mark_below_floor(pipes, plan, legend) == 0
