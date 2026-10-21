"""Specification sheets: layout, CSI sections, paragraphs and material rules."""
from __future__ import annotations

from typing import Optional

import pytest

from app.pipeline import specs
from app.pipeline.types import PageData, TextSpan
from pipe_helpers import GENERATED


class _Page:
    def __init__(self) -> None:
        self.texts: list[TextSpan] = []

    def line(self, text: str, x: float, y: float, size: float = 6.0) -> None:
        self.texts.append(TextSpan(len(self.texts), text, (x, y, x + 0.55 * size * len(text), y + size), size, 0.0))

    def page(self) -> PageData:
        return PageData(0, 2592, 1728, 0, True, False, "", 150, "", texts=self.texts)


def _two_column_specs() -> PageData:
    """Two columns of specification text + a title block column; nested A. / 1. paragraphs."""
    p = _Page()
    y = 60.0
    for text, x, size in [
        ("SECTION 221116 - DOMESTIC WATER PIPING", 60, 8),
        ("PART 2 - PRODUCTS", 60, 6),
        ("2.1 PIPING MATERIALS", 60, 6),
        ("A. Above grade domestic cold, hot and hot water return piping:", 72, 6),
        ("1. 2\" and smaller: Copper tube, ASTM B88, Type L, wrought copper", 84, 6),
        ("fittings, soldered joints.", 96, 6),
        ("2. 2-1/2\" and larger: Schedule 40 black steel pipe, grooved joints.", 84, 6),
        ("B. Below grade water service: Type K copper tube, annealed.", 72, 6),
    ]:
        p.line(text, x, y, size)
        y += 12
    y = 60.0
    for text, x, size in [
        ("SECTION 22 13 16", 700, 8),
        ("SANITARY WASTE AND VENT PIPING", 700, 8),
        ("2.1 SOIL, WASTE AND VENT PIPING ABOVE GROUND: CAST IRON SOIL PIPE, HUBLESS, CISPI 301;", 700, 6),
        ("BELOW GROUND: PVC SCHEDULE 40 DWV.", 712, 6),
        ("SECTION 22 05 29 - HANGERS AND SUPPORTS FOR PLUMBING PIPING", 700, 8),
        ("2.1 COPPER TUBE: 6 FT SPACING. CAST IRON: 5 FT SPACING.", 700, 6),
        ("SECTION 23 11 23 - FACILITY FUEL GAS PIPING", 700, 8),
        ("2.1 GAS PIPING: BLACK STEEL PIPE, ASTM A53, SCHEDULE 40, THREADED (2\" AND SMALLER).", 700, 6),
    ]:
        p.line(text, x, y, size)
        y += 12
    for k, text in enumerate(["SHEET NO:", "P4.0", "DATE: 01/02/2026", "ISSUED FOR CONSTRUCTION"]):
        p.line(text, 2300, 1500 + 14 * k, 7)
    return p.page()


def _rules(page: PageData) -> dict[tuple, dict]:
    out = specs.parse_specs(page, "P4.0")
    return {(r["system"], r["location"], r["min_size_in"], r["max_size_in"]): r for r in out["rules"]}, out


def test_sections_and_paragraphs_in_reading_order():
    _, out = _rules(_two_column_specs())
    assert [(s["number"], s["title"]) for s in out["sections"]] == [
        ("22 11 16", "DOMESTIC WATER PIPING"), ("22 13 16", "SANITARY WASTE AND VENT PIPING"),
        ("22 05 29", "HANGERS AND SUPPORTS FOR PLUMBING PIPING"), ("23 11 23", "FACILITY FUEL GAS PIPING")]
    water = out["sections"][0]["paragraphs"]
    assert [p["number"] for p in water] == ["2.1", "A", "1", "2", "B"]
    assert water[2]["text"].endswith("wrought copper fittings, soldered joints.")
    assert all(p["part"] == "PART 2" for p in water)
    # the title block is not glued onto the last paragraph
    assert "SHEET NO" not in out["sections"][-1]["paragraphs"][-1]["text"]


def test_rules_with_nested_lead_ins_sizes_and_locations():
    rules, out = _rules(_two_column_specs())
    for sys_code in ("CW", "HW", "HWR"):
        assert rules[(sys_code, "above_grade", 0.0, 2.0)]["material_code"] == "CU_L"
        assert rules[(sys_code, "above_grade", 2.5, 99.0)]["material_code"] == "STEEL_SCH40"
    assert rules[("CW", "below_grade", 0.0, 99.0)]["material_code"] == "CU_K"
    assert ("HW", "below_grade", 0.0, 99.0) not in rules  # 'water service' is cold water
    assert rules[("SAN", "above_grade", 0.0, 99.0)]["material_code"] == "CI_NOHUB"
    assert rules[("VENT", "below_grade", 0.0, 99.0)]["material_code"] == "PVC_SCH40"
    # a size after the material describes the fittings, not the rule
    gas = rules[("GAS", None, 0.0, 99.0)]
    assert gas["material_code"] == "STEEL_SCH40" and gas["section"] == "23 11 23" and gas["paragraph"] == "2.1"
    # hangers name materials but are not pipe rules
    assert not any(r["section"] == "22 05 29" for r in out["rules"])
    assert out["unstructured"] == []
    r = rules[("CW", "above_grade", 0.0, 2.0)]
    assert r["sheet"] == "P4.0" and r["paragraph"] == "1" and r["stick_length_ft"] == 20.0
    assert r["key"] == "22 11 16|1|CW|above_grade|0-2"


@pytest.mark.parametrize("text, rng", [
    ('2" AND SMALLER', (0.0, 2.0)), ('2-1/2" AND LARGER', (2.5, 99.0)), ("NPS 3 AND LARGER", (3.0, 99.0)),
    ('3" THROUGH 6"', (3.0, 6.0)), ("4 INCH AND UNDER", (0.0, 4.0)), ('1 1/2" AND OVER', (1.5, 99.0)),
    ("ALL SIZES", None),
])
def test_size_ranges(text, rng):
    assert specs.size_range_in(text) == rng


@pytest.mark.parametrize("text, systems", [
    ("DOMESTIC COLD, HOT AND HOT WATER RETURN PIPING", ["CW", "HW", "HWR"]),
    ("ABOVE GRADE SOIL, WASTE AND VENT", ["SAN", "VENT"]),
    ("STORM DRAINAGE PIPING", ["STORM"]),
    ("SANITARY DRAINAGE PIPING", ["SAN"]),
    ("HEATING HOT WATER PIPING", ["HHW"]),
    ("CHILLED WATER AND CONDENSER WATER", ["CHW", "CNDW"]),
    ("NATURAL GAS PIPING", ["GAS"]),
    ("DOMESTIC WATER PIPING", ["CW", "HW", "HWR"]),
    ("CONDENSATE DRAIN PIPING", ["CD"]),
    ("REFRIGERANT PIPING", ["RL"]),
])
def test_systems_in_lead_ins(text, systems):
    assert specs.systems_in(text) == systems


def test_no_sections_on_a_plan_page():
    p = _Page()
    p.line('4"S', 100, 100)
    p.line("PLUMBING PLAN - LEVEL 1", 100, 900, 9)
    out = specs.parse_specs(p.page())
    assert out == {"sections": [], "rules": [], "unstructured": []}


def _general_piping_section() -> PageData:
    """A piping section with no system in its title, CSI number or paragraphs."""
    p = _Page()
    p.line("SECTION 22 10 00 - PLUMBING PIPING", 60, 60, 8)
    p.line("2.1 PIPE SHALL BE TYPE L COPPER OR SCHEDULE 40 PVC AS SCHEDULED.", 60, 76)
    p.line("2.2 TESTING: 150 PSI FOR 2 HOURS.", 60, 88)
    return p.page()


def test_unstructured_piping_section_is_reported(monkeypatch):
    called: list[str] = []
    monkeypatch.setattr(specs, "structure_with_llm", lambda *a, **k: called.append(a[0]) or [])
    out = specs.parse_specs(_general_piping_section())
    assert out["rules"] == [] and out["unstructured"] == ["22 10 00"] and called == []


def test_llm_assist_runs_only_when_asked(monkeypatch):
    seen: list[tuple] = []

    def fake(number: str, title: str, paragraphs: list[str], sheet: Optional[str] = None):
        seen.append((number, title, len(paragraphs), sheet))
        return [{"key": f"{number}|2.1|CW|-|0-99", "system": "CW", "source": "ai"}]

    monkeypatch.setattr(specs, "structure_with_llm", fake)
    out = specs.parse_specs(_general_piping_section(), "P4.0", use_llm=True)
    assert seen == [("22 10 00", "PLUMBING PIPING", 2, "P4.0")]
    assert out["rules"][0]["source"] == "ai" and out["unstructured"] == ["22 10 00"]


def test_structure_with_llm_returns_nothing_without_ai(monkeypatch):
    monkeypatch.setenv("LLM_DISABLED", "1")
    assert specs.structure_with_llm("22 11 16", "DOMESTIC WATER PIPING", ["2.1 COPPER"]) == []


@pytest.mark.skipif(not (GENERATED / "set_extended.pdf").is_file(), reason="set_extended not generated")
def test_extended_set_specification_sheet():
    from app.pipeline import pdf_extract
    from pipe_helpers import load_truth

    with pdf_extract.PDF_LOCK, pdf_extract.open_pdf(str(GENERATED / "set_extended.pdf")) as doc:
        pg = doc.load_page(6)
        try:
            page = pdf_extract.extract_page(pg, 6)
        finally:
            pg.close()
    out = specs.parse_specs(page, "P3.0")
    truth = load_truth("set_extended")["pages"][6]["extra"]["specifications"]
    assert [s["number"] for s in out["sections"]] == [s["number"] for s in truth["sections"]]
    want = {(r["system"], r["location"], r["material"], r["section"]) for r in truth["material_rules"]}
    got = {(r["system"], r["location"], r["material_code"], r["section"]) for r in out["rules"]}
    assert got == want


def _sheet_specs_without_csi_numbers() -> PageData:
    """A specification sheet laid out as numbered articles, lettered sub-articles and
    unnumbered paragraphs (no CSI section numbers), with small body lettering."""
    p = _Page()
    rows = [
        ("Division 22: PLUMBING", 5.0, 0), ("1. GENERAL", 6.0, 0), ("A. SCOPE", 4.5, 0),
        ("The work of this division includes every plumbing system shown on the drawings and", 2.8, 0),
        ("described in these notes, complete and ready for use.", 2.8, 0), ("", 0, 0),
        ("2. PIPING", 6.0, 0), ("A. PIPE MATERIALS", 4.5, 0),
        ("Cold and Hot Water Above The Slab: Domestic water piping installed above the slab", 2.8, 0),
        ("shall be Type \"L\" hard copper tube with wrought fittings. Press fittings are also", 2.8, 0),
        ("permitted where the local code allows.", 2.8, 0), ("", 0, 0),
        ("Buried water service piping 3 inch and smaller shall be Type \"K\" soft copper tube.", 2.8, 0),
        ("", 0, 0),
        ("Soil And Vent Under Slab: Soil and vent pipe under the slab shall be PVC schedule 40", 2.8, 0),
        ("DWV pipe with solvent welded joints.", 2.8, 0), ("", 0, 0),
        ("Soil And Vent Above Slab: Soil and vent pipe above the slab shall be hubless cast iron", 2.8, 0),
        ("soil pipe with shielded couplings.", 2.8, 0), ("", 0, 0),
        ("Trap Arms To Fixtures: waste connections from fixture traps shall be DWV copper.", 2.8, 0),
        ("", 0, 0),
        ("Condensate Drains: condensate pipe shall be Type \"M\" copper for 1\" and smaller and", 2.8, 0),
        ("schedule 40 PVC for 1-1/4\" and larger.", 2.8, 0), ("", 0, 0),
        ("B. PIPE INSULATION", 4.5, 0),
        ("Domestic Hot Water: insulate with fiberglass; fitting covers shall be PVC.", 2.8, 0),
    ]
    y = 40.0
    for text, size, _ in rows:
        if text:
            p.line(text, 150, y, size)
        y += (size or 2.8) + 1.2 if text else 3.0
    return p.page()


def test_sheet_specs_without_csi_numbers():
    out = specs.parse_specs(_sheet_specs_without_csi_numbers(), "P3.0")
    assert [(s["number"], s["title"]) for s in out["sections"]] == [("1", "GENERAL"), ("2", "PIPING")]
    piping = out["sections"][1]["paragraphs"]
    assert [p["number"] for p in piping][:3] == ["A", "A.1", "A.2"]
    got = {(r["system"], r["location"], r["min_size_in"], r["max_size_in"], r["material_code"], r["paragraph"])
           for r in out["rules"]}
    assert got == {
        ("CW", "above_grade", 0.0, 99.0, "CU_L", "A.1"), ("HW", "above_grade", 0.0, 99.0, "CU_L", "A.1"),
        ("CW", "below_grade", 0.0, 3.0, "CU_K", "A.2"),
        ("SAN", "below_grade", 0.0, 99.0, "PVC_SCH40", "A.3"), ("VENT", "below_grade", 0.0, 99.0, "PVC_SCH40", "A.3"),
        ("SAN", "above_grade", 0.0, 99.0, "CI_NOHUB", "A.4"), ("VENT", "above_grade", 0.0, 99.0, "CI_NOHUB", "A.4"),
        # trap arms (fixture connections) and insulation are not pipe-run rules
        ("CD", None, 0.0, 1.0, "CU_M", "A.6"), ("CD", None, 1.25, 99.0, "PVC_SCH40", "A.6"),
    }
    assert all(r["section"] == "2" and r["section_title"] == "PIPING" for r in out["rules"])
