"""Service-level regressions on the extended synthetic set (``set_extended``) through the HTTP
API: sheet-filtered takeoffs keep the project's context (floor elevations, lowest floor),
specification-rule edits bring the new material's stick length, and riser marks keep the
size read from their note when the pipe that turns there is edited.

Tests that change the project put it back before they finish.
"""
from __future__ import annotations

import csv
import io
import math

import pytest
from e2e_helpers import run_document
from fastapi.testclient import TestClient
from pipe_helpers import GENERATED

from app import jobs
from app.main import create_app

pytestmark = [
    pytest.mark.filterwarnings("ignore::ResourceWarning"),
    pytest.mark.skipif(not (GENERATED / "set_extended.pdf").is_file(), reason="set_extended not generated"),
]

CI_NOHUB = "Cast Iron No-Hub (CISPI 301)"
CI_HUB = "Cast Iron Hub & Spigot (ASTM A74)"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    data = tmp_path_factory.mktemp("extended-service")
    env = {"DATA_DIR": str(data), "DATABASE_URL": f"sqlite:///{data}/app.db", "LLM_DISABLED": "1",
           "ANTHROPIC_API_KEY": "", "FRONTEND_DIST": str(data / "no-dist")}
    with pytest.MonkeyPatch.context() as mp:
        for k, v in env.items():
            mp.setenv(k, v)
        with TestClient(create_app()) as c:
            yield c
        jobs.wait_all(30)
        jobs.shutdown(wait=True)


@pytest.fixture(scope="module")
def run(client):
    return run_document(client, GENERATED / "set_extended.pdf", "set_extended service")


@pytest.fixture(scope="module")
def ids(run):
    return {s["sheet_number"]: s["id"] for s in run.sheets}


def _takeoff(client, run, *sheets, ids=None):
    params = {"sheet_ids": ",".join(ids[s] for s in sheets)} if sheets else {}
    r = client.get(f"/api/projects/{run.project_id}/takeoff", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def _riser_lf(t) -> float:
    return round(sum(ln["quantity"] for ln in t["lines"] if ln["item_type"] == "riser"), 2)


def _san_materials(t, sheet: str) -> set[str]:
    return {ln["material"] for ln in t["lines"]
            if ln["category"] == "pipe" and ln["system"] == "SAN" and sheet in ln["by_sheet"]
            and ln["item_type"] != "riser"}


# ------------------------------------------------------------------ project stats

def test_project_measured_pipe_is_the_takeoff_total_with_risers(client, run):
    """set_extended counts vertical riser pipe: the project's measured pipe is plan + vertical,
    exactly the Takeoff tab's total, and the vertical part is reported on its own."""
    t = _takeoff(client, run)
    for stats in (client.get(f"/api/projects/{run.project_id}").json()["stats"],
                  next(p for p in client.get("/api/projects").json() if p["id"] == run.project_id)["stats"]):
        assert stats["measured_pipe_ft"] == t["summary"]["total_pipe_ft"]
        assert stats["vertical_pipe_ft"] == _riser_lf(t) > 0
        assert stats["measured_pipe_ft"] > stats["total_pipe_ft"]  # plan only, as before
        assert stats["analyzing"] is False


# ------------------------------------------------------------------ sheet-filtered takeoff

def test_sheet_filtered_takeoff_keeps_the_projects_floor_elevations(client, run, ids):
    """The riser diagram (P2.1) prints the floor elevations: a takeoff of the plan sheets only
    still measures the vertical pipe of their riser marks."""
    full = _riser_lf(run.takeoff)
    assert full > 0
    t = _takeoff(client, run, "P1.0", "P1.2", ids=ids)
    assert _riser_lf(t) == pytest.approx(full)
    assert not [w for w in t["warnings"] if "has no elevation" in w]


def test_sheet_filtered_takeoff_and_export_use_the_projects_lowest_floor(client, run, ids):
    """Below / above grade is decided on the whole set: excluding the lowest floor's sheet must
    not turn LEVEL 2 into 'the lowest floor' in a one-sheet takeoff."""
    pid = run.project_id
    assert client.patch(f"/api/sheets/{ids['P1.1']}", json={"included": False}).status_code == 200
    try:
        full = _san_materials(_takeoff(client, run), "P1.2")
        one = _takeoff(client, run, "P1.2", ids=ids)
        assert full and _san_materials(one, "P1.2") == full
        assert CI_NOHUB in full
        r = client.get(f"/api/projects/{pid}/export.csv", params={"sheet_ids": ids["P1.2"]})
        assert r.status_code == 200
        text = r.content.decode("utf-8-sig")
        rows = list(csv.DictReader(ln for ln in io.StringIO(text) if not ln.startswith("#")))
        assert {row["Material"] for row in rows if row.get("System Code") == "SAN" and row.get("Category") == "Pipe"
                and "vertical" not in (row.get("Description") or "")} >= full
    finally:
        assert client.patch(f"/api/sheets/{ids['P1.1']}", json={"included": True}).status_code == 200


# ------------------------------------------------------------------ specification rules

def test_changing_a_rule_material_brings_its_stick_length(client, run):
    pid = run.project_id
    rules = client.get(f"/api/projects/{pid}/material-rules").json()["rules"]
    rule = next(r for r in rules if r["system"] == "SAN" and r["location"] == "below_grade")
    assert rule["stick_length_ft"] == 20.0  # PVC as specified
    r = client.patch(f"/api/projects/{pid}/material-rules/{rule['key']}", json={"material": CI_HUB})
    assert r.status_code == 200, r.text
    try:
        out = r.json()
        assert (out["material_code"], out["stick_length_ft"], out["derived_stick_length_ft"]) == ("CI_HUB", 10.0, 20.0)
        lines = [ln for ln in _takeoff(client, run)["lines"]
                 if ln["category"] == "pipe" and ln["system"] == "SAN" and ln["material"] == CI_HUB]
        assert lines
        for ln in lines:
            assert ln["sticks"] == math.ceil(ln["quantity_with_waste"] / 10.0 - 1e-6), ln
        # an explicit stick length still wins
        out = client.patch(f"/api/projects/{pid}/material-rules/{rule['key']}", json={"stick_length_ft": 5}).json()
        assert out["stick_length_ft"] == 5.0
    finally:
        client.delete(f"/api/projects/{pid}/material-rules/{rule['key']}")
    assert client.get(f"/api/projects/{pid}/material-rules").json()["rules"][rules.index(rule)]["stick_length_ft"] == 20.0


# ------------------------------------------------------------------ riser marks

def test_resizing_the_pipe_at_a_riser_keeps_the_riser_line(client, run, ids):
    sid = ids["P1.1"]
    d = client.get(f"/api/sheets/{sid}").json()
    mark = next(f for f in d["fittings"] if f["type"] == "riser" and f["tag"] == "VS-2")
    size = mark["size_in"]

    def joins(p) -> bool:
        return any(math.dist(pt, (mark["x"], mark["y"])) <= 1.5 for pt in (p["points"][0], p["points"][-1]))

    arm = next(p for p in d["pipes"] if p["system"] == "VENT" and joins(p))
    before = {ln["description"]: ln["quantity"] for ln in _takeoff(client, run)["lines"] if ln["item_type"] == "riser"}
    r = client.patch(f"/api/pipes/{arm['id']}", json={"size_in": 1.5})
    assert r.status_code == 200, r.text
    try:
        after_mark = next(f for f in client.get(f"/api/sheets/{sid}").json()["fittings"] if f["id"] == mark["id"])
        assert (after_mark["size_in"], after_mark["system"], after_mark["status"]) == (size, "VENT", "auto")
        after = {ln["description"]: ln["quantity"] for ln in _takeoff(client, run)["lines"]
                 if ln["item_type"] == "riser"}
        assert after == before
    finally:
        client.patch(f"/api/pipes/{arm['id']}", json={"size_in": arm["size_in"]})


# ------------------------------------------------------------------ sheet count

def test_riser_diagram_is_not_counted_as_a_sheet_left_unanalyzed(client, run):
    """P2.1 (the riser diagram, no plan linework) is ruled out on purpose: the job and the
    Activity entry read "7 sheets (3 with piping)", not "3 of 7 sheets analyzed"."""
    from app.pipeline.orchestrator import RISER_NOTE

    riser = next(s for s in run.sheets if s["sheet_number"] == "P2.1")
    assert riser["status"] == "skipped" and RISER_NOTE in run.details[riser["id"]]["sheet"]["warnings"]
    ready = sum(1 for s in run.sheets if s["status"] == "ready")
    phrase = f"{len(run.sheets)} sheets ({ready} with piping)"
    assert run.job["message"].startswith(f"Analysis finished: {phrase}, "), run.job["message"]
    events = client.get(f"/api/projects/{run.project_id}/history", params={"entity_type": "document"}).json()
    analyzed = next(e for e in events if e["summary"].startswith("Analyzed "))
    assert f": {phrase}, " in analyzed["summary"], analyzed["summary"]
