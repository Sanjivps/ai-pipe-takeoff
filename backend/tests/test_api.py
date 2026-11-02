"""Service / HTTP API tests (FastAPI TestClient, fake pipeline — see tests/api_helpers.py)."""
from __future__ import annotations

import io
import json
import math
import sys
from pathlib import Path

import pikepdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

import pdf_testkit as kit
from api_helpers import (
    QUARTER_INCH,
    FakePipeline,
    make_pdf,
    standard_pipeline,
    upload,
    wait_job,
)
from app import db, jobs, storage
from app.config import reset_settings
from app.main import create_app
from app.models import Document, Fitting, Fixture, Job, Pipe, Project, Sheet
from app.pipeline.orchestrator import (
    INVALID_PIPES_WARNING,
    NO_SCALE_WARNING,
    RASTER_WARNING,
    SHEET_FAILED_WARNING,
    step_failed_warning,
)
from app.pipeline.types import PipeDetectionResult, SheetMeta
from app.services import scales
from tests.timing import budget


# ------------------------------------------------------------------------ fixtures

@pytest.fixture(autouse=True)
def _no_spa(monkeypatch, tmp_path):
    """Never serve a real frontend build in these tests (another engineer may have built one)."""
    monkeypatch.setenv("FRONTEND_DIST", str(tmp_path / "no-dist"))


@pytest.fixture()
def pipeline(monkeypatch) -> FakePipeline:
    fp = standard_pipeline()
    fp.install(monkeypatch)
    return fp


@pytest.fixture()
def client(data_dir, pipeline):
    app = create_app()
    with TestClient(app) as c:
        yield c
    jobs.wait_all(10)
    jobs.shutdown(wait=True)


def _project(client, name: str = "Redwood Clinic") -> str:
    r = client.post("/api/projects", json={"name": name, "client": "ACME Mechanical"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


@pytest.fixture()
def analyzed(client):
    """A project with one analyzed 2-page document (page 0 vector plan, page 1 raster)."""
    pid = _project(client)
    r = upload(client, pid, make_pdf(2), filename="../../Plumbing Set.pdf")
    assert r.status_code == 201, r.text
    body = r.json()
    job = wait_job(client, body["job"]["id"])
    assert job["status"] == "done", job
    sheets = client.get(f"/api/projects/{pid}/sheets").json()
    return {"pid": pid, "doc": body["document"], "job": job, "sheets": sheets, "plan": sheets[0], "raster": sheets[1]}


def _detail(client, sheet_id: str) -> dict:
    r = client.get(f"/api/sheets/{sheet_id}")
    assert r.status_code == 200, r.text
    return r.json()


def _pipe_by_system(detail: dict, system: str) -> dict:
    return next(p for p in detail["pipes"] if p["system"] == system)


# ---------------------------------------------------------------------------- meta

def test_health_and_meta(client):
    h = client.get("/api/health").json()
    assert h["status"] == "ok" and h["llm_available"] is False and h["version"]
    m = client.get("/api/meta").json()
    assert {s["code"] for s in m["systems"]} >= {"SAN", "VENT", "CW", "UNKNOWN"}
    assert m["llm_available"] is False
    assert any(s["label"] == '3/4"' for s in m["nominal_sizes"])


def test_llm_available_reflects_module(client, pipeline):
    pipeline.llm_available = True
    assert client.get("/api/health").json()["llm_available"] is True


def test_meta_says_why_ai_is_off(client, pipeline):
    m = client.get("/api/meta").json()
    assert m["llm_available"] is False and m["llm_reason"] == "no_key"
    for reason in ("disabled_by_server", "key_rejected"):
        pipeline.llm_reason = reason
        assert client.get("/api/meta").json()["llm_reason"] == reason
    pipeline.llm_available = True
    m = client.get("/api/meta").json()
    assert m["llm_available"] is True and m["llm_reason"] is None


def test_project_stats_count_included_and_reviewed_sheets(client, analyzed):
    pid, plan, raster = analyzed["pid"], analyzed["plan"]["id"], analyzed["raster"]["id"]
    stats = client.get(f"/api/projects/{pid}").json()["stats"]
    assert (stats["sheets"], stats["sheets_included"], stats["sheets_included_reviewed"]) == (2, 2, 0)
    client.patch(f"/api/sheets/{plan}", json={"reviewed": True})
    client.patch(f"/api/sheets/{raster}", json={"reviewed": True, "included": False})
    stats = client.get(f"/api/projects/{pid}").json()["stats"]
    assert stats["sheets_reviewed"] == 2  # every reviewed sheet
    assert (stats["sheets_included"], stats["sheets_included_reviewed"]) == (1, 1)
    listed = next(p for p in client.get("/api/projects").json() if p["id"] == pid)["stats"]
    assert listed == stats


def test_sheet_counts_split_new_and_existing_pipe(client, analyzed):
    sid, pid = analyzed["plan"]["id"], analyzed["pid"]
    before = _detail(client, sid)["sheet"]["counts"]
    assert before["existing_pipe_ft"] == 0
    client.post(f"/api/sheets/{sid}/pipes",
                json={"points": [[100, 500], [280, 500]], "system": "SAN", "size_in": 4, "existing": True})
    counts = _detail(client, sid)["sheet"]["counts"]
    assert counts["pipe_ft"] == pytest.approx(before["pipe_ft"])  # new pipe only
    assert counts["existing_pipe_ft"] == pytest.approx(10.0)
    listed = next(s for s in client.get(f"/api/projects/{pid}/sheets").json() if s["id"] == sid)["counts"]
    assert listed["pipe_ft"] == pytest.approx(counts["pipe_ft"])
    assert listed["existing_pipe_ft"] == pytest.approx(10.0)


# ------------------------------------------------------------------------ projects

def test_project_crud(client):
    a = _project(client, "First")
    b = _project(client, "Second")
    listed = client.get("/api/projects").json()
    assert [p["id"] for p in listed][:2] == [b, a]  # newest first
    assert listed[0]["stats"]["documents"] == 0
    assert listed[0]["created_at"].endswith("Z") or "+00:00" in listed[0]["created_at"]

    assert client.post("/api/projects", json={"name": "   "}).status_code == 422
    assert client.post("/api/projects", json={}).status_code == 422

    r = client.patch(f"/api/projects/{a}", json={"name": " Renamed ", "notes": "bid 11/3"})
    assert r.status_code == 200
    assert r.json()["name"] == "Renamed" and r.json()["notes"] == "bid 11/3" and r.json()["client"] == "ACME Mechanical"
    assert client.patch(f"/api/projects/{a}", json={"name": ""}).status_code == 422
    assert client.patch(f"/api/projects/{a}", json={"client": None}).json()["client"] is None

    assert client.delete(f"/api/projects/{a}").status_code == 204
    assert client.get(f"/api/projects/{a}").status_code == 404
    assert client.delete(f"/api/projects/{a}").status_code == 404


def test_settings_defaults_and_roundtrip(client):
    pid = _project(client)
    s = client.get(f"/api/projects/{pid}/settings").json()
    assert s["waste_factor_pct"] == 10.0 and s["use_llm"] is True
    assert s["materials"], "empty materials should be filled with the catalog defaults"

    body = {
        **s,
        "waste_factor_pct": 5,
        "include_existing": True,
        "materials": [{"system": "san", "material": "Cast Iron No-Hub", "stick_length_ft": 10}],
        "style_overrides": {"w0.50|#808080||A-WALL": None, "w1.40|#000000||P": "cw", "w2|#000000||X": "auto"},
    }
    r = client.put(f"/api/projects/{pid}/settings", json=body)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["waste_factor_pct"] == 5 and out["include_existing"] is True
    assert out["materials"] == [
        {"system": "SAN", "min_size_in": 0.0, "max_size_in": 99.0, "material": "Cast Iron No-Hub",
         "stick_length_ft": 10.0, "unit_cost_per_ft": 0.0}
    ]
    assert out["style_overrides"] == {"w0.50|#808080||A-WALL": None, "w1.40|#000000||P": "CW"}
    assert client.get(f"/api/projects/{pid}/settings").json() == out

    assert client.put(f"/api/projects/{pid}/settings", json={**body, "waste_factor_pct": -1}).status_code == 422
    bad_mat = {**body, "materials": [{"system": "LAVA", "material": "x"}]}
    assert client.put(f"/api/projects/{pid}/settings", json=bad_mat).status_code == 422
    assert client.put(f"/api/projects/{pid}/settings", json={**body, "style_overrides": {"k": "NOPE"}}).status_code == 422
    assert client.get("/api/projects/0123/settings").status_code == 404


# ------------------------------------------------------------------------- uploads

def test_upload_validation(client):
    pid = _project(client)
    r = upload(client, pid, b"hello, not a pdf" * 100, filename="notes.pdf")
    assert r.status_code == 415
    assert upload(client, pid, b"", filename="empty.pdf").status_code == 422
    r = upload(client, pid, b"%PDF-1.7\nthis is not really a pdf\n%%EOF", filename="broken.pdf")
    assert r.status_code == 422
    assert upload(client, "f" * 32, make_pdf(1)).status_code == 404
    # nothing was left behind
    assert client.get(f"/api/projects/{pid}/documents").json() == []
    docs_dir = storage.project_dir(pid) / "documents"
    assert not docs_dir.exists() or not any(docs_dir.iterdir())


def test_upload_rejects_encrypted_pdf(client, tmp_path):
    pid = _project(client)
    doc = kit.Document()
    doc.new_page()
    locked = tmp_path / "locked.pdf"
    doc.save(locked, owner_pw="o", user_pw="u")
    data = locked.read_bytes()
    r = upload(client, pid, data)
    assert r.status_code == 422 and r.json()["detail"].startswith("This PDF is password-protected.")


def test_upload_size_limit(data_dir, pipeline, monkeypatch):
    monkeypatch.setenv("MAX_UPLOAD_MB", "1")
    with TestClient(create_app()) as c:
        pid = _project(c)
        pdf = make_pdf(1)
        # 1.5 MB: passes the Content-Length guard (limit + framing slack), stopped while streaming
        r = upload(c, pid, pdf + b"0" * (1536 * 1024))
        assert r.status_code == 413
        # 3 MB: rejected from the Content-Length header before the body is read
        r = upload(c, pid, pdf + b"0" * (3 * 1024 * 1024))
        assert r.status_code == 413 and r.json()["detail"] == (
            "This file is larger than the 1 MB limit. Split the set into smaller PDFs and upload them separately.")
        assert c.get(f"/api/projects/{pid}/documents").json() == []


def test_upload_page_limit(data_dir, pipeline, monkeypatch):
    monkeypatch.setenv("MAX_PAGES", "3")
    with TestClient(create_app()) as c:
        pid = _project(c)
        r = upload(c, pid, make_pdf(4))
        assert r.status_code == 413
        detail = r.json()["detail"]
        assert detail == ("This PDF has 4 sheets, more than the 3 allowed in one upload. "
                          "Split the set into smaller PDFs and upload them separately.")
        assert c.get(f"/api/projects/{pid}/documents").json() == []
        assert not any((data_dir / "projects" / pid / "documents").glob("*/upload.part"))
        assert c.get("/api/meta").json()["max_pages"] == 3
        r = upload(c, pid, make_pdf(3))
        assert r.status_code == 201
        wait_job(c, r.json()["job"]["id"])


def test_chunked_upload_is_stopped_at_the_limit(data_dir, pipeline, monkeypatch):
    """No Content-Length (chunked): the body is counted while it streams and the request is
    refused once past the limit, instead of spooling the whole stream to disk first."""
    import asyncio

    monkeypatch.setenv("MAX_UPLOAD_MB", "1")
    app = create_app()
    with TestClient(app) as c:
        pid = _project(c)
    boundary = "xyzzy"
    head = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"big.pdf\"\r\n"
            "Content-Type: application/pdf\r\n\r\n%PDF-1.4\n").encode()
    chunks = [head] + [b"0" * (256 * 1024)] * 40 + [f"\r\n--{boundary}--\r\n".encode()]  # ~10 MB
    read = {"n": 0}
    sent: list[dict] = []

    async def receive():
        i = read["n"]
        read["n"] += 1
        if i < len(chunks):
            return {"type": "http.request", "body": chunks[i], "more_body": i < len(chunks) - 1}
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
        "path": f"/api/projects/{pid}/documents", "raw_path": f"/api/projects/{pid}/documents".encode(),
        "query_string": b"", "root_path": "", "client": ("127.0.0.1", 1), "server": ("testserver", 80),
        "headers": [(b"host", b"testserver"), (b"transfer-encoding", b"chunked"),
                    (b"content-type", f"multipart/form-data; boundary={boundary}".encode())],
    }
    asyncio.run(app(scope, receive, send))
    start = next(m for m in sent if m["type"] == "http.response.start")
    assert start["status"] == 413
    assert read["n"] <= 10, read  # stopped at the limit + framing slack (~2 MB), not after all 10 MB
    with TestClient(app) as c:
        assert c.get(f"/api/projects/{pid}/documents").json() == []


def test_duplicate_upload_is_refused(client):
    pid = _project(client)
    data = make_pdf(1)
    first = upload(client, pid, data, filename="Plumbing.pdf")
    assert first.status_code == 201
    wait_job(client, first.json()["job"]["id"])
    again = upload(client, pid, data, filename="Plumbing copy.pdf")
    assert again.status_code == 409
    assert again.json()["detail"].startswith("This file is already in the project as Plumbing.pdf (uploaded ")
    assert len(client.get(f"/api/projects/{pid}/documents").json()) == 1
    # another project, or an explicit override, is fine
    assert upload(client, _project(client, "Other"), data).status_code == 201
    forced = client.post(f"/api/projects/{pid}/documents?allow_duplicate=true",
                         files={"file": ("again.pdf", io.BytesIO(data), "application/pdf")})
    assert forced.status_code == 201
    wait_job(client, forced.json()["job"]["id"])


def test_failed_document_can_be_analyzed_again(client, analyzed):
    pid, doc_id = analyzed["pid"], analyzed["doc"]["id"]
    assert client.post(f"/api/documents/{doc_id}/reanalyze").status_code == 409  # ready: nothing to retry
    with db.session_scope() as s:  # the server died mid-analysis
        s.get(Job, analyzed["job"]["id"]).status = "running"
        s.get(Document, doc_id).status = "processing"
    jobs.recover_interrupted_jobs()
    assert client.get(f"/api/projects/{pid}/documents").json()[0]["status"] == "error"
    assert {s["status"] for s in client.get(f"/api/projects/{pid}/sheets").json()} <= {"error", "ready", "skipped"}

    r = client.post(f"/api/documents/{doc_id}/reanalyze")
    assert r.status_code == 202, r.text
    assert r.json()["kind"] == "analyze_document" and r.json()["document_id"] == doc_id
    # a second retry while the first runs is refused
    with db.session_scope() as s:
        s.get(Document, doc_id).status = "error"
    assert client.post(f"/api/documents/{doc_id}/reanalyze").status_code == 409
    assert wait_job(client, r.json()["id"])["status"] == "done"
    doc = client.get(f"/api/projects/{pid}/documents").json()[0]
    assert doc["status"] == "ready" and doc["error"] is None
    sheets = client.get(f"/api/projects/{pid}/sheets").json()
    assert len(sheets) == 2 and {s["status"] for s in sheets} <= {"ready", "skipped"}
    assert client.post(f"/api/documents/{'e' * 32}/reanalyze").status_code == 404


def test_host_check_password_and_docs_switch(data_dir, pipeline, monkeypatch):
    import base64

    with TestClient(create_app()) as c:
        assert c.get("/api/projects", headers={"Host": "attacker.example"}).status_code == 400
        assert c.get("/api/projects", headers={"Host": "localhost:8000"}).status_code == 200
        assert c.get("/api/docs").status_code == 200

    monkeypatch.setenv("APP_PASSWORD", "s3cret")
    monkeypatch.setenv("API_DOCS", "0")
    with TestClient(create_app()) as c:
        r = c.get("/api/projects")
        assert r.status_code == 401 and r.headers["www-authenticate"].startswith("Basic")
        assert c.get("/api/health").status_code == 200  # container health check stays open

        def auth(pw: str) -> dict:
            return {"Authorization": "Basic " + base64.b64encode(f"anyone:{pw}".encode()).decode()}

        assert c.get("/api/projects", headers=auth("wrong")).status_code == 401
        assert c.get("/api/projects", headers={"Authorization": "Basic !!!"}).status_code == 401
        assert c.get("/api/projects", headers=auth("s3cret")).status_code == 200
        assert c.get("/api/docs", headers=auth("s3cret")).status_code == 404


def test_large_responses_are_compressed(client, analyzed):
    r = client.get(f"/api/projects/{analyzed['pid']}/sheets", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200 and r.headers.get("content-encoding") == "gzip"


def test_editing_an_item_a_reanalysis_just_replaced_is_a_404(client, analyzed, monkeypatch):
    from app.services import items as items_service

    pipe = _detail(client, analyzed["plan"]["id"])["pipes"][0]
    original = items_service.update_pipe

    def racing_update(session, row, body):
        with db.session_scope() as s:  # the re-analysis worker commits its delete in between
            s.execute(Pipe.__table__.delete().where(Pipe.id == row.id))
        return original(session, row, body)

    monkeypatch.setattr(items_service, "update_pipe", racing_update)
    r = client.patch(f"/api/pipes/{pipe['id']}", json={"size_in": 2})
    assert r.status_code == 404 and "re-analysis" in r.json()["detail"]


def test_control_characters_in_text_never_break_the_excel_export(client, analyzed):
    sid = analyzed["plan"]["id"]
    r = client.patch(f"/api/sheets/{sid}", json={"title": "PLAN\u0001 LEVEL 1"})
    assert r.json()["title"] == "PLAN LEVEL 1"
    with db.session_scope() as s:  # e.g. read by the AI from a scan
        s.get(Sheet, sid).title = "PLAN\x02 LEVEL 2"
    assert client.get(f"/api/projects/{analyzed['pid']}/export.xlsx").status_code == 200


# ------------------------------------------------------------------------ analysis

def test_upload_analyzes_document(client, analyzed, pipeline):
    pid, plan, raster = analyzed["pid"], analyzed["plan"], analyzed["raster"]
    job = analyzed["job"]
    assert job["kind"] == "analyze_document" and job["progress"] == 1.0 and job["finished_at"]
    assert job["message"].startswith("Analysis finished: 1 of 2 sheets analyzed, ")

    docs = client.get(f"/api/projects/{pid}/documents").json()
    assert len(docs) == 1
    assert docs[0]["filename"] == "Plumbing Set.pdf"
    assert docs[0]["status"] == "ready" and docs[0]["kind"] == "mixed" and docs[0]["page_count"] == 2

    assert [s["page_index"] for s in analyzed["sheets"]] == [0, 1]
    assert plan["status"] == "ready" and plan["sheet_number"] == "P1.0" and plan["discipline"] == "plumbing"
    assert plan["image_url"] == f"/api/sheets/{plan['id']}/image"
    assert plan["thumb_url"] == f"/api/sheets/{plan['id']}/thumb"
    assert plan["scale"]["pts_per_ft"] == QUARTER_INCH
    assert [v["kind"] for v in plan["views"]] == ["plan", "riser"]
    assert plan["views"][1]["scale"]["nts"] is True
    assert plan["counts"]["pipes"] == 4 and plan["counts"]["fittings"] == 2 and plan["counts"]["fixtures"] == 1
    assert "2 detected items could not be read and were left out." in plan["warnings"]

    assert raster["status"] == "skipped" and raster["is_raster"] is True
    assert RASTER_WARNING in raster["warnings"]
    assert raster["included"] is True

    detail = _detail(client, plan["id"])
    san = _pipe_by_system(detail, "SAN")
    assert san["length_ft"] == pytest.approx(10.0) and san["size_label"] == '4"'
    assert san["source"] == "auto" and san["status"] == "auto" and san["view_id"] == 1
    vent = _pipe_by_system(detail, "VENT")
    assert vent["size_in"] == 2.0 and vent["length_ft"] == pytest.approx(5.0)
    assert _pipe_by_system(detail, "CW")["length_ft"] is None  # NTS riser
    unknown = _pipe_by_system(detail, "UNKNOWN")
    assert unknown["length_ft"] == pytest.approx(math.hypot(10, 10) / QUARTER_INCH, abs=1e-3)
    tee = next(f for f in detail["fittings"] if f["type"] == "tee")
    assert tee["size_label"] == '4" x 2"'
    assert detail["fixtures"][0]["type"] == "water_closet" and detail["fixtures"][0]["tag"] == "WC"
    assert detail["style_stats"][0]["classification"] == "SAN"
    assert detail["sheet"]["counts"]["pipe_ft"] == pytest.approx(15.0 + math.hypot(10, 10) / QUARTER_INCH, abs=0.01)

    stats = client.get(f"/api/projects/{pid}").json()["stats"]
    assert stats["documents"] == 1 and stats["sheets"] == 2 and stats["sheets_analyzed"] == 1
    assert stats["pipes"] == 4 and stats["fittings"] == 2 and stats["fixtures"] == 1
    assert stats["total_pipe_ft"] == pytest.approx(15.79, abs=0.01)

    # project overrides reach detection
    assert pipeline.detect_calls[0][1].style_overrides == {}

    jobs_list = client.get(f"/api/projects/{pid}/jobs").json()
    assert [j["id"] for j in jobs_list] == [job["id"]]
    assert client.get(f"/api/projects/{pid}/jobs?active=true").json() == []

    # legend cache written
    legend = storage.legend_path(pid, analyzed["doc"]["id"])
    assert legend.is_file() and "DOMESTIC COLD WATER" in legend.read_text()


def test_sheet_images_and_document_file(client, analyzed):
    sid = analyzed["plan"]["id"]
    r = client.get(f"/api/sheets/{sid}/image")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert r.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert "max-age" in r.headers["cache-control"]
    etag = r.headers["etag"]
    r2 = client.get(f"/api/sheets/{sid}/image", headers={"If-None-Match": etag})
    assert r2.status_code == 304 and r2.content == b""
    assert client.get(f"/api/sheets/{sid}/thumb").status_code == 200
    assert client.get(f"/api/sheets/{'a' * 32}/image").status_code == 404

    f = client.get(f"/api/documents/{analyzed['doc']['id']}/file")
    assert f.status_code == 200 and f.headers["content-type"] == "application/pdf"
    assert f.content.startswith(b"%PDF-")


def test_sheet_close_ups_render_part_of_the_drawing_sharper(client, analyzed):
    import cv2
    import numpy as np

    from app.services import sheet_region

    sheet_region.clear_cache()
    sid = analyzed["plan"]["id"]
    plan = client.get(f"/api/sheets/{sid}").json()["sheet"]
    r = client.get(f"/api/sheets/{sid}/image/region", params={"x": 10, "y": 20, "w": 72, "h": 36, "dpi": 600})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "image/png" and "max-age" in r.headers["cache-control"]
    img = cv2.imdecode(np.frombuffer(r.content, np.uint8), cv2.IMREAD_UNCHANGED)
    # 72 x 36 pt at 600 dpi, widened to whole pixels (x 83.3 -> 83 ... 683.3 -> 684)
    assert img.shape[:2] == (301, 601)
    on_grid = client.get(f"/api/sheets/{sid}/image/region", params={"x": 18, "y": 36, "w": 72, "h": 36, "dpi": 600})
    assert cv2.imdecode(np.frombuffer(on_grid.content, np.uint8), cv2.IMREAD_UNCHANGED).shape[:2] == (300, 600)
    # clipped to the sheet
    edge = client.get(f"/api/sheets/{sid}/image/region",
                      params={"x": plan["width"] - 36, "y": 0, "w": 200, "h": 36, "dpi": 144})
    assert edge.status_code == 200
    assert cv2.imdecode(np.frombuffer(edge.content, np.uint8), cv2.IMREAD_UNCHANGED).shape[:2] == (72, 72)
    # refused: outside the sheet, too fine, too large
    bad = [{"x": -500, "y": 0, "w": 100, "h": 100, "dpi": 300},
           {"x": 0, "y": 0, "w": 10, "h": 10, "dpi": 5000},
           {"x": 0, "y": 0, "w": plan["width"], "h": plan["height"], "dpi": 1200}]
    for params in bad:
        assert client.get(f"/api/sheets/{sid}/image/region", params=params).status_code == 422, params
    assert client.get(f"/api/sheets/{'a' * 32}/image/region",
                      params={"x": 0, "y": 0, "w": 10, "h": 10, "dpi": 300}).status_code == 404


def test_image_path_traversal_is_refused(client, analyzed):
    sid = analyzed["plan"]["id"]
    with db.session_scope() as s:
        s.get(Sheet, sid).image_path = "../../../../app.db"
    assert client.get(f"/api/sheets/{sid}/image").status_code == 404


def test_llm_classifies_raster_sheets(data_dir, monkeypatch):
    fp = standard_pipeline()
    fp.llm_available = True
    fp.llm_metas[1] = SheetMeta(sheet_number="P2.0", title="PLUMBING RISERS", discipline="plumbing",
                                sheet_type="riser", confidence=0.8)
    fp.install(monkeypatch)
    with TestClient(create_app()) as c:
        pid = _project(c)
        job = wait_job(c, upload(c, pid, make_pdf(2)).json()["job"]["id"])
        assert job["status"] == "done"
        raster = c.get(f"/api/projects/{pid}/sheets").json()[1]
        assert raster["sheet_number"] == "P2.0" and raster["sheet_type"] == "riser"
        assert raster["status"] == "skipped" and RASTER_WARNING in raster["warnings"]
        assert any(p.endswith("page_001.png") for p in fp.llm_calls)
        # vector sheet had a confident title block: no LLM call for it
        assert not any(p.endswith("page_000.png") for p in fp.llm_calls)

        # use_llm=False in project settings disables it
        fp.llm_calls.clear()
        settings = c.get(f"/api/projects/{pid}/settings").json()
        c.put(f"/api/projects/{pid}/settings", json={**settings, "use_llm": False})
        wait_job(c, upload(c, pid, make_pdf(2)).json()["job"]["id"])
        assert fp.llm_calls == []
    jobs.shutdown(wait=True)


def test_scanned_half_size_sheet_starts_with_a_scale_warning(client, analyzed):
    raster, plan = analyzed["raster"], analyzed["plan"]  # both 17 x 11 in
    warning = raster["scale"]["warning"]
    assert warning == ("This scanned sheet is 11x17, which is usually a half-size print. Calibrate from a known "
                       "dimension instead of using the printed scale.")
    assert warning in raster["warnings"] and raster["scale"]["pts_per_ft"] is None
    assert not any("scanned sheet is" in w for w in plan["warnings"])  # vector sheets are checked by dimensions
    r = client.post(f"/api/sheets/{raster['id']}/scale", json={"p1": [0, 0], "p2": [90, 0], "distance_ft": 10})
    assert r.status_code == 200
    assert r.json()["scale"]["warning"] is None and warning not in r.json()["warnings"]


def test_full_size_scan_has_no_half_size_warning(data_dir, monkeypatch):
    fp = standard_pipeline()
    fp.install(monkeypatch)
    with TestClient(create_app()) as c:
        pid = _project(c)
        job = wait_job(c, upload(c, pid, make_pdf(2, width=36 * 72, height=24 * 72)).json()["job"]["id"])
        assert job["status"] == "done"
        raster = c.get(f"/api/projects/{pid}/sheets").json()[1]
        assert raster["is_raster"] and raster["scale"]["warning"] is None
    jobs.shutdown(wait=True)


def test_detector_failures_degrade_to_warnings(data_dir, monkeypatch):
    fp = standard_pipeline()
    fp.raster_pages = set()
    fp.fail = {("detect_pipes", 0), ("views", 1), ("meta", 1)}
    fp.install(monkeypatch)
    with TestClient(create_app()) as c:
        pid = _project(c)
        job = wait_job(c, upload(c, pid, make_pdf(2)).json()["job"]["id"])
        assert job["status"] == "done"
        s0, s1 = c.get(f"/api/projects/{pid}/sheets").json()
        assert s0["status"] == "ready"
        assert step_failed_warning("tracing the pipes") in s0["warnings"]
        assert not any("RuntimeError" in w or "fake" in w for w in s0["warnings"])  # details only in the log
        assert s0["counts"]["pipes"] == 0 and s0["counts"]["fixtures"] == 1  # fixtures still found
        assert s1["status"] == "ready"
        assert step_failed_warning("reading the title block") in s1["warnings"]
        assert step_failed_warning("finding the drawing views") in s1["warnings"]
    jobs.shutdown(wait=True)


def test_sheet_crash_marks_only_that_sheet(data_dir, monkeypatch):
    fp = standard_pipeline()
    fp.raster_pages = set()
    fp.install(monkeypatch)
    real = fp.detect_pipes

    def garbage(page, *a, **kw):
        return object() if page.index == 1 else real(page, *a, **kw)  # not a PipeDetectionResult

    monkeypatch.setattr(sys.modules["app.pipeline.pipe_network"], "detect_pipes", garbage)
    from app.services import persistence

    real_apply = persistence.apply_analysis

    def crash_on_second(session, sheet, analysis, **kw):
        if sheet.page_index == 1:
            raise RuntimeError("disk full")
        return real_apply(session, sheet, analysis, **kw)

    with TestClient(create_app()) as c:
        pid = _project(c)
        job = wait_job(c, upload(c, pid, make_pdf(2)).json()["job"]["id"])
        s1 = c.get(f"/api/projects/{pid}/sheets").json()[1]
        assert s1["status"] == "ready" and INVALID_PIPES_WARNING in s1["warnings"]

        monkeypatch.setattr(persistence, "apply_analysis", crash_on_second)
        job = wait_job(c, upload(c, pid, make_pdf(2)).json()["job"]["id"])
        assert job["status"] == "done"
        s0, s1 = c.get(f"/api/projects/{pid}/sheets").json()[2:]
        assert s0["status"] == "ready" and s0["counts"]["pipes"] == 4
        assert s1["status"] == "error"
        assert SHEET_FAILED_WARNING in s1["warnings"]
        assert not any("disk full" in w for w in s1["warnings"])  # the technical detail stays in the log
        assert c.get(f"/api/projects/{pid}/documents").json()[1]["status"] == "ready"
    jobs.shutdown(wait=True)


def test_extraction_failure_fails_job_and_document(data_dir, monkeypatch):
    fp = standard_pipeline()
    fp.fail = {("extract", -1)}
    fp.install(monkeypatch)
    with TestClient(create_app()) as c:
        pid = _project(c)
        job = wait_job(c, upload(c, pid, make_pdf(1)).json()["job"]["id"])
        assert job["status"] == "error" and job["error"] == "Fake extract failure on page -1."
        doc = c.get(f"/api/projects/{pid}/documents").json()[0]
        assert doc["status"] == "error" and doc["error"] == "Fake extract failure on page -1."
    jobs.shutdown(wait=True)


def test_real_pipeline_never_crashes_on_raster_sample(data_dir, monkeypatch):
    """Robustness on the client's raster-only set with whatever real pipeline exists."""
    sample = Path(__file__).resolve().parents[2] / "samples" / "scan_set.pdf"
    if not sample.is_file():
        pytest.skip("samples/scan_set.pdf not available")
    # Only the first pages, to keep the test quick.
    src = pikepdf.open(sample)
    small = pikepdf.new()
    small.pages.extend(src.pages[: min(3, len(src.pages))])
    buf = io.BytesIO()
    small.save(buf)
    data = buf.getvalue()
    monkeypatch.setenv("RENDER_DPI", "36")
    with TestClient(create_app()) as c:
        pid = _project(c)
        r = upload(c, pid, data, filename="scan-excerpt.pdf")
        assert r.status_code == 201
        job = wait_job(c, r.json()["job"]["id"], timeout=1200)  # scans are traced (OCR) on a busy CPU too
        sheets = c.get(f"/api/projects/{pid}/sheets").json()
        assert job["status"] == "done", job
        assert sheets and all(s["is_raster"] for s in sheets)
        assert all(s["status"] in ("skipped", "ready") for s in sheets)
        from app.pipeline.raster_extract import WARN_RASTER_TRACED

        # Scanned sheets ruled out (cover, index, legend) say so instead of "take it off by hand".
        assert all(RASTER_WARNING in s["warnings"] or WARN_RASTER_TRACED in s["warnings"]
                   or (not s["included"] and any(w.startswith("Not analyzed automatically") for w in s["warnings"]))
                   for s in sheets)
        assert c.get(sheets[0]["image_url"]).status_code == 200
        assert c.delete(f"/api/projects/{pid}").status_code == 204  # never leave client renders behind
    jobs.shutdown(wait=True)


# --------------------------------------------------------------------------- items

def test_pipe_crud_and_validation(client, analyzed):
    sid = analyzed["plan"]["id"]
    r = client.post(f"/api/sheets/{sid}/pipes", json={"points": [[100, 500], [100, 680], [190, 680]], "system": "hw",
                                                      "size_in": 0.8, "notes": "per RFI 12"})
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["source"] == "manual" and p["status"] == "edited" and p["system"] == "HW"
    assert p["size_in"] == 0.75 and p["size_label"] == '3/4"'
    assert p["view_id"] == 1 and p["length_ft"] == pytest.approx(270 / QUARTER_INCH)

    # drawn inside the NTS riser view -> no length
    riser = client.post(f"/api/sheets/{sid}/pipes", json={"points": [[900, 500], [900, 600]], "system": "CW"}).json()
    assert riser["view_id"] == 2 and riser["length_ft"] is None

    assert client.post(f"/api/sheets/{sid}/pipes", json={"points": [[1, 1]]}).status_code == 422
    assert client.post(f"/api/sheets/{sid}/pipes", json={"points": [[1, 1], [2, 2]], "system": "LAVA"}).status_code == 422
    assert client.post(f"/api/sheets/{sid}/pipes", json={"points": [[1, 1], [2, 2]], "size_in": -2}).status_code == 422
    assert client.post(f"/api/sheets/{sid}/pipes", json={"points": [[1, 1], [2, 2]], "size_in": 100}).status_code == 422
    assert client.post(f"/api/sheets/{'b' * 32}/pipes", json={"points": [[1, 1], [2, 2]]}).status_code == 404

    auto = _pipe_by_system(_detail(client, sid), "SAN")
    r = client.patch(f"/api/pipes/{auto['id']}", json={"points": [[100, 100], [460, 100]], "existing": True})
    assert r.status_code == 200
    assert r.json()["status"] == "edited" and r.json()["existing"] is True
    assert r.json()["length_ft"] == pytest.approx(20.0)
    r = client.patch(f"/api/pipes/{auto['id']}", json={"size_in": None})
    assert r.json()["status"] == "edited" and r.json()["size_in"] is None and r.json()["size_label"] is None
    assert client.patch(f"/api/pipes/{auto['id']}", json={"system": "XX"}).status_code == 422
    assert client.patch(f"/api/pipes/{auto['id']}", json={"points": None}).status_code == 422
    assert client.patch(f"/api/pipes/{auto['id']}", json={"status": "bogus"}).status_code == 422

    assert client.delete(f"/api/pipes/{p['id']}").status_code == 204
    assert client.delete(f"/api/pipes/{p['id']}").status_code == 404
    assert client.patch(f"/api/pipes/{p['id']}", json={"system": "CW"}).status_code == 404


def test_incomplete_items_cannot_be_verified(client, analyzed):
    """"Verified" means complete (the viewer's rule): a pipe needs a size and a system, a
    fitting a system. The API refuses otherwise, in plain words, and changes nothing."""
    sid = analyzed["plan"]["id"]
    pipe = _pipe_by_system(_detail(client, sid), "SAN")
    client.patch(f"/api/pipes/{pipe['id']}", json={"size_in": None})
    r = client.patch(f"/api/pipes/{pipe['id']}", json={"status": "verified"})
    assert r.status_code == 422 and r.json()["detail"] == "Set a size before you verify this pipe."
    r = client.patch(f"/api/pipes/{pipe['id']}", json={"status": "verified", "system": "UNKNOWN"})
    assert r.json()["detail"] == "Set a system and a size before you verify this pipe."
    after = next(p for p in _detail(client, sid)["pipes"] if p["id"] == pipe["id"])
    assert after["status"] == "edited" and after["system"] == "SAN"
    # set in the same request: fine
    r = client.patch(f"/api/pipes/{pipe['id']}", json={"status": "verified", "size_in": 4})
    assert r.status_code == 200 and r.json()["status"] == "verified"

    fitting = client.post(f"/api/sheets/{sid}/fittings", json={"x": 50, "y": 60, "type": "tee"}).json()
    r = client.patch(f"/api/fittings/{fitting['id']}", json={"status": "verified"})
    assert r.status_code == 422 and r.json()["detail"] == "Set a system before you verify this fitting."

    # bulk: refused as a whole when any selected item is incomplete
    pipes = [p for p in _detail(client, sid)["pipes"] if p["status"] != "verified"][:2]
    for p in pipes:
        client.patch(f"/api/pipes/{p['id']}", json={"size_in": None})
    r = client.post(f"/api/sheets/{sid}/items/bulk", json={"op": "verify", "pipe_ids": [p["id"] for p in pipes]})
    assert r.status_code == 422 and r.json()["detail"] == "2 pipes need a size first."
    assert all(p["status"] != "verified" for p in _detail(client, sid)["pipes"] if p["id"] in {q["id"] for q in pipes})
    # fixtures have no such rule
    fixture = _detail(client, sid)["fixtures"][0]
    assert client.patch(f"/api/fixtures/{fixture['id']}", json={"status": "verified"}).status_code == 200


def test_fitting_and_fixture_crud(client, analyzed):
    sid = analyzed["plan"]["id"]
    r = client.post(f"/api/sheets/{sid}/fittings", json={"x": 50, "y": 60, "type": "wye", "system": "SAN",
                                                         "size_in": 4, "size2_in": 2})
    assert r.status_code == 201
    f = r.json()
    assert f["source"] == "manual" and f["size_label"] == '4" x 2"' and f["view_id"] == 1
    assert client.post(f"/api/sheets/{sid}/fittings", json={"x": 1, "y": 1, "type": "spigot"}).status_code == 422
    r = client.patch(f"/api/fittings/{f['id']}", json={"type": "tee", "x": 900})
    assert r.json()["type"] == "tee" and r.json()["status"] == "edited" and r.json()["view_id"] == 2
    assert client.patch(f"/api/fittings/{f['id']}", json={"type": "nope"}).status_code == 422
    assert client.delete(f"/api/fittings/{f['id']}").status_code == 204
    assert client.delete(f"/api/fittings/{f['id']}").status_code == 404

    r = client.post(f"/api/sheets/{sid}/fixtures", json={"bbox": [420, 410, 400, 400], "type": "floor_drain",
                                                         "tag": " fd "})
    assert r.status_code == 201
    fx = r.json()
    assert fx["bbox"] == [400, 400, 420, 410] and fx["tag"] == "FD" and fx["source"] == "manual"
    assert client.post(f"/api/sheets/{sid}/fixtures", json={"bbox": [1, 1, 1, 5], "type": "floor_drain"}).status_code == 422
    assert client.post(f"/api/sheets/{sid}/fixtures", json={"bbox": [1, 1, 3, 5], "type": "toaster"}).status_code == 422
    r = client.patch(f"/api/fixtures/{fx['id']}", json={"type": "floor_sink", "status": "verified"})
    assert r.json()["type"] == "floor_sink" and r.json()["status"] == "verified"
    assert client.delete(f"/api/fixtures/{fx['id']}").status_code == 204
    assert client.get(f"/api/sheets/{sid}").json()["sheet"]["counts"]["fixtures"] == 1


def test_fitting_existing_flag(client, analyzed):
    sid = analyzed["plan"]["id"]
    f = client.post(f"/api/sheets/{sid}/fittings", json={"x": 50, "y": 60, "type": "tee", "system": "SAN"}).json()
    assert f["existing"] is False
    e = client.post(f"/api/sheets/{sid}/fittings",
                    json={"x": 70, "y": 60, "type": "tee", "system": "SAN", "size_in": 4, "existing": True}).json()
    assert e["existing"] is True
    assert client.patch(f"/api/fittings/{f['id']}", json={"existing": True}).json()["existing"] is True
    assert client.patch(f"/api/fittings/{f['id']}", json={"existing": None}).json()["existing"] is True  # null = keep
    r = client.post(f"/api/sheets/{sid}/items/bulk", json={"op": "update", "fitting_ids": [f["id"]], "existing": False})
    assert next(x for x in r.json()["fittings"] if x["id"] == f["id"])["existing"] is False

    pid = analyzed["pid"]
    off = client.get(f"/api/projects/{pid}/takeoff").json()
    assert "1 existing fitting is not included." in off["warnings"]
    on = client.get(f"/api/projects/{pid}/takeoff?include_existing=true").json()
    assert any(ln["category"] == "fitting" and ln["existing"] for ln in on["lines"])
    assert on["summary"]["fittings"] == off["summary"]["fittings"] + 1


def test_existing_pipe_reported_separately_in_stats(client, analyzed):
    pid, sid = analyzed["pid"], analyzed["plan"]["id"]
    before = client.get(f"/api/projects/{pid}").json()["stats"]
    client.post(f"/api/sheets/{sid}/pipes",
                json={"points": [[100, 500], [280, 500]], "system": "SAN", "size_in": 4, "existing": True})
    stats = client.get(f"/api/projects/{pid}").json()["stats"]
    assert stats["total_pipe_ft"] == pytest.approx(before["total_pipe_ft"])
    assert stats["existing_pipe_ft"] == pytest.approx(10.0)


def test_meta_reports_upload_limit(client):
    assert client.get("/api/meta").json()["max_upload_mb"] == 200


def test_sheet_patch_empty_string_clears_number_and_title(client, analyzed):
    sid = analyzed["plan"]["id"]
    r = client.patch(f"/api/sheets/{sid}", json={"sheet_number": "", "title": "  "}).json()
    assert r["sheet_number"] is None and r["title"] is None
    job = wait_job(client, client.post(f"/api/sheets/{sid}/reanalyze", json={}).json()["id"])
    assert job["status"] == "done"
    s = _detail(client, sid)["sheet"]
    assert s["sheet_number"] is None and s["title"] is None  # the estimator's clear survives re-analysis


def test_old_database_gets_new_columns(data_dir, pipeline):
    import sqlite3

    con = sqlite3.connect(str(data_dir / "app.db"))
    con.execute("CREATE TABLE fittings (id VARCHAR(32) PRIMARY KEY, sheet_id VARCHAR(32), x FLOAT, y FLOAT, "
                "type VARCHAR(30), system VARCHAR(20), size_in FLOAT, size2_in FLOAT, angle FLOAT, view_id INTEGER, "
                "confidence FLOAT, source VARCHAR(10), status VARCHAR(10), created_at DATETIME)")
    con.commit()
    con.close()
    with TestClient(create_app()):
        pass
    con = sqlite3.connect(str(data_dir / "app.db"))
    cols = {row[1] for row in con.execute("PRAGMA table_info(fittings)")}
    con.close()
    assert "existing" in cols
    jobs.shutdown(wait=True)


def test_bulk_operations(client, analyzed):
    sid, rid = analyzed["plan"]["id"], analyzed["raster"]["id"]
    d = _detail(client, sid)
    pipe_ids = [p["id"] for p in d["pipes"]]
    fit_ids = [f["id"] for f in d["fittings"]]
    fix_ids = [f["id"] for f in d["fixtures"]]
    other = client.post(f"/api/sheets/{rid}/pipes", json={"points": [[0, 0], [10, 0]], "system": "SAN"}).json()

    r = client.post(f"/api/sheets/{sid}/items/bulk", json={"op": "update", "pipe_ids": pipe_ids[:2] + [other["id"]],
                                                           "fitting_ids": fit_ids, "system": "STORM", "size_in": 3.1})
    assert r.status_code == 200, r.text
    detail = r.json()
    changed = [p for p in detail["pipes"] if p["id"] in pipe_ids[:2]]
    assert all(p["system"] == "STORM" and p["size_in"] == 3.0 and p["status"] == "edited" for p in changed)
    assert all(f["system"] == "STORM" and f["size_in"] == 3.0 for f in detail["fittings"])
    assert _detail(client, rid)["pipes"][0]["system"] == "SAN"  # other sheet untouched

    r = client.post(f"/api/sheets/{sid}/items/bulk", json={"op": "update", "fixture_ids": fix_ids, "type": "urinal"})
    assert r.json()["fixtures"][0]["type"] == "urinal"
    r = client.post(f"/api/sheets/{sid}/items/bulk", json={"op": "update", "fitting_ids": fit_ids, "type": "cap"})
    assert {f["type"] for f in r.json()["fittings"]} == {"cap"}
    assert client.post(f"/api/sheets/{sid}/items/bulk",
                       json={"op": "update", "fitting_ids": fit_ids, "type": "urinal"}).status_code == 422
    assert client.post(f"/api/sheets/{sid}/items/bulk", json={"op": "update", "pipe_ids": pipe_ids}).status_code == 422
    assert client.post(f"/api/sheets/{sid}/items/bulk",
                       json={"op": "update", "pipe_ids": pipe_ids, "system": "LAVA"}).status_code == 422

    # "Verified" means complete: a pipe with no size or system is refused, the rest verify
    pipes = _detail(client, sid)["pipes"]
    incomplete = [p["id"] for p in pipes if p["size_in"] is None or p["system"] == "UNKNOWN"]
    assert incomplete  # the fake analysis has unlabeled pipes
    r = client.post(f"/api/sheets/{sid}/items/bulk", json={"op": "verify", "pipe_ids": pipe_ids, "fixture_ids": fix_ids})
    assert r.status_code == 422 and r.json()["detail"].endswith(" first.")
    complete = [i for i in pipe_ids if i not in incomplete]
    r = client.post(f"/api/sheets/{sid}/items/bulk", json={"op": "verify", "pipe_ids": complete, "fixture_ids": fix_ids})
    assert all(p["status"] == "verified" for p in r.json()["pipes"] if p["id"] in complete)
    assert r.json()["fixtures"][0]["status"] == "verified"

    r = client.post(f"/api/sheets/{sid}/items/bulk", json={"op": "delete", "pipe_ids": pipe_ids[:3], "fitting_ids": fit_ids})
    assert len(r.json()["pipes"]) == 1 and r.json()["fittings"] == []
    assert r.json()["sheet"]["counts"]["pipes"] == 1
    assert client.post(f"/api/sheets/{sid}/items/bulk", json={"op": "explode"}).status_code == 422


# --------------------------------------------------------------------------- scale

def test_scale_presets_and_calibration(client, analyzed):
    sid = analyzed["plan"]["id"]

    def lengths() -> dict[str, float | None]:
        return {p["system"]: p["length_ft"] for p in _detail(client, sid)["pipes"]}

    # whole sheet 1/8" -> 9 pt/ft; the NTS riser stays NTS
    r = client.post(f"/api/sheets/{sid}/scale", json={"preset": '1/8" = 1\'-0"'})
    assert r.status_code == 200, r.text
    sheet = r.json()
    assert sheet["scale"]["pts_per_ft"] == pytest.approx(9.0) and sheet["scale"]["source"] == "calibrated"
    assert sheet["views"][0]["scale"]["pts_per_ft"] == pytest.approx(9.0)
    assert sheet["views"][1]["scale"]["nts"] is True
    assert lengths()["SAN"] == pytest.approx(20.0) and lengths()["CW"] is None
    assert sheet["counts"]["pipe_ft"] == pytest.approx(20 + 10 + math.hypot(10, 10) / 9, abs=0.01)

    # give the riser view its own scale
    r = client.post(f"/api/sheets/{sid}/scale", json={"view_id": 2, "preset": '1/4" = 1\'-0"'})
    assert r.json()["views"][1]["scale"]["pts_per_ft"] == pytest.approx(18.0)
    assert lengths()["CW"] == pytest.approx(300 / 18.0, abs=1e-3)
    assert lengths()["SAN"] == pytest.approx(20.0)

    # two-point calibration on the whole sheet: 360 pt == 10 ft -> 36 pt/ft (1/2" scale)
    r = client.post(f"/api/sheets/{sid}/scale", json={"p1": [100, 100], "p2": [460, 100], "distance_ft": 10})
    sc = r.json()["scale"]
    assert sc["pts_per_ft"] == pytest.approx(36.0) and sc["text"] == '1/2" = 1\'-0"' and sc["source"] == "calibrated"
    assert lengths()["SAN"] == pytest.approx(5.0)

    # direct pts_per_ft on the plan view only
    r = client.post(f"/api/sheets/{sid}/scale", json={"view_id": 1, "pts_per_ft": 18})
    assert lengths()["SAN"] == pytest.approx(10.0)

    # mark the plan view NTS -> its pipes lose their length
    client.post(f"/api/sheets/{sid}/scale", json={"view_id": 1, "preset": "NTS"})
    assert lengths()["SAN"] is None

    bad = [
        {},
        {"preset": "about a quarter inch"},
        {"pts_per_ft": -3},
        {"pts_per_ft": 18, "preset": "NTS"},
        {"p1": [0, 0], "p2": [0, 0.5], "distance_ft": 4},
        {"p1": [0, 0], "p2": [100, 0], "distance_ft": 0},
        {"p1": [0, 0], "distance_ft": 3},
        {"view_id": 99, "pts_per_ft": 18},
    ]
    for body in bad:
        assert client.post(f"/api/sheets/{sid}/scale", json=body).status_code == 422, body
    assert client.post(f"/api/sheets/{'c' * 32}/scale", json={"pts_per_ft": 1}).status_code == 404


def test_calibrating_raster_sheet_enables_manual_lengths(client, analyzed):
    rid = analyzed["raster"]["id"]
    p = client.post(f"/api/sheets/{rid}/pipes", json={"points": [[0, 0], [0, 240]], "system": "SAN"}).json()
    assert p["length_ft"] is None and p["view_id"] is None
    r = client.post(f"/api/sheets/{rid}/scale", json={"p1": [10, 10], "p2": [10, 130], "distance_ft": 5})
    assert r.json()["scale"]["pts_per_ft"] == pytest.approx(24.0)
    assert _detail(client, rid)["pipes"][0]["length_ft"] == pytest.approx(10.0)


def test_scale_clears_detector_warning(client, analyzed):
    sid = analyzed["plan"]["id"]
    warning = "This page is 11x17, which is often a half-size print. Check the scale by calibrating a known dimension."
    with db.session_scope() as s:
        sheet = s.get(Sheet, sid)
        sheet.scale = {**sheet.scale, "warning": warning}
        sheet.warnings = [*sheet.warnings, warning]
    out = client.post(f"/api/sheets/{sid}/scale", json={"preset": '1/4" = 1\'-0"'}).json()
    assert warning not in out["warnings"] and out["scale"]["warning"] is None


def _scale_state(sheet: dict) -> dict:
    return {"scale": sheet["scale"], "views": [{"id": v["id"], "scale": v["scale"]} for v in sheet["views"]],
            "warnings": sheet["warnings"]}


def test_undo_of_a_scale_change_restores_the_detected_scale_and_its_warning(client, analyzed):
    """Undo puts back the scale state as it was (source, text, warning, views and the
    sheet warning the change cleared), not a calibrated copy of the old number."""
    sid = analyzed["plan"]["id"]
    warning = "This page is 11x17, which is often a half-size print. Check the scale by calibrating a known dimension."
    with db.session_scope() as s:
        sheet = s.get(Sheet, sid)
        sheet.scale = {**sheet.scale, "warning": warning}
        sheet.warnings = [*sheet.warnings, warning]
    before = _detail(client, sid)
    lengths = {p["id"]: p["length_ft"] for p in before["pipes"]}
    assert before["sheet"]["scale"]["source"] != "calibrated"

    changed = client.post(f"/api/sheets/{sid}/scale", json={"preset": '1/8" = 1\'-0"'}).json()
    assert changed["scale"]["source"] == "calibrated" and warning not in changed["warnings"]

    r = client.post(f"/api/sheets/{sid}/scale/restore", json=_scale_state(before["sheet"]))
    assert r.status_code == 200, r.text
    assert _scale_state(r.json()) == _scale_state(before["sheet"])
    after = _detail(client, sid)
    assert {p["id"]: p["length_ft"] for p in after["pipes"]} == lengths
    event = client.get(f"/api/sheets/{sid}/history").json()[0]
    assert event["action"] == "scale" and event["summary"].endswith("(undo)")

    # Restoring the same state again changes nothing and records nothing.
    n = len(client.get(f"/api/sheets/{sid}/history").json())
    assert client.post(f"/api/sheets/{sid}/scale/restore", json=_scale_state(before["sheet"])).status_code == 200
    assert len(client.get(f"/api/sheets/{sid}/history").json()) == n


def test_undo_of_a_first_scale_takes_it_off_again(client, analyzed):
    rid = analyzed["raster"]["id"]
    before = _detail(client, rid)["sheet"]
    assert before["scale"]["pts_per_ft"] is None
    client.post(f"/api/sheets/{rid}/pipes", json={"points": [[0, 0], [0, 240]], "system": "SAN"})
    client.post(f"/api/sheets/{rid}/scale", json={"pts_per_ft": 24})
    assert _detail(client, rid)["pipes"][0]["length_ft"] == pytest.approx(10.0)
    out = client.post(f"/api/sheets/{rid}/scale/restore", json=_scale_state(before)).json()
    assert out["scale"] == before["scale"]
    assert _detail(client, rid)["pipes"][0]["length_ft"] is None


def test_undo_of_a_view_scale_change_is_recorded_for_that_view(client, analyzed):
    """Undoing a change to one view's scale words the history entry after that view (as the
    change itself was), with its own before/after, not the unchanged sheet scale."""
    sid = analyzed["plan"]["id"]
    plan = _view(1, (0, 0, 900, 792), pts_per_ft=18.0, text='1/4" = 1\'-0"')
    riser = {**_view(2, (900, 0, 1224, 792), "riser", nts=True), "title": "WATER RISER"}
    _set_views(sid, [plan, riser], scales.coerce_scale({"pts_per_ft": 18.0, "text": '1/4" = 1\'-0"', "source": "text"}))
    before = _detail(client, sid)["sheet"]
    changed = client.post(f"/api/sheets/{sid}/scale", json={"view_id": 2, "pts_per_ft": 24}).json()
    assert changed["scale"] == before["scale"]  # the sheet (its largest view) kept its scale

    r = client.post(f"/api/sheets/{sid}/scale/restore", json=_scale_state(before))
    assert r.status_code == 200, r.text
    assert _scale_state(r.json()) == _scale_state(before)
    event = client.get(f"/api/sheets/{sid}/history").json()[0]
    label = event["sheet_label"]
    assert event["summary"] == f'Set view "WATER RISER" on {label} back to not to scale (undo)'
    assert event["before"]["view_id"] == 2 and event["after"]["view_id"] == 2
    assert event["before"]["pts_per_ft"] == pytest.approx(24.0)
    assert event["after"]["scale"] == "not to scale" and event["after"]["pts_per_ft"] is None

    # ...and a view put back to a number reads like the change did.
    client.post(f"/api/sheets/{sid}/scale", json={"view_id": 1, "pts_per_ft": 9})
    mid = _detail(client, sid)["sheet"]
    client.post(f"/api/sheets/{sid}/scale", json={"view_id": 2, "pts_per_ft": 36})
    client.post(f"/api/sheets/{sid}/scale/restore", json=_scale_state(mid))
    event = client.get(f"/api/sheets/{sid}/history").json()[0]
    assert event["summary"] == f'Set view "WATER RISER" on {label} back to not to scale (undo)'
    # undoing the plan view's change moves the sheet scale too: that is what is recorded
    client.post(f"/api/sheets/{sid}/scale/restore", json=_scale_state(before))
    event = client.get(f"/api/sheets/{sid}/history").json()[0]
    assert event["summary"] == f'Set the scale of {label} back to 1/4" = 1\'-0" (undo)'
    assert event["before"]["pts_per_ft"] == pytest.approx(9.0) and "view_id" not in event["after"]


def test_scale_restore_brings_back_only_scale_warnings(client, analyzed):
    sid = analyzed["plan"]["id"]
    state = _scale_state(_detail(client, sid)["sheet"])
    own = "This page is 11x17, which is often a half-size print."
    state["scale"] = {**state["scale"], "warning": own}
    state["warnings"] = [*state["warnings"], own, "Anything else the client sends."]
    out = client.post(f"/api/sheets/{sid}/scale/restore", json=state).json()
    assert own in out["warnings"] and "Anything else the client sends." not in out["warnings"]


def test_scale_restore_validates(client, analyzed):
    sid = analyzed["plan"]["id"]
    state = _scale_state(_detail(client, sid)["sheet"])
    bad_scale = {**state, "scale": {**state["scale"], "nts": False, "pts_per_ft": -3}}
    assert client.post(f"/api/sheets/{sid}/scale/restore", json=bad_scale).status_code == 422
    huge = {**state, "scale": {**state["scale"], "nts": False, "pts_per_ft": 1e9}}
    assert client.post(f"/api/sheets/{sid}/scale/restore", json=huge).status_code == 422
    gone = {**state, "views": [{"id": 999, "scale": state["scale"]}]}
    r = client.post(f"/api/sheets/{sid}/scale/restore", json=gone)
    assert r.status_code == 409 and "re-analyzed" in r.json()["detail"]
    assert client.post(f"/api/sheets/{'c' * 32}/scale/restore", json=state).status_code == 404


@pytest.mark.parametrize(
    ("text", "ppf", "nts"),
    [
        ('1/4" = 1\'-0"', 18.0, False),
        ("1/8\"=1'-0\"", 9.0, False),
        ('3/16" = 1\'-0"', 13.5, False),
        ('1 1/2" = 1\'-0"', 108.0, False),
        ("1\" = 10'", 7.2, False),
        ("NTS", None, True),
        ("SCALE: NONE", None, True),
    ],
)
def test_scale_presets(text, ppf, nts):
    d = scales.parse_preset(text)
    assert d["nts"] is nts
    if ppf is None:
        assert d["pts_per_ft"] is None
    else:
        assert d["pts_per_ft"] == pytest.approx(ppf)


def test_unparseable_preset_is_rejected():
    from app.services.errors import InvalidInput

    with pytest.raises(InvalidInput):
        scales.parse_preset("banana")


def test_describe_scale():
    assert scales.describe_scale(18.0) == '1/4" = 1\'-0"'
    assert scales.describe_scale(108.0) == '1-1/2" = 1\'-0"'
    assert scales.describe_scale(7.2) == "1\" = 10'"
    assert scales.describe_scale(20.0) == "20.00 pt/ft"


def _set_views(sid: str, views: list[dict], scale: dict | None = None) -> None:
    with db.session_scope() as s:
        sheet = s.get(Sheet, sid)
        sheet.views = views
        if scale is not None:
            sheet.scale = scale
        scales.recompute_sheet_lengths(s, sheet)


def _view(vid: int, bbox, kind: str = "plan", **scale) -> dict:
    return {"id": vid, "bbox": list(bbox), "title": None, "number": None, "kind": kind,
            "scale": scales.coerce_scale({"source": "text", **scale})}


def test_sheet_scale_overrides_nts_when_every_view_is_nts(client, analyzed):
    """A one-view sheet whose title block said NTS: setting the sheet scale must measure it."""
    sid = analyzed["plan"]["id"]
    _set_views(sid, [_view(1, (0, 0, 1224, 792), nts=True)], scales.coerce_scale({"nts": True, "source": "text"}))
    assert all(p["length_ft"] is None for p in _detail(client, sid)["pipes"])
    sheet = client.post(f"/api/sheets/{sid}/scale", json={"preset": '1/8" = 1\'-0"'}).json()
    assert sheet["views"][0]["scale"]["pts_per_ft"] == pytest.approx(9.0) and not sheet["views"][0]["scale"]["nts"]
    assert all(p["length_ft"] is not None for p in _detail(client, sid)["pipes"])
    # a riser that is NTS next to an NTS plan: the plan takes the scale, the riser stays NTS
    _set_views(sid, [_view(1, (0, 0, 800, 792), nts=True), _view(2, (800, 0, 1224, 792), "riser", nts=True)])
    sheet = client.post(f"/api/sheets/{sid}/scale", json={"pts_per_ft": 18}).json()
    assert sheet["views"][0]["scale"]["pts_per_ft"] == pytest.approx(18.0)
    assert sheet["views"][1]["scale"]["nts"] is True


def test_sheet_scale_keeps_views_with_their_own_scale(client, analyzed):
    sid = analyzed["plan"]["id"]
    _set_views(
        sid,
        [_view(1, (0, 0, 400, 792), pts_per_ft=9.0), _view(2, (400, 0, 800, 792), pts_per_ft=18.0),
         _view(3, (800, 0, 1224, 792), "riser", nts=True)],
        scales.coerce_scale({"pts_per_ft": 9.0, "source": "text"}),
    )
    pipe = client.post(f"/api/sheets/{sid}/pipes", json={"points": [[500, 600], [680, 600]], "system": "CW"}).json()
    assert pipe["view_id"] == 2 and pipe["length_ft"] == pytest.approx(10.0)
    sheet = client.post(f"/api/sheets/{sid}/scale", json={"preset": '1/4" = 1\'-0"'}).json()
    assert sheet["scale"]["pts_per_ft"] == pytest.approx(18.0)
    assert [v["scale"]["pts_per_ft"] for v in sheet["views"]] == [pytest.approx(18.0), pytest.approx(18.0), None]
    # view 2 had its own 1/4" scale and kept it (unchanged length); a sheet-wide 1/8" leaves it alone too
    sheet = client.post(f"/api/sheets/{sid}/scale", json={"preset": '1/8" = 1\'-0"'}).json()
    assert [v["scale"]["pts_per_ft"] for v in sheet["views"]][:2] == [pytest.approx(9.0), pytest.approx(9.0)]
    # (view 2 followed the sheet after the first set, so it follows it again)
    _set_views(sid, [_view(1, (0, 0, 400, 792), pts_per_ft=9.0), _view(2, (400, 0, 800, 792), pts_per_ft=18.0)],
               scales.coerce_scale({"pts_per_ft": 9.0, "source": "text"}))
    sheet = client.post(f"/api/sheets/{sid}/scale", json={"pts_per_ft": 36}).json()
    assert [v["scale"]["pts_per_ft"] for v in sheet["views"]] == [pytest.approx(36.0), pytest.approx(18.0)]
    assert next(p for p in _detail(client, sid)["pipes"] if p["id"] == pipe["id"])["length_ft"] == pytest.approx(10.0)
    # a sheet with a single measurable view always updates it
    _set_views(sid, [_view(1, (0, 0, 800, 792), pts_per_ft=18.0), _view(2, (800, 0, 1224, 792), "riser", nts=True)],
               scales.coerce_scale({"pts_per_ft": 9.0, "source": "text"}))
    sheet = client.post(f"/api/sheets/{sid}/scale", json={"pts_per_ft": 36}).json()
    assert sheet["views"][0]["scale"]["pts_per_ft"] == pytest.approx(36.0)


HALF = "Scale guessed from the half-size print: lengths may be off by 2x. Calibrate a known dimension."


def _doubted_views(sid: str, *pts: float, raster_note: str | None = None) -> None:
    """Views (all 'measured' with the half-size doubt) side by side, the sheet on the first's scale."""
    width = 1224 / len(pts)
    views = [{**_view(i + 1, (i * width, 0, (i + 1) * width, 792), pts_per_ft=ppf, warning=HALF, source="measured"),
              "title": f"LEVEL {i + 1} PLAN"} for i, ppf in enumerate(pts)]
    _set_views(sid, views, scales.coerce_scale({"pts_per_ft": pts[0], "warning": HALF, "source": "measured"}))
    with db.session_scope() as s:
        sheet = s.get(Sheet, sid)
        sheet.warnings = [*sheet.warnings, HALF, *([raster_note] if raster_note else [])]


def _scale_notes(client, pid: str) -> list[str]:
    return [w for w in client.get(f"/api/projects/{pid}/takeoff").json()["warnings"] if "half-size" in w]


def test_calibrating_one_view_keeps_the_other_views_scale_warning(client, analyzed):
    sid, pid = analyzed["plan"]["id"], analyzed["plan"]["project_id"]
    _doubted_views(sid, 9.0, 9.0)
    for x in (100, 900):
        client.post(f"/api/sheets/{sid}/pipes", json={"points": [[x, 600], [x + 90, 600]], "system": "CW"})
    assert len(_scale_notes(client, pid)) == 1

    sheet = client.post(f"/api/sheets/{sid}/scale", json={"preset": '1/4" = 1\'-0"', "view_id": 1}).json()
    assert [v["scale"]["source"] for v in sheet["views"]] == ["calibrated", "measured"]
    assert HALF in sheet["warnings"]  # view 2 still uses the guess
    notes = _scale_notes(client, pid)
    assert len(notes) == 1 and "(LEVEL 2 PLAN)" in notes[0], notes

    sheet = client.post(f"/api/sheets/{sid}/scale", json={"preset": '1/4" = 1\'-0"', "view_id": 2}).json()
    assert HALF not in sheet["warnings"] and _scale_notes(client, pid) == []


def test_whole_sheet_calibration_keeps_a_view_with_its_own_doubted_scale(client, analyzed):
    sid, pid = analyzed["plan"]["id"], analyzed["plan"]["project_id"]
    _doubted_views(sid, 9.0, 18.0)
    client.post(f"/api/sheets/{sid}/pipes", json={"points": [[900, 600], [990, 600]], "system": "CW"})
    sheet = client.post(f"/api/sheets/{sid}/scale", json={"preset": '1/8" = 1\'-0"'}).json()
    assert [v["scale"]["source"] for v in sheet["views"]] == ["calibrated", "measured"]
    notes = _scale_notes(client, pid)
    assert len(notes) == 1 and "(LEVEL 2 PLAN)" in notes[0], notes


def test_whole_sheet_calibration_of_a_traced_scan_drops_the_half_size_sentence(client, analyzed):
    raster = analyzed["raster"]
    half = ("This scanned sheet is 11x17, which is usually a half-size print. Calibrate from a known "
            "dimension instead of using the printed scale.")
    assert half in raster["warnings"]
    _doubted_views(raster["id"], 9.0)  # traced: the views carry the measured scale's own doubt
    sheet = client.post(f"/api/sheets/{raster['id']}/scale", json={"preset": '1/8" = 1\'-0"'}).json()
    assert half not in sheet["warnings"] and HALF not in sheet["warnings"]


PROVISIONAL = ("Lengths here are provisional: the print size of this 11 × 17 sheet is not known. They use "
               "1/8\" = 1'-0\", half the printed 1/4\" = 1'-0\", until you calibrate a known dimension, such as a "
               "door, or pick the print size.")


def _provisional_views(sid: str, *printed: float) -> None:
    """Views of a reduced print whose print size is not known: each at half its printed scale,
    flagged ``needs_calibration``, the sheet on the first's scale and warning."""
    from app.services.persistence import scale_views

    width = 1224 / len(printed)
    sizes = scale_views.print_size_options(17 * 72.0, 11 * 72.0)

    def flagged(ppf: float) -> dict:
        return scales.coerce_scale({"pts_per_ft": ppf / 2, "text": scales.describe_scale(ppf), "source": "inferred",
                                    "confidence": 0.3, "warning": PROVISIONAL, "needs_calibration": True,
                                    "printed_pts_per_ft": ppf, "print_sizes": sizes})
    views = [{**_view(i + 1, (i * width, 0, (i + 1) * width, 792)), "scale": flagged(ppf),
              "title": f"LEVEL {i + 1} PLAN"} for i, ppf in enumerate(printed)]
    _set_views(sid, views, flagged(printed[0]))
    with db.session_scope() as s:
        sheet = s.get(Sheet, sid)
        sheet.warnings = [*sheet.warnings, PROVISIONAL]


def test_provisional_scale_round_trips_and_is_flagged_in_the_takeoff(client, analyzed):
    sid, pid = analyzed["plan"]["id"], analyzed["plan"]["project_id"]
    _provisional_views(sid, 18.0)
    sheet = _detail(client, sid)["sheet"]
    view = sheet["views"][0]["scale"]
    assert view["needs_calibration"] and view["printed_pts_per_ft"] == 18.0 and view["pts_per_ft"] == 9.0
    assert [o["factor"] for o in view["print_sizes"]][:2] == [1.0, 0.5]
    assert sheet["scale"]["needs_calibration"]
    warnings = client.get(f"/api/projects/{pid}/takeoff").json()["warnings"]
    assert any(w.startswith("P") and "Lengths here are provisional" in w for w in warnings), warnings


def test_picking_the_print_size_sets_every_view_and_settles_the_warning(client, analyzed):
    sid, pid = analyzed["plan"]["id"], analyzed["plan"]["project_id"]
    _provisional_views(sid, 18.0, 27.0)  # a 1/4" plan and a 3/8" enlarged plan on one print
    r = client.post(f"/api/sheets/{sid}/pipes", json={"points": [[100, 600], [190, 600]], "system": "CW"})
    pipe_id = r.json()["id"]
    k = 11 / 30  # a 30 x 42 sheet fitted to 11 x 17
    sheet = client.post(f"/api/sheets/{sid}/scale", json={"print_factor": round(k, 4)}).json()
    got = [v["scale"] for v in sheet["views"]]
    assert [g["pts_per_ft"] for g in got] == [pytest.approx(18 * k, rel=1e-3), pytest.approx(27 * k, rel=1e-3)]
    assert all(g["source"] == "calibrated" and not g["needs_calibration"] and g["warning"] is None for g in got)
    assert all(g["printed_pts_per_ft"] and g["print_sizes"] for g in got)  # another size can still be picked
    assert sheet["scale"]["pts_per_ft"] == pytest.approx(18 * k, rel=1e-3) and not sheet["scale"]["needs_calibration"]
    assert PROVISIONAL not in sheet["warnings"]
    pipe = next(p for p in _detail(client, sid)["pipes"] if p["id"] == pipe_id)
    assert pipe["length_ft"] == pytest.approx(90 / (18 * k), rel=1e-3)
    assert not any("provisional" in w for w in client.get(f"/api/projects/{pid}/takeoff").json()["warnings"])
    event = client.get(f"/api/sheets/{sid}/history").json()[0]
    assert event["summary"].startswith("Set the print size of ") and "30 × 42 (ARCH E1)" in event["summary"]
    # picking again (half size) works from the printed scale, not from the last pick
    sheet = client.post(f"/api/sheets/{sid}/scale", json={"print_factor": 0.5}).json()
    assert [v["scale"]["pts_per_ft"] for v in sheet["views"]] == [pytest.approx(9.0), pytest.approx(13.5)]


def test_picking_the_print_size_of_one_view_keeps_the_others_doubt(client, analyzed):
    sid = analyzed["plan"]["id"]
    _provisional_views(sid, 18.0, 18.0)
    sheet = client.post(f"/api/sheets/{sid}/scale", json={"print_factor": 1.0, "view_id": 2}).json()
    assert [v["scale"]["needs_calibration"] for v in sheet["views"]] == [True, False]
    assert sheet["views"][1]["scale"]["pts_per_ft"] == pytest.approx(18.0)
    assert PROVISIONAL in sheet["warnings"]  # view 1 still uses the guess


def test_print_size_pick_is_validated(client, analyzed):
    sid = analyzed["plan"]["id"]
    _set_views(sid, [_view(1, (0, 0, 1224, 792), pts_per_ft=18.0)], scales.coerce_scale({"pts_per_ft": 18.0}))
    r = client.post(f"/api/sheets/{sid}/scale", json={"print_factor": 0.5})
    assert r.status_code == 422 and "print size" in r.text  # nothing on the sheet depends on it
    _provisional_views(sid, 18.0)
    for body in ({"print_factor": 0.0}, {"print_factor": 1.5}, {"print_factor": 0.05},
                 {"print_factor": 0.5, "pts_per_ft": 9.0}, {"print_factor": 0.5, "view_id": 9}):
        assert client.post(f"/api/sheets/{sid}/scale", json=body).status_code == 422, body


def test_undo_of_a_print_size_pick_brings_back_the_provisional_scale(client, analyzed):
    sid = analyzed["plan"]["id"]
    _provisional_views(sid, 18.0)
    before = _detail(client, sid)["sheet"]
    client.post(f"/api/sheets/{sid}/scale", json={"print_factor": 1.0})
    body = {"scale": before["scale"], "views": [{"id": v["id"], "scale": v["scale"]} for v in before["views"]],
            "warnings": before["warnings"]}
    sheet = client.post(f"/api/sheets/{sid}/scale/restore", json=body).json()
    assert sheet["views"][0]["scale"]["needs_calibration"] and sheet["views"][0]["scale"]["pts_per_ft"] == 9.0
    assert PROVISIONAL in sheet["warnings"]


def test_restore_cleans_the_printed_scale_and_print_sizes(client, analyzed):
    sid = analyzed["plan"]["id"]
    _provisional_views(sid, 18.0)
    before = _detail(client, sid)["sheet"]
    scale = {**before["views"][0]["scale"],
             "print_sizes": [{"label": "  Half size (22 × 34)" + "x" * 5000, "factor": 0.5},
                             {"label": "Too big", "factor": 1.5}, {"label": "Too small", "factor": 0.05},
                             {"label": "Not a number", "factor": float("nan")},
                             {"label": "Full size", "factor": 1.0}]}
    body = {"scale": {**scale, "printed_pts_per_ft": float("inf")},
            "views": [{"id": before["views"][0]["id"], "scale": scale}], "warnings": before["warnings"]}
    # NaN and Infinity as Python's json writes them (the test client refuses to send them)
    sheet = client.post(f"/api/sheets/{sid}/scale/restore", content=json.dumps(body),
                        headers={"Content-Type": "application/json"}).json()
    view = sheet["views"][0]["scale"]
    assert [o["factor"] for o in view["print_sizes"]] == [0.5, 1.0]  # out-of-range and NaN factors dropped
    label = view["print_sizes"][0]["label"]
    assert label.startswith("Half size (22 × 34)") and len(label) == scales.MAX_PRINT_SIZE_LABEL
    assert view["printed_pts_per_ft"] == 18.0
    assert sheet["scale"]["printed_pts_per_ft"] is None  # not finite: dropped
    # a printed scale out of range is refused like any other scale
    bad = {**body, "scale": {**scale, "printed_pts_per_ft": 20000.0}}
    assert client.post(f"/api/sheets/{sid}/scale/restore", content=json.dumps(bad),
                       headers={"Content-Type": "application/json"}).status_code == 422
    # the cleaned print sizes can still be picked
    sheet = client.post(f"/api/sheets/{sid}/scale", json={"print_factor": 0.5}).json()
    assert sheet["views"][0]["scale"]["pts_per_ft"] == pytest.approx(9.0)


def test_scale_out_of_range_is_rejected(client, analyzed):
    sid = analyzed["plan"]["id"]
    for body in ({"pts_per_ft": 1e-300}, {"pts_per_ft": 20000},
                 {"p1": [0, 0], "p2": [100, 0], "distance_ft": 1e-300}):
        assert client.post(f"/api/sheets/{sid}/scale", json=body).status_code == 422, body
    for pts in ([[0, 0], [1e300, 0]], [[0, 0], [1e308, 1e308]], [[-5000, 0], [10, 10]]):
        assert client.post(f"/api/sheets/{sid}/pipes", json={"points": pts}).status_code == 422, pts
    assert client.post(f"/api/sheets/{sid}/fittings", json={"x": 1e300, "y": 0, "type": "tee"}).status_code == 422
    assert client.post(f"/api/sheets/{sid}/fixtures",
                       json={"bbox": [0, 0, 1e300, 10], "type": "water_closet"}).status_code == 422
    assert client.get(f"/api/projects/{analyzed['pid']}/takeoff").status_code == 200


def test_reanalysis_keeps_the_calibrated_scale(client, analyzed):
    sid = analyzed["plan"]["id"]
    client.post(f"/api/sheets/{sid}/scale", json={"pts_per_ft": 9})
    d = _detail(client, sid)
    san = _pipe_by_system(d, "SAN")
    assert san["length_ft"] == pytest.approx(20.0)
    client.patch(f"/api/pipes/{san['id']}", json={"status": "verified"})
    manual = client.post(f"/api/sheets/{sid}/pipes", json={"points": [[50, 700], [140, 700]], "system": "GAS"}).json()
    assert manual["length_ft"] == pytest.approx(10.0)
    before = d["sheet"]["counts"]["pipe_ft"] + 10.0

    job = wait_job(client, client.post(f"/api/sheets/{sid}/reanalyze", json={"keep_reviewed": True}).json()["id"])
    assert job["status"] == "done"
    d2 = _detail(client, sid)
    sc = d2["sheet"]["scale"]
    assert sc["source"] == "calibrated" and sc["pts_per_ft"] == pytest.approx(9.0)
    assert d2["sheet"]["views"][0]["scale"]["pts_per_ft"] == pytest.approx(9.0)
    assert d2["sheet"]["views"][1]["scale"]["nts"] is True
    assert d2["sheet"]["counts"]["pipe_ft"] == pytest.approx(before, abs=0.01)
    lengths = {p["id"]: p["length_ft"] for p in d2["pipes"]}
    assert lengths[san["id"]] == pytest.approx(20.0) and lengths[manual["id"]] == pytest.approx(10.0)

    # a view-level calibration (the riser) survives too
    client.post(f"/api/sheets/{sid}/scale", json={"view_id": 2, "pts_per_ft": 18})
    wait_job(client, client.post(f"/api/sheets/{sid}/reanalyze", json={"keep_reviewed": False}).json()["id"])
    views = _detail(client, sid)["sheet"]["views"]
    assert views[1]["scale"]["pts_per_ft"] == pytest.approx(18.0) and views[1]["scale"]["source"] == "calibrated"


def test_reanalysis_remeasures_kept_pipes_when_the_detected_scale_changes(client, analyzed, pipeline):
    from app.pipeline.types import ScaleInfo, View

    sid = analyzed["plan"]["id"]
    manual = client.post(f"/api/sheets/{sid}/pipes", json={"points": [[50, 700], [140, 700]], "system": "GAS"}).json()
    assert manual["length_ft"] == pytest.approx(5.0)  # detected 1/4"
    eighth = ScaleInfo(pts_per_ft=9.0, text='1/8" = 1\'-0"', source="text", confidence=0.9)
    pipeline.views[0] = [View(id=1, bbox=(0, 0, 800, 792), title="PLUMBING PLAN", kind="plan", scale=eighth)]
    pipeline.scales[0] = eighth
    wait_job(client, client.post(f"/api/sheets/{sid}/reanalyze", json={}).json()["id"])
    d = _detail(client, sid)
    assert d["sheet"]["scale"]["pts_per_ft"] == pytest.approx(9.0)
    assert next(p for p in d["pipes"] if p["id"] == manual["id"])["length_ft"] == pytest.approx(10.0)


def test_first_analysis_keeps_work_done_while_the_sheet_was_pending(client, analyzed):
    """A calibration and a hand-drawn pipe made while the sheet was still 'pending'."""
    from app.pipeline.types import DetectedPipe, ScaleInfo, SheetAnalysis, View
    from app.services import persistence

    sid = analyzed["plan"]["id"]
    with db.session_scope() as s:  # back to the state of a sheet that was never analyzed
        for model in (Pipe, Fitting, Fixture):
            s.execute(model.__table__.delete().where(model.sheet_id == sid))
        sheet = s.get(Sheet, sid)
        sheet.views, sheet.scale, sheet.status = [], scales.coerce_scale({}), "pending"
    manual = client.post(f"/api/sheets/{sid}/pipes", json={"points": [[50, 700], [140, 700]], "system": "GAS"}).json()
    assert manual["length_ft"] is None
    client.post(f"/api/sheets/{sid}/scale", json={"pts_per_ft": 18})
    half = ScaleInfo(pts_per_ft=36.0, text='1/2" = 1\'-0"', source="text", confidence=0.9)
    analysis = SheetAnalysis(
        meta=SheetMeta(sheet_number="P1.0", sheet_type="plan"),
        views=[View(id=1, bbox=(0, 0, 800, 792), kind="plan", scale=half),
               View(id=2, bbox=(800, 0, 1224, 792), kind="riser", scale=ScaleInfo(nts=True, source="text"))],
        scale=half,
        pipes=[DetectedPipe(points=[(100, 100), (280, 100)], system="SAN", size_in=4.0, view_id=1)],
        warnings=[NO_SCALE_WARNING],
    )
    with db.session_scope() as s:
        sheet = s.get(Sheet, sid)
        persistence.apply_analysis(s, sheet, analysis, keep_reviewed=True)
    d = _detail(client, sid)
    assert d["sheet"]["scale"]["pts_per_ft"] == pytest.approx(18.0) and d["sheet"]["scale"]["source"] == "calibrated"
    assert d["sheet"]["views"][0]["scale"]["pts_per_ft"] == pytest.approx(18.0)
    assert d["sheet"]["views"][1]["scale"]["nts"] is True
    lengths = {p["system"]: p["length_ft"] for p in d["pipes"]}
    assert lengths["GAS"] == pytest.approx(5.0) and lengths["SAN"] == pytest.approx(10.0)
    assert NO_SCALE_WARNING not in d["sheet"]["warnings"]


def test_inferred_half_size_scale_round_trips_and_replaces_the_scan_warning(client, analyzed):
    """A traced half-size scan: the scale estimated from the lettering is 'inferred' (not
    'measured'), and its warning replaces the generic scanned-print warning."""
    from app.pipeline.types import ScaleInfo, SheetAnalysis, View
    from app.services import persistence

    sid = analyzed["plan"]["id"]
    half = persistence.scale_views.scanned_half_size_warning(17 * 72, 11 * 72)
    assert half
    with db.session_scope() as s:
        sheet = s.get(Sheet, sid)
        sheet.is_raster, sheet.width, sheet.height = True, 17 * 72.0, 11 * 72.0
        sheet.warnings = [half]
        sheet.scale = scales.coerce_scale({"warning": half})
    inferred = ScaleInfo(pts_per_ft=9.0, text='1/4" = 1\'-0"', source="inferred", confidence=0.45,
                         warning="This 11x17 sheet looks like a half-size print: its lettering is only .03\" tall.")
    analysis = SheetAnalysis(
        meta=SheetMeta(sheet_number="P1.0", sheet_type="plan"),
        views=[View(id=1, bbox=(0, 0, 1224, 792), kind="plan", scale=inferred)],
        scale=inferred,
        warnings=[half, "Detected from a scanned image."],
    )
    with db.session_scope() as s:
        persistence.apply_analysis(s, s.get(Sheet, sid), analysis, keep_reviewed=True)
    d = _detail(client, sid)
    assert d["sheet"]["scale"]["source"] == "inferred" and d["sheet"]["scale"]["pts_per_ft"] == pytest.approx(9.0)
    assert d["sheet"]["views"][0]["scale"]["source"] == "inferred"
    assert half not in d["sheet"]["warnings"]
    assert d["sheet"]["warnings"].count(inferred.warning) == 1


def test_undo_of_a_delete_restores_the_detected_items_as_they_were(client, analyzed):
    """Undo restores the original records (same id, source, confidence, status), not new
    hand-placed items; the history says 'Restored' and the deletion no longer counts."""
    sid = analyzed["plan"]["id"]
    d = _detail(client, sid)
    pipe = next(p for p in d["pipes"] if p["source"] == "auto")
    assert client.delete(f"/api/pipes/{pipe['id']}").status_code == 204
    r = client.post(f"/api/sheets/{sid}/items/restore", json={"pipes": [pipe]})
    assert r.status_code == 200, r.text
    back = next(p for p in r.json()["pipes"] if p["id"] == pipe["id"])
    for key in ("source", "status", "confidence", "system", "size_in", "view_id", "length_ft", "points"):
        assert back[key] == pipe[key], key
    events = client.get(f"/api/sheets/{sid}/history").json()
    assert events[0]["action"] == "restore" and events[0]["entity_id"] == pipe["id"]
    assert events[0]["summary"].startswith("Restored ")

    # several items deleted together come back together
    d = _detail(client, sid)
    pipes, fittings = d["pipes"][:2], d["fittings"][:1]
    body = {"op": "delete", "pipe_ids": [p["id"] for p in pipes], "fitting_ids": [f["id"] for f in fittings]}
    assert client.post(f"/api/sheets/{sid}/items/bulk", json=body).status_code == 200
    r = client.post(f"/api/sheets/{sid}/items/restore", json={"pipes": pipes, "fittings": fittings})
    got = r.json()
    assert {p["id"] for p in pipes} <= {p["id"] for p in got["pipes"]}
    assert {f["id"] for f in fittings} <= {f["id"] for f in got["fittings"]}
    restored = next(f for f in got["fittings"] if f["id"] == fittings[0]["id"])
    assert (restored["source"], restored["confidence"]) == (fittings[0]["source"], fittings[0]["confidence"])

    # only what the history shows deleted from this sheet, and only once
    again = client.post(f"/api/sheets/{sid}/items/restore", json={"pipes": [pipe]}).json()
    assert [p["id"] for p in again["pipes"]].count(pipe["id"]) == 1
    forged = {**pipe, "id": "f" * 32, "source": "auto", "confidence": 0.99}
    out = client.post(f"/api/sheets/{sid}/items/restore", json={"pipes": [forged]}).json()
    assert all(p["id"] != forged["id"] for p in out["pipes"])


def test_restore_cancels_the_deletion_in_correction_effort(client, analyzed):
    from app.services import benchmarks as bench

    sid = analyzed["plan"]["id"]
    fixture = _detail(client, sid)["fixtures"][0]
    assert client.delete(f"/api/fixtures/{fixture['id']}").status_code == 204
    client.post(f"/api/sheets/{sid}/items/restore", json={"fixtures": [fixture]})
    with db.session_scope() as s:
        effort = bench._history_effort(s, analyzed["pid"], {})
    sheet = next(e for e in effort.sheets if e.sheet_id == sid)
    assert sheet.deletions == 0 and sheet.additions == 0


# ------------------------------------------------------------------ fittings follow pipes

@pytest.fixture()
def tee_sheet(client, analyzed, pipeline):
    """Plan sheet re-detected as: a 1" CW run, a 1" CW branch teeing off it and bending once."""
    from app.pipeline.types import DetectedFitting, DetectedPipe

    pipeline.pipes[0] = [
        DetectedPipe(points=[(100, 100), (400, 100)], system="CW", size_in=1.0, view_id=1),
        DetectedPipe(points=[(250, 100), (250, 250), (350, 250)], system="CW", size_in=1.0, view_id=1),
    ]
    pipeline.fittings[0] = [
        DetectedFitting(x=250, y=100, type="tee", system="CW", size_in=1.0, size2_in=1.0, view_id=1),
        DetectedFitting(x=250, y=250, type="elbow_90", system="CW", size_in=1.0, view_id=1),
    ]
    sid = analyzed["plan"]["id"]
    wait_job(client, client.post(f"/api/sheets/{sid}/reanalyze", json={"keep_reviewed": False}).json()["id"])
    d = _detail(client, sid)
    run = next(p for p in d["pipes"] if len(p["points"]) == 2)
    branch = next(p for p in d["pipes"] if len(p["points"]) == 3)
    return {"sid": sid, "run": run, "branch": branch}


def _fits(client, sid: str) -> dict[str, dict]:
    return {f["type"]: f for f in _detail(client, sid)["fittings"]}


def test_fittings_follow_pipe_corrections(client, tee_sheet):
    sid, run, branch = tee_sheet["sid"], tee_sheet["run"], tee_sheet["branch"]
    client.patch(f"/api/pipes/{branch['id']}", json={"size_in": 1.25})
    f = _fits(client, sid)
    assert (f["elbow_90"]["size_in"], f["elbow_90"]["size2_in"]) == (1.25, None)
    assert (f["tee"]["size_in"], f["tee"]["size2_in"]) == (1.0, 1.25)  # run x branch
    assert f["tee"]["status"] == "auto" and f["tee"]["source"] == "auto"

    client.patch(f"/api/pipes/{branch['id']}", json={"system": "HW", "existing": True})
    f = _fits(client, sid)
    assert f["elbow_90"]["system"] == "HW" and f["elbow_90"]["existing"] is True
    assert f["tee"]["system"] == "CW" and f["tee"]["existing"] is False  # the run is still new CW
    client.patch(f"/api/pipes/{run['id']}", json={"existing": True})
    assert _fits(client, sid)["tee"]["existing"] is True

    # undo = the inverse PATCH: the fittings come back too
    client.patch(f"/api/pipes/{run['id']}", json={"existing": False})
    client.patch(f"/api/pipes/{branch['id']}", json={"system": "CW", "existing": False, "size_in": 1.0})
    f = _fits(client, sid)
    assert (f["tee"]["system"], f["tee"]["size_in"], f["tee"]["size2_in"], f["tee"]["existing"]) == ("CW", 1.0, 1.0, False)
    assert (f["elbow_90"]["system"], f["elbow_90"]["size_in"]) == ("CW", 1.0)

    # bulk update cascades to the fittings that were not selected
    r = client.post(f"/api/sheets/{sid}/items/bulk", json={"op": "update", "pipe_ids": [run["id"]], "size_in": 2})
    tee = next(x for x in r.json()["fittings"] if x["type"] == "tee")
    assert (tee["size_in"], tee["size2_in"]) == (2.0, 1.0)


def test_riser_marks_keep_their_note_size_when_the_pipe_changes(client, analyzed, pipeline):
    """A riser mark sits at distance 0 from the pipe that turns there; its size and system come
    from the riser note and set the vertical pipe line, so a pipe edit must not rewrite them."""
    from app.pipeline.types import DetectedFitting, DetectedPipe

    pipeline.pipes[0] = [
        DetectedPipe(points=[(100, 100), (300, 100)], system="VENT", size_in=2.0, view_id=1),
        DetectedPipe(points=[(100, 300), (300, 300)], system="VENT", size_in=None, view_id=1),
    ]
    pipeline.fittings[0] = [
        DetectedFitting(x=300, y=100, type="riser", system="VENT", size_in=2.0, view_id=1),
        DetectedFitting(x=300, y=300, type="riser", system="VENT", size_in=2.0, view_id=1),
        DetectedFitting(x=100, y=100, type="cap", system="VENT", size_in=2.0, view_id=1),
    ]
    sid = analyzed["plan"]["id"]
    wait_job(client, client.post(f"/api/sheets/{sid}/reanalyze", json={"keep_reviewed": False}).json()["id"])
    d = _detail(client, sid)
    arm = next(p for p in d["pipes"] if p["points"][0][1] == 100)
    unsized = next(p for p in d["pipes"] if p["points"][0][1] == 300)

    assert client.patch(f"/api/pipes/{arm['id']}", json={"size_in": 1.5, "system": "SAN"}).status_code == 200
    fits = _detail(client, sid)["fittings"]
    mark = next(f for f in fits if f["type"] == "riser" and f["y"] == 100)
    assert (mark["size_in"], mark["size2_in"], mark["system"], mark["status"]) == (2.0, None, "VENT", "auto")
    cap = next(f for f in fits if f["type"] == "cap")
    assert (cap["size_in"], cap["system"]) == (1.5, "SAN")  # ordinary fittings still follow

    assert client.patch(f"/api/pipes/{unsized['id']}", json={"existing": False}).status_code == 200
    assert client.patch(f"/api/pipes/{unsized['id']}", json={"existing": True}).status_code == 200
    mark = next(f for f in _detail(client, sid)["fittings"] if f["type"] == "riser" and f["y"] == 300)
    assert (mark["size_in"], mark["existing"]) == (2.0, False)


def test_reviewed_fittings_are_never_resynced(client, tee_sheet):
    sid, branch = tee_sheet["sid"], tee_sheet["branch"]
    f = _fits(client, sid)
    client.patch(f"/api/fittings/{f['tee']['id']}", json={"status": "verified"})
    client.patch(f"/api/fittings/{f['elbow_90']['id']}", json={"size_in": 3})  # edited by hand
    client.patch(f"/api/pipes/{branch['id']}", json={"size_in": 2, "system": "HW"})
    f = _fits(client, sid)
    assert (f["tee"]["size2_in"], f["tee"]["system"], f["tee"]["status"]) == (1.0, "CW", "verified")
    assert (f["elbow_90"]["size_in"], f["elbow_90"]["system"]) == (3.0, "CW")
    # bulk-updating a pipe together with a fitting: the selected fitting keeps the explicit values
    r = client.post(f"/api/sheets/{sid}/items/bulk",
                    json={"op": "update", "pipe_ids": [branch["id"]], "fitting_ids": [f["elbow_90"]["id"]], "system": "SAN"})
    assert next(x for x in r.json()["fittings"] if x["type"] == "elbow_90")["system"] == "SAN"


def test_deleting_and_redrawing_a_pipe_resyncs_its_fittings(client, tee_sheet):
    sid, run, branch = tee_sheet["sid"], tee_sheet["run"], tee_sheet["branch"]
    client.patch(f"/api/pipes/{run['id']}", json={"size_in": 2})
    assert _fits(client, sid)["tee"]["size_in"] == 2.0
    assert client.delete(f"/api/pipes/{run['id']}").status_code == 204
    # only the branch joins the tee now: its sizes follow the branch
    assert _fits(client, sid)["tee"]["size_in"] == 1.0
    # undo re-creates the run: the tee is re-derived from it
    client.post(f"/api/sheets/{sid}/pipes", json={"points": run["points"], "system": "CW", "size_in": 2})
    tee = _fits(client, sid)["tee"]
    assert (tee["size_in"], tee["size2_in"]) == (2.0, 1.0)
    # bulk delete of the branch: the elbow loses its only pipe (left for the takeoff check)
    client.post(f"/api/sheets/{sid}/items/bulk", json={"op": "delete", "pipe_ids": [branch["id"]]})
    tee = _fits(client, sid)["tee"]
    assert tee["size_in"] == 2.0


def test_keep_my_edits_reanalysis_rederives_fittings_on_edited_pipes(client, tee_sheet):
    sid, branch = tee_sheet["sid"], tee_sheet["branch"]
    client.patch(f"/api/pipes/{branch['id']}", json={"size_in": 1.5})
    wait_job(client, client.post(f"/api/sheets/{sid}/reanalyze", json={"keep_reviewed": True}).json()["id"])
    f = _fits(client, sid)
    assert (f["tee"]["size_in"], f["tee"]["size2_in"]) == (1.0, 1.5)
    assert f["elbow_90"]["size_in"] == 1.5


# ---------------------------------------------------------------------- sheet edit

def test_sheet_patch_and_user_fields_survive_reanalysis(client, analyzed):
    sid = analyzed["plan"]["id"]
    r = client.patch(f"/api/sheets/{sid}", json={"sheet_number": " P-101 ", "title": "LEVEL 1 PLUMBING",
                                                 "sheet_type": "enlarged_plan", "reviewed": True})
    assert r.status_code == 200
    s = r.json()
    assert s["sheet_number"] == "P-101" and s["sheet_type"] == "enlarged_plan" and s["reviewed"] is True
    assert client.patch(f"/api/sheets/{sid}", json={"discipline": "plumbingish"}).status_code == 422
    assert client.patch(f"/api/sheets/{sid}", json={"sheet_type": "poster"}).status_code == 422
    assert client.patch(f"/api/sheets/{analyzed['raster']['id']}", json={"included": False}).json()["included"] is False
    assert client.get(f"/api/projects/{analyzed['pid']}").json()["stats"]["sheets_reviewed"] == 1

    job = wait_job(client, client.post(f"/api/sheets/{sid}/reanalyze", json={}).json()["id"])
    assert job["status"] == "done"
    s = _detail(client, sid)["sheet"]
    assert s["sheet_number"] == "P-101" and s["title"] == "LEVEL 1 PLUMBING" and s["sheet_type"] == "enlarged_plan"
    assert s["discipline"] == "plumbing"  # untouched field refreshed from the detector


# ----------------------------------------------------------------------- reanalyze

def test_reanalyze_keeps_reviewed_items(client, analyzed, pipeline):
    pid, sid = analyzed["pid"], analyzed["plan"]["id"]
    d = _detail(client, sid)
    san = _pipe_by_system(d, "SAN")
    client.patch(f"/api/pipes/{san['id']}", json={"status": "verified"})
    manual = client.post(f"/api/sheets/{sid}/pipes", json={"points": [[50, 700], [150, 700]], "system": "GAS"}).json()
    fx = d["fixtures"][0]
    client.patch(f"/api/fixtures/{fx['id']}", json={"tag": "WC-1"})  # edited
    settings = client.get(f"/api/projects/{pid}/settings").json()
    client.put(f"/api/projects/{pid}/settings", json={**settings, "style_overrides": {"w9|#ff0000||X": "GAS"}})

    r = client.post(f"/api/sheets/{sid}/reanalyze",
                    json={"style_overrides": {"w1.00|#000000|6 3|": None, "w1.40|#000000||P-SAN": "san"}})
    assert r.status_code == 202, r.text
    assert r.json()["kind"] == "reanalyze_sheet" and r.json()["sheet_id"] == sid
    job = wait_job(client, r.json()["id"])
    assert job["status"] == "done", job
    assert job["message"].startswith("Re-analyzed P1.0")

    _, used = pipeline.detect_calls[-1]
    assert used.style_overrides == {"w9|#ff0000||X": "GAS", "w1.00|#000000|6 3|": None, "w1.40|#000000||P-SAN": "SAN"}

    d2 = _detail(client, sid)
    ids = {p["id"] for p in d2["pipes"]}
    assert san["id"] in ids and manual["id"] in ids
    # 4 fresh detections, the SAN one duplicates the verified pipe -> dropped
    assert len(d2["pipes"]) == 2 + 3
    assert sum(1 for p in d2["pipes"] if p["system"] == "SAN") == 1
    assert [f["id"] for f in d2["fixtures"]] == [fx["id"]]  # edited fixture kept, duplicate dropped
    assert len(d2["fittings"]) == 2

    # overrides persisted on the sheet; "" clears one
    with db.session_scope() as s:
        assert s.get(Sheet, sid).style_overrides == {"w1.00|#000000|6 3|": None, "w1.40|#000000||P-SAN": "SAN"}
    wait_job(client, client.post(f"/api/sheets/{sid}/reanalyze",
                                 json={"style_overrides": {"w1.00|#000000|6 3|": ""}, "keep_reviewed": False}).json()["id"])
    with db.session_scope() as s:
        assert s.get(Sheet, sid).style_overrides == {"w1.40|#000000||P-SAN": "SAN"}
    d3 = _detail(client, sid)
    assert len(d3["pipes"]) == 4 and all(p["source"] == "auto" for p in d3["pipes"])

    bad = client.post(f"/api/sheets/{sid}/reanalyze", json={"style_overrides": {"k": "LAVA"}})
    assert bad.status_code == 422
    assert client.post(f"/api/sheets/{'d' * 32}/reanalyze", json={}).status_code == 404


def test_reanalyze_raster_sheet_and_conflict(client, analyzed, monkeypatch, request):
    # With scan tracing off a scanned sheet stays a manual takeoff (with it on, re-analysis
    # traces the scan again: tests/test_isolation_e2e.py).
    monkeypatch.setenv("SCAN_DETECTION", "false")
    reset_settings()
    request.addfinalizer(reset_settings)
    rid, sid = analyzed["raster"]["id"], analyzed["plan"]["id"]
    job = wait_job(client, client.post(f"/api/sheets/{rid}/reanalyze", json={}).json()["id"])
    assert job["status"] == "done"
    s = _detail(client, rid)["sheet"]
    assert s["status"] == "skipped" and s["warnings"].count(RASTER_WARNING) == 1

    with db.session_scope() as s:
        sheet = s.get(Sheet, sid)
        s.add(Job(project_id=sheet.project_id, sheet_id=sid, kind="reanalyze_sheet", status="running"))
    r = client.post(f"/api/sheets/{sid}/reanalyze", json={})
    assert r.status_code == 409
    active = client.get(f"/api/projects/{analyzed['pid']}/jobs?active=true").json()
    assert len(active) == 1 and active[0]["status"] == "running"


def test_reanalyze_falls_back_when_page_cache_missing(client, analyzed):
    sid = analyzed["plan"]["id"]
    cache = storage.cache_dir(analyzed["pid"], analyzed["doc"]["id"]) / "page_000.json"
    cache.unlink()
    job = wait_job(client, client.post(f"/api/sheets/{sid}/reanalyze", json={"keep_reviewed": False}).json()["id"])
    assert job["status"] == "done", job
    assert _detail(client, sid)["sheet"]["counts"]["pipes"] == 4


# --------------------------------------------------------------------- find similar

def test_find_similar_sheet_scope(client, analyzed, pipeline):
    sid = analyzed["plan"]["id"]
    example = (500.0, 500.0, 520.0, 520.0)
    pipeline.similar = lambda page, bbox, target: [bbox, (600, 500, 620, 520), (301, 301, 321, 321), (5, 5, 5, 9)]
    # (301..) overlaps the detected water closet only if same type -> request water_closet
    r = client.post(f"/api/sheets/{sid}/fixtures/find-similar", json={"bbox": example, "type": "water_closet",
                                                                      "tag": "wc"})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["matched_sheets"] == 1
    assert [tuple(f["bbox"]) for f in res["created"]] == [example, (600, 500, 620, 520)]
    assert all(f["source"] == "manual" and f["status"] == "edited" and f["tag"] == "WC" for f in res["created"])
    call = pipeline.similar_calls[-1]
    assert call["page"] == 0 and call["target"] is None and call["image"].endswith("page_000.png")

    # running it again creates nothing new (all overlap existing fixtures of that type)
    again = client.post(f"/api/sheets/{sid}/fixtures/find-similar", json={"bbox": example, "type": "water_closet"})
    assert again.json() == {"created": [], "matched_sheets": 0, "already_counted": 3}

    assert client.post(f"/api/sheets/{sid}/fixtures/find-similar",
                       json={"bbox": example, "type": "spaceship"}).status_code == 422
    assert client.post(f"/api/sheets/{sid}/fixtures/find-similar",
                       json={"bbox": example, "type": "water_closet", "threshold": 0}).status_code == 422


def test_find_similar_does_not_recount_fixtures_counted_at_their_tag(client, analyzed, pipeline):
    """A detected fixture whose box is its tag stands for the nearest matching symbol."""
    sid = analyzed["plan"]["id"]
    with db.session_scope() as s:
        fx = s.scalars(select(Fixture).where(Fixture.sheet_id == sid)).one()  # WC box (300,300)-(320,320)
        fx.meta = {"detector": "tag", "at_tag": True}
    symbols = [(330, 290, 360, 330), (420, 290, 450, 330), (900, 600, 930, 640)]  # 1st beside the tag
    pipeline.similar = lambda page, bbox, target: symbols
    res = client.post(f"/api/sheets/{sid}/fixtures/find-similar",
                      json={"bbox": symbols[0], "type": "water_closet", "tag": "WC"}).json()
    assert [tuple(f["bbox"]) for f in res["created"]] == [symbols[1], symbols[2]]
    assert res["already_counted"] == 1
    assert sum(1 for f in _detail(client, sid)["fixtures"] if f["type"] == "water_closet") == 3


def test_find_similar_project_scope(client, analyzed, pipeline):
    sid, rid = analyzed["plan"]["id"], analyzed["raster"]["id"]

    def similar(page, bbox, target):
        if target is None:
            return [bbox]
        return [(100, 100, 110, 110), (200, 100, 210, 110)]

    pipeline.similar = similar
    r = client.post(f"/api/sheets/{sid}/fixtures/find-similar",
                    json={"bbox": [700, 700, 712, 712], "type": "floor_drain", "scope": "project", "threshold": 0.7})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["matched_sheets"] == 2 and len(res["created"]) == 3
    assert {f["sheet_id"] for f in res["created"]} == {sid, rid}
    target_call = next(c for c in pipeline.similar_calls if c["target"] == 1)
    assert target_call["target_image"].endswith("page_001.png") and target_call["threshold"] == 0.7

    # excluded sheets are not searched
    client.patch(f"/api/sheets/{rid}", json={"included": False})
    pipeline.similar_calls.clear()
    client.post(f"/api/sheets/{sid}/fixtures/find-similar",
                json={"bbox": [700, 700, 712, 712], "type": "cleanout", "scope": "project"})
    assert [c["target"] for c in pipeline.similar_calls] == [None]


# ------------------------------------------------------------------------- deletes

def _count(model) -> int:
    with db.session_scope() as s:
        return s.scalar(select(func.count()).select_from(model)) or 0


def test_delete_document_cascades(client, analyzed):
    pid, did = analyzed["pid"], analyzed["doc"]["id"]
    doc_dir = storage.document_dir(pid, did)
    assert (doc_dir / "source.pdf").is_file()
    assert _count(Pipe) == 4
    assert client.delete(f"/api/documents/{did}").status_code == 204
    assert not doc_dir.exists()
    assert client.get(f"/api/projects/{pid}/sheets").json() == []
    assert client.get(f"/api/sheets/{analyzed['plan']['id']}").status_code == 404
    assert (_count(Sheet), _count(Pipe), _count(Fitting), _count(Fixture)) == (0, 0, 0, 0)
    # job history survives with the document reference cleared
    assert client.get(f"/api/jobs/{analyzed['job']['id']}").json()["document_id"] is None
    assert client.delete(f"/api/documents/{did}").status_code == 404
    assert client.get(f"/api/documents/{did}/file").status_code == 404


def test_delete_project_cascades(client, analyzed):
    pid = analyzed["pid"]
    keep = _project(client, "Other")
    assert storage.project_dir(pid).exists()
    assert client.delete(f"/api/projects/{pid}").status_code == 204
    assert not storage.project_dir(pid).exists()
    assert (_count(Document), _count(Sheet), _count(Pipe), _count(Job)) == (0, 0, 0, 0)
    assert client.get(f"/api/jobs/{analyzed['job']['id']}").status_code == 404
    assert [p["id"] for p in client.get("/api/projects").json()] == [keep]


def test_not_found_routes(client):
    missing = "e" * 32
    for method, path in [
        ("get", f"/api/projects/{missing}"),
        ("get", f"/api/projects/{missing}/documents"),
        ("get", f"/api/projects/{missing}/sheets"),
        ("get", f"/api/projects/{missing}/jobs"),
        ("get", f"/api/jobs/{missing}"),
        ("get", f"/api/sheets/{missing}"),
        ("get", f"/api/sheets/{missing}/thumb"),
        ("patch", f"/api/sheets/{missing}"),
        ("delete", f"/api/fixtures/{missing}"),
        ("get", f"/api/projects/{missing}/takeoff"),
    ]:
        kwargs = {"json": {}} if method == "patch" else {}
        r = getattr(client, method)(path, **kwargs)
        assert r.status_code == 404, (method, path, r.status_code)
        assert "detail" in r.json()


# ------------------------------------------------------------------- job recovery

def test_interrupted_jobs_are_recovered_on_startup(data_dir, pipeline):
    with TestClient(create_app()) as c:
        pid = _project(c)
    with db.session_scope() as s:
        doc = Document(project_id=pid, filename="x.pdf", status="processing")
        s.add(doc)
        s.flush()
        sheet = Sheet(project_id=pid, document_id=doc.id, page_index=0, width=10, height=10, image_path="p.png",
                      thumb_path="t.png", status="analyzing")
        s.add(sheet)
        s.flush()
        running = Job(project_id=pid, document_id=doc.id, kind="analyze_document", status="running")
        queued = Job(project_id=pid, sheet_id=sheet.id, kind="reanalyze_sheet", status="queued")
        s.add_all([running, queued])
        s.flush()
        ids = (running.id, queued.id, doc.id)
    with TestClient(create_app()) as c:
        for jid in ids[:2]:
            j = c.get(f"/api/jobs/{jid}").json()
            assert j["status"] == "error" and j["error"] == "The server restarted before the analysis finished." and j["finished_at"]
        doc = c.get(f"/api/projects/{pid}/documents").json()[0]
        assert doc["status"] == "error" and doc["error"] == "The server restarted before the analysis finished."
        s = c.get(f"/api/projects/{pid}/sheets").json()[0]
        assert s["status"] == "error"
        assert c.get(f"/api/projects/{pid}/jobs?active=true").json() == []


def test_job_runner_records_failures(data_dir, pipeline):
    with TestClient(create_app()):
        with db.session_scope() as s:
            p = Project(name="x")
            s.add(p)
            s.flush()
            job = jobs.create_job(s, "analyze_document", p.id)
            jid = job.id

        def boom(progress):
            progress(0.4, "Halfway")
            progress(0.2, "Going backwards")  # progress is monotonic
            raise ValueError("kaput")

        jobs.submit(jid, boom).result(timeout=10)
        with db.session_scope() as s:
            j = s.get(Job, jid)
            assert j.status == "error" and j.error == "Kaput." and j.progress == pytest.approx(0.4)


def test_job_errors_are_plain_sentences():
    assert jobs._describe(RuntimeError("No pages could be read from the PDF")) == "No pages could be read from the PDF."
    assert jobs._describe(KeyError("x")) == jobs.UNEXPECTED_MESSAGE
    assert jobs._describe(RuntimeError("line 1\nline 2")) == jobs.UNEXPECTED_MESSAGE
    assert jobs._describe(MemoryError()).startswith("The server ran out of memory while analyzing this file. Split")
    assert "contact your administrator" in jobs.UNEXPECTED_MESSAGE


# ------------------------------------------------------------------------- storage

def test_storage_path_safety(data_dir):
    base = data_dir / "x"
    base.mkdir()
    assert storage.resolve_inside(base, "pages/page_000.png") == (base / "pages/page_000.png").resolve()
    for bad in ["../secret", "/etc/passwd", "pages/../../../y", ""]:
        with pytest.raises(storage.UnsafePathError):
            storage.resolve_inside(base, bad)
    with pytest.raises(storage.UnsafePathError):
        storage.project_dir("../../etc")
    assert storage.safe_filename("C:\\Users\\me\\Plans Rev 3.pdf") == "Plans Rev 3.pdf"
    assert storage.safe_filename("../../evil\x00.pdf") == "evil_.pdf"
    assert storage.safe_filename(None) == "drawings.pdf"
    assert len(storage.safe_filename("a" * 400 + ".pdf")) <= 200


# ----------------------------------------------------------------------------- SPA

def test_spa_is_served_with_fallback(data_dir, pipeline, monkeypatch, tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>app</title>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    monkeypatch.setenv("FRONTEND_DIST", str(dist))
    with TestClient(create_app()) as c:
        assert "<title>app</title>" in c.get("/").text
        assert "<title>app</title>" in c.get("/projects/123/sheets/4").text
        js = c.get("/assets/app.js")
        assert js.text == "console.log(1)" and "immutable" in js.headers["cache-control"]
        assert c.get("/api/nothing-here").status_code == 404
        assert c.get("/api/health").json()["status"] == "ok"
        assert "<title>app</title>" in c.get("/../../etc/passwd").text


# ------------------------------------------------------------------------- takeoff

def test_takeoff_and_exports(client, analyzed):
    pytest.importorskip("app.takeoff.compute")
    pytest.importorskip("app.takeoff.export")
    pid, sid = analyzed["pid"], analyzed["plan"]["id"]
    client.post(f"/api/sheets/{sid}/pipes", json={"points": [[100, 600], [280, 600]], "system": "SAN", "size_in": 4,
                                                  "existing": True})
    r = client.get(f"/api/projects/{pid}/takeoff")
    assert r.status_code == 200, r.text
    t = r.json()
    assert t["project_id"] == pid and t["lines"]
    assert t["summary"]["total_pipe_ft"] > 0
    with_existing = client.get(f"/api/projects/{pid}/takeoff?include_existing=true").json()
    assert with_existing["summary"]["total_pipe_ft"] >= t["summary"]["total_pipe_ft"]
    only_raster = client.get(f"/api/projects/{pid}/takeoff?sheet_ids={analyzed['raster']['id']}").json()
    assert only_raster["summary"]["total_pipe_ft"] == 0
    assert client.get(f"/api/projects/{pid}/takeoff?sheet_ids=../x").status_code == 422

    csv = client.get(f"/api/projects/{pid}/export.csv")
    assert csv.status_code == 200 and csv.headers["content-type"].startswith("text/csv")
    assert "attachment" in csv.headers["content-disposition"] and ".csv" in csv.headers["content-disposition"]

    xlsx = client.get(f"/api/projects/{pid}/export.xlsx")
    assert xlsx.status_code == 200 and xlsx.content[:2] == b"PK"
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(xlsx.content))
    assert wb.sheetnames

    pdf = client.get(f"/api/projects/{pid}/export.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF-")
    with pikepdf.open(io.BytesIO(pdf.content)) as marked:
        assert len(marked.pages) >= 2  # summary + the marked plan sheet


def test_unhandled_errors_return_json_500(client, analyzed, monkeypatch, pipeline):
    def explode(*a, **kw):
        raise RuntimeError("matcher bug")

    monkeypatch.setattr(sys.modules["app.pipeline.fixtures"], "find_similar", explode)
    c = TestClient(client.app, raise_server_exceptions=False)
    r = c.post(f"/api/sheets/{analyzed['plan']['id']}/fixtures/find-similar",
               json={"bbox": [1, 1, 5, 5], "type": "floor_drain"})
    assert r.status_code == 500 and r.json() == {"detail": "Internal server error"}


def test_detected_items_ignore_bad_detector_output(client, analyzed):
    """Persistence-level guard: detector output that is not even the right type."""
    from app.services import persistence

    with db.session_scope() as s:
        sheet = s.get(Sheet, analyzed["plan"]["id"])
        res = persistence.apply_analysis(
            s,
            sheet,
            persistence.SheetAnalysis(
                meta=SheetMeta(),
                views=[{"id": "x"}, None],
                scale=None,
                pipes=[object()],
                fittings=[None],
                fixtures=[],
            ),
            keep_reviewed=False,
        )
        assert res.dropped == 2 and res.pipes == 0
        assert sheet.views == [] and sheet.scale["pts_per_ft"] is None


def test_pipe_detection_result_contract():
    """Guard against drifting from the shared contract used by the fakes."""
    assert {"pipes", "fittings", "style_stats", "warnings"} <= set(PipeDetectionResult.__dataclass_fields__)


def test_llm_reads_legend_sheets_within_document_budget(data_dir, monkeypatch):
    fp = standard_pipeline()
    fp.llm_available = True
    fp.raster_pages = set()
    fp.metas[1] = SheetMeta(sheet_number="P0.1", title="LEGEND & ABBREVIATIONS", discipline="plumbing",
                            sheet_type="legend", confidence=0.9, analyze=False)
    fp.install(monkeypatch)
    with TestClient(create_app()) as c:
        pid = _project(c)
        body = upload(c, pid, make_pdf(2)).json()
        assert wait_job(c, body["job"]["id"])["status"] == "done"
        assert fp.budget_scopes == [body["document"]["id"]]
        assert [p for p in fp.llm_calls if p.startswith("legend:")] == [
            f"legend:{storage.document_dir(pid, body['document']['id']) / 'pages' / 'page_001.png'}"
        ]
        legend = storage.legend_path(pid, body["document"]["id"]).read_text()
        assert "HOT WATER RETURN" in legend and "DOMESTIC COLD WATER" in legend
        legend_sheet = c.get(f"/api/projects/{pid}/sheets").json()[1]
        assert legend_sheet["status"] == "skipped" and legend_sheet["included"] is False
        assert any(w.startswith("Not analyzed automatically") for w in legend_sheet["warnings"])
    jobs.shutdown(wait=True)


def test_llm_only_reads_legend_and_schedule_sheets_the_vectors_could_not(data_dir, monkeypatch):
    """Spend control: page 0 (vector legend parsed) gets no AI call; the schedule sheet with
    no vector-readable schedule does, and its rows never override drawn schedule rows."""
    fp = standard_pipeline()
    fp.llm_available = True
    fp.raster_pages = set()
    fp.metas[0] = SheetMeta(sheet_number="P0.0", title="LEGEND", discipline="plumbing", sheet_type="legend",
                            confidence=0.9, analyze=False)
    fp.metas[1] = SheetMeta(sheet_number="P0.1", title="SCHEDULES", discipline="plumbing", sheet_type="schedule",
                            confidence=0.9, analyze=False)
    fp.install(monkeypatch)
    with TestClient(create_app()) as c:
        pid = _project(c)
        body = upload(c, pid, make_pdf(2)).json()
        assert wait_job(c, body["job"]["id"])["status"] == "done"
        assert not any(p.startswith("legend:") for p in fp.llm_calls)  # vector legend found on page 0
        legend = storage.legend_path(pid, body["document"]["id"]).read_text()
        assert "WC-1" in legend and "water_closet" in legend  # AI schedule rows merged
    jobs.shutdown(wait=True)


def test_document_deleted_during_analysis(data_dir, monkeypatch):
    fp = standard_pipeline()
    fp.raster_pages = set()
    fp.install(monkeypatch)
    real = fp.detect_pipes

    def delete_then_detect(page, *a, **kw):
        if page.index == 0:
            with db.session_scope() as s:
                for doc in s.scalars(select(Document)):
                    s.delete(doc)
        return real(page, *a, **kw)

    monkeypatch.setattr(sys.modules["app.pipeline.pipe_network"], "detect_pipes", delete_then_detect)
    with TestClient(create_app()) as c:
        pid = _project(c)
        body = upload(c, pid, make_pdf(2)).json()
        job = wait_job(c, body["job"]["id"])
        assert job["status"] == "done", job
        assert not storage.document_dir(pid, body["document"]["id"]).exists()
        assert c.get(f"/api/projects/{pid}/sheets").json() == []
        assert _count(Pipe) == 0
    jobs.shutdown(wait=True)


def test_reanalysis_dedupe_scales_to_many_kept_items(client, analyzed):
    import time as _time

    from app.pipeline.types import DetectedFitting, DetectedFixture
    from app.services import persistence

    sid = analyzed["plan"]["id"]
    n = 3000
    with db.session_scope() as s:
        sheet = s.get(Sheet, sid)
        s.add_all(Fitting(sheet_id=sid, x=float(i), y=float(i % 50), type="elbow_90", system="SAN", status="verified")
                  for i in range(n))
        s.add_all(Fixture(sheet_id=sid, bbox=[i * 3.0, 0.0, i * 3.0 + 2, 2.0], type="floor_drain", status="verified")
                  for i in range(n))
        s.flush()
        analysis = persistence.SheetAnalysis(
            meta=SheetMeta(),
            views=[],
            scale=None,
            fittings=[DetectedFitting(x=i + 0.5, y=float(i % 50), type="elbow_90", system="SAN") for i in range(n)],
            fixtures=[DetectedFixture(bbox=(i * 3.0, 0.0, i * 3.0 + 2, 2.0), type="floor_drain") for i in range(n)],
        )
        t0 = _time.perf_counter()
        res = persistence.apply_analysis(s, sheet, analysis, keep_reviewed=True)
        elapsed = _time.perf_counter() - t0
    assert res.duplicates == 2 * n and res.fittings == 0 and res.fixtures == 0
    assert elapsed < budget(5.0)
