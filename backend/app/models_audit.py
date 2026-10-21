"""ORM tables for the change history (audit trail) and takeoff approvals.

``audit_events`` keeps one row per estimator action (or per automatic analysis), with a
plain-English summary and compact before/after field diffs. History is retained when the
sheets or items it talks about are deleted (``sheet_id`` / ``entity_id`` are not foreign
keys); only deleting the whole project removes it.

``audit_event_items`` links an event to every item it touched when it touched more than one
(bulk edits, count-by-example), so an item's or a sheet's history finds those events too.

Account administration (users added, roles changed, passwords reset, deactivations) is kept
here too, with no ``project_id``; it is listed for admins only (``GET /users/history``).

``takeoff_approvals`` keeps every approval ever given (withdrawn ones keep
``withdrawn_at``); the current approval is the newest row that was not withdrawn.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models import Base, new_id, utcnow


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_events_project", "project_id", "id"),
        Index("ix_audit_events_sheet", "sheet_id", "id"),
        Index("ix_audit_events_entity", "entity_id"),
        {"sqlite_autoincrement": True},  # ids only grow: they are the pagination cursor
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    #: ``None`` for install-wide events (user account administration, ``entity_type="user"``).
    project_id: Mapped[Optional[str]] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=True)
    sheet_id: Mapped[Optional[str]] = mapped_column(String(32))
    sheet_label: Mapped[Optional[str]] = mapped_column(String(100))
    entity_type: Mapped[str] = mapped_column(String(20))
    entity_id: Mapped[Optional[str]] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(20))
    summary: Mapped[str] = mapped_column(Text)
    before: Mapped[Optional[dict[str, Any]]] = mapped_column()
    after: Mapped[Optional[dict[str, Any]]] = mapped_column()
    item_count: Mapped[int] = mapped_column(Integer, default=0)
    actor_id: Mapped[Optional[str]] = mapped_column(String(64))
    actor_name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    items: Mapped[list[AuditEventItem]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True
    )


class AuditEventItem(Base):
    __tablename__ = "audit_event_items"
    __table_args__ = (
        Index("ix_audit_event_items_entity", "entity_id"),
        Index("ix_audit_event_items_sheet", "sheet_id"),
    )

    event_id: Mapped[int] = mapped_column(ForeignKey("audit_events.id", ondelete="CASCADE"), primary_key=True)
    entity_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    sheet_id: Mapped[Optional[str]] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(20))


class TakeoffApproval(Base):
    __tablename__ = "takeoff_approvals"
    __table_args__ = (Index("ix_takeoff_approvals_project", "project_id", "approved_at"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    approved_by_id: Mapped[Optional[str]] = mapped_column(String(64))
    approved_by_name: Mapped[str] = mapped_column(String(200))
    approved_at: Mapped[datetime] = mapped_column(default=utcnow)
    note: Mapped[Optional[str]] = mapped_column(Text)
    takeoff_hash: Mapped[str] = mapped_column(String(64))
    #: Totals at approval time (pipe LF, fittings, fixtures) for the history.
    totals: Mapped[dict[str, Any]] = mapped_column(default=dict)
    withdrawn_at: Mapped[Optional[datetime]] = mapped_column()
    withdrawn_by_name: Mapped[Optional[str]] = mapped_column(String(200))
