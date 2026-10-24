"""Notes, specifications and drawing-derived pipe materials (DB side).

* Every page's notes / keyed notes and CSI specification sections are read once during
  analysis (``app.pipeline.notes.read_sheet_text``) and stored on the sheet row
  (``sheets.meta["notes"]`` / ``["specs"]``) by :func:`store_sheet_text`.
* The project's specification material rules are the union of every sheet's rules, with the
  estimator's edits (``ProjectSettings.spec_rule_edits``, by rule key) applied.
* :func:`resolve_takeoff_pipes` gives every auto pipe without an estimator material its
  drawing-derived material (label > specification > catalog default) and the basis, before
  the takeoff is computed; :func:`takeoff_rules` adds those materials to the rule list the
  takeoff uses for stick lengths.
"""
from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Pipe, Project, Sheet
from app.pipeline import materials as mat
from app.schemas import MaterialRule, PipeOut, ProjectSettings, SheetOut
from app.schemas_specs import (
    NoteBlockOut,
    NoteMarkerOut,
    ScheduleFlagOut,
    SheetNotesOut,
    SpecMaterialRuleOut,
    SpecMaterialRulesOut,
    SpecParagraphOut,
    SpecRuleEdit,
    SpecRuleSource,
    SpecRuleUpdate,
    SpecSectionOut,
)
from app.services import project_settings
from app.services.errors import InvalidInput, NotFound
from app.takeoff import catalog

log = logging.getLogger(__name__)


# ------------------------------------------------------------------ storing

def store_sheet_text(sheet: Sheet, data: Optional[dict[str, Any]]) -> None:
    """Save a page's notes and specifications on its sheet row (``read_sheet_text`` output)."""
    if not isinstance(data, dict):
        return
    meta = dict(sheet.meta or {})
    meta["notes"] = data.get("notes") or {"blocks": [], "markers": []}
    meta["specs"] = data.get("specs") or {"sections": [], "rules": [], "unstructured": []}
    sheet.meta = meta


# ------------------------------------------------------------------ material rules

def _spec_sheets(session: Session, project_id: str) -> list[tuple[str, Optional[str], dict[str, Any]]]:
    rows = session.execute(select(Sheet.id, Sheet.sheet_number, Sheet.meta, Sheet.page_index)
                           .where(Sheet.project_id == project_id).order_by(Sheet.document_id, Sheet.page_index))
    out = []
    for sid, number, meta, _ in rows:
        specs = (meta or {}).get("specs") if isinstance(meta, dict) else None
        if isinstance(specs, dict) and (specs.get("rules") or specs.get("sections")):
            out.append((sid, number, specs))
    return out


def _sort_rules(rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Specific first: a location / size-limited rule before a general one of the same system."""
    return sorted(rules, key=lambda r: (r.get("location") is None,
                                        float(r.get("max_size_in", 99.0)) - float(r.get("min_size_in", 0.0))))


def derived_rules(session: Session, project_id: str) -> tuple[list[dict[str, Any]], list[SpecSectionOut], list[str]]:
    rules: list[dict[str, Any]] = []
    sections: list[SpecSectionOut] = []
    unstructured: list[str] = []
    seen: set[str] = set()
    for sid, number, specs in _spec_sheets(session, project_id):
        for r in specs.get("rules") or []:
            if not isinstance(r, dict) or not r.get("key") or r["key"] in seen:
                continue
            seen.add(r["key"])
            rules.append({**r, "sheet_id": sid, "sheet": number or r.get("sheet")})
        for s in specs.get("sections") or []:
            sections.append(_section_out(s, sid, number))
        unstructured += [u for u in specs.get("unstructured") or [] if u not in unstructured]
    return _sort_rules(rules), sections, unstructured


def _section_out(s: dict[str, Any], sheet_id: Optional[str], sheet_number: Optional[str]) -> SpecSectionOut:
    return SpecSectionOut(
        number=str(s.get("number") or ""), title=str(s.get("title") or ""), bbox=_bbox(s.get("bbox")),
        paragraphs=[SpecParagraphOut(number=str(p.get("number") or ""), text=str(p.get("text") or ""),
                                     bbox=_bbox(p.get("bbox"))) for p in s.get("paragraphs") or []],
        sheet_id=sheet_id, sheet_number=sheet_number,
    )


def _bbox(v: Any) -> Optional[tuple[float, float, float, float]]:
    try:
        return (float(v[0]), float(v[1]), float(v[2]), float(v[3])) if v and len(v) == 4 else None
    except (TypeError, ValueError):
        return None


def _edits(settings: ProjectSettings) -> dict[str, SpecRuleEdit]:
    return dict(settings.spec_rule_edits or {})


def _rule_out(r: dict[str, Any], edit: Optional[SpecRuleEdit]) -> SpecMaterialRuleOut:
    derived_name = str(r.get("material") or mat.material_name(str(r.get("material_code") or ""), r.get("system")))
    derived_stick = float(r.get("stick_length_ft") or mat.stick_length_ft(r.get("material_code")) or 20.0)
    edited_material = edit.material if edit and edit.material else None
    material = edited_material or derived_name
    code = mat.material_code(material) or r.get("material_code")
    # An explicit stick length wins; a changed material brings its own (cast iron 10 ft, not
    # the 20 ft PVC the specification named); otherwise the stick as read.
    stick = ((edit.stick_length_ft if edit and edit.stick_length_ft else None)
             or (mat.stick_length_ft(mat.material_code(edited_material)) if edited_material else None)
             or derived_stick)
    return SpecMaterialRuleOut(
        key=str(r["key"]), system=str(r.get("system") or "UNKNOWN"),
        location=r.get("location") if r.get("location") in ("above_grade", "below_grade") else None,
        min_size_in=float(r.get("min_size_in") or 0.0), max_size_in=float(r.get("max_size_in") or 99.0),
        material=material, material_code=code,
        stick_length_ft=stick, enabled=not (edit is not None and edit.enabled is False),
        edited=edit is not None and any(v is not None for v in (edit.material, edit.stick_length_ft, edit.enabled)),
        derived_material=derived_name, derived_stick_length_ft=derived_stick,
        source=SpecRuleSource(
            sheet_id=r.get("sheet_id"), sheet_number=r.get("sheet"), section=str(r.get("section") or ""),
            section_title=str(r.get("section_title") or ""), paragraph=str(r.get("paragraph") or ""),
            text=str(r.get("text") or ""), bbox=_bbox(r.get("bbox")),
            read_by="ai" if r.get("source") == "ai" else "parser",
        ),
    )


def rules_out(session: Session, project: Project) -> SpecMaterialRulesOut:
    rules, sections, unstructured = derived_rules(session, project.id)
    edits = _edits(project_settings.load(project))
    return SpecMaterialRulesOut(rules=[_rule_out(r, edits.get(r["key"])) for r in rules], sections=sections,
                                unstructured=unstructured)


def effective_rules(session: Session, project: Project, settings: Optional[ProjectSettings] = None
                    ) -> list[dict[str, Any]]:
    """Enabled specification rules with the estimator's edits, as dicts for
    :func:`app.pipeline.materials.resolve_material`."""
    rules, _, _ = derived_rules(session, project.id)
    edits = _edits(settings or project_settings.load(project))
    out = []
    for r in rules:
        o = _rule_out(r, edits.get(r["key"]))
        if not o.enabled:
            continue
        out.append({**r, "material": o.material, "material_code": o.material_code,
                    "stick_length_ft": o.stick_length_ft})
    return out


def update_rule(session: Session, project: Project, key: str, body: SpecRuleUpdate) -> SpecMaterialRuleOut:
    rules, _, _ = derived_rules(session, project.id)
    rule = next((r for r in rules if r["key"] == key), None)
    if rule is None:
        raise NotFound("Material rule not found. Re-analyze the specification sheet if it changed.")
    material = body.material.strip() if body.material is not None else None
    if body.material is not None and not material:
        raise InvalidInput("material cannot be empty (reset the rule to go back to the specification)")
    settings = project_settings.load(project)
    edits = _edits(settings)
    cur = edits.get(key) or SpecRuleEdit()
    data = cur.model_dump()
    for name, value in (("material", material), ("stick_length_ft", body.stick_length_ft), ("enabled", body.enabled)):
        if value is not None:
            data[name] = value
    edits[key] = SpecRuleEdit(**data)
    project_settings.save(project, settings.model_copy(update={"spec_rule_edits": edits}))
    return _rule_out(rule, edits[key])


def reset_rule(session: Session, project: Project, key: str) -> Optional[SpecMaterialRuleOut]:
    settings = project_settings.load(project)
    edits = _edits(settings)
    edits.pop(key, None)
    project_settings.save(project, settings.model_copy(update={"spec_rule_edits": edits}))
    rules, _, _ = derived_rules(session, project.id)
    rule = next((r for r in rules if r["key"] == key), None)
    return _rule_out(rule, None) if rule is not None else None


# ------------------------------------------------------------------ takeoff

def _lowest_rank(sheets: Sequence[SheetOut]) -> int:
    ranks = []
    for s in sheets:
        if s.sheet_type not in ("plan", "enlarged_plan"):
            continue
        for title in [s.title, *(v.title for v in s.views if v.kind == "plan")]:
            lv = mat.level_of(title)
            if lv is not None and lv[0] < 99:
                ranks.append(lv[0])
    return min(ranks) if ranks else 1


def resolve_takeoff_pipes(pipes: Sequence[PipeOut], sheets: Sequence[SheetOut], spec_rules: Sequence[dict[str, Any]],
                          settings: ProjectSettings, context_sheets: Optional[Sequence[SheetOut]] = None
                          ) -> list[PipeOut]:
    """Pipes with their drawing-derived material, basis and location filled in (the
    estimator's own material is never replaced). The lowest floor (below grade) is found on
    ``context_sheets`` (every sheet of the project) when given, so a sheet-filtered takeoff
    gives a pipe the same location as the full one."""
    by_id = {s.id: s for s in [*(context_sheets or []), *sheets]}
    lowest = _lowest_rank(context_sheets if context_sheets is not None else sheets)
    base_rules = list(settings.materials) or catalog.default_materials()
    out: list[PipeOut] = []
    for p in pipes:
        sheet = by_id.get(p.sheet_id)
        view_title = next((v.title for v in (sheet.views if sheet else []) if v.id == p.view_id), None)
        if p.location == "below_grade":  # drawn in the legend's below-floor line type
            location = p.location
        else:
            location, _why = mat.pipe_location(p.system, [view_title, sheet.title if sheet else None], lowest)
        if p.material:
            out.append(p.model_copy(update={"location": location, "material_source": "Estimator"}))
            continue
        label_code = mat.parse_label_material(p.material_label) if p.material_label else None
        default = catalog.material_for(p.system, p.size_in, base_rules)
        res = mat.resolve_material(p.system, p.size_in, location, label_code, p.material_label, spec_rules,
                                   default.material if default else None)
        if res is None:
            out.append(p.model_copy(update={"location": location, "material_source": "Default catalog"}))
        else:
            out.append(p.model_copy(update={"material": res.material, "material_source": res.source,
                                            "location": location}))
    return out


def takeoff_rules(settings: ProjectSettings, spec_rules: Sequence[dict[str, Any]],
                  pipes: Sequence[PipeOut]) -> list[MaterialRule]:
    """The takeoff's rule list: the project's (or default) rules first - so they still decide
    pipes without a drawing material - then one rule per drawing-derived material (and per
    estimator-typed material the vocabulary knows) the project does not list, so its stick
    length (no-hub cast iron 10 ft ...) is found by name."""
    rules = list(settings.materials) or catalog.default_materials()
    have = {(r.system.upper(), r.material.casefold()) for r in rules}
    for r in spec_rules:
        key = (str(r["system"]).upper(), str(r["material"]).casefold())
        if key in have:
            continue
        have.add(key)
        rules.append(MaterialRule(system=key[0], min_size_in=float(r.get("min_size_in") or 0.0),
                                  max_size_in=float(r.get("max_size_in") or 99.0), material=str(r["material"]),
                                  stick_length_ft=float(r.get("stick_length_ft") or 20.0)))
    names = {r.material.casefold() for r in rules}
    for p in pipes:  # label-derived (and estimator-typed) materials the rules do not list
        if not p.material or p.material.casefold() in names:
            continue
        key = ((p.system or "UNKNOWN").upper(), p.material.casefold())
        if key in have:
            continue
        have.add(key)
        known = catalog.known_material_rule(p.material, key[0])
        if known is not None:
            rules.append(known)
        elif p.material_source not in ("Estimator", "Default catalog"):
            rules.append(MaterialRule(system=key[0], material=p.material,
                                      stick_length_ft=catalog.DEFAULT_STICK_LENGTH_FT))
    return rules


def prepare_takeoff(session: Session, project: Project, settings: ProjectSettings, pipes: Sequence[PipeOut],
                    sheets: Sequence[SheetOut], *, context_sheets: Optional[Sequence[SheetOut]] = None
                    ) -> tuple[ProjectSettings, list[PipeOut]]:
    """(settings with the takeoff's material rules, pipes with drawing-derived materials).
    ``context_sheets``: every sheet of the project, for a sheet-filtered takeoff (the lowest
    floor is project-wide). Never raises: on any problem the takeoff runs on the stored
    materials as before."""
    try:
        spec_rules = effective_rules(session, project, settings)
        resolved = resolve_takeoff_pipes(pipes, sheets, spec_rules, settings, context_sheets)
        return settings.model_copy(update={"materials": takeoff_rules(settings, spec_rules, resolved)}), resolved
    except Exception:  # noqa: BLE001 - a material lookup must not sink the takeoff
        log.exception("Drawing-derived materials failed for project %s", project.id)
        return settings, list(pipes)


def sheet_pipe_materials(session: Session, sheet: Sheet, pipes: Sequence[PipeOut]) -> list[PipeOut]:
    """The pipes of one sheet with the material the takeoff gives them, for the viewer: the
    same resolution as :func:`prepare_takeoff` (estimator > label > specification > project
    default, the project's sheets as context), done once per request. A pipe left to the
    project default gets that default's name (``material_source`` "Default catalog"), so
    every pipe the rules cover shows what the takeoff will order. ``material_label`` keeps
    the raw label. Never raises: on any problem the pipes come back as stored."""
    if not pipes:
        return list(pipes)
    try:
        from app.services.serializers import sheet_out  # noqa: PLC0415 - serializers imports this lazily

        project = session.get(Project, sheet.project_id)
        if project is None:
            return list(pipes)
        settings = project_settings.load_effective(project)
        context = [sheet_out(s) for s in session.scalars(select(Sheet).where(Sheet.project_id == project.id))]
        own = [s for s in context if s.id == sheet.id] or [sheet_out(sheet)]
        spec_rules = effective_rules(session, project, settings)
        base_rules = list(settings.materials) or catalog.default_materials()
        out: list[PipeOut] = []
        for p in resolve_takeoff_pipes(pipes, own, spec_rules, settings, context):
            if not p.material and p.material_source == "Default catalog":
                default = catalog.material_for(p.system, p.size_in, base_rules)
                p = p.model_copy(update={"material": default.material} if default is not None
                                 else {"material_source": None})
            out.append(p)
        return out
    except Exception:  # noqa: BLE001 - a material lookup must not sink the sheet
        log.exception("Pipe materials failed for sheet %s", sheet.id)
        return list(pipes)


# ------------------------------------------------------------------ notes

def sheet_notes(session: Session, sheet: Sheet) -> SheetNotesOut:
    meta = sheet.meta if isinstance(sheet.meta, dict) else {}
    notes = meta.get("notes") if isinstance(meta.get("notes"), dict) else None
    specs = meta.get("specs") if isinstance(meta.get("specs"), dict) else {}
    blocks: list[NoteBlockOut] = []
    markers: list[NoteMarkerOut] = []
    for b in (notes or {}).get("blocks") or []:
        try:
            blocks.append(NoteBlockOut.model_validate(b))
        except Exception:  # noqa: BLE001 - stored data from an older version
            continue
    for m in (notes or {}).get("markers") or []:
        try:
            mk = NoteMarkerOut.model_validate(m)
        except Exception:  # noqa: BLE001
            continue
        if 0 <= mk.block < len(blocks) and 0 <= mk.item < len(blocks[mk.block].items):
            markers.append(mk)
    flags: list[ScheduleFlagOut] = []
    for p in session.scalars(select(Pipe).where(Pipe.sheet_id == sheet.id)):
        for c in ((p.meta or {}).get("schedule_checks") or []) if isinstance(p.meta, dict) else []:
            try:
                flags.append(ScheduleFlagOut(
                    pipe_id=p.id, fixture_tag=str(c.get("fixture_tag") or ""), fixture_type=str(c.get("fixture_type") or ""),
                    system=str(c.get("system") or ""), schedule_size_in=float(c["schedule_size_in"]),
                    drawn_size_in=c.get("drawn_size_in"), reason=str(c.get("reason") or ""),
                    fixture_bbox=_bbox(c.get("fixture_bbox")),
                    resolved=p.status in ("verified", "edited") or (p.size_in is not None and abs(
                        float(p.size_in) - float(c["schedule_size_in"])) < 1e-6),
                ))
            except (KeyError, TypeError, ValueError):
                continue
    return SheetNotesOut(
        sheet_id=sheet.id, blocks=blocks, markers=markers,
        specifications=[_section_out(s, sheet.id, sheet.sheet_number) for s in specs.get("sections") or []],
        schedule_flags=flags, read=notes is not None,
    )
