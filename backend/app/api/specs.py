"""Notes per sheet, the project's specification sections and drawing-derived material rules."""
from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import DB, get_or_404
from app.models import Project, Sheet
from app.schemas_specs import SheetNotesOut, SpecMaterialRuleOut, SpecMaterialRulesOut, SpecRuleUpdate
from app.services import audit, spec_materials

router = APIRouter(tags=["notes & specifications"])


@router.get("/sheets/{sheet_id}/notes", response_model=SheetNotesOut)
def sheet_notes(sheet_id: str, session: DB) -> SheetNotesOut:
    """General and keyed notes on the sheet (keyed-note markers located on the drawing), its CSI
    specification sections, and the branches flagged against the fixture schedule."""
    return spec_materials.sheet_notes(session, get_or_404(session, Sheet, sheet_id))


@router.get("/projects/{project_id}/material-rules", response_model=SpecMaterialRulesOut)
def material_rules(project_id: str, session: DB) -> SpecMaterialRulesOut:
    """Pipe material rules read from the specification sheets, with their source and the
    estimator's edits; every CSI section found in the project."""
    return spec_materials.rules_out(session, get_or_404(session, Project, project_id))


def _describe(out: SpecMaterialRuleOut) -> str:
    where = {"above_grade": " above grade", "below_grade": " below grade"}.get(out.location or "", "")
    return f"{out.system}{where} ({out.source.section} {out.source.paragraph})".strip()


@router.patch("/projects/{project_id}/material-rules/{key:path}", response_model=SpecMaterialRuleOut)
def update_material_rule(project_id: str, key: str, body: SpecRuleUpdate, session: DB) -> SpecMaterialRuleOut:
    """Change one specification rule's material / stick length, or turn it off."""
    project = get_or_404(session, Project, project_id)
    out = spec_materials.update_rule(session, project, key, body)
    changes = []
    if body.material is not None:
        changes.append(f"material {out.material}")
    if body.stick_length_ft is not None:
        changes.append(f"stick {out.stick_length_ft:g} ft")
    if body.enabled is not None:
        changes.append("on" if out.enabled else "off")
    audit.record(session, project_id=project.id, entity_type="settings", entity_id=project.id, action="update",
                 summary=f"Edited the specification material rule for {_describe(out)}: {', '.join(changes) or 'no change'}",
                 before={"rule": key}, after=body.model_dump(exclude_none=True))
    session.commit()
    return out


@router.delete("/projects/{project_id}/material-rules/{key:path}", response_model=SpecMaterialRuleOut | None)
def reset_material_rule(project_id: str, key: str, session: DB) -> SpecMaterialRuleOut | None:
    """Undo the estimator's edits of one rule (back to what the specification says)."""
    project = get_or_404(session, Project, project_id)
    out = spec_materials.reset_rule(session, project, key)
    audit.record(session, project_id=project.id, entity_type="settings", entity_id=project.id, action="update",
                 summary=f"Reset the specification material rule for {_describe(out) if out else key}",
                 before={"rule": key}, after={"reset": True})
    session.commit()
    return out
