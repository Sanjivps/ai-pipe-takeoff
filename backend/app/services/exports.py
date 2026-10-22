"""Exports with source references, the approval stamp and the client Excel template.

* :func:`export_csv` — takeoff lines (or, with ``detail="items"``, every counted drawing
  item with its sheet and location), with ``# ...`` header lines naming the project and the
  approval state.
* :func:`export_xlsx` — the formatted workbook plus an "Items" tab (source references); with
  ``template=True`` the project's client template filled in instead.
* Template management: :func:`upload_template`, :func:`describe_template`,
  :func:`update_template`, :func:`delete_template`. The file is stored at
  ``$DATA_DIR/projects/{project_id}/export_template.xlsx``; its mapping is
  ``ProjectSettings.export_template``.

Pricing follows ``ProjectSettings.show_pricing`` (off by default: no cost columns at all).
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import UploadFile
from openpyxl import Workbook
from openpyxl.utils import get_column_letter
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import storage
from app.models import Project
from app.schemas import ProjectSettings, Takeoff
from app.schemas_exports import (
    ALL_CATEGORIES,
    ExportTemplate,
    ExportTemplateInfo,
    ExportTemplateSource,
    ExportTemplateUpdate,
    TemplateColumn,
    column_index,
    template_fields,
)
from app.services import history_admin, project_settings
from app.services import takeoff as takeoff_service
from app.services.errors import InvalidInput, NotFound, ServiceError
from app.takeoff import export, export_items, export_template
from app.takeoff.report import approval_stamp

log = logging.getLogger(__name__)

TEMPLATE_FILE = "export_template.xlsx"
_CHUNK = 1024 * 1024
_ALLOWED_SUFFIXES = (".xlsx", ".xltx", ".xlsm", ".xls")  # .xlsm / .xls get a clear refusal from the loader

CsvDetail = Literal["lines", "items"]


class PayloadTooLarge(ServiceError):
    status_code = 413


class UnsupportedMedia(ServiceError):
    status_code = 415


# ------------------------------------------------------------------ approval

def attach_approval(session: Session, project: Project, t: Takeoff, include_existing: Optional[bool],
                    sheet_ids: Optional[list[str]]) -> Takeoff:
    """``t`` with ``approval`` filled in (the takeoff route does the same) when the approval
    service is available; a takeoff that already carries one is returned as is."""
    if getattr(t, "approval", None) is not None or "approval" not in type(t).model_fields:
        return t
    try:
        from app.services import approval as approval_service
    except ImportError:  # pragma: no cover - approval feature not installed
        return t
    try:
        same = approval_service.is_default_request(include_existing, sheet_ids, project)
        info = approval_service.info(session, project,
                                     current_hash=approval_service.effective_hash(session, project, t) if same else None,
                                     takeoff=t if same else None)
    except Exception:  # never fail an export over the stamp
        log.exception("export: could not read the approval of project %s", project.id)
        return t
    return t.model_copy(update={"approval": info})


def csv_comment_lines(t: Takeoff, project_name: str) -> list[str]:
    stamp = approval_stamp(getattr(t, "approval", None))
    lines = [f"{project_name} — piping takeoff, generated {export._date_text(t.generated_at)}", f"Status: {stamp.text}"]
    if stamp.note:
        lines.append(f"Approval note: {stamp.note}")
    return lines


def _effective_existing(project: Project, include_existing: Optional[bool]) -> bool:
    return include_existing if include_existing is not None else project_settings.load_effective(project).include_existing


def _build(session: Session, project: Project, include_existing: Optional[bool], sheet_ids: Optional[list[str]]):
    t, items = takeoff_service.build(session, project, include_existing, sheet_ids)
    return attach_approval(session, project, t, include_existing, sheet_ids), items


def _item_rows(project: Project, t: Takeoff, items: Any, include_existing: Optional[bool],
               settings: ProjectSettings) -> list[export_items.ItemRow]:
    return export_items.item_rows(
        t, items.sheets, items.pipes, items.fittings, items.fixtures, settings,
        include_existing=_effective_existing(project, include_existing), filenames=items.filenames,
    )


# ------------------------------------------------------------------ exports

def export_csv(session: Session, project: Project, include_existing: Optional[bool], sheet_ids: Optional[list[str]],
               detail: CsvDetail = "lines", comments: bool = True) -> bytes:
    settings = project_settings.load_effective(project)
    t, items = _build(session, project, include_existing, sheet_ids)
    comment_lines = csv_comment_lines(t, project.name) if comments else []
    if detail == "items":
        return export_items.items_csv(_item_rows(project, t, items, include_existing, settings), comment_lines)
    return export.to_csv(t, pricing=settings.show_pricing, comment_lines=comment_lines)


def export_xlsx(session: Session, project: Project, include_existing: Optional[bool], sheet_ids: Optional[list[str]],
                template: bool = False) -> bytes:
    settings = project_settings.load_effective(project)
    t, items = _build(session, project, include_existing, sheet_ids)
    rows = _item_rows(project, t, items, include_existing, settings)
    if template:
        return _fill_template(project, settings, t, rows)
    return export.to_xlsx(t, project.name, items.sheets, items.filenames, pricing=settings.show_pricing,
                          item_rows=rows)


# ------------------------------------------------------------------ template files

def template_path(project_id: str) -> Path:
    return storage.project_dir(project_id) / TEMPLATE_FILE


def _stored(project: Project) -> tuple[ProjectSettings, ExportTemplate, bytes]:
    settings = project_settings.load(project)
    tpl = settings.export_template
    path = template_path(project.id)
    if tpl is None:
        raise NotFound("No Excel template is set for this project. Upload one in Settings.")
    if not path.is_file():
        raise NotFound("The Excel template file is missing from the server. Upload it again in Settings.")
    return settings, tpl, path.read_bytes()


def _save_mapping(project: Project, settings: ProjectSettings, tpl: Optional[ExportTemplate]) -> None:
    project_settings.save(project, settings.model_copy(update={"export_template": tpl}))


def _receive(upload: UploadFile) -> bytes:
    name = (upload.filename or "").lower()
    if name and not name.endswith(_ALLOWED_SUFFIXES):
        raise UnsupportedMedia("Upload the template as an Excel workbook (.xlsx).")
    chunks, size = [], 0
    while chunk := upload.file.read(_CHUNK):
        size += len(chunk)
        if size > export_template.MAX_TEMPLATE_BYTES:
            raise PayloadTooLarge(f"The template is larger than {export_template.MAX_TEMPLATE_BYTES // (1024 * 1024)} MB.")
        chunks.append(chunk)
    if size == 0:
        raise InvalidInput("The uploaded file is empty.")
    return b"".join(chunks)


def _template_error(exc: export_template.TemplateError) -> InvalidInput:
    return InvalidInput(str(exc))


def upload_template(session: Session, project: Project, upload: UploadFile) -> ExportTemplateInfo:
    """Store a client template and detect where the takeoff goes. Replaces any earlier one."""
    data = _receive(upload)
    try:
        wb, _ = export_template.load_template(data)
    except export_template.TemplateError as exc:
        raise _template_error(exc) from exc
    layout = export_template.detect_layout(wb)
    if layout is None:  # nothing recognizable: point at the first sheet, the estimator maps it
        ws = wb.worksheets[0]
        layout = export_template.Layout(ws.title, 1, 2, {})
    tpl = ExportTemplate(
        filename=storage.safe_filename(upload.filename, "template.xlsx"),
        sheet=layout.sheet,
        header_row=layout.header_row,
        start_row=layout.start_row,
        columns=layout.letters(),
        uploaded_at=datetime.now(timezone.utc),
    )
    path = template_path(project.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    settings = project_settings.load(project)
    _save_mapping(project, settings, tpl)
    history_admin.record_template_upload(session, project.id, settings.export_template, tpl)
    session.flush()
    return _describe(session, project, tpl, data)


def _write_template(project_id: str, data: bytes) -> None:
    path = template_path(project_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def template_sources(session: Session, project: Project) -> list[ExportTemplateSource]:
    """Other projects with an Excel template on file, most recently updated first: a company
    uses one form, so the next project can reuse it instead of uploading it again."""
    out: list[ExportTemplateSource] = []
    for other in session.scalars(select(Project).order_by(Project.updated_at.desc())):
        if other.id == project.id:
            continue
        tpl = project_settings.load(other).export_template
        if tpl is not None and template_path(other.id).is_file():
            out.append(ExportTemplateSource(project_id=other.id, project_name=other.name, filename=tpl.filename,
                                            uploaded_at=tpl.uploaded_at))
    return out


def copy_template(session: Session, project: Project, source: Project) -> ExportTemplateInfo:
    """Use another project's template file and column mapping. Replaces any earlier one."""
    if source.id == project.id:
        raise InvalidInput("That’s this project’s own template. Pick a template from another project.")
    if project_settings.load(source).export_template is None:
        raise NotFound(f"“{source.name}” has no Excel template. Upload one in its Settings.")
    _, source_tpl, data = _stored(source)
    tpl = source_tpl.model_copy(update={"uploaded_at": datetime.now(timezone.utc)})
    _write_template(project.id, data)
    settings = project_settings.load(project)
    _save_mapping(project, settings, tpl)
    history_admin.record_template_upload(session, project.id, settings.export_template, tpl, source=source.name)
    session.flush()
    return _describe(session, project, tpl, data)


def describe_template(session: Session, project: Project) -> ExportTemplateInfo:
    _, tpl, data = _stored(project)
    return _describe(session, project, tpl, data)


def update_template(session: Session, project: Project, body: ExportTemplateUpdate) -> ExportTemplateInfo:
    settings, tpl, data = _stored(project)
    previous = tpl
    try:
        wb, _ = export_template.load_template(data)
    except export_template.TemplateError as exc:
        raise _template_error(exc) from exc
    changes = body.model_dump(exclude_unset=True)
    sheet = tpl.sheet
    if changes.get("sheet") is not None:
        try:
            sheet = export_template.worksheet(wb, changes["sheet"]).title
        except export_template.TemplateError as exc:
            raise _template_error(exc) from exc
    header_row = changes.get("header_row") or tpl.header_row
    relocated = sheet != tpl.sheet or header_row != tpl.header_row
    ws = export_template.worksheet(wb, sheet)
    if changes.get("columns") is not None:
        columns = _check_columns(changes["columns"])
    elif relocated:
        detected = export_template.detect_columns(export_template.header_cells(ws, header_row))
        columns = {f: get_column_letter(c) for f, c in detected.items()}
    else:
        columns = dict(tpl.columns)
    if changes.get("start_row") is not None:
        start_row = changes["start_row"]
    elif relocated:
        start_row = export_template.first_data_row(ws, header_row, (column_index(v) for v in columns.values()))
    else:
        start_row = tpl.start_row
    if start_row <= header_row:
        raise InvalidInput("The first data row must be below the header row.")
    categories = changes.get("categories")
    if categories is not None and not categories:
        raise InvalidInput("Choose at least one kind of line to write (pipe, fittings, fixtures or hangers).")
    tpl = tpl.model_copy(update={
        "sheet": sheet,
        "header_row": header_row,
        "start_row": start_row,
        "columns": columns,
        "categories": [c for c in ALL_CATEGORIES if c in categories] if categories is not None else tpl.categories,
        "add_items_sheet": changes["add_items_sheet"] if changes.get("add_items_sheet") is not None
        else tpl.add_items_sheet,
    })
    _save_mapping(project, settings, tpl)
    history_admin.record_template_update(session, project.id, previous, tpl)
    session.flush()
    return _describe(session, project, tpl, data, wb)


def _check_columns(raw: dict[str, str]) -> dict[str, str]:
    from app.schemas_exports import TEMPLATE_FIELDS

    out: dict[str, str] = {}
    used: dict[str, str] = {}
    for fld, letter in raw.items():
        if fld not in TEMPLATE_FIELDS:
            raise InvalidInput(f"Unknown takeoff field “{fld}”.")
        if letter is None or not str(letter).strip():
            continue
        letter = str(letter).strip().upper()
        if not column_index(letter):
            raise InvalidInput(f"“{letter}” is not an Excel column (use letters such as A, B … AA).")
        if letter in used:
            raise InvalidInput(f"Column {letter} is matched to two fields. Give each field its own column.")
        used[letter] = fld
        out[fld] = letter
    return out


def delete_template(session: Session, project: Project) -> None:
    settings = project_settings.load(project)
    path = template_path(project.id)
    if settings.export_template is None and not path.exists():
        raise NotFound("No Excel template is set for this project.")
    try:
        path.unlink(missing_ok=True)
    except OSError:  # pragma: no cover - file locked; the mapping is removed anyway
        log.warning("Could not delete %s", path)
    _save_mapping(project, settings, None)
    history_admin.record_template_delete(session, project.id, settings.export_template)
    session.flush()


def _describe(session: Session, project: Project, tpl: ExportTemplate, data: bytes,
              wb: Optional[Workbook] = None) -> ExportTemplateInfo:
    notes: list[str] = []
    if wb is None:
        try:
            wb, notes = export_template.load_template(data)
        except export_template.TemplateError as exc:
            raise _template_error(exc) from exc
    else:
        try:
            notes = export_template.package_warnings(data)
        except export_template.TemplateError:
            notes = []
    try:
        ws = export_template.worksheet(wb, tpl.sheet)
    except export_template.TemplateError:
        ws = wb.worksheets[0]
        tpl = tpl.model_copy(update={"sheet": ws.title})
    headers = export_template.header_cells(ws, tpl.header_row)
    by_letter = {letter: fld for fld, letter in tpl.columns.items()}
    letters = sorted({get_column_letter(c) for c in headers} | set(by_letter), key=column_index)
    columns = [
        TemplateColumn(column=letter, header=headers.get(column_index(letter), ""), field=by_letter.get(letter))
        for letter in letters
    ]
    span = [column_index(c.column) for c in columns] or [1]
    footer, available = export_template.data_block(ws, tpl.start_row, (min(span), max(span)))
    t, _ = _build(session, project, None, None)
    lines = export_template.template_lines(t, tpl)
    if not tpl.columns:
        notes.insert(0, "No column is matched yet. Pick the template column for each takeoff field you want filled.")
    elif "description" not in tpl.columns:
        notes.insert(0, "No column is matched to Description, so the exported rows won’t say what each line is.")
    if "quantity" not in tpl.columns and "quantity_with_waste" not in tpl.columns:
        notes.insert(0, "No column is matched to a quantity.")
    if not headers:
        notes.append(f"Row {tpl.header_row} of {ws.title} has no column headers. Check the header row.")
    return ExportTemplateInfo(
        template=tpl,
        sheets=[s.title for s in wb.worksheets],
        columns=columns,
        fields=template_fields(),
        rows_available=available,
        footer_row=footer,
        line_count=len(lines),
        preview=export_template.preview_rows(t, tpl, headers),
        warnings=list(dict.fromkeys(notes)),
    )


def _fill_template(project: Project, settings: ProjectSettings, t: Takeoff,
                   rows: list[export_items.ItemRow]) -> bytes:
    path = template_path(project.id)
    tpl = settings.export_template
    if tpl is None:
        raise NotFound("No Excel template is set for this project. Upload one in Settings.")
    if not path.is_file():
        raise NotFound("The Excel template file is missing from the server. Upload it again in Settings.")
    stamp = approval_stamp(getattr(t, "approval", None))
    ctx = export_template.FillContext(
        project_name=project.name,
        client=project.client,
        status=stamp.text,
        approved_by=stamp.approved_by,
        approved_on=stamp.date_text,
        when=t.generated_at,
    )

    def add_items(wb: Workbook) -> None:
        if tpl.add_items_sheet:
            export.add_items_tab(wb, rows, title=export_template.unique_sheet_title(wb, "Takeoff Items"))

    try:
        return export_template.fill_template(path.read_bytes(), tpl, t, ctx, extra_sheets=add_items)
    except export_template.TemplateError as exc:
        raise _template_error(exc) from exc
