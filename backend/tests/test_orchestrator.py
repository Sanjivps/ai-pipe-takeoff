"""Orchestrator regressions (fake detectors from tests/api_helpers.py; the real pipeline is in test_e2e)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api_helpers import FakePipeline, make_pdf, standard_pipeline, upload, wait_job
from app import jobs
from app.main import create_app

pytestmark = pytest.mark.filterwarnings("ignore::ResourceWarning")


@pytest.fixture(autouse=True)
def _no_spa(monkeypatch, tmp_path):
    monkeypatch.setenv("FRONTEND_DIST", str(tmp_path / "no-dist"))


@pytest.fixture()
def pipeline(monkeypatch) -> FakePipeline:
    fp = standard_pipeline()
    fp.install(monkeypatch)
    return fp


@pytest.fixture()
def client(data_dir, pipeline):
    with TestClient(create_app()) as c:
        yield c
    jobs.wait_all(10)
    jobs.shutdown(wait=True)


def _plan_sheet(client) -> str:
    pid = client.post("/api/projects", json={"name": "Orchestrator"}).json()["id"]
    r = upload(client, pid, make_pdf(2))
    assert r.status_code == 201, r.text
    assert wait_job(client, r.json()["job"]["id"])["status"] == "done"
    return client.get(f"/api/projects/{pid}/sheets").json()[0]["id"]


def _counts_phrase(detail: dict) -> str:
    def plural(n: int, word: str) -> str:
        return f"{n} {word}" if n == 1 else f"{n} {word}s"

    lf = sum(p["length_ft"] or 0 for p in detail["pipes"] if not p["existing"])
    return (f"{lf:,.0f} LF of pipe, {plural(len(detail['fittings']), 'fitting')} and "
            f"{plural(len(detail['fixtures']), 'fixture')}")


@pytest.mark.parametrize("keep_reviewed", [False, True])
def test_reanalyze_message_reports_the_sheets_real_counts(client, keep_reviewed):
    """The job message (shown in the success toast) must count the new detections too,
    not only the kept reviewed rows (sessions run with autoflush=False)."""
    sid = _plan_sheet(client)
    detail = client.get(f"/api/sheets/{sid}").json()
    client.patch(f"/api/pipes/{detail['pipes'][0]['id']}", json={"status": "verified"})
    client.post(f"/api/sheets/{sid}/pipes", json={"points": [[50, 700], [150, 700]], "system": "GAS"})

    job = wait_job(client, client.post(f"/api/sheets/{sid}/reanalyze", json={"keep_reviewed": keep_reviewed}).json()["id"])
    assert job["status"] == "done", job
    after = client.get(f"/api/sheets/{sid}").json()
    assert len(after["pipes"]) >= 3 and len(after["fittings"]) == 2 and len(after["fixtures"]) == 1
    assert job["message"] == f"Re-analyzed P1.0: {_counts_phrase(after)}."


# ------------------------------------------------------------------ memory: one page at a time

@pytest.fixture()
def real_client(data_dir, monkeypatch):
    monkeypatch.setenv("LLM_DISABLED", "1")
    with TestClient(create_app()) as c:
        yield c
    jobs.wait_all(30)
    jobs.shutdown(wait=True)


def test_document_analysis_holds_one_pages_geometry_at_a_time(real_client, monkeypatch):
    """The analysis job streams pages from the page cache instead of keeping the whole
    set's geometry in memory (a dense 30-sheet set peaked at ~3 GB)."""
    import gc
    import weakref
    from pathlib import Path

    from app.pipeline import fixtures, orchestrator, pdf_extract

    src = Path(__file__).resolve().parent / "fixtures" / "generated" / "set_basic.pdf"
    if not src.exists():
        pytest.skip("generated fixtures missing")
    calls: dict = {"extract": [], "alive": []}
    live: list[weakref.ref] = []
    real_extract, real_load = pdf_extract.extract_document, orchestrator._load_page_data

    def extract(*a, **kw):
        calls["extract"].append(kw.get("keep_geometry", True))
        pages = real_extract(*a, **kw)
        assert all(not p.segments for p in pages)
        return pages

    def load(project_id, document_id, index):
        gc.collect()
        calls["alive"].append(sum(1 for r in live if r() is not None))
        page = real_load(project_id, document_id, index)
        live.append(weakref.ref(page))
        return page

    monkeypatch.setattr(pdf_extract, "extract_document", extract)
    monkeypatch.setattr(orchestrator, "_load_page_data", load)
    pid = real_client.post("/api/projects", json={"name": "Streaming"}).json()["id"]
    r = upload(real_client, pid, src.read_bytes(), filename="set.pdf")
    job = wait_job(real_client, r.json()["job"]["id"], timeout=120)
    assert job["status"] == "done", job
    assert calls["extract"] == [False]
    assert len(calls["alive"]) > 8 and max(calls["alive"]) == 0, calls["alive"]
    sheets = real_client.get(f"/api/projects/{pid}/sheets").json()
    assert sum(s["counts"]["pipes"] for s in sheets) > 50
    assert not fixtures._INDEX_CACHE  # released at the end of the job
    # the job keeps its seconds per step and per analysed sheet (per detection stage)
    timings = job["timings"]
    assert set(timings["stages"]) == {"extract", "title_blocks", "legend", "detect"}
    assert timings["seconds"] >= timings["stages"]["detect"] > 0
    assert timings["sheets"] and all({"pipes", "fixtures", "save"} <= set(t["stages"]) for t in timings["sheets"])


def test_stage_clock_adds_up_each_stage():
    from app.pipeline.orchestrator import StageClock

    clock, seen = StageClock(), []
    report = clock.reporting(lambda f, m=None: seen.append(f), {0.1: "a", 0.5: "b"})
    report(0.1, "x")
    report(0.3, "y")  # not a milestone: still stage a
    report(0.5, "z")
    clock.lap("a")
    clock.lap(None)
    assert seen == [0.1, 0.3, 0.5] and set(clock.seconds) == {"a", "b"}
    assert all(v >= 0 for v in clock.seconds.values())


@pytest.mark.parametrize(
    "discipline, sheet_type, expected",
    [
        ("architectural", "plan", "this looks like an architectural plan sheet."),
        ("plumbing", "schedule", "this looks like a plumbing schedule sheet."),
        ("unknown", "other", "this looks like a sheet without piping plans."),
        ("electrical", "enlarged_plan", "this looks like an electrical enlarged plan sheet."),
        ("mep", "legend", "this looks like an MEP legend sheet."),
        ("fire", "plan", "this looks like a fire protection plan sheet."),
        ("unknown", "specs", "this looks like a specifications sheet."),
    ],
)
def test_skipped_sheet_warning_is_plain_english(discipline, sheet_type, expected):
    from app.pipeline import orchestrator
    from app.pipeline.types import SheetMeta

    from app.services.history_events import NOT_PIPING_NOTE

    w = orchestrator.skipped_warning(SheetMeta(discipline=discipline, sheet_type=sheet_type))
    assert w.startswith(NOT_PIPING_NOTE)  # how the Activity entry tells these sheets apart
    assert w.startswith("Not analyzed automatically: ") and expected in w and w.endswith("list it under Plumbing or Mechanical on the Sheets tab.")
    assert "_" not in w and "—" not in w


def test_scanned_sheet_ruled_out_says_why_not_take_it_off_by_hand():
    """A scanned cover sheet carries the "not analyzed: looks like a cover sheet" note, not the
    scanned-sheet advice to take it off by hand; a scanned plan still gets that advice."""
    from types import SimpleNamespace

    from app.pipeline import orchestrator
    from app.pipeline.types import SheetMeta

    scan = SimpleNamespace(is_raster=True, has_vector=False, warnings=[])
    cover = SheetMeta(discipline="general", sheet_type="cover", analyze=False)
    reason = orchestrator._skip_reason(scan, cover)
    assert reason == orchestrator.skipped_warning(cover) and reason != orchestrator.RASTER_WARNING
    plan = SheetMeta(discipline="plumbing", sheet_type="plan", analyze=True)
    assert orchestrator._skip_reason(scan, plan) == orchestrator.RASTER_WARNING


def test_sheet_count_reads_the_same_in_the_job_and_the_activity():
    from app.services.history_events import sheets_phrase

    assert sheets_phrase(4, 4, 0) == "4 sheets"
    assert sheets_phrase(7, 4, 3) == "7 sheets (4 with piping)"  # the rest are cover, legend, specs
    assert sheets_phrase(7, 4, 2) == "4 of 7 sheets analyzed"  # one failed or needs a manual takeoff


def test_riser_diagram_without_linework_is_not_piping_not_a_manual_takeoff():
    """A riser diagram with no plan linework is ruled out on purpose (its vertical pipe is
    counted from the plans), so a set with one reads "7 sheets (3 with piping)", never
    "3 of 7 sheets analyzed"; a sparse plan still says to take it off by hand."""
    from types import SimpleNamespace

    from app.pipeline import orchestrator
    from app.pipeline.types import SheetMeta
    from app.services.history_events import NOT_PIPING_NOTE, sheets_phrase

    sparse = SimpleNamespace(is_raster=False, has_vector=False, warnings=[])
    riser = SheetMeta(discipline="plumbing", sheet_type="riser", analyze=True)
    reason = orchestrator._skip_reason(sparse, riser)
    assert reason == orchestrator.RISER_NOTE and reason.startswith(NOT_PIPING_NOTE)
    assert "riser diagram" in reason and "counted from the plans" in reason
    assert "manual tools" not in reason and "'" not in reason
    plan = SheetMeta(discipline="plumbing", sheet_type="plan", analyze=True)
    assert orchestrator._skip_reason(sparse, plan) == orchestrator.NO_VECTOR_WARNING
    drawn = SimpleNamespace(is_raster=False, has_vector=True, warnings=[])
    assert orchestrator._skip_reason(drawn, riser) is None  # a riser drawn as linework is analyzed

    totals = {"ready": 3, "raster": 0, "not_piping": 4, "pipe_ft": 641.0, "fittings": 12, "fixtures": 5}
    assert orchestrator._summary_message(7, totals).startswith("Analysis finished: 7 sheets (3 with piping), 641 LF")
    assert sheets_phrase(7, 3, 4) == "7 sheets (3 with piping)"


# ------------------------------------------------------------------ sheet scope (Track A)

_STAMP = {"trigger": "stamp", "text": "FOR REFERENCE ONLY", "key": "FOR REFERENCE ONLY"}


def _scope_pipeline(monkeypatch, references: dict[int, dict]) -> FakePipeline:
    """Three plan sheets with the same 10 ft SAN pipe; ``references``: page -> detected scope."""
    from app.pipeline.types import DetectedPipe, SheetMeta

    fp = standard_pipeline()
    fp.raster_pages = set()
    for i in range(3):
        fp.views[i] = fp.views[0]
        fp.pipes[i] = [DetectedPipe(points=[(100, 100), (280, 100)], system="SAN", size_in=4.0, view_id=1)]
        fp.metas[i] = SheetMeta(sheet_number=f"P{i + 1}.0", title="PLUMBING PLAN", discipline="plumbing",
                                sheet_type="plan", confidence=0.9, analyze=True, reference=references.get(i))
    fp.install(monkeypatch)
    return fp


def _scope_run(monkeypatch, references: dict[int, dict]) -> tuple[list[dict], dict]:
    _scope_pipeline(monkeypatch, references)
    with TestClient(create_app()) as c:
        pid = c.post("/api/projects", json={"name": "Scope"}).json()["id"]
        job = wait_job(c, upload(c, pid, make_pdf(3)).json()["job"]["id"])
        assert job["status"] == "done", job
        sheets = c.get(f"/api/projects/{pid}/sheets").json()
        takeoff = c.get(f"/api/projects/{pid}/takeoff").json()
    jobs.wait_all(10)
    jobs.shutdown(wait=True)
    return sheets, takeoff


def test_reference_sheet_is_analysed_but_left_out_of_the_takeoff(data_dir, monkeypatch):
    from app.pipeline.orchestrator import REFERENCE_SHEET_WARNING

    sheets, takeoff = _scope_run(monkeypatch, {0: _STAMP})
    ref, *tenant = sheets
    assert ref["included"] is False and ref["status"] == "ready"  # detected, for display
    assert ref["reference_note"] == "FOR REFERENCE ONLY"
    want = REFERENCE_SHEET_WARNING.format(evidence="this sheet is stamped “FOR REFERENCE ONLY”")
    assert want in ref["warnings"] and "In takeoff" in want
    assert all(s["included"] and s["reference_note"] is None for s in tenant)
    assert not any("Not in the takeoff" in w for s in tenant for w in s["warnings"])
    assert takeoff["summary"]["total_pipe_ft"] == pytest.approx(20.0, abs=0.05)  # two tenant sheets x 10 ft


def test_scope_note_evidence_is_quoted(data_dir, monkeypatch):
    note = {"trigger": "note", "text": "ALL M/E/P WORK SHOWN ON THIS PLAN SHALL BE PROVIDED BY THE LANDLORD",
            "key": "note"}
    sheets, _ = _scope_run(monkeypatch, {2: note})
    assert [s["included"] for s in sheets] == [True, True, False]
    assert any(w.startswith("Not in the takeoff: a note on this sheet says “ALL M/E/P WORK") for w in sheets[2]["warnings"])


def test_stamp_on_most_sheets_is_the_sets_issue_status(data_dir, monkeypatch):
    from app.pipeline.orchestrator import SCOPE_GUARD_WARNING

    sheets, takeoff = _scope_run(monkeypatch, {0: _STAMP, 1: _STAMP})  # 2 of 3 analysed sheets
    assert all(s["included"] for s in sheets)
    want = SCOPE_GUARD_WARNING.format(evidence="this sheet is stamped “FOR REFERENCE ONLY”")
    assert want in sheets[0]["warnings"] and want in sheets[1]["warnings"]
    assert sheets[0]["reference_note"] is None  # the guard cleared it
    assert not any(want in w for w in sheets[2]["warnings"])
    assert takeoff["summary"]["total_pipe_ft"] == pytest.approx(30.0, abs=0.05)


def test_apply_meta_respects_the_estimators_in_takeoff_choice():
    from app.models import Sheet
    from app.pipeline.types import SheetMeta
    from app.services import persistence

    meta = SheetMeta(sheet_number="MEP1.0", discipline="mep", analyze=True, reference=dict(_STAMP))
    sheet = Sheet(included=True, meta={})
    persistence.apply_meta(sheet, meta)
    assert sheet.included is False and sheet.meta["detected"]["reference"]["key"] == "FOR REFERENCE ONLY"
    assert persistence.stored_meta(sheet).reference == _STAMP  # survives the round trip (re-analysis)
    locked = Sheet(included=True, meta={"user_fields": ["included"]})
    persistence.apply_meta(locked, meta)
    assert locked.included is True
    plain = Sheet(included=False, meta={})
    persistence.apply_meta(plain, SheetMeta(analyze=True))
    assert plain.included is True


def test_ai_title_block_keeps_the_scope_read_from_the_drawing(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from app.pipeline import orchestrator
    from app.pipeline.types import SheetMeta

    drawn = SheetMeta(sheet_number="MEP1.0", confidence=0.2, analyze=True, reference=dict(_STAMP))
    ai = SheetMeta(sheet_number="MEP1.0", title="MEP LANDLORD COORDINATION", discipline="mep", confidence=0.9)
    monkeypatch.setattr(orchestrator, "sheet_meta", SimpleNamespace(analyze_sheet_meta=lambda page: drawn))
    monkeypatch.setattr(orchestrator, "llm", SimpleNamespace(classify_sheet=lambda path: ai))
    page = SimpleNamespace(is_raster=False)
    meta = orchestrator._detect_meta(page, tmp_path / "p.png", True, [])
    assert meta.title == "MEP LANDLORD COORDINATION" and meta.reference == _STAMP
