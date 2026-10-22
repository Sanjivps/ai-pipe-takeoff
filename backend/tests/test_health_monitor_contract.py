"""The uptime-monitor setup documented in docs/OPERATIONS.md › External uptime monitor stays valid.

The guide tells operators to alert on HTTP != 200 (fail) and, optionally, on warn with an
*inverted* keyword ``"status":"warn"`` or a JSON query ``status == ok``. A plain keyword
``"status":"ok"`` must not be suggested: every check carries its own status, so it matches
whenever any single check is ok and a warn report would never alert.
"""
from __future__ import annotations

import itertools
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import jobs, observability
from app.main import create_app
from app.schemas_ops import HealthCheck
from app.services import health

OPERATIONS_MD = Path(__file__).resolve().parents[2] / "docs" / "OPERATIONS.md"
STATUSES = ("ok", "warn", "fail")


@pytest.fixture()
def client(data_dir, monkeypatch, tmp_path):
    monkeypatch.setenv("FRONTEND_DIST", str(tmp_path / "no-dist"))
    for key in ("HEALTH_TOKEN", "BACKUP_DIR", "BACKUP_MAX_AGE_HOURS", "SENTRY_DSN"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(observability.OpsSettings, "model_config",
                        {**observability.OpsSettings.model_config, "env_file": None})
    with TestClient(create_app()) as c:
        yield c
    jobs.wait_all(10)
    jobs.shutdown(wait=True)


def _fake_checks(monkeypatch, statuses):
    checks = {
        f"check{i}": (lambda st: lambda _s: HealthCheck(status=st, detail=f"{st} sentence", data={"n": 1}))(st)
        for i, st in enumerate(statuses)
    }
    monkeypatch.setattr(health, "CHECKS", checks)


@pytest.mark.parametrize("headers", [{}, {"X-Forwarded-For": "203.0.113.9"}], ids=["details", "anonymous"])
@pytest.mark.parametrize("statuses", list(itertools.product(STATUSES, repeat=3)))
def test_documented_monitor_rules_match_the_overall_status(client, monkeypatch, statuses, headers):
    _fake_checks(monkeypatch, statuses)
    overall = max(statuses, key=STATUSES.index)
    r = client.get("/api/health", params={"deep": 1}, headers=headers)
    text = r.text

    # Rule 1: only fail answers 503.
    assert r.status_code == (503 if overall == "fail" else 200)
    # Rule 2 (inverted keyword): among 200 answers, the body holds "status":"warn" exactly when warn.
    if r.status_code == 200:
        assert ('"status":"warn"' in text) == (overall == "warn")
    # Rule 3 (JSON query): the top-level `status` is the overall status.
    assert r.json()["status"] == overall
    # The compact body starts with the overall status (the field-order-dependent alternative).
    assert text.startswith(f'{{"status":"{overall}"')
    # Why a plain "status":"ok" keyword is wrong: a warn report still contains it.
    if overall == "warn" and "ok" in statuses:
        assert '"status":"ok"' in text


def test_operations_guide_does_not_suggest_the_always_matching_keyword():
    section = OPERATIONS_MD.read_text(encoding="utf-8").split("### External uptime monitor", 1)[1]
    section = section.split("\n### ", 1)[0]
    assert "Invert Keyword" in section and '`"status":"warn"`' in section
    assert "Json Query" in section
    for line in section.splitlines():
        if 'keyword `"status":"ok"`' in line:
            raise AssertionError(f"guide suggests a keyword that always matches: {line.strip()}")
