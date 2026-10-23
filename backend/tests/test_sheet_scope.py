"""Sheet scope on synthetic sets: reference-only / landlord sheets (docs/realset/PLAN.md, Track A).

The generator's landlord sheet (tests/fixtures/synth/sheet_mep10.py, landlord.py) draws the
convention: a shell coordination sheet whose services are drawn as new work, stamped FOR
REFERENCE ONLY and noted "ALL M/E/P WORK SHOWN ON THIS PLAN SHALL BE PROVIDED BY THE LANDLORD".
Each scope case states the expected decision in its truth (``extra.scope``); the controls
(title only, SHELL title, an area sentence on a tenant plan, a whole set stamped) must keep
their sheets. Plain-text cases run in seconds; the outlined (OCR) twins are marked slow.
"""
from __future__ import annotations

import tempfile

import pytest
from fastapi.testclient import TestClient

from app import jobs
from app.main import create_app
from app.pipeline import ocr_text, pdf_extract, sheet_meta
from e2e_helpers import GENERATED, load_truth, run_document, score_document
from tests.fixtures.synth import VARIANTS, render_variant
from tests.fixtures.synth.landlord import LANDLORD_VARIANTS, SCOPE_CASES

pytestmark = pytest.mark.filterwarnings("ignore::ResourceWarning")


def _expected(page: dict) -> tuple[bool, bool]:
    scope = (page.get("extra") or {}).get("scope") or {}
    return bool(scope.get("reference")), bool(scope.get("guard"))


def _decide(pdf: bytes, tmp_path) -> tuple[list, list, object]:
    """Sheet metas and the scope decision for every page, as the orchestrator makes it."""
    path = tmp_path / "set.pdf"
    path.write_bytes(pdf)
    pages = []
    with pdf_extract.PDF_LOCK, pdf_extract.open_pdf(str(path)) as doc:
        for i in range(len(doc)):
            p = doc.load_page(i)
            try:
                pages.append(pdf_extract.extract_page(p, i))
            finally:
                p.close()
    opts = ocr_text.ReadOptions(cache_dir=str(tmp_path / "ocr"), workdir=tempfile.mkdtemp(dir=tmp_path))
    metas = [sheet_meta.analyze_sheet_meta(ocr_text.complete_page(str(path), page, opts)) for page in pages]
    refs, guard = sheet_meta.set_scope_guard([m.reference for m in metas], [m.analyze for m in metas])
    return metas, refs, guard


def _check_case(name: str, tmp_path) -> None:
    pdf, truth = render_variant(VARIANTS.get(name) or SCOPE_CASES[name])
    metas, refs, guard = _decide(pdf, tmp_path)
    for page, meta, ref in zip(truth["pages"], metas, refs):
        reference, _ = _expected(page)
        assert meta.title == page["title"], (name, page["sheet_number"], meta.title)
        assert (bool(ref) and meta.analyze) == reference, (name, page["sheet_number"], meta.reference)
    assert bool(guard) == any(_expected(p)[1] for p in truth["pages"]), (name, guard)


PLAIN = sorted(n for n in SCOPE_CASES if not n.endswith("_outlined"))
OUTLINED = sorted(n for n in SCOPE_CASES if n.endswith("_outlined"))


@pytest.mark.parametrize("name", PLAIN)
def test_scope_cases(name, tmp_path):
    _check_case(name, tmp_path)


@pytest.mark.slow
@pytest.mark.parametrize("name", OUTLINED)
def test_scope_cases_read_with_ocr(name, tmp_path):
    _check_case(name, tmp_path)


def test_scope_truth_states_every_decision():
    """Every case says what it expects on the landlord sheet; the generator's defaults draw no
    scope cue on the tenant sheets (their truth has no ``scope``)."""
    for name, v in SCOPE_CASES.items():
        _pdf, truth = render_variant(v)
        pages = {p["sheet_number"]: p for p in truth["pages"]}
        if "MEP1.0" in pages:
            scope = pages["MEP1.0"]["extra"]["scope"]
            assert scope["reference"] == v.reference
            counted = any(view["counted"] for view in pages["MEP1.0"]["views"])
            assert counted == (not scope["reference"]), name
    basic = {p["sheet_number"]: p for p in load_truth("set_basic")["pages"]}
    landlord = load_truth("set_landlord")
    for page in landlord["pages"]:
        if page["sheet_number"] != "MEP1.0":
            assert "scope" not in page.get("extra", {})
            assert page["aggregates"] == basic[page["sheet_number"]]["aggregates"], page["sheet_number"]
    assert landlord["aggregates"]["total_lf"] == load_truth("set_basic")["aggregates"]["total_lf"]


# ------------------------------------------------------------------ the whole job, through the API

@pytest.fixture(scope="module")
def client(tmp_path_factory):
    data = tmp_path_factory.mktemp("scope-data")
    env = {"DATA_DIR": str(data), "DATABASE_URL": f"sqlite:///{data}/app.db", "LLM_DISABLED": "1",
           "ANTHROPIC_API_KEY": "", "FRONTEND_DIST": str(data / "no-dist")}
    with pytest.MonkeyPatch.context() as mp:
        for k, v in env.items():
            mp.setenv(k, v)
        with TestClient(create_app()) as c:
            yield c
        jobs.wait_all(30)
        jobs.shutdown(wait=True)


def _check_landlord_run(client, name: str) -> None:
    run = run_document(client, GENERATED / f"{name}.pdf", name, timeout=3600)
    assert run.job["status"] == "done", run.job
    truth = load_truth(name)
    by_number = {s["sheet_number"]: s for s in run.sheets}
    for page in truth["pages"]:
        sheet = by_number[page["sheet_number"]]
        reference, _ = _expected(page)
        if reference:
            assert sheet["included"] is False and sheet["status"] == "ready", sheet
            assert sheet["reference_note"] and any(w.startswith("Not in the takeoff:") for w in sheet["warnings"])
            assert run.details[sheet["id"]]["pipes"], "the landlord sheet is still analysed, for display"
        else:
            assert sheet["reference_note"] is None
            assert not any(w.startswith("Not in the takeoff:") for w in sheet["warnings"])
            if any(v["counted"] for v in page["views"]):
                assert sheet["included"] is True, page["sheet_number"]
    # the takeoff counts the tenant sheets only: none of the landlord's pipe or fittings
    score = score_document(run)
    tk = score.takeoff
    assert tk["takeoff_new_lf"] == pytest.approx(tk["truth_new_lf"], rel=0.03), tk
    assert "MEP1.0" not in run.takeoff["sheets_included"]
    for line in run.takeoff["lines"]:
        assert "MEP1.0" not in (line.get("by_sheet") or {}), line["description"]


def test_landlord_sheet_stays_out_of_the_takeoff(client):
    _check_landlord_run(client, "set_landlord")


@pytest.mark.slow
def test_landlord_sheet_stays_out_of_the_takeoff_read_with_ocr(client):
    _check_landlord_run(client, "set_landlord_outlined")


def test_landlord_variants_are_registered_and_committed():
    for name in LANDLORD_VARIANTS:
        assert name in VARIANTS
        assert (GENERATED / f"{name}.pdf").exists() and (GENERATED / f"{name}.truth.json").exists()
