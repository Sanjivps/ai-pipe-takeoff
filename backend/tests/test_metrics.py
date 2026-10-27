"""GET /api/metrics: Prometheus text format, protected like the deep health check's details
(app/metrics.py, app/api/meta.py)."""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from api_helpers import make_pdf, standard_pipeline, upload, wait_job
from app import jobs, metrics, observability
from app.auth import service as auth_service
from app.config import reset_settings
from app.main import create_app

REMOTE = {"X-Forwarded-For": "203.0.113.9"}  # through the proxy: not a local caller
_SAMPLE = re.compile(r'^[a-z_][a-z0-9_]*(\{[a-z_]+="[^"]*"(,[a-z_]+="[^"]*")*\})? (-?[0-9.e+-]+|\+Inf|NaN)$')


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("FRONTEND_DIST", str(tmp_path / "no-dist"))
    for key in ("HEALTH_TOKEN", "BACKUP_DIR", "SENTRY_DSN", "AUTH_REQUIRED", "ADMIN_EMAIL", "ADMIN_PASSWORD",
                "APP_PASSWORD"):
        monkeypatch.setenv(key, "")
    monkeypatch.setattr(observability.OpsSettings, "model_config",
                        {**observability.OpsSettings.model_config, "env_file": None})
    reset_settings()
    auth_service.reset_cache()
    yield
    reset_settings()
    auth_service.reset_cache()


@pytest.fixture()
def client(data_dir, monkeypatch):
    standard_pipeline().install(monkeypatch)
    with TestClient(create_app()) as c:
        yield c
    jobs.wait_all(10)
    jobs.shutdown(wait=True)


def _parse(text: str) -> dict[str, list[tuple[str, float]]]:
    """``{metric name: [(labels, value)]}``; every line is a comment or a well-formed sample."""
    out: dict[str, list[tuple[str, float]]] = {}
    types = set()
    for line in text.splitlines():
        if line.startswith("# TYPE "):
            name, kind = line.split()[2:4]
            assert kind in ("counter", "gauge", "histogram") and name not in types, line
            types.add(name)
            continue
        if line.startswith("# HELP "):
            continue
        assert _SAMPLE.match(line), line
        head, value = line.rsplit(" ", 1)
        name, _, labels = head.partition("{")
        out.setdefault(name, []).append((labels.rstrip("}"), float(value)))
    return out


def test_metrics_are_for_the_health_token_admins_and_local_callers(client, monkeypatch):
    assert client.get("/api/metrics").status_code == 200  # on the server itself
    r = client.get("/api/metrics", headers=REMOTE)
    assert r.status_code == 403 and "health token" in r.json()["detail"]
    monkeypatch.setenv("HEALTH_TOKEN", "s3cret-token")
    assert client.get("/api/metrics", headers={**REMOTE, "X-Health-Token": "wrong"}).status_code == 403
    assert client.get("/api/metrics", headers={**REMOTE, "Authorization": "Bearer wrong"}).status_code == 403
    r = client.get("/api/metrics", headers={**REMOTE, "X-Health-Token": "s3cret-token"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain; version=0.0.4")
    assert r.headers["cache-control"] == "no-store"
    # Prometheus' `authorization: {credentials: ...}` sends a bearer token
    assert client.get("/api/metrics", headers={**REMOTE, "Authorization": "Bearer s3cret-token"}).status_code == 200


def test_a_signed_in_admin_gets_the_metrics_and_an_estimator_does_not(client, monkeypatch):
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    reset_settings()
    auth_service.reset_cache()
    admin = {"email": "a@example.com", "name": "A", "password": "admin password"}
    assert client.post("/api/auth/setup", json=admin).status_code == 201
    assert client.get("/api/metrics", headers=REMOTE).status_code == 200  # the admin's session
    assert client.post("/api/users", json={"email": "e@example.com", "name": "E", "password": "estimator pw 1",
                                           "role": "estimator"}).status_code == 201
    est = TestClient(client.app)
    est.post("/api/auth/login", json={"email": "e@example.com", "password": "estimator pw 1"})
    assert est.get("/api/metrics", headers=REMOTE).status_code == 403
    anon = TestClient(client.app)
    assert anon.get("/api/metrics", headers=REMOTE).status_code == 403  # no session: 403, not 401


def test_metrics_page_counts_requests_jobs_and_health(client):
    metrics.REQUESTS.reset()
    r = client.post("/api/projects", json={"name": "Metrics"})
    pid = r.json()["id"]
    up = upload(client, pid, make_pdf(1))
    wait_job(client, up.json()["job"]["id"])
    client.get("/api/projects/does-not-exist")
    page = _parse(client.get("/api/metrics").text)

    assert page["estimator_build_info"][0][0].startswith('version="')
    requests = {labels: v for labels, v in page["estimator_http_requests_total"]}
    assert requests['method="POST",code="2xx"'] >= 2 and requests['method="GET",code="4xx"'] == 1
    buckets = [v for labels, v in page["estimator_http_request_duration_seconds_bucket"]]
    assert buckets == sorted(buckets) and page["estimator_http_request_duration_seconds_bucket"][-1][0] == 'le="+Inf"'
    assert buckets[-1] == page["estimator_http_request_duration_seconds_count"][0][1] >= 3
    assert dict(page["estimator_jobs"]) == {'state="queued"': 0, 'state="running"': 0}
    assert dict(page["estimator_jobs_finished_24h"])['status="done"'] == 1
    assert {labels for labels, _ in page["estimator_job_duration_24h_seconds"]} == {
        'quantile="0.5"', 'quantile="0.9"', 'quantile="1"'}
    assert page["estimator_projects"] == [("", 1.0)]
    checks = {labels for labels, _ in page["estimator_health_check_status"]}
    assert {'check="database"', 'check="disk"', 'check="jobs"'} <= checks
    assert page["estimator_disk_free_bytes"][0][1] > 0
    assert page["estimator_metrics_errors"] == [("", 0.0)]
    assert "Metrics" not in client.get("/api/metrics").text  # no project, user or file names


def test_a_failing_source_leaves_its_metrics_out(client, monkeypatch):
    def broken():
        raise RuntimeError("database gone")

    monkeypatch.setattr(metrics, "_database_numbers", broken)
    page = _parse(client.get("/api/metrics").text)
    assert "estimator_projects" not in page and page["estimator_metrics_errors"] == [("", 1.0)]
    assert "estimator_http_requests_total" in page
