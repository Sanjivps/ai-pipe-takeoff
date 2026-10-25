"""Takeoff lines for vertical riser pipe and couplings (app.takeoff.vertical via build_takeoff).

The coupling rule is checked against the extended synthetic set's truth: fed the truth's
counted plan pipes (with their materials), its counted fittings and its riser marks with
the printed floor elevations, the takeoff gives exactly ``extended.couplings``.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

import pytest
from takeoff_helpers import fitting, pipe, settings, sheet

from app.schemas import FittingOut, LevelSetting, PipeOut
from app.schemas_risers import CouplingRule, LevelOut, RiserInfo
from app.takeoff.compute import build_takeoff
from app.takeoff.vertical import fitting_ends, short_rule_name, stick_count

GENERATED = Path(__file__).resolve().parent / "fixtures" / "generated"

LEVELS = [LevelOut(name="LEVEL 1", elevation_ft=0.0), LevelOut(name="LEVEL 2", elevation_ft=14.0),
          LevelOut(name="ROOF", elevation_ft=28.0)]


def riser(sheet_id: str, tag, level, direction, *, kind="turn", roof=False, system="SAN", size=4.0, x=200.0, y=200.0,
          **kw) -> FittingOut:
    f = fitting(sheet_id, "riser", system, size, x=x, y=y, **{k: v for k, v in kw.items() if k in ("view_id", "existing")})
    info = RiserInfo(note=None, direction=direction, kind=kind, level=level, roof=roof,
                     **{k: v for k, v in kw.items() if k in ("bottom_level", "top_level", "length_ft", "material")})
    return f.model_copy(update={"tag": tag, "riser": info})


def _lines(t, item_type):
    return [line for line in t.lines if line.item_type == item_type]


# ----------------------------------------------------------------------------- vertical pipe

def test_vertical_lines_from_marks_and_printed_levels():
    l1, l2, diag = sheet("P1.0"), sheet("P1.2", page_index=1), sheet("P2.1", page_index=2, levels=LEVELS)
    fits = [riser(l1.id, "WS-1", "LEVEL 1", "up"), riser(l2.id, "WS-1", "LEVEL 2", "down"),
            riser(l1.id, "VS-1", "LEVEL 1", "up", system="VENT", size=3.0, x=300),
            riser(l2.id, "VS-1", "LEVEL 2", "up", kind="pass", roof=True, system="VENT", size=3.0, x=300)]
    t = build_takeoff("p", [l1, l2, diag], [], fits, [], settings())
    vert = {(line.system, line.size_in): line for line in _lines(t, "riser")}
    assert vert[("SAN", 4.0)].quantity == 14.0 and vert[("VENT", 3.0)].quantity == 28.0
    # level names display-cased, elevations in brackets, the riser's own LF (a line can list several)
    assert "WS-1: Level 1 (0'-0\") to Level 2 (14'-0\"), 14 LF" in vert[("SAN", 4.0)].basis
    assert "VS-1: Level 1 (0'-0\") to Roof (28'-0\"), 28 LF" in vert[("VENT", 3.0)].basis
    assert vert[("SAN", 4.0)].category == "pipe"
    assert vert[("SAN", 4.0)].description.endswith("— Sanitary / Waste, vertical")
    assert {r.id for r in vert[("SAN", 4.0)].item_refs} == {fits[0].id, fits[1].id}
    assert t.summary.total_pipe_ft == 42.0 and t.summary.fittings == 0  # riser marks are not fittings
    assert not [line for line in t.lines if line.category == "fitting"]


def test_no_elevations_no_vertical_pipe_and_a_warning():
    a = sheet("P1.0")
    t = build_takeoff("p", [a], [], [riser(a.id, "WS-1", "LEVEL 1", "up")], [], settings())
    assert not _lines(t, "riser")
    assert any("has no elevation" in w for w in t.warnings)


def test_settings_levels_and_typical_height_with_a_warning():
    a = sheet("P1.0")
    s = settings(levels=[LevelSetting(name="LEVEL 1", elevation_ft=100.0), LevelSetting(name="LEVEL 2", elevation_ft=113.0)])
    t = build_takeoff("p", [a], [], [riser(a.id, "WS-1", "LEVEL 1", "up")], [], s)
    assert _lines(t, "riser")[0].quantity == 13.0
    assert any("floor elevations from the project settings" in w for w in t.warnings)
    t = build_takeoff("p", [a], [], [riser(a.id, "VS-1", "LEVEL 1", "up", roof=True)], [],
                      settings(typical_floor_height_ft=12.0))
    assert _lines(t, "riser")[0].quantity == 12.0


def test_excluded_sheets_existing_and_overrides():
    a, b = sheet("P1.0"), sheet("P1.2", page_index=1, included=False, levels=LEVELS)
    t = build_takeoff("p", [a, b], [], [riser(a.id, "WS-1", "LEVEL 1", "up"), riser(b.id, "WS-1", "LEVEL 2", "up")], [],
                      settings())
    assert _lines(t, "riser")[0].quantity == 14.0  # levels from any sheet; marks from included ones only
    t = build_takeoff("p", [a, b], [], [riser(a.id, "WS-1", "LEVEL 1", "up", existing=True)], [], settings())
    assert not _lines(t, "riser")
    t = build_takeoff("p", [a, b], [], [riser(a.id, "WS-1", "LEVEL 1", "up", length_ft=9.0)], [], settings())
    assert _lines(t, "riser")[0].quantity == 9.0


def test_untagged_marks_in_a_riser_view_are_left_out():
    from takeoff_helpers import view

    a = sheet("P1.0", views=[view(0, "plan"), view(1, "riser", bbox=(600.0, 0.0, 1200.0, 600.0))], levels=LEVELS)
    t = build_takeoff("p", [a], [], [riser(a.id, None, "LEVEL 1", "up", x=700.0, view_id=1)], [], settings())
    assert not _lines(t, "riser")


def test_vertical_takes_the_riser_diagram_material_family():
    l1 = sheet("P1.0", levels=LEVELS, riser_labels={"WS-1": '4"S CI'})
    cast = pipe(l1.id, 10.0, "SAN", 4.0, material="Cast Iron No-Hub (CISPI 301)")
    cast = cast.model_copy(update={"location": "above_grade"})
    pvc = pipe(l1.id, 10.0, "SAN", 4.0, material="PVC DWV Sch 40").model_copy(update={"location": "below_grade"})
    t = build_takeoff("p", [l1], [pvc, cast], [riser(l1.id, "WS-1", "LEVEL 1", "up")], [], settings())
    assert _lines(t, "riser")[0].material == "Cast Iron No-Hub (CISPI 301)"


# ----------------------------------------------------------------------------- couplings

def test_coupling_rule_basics():
    assert stick_count(23.8, 10.0) == 3 and stick_count(20.0, 20.0) == 1 and stick_count(0.0, 20.0) == 0
    assert fitting_ends("tee", 4.0, 3.0) == [4.0, 4.0, 3.0] and fitting_ends("elbow_90", 2.0, None) == [2.0, 2.0]
    assert fitting_ends("cross", 4.0, 2.0) == [4.0, 4.0, 2.0, 2.0] and fitting_ends("ball_valve", 1.0, None) == []


def test_couplings_per_stick_and_per_fitting_end():
    a = sheet("P1.0")
    pipes = [pipe(a.id, 25.0, "SAN", 4.0, material="Cast Iron No-Hub (CISPI 301)", points=((0, 100), (100, 100))),
             pipe(a.id, 41.0, "CW", 1.0, points=((0, 300), (100, 300)))]
    fits = [fitting(a.id, "elbow_90", "SAN", 4.0, x=100, y=100), fitting(a.id, "ball_valve", "CW", 1.0, x=50, y=300)]
    t = build_takeoff("p", [a], pipes, fits, [], settings(couplings=True))
    cpl = {line.system: line for line in _lines(t, "coupling")}
    assert cpl["SAN"].quantity == 3 + 2 and cpl["SAN"].basis == (
        "3 for 25.00 LF of pipe at 1 per 10 LF, rounded up + 2 for fitting ends (No-hub cast iron rule)")
    assert "ceil" not in cpl["CW"].basis and "rounded up" in cpl["CW"].basis
    assert all(" ft" not in line.basis for line in cpl.values())  # LF for the length and the stick
    assert cpl["CW"].quantity == 3 and "No-hub" not in cpl["CW"].basis
    assert t.summary.fittings == 2  # the elbow and the valve; computed couplings are not counted there
    for line in t.lines:
        assert sum(line.by_sheet.values()) == pytest.approx(line.quantity)
    t = build_takeoff("p", [a], pipes, fits, [], settings(couplings=False))
    assert not _lines(t, "coupling")
    rules = [CouplingRule(name="Copper only", match=["COPPER"], per_fitting_end=True)]
    t = build_takeoff("p", [a], pipes, fits, [], settings(couplings=True, coupling_rules=rules))
    assert [line.system for line in _lines(t, "coupling")] == ["CW"]
    assert any("No coupling rule matches" in w for w in t.warnings)


def test_coupling_text_has_no_nested_parentheses():
    """Exports print the description and basis as they are: '2" Coupling (Plastic) — …' and
    '(Plastic rule)', not 'Coupling (Plastic (PVC / CPVC / ABS))'."""
    assert short_rule_name("Plastic (PVC / CPVC / ABS)") == "Plastic"
    assert short_rule_name("No-hub cast iron") == "No-hub cast iron"
    assert short_rule_name("(PVC)") == "(PVC)"  # nothing else left: keep the name
    a = sheet("P1.0")
    t = build_takeoff("p", [a], [pipe(a.id, 41.0, "SAN", 2.0, material="PVC DWV Sch 40")], [], [],
                      settings(couplings=True))
    (cpl,) = _lines(t, "coupling")
    assert cpl.description == '2" Coupling (Plastic) — Sanitary / Waste'
    assert cpl.basis.endswith("(Plastic rule)") and "((" not in cpl.basis and "))" not in cpl.description


def test_fitting_totals_agree_with_computed_couplings_reported_apart():
    """Summary, Excel tabs and the sheet index tell the same fitting story: counted fittings
    plus computed couplings add up to the fitting lines."""
    import io

    from openpyxl import load_workbook

    from app.takeoff.export import to_xlsx

    a, b = sheet("P1.0"), sheet("P1.1", page_index=1)
    pipes = [pipe(a.id, 25.0, "SAN", 4.0, material="Cast Iron No-Hub (CISPI 301)", points=((0, 100), (100, 100))),
             pipe(b.id, 41.0, "CW", 1.0, points=((0, 300), (100, 300)))]
    fits = [fitting(a.id, "elbow_90", "SAN", 4.0, x=100, y=100), fitting(b.id, "ball_valve", "CW", 1.0, x=50, y=300)]
    t = build_takeoff("p", [a, b], pipes, fits, [], settings(couplings=True))
    fitting_lines = [ln for ln in t.lines if ln.category == "fitting"]
    assert t.summary.fittings == 2 and t.summary.couplings == 8
    assert t.summary.fittings + t.summary.couplings == sum(ln.quantity for ln in fitting_lines)

    wb = load_workbook(io.BytesIO(to_xlsx(t, "P", [a, b])))
    summary = {r[0].value: r[1].value for r in wb["Summary"].iter_rows(min_row=1, max_col=2) if r[0].value}
    ws = wb["Fittings"]
    total = next(row for row in ws.iter_rows() if row[0].value == "Total")
    qty_col = next(c for c in range(1, ws.max_column + 1) if ws.cell(row=1, column=c).value == "Qty (EA)")
    # the ball valve is listed on the Valves & Specialties tab (still a fitting in the summary)
    assert summary["Fittings (EA)"] + summary["Couplings, computed (EA)"] == total[qty_col - 1].value == 9
    assert summary["Valves & specialties (EA)"] == 1
    ws = wb["Sheets"]
    head = [ws.cell(row=1, column=c).value for c in range(1, ws.max_column + 1)]
    rows = [dict(zip(head, (ws.cell(row=r, column=c).value for c in range(1, ws.max_column + 1))))
            for r in range(2, ws.max_row + 1)]
    assert sum(r["Takeoff Fittings"] for r in rows) == summary["Fittings (EA)"] + summary[
        "Valves & specialties (EA)"] == t.summary.fittings == 2
    assert sum(r["Takeoff Couplings"] for r in rows) == summary["Couplings, computed (EA)"] == 8


def _truth_inputs():
    """The extended set's counted plan pipes, counted fittings and riser marks as API objects."""
    truth = json.loads((GENERATED / "set_extended.truth.json").read_text(encoding="utf-8"))
    names = {"CI_NOHUB": "Cast Iron No-Hub (CISPI 301)", "PVC_SCH40": "PVC DWV Sch 40",
             "CU_L": "Copper Type L (ASTM B88)", "STEEL_SCH40": "Black Steel Sch 40 (ASTM A53)"}
    sheets, pipes, fits = [], [], []
    for i, tp in enumerate(truth["pages"]):
        ex = tp.get("extra", {})
        levels = [LevelOut(name=lv["name"], elevation_ft=lv["elevation_ft"])
                  for lv in (ex.get("riser_diagram") or {}).get("levels", [])]
        labels = {r["tag"]: r["label"] for r in (ex.get("riser_diagram") or {}).get("risers", [])}
        s = sheet(tp["sheet_number"], page_index=i, levels=levels, riser_labels=labels, width=2448.0, height=1584.0)
        sheets.append(s)
        for p in tp["pipes"]:
            if p["counted"] and not p["existing"]:
                pipes.append(PipeOut(id=f"{s.id}:{p['id'] if 'id' in p else len(pipes)}", sheet_id=s.id,
                                     points=[tuple(q) for q in p["points"]], system=p["system"], size_in=p["size_in"],
                                     material=names[p["material"]], length_ft=p["length_ft"],
                                     location=p["location"]))
        for k, f in enumerate(tp["fittings"]):
            if f["counted"] and not f["existing"]:
                fits.append(fitting(s.id, f["type"], f["system"], f["size_in"], f.get("size2_in"), x=f["x"], y=f["y"]))
        for m in ex.get("riser_marks", []):
            direction = "down" if " DN" in m["note"] else "up"
            fits.append(riser(s.id, m["tag"], m["level"], direction, kind=m["kind"], roof="ROOF" in m["note"],
                              system=m["system"], size=m["size_in"], x=m["x"], y=m["y"]))
    return truth, sheets, pipes, fits, names


def test_couplings_match_the_extended_truth_exactly():
    truth, sheets, pipes, fits, names = _truth_inputs()
    t = build_takeoff("p", sheets, pipes, fits, [], settings(couplings=True))
    code = {v: k for k, v in names.items()} | {"Cast Iron": "CI_NOHUB"}
    got = Counter()
    for line in _lines(t, "coupling"):
        got[f"{code[line.material]}|{line.system}|{line.size_in:g}"] += int(line.quantity)
    want = truth["extended"]["couplings"]["by_material_system_size"]
    assert dict(got) == want
    assert sum(got.values()) == truth["extended"]["couplings"]["total"] == 96
    vert = defaultdict(float)
    for line in _lines(t, "riser"):
        vert[f"{line.system}|{line.size_in:g}"] += line.quantity
    assert dict(vert) == truth["extended"]["vertical_lf_by_system_size"]


def test_coupling_basis_names_plan_and_vertical_pipe_in_words():
    from app.takeoff.vertical import _lf_text

    assert _lf_text(25.0, 25.0, 0.0) == "25.00 LF of pipe"
    assert _lf_text(14.0, 0.0, 14.0) == "14.00 LF of vertical pipe"
    assert _lf_text(1239.0, 1225.0, 14.0) == "1,239.00 LF of pipe (1,225.00 plan + 14.00 vertical)"
