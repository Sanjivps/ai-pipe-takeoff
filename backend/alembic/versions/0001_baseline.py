"""Baseline: the schema as the app created it before migrations existed.

Revision ID: 0001
Revises: (none)
Create Date: 2026-10-21

Every table of ``app.models``, ``app.models_audit``, ``app.auth.models`` and
``app.models_benchmark`` at the time Alembic was introduced, frozen here as plain SQLAlchemy
``Table`` definitions (never import the ORM models from a revision: they keep changing, a
revision must not).

``baseline_metadata()`` is also what ``app.db`` uses to adopt a database created by the
earlier ``create_all`` code: it creates the tables and columns such a database is missing,
then stamps this revision (``app.db._adopt_legacy``).

Later schema changes are new revisions on top of this one (docs/DEPLOYMENT.md > Database
migrations); this file is never edited.
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
)

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def _id(length: int = 32) -> Column:
    return Column("id", String(length), primary_key=True)


def _fk(column: str, target: str, *, ondelete: str = "CASCADE", nullable: bool = False, index: bool = True) -> Column:
    return Column(column, String(32), ForeignKey(target, ondelete=ondelete), nullable=nullable, index=index)


def baseline_metadata() -> MetaData:
    """The baseline schema (a new ``MetaData`` on every call)."""
    m = MetaData()

    Table(
        "projects", m,
        _id(),
        Column("name", String(300), nullable=False),
        Column("client", String(300)),
        Column("notes", Text),
        Column("settings", JSON, nullable=False),
        Column("created_at", DateTime, nullable=False),
        Column("updated_at", DateTime, nullable=False),
    )
    Table(
        "documents", m,
        _id(),
        _fk("project_id", "projects.id"),
        Column("filename", String(300), nullable=False),
        Column("size_bytes", Integer, nullable=False),
        Column("page_count", Integer, nullable=False),
        Column("status", String(20), nullable=False),
        Column("kind", String(10)),
        Column("error", Text),
        Column("sha256", String(64), index=True),
        Column("created_at", DateTime, nullable=False),
        Column("source_format", String(8), nullable=False, server_default="pdf"),
    )
    Table(
        "sheets", m,
        _id(),
        _fk("project_id", "projects.id"),
        _fk("document_id", "documents.id"),
        Column("page_index", Integer, nullable=False),
        Column("sheet_number", String(50)),
        Column("title", String(300)),
        Column("discipline", String(20), nullable=False),
        Column("sheet_type", String(20), nullable=False),
        Column("width", Float, nullable=False),
        Column("height", Float, nullable=False),
        Column("rotation", Integer, nullable=False),
        Column("image_path", String(300), nullable=False),
        Column("thumb_path", String(300), nullable=False),
        Column("image_dpi", Integer, nullable=False),
        Column("has_vector", Boolean, nullable=False),
        Column("is_raster", Boolean, nullable=False),
        Column("status", String(20), nullable=False),
        Column("included", Boolean, nullable=False),
        Column("reviewed", Boolean, nullable=False),
        Column("scale", JSON, nullable=False),
        Column("views", JSON, nullable=False),
        Column("warnings", JSON, nullable=False),
        Column("style_stats", JSON, nullable=False),
        Column("style_overrides", JSON, nullable=False),
        Column("meta", JSON, nullable=False),
        Column("created_at", DateTime, nullable=False),
        Column("updated_at", DateTime, nullable=False),
        Index("ix_sheets_document_page", "document_id", "page_index"),
    )
    Table(
        "pipes", m,
        _id(),
        _fk("sheet_id", "sheets.id"),
        Column("points", JSON, nullable=False),
        Column("system", String(20), nullable=False),
        Column("size_in", Float),
        Column("existing", Boolean, nullable=False),
        Column("material", String(200)),
        Column("length_ft", Float),
        Column("view_id", Integer),
        Column("style", String(300)),
        Column("confidence", Float, nullable=False),
        Column("source", String(10), nullable=False),
        Column("status", String(10), nullable=False),
        Column("notes", Text),
        Column("meta", JSON, nullable=False),
        Column("created_at", DateTime, nullable=False),
    )
    Table(
        "fittings", m,
        _id(),
        _fk("sheet_id", "sheets.id"),
        Column("x", Float, nullable=False),
        Column("y", Float, nullable=False),
        Column("type", String(30), nullable=False),
        Column("system", String(20), nullable=False),
        Column("size_in", Float),
        Column("size2_in", Float),
        Column("angle", Float),
        Column("existing", Boolean, nullable=False, server_default="0"),
        Column("view_id", Integer),
        Column("confidence", Float, nullable=False),
        Column("source", String(10), nullable=False),
        Column("status", String(10), nullable=False),
        Column("created_at", DateTime, nullable=False),
        Column("meta", JSON, nullable=True),
    )
    Table(
        "fixtures", m,
        _id(),
        _fk("sheet_id", "sheets.id"),
        Column("bbox", JSON, nullable=False),
        Column("type", String(40), nullable=False),
        Column("tag", String(50)),
        Column("system", String(20)),
        Column("view_id", Integer),
        Column("confidence", Float, nullable=False),
        Column("source", String(10), nullable=False),
        Column("status", String(10), nullable=False),
        Column("meta", JSON, nullable=False),
        Column("created_at", DateTime, nullable=False),
    )
    Table(
        "jobs", m,
        _id(),
        _fk("project_id", "projects.id"),
        _fk("document_id", "documents.id", ondelete="SET NULL", nullable=True),
        _fk("sheet_id", "sheets.id", ondelete="SET NULL", nullable=True),
        Column("kind", String(30), nullable=False),
        Column("status", String(10), nullable=False),
        Column("progress", Float, nullable=False),
        Column("message", Text),
        Column("error", Text),
        Column("params", JSON, nullable=False),
        Column("created_at", DateTime, nullable=False),
        Column("started_at", DateTime),
        Column("finished_at", DateTime),
        Index("ix_jobs_project_status", "project_id", "status"),
    )

    # ------------------------------------------------------------ history and approvals
    Table(
        "audit_events", m,
        Column("id", Integer, primary_key=True, autoincrement=True),
        # NULL for install-wide events (user account administration).
        _fk("project_id", "projects.id", nullable=True, index=False),
        Column("sheet_id", String(32)),
        Column("sheet_label", String(100)),
        Column("entity_type", String(20), nullable=False),
        Column("entity_id", String(64)),
        Column("action", String(20), nullable=False),
        Column("summary", Text, nullable=False),
        Column("before", JSON),
        Column("after", JSON),
        Column("item_count", Integer, nullable=False),
        Column("actor_id", String(64)),
        Column("actor_name", String(200), nullable=False),
        Column("created_at", DateTime, nullable=False),
        Index("ix_audit_events_project", "project_id", "id"),
        Index("ix_audit_events_sheet", "sheet_id", "id"),
        Index("ix_audit_events_entity", "entity_id"),
        sqlite_autoincrement=True,
    )
    Table(
        "audit_event_items", m,
        Column("event_id", Integer, ForeignKey("audit_events.id", ondelete="CASCADE"), primary_key=True),
        Column("entity_id", String(64), primary_key=True),
        Column("sheet_id", String(32)),
        Column("kind", String(20), nullable=False),
        Index("ix_audit_event_items_entity", "entity_id"),
        Index("ix_audit_event_items_sheet", "sheet_id"),
    )
    Table(
        "takeoff_approvals", m,
        _id(),
        _fk("project_id", "projects.id", index=False),
        Column("approved_by_id", String(64)),
        Column("approved_by_name", String(200), nullable=False),
        Column("approved_at", DateTime, nullable=False),
        Column("note", Text),
        Column("takeoff_hash", String(64), nullable=False),
        Column("totals", JSON, nullable=False),
        Column("withdrawn_at", DateTime),
        Column("withdrawn_by_name", String(200)),
        Index("ix_takeoff_approvals_project", "project_id", "approved_at"),
    )

    # ------------------------------------------------------------------------ accounts
    Table(
        "users", m,
        _id(),
        Column("email", String(254), nullable=False, unique=True, index=True),
        Column("name", String(200), nullable=False),
        Column("role", String(16), nullable=False),
        Column("password_hash", String(255), nullable=False),
        Column("active", Boolean, nullable=False),
        Column("must_change_password", Boolean, nullable=False),
        Column("failed_logins", Integer, nullable=False),
        Column("locked_until", DateTime),
        Column("password_changed_at", DateTime),
        Column("created_at", DateTime, nullable=False),
        Column("last_login_at", DateTime),
    )
    Table(
        "auth_sessions", m,
        _id(64),
        Column("user_id", String(32), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        Column("created_at", DateTime, nullable=False),
        Column("last_seen_at", DateTime, nullable=False),
        Column("expires_at", DateTime, nullable=False, index=True),
        Column("ip", String(64)),
        Column("user_agent", String(300)),
    )

    # ------------------------------------------------------- manual takeoffs (validation)
    Table(
        "benchmarks", m,
        _id(),
        _fk("project_id", "projects.id"),
        Column("name", String(300), nullable=False),
        Column("filename", String(300), nullable=False),
        Column("stored_name", String(50), nullable=False),
        Column("size_bytes", Integer, nullable=False),
        Column("sha256", String(64)),
        Column("mapping", JSON, nullable=False),
        Column("settings", JSON, nullable=False),
        Column("lines", JSON, nullable=False),
        Column("stats", JSON, nullable=False),
        Column("warnings", JSON, nullable=False),
        Column("created_at", DateTime, nullable=False),
        Column("updated_at", DateTime, nullable=False),
    )
    return m


def upgrade() -> None:
    # checkfirst=False: a database that already has these tables must be adopted
    # (app.db._adopt_legacy), never silently half-created.
    baseline_metadata().create_all(op.get_bind(), checkfirst=False)


def downgrade() -> None:
    baseline_metadata().drop_all(op.get_bind(), checkfirst=False)
