"""Database engine & sessions (SQLAlchemy 2, SQLite by default).

The engine is created lazily from ``get_settings().database_url`` so that importing the
app never touches the disk. ``reset_engine()`` disposes it (used by ``create_app`` and
tests that switch ``DATABASE_URL``).

SQLite is configured for concurrent use by the request handlers and the job worker
threads: WAL journal, ``foreign_keys=ON`` (cascade deletes are enforced by the DB as
well as the ORM) and a generous ``busy_timeout``.
"""
from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, create_engine, event, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings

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


#: Columns added after the first release: (table, column, SQL type + default). ``init_db``
#: adds them to databases created by an older version (SQLite ``ALTER TABLE ADD COLUMN``).
_ADDED_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("fittings", "existing", "BOOLEAN NOT NULL DEFAULT 0"),
    ("documents", "sha256", "VARCHAR(64)"),
    ("documents", "source_format", "VARCHAR(8) NOT NULL DEFAULT 'pdf'"),
    ("fittings", "meta", "JSON"),  # component tag / riser mark facts (app.pipeline.components / risers)
)


def init_db() -> None:
    """Create all tables and add columns introduced since the database was created (idempotent)."""
    from app import models  # noqa: F401  (register mappers)
    from app import models_audit  # noqa: F401  (history and approval tables)
    from app.auth import models as _auth_models  # noqa: F401  (users and sign-in sessions)
    from app import models_benchmark  # noqa: F401  (manual takeoffs uploaded for validation)

    engine = get_engine()
    models.Base.metadata.create_all(engine)
    _add_missing_columns(engine)


def _add_missing_columns(engine: Engine) -> None:
    insp = inspect(engine)
    with engine.begin() as conn:
        for table, column, ddl in _ADDED_COLUMNS:
            if not insp.has_table(table):
                continue
            if column not in {c["name"] for c in insp.get_columns(table)}:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {_portable_ddl(ddl, engine)}"))


def _portable_ddl(ddl: str, engine: Engine) -> str:
    """PostgreSQL won't take ``BOOLEAN ... DEFAULT 0/1`` (SQLite's spelling): use false/true."""
    if engine.dialect.name == "sqlite" or not ddl.upper().startswith("BOOLEAN"):
        return ddl
    return ddl.replace("DEFAULT 0", "DEFAULT false").replace("DEFAULT 1", "DEFAULT true")


def reset_engine() -> None:
    """Dispose the current engine; the next ``get_engine()`` re-reads settings."""
    global _engine, _session_factory
    with _lock:
        if _engine is not None:
            _engine.dispose()
        _engine = None
        _session_factory = None
