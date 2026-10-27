"""Uploaded files are read in child processes (app.sandbox): a file that crashes the PDF
reader, hangs it or makes it allocate without bound fails its sheet or its job with a
message, and the API keeps answering. The misbehaviour is injected into the children
with ``sandbox.CHILD_HOOKS`` (tests/sandbox_faults.py), the way a crafted PDF would
trigger it inside PDFium."""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import sandbox_faults as F
from api_helpers import upload, wait_job
from app import jobs, sandbox
from app.config import reset_settings
from app.main import create_app
from app.pipeline import ocr_text
from app.pipeline import pdf_extract as pe
from pdf_extract_helpers import draw_scene, save

try:
    import pdf_testkit as kit
except ImportError:  # pragma: no cover
    from tests import pdf_testkit as kit  # type: ignore[no-redef]

GENERATED = Path(__file__).resolve().parent / "fixtures" / "generated"


def _set_pdf(path: Path, pages: int = 3) -> bytes:
    doc = kit.Document()
    for i in range(pages):
        page = doc.new_page(width=792, height=612)
        draw_scene(page)
        page.insert_text((72, 72), f"SHEET P{i + 1}.0", fontsize=12)
    return save(doc, path).read_bytes()


def _fault(module: str, function: str, kind: str, position: int = -1, match=None) -> list:
    return [(F.install_fault, (module, function, kind, position, match))]


@pytest.fixture()
def client(data_dir, monkeypatch):
    monkeypatch.setenv("LLM_DISABLED", "1")
    monkeypatch.setenv("SCAN_DETECTION", "false")
    reset_settings()
    with TestClient(create_app()) as c:
        yield c
    jobs.wait_all(60)
    jobs.shutdown(wait=True)
    reset_settings()


def _project(client) -> str:
    return client.post("/api/projects", json={"name": "Isolation"}).json()["id"]


def _alive(client) -> None:
    assert client.get("/api/health").status_code == 200


def _sheets(client, pid: str) -> list[dict]:
    return sorted(client.get(f"/api/projects/{pid}/sheets").json(), key=lambda s: s["page_index"])


# ---------------------------------------------------------------------------- upload


def test_a_pdf_that_crashes_the_upload_check_is_refused_and_the_server_carries_on(client, monkeypatch, tmp_path):
    pid = _project(client)
    data = _set_pdf(tmp_path / "set.pdf")
    monkeypatch.setattr(sandbox, "CHILD_HOOKS", _fault("app.pipeline.upload_check", "inspect_pdf", "segfault"))
    r = upload(client, pid, data)
    assert r.status_code == 422, r.text
    assert r.json()["detail"].startswith("Couldn’t read this PDF (the reader crashed).")
    _alive(client)
    assert client.get(f"/api/projects/{pid}/documents").json() == []
    monkeypatch.setattr(sandbox, "CHILD_HOOKS", [])
    r = upload(client, pid, data)  # the same file, once the reader behaves
    assert r.status_code == 201, r.text
    assert wait_job(client, r.json()["job"]["id"], timeout=180)["status"] == "done"


def test_a_pdf_that_hangs_the_upload_check_is_refused_at_its_time_limit(client, monkeypatch, tmp_path):
    monkeypatch.setenv("UPLOAD_CHECK_TIMEOUT_S", "2")
    reset_settings()
    pid = _project(client)
    monkeypatch.setattr(sandbox, "CHILD_HOOKS", _fault("app.pipeline.upload_check", "inspect_pdf", "hang"))
    t0 = time.monotonic()
    r = upload(client, pid, _set_pdf(tmp_path / "set.pdf"))
    assert time.monotonic() - t0 < 30
    assert r.status_code == 422 and "took longer than 2 seconds" in r.json()["detail"], r.text
    _alive(client)


def test_a_pdf_that_floods_memory_at_upload_is_refused(client, monkeypatch, tmp_path):
    monkeypatch.setenv("UPLOAD_CHECK_MEMORY_MB", "400")
    reset_settings()
    pid = _project(client)
    monkeypatch.setattr(sandbox, "CHILD_HOOKS", _fault("app.pipeline.upload_check", "inspect_pdf", "hog"))
    r = upload(client, pid, _set_pdf(tmp_path / "set.pdf"))
    assert r.status_code == 422 and "more than 400 MB of memory" in r.json()["detail"], r.text
    _alive(client)


# -------------------------------------------------------------------------- analysis


def test_a_sheet_that_crashes_the_reader_is_blank_and_the_others_are_analyzed(client, monkeypatch, tmp_path):
    pid = _project(client)
    data = _set_pdf(tmp_path / "set.pdf")
    # page 1 crashes PDFium (``_reader_page(pdf_path, out_dir, index, ...)``)
    monkeypatch.setattr(sandbox, "CHILD_HOOKS", _fault("app.pipeline.pdf_extract", "_reader_page", "segfault", 2, 1))
    r = upload(client, pid, data)
    assert r.status_code == 201, r.text
    job = wait_job(client, r.json()["job"]["id"], timeout=180)
    assert job["status"] == "done", job
    _alive(client)
    sheets = _sheets(client, pid)
    assert len(sheets) == 3
    crashed = sheets[1]
    assert any("couldn’t be read (the reader crashed)" in w for w in crashed["warnings"]), crashed["warnings"]
    assert all(not any("reader" in w for w in s["warnings"]) for s in (sheets[0], sheets[2]))
    image = client.get(f"/api/sheets/{crashed['id']}/image")
    assert image.status_code == 200  # a blank placeholder the manual tools can use
    assert crashed["status"] == "error"  # shown as failed, with why, not as a sheet to skip
    assert client.get(f"/api/projects/{pid}").json()["stats"]["sheets_failed"] == 1

    # Re-analyze reads it again (on a reader), draws its image and analyzes it (the sheets of
    # this test set are text and a scene without pipework).
    monkeypatch.setattr(sandbox, "CHILD_HOOKS", [])
    job = wait_job(client, client.post(f"/api/sheets/{crashed['id']}/reanalyze", json={}).json()["id"], timeout=180)
    assert job["status"] == "done", job
    again = client.get(f"/api/sheets/{crashed['id']}").json()
    # read this time: its text (the sheet number) like the other sheets of this test set
    assert again["sheet"]["status"] == "ready" and again["sheet"]["sheet_number"] == "P2.0", again["sheet"]
    assert not any("reader" in w for w in again["sheet"]["warnings"])
    redrawn = client.get(f"/api/sheets/{crashed['id']}/image")
    assert redrawn.status_code == 200 and redrawn.content != image.content


def test_a_file_whose_every_sheet_hangs_the_reader_fails_with_a_message(client, monkeypatch, tmp_path):
    monkeypatch.setenv("PAGE_TIMEOUT_S", "2")
    reset_settings()
    pid = _project(client)
    monkeypatch.setattr(sandbox, "CHILD_HOOKS", _fault("app.pipeline.pdf_extract", "_reader_page", "hang"))
    r = upload(client, pid, _set_pdf(tmp_path / "set.pdf", pages=2))
    job = wait_job(client, r.json()["job"]["id"], timeout=120)
    assert job["status"] == "error"
    assert job["error"].startswith("No sheet of this drawing set could be read (it took longer than 2 seconds)."), job
    doc = client.get(f"/api/projects/{pid}/documents").json()[0]
    assert doc["status"] == "error" and doc["error"] == job["error"]
    _alive(client)


def test_too_many_failed_sheets_give_the_file_up(client, monkeypatch, tmp_path):
    monkeypatch.setenv("MAX_FAILED_PAGES", "2")
    reset_settings()
    pid = _project(client)
    monkeypatch.setattr(sandbox, "CHILD_HOOKS", _fault("app.pipeline.pdf_extract", "_reader_page", "segfault"))
    r = upload(client, pid, _set_pdf(tmp_path / "set.pdf", pages=4))
    job = wait_job(client, r.json()["job"]["id"], timeout=120)
    assert job["status"] == "error" and job["error"].startswith("2 sheets of this drawing set couldn’t be read"), job
    _alive(client)


def test_a_sheet_that_floods_the_readers_memory_fails_alone(client, monkeypatch, tmp_path):
    monkeypatch.setenv("READER_MEMORY_MB", "500")
    reset_settings()
    pid = _project(client)
    monkeypatch.setattr(sandbox, "CHILD_HOOKS", _fault("app.pipeline.pdf_extract", "_reader_page", "hog", 2, 0))
    r = upload(client, pid, _set_pdf(tmp_path / "set.pdf", pages=2))
    job = wait_job(client, r.json()["job"]["id"], timeout=180)
    assert job["status"] == "done", job
    first, second = _sheets(client, pid)
    assert any("more than 500 MB of memory" in w for w in first["warnings"]), first["warnings"]
    assert not any("memory" in w for w in second["warnings"])
    _alive(client)


def test_a_crash_while_reading_drawn_text_keeps_the_sheet(client, monkeypatch):
    """The OCR worker dies on an outlined-text sheet: the sheet keeps its linework with a
    warning, nothing is read again inside the server process."""
    src = GENERATED / "plan_outlined.pdf"
    if not src.exists():
        pytest.skip("generated fixtures missing")
    monkeypatch.setattr(sandbox, "CHILD_HOOKS", _fault("app.pipeline.ocr_text", "complete_page", "segfault"))
    calls: list = []
    real = ocr_text.complete_page
    monkeypatch.setattr(ocr_text, "complete_page", lambda *a, **k: calls.append(a) or real(*a, **k))
    pid = _project(client)
    r = upload(client, pid, src.read_bytes())
    job = wait_job(client, r.json()["job"]["id"], timeout=180)
    assert job["status"] == "done", job
    (sheet,) = _sheets(client, pid)
    assert any(w.startswith("The text drawn on this sheet couldn’t be read (the reader crashed)") for w in sheet["warnings"])
    assert calls == []  # never retried in the server process
    _alive(client)


@pytest.mark.slow
def test_a_scan_that_cannot_be_traced_fails_visibly_and_can_be_re_analyzed(data_dir, monkeypatch):
    """The trace worker dies on every scanned page: the sheets read "Analysis failed" with why
    (not "Other sheets" left for a manual takeoff), the job says so, and Re-analyze traces one
    again once the reader works."""
    src = GENERATED / "set_raster.pdf"
    if not src.exists():
        pytest.skip("generated fixtures missing")
    monkeypatch.setenv("LLM_DISABLED", "1")
    monkeypatch.setenv("SCAN_DETECTION", "true")
    reset_settings()
    with TestClient(create_app()) as client:
        try:
            monkeypatch.setattr(sandbox, "CHILD_HOOKS", _fault("app.pipeline.ocr_text", "complete_page", "segfault"))
            pid = _project(client)
            r = upload(client, pid, src.read_bytes())
            job = wait_job(client, r.json()["job"]["id"], timeout=300)
            assert job["status"] == "done", job
            sheets = _sheets(client, pid)
            failed = [s for s in sheets if s["status"] == "error"]
            assert failed and len(failed) == len(sheets), [s["status"] for s in sheets]
            assert all(any(w.startswith("This scanned sheet couldn’t be traced (the reader crashed)")
                           for w in s["warnings"]) for s in failed)
            assert f"{len(failed)} sheets couldn’t be read (the reader crashed): re-analyze them" in job["message"], job
            stats = client.get(f"/api/projects/{pid}").json()["stats"]
            assert stats["sheets_failed"] == len(failed)

            monkeypatch.setattr(sandbox, "CHILD_HOOKS", [])
            plan = next(s for s in failed if s["page_index"] == 3)  # P1.0B, a plan with 21 pipes
            again = client.post(f"/api/sheets/{plan['id']}/reanalyze", json={"keep_reviewed": True})
            assert again.status_code == 202, again.text
            done = wait_job(client, again.json()["id"], timeout=300)
            assert done["status"] == "done", done
            sheet = client.get(f"/api/sheets/{plan['id']}").json()
            assert sheet["sheet"]["status"] == "ready", sheet["sheet"]
            assert sheet["sheet"]["has_vector"] and len(sheet["pipes"]) >= 10, "traced this time"
            assert sheet["sheet"]["sheet_number"] == "P1.0B"  # the title block is read now too
            assert not any("couldn’t be traced" in w for w in sheet["sheet"]["warnings"])
            assert client.get(f"/api/projects/{pid}").json()["stats"]["sheets_failed"] == len(failed) - 1
        finally:
            jobs.wait_all(60)
            jobs.shutdown(wait=True)
            reset_settings()


# --------------------------------------------------------------------- stop / time


def test_an_estimator_can_stop_a_running_analysis(client, monkeypatch, tmp_path):
    pid = _project(client)
    data = _set_pdf(tmp_path / "set.pdf", pages=2)
    pids = tmp_path / "children.txt"
    monkeypatch.setattr(sandbox, "CHILD_HOOKS", [(F.mark_child, (str(pids),)),
                                                 *_fault("app.pipeline.pdf_extract", "_reader_page", "hang")])
    r = upload(client, pid, data)
    job_id = r.json()["job"]["id"]
    deadline = time.monotonic() + 60
    while not (pids.exists() and pids.read_text().strip()) and time.monotonic() < deadline:
        time.sleep(0.1)
    time.sleep(0.5)
    t0 = time.monotonic()
    stopped = client.post(f"/api/jobs/{job_id}/cancel")
    assert stopped.status_code == 200, stopped.text
    assert time.monotonic() - t0 < 10
    job = wait_job(client, job_id, timeout=30)
    assert job["status"] == "error" and job["message"] == "Stopped"
    assert job["error"] == "The analysis was stopped."
    # shown as stopped, not as a failure: the job, the drawing set and the project's counts
    assert job["stopped"] is True
    doc = client.get(f"/api/projects/{pid}/documents").json()[0]
    assert doc["status"] == "error" and doc["stopped"] is True
    stats = client.get(f"/api/projects/{pid}").json()["stats"]
    assert (stats["documents_stopped"], stats["documents_failed"], stats["sheets_failed"]) == (1, 0, 0)
    for child in pids.read_text().split():
        assert _gone(int(child)), "the reader process is killed"
    assert client.post(f"/api/jobs/{job_id}/cancel").status_code == 409  # already over
    _alive(client)
    # the document can be analyzed again
    monkeypatch.setattr(sandbox, "CHILD_HOOKS", [])
    doc = client.get(f"/api/projects/{pid}/documents").json()[0]
    assert doc["status"] == "error"
    again = client.post(f"/api/documents/{doc['id']}/reanalyze")
    assert again.status_code == 202, again.text
    assert wait_job(client, again.json()["id"], timeout=180)["status"] == "done"


def test_a_queued_job_can_be_stopped_before_it_starts(client, monkeypatch, tmp_path):
    monkeypatch.setenv("WORKERS", "1")
    reset_settings()
    jobs.shutdown(wait=True)  # a fresh runner with one worker
    pid = _project(client)
    monkeypatch.setattr(sandbox, "CHILD_HOOKS", _fault("app.pipeline.pdf_extract", "_reader_page", "hang"))
    first = upload(client, pid, _set_pdf(tmp_path / "a.pdf", pages=1)).json()["job"]["id"]
    second = upload(client, pid, _set_pdf(tmp_path / "b.pdf", pages=2)).json()["job"]["id"]
    r = client.post(f"/api/jobs/{second}/cancel")
    assert r.status_code == 200 and r.json()["status"] == "error" and r.json()["message"] == "Stopped"
    assert client.post(f"/api/jobs/{first}/cancel").status_code == 200
    assert wait_job(client, first, timeout=30)["status"] == "error"


def test_a_job_past_its_time_limit_is_stopped(client, monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "_job_limit_s", lambda: 2.0)
    pid = _project(client)
    monkeypatch.setattr(sandbox, "CHILD_HOOKS", _fault("app.pipeline.pdf_extract", "_reader_page", "hang"))
    r = upload(client, pid, _set_pdf(tmp_path / "set.pdf", pages=1))
    job = wait_job(client, r.json()["job"]["id"], timeout=60)
    assert job["status"] == "error" and "took longer than the 2 seconds limit" in job["error"], job
    assert job["stopped"] is False and job["message"] == "Timed out"  # a failure, not a Stop
    assert client.get(f"/api/projects/{pid}/documents").json()[0]["stopped"] is False
    _alive(client)


def _gone(pid: int, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.1)
    return False


def test_the_api_process_never_opens_the_pdf(client, monkeypatch, tmp_path):
    """Upload and analysis read the file only in child processes."""
    from app.pipeline import pdf_engine

    opened: list = []
    real = pdf_engine.PdfFile.__init__

    def spy(self, *a, **k):
        opened.append(a)
        real(self, *a, **k)

    monkeypatch.setattr(pdf_engine.PdfFile, "__init__", spy)
    pid = _project(client)
    r = upload(client, pid, _set_pdf(tmp_path / "set.pdf", pages=2))
    assert r.status_code == 201
    assert wait_job(client, r.json()["job"]["id"], timeout=180)["status"] == "done"
    assert opened == []
    assert pe.WARN_READER_FAILED  # (the message the reader's failures use)


# --------------------------------------------------------------------------- export


def test_the_marked_up_pdf_export_opens_the_drawings_in_a_child_process(client, monkeypatch, tmp_path):
    """The export opens the uploaded drawings (pikepdf, PDFium) in a short-lived child: the
    API process never does, and a drawing that crashes the export fails only the export."""
    import pikepdf

    from app.pipeline import pdf_engine

    pid = _project(client)
    r = upload(client, pid, (GENERATED / "set_basic.pdf").read_bytes())
    assert wait_job(client, r.json()["job"]["id"], timeout=300)["status"] == "done"
    assert client.get(f"/api/projects/{pid}/takeoff").json()["lines"], "the set has takeoff items"

    opened: list = []
    real_engine, real_pike = pdf_engine.PdfFile.__init__, pikepdf.open

    def spy_engine(self, *a, **k):
        opened.append(a)
        real_engine(self, *a, **k)

    def spy_pike(*a, **k):
        opened.append(a)
        return real_pike(*a, **k)

    monkeypatch.setattr(pdf_engine.PdfFile, "__init__", spy_engine)
    monkeypatch.setattr(pikepdf, "open", spy_pike)
    pdf = client.get(f"/api/projects/{pid}/export.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF-")
    assert opened == []
    monkeypatch.setattr(pikepdf, "open", real_pike)
    assert len(kit.Document(pdf.content)) >= 2  # summary + marked drawing pages

    monkeypatch.setattr(sandbox, "CHILD_HOOKS", _fault("app.takeoff.export", "to_marked_pdf", "segfault"))
    r = client.get(f"/api/projects/{pid}/export.pdf")
    assert r.status_code == 422, r.text
    assert r.json()["detail"].startswith("The marked-up PDF couldn’t be made (the reader crashed).")
    _alive(client)
    assert client.get(f"/api/projects/{pid}/export.csv").status_code == 200


def test_a_late_stop_does_not_fail_an_analysis_that_has_finished(client, monkeypatch, tmp_path):
    """Stop pressed as the job ends: the job is no longer this runner's ("unknown"), and the
    finished analysis is left as it is."""
    pid = _project(client)
    r = upload(client, pid, _set_pdf(tmp_path / "set.pdf", pages=1))
    job_id = r.json()["job"]["id"]
    real_cancel = jobs.cancel

    def finishes_first(jid, message=jobs.CANCELLED_MESSAGE):
        wait_job(client, jid, timeout=180)  # the job ends between the status check and the stop
        return real_cancel(jid, message)

    monkeypatch.setattr(jobs, "cancel", finishes_first)
    stopped = client.post(f"/api/jobs/{job_id}/cancel")
    assert stopped.status_code == 200 and stopped.json()["status"] == "done", stopped.text
    doc = client.get(f"/api/projects/{pid}/documents").json()[0]
    assert doc["status"] == "ready" and not doc.get("error")
