"""ORM tables.

Geometry columns (points / bbox / views / scale) hold display-space PDF points exactly as
described in ``app/pipeline/types.py``. JSON columns are always replaced wholesale
(never mutated in place) so SQLAlchemy change tracking sees the update.

Deletes cascade both in the ORM (``cascade="all, delete-orphan"``) and in the database
(``ON DELETE CASCADE`` with ``PRAGMA foreign_keys=ON``), so bulk deletes via SQL are safe.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, TypeDecorator
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def new_id() -> str:
    return uuid.uuid4().hex


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator[datetime]):
    """Stores naive UTC, always returns timezone-aware UTC (SQLite drops tzinfo)."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: Optional[datetime], dialect) -> Optional[datetime]:
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value: Optional[datetime], dialect) -> Optional[datetime]:
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON, datetime: UTCDateTime}


def _id_col() -> Mapped[str]:
    return mapped_column(String(32), primary_key=True, default=new_id)


# ----------------------------------------------------------------------------- projects

class Project(Base):
    __tablename__ = "projects"

    id: Mapped[str] = _id_col()
    name: Mapped[str] = mapped_column(String(300))
    client: Mapped[Optional[str]] = mapped_column(String(300))
    notes: Mapped[Optional[str]] = mapped_column(Text)
    #: ``ProjectSettings`` as a dict (only explicitly stored values; defaults applied on read).
    settings: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    documents: Mapped[list[Document]] = relationship(
        back_populates="project", cascade="all, delete-orphan", passive_deletes=True
    )
    sheets: Mapped[list[Sheet]] = relationship(
        back_populates="project", cascade="all, delete-orphan", passive_deletes=True
    )
    jobs: Mapped[list[Job]] = relationship(back_populates="project", cascade="all, delete-orphan", passive_deletes=True)


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[str] = _id_col()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(300))
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="queued")  # DocStatus
    kind: Mapped[Optional[str]] = mapped_column(String(10))  # vector | raster | mixed
    error: Mapped[Optional[str]] = mapped_column(Text)
    #: SHA-256 of the uploaded bytes: the same file uploaded twice into a project is refused.
    sha256: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    #: Uploaded format: "pdf", or "dxf" / "dwg" (CAD drawing, see pipeline/dxf_extract.py).
    source_format: Mapped[str] = mapped_column(String(8), default="pdf", server_default="pdf")

    project: Mapped[Project] = relationship(back_populates="documents")
    sheets: Mapped[list[Sheet]] = relationship(
        back_populates="document", cascade="all, delete-orphan", passive_deletes=True
    )


# ------------------------------------------------------------------------------- sheets

class Sheet(Base):
    __tablename__ = "sheets"
    __table_args__ = (Index("ix_sheets_document_page", "document_id", "page_index"),)

    id: Mapped[str] = _id_col()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    page_index: Mapped[int] = mapped_column(Integer)
    sheet_number: Mapped[Optional[str]] = mapped_column(String(50))
    title: Mapped[Optional[str]] = mapped_column(String(300))
    discipline: Mapped[str] = mapped_column(String(20), default="unknown")
    sheet_type: Mapped[str] = mapped_column(String(20), default="other")
    width: Mapped[float] = mapped_column(Float)
    height: Mapped[float] = mapped_column(Float)
    rotation: Mapped[int] = mapped_column(Integer, default=0)
    #: Paths relative to the document directory (as produced by ``pdf_extract``).
    image_path: Mapped[str] = mapped_column(String(300))
    thumb_path: Mapped[str] = mapped_column(String(300))
    image_dpi: Mapped[int] = mapped_column(Integer, default=150)
    has_vector: Mapped[bool] = mapped_column(Boolean, default=False)
    is_raster: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # SheetStatus
    included: Mapped[bool] = mapped_column(Boolean, default=True)
    reviewed: Mapped[bool] = mapped_column(Boolean, default=False)
    scale: Mapped[dict[str, Any]] = mapped_column(default=dict)  # ScaleInfo / ScaleOut shape
    views: Mapped[list[Any]] = mapped_column(default=list)  # [View / ViewOut shape]
    warnings: Mapped[list[Any]] = mapped_column(default=list)
    style_stats: Mapped[list[Any]] = mapped_column(default=list)  # [StyleStat shape]
    style_overrides: Mapped[dict[str, Any]] = mapped_column(default=dict)  # style key -> system | None
    #: Detector output (SheetMeta), plus ``user_fields``: sheet fields edited by the estimator
    #: that re-analysis must not overwrite.
    meta: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    project: Mapped[Project] = relationship(back_populates="sheets")
    document: Mapped[Document] = relationship(back_populates="sheets")
    pipes: Mapped[list[Pipe]] = relationship(back_populates="sheet", cascade="all, delete-orphan", passive_deletes=True)
    fittings: Mapped[list[Fitting]] = relationship(
        back_populates="sheet", cascade="all, delete-orphan", passive_deletes=True
    )
    fixtures: Mapped[list[Fixture]] = relationship(
        back_populates="sheet", cascade="all, delete-orphan", passive_deletes=True
    )


# -------------------------------------------------------------------------------- items

class Pipe(Base):
    __tablename__ = "pipes"

    id: Mapped[str] = _id_col()
    sheet_id: Mapped[str] = mapped_column(ForeignKey("sheets.id", ondelete="CASCADE"), index=True)
    points: Mapped[list[Any]] = mapped_column(default=list)  # [[x, y], ...]
    system: Mapped[str] = mapped_column(String(20), default="UNKNOWN")
    size_in: Mapped[Optional[float]] = mapped_column(Float)
    existing: Mapped[bool] = mapped_column(Boolean, default=False)
    material: Mapped[Optional[str]] = mapped_column(String(200))
    length_ft: Mapped[Optional[float]] = mapped_column(Float)
    view_id: Mapped[Optional[int]] = mapped_column(Integer)
    style: Mapped[Optional[str]] = mapped_column(String(300))
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    source: Mapped[str] = mapped_column(String(10), default="auto")  # ItemSource
    status: Mapped[str] = mapped_column(String(10), default="auto")  # ItemStatus
    notes: Mapped[Optional[str]] = mapped_column(Text)
    meta: Mapped[dict[str, Any]] = mapped_column(default=dict)  # e.g. {"label_ids": [...]}
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    sheet: Mapped[Sheet] = relationship(back_populates="pipes")


class Fitting(Base):
    __tablename__ = "fittings"

    id: Mapped[str] = _id_col()
    sheet_id: Mapped[str] = mapped_column(ForeignKey("sheets.id", ondelete="CASCADE"), index=True)
    x: Mapped[float] = mapped_column(Float)
    y: Mapped[float] = mapped_column(Float)
    type: Mapped[str] = mapped_column(String(30))
    system: Mapped[str] = mapped_column(String(20), default="UNKNOWN")
    size_in: Mapped[Optional[float]] = mapped_column(Float)
    size2_in: Mapped[Optional[float]] = mapped_column(Float)
    angle: Mapped[Optional[float]] = mapped_column(Float)
    existing: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    view_id: Mapped[Optional[int]] = mapped_column(Integer)
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    source: Mapped[str] = mapped_column(String(10), default="auto")
    status: Mapped[str] = mapped_column(String(10), default="auto")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    #: In-line components and riser marks: {"tag": "BV-1", "riser": {...}, "detector": ...}
    #: (``app.pipeline.components`` / ``app.pipeline.risers``). NULL on rows from older versions.
    meta: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, default=dict, nullable=True)

    sheet: Mapped[Sheet] = relationship(back_populates="fittings")


class Fixture(Base):
    __tablename__ = "fixtures"

    id: Mapped[str] = _id_col()
    sheet_id: Mapped[str] = mapped_column(ForeignKey("sheets.id", ondelete="CASCADE"), index=True)
    bbox: Mapped[list[Any]] = mapped_column(default=list)  # [x0, y0, x1, y1]
    type: Mapped[str] = mapped_column(String(40))
    tag: Mapped[Optional[str]] = mapped_column(String(50))
    system: Mapped[Optional[str]] = mapped_column(String(20))
    view_id: Mapped[Optional[int]] = mapped_column(Integer)
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    source: Mapped[str] = mapped_column(String(10), default="auto")
    status: Mapped[str] = mapped_column(String(10), default="auto")
    meta: Mapped[dict[str, Any]] = mapped_column(default=dict)  # e.g. {"detector": "symbol"}
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    sheet: Mapped[Sheet] = relationship(back_populates="fixtures")


# --------------------------------------------------------------------------------- jobs

class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_project_status", "project_id", "status"),)

    id: Mapped[str] = _id_col()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[Optional[str]] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), index=True)
    sheet_id: Mapped[Optional[str]] = mapped_column(ForeignKey("sheets.id", ondelete="SET NULL"), index=True)
    kind: Mapped[str] = mapped_column(String(30))  # analyze_document | reanalyze_sheet
    status: Mapped[str] = mapped_column(String(10), default="queued")  # JobStatus
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    message: Mapped[Optional[str]] = mapped_column(Text)
    error: Mapped[Optional[str]] = mapped_column(Text)
    params: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    started_at: Mapped[Optional[datetime]] = mapped_column()
    finished_at: Mapped[Optional[datetime]] = mapped_column()

    project: Mapped[Project] = relationship(back_populates="jobs")

    @property
    def timings(self) -> Optional[dict[str, Any]]:
        """Seconds per analysis step and per sheet (``app.pipeline.orchestrator``), when recorded."""
        t = (self.params or {}).get("timings") if isinstance(self.params, dict) else None
        return t if isinstance(t, dict) else None
