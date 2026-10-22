"""API models for the export upgrades: client Excel templates and per-item source references.

``ExportTemplate`` is stored on ``ProjectSettings.export_template``; the template file itself
lives at ``$DATA_DIR/projects/{project_id}/export_template.xlsx`` (see
``app.services.exports``). It is managed only through ``/projects/{pid}/export-template``:
``PUT /projects/{pid}/settings`` keeps whatever template is stored.

This module must not import ``app.schemas`` (``app.schemas`` imports it).
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal, Optional, Union, get_args

from pydantic import BaseModel, Field, field_validator

#: Our takeoff-line fields a template column can be filled with.
TemplateField = Literal[
    "line_no",
    "category",
    "description",
    "system",
    "system_name",
    "size_label",
    "size2_label",
    "material",
    "item_type",
    "quantity",
    "unit",
    "quantity_with_waste",
    "sticks",
    "existing",
    "sheets",
    "tag",
    "notes",
]
TEMPLATE_FIELDS: tuple[str, ...] = get_args(TemplateField)

#: Field -> (label, what is written), shown in the mapping table.
TEMPLATE_FIELD_INFO: dict[str, tuple[str, str]] = {
    "line_no": ("Line number", "1, 2, 3 … in takeoff order"),
    "category": ("Category", "Pipe, Fitting, Fixture or Hanger"),
    "description": ("Description", 'e.g. 4" PVC DWV Sch 40 — Sanitary / Waste'),
    "system": ("System code", "e.g. SAN, VENT, CW"),
    "system_name": ("System", "e.g. Sanitary / Waste"),
    "size_label": ("Size", 'e.g. 4"'),
    "size2_label": ("Second size", 'Branch or reduced size of a fitting, e.g. 2"'),
    "material": ("Material", "e.g. PVC DWV Sch 40"),
    "item_type": ("Item type", "Fitting or fixture type code, e.g. tee, water_closet"),
    "quantity": ("Quantity", "LF for pipe (before waste), EA for the rest"),
    "unit": ("Unit", "LF or EA"),
    "quantity_with_waste": ("Quantity with waste", "Pipe LF plus the waste factor"),
    "sticks": ("Sticks", "Full pipe lengths to order"),
    "existing": ("Existing", "Yes for existing work"),
    "sheets": ("Sheets", "Sheets the quantity comes from, e.g. P1.0, P1.1"),
    "tag": ("Tag", "Fixture plan tag, e.g. WC-1"),
    "notes": ("Notes", "Existing work and source sheets in words"),
}

TakeoffCategory = Literal["pipe", "fitting", "fixture", "hanger"]
ALL_CATEGORIES: tuple[str, ...] = get_args(TakeoffCategory)

_COLUMN_RE = re.compile(r"^[A-Z]{1,3}$")


def column_index(letter: str) -> int:
    """'A' -> 1, 'AA' -> 27 (0 for anything that is not a column letter)."""
    letter = (letter or "").strip().upper()
    if not _COLUMN_RE.match(letter):
        return 0
    n = 0
    for ch in letter:
        n = n * 26 + (ord(ch) - 64)
    return n if n <= 16384 else 0


class ExportTemplate(BaseModel):
    """Where and how the takeoff is written into the project's client Excel template."""

    filename: str  # name the template was uploaded as (display only)
    sheet: str  # worksheet the takeoff rows go to
    header_row: int = Field(ge=1)  # row holding the column headers
    start_row: int = Field(ge=2)  # first data row; its style is copied to rows added below it
    columns: dict[str, str] = Field(default_factory=dict)  # our field -> template column letter
    categories: list[TakeoffCategory] = Field(default_factory=lambda: list(ALL_CATEGORIES))
    add_items_sheet: bool = True  # append a "Takeoff Items" tab with the source of every quantity
    uploaded_at: Optional[datetime] = None

    @field_validator("columns", mode="before")
    @classmethod
    def _known_columns(cls, value: Any) -> Any:
        """Unknown fields or junk letters (stale stored settings) are dropped, never fatal:
        a bad template mapping must not make the project's other settings unreadable."""
        if not isinstance(value, dict):
            return {}
        out: dict[str, str] = {}
        for key, letter in value.items():
            if key in TEMPLATE_FIELDS and isinstance(letter, str) and column_index(letter):
                out[key] = letter.strip().upper()
        return out


class ExportTemplateUpdate(BaseModel):
    """Change the mapping. A new ``sheet`` or ``header_row`` without ``columns`` re-detects the
    columns from that header row (and ``start_row`` defaults to the row below it)."""

    sheet: Optional[str] = None
    header_row: Optional[int] = Field(default=None, ge=1)
    start_row: Optional[int] = Field(default=None, ge=2)
    columns: Optional[dict[str, str]] = None
    categories: Optional[list[TakeoffCategory]] = None
    add_items_sheet: Optional[bool] = None


class TemplateColumn(BaseModel):
    """One column of the template's header row."""

    column: str  # letter
    header: str  # header text ("" when the cell is blank)
    field: Optional[str] = None  # our field written to it


class TemplateFieldInfo(BaseModel):
    key: str
    label: str
    description: str


PreviewValue = Union[str, float, int, None]


class ExportTemplateInfo(BaseModel):
    """``GET /projects/{pid}/export-template``: the stored mapping plus what it will produce."""

    template: ExportTemplate
    sheets: list[str]  # worksheet names, in workbook order
    columns: list[TemplateColumn]  # header row of the target sheet, plus any mapped column
    fields: list[TemplateFieldInfo]
    rows_available: Optional[int] = None  # data rows before the template's totals / footer (None = no limit)
    footer_row: Optional[int] = None  # first row below the data block (totals, notes), if any
    line_count: int = 0  # takeoff lines that will be written
    preview: list[dict[str, PreviewValue]] = Field(default_factory=list)  # first rows: column letter -> value
    warnings: list[str] = Field(default_factory=list)  # plain sentences about what may not carry over


class ExportTemplateSource(BaseModel):
    """Another project's Excel template, offered to reuse (``GET …/export-template/sources``)."""

    project_id: str
    project_name: str
    filename: str
    uploaded_at: Optional[datetime] = None


class ExportTemplateCopy(BaseModel):
    """``POST /projects/{pid}/export-template/copy``: use another project's template and mapping."""

    source_project_id: str = Field(min_length=1)


def template_fields() -> list[TemplateFieldInfo]:
    return [TemplateFieldInfo(key=k, label=v[0], description=v[1]) for k, v in TEMPLATE_FIELD_INFO.items()]
