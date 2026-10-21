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

    rules = catalog.default_materials()
    ci = catalog.find_rule_by_material("Cast Iron No-Hub (CISPI 301)", rules, "SAN")
    assert ci is not None and ci.stick_length_ft == 10.0 and ci.unit_cost_per_ft == 0.0
    # a catalog entry still wins (its stick and price)
    assert catalog.find_rule_by_material("PVC DWV Sch 40", rules, "SAN").stick_length_ft == 20.0
    assert catalog.find_rule_by_material("Unobtainium", rules, "SAN") is None
