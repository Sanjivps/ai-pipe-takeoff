"""Database engine & sessions (SQLAlchemy 2, SQLite by default).

The engine is created lazily from ``get_settings().database_url`` so that importing the
app never touches the disk. ``reset_engine()`` disposes it (used by ``create_app`` and
tests that switch ``DATABASE_URL``).

SQLite is configured for concurrent use by the request handlers and the job worker
threads: WAL journal, ``foreign_keys=ON`` (cascade deletes are enforced by the DB as
well as the ORM) and a generous ``busy_timeout``.

The schema is versioned with Alembic (``backend/alembic``): ``init_db()`` (app startup) and
``python -m app.db upgrade`` apply pending revisions, adopting databases created before
migrations existed. See "migrations" below and docs/DEPLOYMENT.md > Database migrations.
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Connection, Engine, create_engine, event, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from app.config import get_settings

log = logging.getLogger(__name__)

_lock = threading.Lock()
_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def _configure_sqlite(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn, _record) -> None:  # pragma: no cover - trivial
        cur = dbapi_conn.cursor()
        try:
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA busy_timeout=15000")
            cur.execute("PRAGMA synchronous=NORMAL")
        finally:
            cur.close()


def get_engine() -> Engine:
    global _engine, _session_factory
    if _engine is not None:
        return _engine
    with _lock:
        if _engine is None:
            url = make_url(get_settings().database_url)
            kwargs: dict = {"future": True}
            if url.get_backend_name() == "sqlite":
                if url.database and url.database != ":memory:":
                    Path(url.database).parent.mkdir(parents=True, exist_ok=True)
                kwargs["connect_args"] = {"check_same_thread": False, "timeout": 15}
            engine = create_engine(url, **kwargs)
            if url.get_backend_name() == "sqlite":
                _configure_sqlite(engine)
            _session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
            from app import project_activity  # models -> db: import late

            project_activity.install(_session_factory)  # a project's updated_at is its last activity
            _engine = engine
    return _engine


def session_factory() -> sessionmaker[Session]:
    get_engine()
    assert _session_factory is not None
    return _session_factory


def new_session() -> Session:
    return session_factory()()


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional scope for worker threads: commit on success, rollback on error."""
    session = new_session()
    try:
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request (handlers commit explicitly)."""
    session = new_session()
    try:
        yield session
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


# ------------------------------------------------------------------------- migrations
#
# The schema is managed by Alembic (backend/alembic, docs/DEPLOYMENT.md > Database
# migrations). ``init_db()`` / ``upgrade_db()`` bring the database to the newest revision:
#
# * fresh database: every revision runs, starting with ``0001`` (the baseline);
# * database created by the pre-Alembic code (``create_all`` plus added columns): adopted
#   (missing tables, columns and indexes created, ``NOT NULL`` relaxed where the baseline
#   allows NULL), stamped ``0001``, then upgraded;
# * already at head: one quick read of ``alembic_version``, nothing else.
#
# Two processes starting together (e.g. the app and a CLI command) can't both migrate: the
# work runs in one transaction that holds a lock (SQLite ``BEGIN IMMEDIATE``, PostgreSQL
# ``pg_advisory_xact_lock``); the second waits, then finds the database at head.

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "alembic"
#: The first revision: the schema as the pre-Alembic code created it.
BASELINE_REVISION = "0001"
#: pg_advisory_xact_lock key for migrations (any constant shared by all processes).
_PG_MIGRATION_LOCK = 0x45535449_4D415445  # "ESTIMATE"
#: How long a process waits for another one's migration (SQLite busy timeout), seconds.
MIGRATION_LOCK_WAIT_S = 600
_migrate_lock = threading.Lock()
_script_dir = None


def model_metadata():
    """``MetaData`` of every ORM table (all model modules imported)."""
    from app import models
    from app import models_audit  # noqa: F401  (history and approval tables)
    from app import models_benchmark  # noqa: F401  (manual takeoffs uploaded for validation)
    from app.auth import models as _auth_models  # noqa: F401  (users and sign-in sessions)

    return models.Base.metadata


def alembic_config(connection: Connection | None = None):
    """Alembic ``Config`` for ``backend/alembic`` (independent of the working directory)."""
    from alembic.config import Config

    cfg = Config(str(MIGRATIONS_DIR.parent / "alembic.ini"))
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    if connection is not None:
        cfg.attributes["connection"] = connection
    return cfg


def _scripts():
    global _script_dir
    if _script_dir is None:
        from alembic.script import ScriptDirectory

        logging.getLogger("alembic.runtime.plugins").setLevel(logging.WARNING)  # one line per plugin
        _script_dir = ScriptDirectory.from_config(alembic_config())
    return _script_dir


def head_revision() -> str:
    head = _scripts().get_current_head()
    assert head is not None
    return head


def current_revision(engine: Engine | None = None) -> str | None:
    """The database's revision; ``None`` for an empty or pre-Alembic database."""
    with (engine or get_engine()).connect() as conn:
        return _current(conn)


def _current(conn: Connection) -> str | None:
    if not inspect(conn).has_table("alembic_version"):
        return None
    revs = conn.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
    return revs[0] if len(revs) == 1 else ",".join(sorted(revs)) or None


@contextmanager
def migration_connection() -> Iterator[Connection]:
    """A connection inside a transaction that holds the migration lock (commits on success).

    SQLite gets its own short-lived engine: the driver's implicit transactions are off so the
    DDL is transactional (``BEGIN IMMEDIATE`` takes the write lock up front), and
    ``foreign_keys`` is OFF while tables are rebuilt (dropping the old copy of a table must not
    cascade into the rows that reference it); ``PRAGMA foreign_key_check`` runs afterwards.
    """
    url = make_url(get_settings().database_url)
    sqlite = url.get_backend_name() == "sqlite"
    if sqlite and (not url.database or url.database == ":memory:"):
        # An in-memory database exists only on the app engine's own connection.
        with get_engine().begin() as conn:
            yield conn
        return
    if sqlite:
        Path(url.database).parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(url, poolclass=NullPool, connect_args={"check_same_thread": False,
                                                                       "timeout": MIGRATION_LOCK_WAIT_S})

        @event.listens_for(engine, "connect")
        def _on_connect(dbapi_conn, _record) -> None:
            dbapi_conn.isolation_level = None  # no implicit BEGIN / COMMIT from the driver
            cur = dbapi_conn.cursor()
            try:
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA foreign_keys=OFF")
                cur.execute(f"PRAGMA busy_timeout={MIGRATION_LOCK_WAIT_S * 1000}")
            finally:
                cur.close()

        @event.listens_for(engine, "begin")
        def _on_begin(conn) -> None:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
    else:
        engine = create_engine(url, poolclass=NullPool)
    try:
        with engine.connect() as conn:
            with conn.begin():
                if engine.dialect.name == "postgresql":
                    # Bounded waits: for another process's migration, and for DDL locks behind
                    # long-running transactions of a running app.
                    conn.exec_driver_sql(f"SET LOCAL lock_timeout = '{MIGRATION_LOCK_WAIT_S}s'")
                    conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _PG_MIGRATION_LOCK})
                yield conn
            if sqlite:
                problems = conn.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
                if problems:
                    log.warning("Database has %d row(s) whose foreign key points at a missing row "
                                "(first: %s)", len(problems), problems[0])
    finally:
        engine.dispose()


def init_db() -> None:
    """Bring the database schema up to date (idempotent; called at startup)."""
    upgrade_db()


class NewerDatabaseError(RuntimeError):
    """The database was migrated by a newer release than this code (e.g. after a rollback)."""


def newer_database_message(revision: str) -> str:
    return (
        f"The database was upgraded by a newer Estimator (revision {revision}; this version knows up to "
        f"{head_revision()}). Restore the backup taken before the upgrade: deploy/ctl.sh restore "
        "<the newest estimator-backup-...-pre-upgrade archive> ('deploy/ctl.sh backups' lists them), or "
        "install the newer version again and roll back with 'deploy/ctl.sh rollback', which migrates "
        "the database back and keeps the data."
    )


def _check_known(revision: str | None) -> None:
    """Refuse a database whose revision this code does not have (one clear message instead of
    Alembic's "Can't locate revision" on every start)."""
    if not revision:
        return
    for rev in revision.split(","):
        try:
            known = _scripts().get_revision(rev) is not None
        except Exception:  # noqa: BLE001 - alembic.util.CommandError / ResolutionError
            known = False
        if not known:
            raise NewerDatabaseError(newer_database_message(revision))


def upgrade_db(target: str = "head") -> tuple[str | None, str | None]:
    """Migrate the database to ``target`` (default: newest). Returns (before, after) revisions.

    Raises :class:`NewerDatabaseError` when the database is at a revision this code does not know."""
    from alembic import command

    with _migrate_lock:
        if target == "head":
            before = current_revision()
            if before == head_revision():
                return before, before
            _check_known(before)
        with migration_connection() as conn:
            before = _current(conn)
            _check_known(before)
            if before is None and _has_app_tables(conn):
                _adopt_legacy(conn)
                command.stamp(alembic_config(conn), BASELINE_REVISION)
                log.info("Adopted a database created before migrations existed (stamped %s)", BASELINE_REVISION)
            command.upgrade(alembic_config(conn), target)
            after = _current(conn)
        if after != before:
            log.info("Database schema upgraded: %s -> %s", before or "not migrated", after)
        return before, after


def downgrade_db(target: str) -> tuple[str | None, str | None]:
    """Migrate the database back to ``target`` (an older revision), keeping the data: every
    migration has a ``downgrade()``. Used by ``deploy/ctl.sh rollback`` with the newer code,
    before the older image starts. Returns (before, after) revisions."""
    from alembic import command

    with _migrate_lock:
        with migration_connection() as conn:
            before = _current(conn)
            if before == target:
                return before, before
            _check_known(before)
            command.downgrade(alembic_config(conn), target)
            after = _current(conn)
    log.info("Database schema migrated back: %s -> %s", before, after)
    return before, after


def _baseline_metadata():
    script = _scripts().get_revision(BASELINE_REVISION)
    assert script is not None
    return script.module.baseline_metadata()


def _has_app_tables(conn: Connection) -> bool:
    existing = set(inspect(conn).get_table_names())
    return any(name in existing for name in _baseline_metadata().tables)


def _adopt_legacy(conn: Connection) -> None:
    """Bring a database made by the pre-Alembic code (``create_all`` at any earlier version,
    plus its ``ALTER TABLE ADD COLUMN`` list) to the baseline schema, keeping all rows.

    Creates missing tables (with their indexes), adds missing columns and indexes, and lets
    columns take NULL where the baseline does (``audit_events.project_id``: install-wide
    events, i.e. user administration history). Never drops or narrows anything.
    """
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    baseline = _baseline_metadata()
    existing = set(inspect(conn).get_table_names())
    missing = [t for t in baseline.sorted_tables if t.name not in existing]
    if missing:
        baseline.create_all(conn, tables=missing, checkfirst=False)
        log.info("Created tables missing from the old database: %s", ", ".join(t.name for t in missing))
    insp = inspect(conn)
    ops = Operations(MigrationContext.configure(conn))
    for table in baseline.sorted_tables:
        if table in missing:
            continue
        columns = {c["name"]: c for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name in columns:
                continue
            if not col.nullable and col.server_default is None:
                raise RuntimeError(
                    f"Cannot upgrade this database: {table.name}.{col.name} is missing and has no default. "
                    "Restore a backup made by the application, or recreate the database."
                )
            ops.add_column(table.name, col._copy())
            log.info("Added column %s.%s", table.name, col.name)
        relax = [c for c in table.columns
                 if c.name in columns and c.nullable and not c.primary_key and not columns[c.name]["nullable"]]
        if relax:
            # SQLite can't drop NOT NULL in place: batch mode copies the table into a new one
            # (rows, indexes and foreign keys kept). PostgreSQL gets ALTER COLUMN ... DROP NOT NULL.
            with ops.batch_alter_table(table.name, table_kwargs={k: v for k, v in table.kwargs.items()
                                                                 if k.startswith("sqlite_")}) as batch:
                for col in relax:
                    batch.alter_column(col.name, existing_type=col.type, existing_nullable=False, nullable=True)
            log.info("Allowed NULL in %s", ", ".join(f"{table.name}.{c.name}" for c in relax))
        indexes = {ix["name"] for ix in inspect(conn).get_indexes(table.name)}
        for index in table.indexes:
            if index.name not in indexes:
                index.create(conn)
                log.info("Created index %s", index.name)


def main(argv: list[str] | None = None) -> int:
    """``python -m app.db upgrade | downgrade --to REV | head | current | check``."""
    import argparse
    import logging

    parser = argparse.ArgumentParser(prog="python -m app.db", description="Database schema migrations.")
    sub = parser.add_subparsers(dest="command", required=True)
    up = sub.add_parser("upgrade", help="migrate the database to the newest revision (or --to REV)")
    up.add_argument("--to", default="head", metavar="REV", help="target revision (default: head)")
    down = sub.add_parser("downgrade", help="migrate the database back to an older revision (data kept)")
    down.add_argument("--to", required=True, metavar="REV", help="target revision (an older image's head)")
    sub.add_parser("head", help="print the newest revision this code knows")
    sub.add_parser("current", help="print the database's revision and the newest one")
    sub.add_parser("check", help="exit 1 unless the database is at the newest revision")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    url = make_url(get_settings().database_url)
    where = url.render_as_string(hide_password=True)
    if args.command == "head":
        print(head_revision())
        return 0
    if args.command in ("upgrade", "downgrade"):
        try:
            before, after = upgrade_db(args.to) if args.command == "upgrade" else downgrade_db(args.to)
        except NewerDatabaseError as exc:
            print(f"{where}: {exc}")
            return 1
        print(f"{where}: {before or 'not migrated'} -> {after}" if before != after else f"{where}: already at {after}")
        return 0
    current, head = current_revision(), head_revision()
    if args.command == "current":
        print(f"{where}: database {current or 'not migrated'}, newest {head}")
        return 0
    if current != head:
        print(f"{where}: database at {current or 'no revision'}, newest is {head}: run 'python -m app.db upgrade'")
        return 1
    print(f"{where}: up to date ({head})")
    return 0


def reset_engine() -> None:
    """Dispose the current engine; the next ``get_engine()`` re-reads settings."""
    global _engine, _session_factory
    with _lock:
        if _engine is not None:
            _engine.dispose()
        _engine = None
        _session_factory = None


if __name__ == "__main__":
    # ``python -m app.db`` runs this file as ``__main__``: use the importable ``app.db`` so the
    # engine state is shared with everything it imports.
    import sys

    from app import db as _db

    sys.exit(_db.main())
