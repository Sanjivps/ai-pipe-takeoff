"""Hold-out drawings (tests/fixtures/holdout, independent generator with real-CAD
conventions) through the REAL pipeline behind the HTTP API, vision LLM disabled.

These pin regressions found on the hold-out sheets; the overall accuracy report is
tests/fixtures/holdout/eval_holdout.py.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import jobs
from app.main import create_app
from e2e_helpers import DocRun, run_document, score_document

HOLDOUT = Path(__file__).resolve().parent / "fixtures" / "holdout"

pytestmark = pytest.mark.filterwarnings("ignore::ResourceWarning")


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    data = tmp_path_factory.mktemp("holdout-data")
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


_RUNS: dict[str, tuple[DocRun, dict]] = {}


@pytest.fixture(scope="module")
def holdout(client):
    def get(name: str) -> tuple[DocRun, dict]:
        if name not in _RUNS:
            truth = json.loads((HOLDOUT / f"{name}.truth.json").read_text())
            _RUNS[name] = (run_document(client, HOLDOUT / f"{name}.pdf", name), truth)
        return _RUNS[name]

    yield get
    _RUNS.clear()


def _detail(run: DocRun) -> dict:
    return run.details[run.sheets[0]["id"]]


def test_h1_multileader_landings_dash_dot_legend_pens_and_legend_samples(holdout):
    run, truth = holdout("holdout_h1_cad")
    sc = score_document(run, truth)
    sheet, tk = sc.sheets[0], sc.takeoff
    det = _detail(run)
    by_sys = tk["takeoff_by_system"]
    # labels on leaders with a landing: the leader pen is not pipe, CW keeps its pen and sizes
    assert by_sys.get("CW", 0) >= 120.0, by_sys
    assert by_sys.get("GAS", 0) == pytest.approx(truth_sys(truth, "GAS"), abs=1.0)
    fits = [f["type"] for f in det["fittings"]]
    assert "elbow_other" not in fits and fits.count("reducer") == 1, fits
    leader = next(s for s in det["style_stats"] if s["style"].startswith("w0.30|#000000|"))
    assert leader["classification"] is None, leader
    # the dash-dot-dot HWR pen named by the on-sheet legend (one label on the sheet)
    assert by_sys.get("HWR", 0) == pytest.approx(truth_sys(truth, "HWR"), abs=1.0)
    # the sheet's own legend samples (x 1960-2020) are not pipe runs
    assert not [p for p in det["pipes"] if abs(p["points"][0][0] - 1960) < 2 or abs(p["points"][-1][0] - 2020) < 2]
    for system in ("SAN", "VENT", "HW"):
        assert by_sys.get(system, 0) == pytest.approx(truth_sys(truth, system), abs=1.0), (system, by_sys)
    # the 1-1/2" x 1-1/4" reducer sits where the drafter ended the polyline (not at a vertex)
    assert sheet["det_lf_by_key"].get("CW|1.25|N", 0) == pytest.approx(28.0, abs=1.0)
    assert sheet["sys_acc"] >= 0.98 and sheet["size_acc"] >= 0.98, sheet
    assert not any("could not be matched" in w for w in run.sheets[0]["warnings"])


def test_h3_pipes_trimmed_at_walls_and_unbroken_vent_crossings(holdout):
    """CW branches trimmed where they pass under poche walls stay one sized run each; the
    dashed vent crossing the waste branches (no break) makes no 'cross' fitting."""
    run, truth = holdout("holdout_h3_dense")
    sheet = score_document(run, truth).sheets[0]
    det = _detail(run)
    assert all(p["size_in"] is not None for p in det["pipes"]), [p for p in det["pipes"] if p["size_in"] is None]
    assert sheet["det_lf_by_key"].get("CW|1|N", 0) == pytest.approx(124.0, abs=1.0)
    assert "cross" not in [f["type"] for f in det["fittings"]]
    assert sheet["det_fittings"] == sheet["truth_fittings"]
    assert sheet["size_acc"] >= 0.99


@pytest.mark.parametrize("name", ["holdout_h1_cad", "holdout_h2_metric", "holdout_h3_dense"])
def test_view_title_bubbles_are_not_fixtures(holdout, name):
    """Revit view titles ('1' over 'P-101') must not reach the takeoff as 'other' fixtures:
    the takeoff's fixture counts equal the truth exactly."""
    run, truth = holdout(name)
    tk = score_document(run, truth).takeoff
    assert tk["takeoff_fixtures"] == tk["truth_fixtures"]


def truth_sys(truth: dict, system: str) -> float:
    return sum(p["length_ft"] for tp in truth["pages"] for p in tp["pipes"]
               if p.get("counted") and p.get("length_ft") and not p["existing"] and p["system"] == system)
