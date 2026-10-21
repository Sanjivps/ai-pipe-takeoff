"""End to end: set_basic.pdf through the REAL pipeline, then each synthetic manual takeoff
(tests/fixtures/manual_takeoffs) through the comparison API.

The expected outcome (tests/fixtures/manual_takeoffs/expected.json) is what each manual
takeoff gives against a perfect takeoff. With the real detector the deliberate human
differences must still be found with the expected status, every system's pipe total must
match, and nearly every other row must match: the remaining differences are the
detector's own (they are what the feature is for).
"""
from __future__ import annotations

import io
from collections import Counter

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app import jobs
from app.main import create_app
from benchmark_helpers import MANUAL, expected, manual_files
from e2e_helpers import GENERATED, run_document

pytestmark = pytest.mark.filterwarnings("ignore::ResourceWarning")

#: Share of comparison rows (other than the deliberate differences) that must match.
MIN_MATCH_SHARE = 0.85


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    data = tmp_path_factory.mktemp("benchmark-e2e")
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


@pytest.fixture(scope="module")
def project(client):
    run = run_document(client, GENERATED / "set_basic.pdf", "set_basic")
    assert run.job["status"] == "done", run.job
    return run.project_id


@pytest.fixture(scope="module")
def comparisons(client, project):
    out = {}
    for name in manual_files():
        r = client.post(f"/api/projects/{project}/benchmarks", files={"file": (name, io.BytesIO((MANUAL / name).read_bytes()))})
        assert r.status_code == 201, r.text
        bench = r.json()
        c = client.get(f"/api/benchmarks/{bench['id']}/comparison")
        assert c.status_code == 200, c.text
        out[name] = (bench, c.json())
    return out


@pytest.mark.parametrize("name", manual_files())
def test_manual_takeoff_is_read_completely(comparisons, name):
    bench, _ = comparisons[name]
    exp = expected()["files"][name]
    assert not bench["warnings"]
    assert bench["stats"]["not_compared_by_reason"] == exp["not_compared"]
    assert {m["name"] for m in bench["mapping"] if not m["included"]} == set(exp.get("excluded_worksheets", []))
    assert bench["stats"]["compared"] >= 60


@pytest.mark.parametrize("name", manual_files())
def test_deliberate_differences_are_found(comparisons, name):
    _, c = comparisons[name]
    exp = expected()["files"][name]
    assert c["granularity"] == exp["granularity"]
    statuses = {row["key"]: row["status"] for row in c["rows"]}
    for key, status in exp["rows"].items():
        assert statuses.get(key) == status, (key, statuses.get(key))


@pytest.mark.parametrize("name", manual_files())
def test_everything_else_mostly_matches(comparisons, name):
    _, c = comparisons[name]
    exp = expected()["files"][name]
    others = [row for row in c["rows"] if row["key"] not in exp["rows"]]
    matched = sum(1 for row in others if row["status"] == "match")
    assert matched / len(others) >= MIN_MATCH_SHARE, Counter(row["status"] for row in others)
    # Pipe per system: the size typos stay inside their system, so every system total matches.
    assert {t["key"]: t["status"] for t in c["systems"]} == {t["key"]: "match" for t in c["systems"]}
    # Fixtures: exact except the deliberately missed one.
    fixtures = [row for row in others if row["category"] == "fixture"]
    assert fixtures and all(row["status"] == "match" for row in fixtures)
    total = next(t for t in c["categories"] if t["key"] == "pipe")
    assert abs(total["difference_pct"]) <= 1.0


def test_acceptance_and_traceability(comparisons):
    _, c = comparisons["estimator_a_single_sheet.xlsx"]
    checks = {a["id"]: a for a in c["acceptance"]}
    assert checks["total_lf"]["passed"] is True and checks["system_lf"]["passed"] is True
    assert checks["fixtures"]["passed"] is False  # the missed floor drain
    assert checks["valves"]["passed"] is False  # the ball valves that are not on the drawings
    assert checks["manual_read"]["passed"] is True
    vent = next(row for row in c["rows"] if row["key"] == "pipe|VENT||3|N")
    assert vent["our_sheets"] and not vent["manual_refs"]  # only in ours: where to look on the drawings
    typo = next(row for row in c["rows"] if row["key"] == "pipe|VENT||2|N")
    assert {ref["row"] for ref in typo["manual_refs"]} and typo["status"] == "under"


def test_exports_on_the_real_set(client, comparisons):
    bench, _ = comparisons["estimator_c_by_system.xlsx"]
    r = client.get(f"/api/benchmarks/{bench['id']}/comparison.xlsx")
    wb = load_workbook(io.BytesIO(r.content))
    assert wb["Comparison"].max_row > 60
    page = client.get(f"/api/benchmarks/{bench['id']}/report").text
    for sheet in ("G0.0", "MP1.0", "P1.0A", "P1.0B", "P1.1", "P2.0", "M1.0"):
        assert f"<td>{sheet}</td>" in page, sheet
    assert "Text layer" in page and "Not checked" not in page  # text read from the page cache
    md = client.get(f"/api/benchmarks/{bench['id']}/report?format=md").text
    assert "| 8\" Storm / Roof Drain | 0.0 LF | 113.0 LF |" in md


@pytest.mark.parametrize("fmt", ["xlsx", "csv"])
def test_our_own_export_reads_back_as_a_perfect_match(client, project, fmt):
    """Self-consistency on the real pipeline: the takeoff's own export, uploaded as the manual
    takeoff, matches on every row (its repeated tabs, hangers and subtotals are left out)."""
    export = client.get(f"/api/projects/{project}/export.{fmt}")
    assert export.status_code == 200
    r = client.post(f"/api/projects/{project}/benchmarks", files={"file": (f"own.{fmt}", io.BytesIO(export.content))})
    assert r.status_code == 201, r.text
    bench = r.json()
    c = client.get(f"/api/benchmarks/{bench['id']}/comparison").json()
    assert c["rows"] and {row["status"] for row in c["rows"]} == {"match"}, Counter(row["status"] for row in c["rows"])
    takeoff = client.get(f"/api/projects/{project}/takeoff").json()
    counted = [line for line in takeoff["lines"] if line["category"] != "hanger"]
    assert bench["stats"]["compared"] == len(counted)
    assert c["pipe_agreement_pct"] == 100.0
