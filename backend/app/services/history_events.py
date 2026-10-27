"""History events for sheets, documents, analysis jobs, projects and project settings.

Item edits are recorded by :mod:`app.services.items` and :mod:`app.services.find_similar`,
scale changes by :mod:`app.services.scales`; everything else that changes a project goes
through the helpers here. Like :func:`app.services.audit.record`, none of them ever raise:
a failure to describe or store an event is logged and the estimator's change goes on.
"""
from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import db
from app.models import Document, Fitting, Fixture, Pipe, Project, Sheet
from app.schemas import ProjectSettings, is_stop_message
from app.services import audit
from app.sheet_labels import unnumbered_sheet_label

log = logging.getLogger(__name__)


def _safe(fn):
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception:  # history must never break the change it describes
            log.warning("Could not record history (%s)", fn.__name__, exc_info=True)
            return None

    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


def _humanize(code: Optional[str]) -> str:
    text = (code or "").replace("_", " ").strip() or "unknown"
    return text[:1].upper() + text[1:]


# --------------------------------------------------------------------------- sheets

def sheet_state(sheet: Sheet) -> dict[str, Any]:
    return {
        "sheet_number": sheet.sheet_number,
        "title": sheet.title,
        "discipline": sheet.discipline,
        "sheet_type": sheet.sheet_type,
        "included": bool(sheet.included),
        "reviewed": bool(sheet.reviewed),
    }


def _sheet_clause(key: str, label: str, b: Mapping[str, Any], a: Mapping[str, Any]) -> tuple[str, str]:
    """(full sentence, short clause) for one changed sheet field."""
    new = a.get(key)
    if key == "included":
        return (
            f"Included {label} in the takeoff" if new else f"Excluded {label} from the takeoff",
            "included in the takeoff" if new else "excluded from the takeoff",
        )
    if key == "reviewed":
        return (
            f"Marked {label} as reviewed" if new else f"Marked {label} as not reviewed",
            "marked reviewed" if new else "marked not reviewed",
        )
    if key == "sheet_number":
        if not new:
            return f"Cleared the sheet number of {label}", "sheet number cleared"
        return f"Renumbered {label} to {new}", f"number → {new}"
    if key == "title":
        if not new:
            return f"Cleared the title of {label}", "title cleared"
        return f'Changed the title of {label} to "{new}"', f'title → "{new}"'
    if key == "discipline":
        return f"Changed the discipline of {label} to {_humanize(new)}", f"discipline → {_humanize(new)}"
    if key == "sheet_type":
        return f"Changed the type of {label} to {_humanize(new)}", f"type → {_humanize(new)}"
    return f"Updated {label}", key


@_safe
def record_sheet_update(session: Session, sheet: Sheet, before: Mapping[str, Any]) -> None:
    old, new = audit.diff(before, sheet_state(sheet))
    if not old:
        return
    number = (before.get("sheet_number") or "").strip()
    label = number or unnumbered_sheet_label(sheet.page_index)
    order = ["included", "reviewed", "sheet_number", "title", "discipline", "sheet_type"]
    parts = [_sheet_clause(k, label, before, new) for k in order if k in new]
    summary = parts[0][0] if len(parts) == 1 else f"Updated {label}: {', '.join(p[1] for p in parts)}"
    action = "verify" if set(new) == {"reviewed"} and new["reviewed"] else "update"
    audit.record(
        session, project_id=sheet.project_id, sheet=sheet, entity_type="sheet", entity_id=sheet.id,
        action=action, summary=summary, before=old, after=new,
    )


# ----------------------------------------------------------------------- re-analysis

def _counts(session: Session, sheet_ids: list[str]) -> dict[str, int]:
    if not sheet_ids:
        return {"pipes": 0, "fittings": 0, "fixtures": 0}
    out = {}
    for name, model in (("pipes", Pipe), ("fittings", Fitting), ("fixtures", Fixture)):
        out[name] = int(session.scalar(select(func.count()).select_from(model).where(model.sheet_id.in_(sheet_ids))) or 0)
    return out


def item_counts(sheet_id: str) -> dict[str, int]:
    """Items on a sheet right now (own session: called from a job thread)."""
    try:
        with db.session_scope() as s:
            return _counts(s, [sheet_id])
    except Exception:
        log.warning("Could not count the items of sheet %s", sheet_id, exc_info=True)
        return {}


def _changes(before: Mapping[str, int], after: Mapping[str, int]) -> str:
    """'40 → 42 pipes, 30 fittings and 10 → 9 fixtures'."""
    parts = []
    for key, word in (("pipes", "pipe"), ("fittings", "fitting"), ("fixtures", "fixture")):
        b, a = before.get(key), int(after.get(key, 0))
        if b is None or b == a:
            parts.append(audit.plural(a, word))
        else:
            parts.append(f"{b} → {a} {word}s")
    return audit.join_words(parts)


@_safe
def record_reanalysis(
    sheet_id: str,
    before: Mapping[str, int],
    overrides: Mapping[str, Any],
    keep_reviewed: bool,
    actor: Optional[audit.Actor],
    *,
    failed: Optional[BaseException] = None,
) -> None:
    """One event summarizing a sheet re-analysis (job thread, own session)."""
    with db.session_scope() as s:
        sheet = s.get(Sheet, sheet_id)
        if sheet is None:
            return
        label = audit.sheet_label(sheet)
        after = _counts(s, [sheet_id])
        styles = len(overrides or {})
        if failed is not None:
            summary = f"Re-analysis of {label} did not finish"
        else:
            summary = f"Re-analyzed {label}: {_changes(before, after)}"
            if styles:
                summary += f" after reclassifying {audit.plural(styles, 'line style')}"
            if not keep_reviewed:
                summary += " (reviewed items were replaced too)"
        audit.record(
            s, project_id=sheet.project_id, sheet=sheet, entity_type="sheet", entity_id=sheet.id,
            action="reanalyze", summary=summary, before=dict(before) or None,
            after={**after, "style_overrides": dict(overrides or {}), "keep_reviewed": keep_reviewed,
                   **({"failed": True} if failed is not None else {})},
            actor=actor or audit.UNKNOWN,
        )


# ------------------------------------------------------------------------- documents

#: How the analysis's note on a sheet it ruled out (cover, legend, specs) starts
#: (``app.pipeline.orchestrator.skipped_warning``).
NOT_PIPING_NOTE = "Not analyzed automatically:"


def sheets_phrase(n: int, ready: int, not_piping: int) -> str:
    """How many sheets an analysis read, in the job's closing words: "7 sheets", "7 sheets
    (4 with piping)" when the rest were ruled out on purpose (cover, legend, specs), "4 of 7
    sheets analyzed" when a sheet failed or needs a manual takeoff."""
    if ready == n:
        return audit.plural(n, "sheet")
    if ready + not_piping == n:
        return f"{audit.plural(n, 'sheet')} ({ready} with piping)"
    return f"{ready} of {audit.plural(n, 'sheet')} analyzed"


def _doc_counts(session: Session, document_id: str) -> dict[str, int]:
    rows = list(session.execute(
        select(Sheet.id, Sheet.status, Sheet.warnings).where(Sheet.document_id == document_id)))
    counts = _counts(session, [r[0] for r in rows])
    not_piping = sum(1 for r in rows if r[1] == "skipped"
                     and any(str(w).startswith(NOT_PIPING_NOTE) for w in (r[2] or [])))
    return {"sheets": len(rows), "analyzed": sum(1 for r in rows if r[1] == "ready"), "not_piping": not_piping,
            **counts}


@_safe
def record_upload(session: Session, doc: Document, *, duplicate: bool = False) -> None:
    summary = f"Uploaded {doc.filename} ({audit.plural(int(doc.page_count or 0), 'sheet')})"
    if duplicate:
        summary += ", although the same file was already in the project"
    audit.record(
        session, project_id=doc.project_id, entity_type="document", entity_id=doc.id, action="upload",
        summary=summary, after={"filename": doc.filename, "pages": doc.page_count, "size_bytes": doc.size_bytes},
    )


@_safe
def record_document_retry(session: Session, doc: Document) -> None:
    audit.record(
        session, project_id=doc.project_id, entity_type="document", entity_id=doc.id, action="reanalyze",
        summary=f"Started the analysis of {doc.filename} again", before={"error": doc.error} if doc.error else None,
    )


def document_snapshot(session: Session, doc: Document) -> dict[str, Any]:
    try:
        return {"filename": doc.filename, "pages": doc.page_count, **_doc_counts(session, doc.id)}
    except Exception:
        log.warning("Could not describe document %s", doc.id, exc_info=True)
        return {"filename": doc.filename}


@_safe
def record_document_delete(session: Session, project_id: str, document_id: str, snapshot: Mapping[str, Any]) -> None:
    sheets = int(snapshot.get("sheets") or 0)
    items = audit.counts_phrase({
        "pipe": int(snapshot.get("pipes") or 0),
        "fitting": int(snapshot.get("fittings") or 0),
        "fixture": int(snapshot.get("fixtures") or 0),
    })
    summary = f"Deleted {snapshot.get('filename') or 'a file'}"
    if sheets:
        summary += f" and its {audit.plural(sheets, 'sheet')}" + (f" ({items})" if items else "")
    audit.record(
        session, project_id=project_id, entity_type="document", entity_id=document_id, action="delete",
        summary=summary, before=dict(snapshot),
    )


def _takeoff_phrase(session: Session, doc: Document, raw: Mapping[str, int]) -> str:
    """"1,445 LF of pipe, 124 fittings and 47 fixtures": what the project's takeoff counts on
    the set's sheets, the figures of the job's closing message and the project header (the raw
    detections stay in the event's ``after``)."""
    pipe_ft, fittings, fixtures = 0.0, int(raw.get("fittings") or 0), int(raw.get("fixtures") or 0)
    try:
        from app.services import approval  # noqa: PLC0415 - approval builds the takeoff

        project = session.get(Project, doc.project_id)
        if project is not None:
            ids = list(session.scalars(select(Sheet.id).where(Sheet.document_id == doc.id)))
            pipe_ft, fittings, fixtures = approval.counted_items(session, project, ids)
    except Exception:  # noqa: BLE001 - the event must still be recorded
        log.warning("Could not total the takeoff for the analysis event", exc_info=True)
    return (f"{round(pipe_ft):,} LF of pipe, {fittings:,} fitting{'' if fittings == 1 else 's'} and "
            f"{fixtures:,} fixture{'' if fixtures == 1 else 's'}")


@_safe
def record_document_analysis(document_id: str, *, failed: Optional[BaseException] = None) -> None:
    """One 'System' event when the automatic analysis of an upload ends (job thread)."""
    with db.session_scope() as s:
        doc = s.get(Document, document_id)
        if doc is None:
            return  # deleted while it was analyzed
        c = _doc_counts(s, document_id)
        if failed is None and doc.status == "error":
            failed = RuntimeError(doc.error or "analysis failed")
        if failed is not None and is_stop_message(doc.error or str(failed)):
            summary = f"The analysis of {doc.filename} was stopped"
        elif failed is not None:
            summary = f"The analysis of {doc.filename} did not finish"
        else:
            summary = f"Analyzed {doc.filename}: {sheets_phrase(c['sheets'], c['analyzed'], c['not_piping'])}"
            if c["pipes"] or c["fittings"] or c["fixtures"]:
                summary += ", " + _takeoff_phrase(s, doc, c)
            else:
                summary += ", no takeoff items found"
        audit.record(
            s, project_id=doc.project_id, entity_type="document", entity_id=doc.id, action="analyze",
            summary=summary, after={**c, **({"failed": True} if failed is not None else {})}, actor=audit.SYSTEM,
        )


# -------------------------------------------------------------------------- projects

def project_state(project: Project) -> dict[str, Any]:
    return {"name": project.name, "client": project.client, "notes": project.notes}


@_safe
def record_project_create(session: Session, project: Project) -> None:
    audit.record(
        session, project_id=project.id, entity_type="project", entity_id=project.id, action="create",
        summary=f'Created the project "{project.name}"', after=project_state(project),
    )


@_safe
def record_project_update(session: Session, project: Project, before: Mapping[str, Any]) -> None:
    old, new = audit.diff(before, project_state(project))
    if not old:
        return
    parts = []
    if "name" in new:
        parts.append((f'Renamed the project to "{new["name"]}"', f'name → "{new["name"]}"'))
    if "client" in new:
        parts.append(
            (f'Changed the client to "{new["client"]}"', f'client → "{new["client"]}"') if new["client"]
            else ("Cleared the client", "client cleared")
        )
    if "notes" in new:
        parts.append(("Edited the project notes", "notes edited"))
    summary = parts[0][0] if len(parts) == 1 else "Updated the project: " + ", ".join(p[1] for p in parts)
    audit.record(
        session, project_id=project.id, entity_type="project", entity_id=project.id, action="update",
        summary=summary, before=old, after=new,
    )


def settings_state(s: ProjectSettings) -> dict[str, Any]:
    return s.model_dump(mode="json")


def _pct(v: Any) -> str:
    return f"{float(v):g}%"


def _ft(v: Any) -> str:
    return f"{float(v):g} ft"


#: Settings › Vertical pipe › Single-storey heights, as the page labels them.
_HEIGHT_FIELDS = (
    ("piping_elevation_ft", "overhead piping"),
    ("roof_deck_ft", "roof deck"),
    ("below_slab_ft", "below the slab"),
    ("vtr_above_roof_ft", "vent above the roof"),
    ("drop_end_ft", "drop to no fixture"),
)
_ROUGH_IN_FIELDS = (("supply_ft", "supply"), ("drain_ft", "drain"), ("rim_ft", "rim"))


def _height(v: Any, default: Optional[float] = None) -> str:
    if v is None:
        return f"{default:g} ft (default)" if default is not None else "default"
    return _ft(v)


def _heights_changes(old: Any, new: Any) -> list[str]:
    """'overhead piping 10 ft (default) → 12 ft', one per changed height or rough-in value."""
    from app.takeoff.vertical_drops import DEFAULTS  # noqa: PLC0415 - keep the takeoff out of the import graph

    b = old if isinstance(old, Mapping) else {}
    a = new if isinstance(new, Mapping) else {}
    out: list[str] = []
    for key, label in _HEIGHT_FIELDS:
        if b.get(key) != a.get(key):
            out.append(f"{label} {_height(b.get(key), DEFAULTS.get(key))} → {_height(a.get(key), DEFAULTS.get(key))}")

    def rows(v: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
        return {r["fixture_type"]: r for r in (v.get("rough_in") or []) if isinstance(r, Mapping) and r.get("fixture_type")}

    rb, ra = rows(b), rows(a)
    for ftype in list(dict.fromkeys([*rb, *ra])):
        r0, r1 = rb.get(ftype) or {}, ra.get(ftype) or {}
        name = audit.fixture_type_name(ftype)
        for key, label in _ROUGH_IN_FIELDS:
            if r0.get(key) != r1.get(key):
                out.append(f"{name} {label} {_height(r0.get(key))} → {_height(r1.get(key))}")
    return out


@_safe
def record_settings(session: Session, project: Project, before: Mapping[str, Any], after: Mapping[str, Any]) -> None:
    old, new = audit.diff(before, after)
    if not old:
        return
    parts: list[tuple[str, str]] = []
    if "waste_factor_pct" in new:
        b, a = _pct(old["waste_factor_pct"]), _pct(new["waste_factor_pct"])
        parts.append((f"Changed the waste factor from {b} to {a}", f"waste factor {b} → {a}"))
    if "include_existing" in new:
        on = bool(new["include_existing"])
        parts.append((
            "Included existing work in the takeoff" if on else "Left existing work out of the takeoff",
            "existing work included" if on else "existing work left out",
        ))
    if "hanger_spacing_ft" in new:
        a = float(new["hanger_spacing_ft"] or 0)
        if a <= 0:
            parts.append(("Turned off hanger counts", "hangers off"))
        else:
            b = _ft(old["hanger_spacing_ft"]) if float(old["hanger_spacing_ft"] or 0) > 0 else "off"
            parts.append((f"Changed the hanger spacing from {b} to {_ft(a)}", f"hanger spacing {b} → {_ft(a)}"))
    if "hanger_rules" in new:
        parts.append(("Edited the hanger spacing per material", "hanger spacing per material edited"))
    if "hangers_below_slab" in new:
        on = bool(new["hangers_below_slab"])
        parts.append(("Counted hangers on pipe below the slab" if on else "Left hangers off pipe below the slab",
                      "hangers below the slab" if on else "no hangers below the slab"))
    if "use_llm" in new:
        on = bool(new["use_llm"])
        parts.append(("Turned on the AI assists" if on else "Turned off the AI assists",
                      "AI assists on" if on else "AI assists off"))
    if "materials" in new:
        parts.append(("Edited the pipe material list", "pipe materials edited"))
    if "fitting_unit_cost" in new or "fixture_unit_cost" in new:
        parts.append(("Edited the unit prices", "unit prices edited"))
    if "show_pricing" in new:
        on = bool(new["show_pricing"])
        parts.append(("Turned on pricing in the takeoff" if on else "Turned off pricing in the takeoff",
                      "pricing on" if on else "pricing off"))
    if "export_template" in new:
        parts.append(("Changed the Excel export template", "export template changed"))
    if "style_overrides" in new:
        parts.append(("Changed the project’s line style classifications", "line style classifications changed"))
    if "vertical_heights" in new:
        changes = _heights_changes(old.get("vertical_heights"), new.get("vertical_heights"))
        if changes:
            parts.append((f"Changed the single-storey heights: {', '.join(changes)}",
                          f"single-storey heights ({'; '.join(changes)})"))
    if "levels" in new:
        parts.append(("Edited the floor elevations", "floor elevations edited"))
    if "typical_floor_height_ft" in new:
        b = _ft(old["typical_floor_height_ft"]) if old.get("typical_floor_height_ft") else "not set"
        if new["typical_floor_height_ft"]:
            a = _ft(new["typical_floor_height_ft"])
            parts.append((f"Changed the typical floor height from {b} to {a}", f"typical floor height {b} → {a}"))
        else:
            parts.append(("Cleared the typical floor height", "typical floor height cleared"))
    if "couplings" in new:
        on = bool(new["couplings"])
        parts.append(("Turned on coupling counts" if on else "Turned off coupling counts",
                      "couplings on" if on else "couplings off"))
    if "coupling_rules" in new:
        parts.append(("Edited the coupling rules", "coupling rules edited"))
    if not parts:
        parts.append(("Changed the project settings", "settings changed"))
    summary = parts[0][0] if len(parts) == 1 else "Changed the project settings: " + ", ".join(p[1] for p in parts)
    audit.record(
        session, project_id=project.id, entity_type="settings", entity_id=project.id, action="update",
        summary=summary, before=old, after=new,
    )
