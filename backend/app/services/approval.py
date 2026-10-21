"""Takeoff approval: an estimator signs off the current quantities.

An approval stores who approved, when, an optional note and a fingerprint (SHA-256) of the
takeoff's lines and quantities at that moment. Any later change that alters the takeoff (an
item edit, a scale, a sheet included or excluded, the waste factor, a re-analysis ...)
changes the fingerprint, so the approval is reported ``stale`` ("changed since approval")
until someone approves again. Changes that leave every quantity as it was (verifying an
item, marking a sheet reviewed, renaming the project) keep the approval valid.

The fingerprint covers the project's default takeoff (every sheet, the project's
"include existing work" setting) and never the item ids, so a re-analysis that finds the
same quantities keeps the approval. Approvals are never deleted: withdrawing one marks it
withdrawn, and both are in the history.
"""
from __future__ import annotations

import hashlib
import json
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Project, new_id, utcnow
from app.models_audit import TakeoffApproval
from app.schemas import Takeoff
from app.schemas_audit import ApprovalInfo, ApproveResult
from app.services import audit, project_settings, validation
from app.services import takeoff as takeoff_service
from app.services.takeoff import ProjectItems
from app.takeoff import compute

#: Roles allowed to approve when accounts are in use.
APPROVER_ROLES = frozenset({"admin", "estimator"})
MAX_NOTE = 2000


def takeoff_hash(t: Takeoff) -> str:
    """Deterministic fingerprint of a takeoff's lines and quantities (order-independent)."""
    rows = []
    for line in t.lines:
        rows.append([
            line.category,
            line.system,
            line.item_type,
            line.size_label,
            line.size2_label,
            line.material,
            bool(line.existing),
            line.tag,
            line.unit,
            round(float(line.quantity), 2),
            round(float(line.quantity_with_waste), 2),
            line.sticks,
            sorted((k, round(float(v), 2)) for k, v in line.by_sheet.items()),
        ])
    rows.sort(key=lambda r: json.dumps(r, sort_keys=True, default=str))
    payload = json.dumps(rows, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def current(session: Session, project_id: str) -> Optional[TakeoffApproval]:
    """The approval in force (newest, not withdrawn), if any."""
    return session.scalar(
        select(TakeoffApproval)
        .where(TakeoffApproval.project_id == project_id, TakeoffApproval.withdrawn_at.is_(None))
        .order_by(TakeoffApproval.approved_at.desc(), TakeoffApproval.id.desc())
        .limit(1)
    )


def default_takeoff(session: Session, project: Project) -> tuple[Takeoff, ProjectItems]:
    """The takeoff an approval covers: every sheet, the project's own settings."""
    return takeoff_service.build(session, project, None, None)


def _info(row: TakeoffApproval, current_hash: str) -> ApprovalInfo:
    return ApprovalInfo(
        approved=True,
        stale=current_hash != row.takeoff_hash,
        approved_by=row.approved_by_name,
        approved_at=row.approved_at,
        note=row.note,
        takeoff_hash=row.takeoff_hash,
    )


def info(session: Session, project: Project, *, current_hash: Optional[str] = None) -> Optional[ApprovalInfo]:
    """The project's approval status, or ``None`` when the takeoff is not approved.

    ``current_hash`` (the hash of the default takeoff) saves rebuilding it when the caller
    already has it.
    """
    row = current(session, project.id)
    if row is None:
        return None
    if current_hash is None:
        current_hash = takeoff_hash(default_takeoff(session, project)[0])
    return _info(row, current_hash)


def is_default_request(include_existing: Optional[bool], sheet_ids: Optional[list[str]], project: Project) -> bool:
    """True when a takeoff request asks for exactly the takeoff an approval covers."""
    if sheet_ids is not None:
        return False
    if include_existing is None:
        return True
    return bool(include_existing) == project_settings.load(project).include_existing


def open_issues(items: ProjectItems) -> list[str]:
    """What the estimator has not checked yet (approval is allowed, but says so)."""
    included = {s.id: s for s in items.sheets if s.included}
    labels = compute.sheet_labels(list(included.values()), items.filenames)
    with_items: set[str] = set()
    flagged = 0
    for kind, rows in (("pipe", items.pipes), ("fitting", items.fittings), ("fixture", items.fixtures)):
        for item in rows:
            if item.sheet_id not in included:
                continue
            with_items.add(item.sheet_id)
            if compute.needs_review(kind, item):
                flagged += 1
    out: list[str] = []
    unreviewed = [labels[s.id] for s in items.sheets if s.id in included and not s.reviewed and s.id in with_items]
    if unreviewed:
        n = len(unreviewed)
        shown = ", ".join(unreviewed[:6]) + (f" and {n - 6} more" if n > 6 else "")
        out.append(
            f"{audit.plural(n, 'sheet')} in the takeoff {'is' if n == 1 else 'are'} not marked reviewed ({shown})."
        )
    if flagged:
        out.append(f"{audit.plural(flagged, 'item')} {'is' if flagged == 1 else 'are'} still flagged for review.")
    return out


def approve(session: Session, project: Project, note: Optional[str]) -> ApproveResult:
    """Approve the current takeoff (replaces any earlier approval)."""
    actor = audit.current_actor(session)
    takeoff, items = default_takeoff(session, project)
    digest = takeoff_hash(takeoff)
    clean_note = validation.clean_text(note or "").strip()[:MAX_NOTE] or None
    previous = current(session, project.id)
    now = utcnow()
    if previous is not None:
        previous.withdrawn_at = now
        previous.withdrawn_by_name = actor.name
    totals = {
        "pipe_ft": takeoff.summary.total_pipe_ft,
        "fittings": takeoff.summary.fittings,
        "fixtures": takeoff.summary.fixtures,
        "lines": len(takeoff.lines),
    }
    row = TakeoffApproval(
        id=new_id(),
        project_id=project.id,
        approved_by_id=actor.id,
        approved_by_name=actor.name,
        approved_at=now,
        note=clean_note,
        takeoff_hash=digest,
        totals=totals,
    )
    session.add(row)
    warnings = open_issues(items)
    summary = "Approved the takeoff" if previous is None else "Approved the takeoff again"
    summary += (
        f" ({takeoff.summary.total_pipe_ft:,.1f} LF of pipe, {audit.plural(takeoff.summary.fittings, 'fitting')}, "
        f"{audit.plural(takeoff.summary.fixtures, 'fixture')})"
    )
    if warnings:
        summary += " with open review items"
    audit.record(
        session, project_id=project.id, entity_type="approval", entity_id=row.id, action="approve",
        summary=summary,
        before={"takeoff_hash": previous.takeoff_hash} if previous is not None else None,
        after={"takeoff_hash": digest, "note": clean_note, **totals, "open_issues": warnings},
    )
    return ApproveResult(approval=_info(row, digest), warnings=warnings)


def withdraw(session: Session, project: Project) -> bool:
    """Withdraw the current approval. Returns False when there was none."""
    row = current(session, project.id)
    if row is None:
        return False
    actor = audit.current_actor(session)
    row.withdrawn_at = utcnow()
    row.withdrawn_by_name = actor.name
    audit.record(
        session, project_id=project.id, entity_type="approval", entity_id=row.id, action="unapprove",
        summary=f"Withdrew the takeoff approval given by {row.approved_by_name}",
        before={"takeoff_hash": row.takeoff_hash, "approved_by": row.approved_by_name,
                "approved_at": row.approved_at.isoformat() if row.approved_at else None},
    )
    return True


def infos(session: Session, projects: list[Project]) -> dict[str, ApprovalInfo]:
    """Approval status of several projects (the takeoff is rebuilt only for approved ones)."""
    out: dict[str, ApprovalInfo] = {}
    for project in projects:
        status = info(session, project)
        if status is not None:
            out[project.id] = status
    return out
