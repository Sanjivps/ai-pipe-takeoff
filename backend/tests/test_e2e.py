"""End-to-end tests: the REAL pipeline behind the HTTP API, scored against ground truth.

Every generated variant (tests/fixtures/generated/*.pdf) is uploaded through FastAPI's
TestClient into an isolated DATA_DIR with the vision LLM disabled; the analysis job runs
the real modules (pdf_extract -> sheet_meta -> legend -> scale_views / labels / fixtures /
pipe_network -> persistence). Results are read back through the API and compared with the
generator's ``*.truth.json`` (see tests/e2e_helpers.py for the matching rules).

Thresholds (same as the pipe engine's own eval, but measured with the DETECTED scale):
total LF within 3 %, >= 95 % of LF on the right system, >= 90 % on the right size,
fitting counts per type within 10 %, fixtures >= 95 % precision / recall.
"""
from __future__ import annotations

import csv
import io
import math
import os
import re
from collections import Counter
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app import jobs, systems
from app.main import create_app
from app.schemas import TakeoffLine
from app.takeoff.vertical_drops import is_drop_line
from app.pipeline.ocr_text import WARN_OCR_USED
from app.pipeline.orchestrator import NO_SCALE_WARNING, RASTER_WARNING
from app.takeoff.compute import needs_review
import pdf_testkit as kit
from e2e_helpers import (
    GENERATED,
    RASTER_VARIANTS,
    VECTOR_VARIANTS,
    DocRun,
    load_truth,
    overlay_hits,
    run_document,
    score_document,
    wait_job,
)

#: Every vector variant is read whole: plan_shx's stroked SHX text and plan_outlined's glyph
#: outlines with OCR.
FULLY_READABLE = list(VECTOR_VARIANTS)
#: Variants read with OCR take minutes on a 2-CPU machine: their tests are marked slow. `make ci`
#: runs them; GitHub Actions leaves them out (its accuracy job measures the same sets).
OCR_VARIANTS = {"plan_outlined", "set_extended_outlined", "plan_shx"}


def _params(names) -> list:
    return [pytest.param(n, marks=pytest.mark.slow) if n in OCR_VARIANTS else n for n in names]

pytestmark = pytest.mark.filterwarnings("ignore::ResourceWarning")


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    data = tmp_path_factory.mktemp("e2e-data")
    env = {
        "DATA_DIR": str(data),
        "DATABASE_URL": f"sqlite:///{data}/app.db",
        "LLM_DISABLED": "1",
        "ANTHROPIC_API_KEY": "",
        "FRONTEND_DIST": str(data / "no-dist"),
    }
    with pytest.MonkeyPatch.context() as mp:
        for k, v in env.items():
            mp.setenv(k, v)
        with TestClient(create_app()) as c:
            yield c
        jobs.wait_all(30)
        jobs.shutdown(wait=True)


_RUNS: dict[str, DocRun] = {}


@pytest.fixture(scope="module")
def runs(client):
    """Analyze each variant once per module (lazily)."""

    def get(name: str) -> DocRun:
        if name not in _RUNS:
            _RUNS[name] = run_document(client, GENERATED / f"{name}.pdf", name)
        return _RUNS[name]

    yield get
    _RUNS.clear()


def _check_job(run: DocRun) -> None:
    assert run.job["status"] == "done", run.job
    assert run.job["progress"] == 1.0
    assert run.job["message"].startswith("Analysis finished: "), run.job["message"]
    assert "pipe run" not in run.job["message"] and "Done" not in run.job["message"]
    for msg in run.messages:  # human-friendly progress: no internals leak to the UI
        assert "segments" not in msg and "Traceback" not in msg and "_" not in msg, msg


# ================================================================== sheets & jobs

@pytest.mark.parametrize("name", _params(FULLY_READABLE))
def test_sheet_metadata(runs, name):
    run = runs(name)
    _check_job(run)
    score = score_document(run)
    for m in score.sheets:
        assert m["number_ok"] and m["title_ok"] and m["type_ok"], (m["sheet"], m["detected"])
    analyzed = {s["sheet_number"]: s["status"] for s in run.sheets}
    truth = load_truth(name)
    for tp in truth["pages"]:
        if any(v.get("counted") for v in tp["views"]):
            assert analyzed[tp["sheet_number"]] == "ready", tp["sheet_number"]


def test_set_basic_skips_non_plan_sheets_with_reason(runs):
    run = runs("set_basic")
    by_number = {s["sheet_number"]: s for s in run.sheets}
    for number in ("G0.0", "MP1.0", "P2.0"):
        s = by_number[number]
        assert s["status"] == "skipped" and not s["included"]
        assert any(w.startswith("Not analyzed automatically") for w in s["warnings"])
    # the cover, legend and schedule sheets were skipped on purpose: not "4 of 7 analyzed"
    # its LF is the takeoff's (plan pipe plus the vertical pipe read from the riser diagrams)
    lf = f"{round(run.takeoff['summary']['total_pipe_ft']):,} LF of pipe"
    assert run.job["message"].startswith("Analysis finished: 7 sheets (4 with piping), " + lf), run.job["message"]
    assert " LF of pipe, " in run.job["message"] and run.job["message"].endswith(" fixtures.")
    # the takeoff's figures, as the project header shows them, not every detected fitting
    summary = run.takeoff["summary"]
    from_risers = sum(line["quantity"] for line in run.takeoff["lines"]
                      if line["category"] == "fitting" and is_drop_line(TakeoffLine(**line)))
    assert from_risers > 0  # riser-only fittings and the VTR read from the isometric diagrams
    assert (summary["fittings"] - from_risers, summary["fixtures"]) == (124, 47)
    assert run.job["message"].endswith(f", {summary['fittings']} fittings and {summary['fixtures']} fixtures."), \
        run.job["message"]


def _review_by_sheet(takeoff: dict) -> dict[str, int]:
    """The takeoff warning's per-sheet numbers: "N items still need review (P1.0A: 3, ...)"."""
    for w in takeoff["warnings"]:
        m = re.match(r"[\d,]+ items? still needs? review \((.+?)\)\. ", w)
        if m:
            return {label: int(n.replace(",", "")) for label, n in
                    (part.rsplit(": ", 1) for part in m.group(1).split(", "))}
    return {}


@pytest.mark.parametrize("name, expected", [
    # P2.0 says 'PIPE SIZES SHOWN ARE MINIMUM': the 5 P1.0A branches drawn larger than
    # scheduled are not schedule mismatches (25 before the minimum rule). P1.0A: 19 inferred
    # branch sizes, 1 schedule mismatch and the drop a DOWN WALL keyed note gives (confidence
    # 0.5: its vertical pipe is counted, so it is an item to review)
    ("set_basic", {"P1.0A": 21, "P1.0B": 0, "M1.0": 0}),
    ("set_extended", {"P1.2": 0}),
])
def test_sheet_needs_review_count_matches_the_takeoff(runs, name, expected):
    """Each sheet's ``counts.needs_review`` is the takeoff's number for that sheet (flagged
    items the takeoff counts), in the sheet list and the sheet detail alike; the included
    sheets add up to ``summary.items_to_review`` (the approve dialog and the Excel review
    notes use that total)."""
    run = runs(name)
    by_number = {s["sheet_number"]: s for s in run.sheets}
    for number, n in expected.items():
        assert by_number[number]["counts"]["needs_review"] == n, number
    per_sheet = _review_by_sheet(run.takeoff)
    included = [s for s in run.sheets if s["included"]]
    for sheet in run.sheets:
        detail = run.details[sheet["id"]]
        assert sheet["counts"]["needs_review"] == detail["sheet"]["counts"]["needs_review"], sheet["sheet_number"]
        # never more than every flagged item on the sheet (the drawing's amber marks)
        flagged = sum(
            needs_review(kind, SimpleNamespace(**item))
            for kind, key in (("pipe", "pipes"), ("fitting", "fittings"), ("fixture", "fixtures"))
            for item in detail[key]
        )
        assert sheet["counts"]["needs_review"] <= flagged
    for sheet in included:
        assert sheet["counts"]["needs_review"] == per_sheet.get(sheet["sheet_number"], 0), sheet["sheet_number"]
    assert sum(s["counts"]["needs_review"] for s in included) == run.takeoff["summary"]["items_to_review"]


def test_set_basic_is_fast(runs):
    assert runs("set_basic").seconds < 20.0


# ======================================================================== pipes

@pytest.mark.parametrize("name", _params(FULLY_READABLE))
def test_pipe_accuracy_with_detected_scale(runs, name):
    t = score_document(runs(name)).totals
    assert abs(t["lf_err"]) <= 0.03, t
    assert t["recall"] >= 0.97, t
    assert t["sys_acc"] >= 0.95, t
    assert t["size_acc"] >= 0.90, t
    assert t["fp_ratio"] <= 0.03, t


@pytest.mark.parametrize("name", _params(FULLY_READABLE))
def test_scale_detected_or_flagged(runs, name):
    score = score_document(runs(name))
    assert score.totals["scale_unresolved"] == []
    assert score.totals["scale_ok"] == score.totals["scale_views"], [m["scale"] for m in score.sheets if "scale" in m]


@pytest.mark.parametrize("name", _params(["plan_halfsize", "plan_outlined"]))
def test_half_size_print_is_measured_and_flagged(runs, name):
    run = runs(name)
    sheet = run.sheets[0]
    assert sheet["scale"]["source"] == "measured"
    assert sheet["scale"]["pts_per_ft"] == pytest.approx(9.0, rel=0.015)
    assert "half-size" in (sheet["scale"]["warning"] or "") and sheet["scale"]["warning"] in sheet["warnings"]


@pytest.mark.slow
def test_text_drawn_as_outlines_is_read_back(runs):
    """plan_outlined ("Print to PDF": every glyph a filled outline, no text layer) is read
    with OCR and analyzed like its text-layer twin plan_halfsize; the sheet says so."""
    run = runs("plan_outlined")
    _check_job(run)
    assert "Reading the text on sheet 1 of 1" in run.messages
    sheet = run.sheets[0]
    assert WARN_OCR_USED in sheet["warnings"]
    twin = runs("plan_halfsize").sheets[0]
    for key in ("sheet_number", "title", "discipline", "sheet_type"):
        assert sheet[key] == twin[key], key
    assert sheet["counts"] == twin["counts"]


@pytest.mark.slow
def test_text_drawn_as_strokes_is_read_back(runs):
    """plan_shx (title block, scale note, tags and dimensions drawn as single-stroke SHX
    linework, no text layer for them) is read with OCR (``stroke_text``) and analyzed like
    its text-layer twin plan_layers: the scale comes from the scale note, no calibration."""
    run = runs("plan_shx")
    _check_job(run)
    assert "Reading the text on sheet 1 of 1" in run.messages
    sheet = run.sheets[0]
    assert WARN_OCR_USED in sheet["warnings"] and NO_SCALE_WARNING not in sheet["warnings"]
    assert sheet["scale"]["source"] == "text" and sheet["scale"]["pts_per_ft"] == pytest.approx(18.0)
    twin = runs("plan_layers").sheets[0]
    for key in ("sheet_number", "title", "discipline", "sheet_type"):
        assert sheet[key] == twin[key], key
    assert sheet["counts"] == twin["counts"]


# ===================================================================== fittings

@pytest.mark.parametrize("name", _params(VECTOR_VARIANTS))
def test_fitting_counts(runs, name):
    t = score_document(runs(name)).totals
    truth, det = Counter(t["truth_fittings"]), Counter(t["det_fittings"])
    assert abs(sum(det.values()) - sum(truth.values())) <= 0.1 * sum(truth.values()), (det, truth)
    for k in truth | det:
        assert abs(det[k] - truth[k]) <= max(1, 0.1 * truth[k]), (k, det[k], truth[k])


def test_existing_fittings_are_flagged(runs):
    score = score_document(runs("set_basic"))
    truth = sum(m.get("truth_fittings_existing", 0) for m in score.sheets)
    det = sum(m.get("det_fittings_existing", 0) for m in score.sheets)
    assert truth > 0 and det == truth


# ===================================================================== fixtures

@pytest.mark.parametrize("name", _params(FULLY_READABLE))
def test_fixture_precision_recall(runs, name):
    t = score_document(runs(name)).totals
    assert t["fixture_precision"] >= 0.95 and t["fixture_recall"] >= 0.95, t


def test_fixtures_in_riser_views_are_not_counted(runs):
    run = runs("set_basic")
    p11 = next(s for s in run.sheets if s["sheet_number"] == "P1.1")
    riser_ids = {v["id"] for v in p11["views"] if v["kind"] == "riser"}
    assert riser_ids, p11["views"]
    assert not any(f["view_id"] in riser_ids for f in run.details[p11["id"]]["fixtures"])


# ====================================================================== takeoff

def test_takeoff_totals_match_truth(runs):
    run = runs("set_basic")
    tk = score_document(run).takeoff
    assert abs(tk["lf_err"]) <= 0.03, tk
    for system, lf in tk["truth_by_system"].items():
        assert tk["takeoff_by_system"].get(system, 0.0) == pytest.approx(lf, rel=0.03), system
    truth_fx, det_fx = Counter(tk["truth_fixtures"]), Counter(tk["takeoff_fixtures"])
    assert sum(det_fx.values()) == pytest.approx(sum(truth_fx.values()), rel=0.05)
    for k in truth_fx:
        assert abs(det_fx[k] - truth_fx[k]) <= max(1, 0.1 * truth_fx[k]), k
    assert abs(tk["takeoff_fittings"] - tk["truth_fittings_new"]) <= 0.1 * tk["truth_fittings_new"]
    assert any("existing pipe" in w and "not included" in w for w in tk["warnings"])

    # including existing adds exactly the existing truth LF
    truth = load_truth("set_basic")
    existing = sum(p["length_ft"] for tp in truth["pages"] for p in tp["pipes"] if p["counted"] and p["existing"])
    with_existing = run.takeoff_with_existing["summary"]["total_pipe_ft"]
    assert with_existing - run.takeoff["summary"]["total_pipe_ft"] == pytest.approx(existing, rel=0.03)


_FAMILY = {"CI_NOHUB": "Cast Iron", "PVC_SCH40": "PVC", "CU_L": "Copper", "STEEL_SCH40": "Steel"}
_BASIS_RE = re.compile(r"^(\d+) for ([\d,.]+) LF of (?:vertical )?pipe(?: \(([\d,.]+) plan \+ ([\d,.]+) vertical\))? "
                       r"at 1 per (\d+(?:\.\d+)?) LF, rounded up(?: \+ (\d+) for (?:a )?fitting ends?)? \((.+) rule\)$")


@pytest.mark.parametrize("name", _params(["set_extended", "set_extended_outlined"]))
def test_couplings_match_the_extended_truth_row_by_row(runs, name):
    """Every material / system / size coupling row of the extended set equals the truth, and
    each line's basis states the rule it applied: ceil(LF / stick) + one per fitting end
    (no-hub only), the numbers adding up to the line's quantity. (The LF itself is the pipe
    engine's: a few tenths of a foot off the truth on some rows without changing a stick.)"""
    run = runs(name)
    truth = load_truth(name)["extended"]["couplings"]
    want = {(_FAMILY[r["material"]], r["system"], float(r["size_in"])): r for r in truth["rows"]}
    got = {}
    for line in run.takeoff["lines"]:
        if line["item_type"] != "coupling":
            continue
        family = next(f for f in _FAMILY.values() if f.upper() in (line["material"] or "").upper())
        key = (family, line["system"], float(line["size_in"] or 0))
        assert key not in got, key
        got[key] = line
    assert {k: int(v["quantity"]) for k, v in got.items()} == {k: r["couplings"] for k, r in want.items()}
    for key, line in got.items():
        m = _BASIS_RE.match(line["basis"])
        assert m, line["basis"]
        sticks, lf, stick, ends = int(m[1]), float(m[2].replace(",", "")), float(m[5]), int(m[6] or 0)
        row = want[key]
        assert (sticks, ends, stick) == (row["sticks"], row["fitting_ends"], row["stick_ft"]), (key, line["basis"])
        assert sticks == math.ceil(round(lf / stick, 6)) and sticks + ends == int(line["quantity"])
        assert (m[6] is not None) == (key[0] == "Cast Iron"), line["basis"]  # fitting ends: no-hub only


def test_project_stats_split_new_and_existing(client, runs):
    run = runs("set_basic")
    stats = client.get(f"/api/projects/{run.project_id}").json()["stats"]
    # measured plan pipe; with the vertical pipe read from the riser diagrams, the takeoff's total
    assert stats["total_pipe_ft"] + stats["vertical_pipe_ft"] == pytest.approx(run.takeoff["summary"]["total_pipe_ft"],
                                                                           rel=1e-3)
    assert stats["vertical_pipe_ft"] > 0
    assert stats["existing_pipe_ft"] > 0
    assert stats["sheets"] == 7 and stats["sheets_analyzed"] == 4


def test_project_measured_pipe_is_the_takeoff_total(client, runs):
    """The project list and header show the Takeoff tab's measured pipe, to the hundredth."""
    run = runs("set_basic")
    takeoff = client.get(f"/api/projects/{run.project_id}/takeoff").json()
    vertical = round(sum(ln["quantity"] for ln in takeoff["lines"] if ln["item_type"] == "riser"), 2)
    detail = client.get(f"/api/projects/{run.project_id}").json()["stats"]
    listed = next(p for p in client.get("/api/projects").json() if p["id"] == run.project_id)["stats"]
    for stats in (detail, listed):
        assert stats["measured_pipe_ft"] == takeoff["summary"]["total_pipe_ft"]
        assert stats["vertical_pipe_ft"] == vertical
        assert stats["analyzing"] is False
        # the live open-item count the header and list read for "Approved, review open"
        assert stats["items_to_review"] == takeoff["summary"]["items_to_review"]
    flagged = [w for w in takeoff["warnings"] if "need review" in w or "needs review" in w]
    if takeoff["summary"]["items_to_review"]:
        assert flagged and flagged[0].startswith(f"{takeoff['summary']['items_to_review']:,} ")


def test_by_sheet_quantities_add_up(runs):
    tk = runs("set_basic").takeoff
    for line in tk["lines"]:
        assert sum(line["by_sheet"].values()) == pytest.approx(line["quantity"], abs=0.02), line["description"]
        assert set(line["by_sheet"]) <= set(line["sheets"])  # hangers: a sheet may round to 0
        if line["category"] != "hanger":
            assert sorted(line["by_sheet"]) == sorted(line["sheets"])
    assert all(line["tag"] for line in tk["lines"] if line["category"] == "fixture")


# ====================================================================== exports

def test_exports_are_valid(client, runs):
    run = runs("set_basic")
    pid = run.project_id

    r = client.get(f"/api/projects/{pid}/export.csv")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    text = r.content.decode("utf-8-sig")
    assert text.startswith("# E2E set_basic") and "# Status: DRAFT" in text  # project + approval stamp
    rows = list(csv.DictReader(line for line in io.StringIO(text) if not line.startswith("#")))
    assert len(rows) == len(run.takeoff["lines"])
    pipe_lf = sum(float(row["Quantity"]) for row in rows if row["Category"] == "Pipe")
    assert pipe_lf == pytest.approx(run.takeoff["summary"]["total_pipe_ft"], abs=0.1)

    r = client.get(f"/api/projects/{pid}/export.xlsx")
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Summary", "Pipe", "Fittings", "Valves & Specialties", "Fixtures", "Hangers", "By Sheet", "Sheets", "Items"]
    by_sheet = [row for row in wb["By Sheet"].iter_rows(min_row=2, values_only=True) if row[0]]
    assert {row[0] for row in by_sheet} == {"P1.0A", "P1.0B", "P1.1", "M1.0"}
    pipe_rows = sum(row[7] for row in by_sheet if row[2] == "Pipe")
    assert pipe_rows == pytest.approx(run.takeoff["summary"]["total_pipe_ft"], abs=0.1)
    # Items tab: every counted drawing item; pipe rows add up to the measured pipe
    items_ws = wb["Items"]
    head = [c.value for c in items_ws[1]]
    items = [dict(zip(head, row)) for row in items_ws.iter_rows(min_row=2, values_only=True) if row[head.index("Item ID")]]
    item_lf = sum(i["Quantity"] for i in items if i["Category"] == "Pipe")
    vertical = sum(line["quantity"] for line in run.takeoff["lines"] if line["item_type"] == "riser")
    assert item_lf == pytest.approx(run.takeoff["summary"]["total_pipe_ft"] - vertical, abs=0.1)  # no item: worked out
    assert sum(1 for i in items if i["Category"] == "Fitting") == run.takeoff["summary"]["fittings"]
    assert sum(1 for i in items if i["Category"] == "Fixture") == run.takeoff["summary"]["fixtures"]
    assert {i["Sheet"] for i in items} <= {"P1.0A", "P1.0B", "P1.1", "M1.0"}

    r = client.get(f"/api/projects/{pid}/export.pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF-")
    with kit.Document(r.content) as marked:
        texts = [marked[i].get_text() for i in range(marked.page_count)]
    # summary page(s) + one marked page per analyzed sheet carrying items
    for number in ("P1.0A", "P1.0B", "P1.1", "M1.0"):
        assert any(f"{number} — " in t for t in texts), number


@pytest.mark.parametrize("include_existing", [False, True])
def test_marked_pdf_page_counts_match_the_takeoff(client, runs, include_existing):
    """Each marked page's footer counts exactly what the takeoff counts for that sheet."""
    import re

    run = runs("set_basic")
    q = f"?include_existing={'true' if include_existing else 'false'}"
    tk = client.get(f"/api/projects/{run.project_id}/takeoff{q}").json()
    fittings: Counter = Counter()
    pipe_ft: Counter = Counter()
    for line in tk["lines"]:
        if line.get("basis") and line.get("item_type") in ("coupling", "riser"):
            continue  # computed couplings / vertical pipe: not drawn items, not in the page footers
        if is_drop_line(TakeoffLine(**line)):
            continue  # riser-only fittings and VTRs: drawn in the riser diagrams, which the footers leave out
        for label, qty in line["by_sheet"].items():
            if line["category"] == "fitting":
                fittings[label] += qty
            elif line["category"] == "pipe":
                pipe_ft[label] += qty
    r = client.get(f"/api/projects/{run.project_id}/export.pdf{q}")
    with kit.Document(r.content) as marked:
        texts = [marked[i].get_text() for i in range(marked.page_count)]
    seen = set()
    for text in texts:
        m = re.search(r"(\S+) — [^\n|]*\|\s+Pipe ([\d,.]+) LF[^|]*\|\s+Fittings ([\d,]+)", text)
        if not m:
            continue
        label = m.group(1)
        seen.add(label)
        assert int(m.group(3).replace(",", "")) == fittings[label], (label, include_existing)
        assert float(m.group(2).replace(",", "")) == pytest.approx(pipe_ft[label], abs=0.11), label
    assert {"P1.0A", "P1.0B", "P1.1", "M1.0"} <= seen


def test_scaled_riser_pipe_is_not_added_to_plan_lf(client):
    """A riser view that carries a scale note repeats the plans: its pipe is not counted."""
    run = run_document(client, GENERATED / "set_basic.pdf", "set_basic riser scale")
    try:
        p11 = next(s for s in run.sheets if s["sheet_number"] == "P1.1")
        riser = next(v for v in p11["views"] if v["kind"] == "riser")
        before = run.takeoff["summary"]
        r = client.post(f"/api/sheets/{p11['id']}/scale", json={"view_id": riser["id"], "preset": '1/2" = 1\'-0"'})
        assert r.status_code == 200
        after = client.get(f"/api/projects/{run.project_id}/takeoff").json()
        assert after["summary"]["total_pipe_ft"] == pytest.approx(before["total_pipe_ft"], abs=0.01)
        assert after["summary"]["fittings"] == before["fittings"]
        assert any(w.startswith("P1.1: ") and "riser or detail views are not counted" in w for w in after["warnings"])
    finally:
        client.delete(f"/api/projects/{run.project_id}")


@pytest.mark.parametrize("name", ["plan_rotated", "set_basic"])
def test_marked_pdf_overlays_land_on_the_pipes(client, runs, name):
    """Overlay ink of the right system color sits on the truth pipe centrelines (incl. /Rotate 90)."""
    run = runs(name)
    r = client.get(f"/api/projects/{run.project_id}/export.pdf")
    truth = load_truth(name)
    colors = {code: s.color for code, s in systems.SYSTEMS.items()}
    with kit.Document(r.content) as marked:
        n = marked.page_count
        footers = [marked[i].get_text() for i in range(n)]
    tp = next(p for p in truth["pages"] if p["sheet_number"] == "P1.0A")
    page_no = next(i for i in range(n) if "P1.0A — " in footers[i] and i > 0)
    if name == "plan_rotated":
        with kit.Document(r.content) as marked:
            assert marked[page_no].rotation == 90
    hits, samples = overlay_hits(r.content, page_no, tp, colors)
    assert samples > 50 and hits / samples >= 0.95, (hits, samples)


# ================================================================= review loop

def test_reanalyze_with_real_pipeline_is_stable(client, runs):
    run = runs("set_basic")
    sheet = next(s for s in run.sheets if s["sheet_number"] == "P1.0A")
    before = run.details[sheet["id"]]
    job = client.post(f"/api/sheets/{sheet['id']}/reanalyze", json={"keep_reviewed": True}).json()
    done = wait_job(client, job["id"])
    assert done["status"] == "done" and done["message"].startswith("Re-analyzed P1.0A"), done
    after = client.get(f"/api/sheets/{sheet['id']}").json()
    assert len(after["pipes"]) == len(before["pipes"])
    assert len(after["fittings"]) == len(before["fittings"])
    assert len(after["fixtures"]) == len(before["fixtures"])
    assert after["sheet"]["status"] == "ready"
    # the message counts what the viewer's Fittings tab lists, with the takeoff's own count beside
    n = len(after["fittings"])
    assert f", {n} fittings" in done["message"], done["message"]
    risers = sum(1 for f in after["fittings"] if f["type"] == "riser")
    if risers:
        assert re.search(rf"{n} fittings \(\d+ in the takeoff\)", done["message"]), done["message"]


def test_style_override_reanalysis(client, runs):
    """Estimator marks the dashed pen as 'not a pipe' -> its runs disappear; clearing restores them."""
    run = runs("plan_samestyle")
    sid = run.sheets[0]["id"]
    stats = run.details[sid]["style_stats"]
    vent = next(x["style"] for x in stats if x["classification"] == "VENT")
    n_before = len(run.details[sid]["pipes"])
    n_vent = sum(1 for p in run.details[sid]["pipes"] if p["style"] == vent)
    assert n_vent > 0
    job = client.post(f"/api/sheets/{sid}/reanalyze", json={"style_overrides": {vent: None}}).json()
    assert wait_job(client, job["id"])["status"] == "done"
    after = client.get(f"/api/sheets/{sid}").json()
    assert not any(p["style"] == vent for p in after["pipes"]) and len(after["pipes"]) < n_before
    # the viewer keeps a style the estimator changed in its short list, marked as edited
    marks = {x["style"]: x.get("overridden") for x in after["style_stats"]}
    assert marks[vent] == "sheet" and sum(1 for v in marks.values() if v) == 1
    job = client.post(f"/api/sheets/{sid}/reanalyze", json={"style_overrides": {vent: ""}}).json()
    assert wait_job(client, job["id"])["status"] == "done"
    cleared = client.get(f"/api/sheets/{sid}").json()
    assert len(cleared["pipes"]) == n_before
    assert not any(x.get("overridden") for x in cleared["style_stats"])


def test_count_by_example_with_real_matcher(client, runs):
    run = runs("plan_layers")
    sheet = run.sheets[0]
    wcs = [f for f in run.details[sheet["id"]]["fixtures"] if f["type"] == "water_closet"]
    for f in wcs:  # forget the detected ones; count them again from one example
        assert client.delete(f"/api/fixtures/{f['id']}").status_code == 204
    r = client.post(f"/api/sheets/{sheet['id']}/fixtures/find-similar",
                    json={"bbox": wcs[0]["bbox"], "type": "water_closet", "tag": "WC"})
    assert r.status_code == 200, r.text
    assert len(r.json()["created"]) >= len(wcs) - 1


def test_count_by_example_does_not_recount_fixtures_detected_at_their_tag(client):
    """On set_basic P1.0A two water closets and every lavatory are detected at their tag;
    boxing a symbol must not add them a second time."""
    run = run_document(client, GENERATED / "set_basic.pdf", "set_basic count-by-example")
    try:
        sid = next(s["id"] for s in run.sheets if s["sheet_number"] == "P1.0A")
        truth = next(p for p in load_truth("set_basic")["pages"] if p.get("sheet_number") == "P1.0A")

        def count(ftype: str) -> int:
            return sum(1 for f in client.get(f"/api/sheets/{sid}").json()["fixtures"] if f["type"] == ftype)

        wc = next(f for f in truth["fixtures"] if f["type"] == "water_closet")
        r = client.post(f"/api/sheets/{sid}/fixtures/find-similar",
                        json={"bbox": wc["bbox"], "type": "water_closet", "tag": "WC", "scope": "sheet"})
        assert r.status_code == 200, r.text
        assert count("water_closet") == sum(1 for f in truth["fixtures"] if f["type"] == "water_closet") == 5
        lv = next(f for f in truth["fixtures"] if f["type"] == "lavatory")
        r = client.post(f"/api/sheets/{sid}/fixtures/find-similar",
                        json={"bbox": lv["bbox"], "type": "lavatory", "tag": "LV", "scope": "project"})
        ewc = [f["bbox"] for f in truth["fixtures"] if f["type"] == "drinking_fountain"]
        lavs = [f for f in client.get(f"/api/sheets/{sid}").json()["fixtures"] if f["type"] == "lavatory"]
        # the electric water cooler looks like a lavatory to the matcher: that one is a separate (known) miss
        lavs = [f for f in lavs if not any(abs(f["bbox"][0] - b[0]) < 2 and abs(f["bbox"][1] - b[1]) < 2 for b in ewc)]
        assert len(lavs) == 4
    finally:
        client.delete(f"/api/projects/{run.project_id}")


# ======================================================================= raster

@pytest.mark.slow
def test_raster_set_is_traced_and_flagged_for_review(client, runs):
    """The scanned set (170 dpi, half-size) is traced from the images: plans are analyzed,
    every detection is flagged for review, and the manual tools still work on the scans."""
    from app.pipeline.raster_extract import CONFIDENCE_CAP, WARN_RASTER_TRACED

    if "set_raster" not in _RUNS:  # OCR of 7 scanned sheets: allow for a busy machine
        _RUNS["set_raster"] = run_document(client, GENERATED / "set_raster.pdf", "set_raster", timeout=1800)
    run = runs("set_raster")
    _check_job(run)
    assert "4 scanned sheets were traced from the image. Check the pipe sizes and lengths." in run.job["message"]
    docs = client.get(f"/api/projects/{run.project_id}/documents").json()
    assert docs[0]["kind"] == "raster" and docs[0]["status"] == "ready"
    assert len(run.sheets) == 7 and all(s["is_raster"] for s in run.sheets)
    numbers = {s["sheet_number"] for s in run.sheets}
    assert {"P1.0A", "P1.0B", "P1.1", "M1.0"} <= numbers  # title blocks read by OCR
    for s in run.sheets:
        thumb = client.get(s["thumb_url"])
        assert thumb.status_code == 200 and thumb.content.startswith(b"\x89PNG")
        if s["sheet_number"] in ("P1.0A", "P1.0B", "P1.1", "M1.0"):
            assert s["status"] == "ready" and s["has_vector"] and WARN_RASTER_TRACED in s["warnings"]
            assert RASTER_WARNING not in s["warnings"]
            detail = run.details[s["id"]]
            items = detail["pipes"] + detail["fixtures"]
            assert items and all(i["confidence"] <= CONFIDENCE_CAP for i in items)
    # the card chips are the takeoff's per-sheet review numbers (riser views and repeat
    # items are shown, not counted), adding up to the takeoff's total
    per_sheet = _review_by_sheet(run.takeoff)
    included = [s for s in run.sheets if s["included"]]
    assert per_sheet and {s["sheet_number"]: s["counts"]["needs_review"] for s in included if s["counts"]["needs_review"]} \
        == per_sheet
    assert sum(s["counts"]["needs_review"] for s in included) == run.takeoff["summary"]["items_to_review"]
    t = score_document(run).totals
    # measured on the synthetic scan; see docs/ACCURACY.md (scale: half-size notes are flagged)
    assert t["recall"] >= 0.85 and t["sys_acc"] >= 0.8 and t["size_acc"] >= 0.6, t
    assert t["fixture_precision"] >= 0.8 and t["fixture_recall"] >= 0.7, t
    # walls, grid lines, ducts and outlines are set aside as background, not traced as pipe
    assert abs(t["lf_err"]) <= 0.25, t

    # manual takeoff still works on a scan: calibrate + draw a pipe
    s = next(x for x in run.sheets if x["sheet_number"] == "P1.0A")
    assert client.post(f"/api/sheets/{s['id']}/scale", json={"preset": '1/8" = 1\'-0"'}).status_code == 200
    pipe = client.post(f"/api/sheets/{s['id']}/pipes",
                       json={"points": [[100, 100], [190, 100]], "system": "SAN", "size_in": 4}).json()
    assert pipe["length_ft"] == pytest.approx(10.0)

    # count-by-example on the scan (raster template matching)
    truth = load_truth("set_raster")["pages"][2]
    wcs = [f for f in truth["fixtures"] if f["type"] == "water_closet"]
    before = sum(f["type"] == "water_closet" for f in client.get(f"/api/sheets/{s['id']}").json()["fixtures"])
    r = client.post(f"/api/sheets/{s['id']}/fixtures/find-similar", json={"bbox": wcs[0]["bbox"], "type": "water_closet"})
    assert r.status_code == 200
    after = sum(f["type"] == "water_closet" for f in client.get(f"/api/sheets/{s['id']}").json()["fixtures"])
    assert after >= len(wcs) - 1 and after >= before


@pytest.mark.skipif(not os.environ.get("E2E_CLIENT_SET"), reason="set E2E_CLIENT_SET=1 to run on samples/scan_set.pdf")
def test_client_raster_set_smoke(client):
    from pathlib import Path

    sample = Path(__file__).resolve().parents[2] / "samples" / "scan_set.pdf"
    if not sample.is_file():
        pytest.skip("samples/scan_set.pdf not available")
    run = run_document(client, sample, "scan_set", timeout=3600)
    try:
        _check_job(run)
        assert len(run.sheets) == 18 and all(s["is_raster"] for s in run.sheets)
        traced = [s for s in run.sheets if s["has_vector"]]
        assert len(traced) >= 9  # the drawing sheets are traced from the scan (numbers only)
        assert all(s["status"] in ("ready", "skipped") for s in run.sheets)
    finally:  # client data: never leave renders behind in the test temp dir
        client.delete(f"/api/projects/{run.project_id}")


assert set(RASTER_VARIANTS) == {"set_raster"}
