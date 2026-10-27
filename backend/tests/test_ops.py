"""Operations: deep health check, JSON request/job logs, optional Sentry."""
from __future__ import annotations

import json
import logging
import os
import sys
import time
import types
from collections import namedtuple
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api_helpers import make_pdf, standard_pipeline, upload, wait_job
from app import jobs, observability
from app.main import create_app
from app.services import health


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("FRONTEND_DIST", str(tmp_path / "no-dist"))
    for key in ("LOG_FORMAT", "LOG_REQUESTS", "SENTRY_DSN", "HEALTH_TOKEN", "BACKUP_DIR", "BACKUP_MAX_AGE_HOURS"):
        monkeypatch.delenv(key, raising=False)
    # A developer's backend/.env must not leak into these tests.
    monkeypatch.setattr(observability.OpsSettings, "model_config",
                        {**observability.OpsSettings.model_config, "env_file": None})
    yield
    observability._configured = None
    root = logging.getLogger()
    root.handlers = [h for h in root.handlers if not getattr(h, "_estimator", False)]
    logging.getLogger("uvicorn.access").disabled = False


@pytest.fixture()
def client(data_dir):
    with TestClient(create_app()) as c:
        yield c
    jobs.wait_all(10)
    jobs.shutdown(wait=True)


# --------------------------------------------------------------------------- health

Usage = namedtuple("Usage", "total used free")


def test_shallow_health_is_unchanged(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok" and set(body) == {"status", "llm_available", "version"}


def test_deep_health_reports_every_check(client, monkeypatch):
    total = 1000 * 1024**3
    monkeypatch.setattr(health.shutil, "disk_usage", lambda p: Usage(total, total // 2, total // 2))
    r = client.get("/api/health", params={"deep": 1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body["checks"]) == {"database", "disk", "ocr", "jobs", "backups", "ai", "auth"}
    assert body["checks"]["database"]["status"] == "ok"
    assert body["checks"]["database"]["data"]["backend"] == "sqlite"
    assert body["checks"]["disk"]["data"]["free_gb"] > 0
    assert body["checks"]["ocr"]["status"] == "ok" and len(body["checks"]["ocr"]["data"]["models"]) >= 3
    assert body["checks"]["jobs"]["data"]["queued"] == 0
    assert body["checks"]["backups"]["data"] == {"monitored": False}
    assert body["uptime_s"] >= 0 and body["version"]


def test_anonymous_remote_callers_get_statuses_only(client, monkeypatch):
    remote = {"X-Forwarded-For": "203.0.113.9"}
    body = client.get("/api/health", params={"deep": 1}, headers=remote).json()
    assert body["alerts"] == [] and all(set(c) == {"status", "detail", "data"} for c in body["checks"].values())
    assert all(c["detail"] is None and c["data"] == {} for c in body["checks"].values())
    monkeypatch.setenv("HEALTH_TOKEN", "s3cret-token")
    wrong = client.get("/api/health", params={"deep": 1}, headers={**remote, "X-Health-Token": "nope"}).json()
    assert wrong["checks"]["database"]["detail"] is None
    right = client.get("/api/health", params={"deep": 1}, headers={**remote, "X-Health-Token": "s3cret-token"}).json()
    assert right["checks"]["database"]["detail"].startswith("sqlite answered")


def test_deep_health_warns_while_a_hosted_install_has_no_account(client, monkeypatch):
    from app.auth import service as auth_service
    from app.config import reset_settings

    monkeypatch.setenv("AUTH_REQUIRED", "true")
    reset_settings()
    auth_service.reset_cache()
    try:
        c = client.get("/api/health", params={"deep": 1}).json()["checks"]["auth"]
        assert c["status"] == "warn" and "open to anyone" in c["detail"] and c["data"]["mode"] == "setup"
        assert client.post("/api/auth/setup", json={"email": "a@example.com", "name": "A",
                                                     "password": "admin password"}).status_code == 201
        auth_service.reset_cache()
        c = client.get("/api/health", params={"deep": 1}).json()["checks"]["auth"]
        assert c["status"] == "ok" and c["data"]["mode"] == "accounts"
    finally:
        monkeypatch.delenv("AUTH_REQUIRED")
        reset_settings()
        auth_service.reset_cache()


def test_health_answers_head_requests(client, monkeypatch):
    assert client.head("/api/health").status_code == 200
    assert client.head("/api/health", params={"deep": 1}).status_code == 200
    monkeypatch.setattr(health.shutil, "disk_usage", lambda p: Usage(100 * 1024**3, 100 * 1024**3, 0))
    assert client.head("/api/health", params={"deep": 1}).status_code == 503


def test_signed_in_admin_gets_deep_health_details_behind_a_proxy(client, monkeypatch):
    """The auth middleware lets /api/health through without a session, but still resolves one."""
    from app.auth import service as auth_service

    monkeypatch.setenv("AUTH_REQUIRED", "true")
    from app.config import reset_settings

    reset_settings()
    auth_service.reset_cache()
    try:
        remote = {"X-Forwarded-For": "203.0.113.9"}
        r = client.post("/api/auth/setup", json={"email": "a@example.com", "name": "A", "password": "admin password"})
        assert r.status_code == 201
        body = client.get("/api/health", params={"deep": 1}, headers=remote).json()
        assert body["checks"]["database"]["detail"].startswith("sqlite answered")
        anon = TestClient(client.app).get("/api/health", params={"deep": 1}, headers=remote).json()
        assert anon["checks"]["database"]["detail"] is None
    finally:
        monkeypatch.delenv("AUTH_REQUIRED")
        reset_settings()
        auth_service.reset_cache()


def test_health_needs_no_session_even_with_accounts(client, monkeypatch):
    from app.auth import service as auth_service  # noqa: F401  (accounts exist -> sign-in required)

    monkeypatch.setenv("AUTH_REQUIRED", "true")
    with TestClient(create_app()) as c:
        assert c.get("/api/projects").status_code in (401, 403)
        assert c.get("/api/health", params={"deep": 1}).status_code == 200


@pytest.mark.parametrize("free_gb,total_gb,expected", [
    (500, 1000, "ok"), (14, 926, "warn"), (4, 50, "warn"), (4, 1000, "fail"), (0.5, 1000, "fail"), (30, 1000, "ok"),
])
def test_disk_thresholds(client, monkeypatch, free_gb, total_gb, expected):
    total = total_gb * 1024**3
    monkeypatch.setattr(health.shutil, "disk_usage", lambda p: Usage(total, total - free_gb * 1024**3, free_gb * 1024**3))
    r = client.get("/api/health", params={"deep": 1})
    assert r.json()["checks"]["disk"]["status"] == expected
    assert r.status_code == (503 if expected == "fail" else 200)
    if expected != "ok":
        assert any(a.startswith("disk: Data disk") for a in r.json()["alerts"])


def _archive(folder: Path, name: str, age_h: float) -> Path:
    p = folder / name
    p.write_bytes(b"x" * 1024)
    t = time.time() - age_h * 3600
    os.utime(p, (t, t))
    return p


def test_backup_age_and_offsite_status(client, monkeypatch, tmp_path):
    folder = tmp_path / "backups"
    folder.mkdir()
    monkeypatch.setenv("BACKUP_DIR", str(folder))
    check = lambda: client.get("/api/health", params={"deep": 1}).json()["checks"]["backups"]  # noqa: E731
    first = check()
    assert first["status"] == "warn" and first["detail"] == "No backup has been made yet"

    _archive(folder, "estimator-backup-20261020-020000.tar.gz", 30)
    assert check()["status"] == "warn" and "30 h old" in check()["detail"]
    _archive(folder, "estimator-backup-20261017-020000.tar.gz", 100)
    _archive(folder, "estimator-backup-20261021-020000.tar.gz", 2)
    ok = check()
    assert ok["status"] == "ok" and ok["data"]["count"] == 3
    assert ok["data"]["newest"] == "estimator-backup-20261021-020000.tar.gz"

    (folder / "last-run.json").write_text(json.dumps({"finished_at": "2026-10-21T02:00:05Z", "ok": True,
                                                     "offsite": "failed", "archive": "x"}))
    assert check()["status"] == "warn" and "off-site copy" in check()["detail"]
    (folder / "last-run.json").write_text(json.dumps({"ok": True, "offsite": "ok"}))
    assert check()["status"] == "ok" and "copied off-site" in check()["detail"]
    (folder / "last-run.json").write_text(json.dumps({"ok": True, "offsite": "empty"}))
    assert check()["status"] == "ok" and "not copied off-site: nothing in the install yet" in check()["detail"]

    assert ok["data"]["encrypted"] is False and "not encrypted" in ok["detail"]
    _archive(folder, "estimator-backup-20261021-030000.tar.gz.age", 1)  # BACKUP_AGE_RECIPIENTS set
    sealed = check()
    assert sealed["data"]["count"] == 4 and sealed["data"]["newest"].endswith(".tar.gz.age")
    assert sealed["data"]["encrypted"] is True and ", encrypted (" in sealed["detail"]

    monkeypatch.setenv("BACKUP_MAX_AGE_HOURS", "0.1")  # newest is 1 h old: > 3 x max age
    r = client.get("/api/health", params={"deep": 1})
    assert r.status_code == 503 and r.json()["checks"]["backups"]["status"] == "fail"


def test_missing_backup_folder_fails(client, monkeypatch, tmp_path):
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "nowhere"))
    r = client.get("/api/health", params={"deep": 1})
    assert r.status_code == 503 and r.json()["checks"]["backups"]["status"] == "fail"


def test_stuck_and_waiting_jobs_warn(client, monkeypatch):
    from datetime import timedelta

    from app import db
    from app.models import Job, Project, utcnow

    with db.session_scope() as s:
        p = Project(name="P", settings={})
        s.add(p)
        s.flush()
        s.add(Job(project_id=p.id, kind="analyze_document", status="queued", created_at=utcnow() - timedelta(minutes=40)))
        s.add(Job(project_id=p.id, kind="analyze_document", status="running",
                  created_at=utcnow() - timedelta(hours=5), started_at=utcnow() - timedelta(hours=4)))
    c = client.get("/api/health", params={"deep": 1}).json()["checks"]["jobs"]
    assert c["status"] == "warn"
    assert "waited 40" in c["detail"] and "running for 240" in c["detail"]
    assert c["data"]["queued"] == 1 and c["data"]["running"] == 1


def test_a_crashing_check_fails_without_breaking_the_report(client, monkeypatch):
    def boom(_):
        raise OSError("disk unplugged")

    monkeypatch.setitem(health.CHECKS, "disk", boom)
    r = client.get("/api/health", params={"deep": 1})
    assert r.status_code == 503
    assert r.json()["checks"]["disk"] == {"status": "fail", "detail": "disk check failed: OSError: disk unplugged",
                                          "data": {}}
    assert r.json()["checks"]["database"]["status"] == "ok"


def test_ocr_models_missing_fails(client, monkeypatch, tmp_path):
    fake = types.ModuleType("rapidocr")
    fake.__file__ = str(tmp_path / "rapidocr" / "__init__.py")
    monkeypatch.setitem(sys.modules, "rapidocr", fake)
    c = client.get("/api/health", params={"deep": 1}).json()["checks"]["ocr"]
    assert c["status"] == "fail" and "0 of 3" in c["detail"]


# ------------------------------------------------------------------------------ logs

def _json_lines(text: str) -> list[dict]:
    out = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def test_json_request_and_job_logs(data_dir, monkeypatch, capfd):
    monkeypatch.setenv("LOG_FORMAT", "json")
    standard_pipeline().install(monkeypatch)
    with TestClient(create_app()) as c:
        r = c.post("/api/projects", json={"name": "Logs"}, headers={"X-Request-ID": "trace-abc-123"})
        assert r.headers["X-Request-ID"] == "trace-abc-123"
        generated = c.get("/api/projects").headers["X-Request-ID"]
        assert len(generated) == 16
        job = upload(c, r.json()["id"], make_pdf(1)).json()["job"]
        assert wait_job(c, job["id"])["status"] == "done"
        c.get("/api/health")
    jobs.wait_all(10)
    jobs.shutdown(wait=True)
    lines = _json_lines(capfd.readouterr().err)
    requests_ = [rec for rec in lines if rec.get("logger") == "app.request"]
    create = next(rec for rec in requests_ if rec["method"] == "POST" and rec["path"] == "/api/projects")
    assert create["status"] == 201 and create["request_id"] == "trace-abc-123"
    assert create["level"] == "info" and isinstance(create["duration_ms"], float) and create["ts"].endswith("+00:00")
    assert not any(rec["path"] == "/api/health" for rec in requests_)  # health pings at DEBUG
    events = {rec.get("event"): rec for rec in lines if rec.get("job_id") == job["id"]}
    assert {"job_started", "job_done"} <= set(events)
    assert events["job_done"]["job_kind"] == "analyze_document" and events["job_done"]["duration_s"] >= 0


def test_text_mode_adds_nothing(client, capfd):
    r = client.get("/api/projects")
    assert "X-Request-ID" not in r.headers
    assert not [rec for rec in _json_lines(capfd.readouterr().err) if rec.get("logger") == "app.request"]


def test_json_formatter_includes_extras_and_exceptions():
    fmt = observability.JsonFormatter()
    try:
        raise ValueError("bad")
    except ValueError:
        rec = logging.getLogger("x").makeRecord("x", logging.ERROR, __file__, 1, "failed %s", ("it",),
                                                sys.exc_info(), extra={"job_id": "j1", "obj": object()})
    out = json.loads(fmt.format(rec))
    assert out["msg"] == "failed it" and out["level"] == "error" and out["job_id"] == "j1"
    assert "ValueError: bad" in out["exc"] and out["obj"].startswith("<object")


def test_sentry_is_optional(monkeypatch):
    calls = []
    fake = types.SimpleNamespace(init=lambda **kw: calls.append(kw))
    monkeypatch.setitem(sys.modules, "sentry_sdk", fake)
    monkeypatch.setattr(observability, "_sentry_dsn", None)
    assert observability.init_sentry(observability.OpsSettings(SENTRY_DSN="")) is False
    assert observability.init_sentry(observability.OpsSettings(SENTRY_DSN="https://k@example.invalid/1")) is True
    assert calls[0]["send_default_pii"] is False and calls[0]["release"].startswith("estimator@")
    monkeypatch.setattr(observability, "_sentry_dsn", None)
    monkeypatch.setitem(sys.modules, "sentry_sdk", None)  # not installed -> warning, app still starts
    assert observability.init_sentry(observability.OpsSettings(SENTRY_DSN="https://k@example.invalid/1")) is False
