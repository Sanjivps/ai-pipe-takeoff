"""Comparison of the takeoff with a manual takeoff (app.benchmark.compare), the report and
the workbook, and the synthetic manual takeoffs against a perfect (truth) takeoff."""
from __future__ import annotations

import io
import re
from collections import Counter

import pytest
from openpyxl import load_workbook

from app.benchmark import compare, parse, report, workbook
from app.schemas import DocumentOut, ScaleOut, SheetCounts, SheetOut, ViewOut
from app.schemas_benchmark import BenchmarkSettings, CorrectionEffort, ManualLine, SheetEffort
from benchmark_helpers import MANUAL, expected, line, manual_files, takeoff, truth_takeoff


def ml(category, qty, *, system=None, size=None, item=None, existing=False, row=2, text="x", compared=True, **kw):
    return ManualLine(
        worksheet="Takeoff", row=row, text=text, category=category, system=system, size_in=size, item_type=item,
        quantity=qty, unit="LF" if category == "pipe" else "EA", existing=existing, compared=compared, **kw,
    )


def run(lines, tk, settings=None, include_existing=False):
    return compare.compare(
        lines, tk, settings or BenchmarkSettings(), include_existing=include_existing, benchmark_id="b", project_id="p"
    )


def by_key(c):
    return {r.key: r for r in c.rows}


# =========================================================================== statuses

@pytest.mark.parametrize(
    "ours, theirs, pct, abs_, status",
    [
        (100, 100, 5, 0, "match"),
        (104.9, 100, 5, 0, "match"),
        (105.1, 100, 5, 0, "over"),
        (94, 100, 5, 0, "under"),
        (5.55, 6, 5, 1, "match"),  # whole-foot rounding allowance
        (5.55, 7, 5, 1, "under"),
        (0, 4, 0, 0, "missing"),
        (3, 0, 0, 0, "extra"),
        (2, 2, 0, 0, "match"),
        (3, 2, 0, 0, "over"),
        (3, 2, 50, 0, "match"),
    ],
)
def test_status_of(ours, theirs, pct, abs_, status):
    assert compare.status_of(ours, theirs, compare.Tolerance(pct, abs_)) == status


def test_rows_totals_and_traceability():
    tk = takeoff([
        line("pipe", 84.2, system="CW", size=2.0, by_sheet={"P1.0A": 50.2, "P1.1": 34.0}, material="Copper Type L"),
        line("pipe", 30.0, system="SAN", size=4.0),
        line("fitting", 4, system="CW", item="elbow_90", size=2.0),
        line("fitting", 2, system="CW", item="valve", size=0.75),
        line("fixture", 9, item="water_closet", tag="WC"),
        line("fixture", 1, item="valve"),
        line("hanger", 11, system="CW", item="hanger", size=2.0),
    ])
    lines = [
        ml("pipe", 84, system="CW", size=2.0, row=5, text='2" CW', material="TYPE L"),
        ml("pipe", 20, system="SAN", size=4.0, row=6),
        ml("pipe", 12, system="VENT", size=2.0, row=7),
        ml("fitting", 4, system="CW", item="elbow_90", size=2.0),
        ml("valve", 2, system="CW", item="valve", size=0.75),
        ml("fixture", 8, item="water_closet"),
        ml("other", None, compared=False, reason_code="hangers", reason="Hangers…"),
    ]
    c = run(lines, tk)
    rows = by_key(c)
    cw = rows["pipe|CW||2|N"]
    assert (cw.status, cw.ours, cw.theirs, cw.difference) == ("match", 84.2, 84, 0.2)
    assert cw.our_sheets == ["P1.0A", "P1.1"] and cw.our_by_sheet == {"P1.0A": 50.2, "P1.1": 34.0}
    assert cw.manual_refs[0].row == 5 and cw.manual_materials == ["TYPE L"] and cw.our_material == "Copper Type L"
    assert cw.label == '2" Domestic Cold Water'
    assert rows["pipe|SAN||4|N"].status == "over" and rows["pipe|SAN||4|N"].difference_pct == 50.0
    assert rows["pipe|VENT||2|N"].status == "missing"
    assert rows["fitting|CW|elbow_90|2|N"].status == "match"
    assert rows["valve|CW|valve|0.75|N"].status == "match"  # a fitting of type valve is a valve
    assert rows["valve|UNKNOWN|valve||N"].status == "extra"  # a fixture of type valve, no size
    assert rows["fixture|*|water_closet||N"].status == "over"
    assert not any(r.key.startswith("hanger") for r in c.rows)
    assert [r.category for r in c.rows] == sorted((r.category for r in c.rows), key=compare.CATEGORY_ORDER.index)
    # totals
    systems = {t.key: t for t in c.systems}
    assert systems["SAN"].status == "over" and systems["VENT"].status == "missing"
    cats = {t.key: t for t in c.categories}
    assert (cats["pipe"].ours, cats["pipe"].theirs) == (114.2, 116.0)
    assert cats["fixture"].status == "over"
    assert c.status_counts == {"match": 3, "over": 2, "under": 0, "missing": 1, "extra": 1}
    assert [line.reason_code for line in c.not_compared] == ["hangers"]
    assert any("Hangers are not compared" in n for n in c.notes)


def test_fittings_without_systems_are_compared_across_systems():
    tk = takeoff([
        line("fitting", 3, system="SAN", item="tee", size=4.0),
        line("fitting", 2, system="STORM", item="tee", size=4.0),
    ])
    c = run([ml("fitting", 3, item="tee", size=4.0), ml("fitting", 2, item="tee", size=4.0),
             ml("fitting", 1, system="SAN", item="tee", size=4.0)], tk)
    assert c.granularity["fitting"] == "all"
    assert by_key(c)["fitting|*|tee|4|N"].theirs == 6 and by_key(c)["fitting|*|tee|4|N"].ours == 5
    assert any("across systems" in n for n in c.notes)
    c = run([ml("fitting", 3, system="SAN", item="tee", size=4.0), ml("fitting", 2, system="STORM", item="tee", size=4.0)], tk)
    assert c.granularity["fitting"] == "system"
    assert {r.key: r.status for r in c.rows} == {"fitting|SAN|tee|4|N": "match", "fitting|STORM|tee|4|N": "match"}


def test_pipe_without_system_meets_unclassified_pipe():
    tk = takeoff([line("pipe", 10, system="UNKNOWN", size=2.0)])
    c = run([ml("pipe", 10, size=2.0)], tk)
    assert by_key(c)["pipe|UNKNOWN||2|N"].status == "match"
    assert any("No system rows" in n for n in c.notes)


def test_existing_work():
    tk = takeoff([line("pipe", 10, system="SAN", size=4.0), line("pipe", 20, system="SAN", size=4.0, existing=True)])
    lines = [ml("pipe", 10, system="SAN", size=4.0), ml("pipe", 20, system="SAN", size=4.0, existing=True)]
    left_out = run(lines, takeoff([tk.lines[0]]), include_existing=False)
    assert [r.key for r in left_out.rows] == ["pipe|SAN||4|N"]
    assert [x.reason_code for x in left_out.not_compared] == ["existing"]
    included = run(lines, tk, include_existing=True)
    assert {r.key: r.status for r in included.rows} == {"pipe|SAN||4|N": "match", "pipe|SAN||4|E": "match"}
    assert by_key(included)["pipe|SAN||4|E"].label.startswith("Existing ")
    # automatic: on when the manual takeoff lists existing work
    assert compare.effective_include_existing(lines, BenchmarkSettings(), False) is True
    assert compare.effective_include_existing(lines[:1], BenchmarkSettings(), False) is False
    assert compare.effective_include_existing(lines, BenchmarkSettings(include_existing=False), True) is False


def test_tolerances_come_from_the_settings():
    tk = takeoff([line("pipe", 108, system="CW", size=1.0), line("fixture", 10, item="lavatory")])
    lines = [ml("pipe", 100, system="CW", size=1.0), ml("fixture", 9, item="lavatory")]
    strict = run(lines, tk)
    assert {r.key: r.status for r in strict.rows} == {"pipe|CW||1|N": "over", "fixture|*|lavatory||N": "over"}
    loose = run(lines, tk, BenchmarkSettings(pipe_tolerance_pct=10, fixture_tolerance_pct=15))
    assert {r.status for r in loose.rows} == {"match"}


def test_agreement():
    tk = takeoff([line("pipe", 90, system="CW", size=1.0), line("pipe", 10, system="SAN", size=4.0)])
    c = run([ml("pipe", 100, system="CW", size=1.0)], tk)
    assert c.pipe_agreement_pct == pytest.approx(81.8, abs=0.1)  # 90 / (100 + 10)
    assert c.count_agreement_pct is None


# ========================================================================= acceptance

def _checks(c, **kw):
    return {a.id: a for a in compare.acceptance(c, c.settings, **kw)}


def test_acceptance_checks():
    tk = takeoff([
        line("pipe", 100, system="CW", size=1.0), line("pipe", 50, system="SAN", size=4.0),
        line("pipe", 5.55, system="GAS", size=0.75),
        line("fitting", 10, system="CW", item="tee", size=1.0), line("fixture", 3, item="lavatory"),
    ])
    lines = [
        ml("pipe", 101, system="CW", size=1.0), ml("pipe", 50, system="SAN", size=4.0), ml("pipe", 6, system="GAS", size=0.75),
        ml("fitting", 10, system="CW", item="tee", size=1.0), ml("fixture", 3, item="lavatory"),
        ml("other", None, compared=False, reason_code="not_recognized", reason="?"),
    ]
    c = run(lines, tk)
    checks = _checks(c, flagged_items=4)
    assert checks["total_lf"].passed is True
    assert checks["system_lf"].passed is True  # GAS 5.55 vs 6 is within the 1 LF rounding allowance
    assert checks["size_lf"].passed is True and "3 of 3" not in checks["size_lf"].measured  # GAS row < 10 LF is left out
    assert checks["fixtures"].passed is True and checks["fittings"].passed is True
    assert "valves" not in checks  # no valves on either side
    assert checks["no_invention"].passed is True
    assert checks["flags"].measured == "4 items flagged for review" and checks["flags"].passed is None
    assert checks["review_time"].passed is None
    assert checks["manual_read"].passed is False and "1 not recognized" in checks["manual_read"].measured

    worse = run([ml("pipe", 120, system="CW", size=1.0), ml("fixture", 2, item="lavatory"), ml("valve", 2, size=1.0, item="valve")], tk)
    checks = _checks(worse)
    assert checks["total_lf"].passed is False
    assert checks["system_lf"].passed is False and "largest difference" in checks["system_lf"].measured
    assert checks["fixtures"].passed is False and checks["valves"].passed is False
    assert checks["no_invention"].passed is None and "rows to confirm" in checks["no_invention"].measured


def test_acceptance_review_time_from_history():
    c = run([ml("pipe", 10, system="CW", size=1.0)], takeoff([line("pipe", 10, system="CW", size=1.0)]))
    effort = CorrectionEffort(source="history", note="", sheets=[
        SheetEffort(sheet="P1", active_minutes=10), SheetEffort(sheet="P2", active_minutes=30),
    ])
    check = _checks(c, correction=effort)["review_time"]
    assert check.passed is False and "20 min per sheet" in check.measured
    check = compare.acceptance(c, BenchmarkSettings(accept_review_minutes_per_sheet=25), effort)[-2]
    assert check.id == "review_time" and check.passed is True


# ================================================================ synthetic takeoffs

@pytest.mark.parametrize("name", manual_files())
def test_synthetic_manual_takeoff_against_the_truth(name):
    """Each synthetic manual takeoff vs a perfect takeoff gives exactly the expected outcome."""
    exp = expected()["files"][name]
    grids, warnings = parse.read_file((MANUAL / name).read_bytes(), name)
    assert not warnings
    mappings = parse.detect_mappings(grids)
    excluded = {m.name for m in mappings if not m.included}
    assert excluded == set(exp.get("excluded_worksheets", []))
    lines = parse.read_lines(grids, mappings)
    c = run(lines, truth_takeoff())
    assert c.granularity == exp["granularity"]
    statuses = {r.key: r.status for r in c.rows}
    for key, status in exp["rows"].items():
        assert statuses.get(key) == status, (key, statuses.get(key))
    others = {k: s for k, s in statuses.items() if k not in exp["rows"]}
    assert set(others.values()) == {"match"}, {k: s for k, s in others.items() if s != "match"}
    assert dict(Counter(x.reason_code for x in c.not_compared)) == exp["not_compared"]
    assert all(t.status == "match" for t in c.systems), [(t.key, t.status) for t in c.systems]
    unread = [x for x in lines if x.reason_code in ("not_recognized", "unknown_fitting", "unknown_fixture", "no_quantity")]
    assert not unread


def test_synthetic_takeoffs_are_fresh():
    """The committed files are what the generator writes (rerun make_manual_takeoffs.py after changing it)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("make_manual_takeoffs", MANUAL / "make_manual_takeoffs.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.expected() == expected()
    assert mod.estimator_b(mod.load_truth()) == (MANUAL / "estimator_b_markups.csv").read_bytes()


# ============================================================== report & workbook

def _sheet(sid, number, *, raster=False, vector=True, status="ready", included=True, views=(), pipe_ft=0.0, scale=18.0,
           sheet_type="plan"):
    return SheetOut(
        id=sid, project_id="p", document_id="d", page_index=int(sid[-1]), sheet_number=number, title=f"<b>{number}</b>",
        width=2592, height=1728, image_url="", thumb_url="", image_dpi=150, has_vector=vector, is_raster=raster,
        status=status, included=included, reviewed=False, sheet_type=sheet_type,
        scale=ScaleOut(pts_per_ft=scale, text='1/4" = 1\'-0"', source="text") if scale else ScaleOut(),
        views=list(views), counts=SheetCounts(pipes=3 if pipe_ft else 0, pipe_ft=pipe_ft),
    )


def _report_input():
    tk = takeoff(
        [line("pipe", 84.2, system="CW", size=2.0, by_sheet={"P1": 84.2}), line("pipe", 3, system="UNKNOWN", size=None),
         line("fixture", 9, item="water_closet")],
        warnings=["3 items are still flagged for review (P1: 3). Open the sheet and check them before you export.",
                  "P1: 2 pipe runs are in not-to-scale views (risers, details) and have no length."],
    )
    lines = [
        ml("pipe", 84, system="CW", size=2.0, text='2" CW <script>alert(1)</script>'),
        ml("fixture", 8, item="water_closet", row=3),
        ml("valve", 4, system="CW", size=0.75, item="valve", row=4),
        ml("other", None, compared=False, reason_code="insulation", reason="Insulation is not part of the pipe takeoff.",
           row=5, text="PIPE | INSULATION"),
    ]
    c = run(lines, tk)
    c.correction = CorrectionEffort(source="items", note="From the items.", sheets=[SheetEffort(sheet="P1", additions=2, edits=1)],
                                    additions=2, edits=1)
    c.acceptance = compare.acceptance(c, c.settings, c.correction, 3)
    riser = ViewOut(id=2, bbox=(0, 0, 10, 10), kind="riser")
    sheets = [
        _sheet("s0", "P1", views=[riser], pipe_ft=87.2),
        _sheet("s1", None, raster=True, vector=False, status="skipped", scale=None),
        _sheet("s2", "G0", vector=False, status="skipped", included=False, scale=None),
    ]
    docs = [DocumentOut(id="d", project_id="p", filename="Set <A>.pdf", page_count=3, status="ready", kind="mixed",
                        created_at=c.generated_at)]
    return report.ReportInput(
        project_name="Clinic & Co", benchmark_name="Estimator <A>", benchmark_filename="a.xlsx", comparison=c, takeoff=tk,
        sheets=sheets, documents=docs, labels={"s0": "P1"}, lines=lines,
        sheet_text={"s0": report.SheetText(spans=200, shx=0), "s2": report.SheetText(spans=0, shx=0)},
    )


def test_report_follows_phase_1_structure():
    title, blocks = report.build(_report_input())
    assert title == "Comparison report — Clinic & Co"
    headings = [b.text for b in blocks if isinstance(b, report.Heading) and b.level == 2]
    assert headings == [
        "Summary", "1. Drawing set", "2. What was detected", "3. Comparison with the manual takeoff", "4. Discrepancies",
        "5. Correction effort", "6. Limitations", "7. Proposed acceptance checklist",
    ]
    md = report.to_markdown(title, blocks)
    for text in ("Missed items", "Possible false positives", "Ambiguous labels", "Repeated details",
                 "Manual takeoff lines not compared", "Scanned (image)", "Outlined (no text layer)", "Text layer",
                 "Valves are detected from their symbols", "1 scanned sheet has nothing traced automatically",
                 "riser diagrams", "To confirm"):
        assert text in md, text
    # The limitations describe what the app does now (no stale "not detected yet" / "not from the specifications").
    assert "not detected automatically" not in md and "not from the specifications" not in md
    assert "Hangers and couplings are calculated by rule" in md and "specification sheets" in md
    assert "PIPE \\| INSULATION" in md  # table cells escape pipes
    assert "<script>" not in md and "<b>" not in md
    # Client-facing words: how the set was made, no in-app instructions, true minus signs.
    assert "Drawn in CAD (1), scanned (1), little linework (1); text readable on 1 of 3 sheets" in md
    assert "Open the sheet" not in md and "3 items are still flagged for review (P1: 3)." in md
    assert not re.search(r"(?<![\w-])-\d[\d,]*\.?\d*%", md)


def test_report_limitations_traced_scans_and_assumed_heights():
    inp = _report_input()
    # a traced scan keeps is_raster and gets has_vector (app.pipeline.raster_extract)
    scan = _sheet("s1", None, raster=True, vector=True, scale=None).model_copy(
        update={"counts": SheetCounts(pipes=12, pipe_ft=40.0)})
    vertical = line("pipe", 9, system="CD", size=0.75, by_sheet={"P1": 9})
    vertical.basis = "P1 keyed note: overhead piping 10'-0\" to MS rim 1'-0\", 9 LF (height assumed: enter the job's heights in Settings)"
    inp.sheets = [inp.sheets[0], scan, inp.sheets[2]]
    inp.takeoff.lines.append(vertical)
    md = report.to_markdown(*report.build(inp))
    assert "1 scanned sheet was traced from the image: every item found there is flagged for review" in md
    assert "nothing traced automatically" not in md and "170 dpi" not in md
    assert "9.0 LF of vertical pipe is on lines with at least one assumed height" in md
    assert "Scanned (traced)" in md and "Read from the image" in md
    # a scan that could not be traced is not called traced, even with items drawn on it by hand
    inp.sheets[1] = scan.model_copy(update={"has_vector": False})
    md = report.to_markdown(*report.build(inp))
    assert "1 scanned sheet has nothing traced automatically" in md and "traced from the image:" not in md


def test_report_html_escapes_uploaded_text():
    title, blocks = report.build(_report_input())
    page = report.to_html(title, blocks)
    assert page.startswith("<!doctype html>") and "<script" not in page.lower()
    assert "&lt;b&gt;P1&lt;/b&gt;" in page and "Set &lt;A&gt;.pdf" in page and "Clinic &amp; Co" in page
    assert 'class="status bad"' in page and 'class="status ok"' in page
    assert "prefers-color-scheme: dark" in page and "@media print" in page


def test_text_kind():
    s = _sheet("s0", "P1")
    assert report.text_kind(s, None) == "Not checked"
    assert report.text_kind(s, report.SheetText(500, 450)).startswith("Outlined SHX")
    assert report.text_kind(s, report.SheetText(8, 0)).startswith("Mostly outlined")
    assert report.text_kind(_sheet("s1", None, raster=True, vector=False), None) == "None (image only)"


def test_workbook_tabs_and_text_safety():
    inp = _report_input()
    data = workbook.to_xlsx(inp.comparison, inp.lines, "Clinic", "=HYPERLINK(\"x\")")
    wb = load_workbook(io.BytesIO(data))
    assert wb.sheetnames == ["Summary", "Comparison", "Manual lines", "Correction effort"]
    summary = wb["Summary"]
    assert summary["A2"].value == 'Manual takeoff: =HYPERLINK("x")' and summary["A2"].data_type == "s"
    rows = list(wb["Comparison"].iter_rows(values_only=True))
    assert rows[0][:11] == ("Category", "System", "Size", "Item", "Existing", "Unit", "Takeoff", "Manual", "Difference",
                            "Difference %", "Status")
    statuses = {r[10] for r in rows[1:]}
    assert {"Match", "Over", "Only in manual", "Only in takeoff"} <= statuses
    assert rows[0][11:13] == ("Takeoff sheets", "Takeoff material")
    lines = list(wb["Manual lines"].iter_rows(values_only=True))
    assert lines[4][10] == "No" and "Insulation" in lines[4][11]
    effort = list(wb["Correction effort"].iter_rows(values_only=True))
    assert effort[4][:3] == ("P1", 2, 1) and effort[-1][0] == "Total"


def test_report_status_of_a_riser_diagram_is_not_a_manual_takeoff():
    riser = _sheet("s7", "P2.1", vector=False, status="skipped", sheet_type="riser", scale=None)
    assert report._status_text(riser) == "Riser diagram, counted from the plans"
    sparse = _sheet("s8", "P3.0", vector=False, status="skipped", scale=None)
    assert report._status_text(sparse) == "Manual takeoff only"
    assert report._status_text(_sheet("s9", "G0.0", status="skipped", included=False)) == "Listed, not analyzed"


def test_row_labels_lower_case_the_type_after_a_size():
    """'1/2" tee' reads like '1/2" 90° elbow'; acronyms and system names keep their case."""
    assert compare.row_label("fitting", None, "tee", 0.5, False) == '1/2" tee'
    assert compare.row_label("fitting", None, "elbow_90", 0.5, False) == '1/2" 90° elbow'
    assert compare.row_label("fitting", "SAN", "wye", 4.0, False) == '4" wye — Sanitary / Waste'
    assert compare.row_label("fitting", None, "pt_port", 0.5, False) == '1/2" P/T port'
    assert compare.row_label("fitting", None, "tee", None, False) == "Tee"
    assert compare.row_label("valve", None, None, 0.5, False) == '1/2" valve'
    assert compare.row_label("valve", None, None, None, False) == "Valve, no size"
    assert compare.row_label("fitting", None, "tee", None, True) == "Existing tee"
    assert compare.row_label("pipe", "SAN", None, None, True) == "Existing Sanitary / Waste, no size"
    assert compare.row_label("pipe", None, None, None, True) == "Existing pipe, no system, no size"
    for label in (compare.row_label("fitting", None, code, 2.0, False) for code in
                  ("tee", "wye", "cross", "reducer", "union", "strainer", "coupling", "cap")):
        assert re.fullmatch(r'2" [a-z].*', label), label


# =========================================================================== single-storey vertical pipe

def _with_vertical():
    from app.takeoff import vertical_drops

    vert = line("pipe", 12.0, system="CW", size=0.5, item="riser").model_copy(
        update={"basis": "P1.1 riser diagram: overhead piping 10'-0\" to LV supply 1'-9\", 8.25 LF"})
    elbow = line("fitting", 2, system="SAN", item="elbow_90", size=2.0).model_copy(
        update={"basis": vertical_drops.FITTING_BASIS})
    vtr = line("fitting", 1, system="VENT", item="vtr", size=3.0)
    return takeoff([line("pipe", 40.0, system="CW", size=0.5), vert, elbow, vtr])


@pytest.mark.parametrize("text, compared", [
    ('1/2" CW', False), ('1/2" DROP EAR 90', False), ('2" RISER CLAMP', False),
    ('1/2" CW VERTICAL', True), ('4" CI STACK', True), ('3" VTR', True)])
def test_riser_diagram_lines_are_compared_only_when_the_manual_lists_vertical_pipe(text, compared):
    c = run([ml("pipe", 40, system="CW", size=0.5, text=text)], _with_vertical())
    rows = by_key(c)
    assert rows["pipe|CW||0.5|N"].ours == (52.0 if compared else 40.0)
    assert any("vtr" in k for k in rows) == compared
    # what is left out is said in "How lines are matched", not silently dropped
    note = next((n for n in c.notes if n.startswith("Lines read from the riser diagrams")), None)
    assert (note is None) == compared
    if note:
        assert "12.0 LF of vertical pipe and 3 fittings and VTRs" in note
    # ... and as numbers, for the summary cards
    assert (c.left_out_vertical_ft, c.left_out_vertical_items) == ((0.0, 0) if compared else (12.0, 3))


def test_computed_couplings_left_out_are_noted():
    cpl = line("fitting", 7, system="SAN", item="coupling", size=4.0).model_copy(
        update={"basis": "7 for 130.00 LF of pipe at 1 per 20 LF, rounded up (Plastic rule)"})
    tk = takeoff([line("pipe", 130.0, system="SAN", size=4.0), cpl])
    c = run([ml("pipe", 130, system="SAN", size=4.0)], tk)
    assert not any("coupling" in k for k in by_key(c))
    assert any(n.startswith("Couplings are not compared") and "7 couplings" in n for n in c.notes)
    assert c.left_out_couplings == 7
    c = run([ml("pipe", 130, system="SAN", size=4.0), ml("fitting", 6, system="SAN", size=4.0, item="coupling", row=3)], tk)
    assert any("coupling" in k for k in by_key(c)) and not any(n.startswith("Couplings are not") for n in c.notes)
