"""API models for the change history (audit trail), takeoff approval and traceability.

Kept apart from ``app.schemas`` so it never imports it: ``app.schemas`` imports
:class:`ItemRef` (``TakeoffLine.item_refs``) and :class:`ApprovalInfo` (``ProjectOut`` /
``Takeoff``) from here. Mirrored in ``frontend/src/api/types.ts`` and
``frontend/src/features/history/types.ts``.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

AuditEntityType = Literal[
    "pipe", "fitting", "fixture", "sheet", "scale", "project", "settings", "document", "approval",
    "benchmark",  # a manual takeoff uploaded on the Compare tab
    "user",  # an account (install-wide: no project)
    # "project" with no project_id: a deleted project (install-wide, kept after the deletion)
]
AuditAction = Literal[
    "create",
    "update",
    "delete",
    "restore",  # undo of a delete: the same items back (same ids, source, confidence)
    "verify",
    "bulk",
    "find_similar",
    "scale",
    "reanalyze",
    "analyze",
    "upload",
    "approve",
    "unapprove",
    "deactivate",
    "reactivate",
    # Sign-in activity (``entity_type="user"``, install-wide).
    "sign_in",
    "sign_out",
    "sign_in_failed",
    "lock",
]


class ItemRef(BaseModel):
    """One drawing item counted in a takeoff line (traceability: line -> items on the drawing)."""

    sheet_id: str
    sheet_label: str  # same label as ``TakeoffLine.by_sheet`` keys
    kind: Literal["pipe", "fitting", "fixture"]
    id: str


class ApprovalInfo(BaseModel):
    """The project's current takeoff approval (``None`` on ProjectOut/Takeoff when not approved)."""

    approved: bool = False
    #: True when the takeoff changed after it was approved (current hash != approved hash).
    stale: bool = False
    approved_by: Optional[str] = None
    approved_at: Optional[datetime] = None
    note: Optional[str] = None
    takeoff_hash: Optional[str] = None
    #: Review work open when it was approved: included sheets not marked reviewed, and items
    #: that still needed review (0 for approvals recorded before these were kept).
    open_sheets: int = 0
    open_items: int = 0


class ApproveRequest(BaseModel):
    note: Optional[str] = None


class ApproveResult(BaseModel):
    """Answer to ``POST /projects/{pid}/approve``: the approval plus what was still open."""

    approval: ApprovalInfo
    #: Plain sentences: sheets not marked reviewed, items still flagged for review. Approving
    #: is allowed anyway; the UI shows these next to the approval.
    warnings: list[str] = Field(default_factory=list)


class AuditEventOut(BaseModel):
    id: int
    #: ``None`` for account administration events (install-wide).
    project_id: Optional[str] = None
    sheet_id: Optional[str] = None
    #: Label of the sheet when the event was recorded (the sheet may be gone since).
    sheet_label: Optional[str] = None
    entity_type: AuditEntityType
    entity_id: Optional[str] = None
    action: AuditAction
    summary: str  # a plain sentence for the estimator, e.g. 'Changed 2" Vent pipe to 3"'
    #: Compact field diffs. Item edits: changed fields only. Bulk edits: ``{item id: {field: value}}``.
    before: Optional[dict[str, Any]] = None
    after: Optional[dict[str, Any]] = None
    #: Ids of the items a bulk / count-by-example event touched (capped; ``item_count`` is the total).
    item_ids: list[str] = Field(default_factory=list)
    item_count: int = 0
    actor_id: Optional[str] = None
    actor_name: str
    created_at: datetime


class HistoryPerson(BaseModel):
    actor_id: Optional[str] = None
    actor_name: str
    events: int = 0
