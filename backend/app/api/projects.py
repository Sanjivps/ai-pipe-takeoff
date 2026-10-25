"""Projects, project statistics and project settings.

Deleting a project is for admins only (and for anyone on an install without user accounts): it
removes the drawings, takeoff and the project's own change history. An install-wide history
event (who, when, the project's name and what it held) is kept and listed for admins
(``GET /users/history``).
"""
from __future__ import annotations

from fastapi import APIRouter, Request, Response, status
from sqlalchemy import select

from app import storage
from app.api.deps import DB, get_or_404
from app.auth import Unauthorized, current_user
from app.auth.service import Forbidden, auth_mode
from app.models import Project
from app.schemas import ProjectCreate, ProjectOut, ProjectSettings, ProjectStats, ProjectUpdate
from app.services import approval, history_admin, history_events, project_settings, validation
from app.services.errors import InvalidInput
from app.services.serializers import project_out
from app.services.stats import project_stats

router = APIRouter(tags=["projects"])


#: How each field is named in an error ("Enter a project name.", "Use a shorter client name, …").
_FIELD_WORDS = {"name": ("a project name", "a shorter project name"), "client": ("a client", "a shorter client name"),
                "notes": ("notes", "shorter notes")}


def _clean(value: str | None, field: str, *, required: bool = False, limit: int = 300) -> str | None:
    enter, shorter = _FIELD_WORDS.get(field, (f"a {field}", f"a shorter {field}"))
    v = None if value is None else validation.clean_text(value).strip()
    if not v:
        if required:
            raise InvalidInput(f"Enter {enter}.")
        return None
    if len(v) > limit:
        raise InvalidInput(f"Use {shorter}, up to {limit:,} characters.")
    return v


def _out(session, project: Project) -> ProjectOut:
    facts = approval.takeoff_totals(session, [project])  # one takeoff (cached) for stats and approval
    out = project_out(project, project_stats(session, [project.id], facts)[project.id])
    out.approval = approval.info(session, project, facts=facts.get(project.id))
    return out


@router.get("/projects", response_model=list[ProjectOut])
def list_projects(session: DB) -> list[ProjectOut]:
    projects = list(session.scalars(select(Project).order_by(Project.created_at.desc(), Project.id)))
    facts = approval.takeoff_totals(session, projects)  # one takeoff (cached) per project for both
    stats = project_stats(session, [p.id for p in projects], facts)
    approvals = approval.infos(session, projects, facts)
    out = [project_out(p, stats.get(p.id, ProjectStats())) for p in projects]
    for p in out:
        p.approval = approvals.get(p.id)
    return out


@router.post("/projects", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
def create_project(body: ProjectCreate, session: DB) -> ProjectOut:
    project = Project(
        name=_clean(body.name, "name", required=True),
        client=_clean(body.client, "client"),
        notes=_clean(body.notes, "notes", limit=20_000),
        settings={},
    )
    session.add(project)
    session.flush()
    history_events.record_project_create(session, project)
    session.commit()
    return _out(session, project)


@router.get("/projects/{project_id}", response_model=ProjectOut)
def get_project(project_id: str, session: DB) -> ProjectOut:
    return _out(session, get_or_404(session, Project, project_id))


@router.patch("/projects/{project_id}", response_model=ProjectOut)
def update_project(project_id: str, body: ProjectUpdate, session: DB) -> ProjectOut:
    project = get_or_404(session, Project, project_id)
    data = body.model_dump(exclude_unset=True)
    before = history_events.project_state(project)
    if "name" in data:
        project.name = _clean(data["name"], "name", required=True)
    if "client" in data:
        project.client = _clean(data["client"], "client")
    if "notes" in data:
        project.notes = _clean(data["notes"], "notes", limit=20_000)
    history_events.record_project_update(session, project, before)
    session.commit()
    return _out(session, project)


#: What an estimator (or a viewer) is told when trying to delete a project.
DELETE_ADMINS_ONLY = "Only an admin can delete a project. Ask an admin to delete it."


def _check_can_delete(request: Request) -> None:
    """Admins only once user accounts exist; an install without accounts has one user."""
    user = current_user(request)
    if user is None:
        if auth_mode() == "accounts":
            raise Unauthorized("Sign in as an admin to delete a project.")
        return
    if user.role != "admin":
        raise Forbidden(DELETE_ADMINS_ONLY)


@router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT,
               responses={403: {"description": "Not an admin"}})
def delete_project(project_id: str, request: Request, session: DB) -> Response:
    _check_can_delete(request)
    project = get_or_404(session, Project, project_id)
    history_admin.record_project_delete(session, project, history_admin.project_contents(session, project.id))
    session.delete(project)
    session.commit()
    storage.delete_project_dir(project_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/projects/{project_id}/settings", response_model=ProjectSettings)
def read_settings(project_id: str, session: DB) -> ProjectSettings:
    return project_settings.load_effective(get_or_404(session, Project, project_id))


@router.put("/projects/{project_id}/settings", response_model=ProjectSettings)
def write_settings(project_id: str, body: ProjectSettings, session: DB) -> ProjectSettings:
    project = get_or_404(session, Project, project_id)
    before = history_events.settings_state(project_settings.load_effective(project))
    # The Excel template is managed by /export-template (its file lives on disk): keep the stored one.
    # Specification rule edits are managed by /material-rules (None = keep the stored ones).
    body = body.model_copy(update={"export_template": project_settings.load(project).export_template,
                                   "spec_rule_edits": None})
    project_settings.save(project, body)
    history_events.record_settings(
        session, project, before, history_events.settings_state(project_settings.load_effective(project))
    )
    session.commit()
    return project_settings.load_effective(project)
