"""Run the database-backed tests against PostgreSQL instead of SQLite.

Opt-in pytest plugin (docs/DEPLOYMENT.md > PostgreSQL)::

    docker run -d --name estimator-pg -e POSTGRES_USER=estimator -e POSTGRES_PASSWORD=pgtest \\
        -e POSTGRES_DB=estimator -p 127.0.0.1:55432:5432 postgres:17-alpine
    cd backend
    TEST_POSTGRES_URL=postgresql+psycopg://estimator:pgtest@127.0.0.1:55432/estimator \\
        .venv/bin/python -m pytest -p tests.postgres_plugin tests/test_migrations.py tests/test_api.py tests/test_auth.py

(CI runs tests/test_migrations.py, test_auth.py and test_history_admin.py this way.)

Every test that uses the ``data_dir`` fixture gets an empty ``public`` schema in that database
(so use a throwaway database: its contents are dropped).
"""
from __future__ import annotations

import os

import pytest

PG_URL = os.environ.get("TEST_POSTGRES_URL", "")


def pytest_configure(config) -> None:
    if not PG_URL:
        raise pytest.UsageError("tests.postgres_plugin needs TEST_POSTGRES_URL=postgresql+psycopg://...")


#: Tests that open the SQLite file directly (they check SQLite-specific behaviour).
SQLITE_ONLY = {"test_old_database_gets_new_columns", "test_old_database_without_nullable_project_skips_account_events"}


def pytest_collection_modifyitems(config, items) -> None:
    skip = pytest.mark.skip(reason="SQLite-specific (checked against PostgreSQL by test_migrations.py)")
    for item in items:
        if item.name in SQLITE_ONLY:
            item.add_marker(skip)


def _reset_schema() -> None:
    from sqlalchemy import create_engine, text

    engine = create_engine(PG_URL, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as conn:
            conn.execute(text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = current_database() AND pid <> pg_backend_pid()"
            ))
            conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
    finally:
        engine.dispose()


@pytest.fixture(autouse=True)
def _postgres(request, monkeypatch):
    if "data_dir" not in request.fixturenames:
        yield
        return
    from app import db
    from app.config import reset_settings

    request.getfixturevalue("data_dir")  # sets DATA_DIR (files) and a SQLite URL we replace
    db.reset_engine()
    _reset_schema()
    monkeypatch.setenv("DATABASE_URL", PG_URL)
    reset_settings()
    yield
    db.reset_engine()
