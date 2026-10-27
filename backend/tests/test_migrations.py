"""Database migrations (Alembic, backend/alembic; app.db.upgrade_db).

Runs on SQLite, and on PostgreSQL with tests.postgres_plugin (docs/DEPLOYMENT.md > PostgreSQL):
every test uses ``data_dir``, which the plugin points at an empty PostgreSQL schema.

* a fresh database migrates to exactly the ORM models (``alembic check``: no differences);
* databases created by the pre-Alembic code (``create_all`` at three earlier commits, DDL in
  tests/fixtures/legacy_schemas) are adopted and upgraded, keeping their rows, and then also
  match the models, including ``audit_events.project_id`` accepting NULL so user
  administration is recorded in the history;
* upgrades are idempotent, and two processes upgrading at once don't collide.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from app import db, jobs
from app.auth import service
from app.config import reset_settings
from app.main import create_app
from app.services import audit

BACKEND = Path(__file__).resolve().parents[1]
LEGACY = Path(__file__).resolve().parent / "fixtures" / "legacy_schemas"
#: Commits whose create_all schema a database may still have: the first release of the
#: models; the remaining-work plan (account events not yet nullable, no fittings.meta);
#: the last commit before migrations.
LEGACY_COMMITS = ("a4360eb", "419b805", "0b08b31")
TS = "2026-01-02 03:04:05"


@pytest.fixture(autouse=True)
def _isolated(data_dir, monkeypatch, tmp_path):
    monkeypatch.setenv("FRONTEND_DIST", str(tmp_path / "no-dist"))
    for name in ("AUTH_REQUIRED", "ADMIN_EMAIL", "ADMIN_PASSWORD", "SESSION_COOKIE_SECURE", "APP_PASSWORD"):
        monkeypatch.setenv(name, "")
    monkeypatch.setattr(audit, "_install_wide_ok", {})
    reset_settings()
    db.reset_engine()
    service.reset_cache()
    yield
    jobs.shutdown(wait=True)
    db.reset_engine()


def _dialect() -> str:
    return db.get_engine().dialect.name


def _create_legacy(commit: str) -> None:
    """Create the schema that ``create_all`` made at ``commit`` (no alembic_version)."""
    sql = (LEGACY / f"{commit}_{_dialect()}.sql").read_text()
    body = "\n".join(line for line in sql.splitlines() if not line.startswith("--"))
    with db.get_engine().begin() as conn:
        for statement in body.split(";"):
            if statement.strip():
                conn.execute(text(statement))


def _seed(commit: str) -> None:
    """Rows in every table the old schema has (columns common to all legacy versions)."""
    tables = set(inspect(db.get_engine()).get_table_names())
    with db.get_engine().begin() as conn:
        conn.execute(text("INSERT INTO projects (id, name, settings, created_at, updated_at) "
                          "VALUES ('p1', 'Clinic', '{}', :ts, :ts)"), {"ts": TS})
        conn.execute(text("INSERT INTO documents (id, project_id, filename, size_bytes, page_count, status, created_at) "
                          "VALUES ('d1', 'p1', 'set.pdf', 10, 1, 'done', :ts)"), {"ts": TS})
        conn.execute(text(
            "INSERT INTO sheets (id, project_id, document_id, page_index, discipline, sheet_type, width, height, "
            "rotation, image_path, thumb_path, image_dpi, has_vector, is_raster, status, included, reviewed, scale, "
            "views, warnings, style_stats, style_overrides, meta, created_at, updated_at) VALUES ('s1', 'p1', 'd1', 0, "
            "'plumbing', 'plan', 2592, 1728, 0, 'p0.png', 't0.png', 150, :t, :f, 'done', :t, :f, '{}', '[]', '[]', "
            "'[]', '{}', '{}', :ts, :ts)"), {"ts": TS, "t": True, "f": False})
        conn.execute(text(
            "INSERT INTO fittings (id, sheet_id, x, y, type, system, confidence, source, status, created_at) "
            "VALUES ('f1', 's1', 1, 2, 'elbow_90', 'SAN', 1, 'auto', 'auto', :ts)"), {"ts": TS})
        if "audit_events" in tables:
            conn.execute(text(
                "INSERT INTO audit_events (project_id, entity_type, action, summary, item_count, actor_name, created_at) "
                "VALUES ('p1', 'pipe', 'update', 'Changed 2 pipes', 2, 'Ari', :ts)"), {"ts": TS})
            event_id = conn.execute(text("SELECT max(id) FROM audit_events")).scalar_one()
            conn.execute(text("INSERT INTO audit_event_items (event_id, entity_id, sheet_id, kind) "
                              "VALUES (:e, 'x1', 's1', 'pipe'), (:e, 'x2', 's1', 'pipe')"), {"e": event_id})
        if "users" in tables:
            conn.execute(text(
                "INSERT INTO users (id, email, name, role, password_hash, active, must_change_password, "
                "failed_logins, created_at) VALUES ('u1', 'old@example.com', 'Old', 'admin', 'x', :t, :f, 0, :ts)"),
                {"ts": TS, "t": True, "f": False})


def _assert_schema_matches_models() -> None:
    """``alembic check``: autogenerate finds nothing to change (runs env.py's own connection)."""
    from alembic import command

    command.check(db.alembic_config())


# --------------------------------------------------------------------------- fresh databases

def test_fresh_database_is_migrated_to_exactly_the_models():
    assert db.current_revision() is None
    before, after = db.upgrade_db()
    assert (before, after) == (None, db.head_revision())
    _assert_schema_matches_models()
    # Every model table and nothing else (besides Alembic's own).
    tables = set(inspect(db.get_engine()).get_table_names())
    assert set(db.model_metadata().tables) | {"alembic_version"} == tables


@pytest.mark.parametrize("dialect", ["sqlite", "postgresql"])
def test_baseline_is_the_last_create_all_schema(dialect):
    """Statement for statement (defaults included, which the check above ignores), the
    baseline creates what create_all created at the last commit before migrations."""
    from sqlalchemy import create_mock_engine

    statements: list[str] = []
    url = {"sqlite": "sqlite://", "postgresql": "postgresql+psycopg://"}[dialect]
    engine = create_mock_engine(url, lambda sql, *a, **k: statements.append(str(sql.compile(dialect=engine.dialect)).strip()))
    db._baseline_metadata().create_all(engine, checkfirst=False)
    sql = (LEGACY / f"0b08b31_{dialect}.sql").read_text()
    body = "\n".join(line for line in sql.splitlines() if not line.startswith("--"))
    expected = {s.strip().rstrip(";").strip() for s in body.split("\n\n") if s.strip()}
    assert set(statements) == expected


def test_schema_check_notices_a_difference():
    """The guard above is live: a schema that differs from the models fails the check (this is
    what catches a model change committed without a revision)."""
    from alembic.util import AutogenerateDiffsDetected

    db.init_db()
    with db.get_engine().begin() as conn:
        conn.execute(text("DROP INDEX ix_documents_sha256"))
    with pytest.raises(AutogenerateDiffsDetected, match="ix_documents_sha256"):
        _assert_schema_matches_models()


def test_upgrade_is_idempotent():
    db.init_db()
    head = db.head_revision()
    assert db.upgrade_db() == (head, head)
    db.reset_engine()
    db.init_db()
    with db.get_engine().connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalars().all() == [head]


def test_revisions_form_one_line_from_the_baseline():
    scripts = db._scripts()
    assert scripts.get_heads() == [db.head_revision()]
    revs = list(scripts.walk_revisions())
    assert revs[-1].revision == db.BASELINE_REVISION and revs[-1].down_revision is None
    for rev in revs:
        assert rev.doc and rev.doc.strip(), f"revision {rev.revision} needs a description"


def test_cli_check_current_and_upgrade(capsys):
    assert db.main(["check"]) == 1
    assert "python -m app.db upgrade" in capsys.readouterr().out
    assert db.main(["upgrade"]) == 0
    assert db.main(["current"]) == 0
    out = capsys.readouterr().out
    assert f"database {db.head_revision()}, newest {db.head_revision()}" in out
    assert "pgtest" not in out  # a PostgreSQL password is never printed
    assert db.main(["check"]) == 0


def test_baseline_downgrades_and_upgrades_again():
    from alembic import command

    db.init_db()
    command.downgrade(db.alembic_config(), "base")
    assert set(inspect(db.get_engine()).get_table_names()) <= {"alembic_version"}
    command.upgrade(db.alembic_config(), "head")
    _assert_schema_matches_models()


def test_projects_from_before_per_material_hangers_keep_their_spacing():
    """Revision 0002: a project that existed before hangers were spaced per material keeps one
    spacing for all pipe and hangers on all of it (its hanger quantities and its approval do
    not change on upgrade); one created afterwards gets the per-material defaults."""
    import json

    from alembic import command

    from app.models import Project
    from app.services import project_settings

    command.upgrade(db.alembic_config(), "0001")
    with db.get_engine().begin() as conn:
        for pid, settings in (("p1", "{}"), ("p2", json.dumps({"hanger_spacing_ft": 10.0, "waste_factor_pct": 5})),
                              ("p3", json.dumps({"hanger_rules": None, "hangers_below_slab": False}))):
            conn.execute(text("INSERT INTO projects (id, name, settings, created_at, updated_at) "
                              "VALUES (:id, 'Clinic', :s, :ts, :ts)"), {"id": pid, "s": settings, "ts": TS})
    assert db.upgrade_db() == ("0001", db.head_revision())
    with db.session_scope() as s:
        loaded = {p.id: project_settings.load(p) for p in s.query(Project).all()}
        s.add(Project(id="p5", name="New job", settings={}))
    for pid in ("p1", "p2"):
        assert loaded[pid].hanger_rules == [] and loaded[pid].hangers_below_slab is True, pid
    assert loaded["p2"].hanger_spacing_ft == 10.0 and loaded["p2"].waste_factor_pct == 5  # the rest kept
    assert loaded["p3"].hanger_rules is None and loaded["p3"].hangers_below_slab is False  # already chosen
    with db.session_scope() as s:
        new = project_settings.load(s.get(Project, "p5"))
    assert new.hanger_rules is None and new.hangers_below_slab is False


def test_accounts_on_a_temporary_password_keep_that_reason():
    """Revision 0003: accounts that must change their password from before the column existed
    were all given temporary passwords by an admin; the rest have no reason set."""
    from alembic import command

    from app.auth.models import User

    command.upgrade(db.alembic_config(), "0002")
    with db.get_engine().begin() as conn:
        for uid, must in (("u1", True), ("u2", False)):
            conn.execute(text(
                "INSERT INTO users (id, email, name, role, password_hash, active, must_change_password, failed_logins, "
                "created_at) VALUES (:id, :email, 'X', 'estimator', 'h', :t, :must, 0, :ts)"),
                {"id": uid, "email": f"{uid}@example.com", "t": True, "must": must, "ts": TS})
    assert db.upgrade_db() == ("0002", db.head_revision())
    with db.session_scope() as s:
        reasons = {u.id: u.password_change_reason for u in s.query(User).all()}
    assert reasons == {"u1": "temporary", "u2": None}


# ------------------------------------------------------------------------ rollback

def test_downgrade_to_an_older_release_keeps_the_rows_and_upgrades_again():
    """deploy/ctl.sh rollback migrates the database back with the newer code (every migration
    has a downgrade) before the older image starts."""
    from app.models import Project

    db.init_db()
    head = db.head_revision()
    with db.session_scope() as s:
        s.add(Project(id="p1", name="Kept", settings={}))
    assert db.downgrade_db("0001") == (head, "0001")
    assert db.downgrade_db("0001") == ("0001", "0001")  # already there
    with db.get_engine().connect() as conn:
        assert conn.execute(text("SELECT name FROM projects")).scalar_one() == "Kept"
    assert db.upgrade_db() == ("0001", head)
    _assert_schema_matches_models()


def test_a_database_from_a_newer_release_is_refused_with_one_clear_message():
    db.init_db()
    with db.get_engine().begin() as conn:
        conn.execute(text("UPDATE alembic_version SET version_num = '0099'"))
    with pytest.raises(db.NewerDatabaseError) as err:
        db.upgrade_db()
    message = str(err.value)
    assert "upgraded by a newer Estimator (revision 0099" in message
    assert f"knows up to {db.head_revision()}" in message
    assert "deploy/ctl.sh restore" in message and "pre-upgrade" in message
    # the command line says the same and exits 1
    assert db.main(["upgrade"]) == 1
    assert db.main(["head"]) == 0


# ------------------------------------------------------------------------ pre-Alembic databases

@pytest.mark.parametrize("commit", LEGACY_COMMITS)
def test_database_created_before_migrations_is_adopted(commit):
    _create_legacy(commit)
    _seed(commit)
    before, after = db.upgrade_db()
    assert before is None and after == db.head_revision()
    _assert_schema_matches_models()

    engine = db.get_engine()
    with engine.begin() as conn:
        # Rows kept, new columns filled with their defaults.
        assert conn.execute(text("SELECT name FROM projects")).scalar_one() == "Clinic"
        assert conn.execute(text("SELECT source_format FROM documents")).scalar_one() == "pdf"
        fitting = conn.execute(text("SELECT type, existing, meta FROM fittings")).one()
        assert fitting.type == "elbow_90" and not fitting.existing and fitting.meta is None
        if commit != "a4360eb":
            # The table rebuild (SQLite) kept the events and the rows that point at them.
            assert conn.execute(text("SELECT summary FROM audit_events")).scalar_one() == "Changed 2 pipes"
            assert conn.execute(text("SELECT count(*) FROM audit_event_items")).scalar_one() == 2
            assert conn.execute(text("SELECT email FROM users")).scalar_one() == "old@example.com"
        # Install-wide events (no project) are accepted now ...
        conn.execute(text("INSERT INTO audit_events (project_id, entity_type, action, summary, item_count, "
                          "actor_name, created_at) VALUES (NULL, 'user', 'create', 'Added a user', 0, 'Ari', :ts)"),
                     {"ts": TS})
    columns = {c["name"]: c for c in inspect(engine).get_columns("audit_events")}
    assert columns["project_id"]["nullable"] is True
    if engine.dialect.name == "sqlite":
        with engine.connect() as conn:
            ddl = conn.execute(text("SELECT sql FROM sqlite_master WHERE name = 'audit_events'")).scalar_one()
        assert "AUTOINCREMENT" in ddl  # ids only grow: they are the history's pagination cursor
    # ... and the foreign keys still cascade: deleting the project removes its rows.
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM projects WHERE id = 'p1'"))
        assert conn.execute(text("SELECT count(*) FROM fittings")).scalar_one() == 0
        assert conn.execute(text("SELECT count(*) FROM audit_events WHERE project_id IS NOT NULL")).scalar_one() == 0
        assert conn.execute(text("SELECT count(*) FROM audit_event_items")).scalar_one() == 0
        assert conn.execute(text("SELECT count(*) FROM audit_events")).scalar_one() == 1  # the install-wide one


def test_upgraded_old_install_records_user_administration():
    """The point of making audit_events.project_id nullable: after the app starts on a database
    from before account events existed, adding a user shows up in the admin history."""
    _create_legacy("419b805")
    with TestClient(create_app()) as client:
        r = client.post("/api/auth/setup", json={"email": "ari@example.com", "name": "Ari Admin",
                                                  "password": "correct horse battery"})
        assert r.status_code == 201, r.text
        r = client.post("/api/users", json={"email": "new@example.com", "name": "New", "role": "viewer"})
        assert r.status_code == 201, r.text
        history = client.get("/api/users/history").json()
    assert any(e["entity_type"] == "user" and "new@example.com" in e["summary"] for e in history), history
    assert db.current_revision() == db.head_revision()


def test_old_database_missing_a_required_column_is_refused():
    with db.get_engine().begin() as conn:
        conn.execute(text("CREATE TABLE fittings (id VARCHAR(32) PRIMARY KEY, sheet_id VARCHAR(32), x FLOAT)"))
    with pytest.raises(RuntimeError, match=r"fittings\.y is missing"):
        db.upgrade_db()
    assert db.current_revision() is None  # nothing half-done: the whole adoption rolled back
    assert set(inspect(db.get_engine()).get_table_names()) == {"fittings"}


# ------------------------------------------------------------------------------ concurrency

def test_two_processes_upgrading_at_once():
    """Two processes start together on an old database: one adopts and upgrades it, the other
    waits for the lock and then finds it at head."""
    _create_legacy("419b805")
    _seed("419b805")
    db.reset_engine()
    env = {**os.environ, "LLM_DISABLED": "1", "PYTHONPATH": str(BACKEND)}
    cmd = [sys.executable, "-m", "app.db", "upgrade"]
    procs = [subprocess.Popen(cmd, cwd=BACKEND, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
             for _ in range(2)]
    outputs = [p.communicate(timeout=120)[0] for p in procs]
    assert [p.returncode for p in procs] == [0, 0], outputs
    head = db.head_revision()
    assert sum(f"-> {head}" in out for out in outputs) == 1, outputs
    assert sum(f"already at {head}" in out for out in outputs) == 1, outputs
    with db.get_engine().connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalars().all() == [head]
        assert conn.execute(text("SELECT count(*) FROM audit_event_items")).scalar_one() == 2
