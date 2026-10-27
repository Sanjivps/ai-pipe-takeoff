"""Print reduction from the drawn paper outline and matchline strips, on generated sets
(tests/fixtures/synth/prints.py) the scale code was not written against: sheets of other
sizes printed fit to 11 x 17, half-size and full-size controls, and building A split across
two sheets at a matchline (plus an overall plan with the split marked, where nothing is
reference). Docs: docs/realset/PLAN.md, Track B."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import pytest

from app.pipeline import scale_views as sv
from sheet_meta_helpers import extract_generated_page
from tests.fixtures.synth import VARIANTS, render_variant
from tests.fixtures.synth.prints import MATCH_X_FT, OVERLAP_FT, PRINT_VARIANTS


@lru_cache(maxsize=None)
def _built(name: str, tmp: str) -> tuple[Path, dict]:
    pdf, truth = render_variant(PRINT_VARIANTS[name])
    path = Path(tmp) / f"{name}.pdf"
    path.write_bytes(pdf)
    return path, truth


@pytest.fixture(scope="module")
def tmp_dir(tmp_path_factory) -> str:
    return str(tmp_path_factory.mktemp("prints"))


def _views(tmp_dir: str, name: str, sheet: str):
    path, truth = _built(name, tmp_dir)
    page_truth = next(p for p in truth["pages"] if p["sheet_number"] == sheet)
    return sv.detect_views(extract_generated_page(path, page_truth["index"])), page_truth


def test_print_variants_are_not_in_the_committed_catalogue():
    assert not set(PRINT_VARIANTS) & set(VARIANTS)


@pytest.mark.parametrize("name,factor", [
    ("print_arch_e1", 11 / 30), pytest.param("print_arch_d", 11 / 24, marks=pytest.mark.slow),
    pytest.param("print_arch_e", 11 / 36, marks=pytest.mark.slow), ("print_ansi_d", 0.5), ("print_full_arch_d", 1.0),
    pytest.param("print_arch_e1_dims", 11 / 30, marks=pytest.mark.slow),
    ("print_arch_e1_margin", (792 - 2 * 8.64) / (30 * 72)),
])
@pytest.mark.parametrize("sheet", ["P1.0A", "P1.1"])
def test_every_counted_view_gets_the_true_scale(tmp_dir, name, factor, sheet):
    views, page = _views(tmp_dir, name, sheet)
    truth = [v for v in page["views"] if v["counted"]]
    found = [v for v in views if v.kind == "plan" and v.reference is None and v.scale.pts_per_ft]
    assert len(found) == len(truth)
    for t in truth:
        v = next(v for v in found if v.title == t["title"])
        assert v.scale.pts_per_ft == pytest.approx(t["pts_per_ft"], rel=0.015), (name, t["title"])
    if factor < 0.49:  # a fitted print: the warning names the sheet it was printed from
        assert any("printed to fit the page" in (v.scale.warning or "") or v.scale.source == "measured"
                   for v in found)
    # the print size is read (outline, lettering, doors) or the page is the sheet: nothing to ask;
    # a 22 x 34 sheet filling the page is the half-size rule, a guess the estimator confirms
    assert all(v.scale.needs_calibration is (name == "print_ansi_d") for v in found), name


def test_fitted_print_reads_door_swings_at_three_feet(tmp_dir):
    path, truth = _built("print_arch_e1", tmp_dir)
    page = extract_generated_page(path, next(p["index"] for p in truth["pages"] if p["sheet_number"] == "P1.0A"))
    det = sv._ViewDetector(page)
    plan = next(v for v in sv.detect_views(page) if v.title == "PLUMBING PLAN")
    assert sv.door_reading(sv.door_radii(det.arcs(), plan.bbox), plan.scale.pts_per_ft) == pytest.approx(3.0, abs=0.1)
    assert "door swings" in plan.scale.warning


@pytest.mark.parametrize("name", ["plan_matchline", "plan_matchline_named"])
def test_matchline_strip_is_the_far_side_on_both_sheets(tmp_dir, name):
    ppf = 18.0
    for sheet, far_east in (("P1.01", True), ("P1.02", False)):
        views, page = _views(tmp_dir, name, sheet)
        strips = [v for v in views if v.reference and v.reference["kind"] == "matchline"]
        assert len(strips) == 1, sheet
        x0, _y0, x1, _y1 = strips[0].bbox
        xm = 150.0 + MATCH_X_FT * ppf  # sheet_p10a.ORIGIN x + the matchline in model feet
        if far_east:
            assert x0 == pytest.approx(xm, abs=1.0) and xm + OVERLAP_FT * ppf - 2 <= x1 <= xm + OVERLAP_FT * ppf + 10
        else:
            assert x1 == pytest.approx(xm, abs=1.0) and xm - OVERLAP_FT * ppf - 10 <= x0 <= xm - OVERLAP_FT * ppf + 2
        if name == "plan_matchline_named":
            assert strips[0].reference["sheet"] == ("P1.02" if far_east else "P1.01")


def test_overall_plan_with_a_matchline_marked_has_no_strip(tmp_dir):
    views, _page = _views(tmp_dir, "plan_matchline_overall", "P1.00")
    assert not any(v.reference for v in views)


# ------------------------------------------------------------------ end to end (the API)

pytestmark = pytest.mark.filterwarnings("ignore::ResourceWarning")

@pytest.fixture(scope="module")
def run_print(tmp_dir, tmp_path_factory):
    """Analyze a print variant through the API once per module (lazily) and score it."""
    from fastapi.testclient import TestClient

    from app import jobs
    from app.main import create_app
    from e2e_helpers import run_document, score_document

    data = tmp_path_factory.mktemp("print-data")
    env = {"DATA_DIR": str(data), "DATABASE_URL": f"sqlite:///{data}/app.db", "LLM_DISABLED": "1",
           "ANTHROPIC_API_KEY": "", "FRONTEND_DIST": str(data / "no-dist")}
    cache: dict = {}
    with pytest.MonkeyPatch.context() as mp:
        for k, v in env.items():
            mp.setenv(k, v)
        with TestClient(create_app()) as client:
            def run(name: str):
                if name not in cache:
                    path, truth = _built(name, tmp_dir)
                    cache[name] = (run_document(client, path, name, timeout=1800), truth)
                r, truth = cache[name]
                return r, score_document(r, truth)
            yield run
        jobs.wait_all(30)
        jobs.shutdown(wait=True)


@pytest.mark.slow
@pytest.mark.parametrize("name", ["print_arch_e1", "print_arch_d"])
def test_fitted_print_takeoff_matches_the_truth(run_print, name):
    _run, score = run_print(name)
    t = score.totals
    assert t["scale_ok"] == t["scale_views"]
    assert abs(t["lf_err"]) <= 0.01 and t["recall"] >= 0.99


@pytest.mark.slow
@pytest.mark.parametrize("name", ["print_arch_e1_outlined", "print_arch_e1_raster"])
def test_fitted_print_read_by_ocr_or_traced_never_gets_a_wrong_scale(run_print, name):
    # every scale that is read is the true one (a note too small to read stays unscaled, flagged)
    _run, score = run_print(name)
    rows = [r for m in score.sheets if m.get("counted") for r in m["scale"] if r["detected"] is not None]
    assert rows and all(r["ok"] for r in rows), rows
    plan = next(m for m in score.sheets if m.get("sheet") == "P1.0A")
    assert plan["scale_ok"]


@pytest.mark.slow
@pytest.mark.parametrize("name", ["plan_matchline", "plan_matchline_named"])
def test_matchline_strip_counts_once(run_print, name):
    _run, score = run_print(name)
    t = score.totals
    assert abs(t["lf_err"]) <= 0.01 and t["fp_ratio"] <= 0.005
    assert abs(score.takeoff["lf_err"]) <= 0.01
