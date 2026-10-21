"""Change history (project / sheet / item) and takeoff approval."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Request, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload

from app.api.deps import DB, get_or_404
from app.models import Project, Sheet
from app.models_audit import AuditEvent, AuditEventItem
from app.schemas_audit import ApproveRequest, ApproveResult, AuditEventOut, HistoryPerson
from app.services import approval, audit
from app.services.errors import InvalidInput, ServiceError

router = APIRouter(tags=["history"])

ENTITY_TYPES = frozenset(
    {"pipe", "fitting", "fixture", "sheet", "scale", "project", "settings", "document", "approval", "benchmark"}
)
MAX_LIMIT = 200
#: Item ids returned per event (``item_count`` has the total).
MAX_ITEM_IDS = 500


class Forbidden(ServiceError):
    status_code = 403


def event_out(e: AuditEvent) -> AuditEventOut:
    ids = [i.entity_id for i in e.items[:MAX_ITEM_IDS]]
    return AuditEventOut(
        id=e.id,
        project_id=e.project_id,
        sheet_id=e.sheet_id,
        sheet_label=e.sheet_label,
        entity_type=e.entity_type,  # type: ignore[arg-type]
        entity_id=e.entity_id,
        action=e.action,  # type: ignore[arg-type]
        summary=e.summary,
        before=e.before,
        after=e.after,
        item_ids=ids,
        item_count=max(int(e.item_count or 0), len(ids)),
        actor_id=e.actor_id,
        actor_name=e.actor_name,
        created_at=e.created_at,
    )


def _entity_types(raw: Optional[str]) -> Optional[list[str]]:
    if raw is None or not raw.strip():
        return None
    types = [t.strip().lower() for t in raw.split(",") if t.strip()]
    bad = [t for t in types if t not in ENTITY_TYPES]
    if bad:
        raise InvalidInput(f"Unknown history type '{bad[0]}'")
    return types


def _query(
    session,
    project_id: str,
    *,
    sheet_id: Optional[str],
    entity_id: Optional[str],
    entity_type: Optional[str],
    actor: Optional[str],
    limit: int,
    before: Optional[int],
) -> list[AuditEventOut]:
    if not 1 <= limit <= MAX_LIMIT:
        raise InvalidInput(f"limit must be between 1 and {MAX_LIMIT}")
    q = select(AuditEvent).where(AuditEvent.project_id == project_id)
    if sheet_id:
        linked = select(AuditEventItem.event_id).where(AuditEventItem.sheet_id == sheet_id)
        q = q.where(or_(AuditEvent.sheet_id == sheet_id, AuditEvent.id.in_(linked)))
    if entity_id:
        linked = select(AuditEventItem.event_id).where(AuditEventItem.entity_id == entity_id)
        q = q.where(or_(AuditEvent.entity_id == entity_id, AuditEvent.id.in_(linked)))
    types = _entity_types(entity_type)
    if types:
        q = q.where(AuditEvent.entity_type.in_(types))
    if actor:
        q = q.where(or_(AuditEvent.actor_id == actor, AuditEvent.actor_name == actor))
    if before is not None:
        q = q.where(AuditEvent.id < before)
    q = q.order_by(AuditEvent.id.desc()).limit(limit).options(selectinload(AuditEvent.items))
    return [event_out(e) for e in session.scalars(q)]


@router.get("/projects/{project_id}/history", response_model=list[AuditEventOut])
def project_history(
    project_id: str,
    session: DB,
    sheet_id: Optional[str] = None,
    entity_id: Optional[str] = None,
    entity_type: Optional[str] = None,
    actor: Optional[str] = None,
    limit: int = 50,
    before: Optional[int] = None,
) -> list[AuditEventOut]:
    """Newest first. Page with ``before`` = the id of the last event received."""
    get_or_404(session, Project, project_id)
    return _query(
        session, project_id, sheet_id=sheet_id, entity_id=entity_id, entity_type=entity_type, actor=actor,
        limit=limit, before=before,
    )


@router.get("/projects/{project_id}/history/people", response_model=list[HistoryPerson])
def history_people(project_id: str, session: DB) -> list[HistoryPerson]:
    """Everyone who changed the project (for the activity filter), most active first."""
    get_or_404(session, Project, project_id)
    rows = session.execute(
        select(AuditEvent.actor_id, AuditEvent.actor_name, func.count())
        .where(AuditEvent.project_id == project_id)
        .group_by(AuditEvent.actor_id, AuditEvent.actor_name)
        .order_by(func.count().desc(), AuditEvent.actor_name)
    )
    return [HistoryPerson(actor_id=a, actor_name=n, events=int(c)) for a, n, c in rows]


@router.get("/sheets/{sheet_id}/history", response_model=list[AuditEventOut])
def sheet_history(
    sheet_id: str,
    session: DB,
    entity_id: Optional[str] = None,
    limit: int = 50,
    before: Optional[int] = None,
) -> list[AuditEventOut]:
    sheet = get_or_404(session, Sheet, sheet_id)
    return _query(
        session, sheet.project_id, sheet_id=sheet.id, entity_id=entity_id, entity_type=None, actor=None,
        limit=limit, before=before,
    )


# ------------------------------------------------------------------------ approval

def _check_approver(request: Request) -> None:
    user = audit.request_user(request)
    if user is not None and getattr(user, "role", None) not in approval.APPROVER_ROLES:
        raise Forbidden("Only an estimator or an admin can approve the takeoff.")


@router.post("/projects/{project_id}/approve", response_model=ApproveResult)
def approve_takeoff(project_id: str, request: Request, session: DB, body: Optional[ApproveRequest] = None) -> ApproveResult:
    project = get_or_404(session, Project, project_id)
    _check_approver(request)
    result = approval.approve(session, project, (body or ApproveRequest()).note)
    session.commit()
    return result


@router.delete("/projects/{project_id}/approve", status_code=status.HTTP_204_NO_CONTENT)
def withdraw_approval(project_id: str, request: Request, session: DB) -> Response:
    project = get_or_404(session, Project, project_id)
    _check_approver(request)
    if approval.withdraw(session, project):
        session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
