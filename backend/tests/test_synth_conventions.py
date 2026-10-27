"""Track F conventions (docs/realset/PLAN.md) reproduced in the synthetic generator
(``tests/fixtures/synth/conventions.py``) and run through the whole pipeline.

``conv_all`` is the drawing the rules were developed on; ``conv_all_half`` (printed half size)
and ``conv_all_outlined`` (text as glyph outlines, read back with OCR) were not tuned on;
``conv_controls`` holds the cases where the rules must NOT fire (P-n tags a schedule lists,
WC-1 on two plumbing sheets) and ``conv_none`` the same drawing with every convention off.
Scored on the takeoff: fixtures per type against the truth, nothing else counted.
"""
from __future__ import annotations

from collections import Counter

import pytest
from fastapi.testclient import TestClient

from app import jobs
from app.main import create_app
from tests.e2e_helpers import run_document
from tests.fixtures.synth import VARIANTS
from tests.fixtures.synth.conventions import CONVENTION_VARIANTS, ConventionOptions, render_conventions


def test_conventions_are_options_off_by_default():
    assert ConventionOptions() == CONVENTION_VARIANTS["conv_none"].conv
    assert not set(CONVENTION_VARIANTS) & set(VARIANTS)  # never part of the committed fixtures
    a, ta = render_conventions(CONVENTION_VARIANTS["conv_all"])
    b, tb = render_conventions(CONVENTION_VARIANTS["conv_all"])
    assert a == b and ta == tb  # deterministic
    counted = Counter((f["type"], f["tag"]) for p in ta["pages"] for f in p["fixtures"] if f.get("counted"))
    assert counted[("arrester", "WHA")] == 4 and counted[("lavatory", "LV")] == 2 and counted[("humidifier", "HU-1")] == 1


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    data = tmp_path_factory.mktemp("conv-data")
    env = {"DATA_DIR": str(data), "DATABASE_URL": f"sqlite:///{data}/app.db", "LLM_DISABLED": "1",
           "ANTHROPIC_API_KEY": "", "FRONTEND_DIST": str(data / "no-dist")}
    with pytest.MonkeyPatch.context() as mp:
        for k, v in env.items():
            mp.setenv(k, v)
        with TestClient(create_app()) as c:
            yield c
        jobs.wait_all(30)
        jobs.shutdown(wait=True)


def _takeoff_fixtures(client, tmp_path, name: str):
    pdf, truth = render_conventions(CONVENTION_VARIANTS[name])
    path = tmp_path / f"{name}.pdf"
    path.write_bytes(pdf)
    run = run_document(client, path, name, timeout=1800)
    assert run.job["status"] == "done", run.job
    got: Counter = Counter()
    lines = [ln for ln in run.takeoff["lines"] if ln["category"] == "fixture"]
    for ln in lines:
        got[ln["item_type"]] += int(round(ln["quantity"]))
    want = Counter(f["type"] for p in truth["pages"] for f in p["fixtures"] if f.get("counted"))
    return got, want, lines, run


@pytest.mark.parametrize("name", [
    "conv_all", "conv_controls", "conv_none",
    pytest.param("conv_all_half", marks=pytest.mark.slow),
    pytest.param("conv_all_outlined", marks=pytest.mark.slow),
])
def test_fixture_takeoff_matches_the_truth(client, tmp_path, name):
    got, want, lines, run = _takeoff_fixtures(client, tmp_path, name)
    assert got == want, (name, [(ln["item_type"], ln["tag"], ln["quantity"], ln["by_sheet"]) for ln in lines])
    conv = CONVENTION_VARIANTS[name].conv
    if conv.equipment_hexagon:  # the same HU-1 on the M and P plans: one unit, carried by the P sheet
        [hu] = [ln for ln in lines if ln["tag"] == "HU-1"]
        assert hu["quantity"] == 1 and set(hu["by_sheet"]) == {"P1.0"}
    if conv.multi_leader:
        wha = [f for d in run.details.values() for f in d["fixtures"] if f["tag"] == "WHA"]
        assert len(wha) == 4 and {f.get("size_code") for f in wha} == {"A"}
    tags = {ln["tag"] for ln in lines}
    assert not tags & {"P-1", "P-2", "P-3", "L", "T"} or conv.p_schedule  # keynotes, louver, line-type letter
