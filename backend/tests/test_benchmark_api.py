"""HTTP API of the manual-takeoff comparison (/api/projects/{id}/benchmarks, /api/benchmarks/...).

Runs against the fake pipeline of tests/api_helpers.py: the plan sheet carries 10 LF of 4"
sanitary, 5 LF of 2" vent, a 4" sanitary elbow and tee and one water closet.
"""
from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app import jobs
from app.main import create_app
from app.services import benchmarks as service
from api_helpers import make_pdf, standard_pipeline, upload, wait_job

MANUAL_CSV = (
    'Description,Qty,Unit,Sheet\n'
    '"4"" SAN PVC DWV",10,LF,P1\n'
    '"2"" VENT",7,LF,P1\n'
    '"4"" 90 ELL SAN",1,EA,P1\n'
    '"4"" TEE, SAN",2,EA,P1\n'
    'WATER CLOSET WC-1,1,EA,P1\n'
    '"3/4"" BALL VALVE",2,EA,P1\n'
    'PIPE INSULATION,10,LF,P1\n'
    'TOTAL,33,,\n'
).encode()


@pytest.fixture(autouse=True)
def _no_spa(monkeypatch, tmp_path):
    monkeypatch.setenv("FRONTEND_DIST", str(tmp_path / "no-dist"))


@pytest.fixture()
def client(data_dir, monkeypatch):
    standard_pipeline().install(monkeypatch)
    with TestClient(create_app()) as c:
        yield c
    jobs.wait_all(10)
    jobs.shutdown(wait=True)


@pytest.fixture()
def project(client):
    pid = client.post("/api/projects", json={"name": "Clinic <B>"}).json()["id"]
    r = upload(client, pid, make_pdf(2))
    assert r.status_code == 201, r.text
    assert wait_job(client, r.json()["job"]["id"])["status"] == "done"
    return pid


def _upload_manual(client, pid, data=MANUAL_CSV, filename="manual.csv", **form):
    return client.post(f"/api/projects/{pid}/benchmarks", files={"file": (filename, io.BytesIO(data))}, data=form)


@pytest.fixture()
def bench(client, project):
    r = _upload_manual(client, project)
    assert r.status_code == 201, r.text
    return r.json()


# ============================================================================ upload

def test_upload_reads_the_file(client, project, bench):
    assert bench["name"] == "manual" and bench["filename"] == "manual.csv" and bench["project_id"] == project
    assert bench["mapping"] == [{
        "name": "manual", "included": True, "header_row": 1,
        "columns": {"description": 0, "quantity": 1, "unit": 2, "sheet": 3}, "detected": True, "note": None,
    }]
    assert bench["stats"] == {
        "rows_read": 8, "lines": 8, "compared": 6, "not_compared": 2,
        "by_category": {"pipe": 2, "fitting": 2, "fixture": 1, "valve": 1},
        "not_compared_by_reason": {"insulation": 1, "subtotal": 1},
    }
    first = bench["lines"][0]
    assert (first["row"], first["category"], first["system"], first["size_in"], first["quantity"], first["sheet_ref"]) == (
        2, "pipe", "SAN", 4.0, 10.0, "P1")
    assert bench["previews"][0]["rows"][0] == ["Description", "Qty", "Unit", "Sheet"]
    assert bench["settings"]["pipe_tolerance_pct"] == 5.0
    listed = client.get(f"/api/projects/{project}/benchmarks").json()
    assert [b["id"] for b in listed] == [bench["id"]] and "lines" not in listed[0]
    assert client.get(f"/api/benchmarks/{bench['id']}").json()["lines"] == bench["lines"]
    r = client.get(f"/api/benchmarks/{bench['id']}/file")
    assert r.status_code == 200 and r.content == MANUAL_CSV


def test_upload_with_a_name(client, project):
    r = _upload_manual(client, project, name="  Estimator A  ")
    assert r.json()["name"] == "Estimator A"


@pytest.mark.parametrize(
    "data, filename, status, words",
    [
        (b"", "m.csv", 422, "empty"),
        (b"\xd0\xcf\x11\xe0", "m.xls", 415, ".xls"),
        (b"%PDF-1.7 drawing", "m.pdf", 415, "Excel"),
        (b"PK\x03\x04garbage", "m.xlsx", 422, "Couldn’t read this Excel file"),
        (b"just text", "m.docx", 415, "Excel"),
    ],
)
def test_upload_errors(client, project, data, filename, status, words):
    r = _upload_manual(client, project, data, filename)
    assert r.status_code == status and words in r.json()["detail"]


def test_upload_size_limit(client, project, monkeypatch):
    monkeypatch.setattr(service, "MAX_BENCHMARK_BYTES", 100)
    r = _upload_manual(client, project)
    assert r.status_code == 413


def test_not_found(client):
    assert client.post("/api/projects/" + "0" * 32 + "/benchmarks", files={"file": ("m.csv", b"x")}).status_code == 404
    for path in ("", "/comparison", "/comparison.xlsx", "/report", "/file"):
        assert client.get("/api/benchmarks/" + "0" * 32 + path).status_code == 404
    assert client.get(f"/api/projects/{'0' * 32}/benchmarks").status_code == 404


# ======================================================================== comparison

def test_comparison(client, project, bench):
    r = client.get(f"/api/benchmarks/{bench['id']}/comparison")
    assert r.status_code == 200, r.text
    c = r.json()
    statuses = {row["key"]: row["status"] for row in c["rows"]}
    assert statuses == {
        "pipe|SAN||4|N": "match",
        "pipe|VENT||2|N": "under",
        "pipe|UNKNOWN||1|N": "extra",  # the fake detector's pipe with an unknown system
        "fitting|SAN|elbow_90|4|N": "match",
        "fitting|SAN|tee|4|N": "under",
        "valve|*|valve|0.75|N": "missing",
        "fixture|*|water_closet||N": "match",
    }
    assert c["granularity"] == {"fitting": "system", "valve": "all"}
    san = next(row for row in c["rows"] if row["key"] == "pipe|SAN||4|N")
    assert san["our_sheets"] and san["manual_refs"][0]["sheet_ref"] == "P1"
    assert [ref["kind"] for ref in san["our_items"]] == ["pipe"]  # opens on the drawing
    wc = next(row for row in c["rows"] if row["key"] == "fixture|*|water_closet||N")
    assert [ref["kind"] for ref in wc["our_items"]] == ["fixture"]
    assert [x["reason_code"] for x in c["not_compared"]] == ["insulation", "subtotal"]
    assert {t["key"]: t["status"] for t in c["categories"]} == {
        "pipe": "under", "fitting": "under", "valve": "missing", "fixture": "match"}
    assert c["include_existing"] is False
    assert c["correction"]["additions"] == 0
    ids = [a["id"] for a in c["acceptance"]]
    assert ids[:5] == ["total_lf", "system_lf", "size_lf", "fixtures", "fittings"] and "review_time" in ids


def test_comparison_follows_corrections(client, project, bench):
    """Drawing the missing 2 LF of vent on the sheet turns the vent row into a match."""
    sheet = client.get(f"/api/projects/{project}/sheets").json()[0]
    r = client.post(f"/api/sheets/{sheet['id']}/pipes", json={"points": [[100, 400], [136, 400]], "system": "VENT", "size_in": 2.0})
    assert r.status_code == 201, r.text
    c = client.get(f"/api/benchmarks/{bench['id']}/comparison").json()
    vent = next(row for row in c["rows"] if row["key"] == "pipe|VENT||2|N")
    assert (vent["ours"], vent["status"]) == (7.0, "match")
    effort = c["correction"]
    assert effort["additions"] == 1 and effort["sheets"][0]["additions"] == 1


def test_settings_and_name(client, bench):
    bid = bench["id"]
    r = client.patch(f"/api/benchmarks/{bid}", json={"name": "Estimator B", "settings": {"pipe_tolerance_pct": 50, "fitting_tolerance_pct": 60}})
    assert r.status_code == 200 and r.json()["name"] == "Estimator B" and r.json()["settings"]["pipe_tolerance_pct"] == 50
    c = client.get(f"/api/benchmarks/{bid}/comparison").json()
    statuses = {row["key"]: row["status"] for row in c["rows"]}
    assert statuses["pipe|VENT||2|N"] == "match" and statuses["fitting|SAN|tee|4|N"] == "match"
    assert client.patch(f"/api/benchmarks/{bid}", json={"name": "  "}).status_code == 422
    assert client.patch(f"/api/benchmarks/{bid}", json={"settings": {"pipe_tolerance_pct": -1}}).status_code == 422


def test_existing_setting(client, bench):
    r = client.patch(f"/api/benchmarks/{bench['id']}", json={"settings": {"include_existing": True}})
    assert r.status_code == 200
    assert client.get(f"/api/benchmarks/{bench['id']}/comparison").json()["include_existing"] is True


def test_mapping_edit_rereads_the_file(client, bench):
    bid = bench["id"]
    mapping = bench["mapping"][0]
    # Without the Unit column the valve and fixture counts still read as EA, pipe as LF (assumed).
    edited = {**mapping, "columns": {"description": 0, "quantity": 1}}
    r = client.patch(f"/api/benchmarks/{bid}", json={"mapping": [edited]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["mapping"][0]["detected"] is False and body["mapping"][0]["columns"] == {"description": 0, "quantity": 1}
    vent = next(x for x in body["lines"] if x["row"] == 3)
    assert vent["unit"] == "LF" and any("Unit not stated" in n for n in vent["notes"])
    assert vent["sheet_ref"] is None
    # Leaving the worksheet out reads nothing.
    r = client.patch(f"/api/benchmarks/{bid}", json={"mapping": [{**edited, "included": False}]})
    assert r.json()["stats"]["lines"] == 0 and r.json()["warnings"]
    # Re-detect restores the automatic mapping.
    r = client.patch(f"/api/benchmarks/{bid}", json={"redetect": True})
    assert r.json()["mapping"] == bench["mapping"] and r.json()["stats"] == bench["stats"]


@pytest.mark.parametrize(
    "change, words",
    [
        ({"name": "Nope"}, "no worksheet"),
        ({"columns": {"description": 9}}, "Column 10 does not exist"),
        ({"header_row": 99}, "Row 99 does not exist"),
    ],
)
def test_mapping_validation(client, bench, change, words):
    m = {**bench["mapping"][0], **change}
    r = client.patch(f"/api/benchmarks/{bench['id']}", json={"mapping": [m]})
    assert r.status_code == 422 and words in r.json()["detail"]


def test_mapping_rejects_unknown_roles(client, bench):
    m = {**bench["mapping"][0], "columns": {"price": 1}}
    assert client.patch(f"/api/benchmarks/{bench['id']}", json={"mapping": [m]}).status_code == 422


# ============================================================================ exports

def test_comparison_workbook(client, bench):
    r = client.get(f"/api/benchmarks/{bench['id']}/comparison.xlsx")
    assert r.status_code == 200
    assert 'filename="clinic-b-comparison-' in r.headers["content-disposition"]
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Summary", "Comparison", "Manual lines", "Correction effort"]
    assert wb["Comparison"].max_row == 8  # header + 7 rows


def test_feasibility_report(client, bench):
    r = client.get(f"/api/benchmarks/{bench['id']}/report")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert "default-src 'none'" in r.headers["content-security-policy"]
    assert "content-disposition" not in r.headers  # shown in the app
    page = r.text
    assert "Feasibility report — Clinic &lt;B&gt;" in page and "<script" not in page
    for section in ("1. Drawing set", "4. Discrepancies", "7. Proposed acceptance checklist"):
        assert section in page
    r = client.get(f"/api/benchmarks/{bench['id']}/report?download=true")
    assert "feasibility-report" in r.headers["content-disposition"] and r.headers["content-disposition"].endswith('.html"')
    r = client.get(f"/api/benchmarks/{bench['id']}/report?format=md")
    assert r.headers["content-type"].startswith("text/markdown")
    assert r.headers["content-disposition"].endswith('.md"')
    assert r.text.startswith("# Feasibility report — Clinic \\<B\\>")
    assert client.get(f"/api/benchmarks/{bench['id']}/report?format=pdf").status_code == 422


# ============================================================================= delete

def test_delete(client, project, bench):
    directory = service.benchmark_dir(project, bench["id"])
    assert directory.is_dir()
    assert client.delete(f"/api/benchmarks/{bench['id']}").status_code == 204
    assert not directory.exists()
    assert client.get(f"/api/benchmarks/{bench['id']}").status_code == 404
    assert client.get(f"/api/projects/{project}/benchmarks").json() == []


def test_project_delete_removes_benchmarks(client, project, bench):
    assert client.delete(f"/api/projects/{project}").status_code == 204
    assert client.get(f"/api/benchmarks/{bench['id']}").status_code == 404


def test_missing_file_still_compares(client, project, bench):
    service.source_path(type("B", (), {"project_id": project, "id": bench["id"], "stored_name": "source.csv"})()).unlink()
    assert client.get(f"/api/benchmarks/{bench['id']}/comparison").status_code == 200
    detail = client.get(f"/api/benchmarks/{bench['id']}").json()
    assert detail["previews"] == [] and any("no longer on the server" in w for w in detail["warnings"])
    r = client.patch(f"/api/benchmarks/{bench['id']}", json={"redetect": True})
    assert r.status_code == 422
    assert client.get(f"/api/benchmarks/{bench['id']}/file").status_code == 404


# ======================================================================== history

def test_correction_effort_from_the_change_history():
    """Read from an ``audit_events`` table shaped like the change history's (no ORM model needed)."""
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE audit_events (id INTEGER PRIMARY KEY, project_id TEXT, sheet_id TEXT, sheet_label TEXT, "
            "entity_type TEXT, action TEXT, item_count INTEGER, actor_name TEXT, created_at DATETIME)"
        ))
        t0 = datetime(2026, 10, 1, 9, 0, tzinfo=timezone.utc).replace(tzinfo=None)
        rows = [
            ("s1", "P1.0A", "document", "analyze", 0, "System", 0),  # automatic: ignored
            ("s1", "P1.0A", "pipe", "create", 0, "Ann", 1),
            ("s1", "P1.0A", "pipe", "update", 0, "Ann", 2),
            ("s1", "P1.0A", "sheet", "delete", 3, "Ann", 3),  # bulk delete of 3 items
            ("s1", "P1.0A", "fixture", "find_similar", 4, "Ann", 4),
            ("s1", "P1.0A", "sheet", "verify", 0, "Ann", 60),  # an hour later: break capped
            ("s2", "P1.1", "scale", "scale", 0, "Ann", 61),
            ("x", "OTHER", "pipe", "create", 0, "Ann", 62),
        ]
        for i, (sid, label, entity, action, n, actor, minute) in enumerate(rows):
            conn.execute(
                text("INSERT INTO audit_events VALUES (:id, :pid, :sid, :label, :entity, :action, :n, :actor, :at)"),
                {"id": i + 1, "pid": "other" if sid == "x" else "p", "sid": sid, "label": label, "entity": entity,
                 "action": action, "n": n, "actor": actor, "at": t0 + timedelta(minutes=minute)},
            )
    with Session(engine) as session:
        effort = service._history_effort(session, "p", {"s1": "P1.0A"})
    assert effort is not None and effort.source == "history"
    by_sheet = {s.sheet: s for s in effort.sheets}
    a = by_sheet["P1.0A"]
    assert (a.additions, a.edits, a.deletions, a.verified, a.other) == (5, 1, 3, 1, 0)
    assert a.active_minutes == pytest.approx(1 + 1 + 1 + 1 + 5)  # first change + 3 one-minute gaps + capped break
    assert by_sheet["P1.1"].other == 1
    assert (effort.additions, effort.deletions, effort.events) == (5, 3, 6)


def test_correction_effort_without_history_table():
    engine = create_engine("sqlite://")
    with Session(engine) as session:
        assert service._history_effort(session, "p", {}) is None


def test_streamed_upload_is_cut_off_at_the_server_limit(client, project):
    """The upload-size middleware guards manual takeoffs too (before the body is spooled)."""
    r = client.post(
        f"/api/projects/{project}/benchmarks",
        files={"file": ("big.csv", io.BytesIO(b"x" * 10))},
        headers={"Content-Length": str(10**12)},
    )
    assert r.status_code == 413
