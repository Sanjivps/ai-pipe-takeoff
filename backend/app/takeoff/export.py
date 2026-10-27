"""Takeoff exports: CSV, a formatted Excel workbook and a marked-up drawing PDF.

All three are pure functions returning ``bytes``; the API layer only sets the
download headers.

* :func:`to_csv` — one row per :class:`~app.schemas.TakeoffLine`, UTF-8 with a
  BOM so Excel opens it with the right encoding.
* :func:`to_xlsx` — an estimator-ready workbook: ``Summary`` (totals, LF by
  system, review notes), ``Pipe``, ``Fittings``, ``Valves & Specialties`` (valves and in-line
  components; cleanouts, drains, arresters, trap primers ...: lines of group
  ``valves_specialties``), ``Fixtures`` (fixtures, equipment and connections by others),
  ``Hangers``,
  ``By Sheet`` (every takeoff line's quantity on each sheet, from
  ``TakeoffLine.by_sheet``) and a ``Sheets`` index. Header styling, frozen headers, autofilters, number formats
  and totals rows (static values, so previews that never evaluate formulas
  still show them).
* :func:`to_marked_pdf` — summary page(s) followed by every requested drawing
  page copied from its source PDF with the takeoff drawn on top: pipe colored by
  system and weighted by size (existing dashed, unmeasured faded), fitting
  markers, highlighted fixtures with their tags, a legend in the emptiest corner
  and a stats footer.

Text that originates from drawings (sheet numbers, tags, titles) is untrusted:
cells that would be interpreted as spreadsheet formulas are neutralized.
"""
from __future__ import annotations

import csv
import io
import logging
import math
import os
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Mapping, Optional

import cv2
import numpy as np
import pikepdf
from openpyxl import Workbook
from openpyxl.cell import Cell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from app import pdfdraw, timefmt
from app.pipeline import pdf_engine
from app.pipeline.scale_views import describe_scale
from app.schemas import FittingOut, FixtureOut, PipeOut, SheetOut, Takeoff, TakeoffLine
from app.schemas_views import REPEAT_VIEW_KINDS
from app.systems import RISER_TYPE, SYSTEMS
from app.takeoff.compute import fitting_name, natural_sort_key, report_note, sheet_label, sheet_labels, system_name
from app.takeoff.export_items import ItemRow, write_items_sheet
from app.takeoff.report import ApprovalStamp, approval_stamp

__all__ = ["CSV_COLUMNS", "MarkedPage", "add_items_tab", "csv_columns", "to_csv", "to_marked_pdf", "to_xlsx"]

log = logging.getLogger(__name__)


def provisional_scale_text(scale: Any) -> Optional[str]:
    """``1/8" = 1'-0" (provisional)`` for a scale whose print size is not confirmed (its
    lengths are provisional), else None."""
    ppf = getattr(scale, "pts_per_ft", None)
    if not getattr(scale, "needs_calibration", False) or getattr(scale, "nts", False) or not ppf:
        return None
    return f"{describe_scale(float(ppf))} (provisional)"


_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_FALLBACK_COLOR = "#6B7280"


def _hex_to_rgb(color: str | None) -> tuple[float, float, float]:
    """'#RRGGBB' -> (r, g, b) in 0..1; grey for anything unparsable."""
    value = (color or _FALLBACK_COLOR).lstrip("#")
    try:
        return tuple(int(value[i : i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]
    except (ValueError, IndexError):
        return _hex_to_rgb(_FALLBACK_COLOR)


def _system_color(code: str | None) -> str:
    system = SYSTEMS.get(code or "")
    return system.color if system else _FALLBACK_COLOR


def _tint(color: str, amount: float = 0.82) -> str:
    """Mix a hex color with white (for spreadsheet cell fills); returns 'RRGGBB'."""
    r, g, b = _hex_to_rgb(color)
    mix = [round(255 * (c + (1.0 - c) * amount)) for c in (r, g, b)]
    return "".join(f"{v:02X}" for v in mix)


def _lf(v: float) -> str:
    """Linear feet to one decimal, rounded as the app shows them (half away from zero, from the
    shortest decimal of the value): 5.55 -> "5.6", 249.35 -> "249.4", like ``Intl.NumberFormat``.
    ``f"{5.55:.1f}"`` gives "5.5" (binary value), so the PDF disagreed with the screen."""
    d = Decimal(repr(float(v))).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return f"{d:,.1f}"


def _date_text(dt: datetime) -> str:
    """'2026-10-21 19:33 CDT': the site's time zone (``DISPLAY_TIMEZONE``), with its name."""
    return timefmt.stamp_text(dt)


_CATEGORY_TITLES = {"pipe": "Pipe", "fitting": "Fitting", "fixture": "Fixture", "hanger": "Hanger"}
#: Where an estimator lists a line (the workbook tab): its category's, or Valves & Specialties.
_LIST_TITLES = {"pipe": "Pipe", "fitting": "Fittings", "fixture": "Fixtures", "hanger": "Hangers"}
VALVES_TAB = "Valves & Specialties"
_SUBCATEGORY_TITLES = {"fixture": "Fixture", "equipment": "Equipment", "specialty": "Specialty",
                       "by_others": "Connection to equipment by others"}


def _list_title(line: TakeoffLine) -> str:
    if getattr(line, "group", None) == "valves_specialties":
        return VALVES_TAB
    return _LIST_TITLES.get(line.category, line.category)

# =============================================================================== CSV

#: CSV header, in column order (with pricing; see :func:`csv_columns`).
CSV_COLUMNS: tuple[str, ...] = (
    "Category",
    "System",
    "System Code",
    "Description",
    "Item Type",
    "Tag",
    "Size",
    "Size 2",
    "Material",
    "Quantity",
    "Unit",
    "Waste %",
    "Quantity w/ Waste",
    "Sticks",
    "Unit Cost",
    "Extended Cost",
    "Existing",
    "Sheets",
    "List",
    "Sub-category",
    "Needs Data",
    "Basis",
)
_COST_COLUMNS = frozenset({"Unit Cost", "Extended Cost"})


def csv_columns(pricing: bool = True) -> tuple[str, ...]:
    """CSV header; without pricing the cost columns are left out entirely."""
    return CSV_COLUMNS if pricing else tuple(c for c in CSV_COLUMNS if c not in _COST_COLUMNS)


def _csv_text(value: str | None) -> str:
    """Neutralize spreadsheet formula injection in free text (OWASP CSV guidance)."""
    text = value or ""
    return "'" + text if text.startswith(_FORMULA_PREFIXES) else text


def _qty_text(value: float, unit: str) -> str:
    return f"{value:.2f}" if unit == "LF" else f"{int(round(value))}"


def _money_text(value: float | None) -> str:
    return "" if value is None else f"{value:.2f}"


def to_csv(t: Takeoff, *, pricing: bool = True, comment_lines: Sequence[str] = ()) -> bytes:
    """Takeoff lines as CSV (header + one row per line), UTF-8 with BOM, CRLF line ends.

    ``comment_lines`` are written first as ``# ...`` lines (project, approval status);
    ``pricing=False`` leaves the cost columns out.
    """
    buf = io.StringIO()
    for text in comment_lines:
        buf.write(f"# {' '.join(ILLEGAL_CHARACTERS_RE.sub('', text).split())}\r\n")
    writer = csv.writer(buf, lineterminator="\r\n")
    columns = csv_columns(pricing)
    writer.writerow(columns)
    for line in t.lines:
        row = {
            # Same words as the workbook: "Pipe", the system's name, then its code.
            "Category": _CATEGORY_TITLES.get(line.category, line.category),
            "System": _csv_text(line.system_name or line.system),
            "System Code": _csv_text(line.system),
            "Description": _csv_text(line.description),
            "Item Type": _csv_text(line.item_type),
            "Tag": _csv_text(line.tag),
            "Size": _csv_text(line.size_label),
            "Size 2": _csv_text(line.size2_label),
            "Material": _csv_text(line.material),
            "Quantity": _qty_text(line.quantity, line.unit),
            "Unit": line.unit,
            "Waste %": f"{line.waste_pct:g}",
            "Quantity w/ Waste": _qty_text(line.quantity_with_waste, line.unit),
            "Sticks": "" if line.sticks is None else str(line.sticks),
            "Unit Cost": _money_text(line.unit_cost),
            "Extended Cost": _money_text(line.extended_cost),
            "Existing": "Yes" if line.existing else "No",
            "Sheets": _csv_text(", ".join(line.sheets)),
            "List": _list_title(line),
            "Sub-category": _SUBCATEGORY_TITLES.get(line.subcategory or "", ""),
            "Needs Data": _csv_text(line.needs_data),
            "Basis": _csv_text(line.basis),
        }
        writer.writerow([row[c] for c in columns])
    return buf.getvalue().encode("utf-8-sig")


# ============================================================================== XLSX

_FMT_FT = "#,##0.0"
_FMT_EA = "#,##0"
_FMT_MONEY = '"$"#,##0.00'
_FMT_PCT = "0%"

_HEADER_FONT = Font(bold=True, color="FFFFFF")
_HEADER_FILL = PatternFill("solid", fgColor="1F2937")
_TOTAL_FONT = Font(bold=True)
_TOTAL_FILL = PatternFill("solid", fgColor="F3F4F6")
_THIN = Side(style="thin", color="D1D5DB")
_CELL_BORDER = Border(bottom=_THIN)
_TOTAL_BORDER = Border(top=Side(style="medium", color="1F2937"))
_TITLE_FONT = Font(bold=True, size=16, color="111827")
_SUBTITLE_FONT = Font(bold=True, size=12, color="374151")
_LABEL_FONT = Font(color="6B7280")
_SECTION_FONT = Font(bold=True, size=11, color="111827")


@dataclass(frozen=True)
class _Col:
    header: str
    get: Callable[[TakeoffLine], Any]
    fmt: Optional[str] = None
    width: Optional[float] = None  # None = fit to content
    total: bool = False  # SUM in the totals row
    system_fill: bool = False  # tint with the line's system color


def _set(cell: Cell, value: Any, fmt: Optional[str] = None) -> Cell:
    """Write a value; strings are always stored as text (never as formulas).

    Control characters (pasted or AI-read text) are dropped: Excel cannot store them.
    """
    if isinstance(value, str):
        value = ILLEGAL_CHARACTERS_RE.sub("", value)
    cell.value = value
    if isinstance(value, str) and value.startswith("="):
        cell.data_type = "s"
    if fmt:
        cell.number_format = fmt
    return cell


def _sheets_text(line: TakeoffLine) -> str:
    return ", ".join(line.sheets)


def _write_table(
    ws: Worksheet,
    cols: Sequence[_Col],
    lines: Sequence[TakeoffLine],
    *,
    top: int = 1,
    totals_label: str = "Total",
) -> int:
    """Write header + rows (+ totals row when any column sums). Returns the last row used."""
    for c, col in enumerate(cols, start=1):
        cell = _set(ws.cell(row=top, column=c), col.header)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = Alignment(vertical="center", horizontal="center" if col.fmt else "left", wrap_text=True)
    ws.row_dimensions[top].height = 30

    widths = [max(10.0, len(col.header) * 1.1 + 2) for col in cols]
    row = top
    for line in lines:
        row += 1
        fill = PatternFill("solid", fgColor=_tint(_system_color(line.system))) if line.system else None
        for c, col in enumerate(cols, start=1):
            value = col.get(line)
            cell = _set(ws.cell(row=row, column=c), value, col.fmt)
            cell.border = _CELL_BORDER
            if col.system_fill and fill is not None:
                cell.fill = fill
            if value is not None and col.width is None:
                shown = f"{value:,.1f}" if isinstance(value, float) else str(value)
                widths[c - 1] = max(widths[c - 1], min(len(shown) * 1.1 + 2, 60))

    last_data = row
    ws.freeze_panes = ws.cell(row=top + 1, column=1)
    ws.auto_filter.ref = f"A{top}:{get_column_letter(len(cols))}{max(last_data, top + 1)}"
    if not lines:
        row += 1
        cell = _set(ws.cell(row=row, column=1), "No items")
        cell.font = _LABEL_FONT
        last_data = row

    if any(col.total for col in cols) and lines:
        row += 1
        for c, col in enumerate(cols, start=1):
            cell = ws.cell(row=row, column=c)
            cell.font = _TOTAL_FONT
            cell.fill = _TOTAL_FILL
            cell.border = _TOTAL_BORDER
            if c == 1:
                _set(cell, totals_label)
            elif col.total:
                # Static values, not =SUM(): previews (Quick Look, mail, chat) never evaluate formulas.
                values = [v for v in (col.get(line) for line in lines) if isinstance(v, (int, float))]
                _set(cell, round(sum(values), 2) if values else None, col.fmt)

    for c, col in enumerate(cols, start=1):
        ws.column_dimensions[get_column_letter(c)].width = col.width or widths[c - 1]
    _page_setup(ws, top)
    return row


def _page_setup(ws: Worksheet, header_row: int) -> None:
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = f"{header_row}:{header_row}"
    ws.print_options.gridLines = False


def _yes(flag: bool) -> Optional[str]:
    return "Yes" if flag else None


# Every tab carries the same classification where the line has it: system name and code,
# size(s), material and the existing flag. Fittings and fixtures are named in words (Fitting,
# Fixture); the machine type code (elbow_90) is only on the Items tab ("Item Type").
#
# Column order: the columns of the exports before 1.0 come first, in their order; a new column
# goes after them, so a spreadsheet that reads a tab's columns by position keeps working. On
# every tab the columns that are always there come before Basis and Needs Data, which appear
# only when a line of the tab has one (always last), so the positions of the others do not
# depend on the project. Without pricing the cost columns are left out, which moves the
# columns after them (the same in every project).
_PIPE_COLS: tuple[_Col, ...] = (
    _Col("System", lambda ln: ln.system_name or ln.system, system_fill=True),
    _Col("System Code", lambda ln: ln.system, width=11),
    _Col("Size", lambda ln: ln.size_label, width=9),
    _Col("Material", lambda ln: ln.material),
    _Col("Description", lambda ln: ln.description),
    _Col("Existing", lambda ln: _yes(ln.existing), width=10),
    _Col("LF", lambda ln: ln.quantity, _FMT_FT, width=11, total=True),
    _Col("Waste", lambda ln: ln.waste_pct / 100.0, _FMT_PCT, width=9),
    _Col("LF w/ Waste", lambda ln: ln.quantity_with_waste, _FMT_FT, width=13, total=True),
    _Col("Sticks", lambda ln: ln.sticks, _FMT_EA, width=9),
    _Col("Unit Cost ($/LF)", lambda ln: ln.unit_cost, _FMT_MONEY, width=13),
    _Col("Extended ($)", lambda ln: ln.extended_cost, _FMT_MONEY, width=14, total=True),
    _Col("Sheets", _sheets_text),
    _Col("Basis", lambda ln: getattr(ln, "basis", None)),  # vertical riser pipe: floors and elevations
    _Col("Needs Data", lambda ln: getattr(ln, "needs_data", None)),
)

_FITTING_COLS: tuple[_Col, ...] = (
    _Col("System", lambda ln: ln.system_name or ln.system, system_fill=True),
    _Col("System Code", lambda ln: ln.system, width=11),
    _Col("Fitting", lambda ln: _fitting_type_name(ln)),
    _Col("Size", lambda ln: ln.size_label, width=9),
    _Col("Branch / Reduced", lambda ln: ln.size2_label, width=12),
    _Col("Description", lambda ln: ln.description),
    _Col("Existing", lambda ln: _yes(ln.existing), width=10),
    _Col("Qty (EA)", lambda ln: ln.quantity, _FMT_EA, width=10, total=True),
    _Col("Unit Cost ($)", lambda ln: ln.unit_cost, _FMT_MONEY, width=13),
    _Col("Extended ($)", lambda ln: ln.extended_cost, _FMT_MONEY, width=14, total=True),
    _Col("Sheets", _sheets_text),
    _Col("Material", lambda ln: ln.material),
    _Col("Basis", lambda ln: getattr(ln, "basis", None)),  # couplings: sticks + fitting ends per material rule
    _Col("Needs Data", lambda ln: getattr(ln, "needs_data", None)),
)

#: Valves (sized by the line they sit on) and specialties, apart from fittings and fixtures.
_VALVE_COLS: tuple[_Col, ...] = (
    _Col("Kind", lambda ln: "Valve / in-line" if ln.category == "fitting" else "Specialty", width=14),
    _Col("System", lambda ln: ln.system_name or ln.system, system_fill=True),
    _Col("Size", lambda ln: ln.size_label, width=9),
    _Col("Item", lambda ln: ln.description),
    _Col("Tag", lambda ln: ln.tag, width=9),
    _Col("Existing", lambda ln: _yes(ln.existing), width=10),
    _Col("Qty (EA)", lambda ln: ln.quantity, _FMT_EA, width=10, total=True),
    _Col("Unit Cost ($)", lambda ln: ln.unit_cost, _FMT_MONEY, width=13),
    _Col("Extended ($)", lambda ln: ln.extended_cost, _FMT_MONEY, width=14, total=True),
    _Col("Sheets", _sheets_text),
    _Col("Needs Data", lambda ln: getattr(ln, "needs_data", None)),
)

_FIXTURE_COLS: tuple[_Col, ...] = (
    _Col("Fixture", lambda ln: ln.description),
    _Col("Tag", lambda ln: ln.tag, width=9),
    _Col("Qty (EA)", lambda ln: ln.quantity, _FMT_EA, width=10, total=True),
    _Col("Unit Cost ($)", lambda ln: ln.unit_cost, _FMT_MONEY, width=13),
    _Col("Extended ($)", lambda ln: ln.extended_cost, _FMT_MONEY, width=14, total=True),
    _Col("Sheets", _sheets_text),
    _Col("Sub-category", lambda ln: _SUBCATEGORY_TITLES.get(getattr(ln, "subcategory", None) or "")),
    _Col("Needs Data", lambda ln: getattr(ln, "needs_data", None)),
)

_HANGER_COLS: tuple[_Col, ...] = (
    _Col("System", lambda ln: ln.system_name or ln.system, system_fill=True),
    _Col("System Code", lambda ln: ln.system, width=11),
    _Col("Size", lambda ln: ln.size_label, width=9),
    _Col("Description", lambda ln: ln.description),
    _Col("Existing", lambda ln: _yes(ln.existing), width=10),
    _Col("Qty (EA)", lambda ln: ln.quantity, _FMT_EA, width=10, total=True),
    _Col("Sheets", _sheets_text),
    _Col("Material", lambda ln: ln.material),
    _Col("Needs Data", lambda ln: getattr(ln, "needs_data", None)),
    _Col("Basis", lambda ln: getattr(ln, "basis", None)),  # spacing rule, LF below the slab
)


def _basis_cols(cols: Sequence[_Col], lines: Sequence[TakeoffLine]) -> tuple[_Col, ...]:
    """The Basis and Needs Data columns only when a line of the tab has one (vertical pipe,
    couplings, hangers; lines with no system or size)."""
    drop = set()
    if not any(getattr(line, "basis", None) for line in lines):
        drop.add("Basis")
    if not any(getattr(line, "needs_data", None) for line in lines):
        drop.add("Needs Data")
    return tuple(c for c in cols if c.header not in drop)


def _priced_cols(cols: Sequence[_Col], pricing: bool) -> tuple[_Col, ...]:
    """Without pricing the cost columns are left out (not just blank)."""
    return tuple(cols) if pricing else tuple(c for c in cols if c.fmt != _FMT_MONEY)


def _fitting_type_name(line: TakeoffLine) -> str:
    return fitting_name(line.item_type or "")


def _labels(sheets: Sequence[SheetOut], filenames: Optional[Mapping[str, str]]) -> dict[str, str]:
    """Sheet id -> label, the same labels the takeoff uses for included sheets (unique among
    them); excluded sheets are told apart among all sheets."""
    return {**sheet_labels(list(sheets), filenames), **sheet_labels([s for s in sheets if s.included], filenames)}


def to_xlsx(
    t: Takeoff,
    project_name: str,
    sheets: list[SheetOut],
    filenames: Optional[Mapping[str, str]] = None,
    *,
    pricing: bool = True,
    item_rows: Optional[Sequence[ItemRow]] = None,
    approval: Any = None,
) -> bytes:
    """Formatted Excel workbook of the takeoff (see module docstring for the tabs).

    ``filenames`` (document id -> file name) labels sheets that share a number the same
    way the takeoff does. ``pricing=False`` leaves every cost column and total out.
    ``item_rows`` (:func:`app.takeoff.export_items.item_rows`) adds the "Items" tab: every
    counted drawing item with its sheet and location. ``approval`` (default:
    ``t.approval``) is stamped on the Summary tab.
    """
    labels = _labels(sheets, filenames)
    wb = Workbook()
    summary = wb.active
    summary.title = "Summary"
    by_category: dict[str, list[TakeoffLine]] = defaultdict(list)
    by_list: dict[str, list[TakeoffLine]] = defaultdict(list)
    for line in t.lines:
        by_category[line.category].append(line)
        by_list[_list_title(line)].append(line)

    stamp = approval_stamp(approval if approval is not None else getattr(t, "approval", None))
    _write_summary(summary, t, project_name, by_category, pricing=pricing, stamp=stamp)
    for title, cols in (("Pipe", _PIPE_COLS), ("Fittings", _FITTING_COLS), (VALVES_TAB, _VALVE_COLS),
                        ("Fixtures", _FIXTURE_COLS), ("Hangers", _HANGER_COLS)):
        _write_table(wb.create_sheet(title), _basis_cols(_priced_cols(cols, pricing), by_list[title]), by_list[title])
    _write_by_sheet(wb.create_sheet("By Sheet"), t, sheets, labels)
    _write_sheet_index(wb.create_sheet("Sheets"), t, sheets, labels)
    if item_rows is not None:
        add_items_tab(wb, item_rows)

    wb.properties.title = ILLEGAL_CHARACTERS_RE.sub("", f"{project_name} — Piping takeoff")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def add_items_tab(wb: Workbook, rows: Sequence[ItemRow], title: str = "Items") -> Worksheet:
    """Append the "Items" tab (source references: one row per counted drawing item)."""
    ws = wb.create_sheet(title)
    write_items_sheet(ws, rows, set_cell=_set, header_font=_HEADER_FONT, header_fill=_HEADER_FILL,
                      border=_CELL_BORDER, note_font=_LABEL_FONT)
    return ws


_STAMP_STYLES = {  # state -> (font color, fill)
    "approved": ("166534", "DCFCE7"),
    "changed": ("92400E", "FEF3C7"),
    "draft": ("374151", "F3F4F6"),
}


def _write_summary(
    ws: Worksheet, t: Takeoff, project_name: str, by_category: dict[str, list[TakeoffLine]], *,
    pricing: bool = True, stamp: Optional[ApprovalStamp] = None,
) -> None:
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 30
    ws.column_dimensions["B"].width = 16
    ws.column_dimensions["C"].width = 16
    ws.column_dimensions["D"].width = 16
    ws.column_dimensions["E"].width = 12

    _set(ws["A1"], "Piping Quantity Takeoff").font = _TITLE_FONT
    _set(ws["A2"], project_name).font = _SUBTITLE_FONT
    ws.row_dimensions[1].height = 24
    stamp = stamp or approval_stamp(None)
    color, fill = _STAMP_STYLES.get(stamp.tone, _STAMP_STYLES["draft"])
    banner = _set(ws["A3"], stamp.text)
    banner.font = Font(bold=True, color=color)
    for col in "ABCDE":
        ws[f"{col}3"].fill = PatternFill("solid", fgColor=fill)
    ws.row_dimensions[3].height = 18

    pipe_lines = by_category.get("pipe", [])
    waste = pipe_lines[0].waste_pct if pipe_lines else None
    hangers = int(round(sum(line.quantity for line in by_category.get("hanger", []))))
    existing_ft = sum(line.quantity for line in pipe_lines if line.existing)

    info: list[tuple[str, Any, Optional[str]]] = [
        ("Project", project_name, None),
        ("Generated", _date_text(t.generated_at), None),
        ("Status", stamp.text, None),
    ]
    if stamp.note:
        info.append(("Approval note", stamp.note, None))
    info += [
        ("Sheets included", f"{len(t.sheets_included)}: {', '.join(t.sheets_included)}" if t.sheets_included else "0", None),
    ]
    if waste is not None:
        info.append(("Waste factor", waste / 100.0, _FMT_PCT))
    info += [
        ("Measured pipe (LF)", t.summary.total_pipe_ft, _FMT_FT),
        ("Measured pipe incl. waste (LF)", t.summary.total_pipe_ft_with_waste, _FMT_FT),
    ]
    if existing_ft > 0:
        info.append(("  of which existing (LF)", existing_ft, _FMT_FT))
    needs = getattr(t.summary, "needs_data_pipe_ft", 0.0) or 0.0
    if needs > 0:
        info += [
            ("  confirmed (LF)", t.summary.confirmed_pipe_ft, _FMT_FT),
            ("  needs data: no system, size or height (LF)", needs, _FMT_FT),
        ]
    valves = getattr(t.summary, "valves_specialties", 0) or 0
    info += [
        ("Fittings (EA)", t.summary.fittings - sum(int(round(ln.quantity)) for ln in by_category.get("fitting", [])
                                                 if getattr(ln, "group", None) == "valves_specialties"), _FMT_EA),
        ("Valves & specialties (EA)", valves, _FMT_EA),
        ("Couplings, computed (EA)", t.summary.couplings, _FMT_EA),
        ("Fixtures and equipment (EA)", t.summary.fixtures - sum(
            int(round(ln.quantity)) for ln in by_category.get("fixture", [])
            if getattr(ln, "group", None) == "valves_specialties"), _FMT_EA),
        ("Hangers / supports (EA)", hangers, _FMT_EA),
    ]
    if getattr(t.summary, "needs_data_lines", 0):
        info.append(("Lines that need data", t.summary.needs_data_lines, _FMT_EA))
    if pricing and t.summary.total_cost is not None:
        info.append(("Total priced cost", t.summary.total_cost, _FMT_MONEY))

    row = 5
    for label, value, fmt in info:
        _set(ws.cell(row=row, column=1), label).font = _LABEL_FONT
        cell = _set(ws.cell(row=row, column=2), value, fmt)
        # the status reads in the stamp's colour (green, amber); a draft stays in ink
        cell.font = Font(bold=True, color=color) if label == "Status" and stamp.tone != "draft" else Font(bold=True)
        cell.alignment = Alignment(horizontal="left")
        row += 1

    # ---- LF by system
    row += 1
    _set(ws.cell(row=row, column=1), "Pipe by system").font = _SECTION_FONT
    row += 1
    header = ("System", "Code", "LF", "LF w/ Waste", "Share")
    for c, text in enumerate(header, start=1):
        cell = _set(ws.cell(row=row, column=c), text)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = Alignment(horizontal="left" if c <= 2 else "center")
    with_waste: dict[str, float] = defaultdict(float)
    for line in pipe_lines:
        with_waste[line.system or "UNKNOWN"] += line.quantity_with_waste
    total_ft = t.summary.total_pipe_ft
    for code, lf in t.summary.by_system_ft.items():
        row += 1
        fill = PatternFill("solid", fgColor=_tint(_system_color(code)))
        values = (system_name(code), code, lf, round(with_waste.get(code, 0.0), 2), lf / total_ft if total_ft else 0.0)
        fmts = (None, None, _FMT_FT, _FMT_FT, _FMT_PCT)
        for c, (value, fmt) in enumerate(zip(values, fmts), start=1):
            cell = _set(ws.cell(row=row, column=c), value, fmt)
            cell.border = _CELL_BORDER
            if c == 1:
                cell.fill = fill
    if t.summary.by_system_ft:
        row += 1
        for c in range(1, 6):
            cell = ws.cell(row=row, column=c)
            cell.font = _TOTAL_FONT
            cell.fill = _TOTAL_FILL
            cell.border = _TOTAL_BORDER
        _set(ws.cell(row=row, column=1), "Total")
        _set(ws.cell(row=row, column=3), t.summary.total_pipe_ft, _FMT_FT)
        _set(ws.cell(row=row, column=4), t.summary.total_pipe_ft_with_waste, _FMT_FT)
        _set(ws.cell(row=row, column=5), 1.0 if total_ft else None, _FMT_PCT)
    else:
        row += 1
        _set(ws.cell(row=row, column=1), "No measured pipe").font = _LABEL_FONT

    # ---- review notes
    if t.warnings:
        row += 2
        _set(ws.cell(row=row, column=1), "Review notes").font = _SECTION_FONT
        for warning in t.warnings:  # the facts, without the app's "Set the size before you export."
            row += 1
            cell = _set(ws.cell(row=row, column=1), f"•  {report_note(warning)}")
            cell.alignment = Alignment(wrap_text=False)
    _page_setup(ws, 1)
    ws.print_title_rows = None



def _write_by_sheet(ws: Worksheet, t: Takeoff, sheets: Sequence[SheetOut], labels: Mapping[str, str]) -> None:
    """Quantities per sheet: one row per (sheet, takeoff line), from ``TakeoffLine.by_sheet``.

    Rows follow the drawing-set order (``sheets``), then any other sheet label in natural
    order; within a sheet, the takeoff line order. Quantities are before waste.
    """
    titles = {labels[s.id]: s.title for s in sheets}
    order = list(dict.fromkeys(labels[s.id] for s in sheets))
    extra = {label for line in t.lines for label in line.by_sheet} - set(order)
    order += sorted(extra, key=natural_sort_key)

    header = ("Sheet", "Sheet Title", "Category", "System", "Description", "Size", "Existing", "Qty", "Unit")
    rows: list[tuple[tuple[Any, ...], tuple[Optional[str], ...]]] = []
    for label in order:
        for line in t.lines:
            qty = line.by_sheet.get(label)
            if not qty:
                continue
            size = line.size_label
            if line.size2_label and line.size2_label != line.size_label:
                size = f"{size} x {line.size2_label}" if size else line.size2_label
            fmt = _FMT_FT if line.unit == "LF" else _FMT_EA
            rows.append((
                (label, titles.get(label), _CATEGORY_TITLES.get(line.category, line.category),
                 line.system_name or line.system, line.description, size, _yes(line.existing), qty, line.unit),
                (None, None, None, None, None, None, None, fmt, None),
            ))

    for c, text in enumerate(header, start=1):
        cell = _set(ws.cell(row=1, column=c), text)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = Alignment(vertical="center", horizontal="center" if text == "Qty" else "left")
    widths = [len(h) + 4 for h in header]
    if not rows:
        _set(ws.cell(row=2, column=1), "No items").font = _LABEL_FONT
    for r, (values, fmts) in enumerate(rows, start=2):
        for c, (value, fmt) in enumerate(zip(values, fmts), start=1):
            cell = _set(ws.cell(row=r, column=c), value, fmt)
            cell.border = _CELL_BORDER
            if value is not None:
                widths[c - 1] = max(widths[c - 1], min(len(str(value)) + 2, 60))
    for c, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(c)].width = width
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(header))}{max(len(rows) + 1, 2)}"
    _page_setup(ws, 1)


#: Sheet types in words, as the app shows them (frontend ``lib/systems.ts`` SHEET_TYPE_LABELS).
_SHEET_TYPE_TITLES = {
    "plan": "Plan",
    "enlarged_plan": "Enlarged plan",
    "riser": "Riser diagram",
    "detail": "Details",
    "schedule": "Schedule",
    "legend": "Legend",
    "specs": "Specifications",
    "cover": "Cover",
    "other": "Other",
}


def _sheet_type_text(code: Optional[str]) -> str:
    """``riser`` -> ``Riser diagram``: the sheet type in words, as the app shows it."""
    if code in _SHEET_TYPE_TITLES:
        return _SHEET_TYPE_TITLES[code]
    return (code or "").replace("_", " ").strip().capitalize()


def _write_sheet_index(ws: Worksheet, t: Takeoff, sheets: Sequence[SheetOut], labels: Mapping[str, str]) -> None:
    """Sheet index: the takeoff's own per-sheet quantities (they add up to the Summary tab),
    next to everything detected on the sheet (existing pipe, riser/detail views and unmeasured
    runs included), plus takeoff line references."""
    lines_per_sheet: dict[str, int] = defaultdict(int)
    takeoff_qty: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for line in t.lines:
        for label in line.sheets:
            lines_per_sheet[label] += 1
        # computed couplings apart, so "Takeoff Fittings" adds up to the Summary's Fittings (EA)
        kind = "coupling" if line.category == "fitting" and line.item_type == "coupling" else line.category
        for label, qty in line.by_sheet.items():
            takeoff_qty[label][kind] += qty

    header = (
        "Sheet", "Title", "Type", "Included", "Reviewed", "Scale",
        "Takeoff Pipe LF", "Takeoff Fittings", "Takeoff Couplings", "Takeoff Fixtures",
        "Detected Pipes", "Detected New Pipe LF", "Detected Existing Pipe LF", "Detected Fittings (all)",
        "Detected Fixtures (all)", "Takeoff Lines", "Notes",
    )
    fmts = (None, None, None, None, None, None, _FMT_FT, _FMT_EA, _FMT_EA, _FMT_EA,
            _FMT_EA, _FMT_FT, _FMT_FT, _FMT_EA, _FMT_EA, _FMT_EA, None)
    rows: list[tuple[Any, ...]] = []
    if sheets:
        for s in sheets:
            label = labels[s.id]
            qty = takeoff_qty.get(label, {}) if s.included else {}
            scale = provisional_scale_text(s.scale) or s.scale.text or (
                "NTS" if s.scale.nts else ("Calibrated" if s.scale.source == "calibrated" else ""))
            notes = "; ".join(s.warnings[:3])
            if s.is_raster:
                notes = "Scanned (raster) sheet" + (f"; {notes}" if notes else "")
            rows.append(
                (
                    label, s.title, _sheet_type_text(s.sheet_type), _yes(s.included) or "No", _yes(s.reviewed),
                    scale, round(qty.get("pipe", 0.0), 2), int(round(qty.get("fitting", 0))),
                    int(round(qty.get("coupling", 0))), int(round(qty.get("fixture", 0))),
                    s.counts.pipes, s.counts.pipe_ft, s.counts.existing_pipe_ft, s.counts.fittings, s.counts.fixtures,
                    lines_per_sheet.get(label, 0) if s.included else 0, notes,
                )
            )
    else:  # fall back to what the takeoff lines themselves reference
        for label in sorted(lines_per_sheet, key=natural_sort_key):
            qty = takeoff_qty.get(label, {})
            rows.append((label, None, None, "Yes", None, None, round(qty.get("pipe", 0.0), 2),
                         int(round(qty.get("fitting", 0))), int(round(qty.get("coupling", 0))),
                         int(round(qty.get("fixture", 0))), None, None, None, None, None, lines_per_sheet[label], None))

    for c, text in enumerate(header, start=1):
        cell = _set(ws.cell(row=1, column=c), text)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = Alignment(vertical="center", horizontal="left" if fmts[c - 1] is None else "center")
    widths = [len(h) + 4 for h in header]
    for r, values in enumerate(rows, start=2):
        for c, (value, fmt) in enumerate(zip(values, fmts), start=1):
            cell = _set(ws.cell(row=r, column=c), value, fmt)
            cell.border = _CELL_BORDER
            if value is not None:
                widths[c - 1] = max(widths[c - 1], min(len(str(value)) + 2, 60))
    for c, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(c)].width = width
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(header))}{max(len(rows) + 1, 2)}"
    _page_setup(ws, 1)


# ======================================================================== marked PDF

@dataclass
class MarkedPage:
    """One drawing page to mark up: its source PDF page plus the items on that sheet."""

    pdf_path: str
    page_index: int
    sheet: SheetOut
    pipes: list[PipeOut] = field(default_factory=list)
    fittings: list[FittingOut] = field(default_factory=list)
    fixtures: list[FixtureOut] = field(default_factory=list)
    #: The sheet's takeoff label (see ``compute.sheet_labels``); default: its sheet number.
    label: Optional[str] = None
    #: Views whose auto items the takeoff does not count (``schemas_views.uncounted_pipe_view_ids``
    #: with the takeoff's included sheet numbers); default: riser diagrams and details only.
    uncounted_views: Optional[frozenset[int]] = None

    @property
    def title_label(self) -> str:
        return self.label or sheet_label(self.sheet)


_FONT_REGULAR = "TkoRg"  # resource names on the output pages
_FONT_BOLD = "TkoBd"
_INK = (0.07, 0.09, 0.15)
_MUTED = (0.42, 0.45, 0.50)
_RULE = (0.82, 0.84, 0.87)
_BAND = (0.95, 0.96, 0.97)
_WHITE = (1.0, 1.0, 1.0)
_FIXTURE_STROKE = (0.07, 0.09, 0.15)
_FIXTURE_FILL = (0.98, 0.80, 0.08)
_LEGEND_SCALE = 0.85  # legend text relative to the sheet scale factor


def _dashes(width: float) -> str:
    """Dash pattern for existing pipe that stays readable at any stroke width (round caps eat into gaps)."""
    return f"[{max(6.0, 3.0 * width):.1f} {max(4.0, 2.2 * width):.1f}] 0"


class _Fonts:
    """Standard Helvetica (regular + bold), WinAnsi encoded (—, °, ½, … included)."""

    def width(self, text: str, size: float, bold: bool = False) -> float:
        return pdfdraw.text_width(text, size, "Helvetica-Bold" if bold else "Helvetica")

    def fit(self, text: str, size: float, max_width: float, bold: bool = False) -> str:
        """Truncate ``text`` with an ellipsis so it fits ``max_width``."""
        if max_width <= 0:
            return ""
        if self.width(text, size, bold) <= max_width:
            return text
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.width(text[:mid] + "…", size, bold) <= max_width:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo].rstrip() + "…" if lo else ""

    def wrap(self, text: str, size: float, max_width: float, bold: bool = False) -> list[str]:
        words, lines, current = text.split(), [], ""
        for word in words:
            candidate = f"{current} {word}".strip()
            if not current or self.width(candidate, size, bold) <= max_width:
                current = candidate
            else:
                lines.append(current)
                current = word
        if current:
            lines.append(current)
        return [self.fit(line, size, max_width, bold) for line in lines] or [""]


def _text(shape: pdfdraw.Shape, point: tuple[float, float], text: str, size: float, *, bold: bool = False,
          color: tuple[float, float, float] = _INK, rotate: int = 0) -> None:
    shape.insert_text(point, text, fontsize=size, fontname=_FONT_BOLD if bold else _FONT_REGULAR,
                      basefont="Helvetica-Bold" if bold else "Helvetica", color=color, rotate=rotate)


class _Source:
    """One uploaded drawing file: pikepdf for copying pages, PDFium for rendering them."""

    def __init__(self, pike: pikepdf.Pdf, engine: pdf_engine.PdfFile) -> None:
        self.pike = pike
        self.engine = engine

    @property
    def page_count(self) -> int:
        return len(self.pike.pages)


class _SourceCache:
    """Open source PDFs once; pages copied from one source share its fonts and images."""

    def __init__(self) -> None:
        self._docs: dict[str, _Source] = {}
        self._errors: dict[str, str] = {}

    def get(self, path: str) -> _Source:
        if path in self._errors:
            raise RuntimeError(self._errors[path])
        doc = self._docs.get(path)
        if doc is None:
            # Messages end up in the PDF: describe the problem, never the server path.
            if not os.path.isfile(path):
                self._errors[path] = "the uploaded drawing file is missing"
                raise RuntimeError(self._errors[path])
            try:
                pike = pikepdf.open(path)
            except pikepdf.PasswordError as exc:
                self._errors[path] = "the uploaded drawing file is password-protected or not a PDF"
                raise RuntimeError(self._errors[path]) from exc
            except Exception as exc:  # corrupt / unsupported
                self._errors[path] = "the uploaded drawing file could not be opened"
                raise RuntimeError(self._errors[path]) from exc
            try:
                engine = pdf_engine.PdfFile(path)
            except pdf_engine.PdfPasswordError as exc:
                pike.close()
                self._errors[path] = "the uploaded drawing file is password-protected or not a PDF"
                raise RuntimeError(self._errors[path]) from exc
            except Exception as exc:
                pike.close()
                self._errors[path] = "the uploaded drawing file could not be opened"
                raise RuntimeError(self._errors[path]) from exc
            doc = self._docs[path] = _Source(pike, engine)
        return doc

    def close(self) -> None:
        for doc in self._docs.values():
            for closable in (doc.engine, doc.pike):
                try:
                    closable.close()
                except Exception:  # pragma: no cover - best effort
                    pass
        self._docs.clear()


def _pdf_date(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("D:%Y%m%d%H%M%SZ")


def _drop_interactive_annots(page: pikepdf.Page) -> None:
    """Links and form fields of a copied page point back into the source document."""
    annots = page.obj.get("/Annots")
    if not isinstance(annots, pikepdf.Array):
        return
    keep = [a for a in annots if not (isinstance(a, pikepdf.Dictionary)
                                      and a.get("/Subtype") in (pikepdf.Name.Link, pikepdf.Name.Widget))]
    if len(keep) != len(annots):
        if keep:
            page.obj.Annots = pikepdf.Array(keep)
        else:
            del page.obj["/Annots"]


def to_marked_pdf(
    pages: list[MarkedPage], takeoff: Takeoff, project_name: str, include_existing: Optional[bool] = None
) -> bytes:
    """Summary page(s) + marked-up drawing pages as one PDF (see module docstring).

    ``include_existing`` must be the setting the takeoff was built with (when omitted it is
    inferred from the takeoff lines). Pages whose source cannot be read are listed on the
    summary instead of aborting the export. Uses the PDF engine on the uploaded drawings:
    the server calls it in a child process (``services.takeoff.export_pdf``, ``app.sandbox``).
    """
    fonts = _Fonts()
    out = pikepdf.new()
    sources = _SourceCache()
    problems: list[str] = []
    bookmarks: list[tuple[str, int]] = []  # (title, 0-based page in `out`)
    numbered: list[tuple[_PageMarker, int]] = []  # marked pages to number once the summary is in
    if include_existing is None:
        include_existing = any(line.existing for line in takeoff.lines)
    try:
        with pdf_engine.PDF_LOCK:
            for mp in pages:
                label = mp.title_label
                try:
                    src = sources.get(mp.pdf_path)
                    if not 0 <= mp.page_index < src.page_count:
                        raise RuntimeError(f"page {mp.page_index + 1} is not in the uploaded drawing file")
                    # pikepdf copies the page's resources once per source document
                    out.pages.append(src.pike.pages[mp.page_index])
                except Exception as exc:
                    log.warning("marked pdf: skipping %s: %s", label, exc)
                    problems.append(f"{label} is not in this PDF: {exc}.")
                    continue
                page = out.pages[len(out.pages) - 1]
                _drop_interactive_annots(page)
                try:
                    view = src.engine.load_page(mp.page_index)
                    try:
                        marker = _PageMarker(out, page, view, mp, fonts, project_name, takeoff, include_existing)
                        marker.draw()
                        numbered.append((marker, len(out.pages) - 1))
                    finally:
                        view.close()
                except Exception:  # keep the clean page rather than failing the export
                    log.exception("marked pdf: overlay failed on %s", label)
                    problems.append(f"{label}: the markup could not be drawn on this page, so it is shown clean.")
                title = f"{label} — {mp.sheet.title}" if mp.sheet.title else label
                bookmarks.append((title, len(out.pages) - 1))

        # Written into `out` itself, in front of the drawings.
        n_summary = _SummaryWriter(out, fonts, takeoff, project_name, problems).build()
        # Every page says where it sits in the whole file ("Page 5 of 8"), so a printed or
        # forwarded copy shows whether pages are missing.
        total = len(out.pages)
        for marker, index in numbered:
            try:
                marker.stamp_page_number(index + n_summary + 1, total)
            except Exception:  # a page number is not worth failing the export
                log.exception("marked pdf: page number failed on %s", marker.mp.title_label)

        with out.open_outline() as outline:
            outline.root.append(pikepdf.OutlineItem("Takeoff summary", 0))
            for title, index in bookmarks:
                outline.root.append(pikepdf.OutlineItem(title, index + n_summary))
        now = _pdf_date(datetime.now(timezone.utc))
        out.docinfo = out.make_indirect(pikepdf.Dictionary(
            Title=pikepdf.String(f"{project_name} — Piping takeoff markup"),
            Subject=pikepdf.String("Quantity takeoff with marked-up drawings"),
            CreationDate=pikepdf.String(now),
            ModDate=pikepdf.String(now),
        ))
        buf = io.BytesIO()
        out.save(buf, compress_streams=True, object_stream_mode=pikepdf.ObjectStreamMode.generate)
        return buf.getvalue()
    finally:
        sources.close()
        out.close()


# --------------------------------------------------------------- summary pages

class _SummaryWriter:
    """Lays out the takeoff summary on US-Letter landscape pages at the front of ``doc``.

    Each page is drawn through one :class:`~app.pdfdraw.Shape` (a single content stream);
    shape text is emitted after shape graphics, so bands and swatches always sit
    underneath the text.
    """

    W, H, M = 792.0, 612.0, 36.0
    ROW_H = 13.0
    FS = 7.6
    BOTTOM = H - M - 10.0  # lowest y for content (the page footer goes below)

    def __init__(self, doc: pikepdf.Pdf, fonts: _Fonts, takeoff: Takeoff, project_name: str,
                 problems: Sequence[str]) -> None:
        self.doc = doc
        self.f = fonts
        self.t = takeoff
        self.project = project_name
        self.problems = list(problems)
        self.count = 0  # summary pages written so far; they occupy doc pages 0..count-1
        self.shape: Optional[pdfdraw.Shape] = None
        self.page: Optional[pikepdf.Page] = None
        self.y = 0.0
        self.priced = any(line.extended_cost is not None for line in takeoff.lines)
        self.columns = self._columns()

    # -- primitives
    def _new_page(self) -> None:
        self._flush()
        self.page = pdfdraw.new_page(self.doc, self.W, self.H, index=self.count)
        self.count += 1
        self.shape = pdfdraw.Shape(self.H)
        self.y = self.M

    def _flush(self) -> None:
        if self.shape is not None and self.page is not None:
            self.shape.commit(self.doc, self.page)
            self.shape = None

    def _text(self, x: float, y: float, text: str, size: float, *, bold: bool = False,
              color: tuple[float, float, float] = _INK, right: bool = False) -> None:
        assert self.shape is not None
        if right:
            x -= self.f.width(text, size, bold)
        _text(self.shape, (x, y), text, size, bold=bold, color=color)

    def _box(self, x0: float, y0: float, x1: float, y1: float, fill: tuple[float, float, float],
             stroke: Optional[tuple[float, float, float]] = None, width: float = 0.6) -> None:
        assert self.shape is not None
        self.shape.draw_rect((x0, y0, x1, y1))
        self.shape.finish(color=stroke, fill=fill, width=width)

    def _ensure(self, height: float, *, table_header: bool = False) -> None:
        if self.shape is None or self.y + height > self.BOTTOM:
            self._new_page()
            if table_header:
                self._table_header()

    # -- layout
    def _columns(self) -> list[tuple[str, float, bool]]:
        """(header, width, right-aligned); Description takes the remaining width."""
        cols = [("", 10.0, False), ("Description", 0.0, False), ("Qty", 58.0, True), ("Unit", 30.0, False),
                ("w/ Waste", 58.0, True), ("Sticks", 40.0, True)]
        if self.priced:
            cols += [("Unit $", 52.0, True), ("Extended $", 66.0, True)]
        cols.append(("Sheets", 120.0, False))
        fixed = sum(width for _, width, _ in cols) + 8.0 * (len(cols) - 1)
        cols[1] = ("Description", self.W - 2 * self.M - fixed, False)
        return cols

    def build(self) -> int:
        """Write the summary; returns the number of pages added at the front of the document."""
        self._new_page()
        self._header()
        self._kpis()
        self._systems()
        self._table()
        self._notes()
        self._flush()
        self._footers()
        return self.count

    def _header(self) -> None:
        self._text(self.M, self.y + 16, "Piping Quantity Takeoff", 18, bold=True)
        self._text(self.M, self.y + 34, self.f.fit(self.project, 12, self.W - 2 * self.M, True), 12, bold=True,
                   color=_MUTED)
        n = len(self.t.sheets_included)
        sheets = ", ".join(self.t.sheets_included) if n else "none"
        meta = f"Generated {_date_text(self.t.generated_at)}   ·   {n} {'sheet' if n == 1 else 'sheets'} included: {sheets}"
        self._text(self.M, self.y + 49, self.f.fit(meta, 8, self.W - 2 * self.M), 8, color=_MUTED)
        # Approval stamp, top right: APPROVED by … / APPROVED, REVIEW OPEN by … (amber, with the open
        # work under it) / DRAFT — not approved / CHANGED SINCE APPROVAL.
        stamp = approval_stamp(getattr(self.t, "approval", None))
        tone = {"approved": (0.09, 0.40, 0.20), "changed": (0.57, 0.25, 0.05)}.get(stamp.tone, _MUTED)
        half = (self.W - 2 * self.M) / 2
        text = self.f.fit(stamp.headline, 9, half, True)
        self._text(self.W - self.M, self.y + 16, text, 9, bold=True, color=tone, right=True)
        if stamp.open_work:  # approved with review open: say what, under the stamp
            work = stamp.open_work[0].upper() + stamp.open_work[1:]
            self._text(self.W - self.M, self.y + 28, self.f.fit(work, 8, half), 8, color=tone, right=True)
        self.y += 62

    def _kpis(self) -> None:
        s = self.t.summary
        hangers = int(round(sum(line.quantity for line in self.t.lines if line.category == "hanger")))
        kpis = [
            ("PIPE (LF)", _lf(s.total_pipe_ft)),
            ("PIPE INCL. WASTE (LF)", _lf(s.total_pipe_ft_with_waste)),
            ("FITTINGS (EA)", f"{s.fittings:,}"),
            *([("COUPLINGS, COMPUTED (EA)", f"{s.couplings:,}")] if s.couplings else []),
            ("FIXTURES (EA)", f"{s.fixtures:,}"),
            ("HANGERS (EA)", f"{hangers:,}"),
        ]
        if s.total_cost is not None:
            kpis.append(("PRICED TOTAL", f"${s.total_cost:,.2f}"))
        gap = 8.0
        width = (self.W - 2 * self.M - gap * (len(kpis) - 1)) / len(kpis)
        for i, (label, value) in enumerate(kpis):
            x = self.M + i * (width + gap)
            self._box(x, self.y, x + width, self.y + 42, fill=_BAND, stroke=_RULE)
            self._text(x + 8, self.y + 13, label, 6.5, bold=True, color=_MUTED)
            self._text(x + 8, self.y + 33, self.f.fit(value, 15, width - 16, True), 15, bold=True)
        self.y += 54

    def _systems(self) -> None:
        items = list(self.t.summary.by_system_ft.items())
        if not items:
            return
        self._text(self.M, self.y + 8, "PIPE BY SYSTEM", 7, bold=True, color=_MUTED)
        self.y += 14
        top = max(lf for _, lf in items) or 1.0
        col_w = (self.W - 2 * self.M - 24) / 2
        rows = math.ceil(len(items) / 2)
        for i, (code, lf) in enumerate(items):
            col, r = divmod(i, rows)
            x = self.M + col * (col_w + 24)
            y = self.y + r * 12
            rgb = _hex_to_rgb(_system_color(code))
            self._box(x, y + 2, x + 8, y + 10, fill=rgb)
            self._text(x + 13, y + 9, self.f.fit(system_name(code) or code, self.FS, 120), self.FS)
            bar_x, bar_w = x + 140, col_w - 140 - 64
            self._box(bar_x, y + 3, bar_x + bar_w, y + 9, fill=_BAND)
            self._box(bar_x, y + 3, bar_x + max(1.0, bar_w * lf / top), y + 9, fill=rgb)
            self._text(x + col_w, y + 9, f"{_lf(lf)} LF", self.FS, bold=True, right=True)
        self.y += rows * 12 + 12

    def _table_header(self) -> None:
        x = self.M
        self._box(self.M, self.y, self.W - self.M, self.y + 15, fill=_INK)
        for header, width, right in self.columns:
            self._text(x + width if right else x, self.y + 10.5, header, 7, bold=True, color=_WHITE, right=right)
            x += width + 8
        self.y += 17

    def _table(self) -> None:
        self._ensure(60)
        self._table_header()
        if not self.t.lines:
            self._text(self.M + 4, self.y + 10, "No takeoff items — nothing is counted yet.", self.FS, color=_MUTED)
            self.y += self.ROW_H + 6
            return
        titles = {"pipe": "PIPE", "fitting": "FITTINGS", "fixture": "FIXTURES", "hanger": "HANGERS / SUPPORTS"}
        totals: dict[str, float] = defaultdict(float)
        for line in self.t.lines:
            totals[line.category] += line.quantity
        couplings = self.t.summary.couplings
        current = None
        for line in self.t.lines:
            if line.category != current:
                current = line.category
                self._ensure(self.ROW_H * 2 + 4, table_header=True)
                total = totals[current]
                total_text = f"{_lf(total)} LF" if line.unit == "LF" else f"{int(round(total)):,} EA"
                if current == "fitting" and couplings:  # "206 EA" next to a 124 KPI needs explaining
                    total_text = f"{int(round(total)) - couplings:,} EA + {couplings:,} computed couplings"
                self._box(self.M, self.y, self.W - self.M, self.y + self.ROW_H, fill=_BAND)
                self._text(self.M + 4, self.y + 9.3, f"{titles.get(current, current.upper())}   ·   {total_text}",
                           7, bold=True)
                self.y += self.ROW_H + 1
            self._ensure(self.ROW_H, table_header=True)
            self._row(line)

    def _row(self, line: TakeoffLine) -> None:
        assert self.shape is not None
        lf = line.unit == "LF"
        cells: dict[str, str] = {
            "Description": line.description,
            "Qty": _lf(line.quantity) if lf else f"{int(round(line.quantity)):,}",
            "Unit": line.unit,
            "w/ Waste": _lf(line.quantity_with_waste) if lf else "",
            "Sticks": f"{line.sticks:,}" if line.sticks is not None else "",
            "Unit $": f"{line.unit_cost:,.2f}" if line.unit_cost is not None else "",
            "Extended $": f"{line.extended_cost:,.2f}" if line.extended_cost is not None else "",
            "Sheets": ", ".join(line.sheets),
        }
        x = self.M
        baseline = self.y + 9.2
        for header, width, right in self.columns:
            if header == "" and line.system:
                self._box(x + 2, self.y + 3, x + 8, self.y + 9, fill=_hex_to_rgb(_system_color(line.system)))
            elif header:
                text = self.f.fit(cells.get(header, ""), self.FS, width)
                muted = line.existing and header == "Description"
                self._text(x + width if right else x, baseline, text, self.FS, right=right,
                           color=_MUTED if muted else _INK)
            x += width + 8
        self.shape.draw_line((self.M, self.y + self.ROW_H), (self.W - self.M, self.y + self.ROW_H))
        self.shape.finish(color=_RULE, width=0.4, close_path=False)
        self.y += self.ROW_H

    def _notes(self) -> None:
        notes = [report_note(w) for w in self.t.warnings] + self.problems
        if not notes:
            return
        self.y += 10
        self._ensure(40)
        self._text(self.M, self.y + 9, "REVIEW NOTES", 7, bold=True, color=_MUTED)
        self.y += 16
        width = self.W - 2 * self.M - 12
        for note in notes:
            wrapped = self.f.wrap(note, self.FS, width)
            self._ensure(11 * len(wrapped))
            self._text(self.M, self.y + 8, "•", self.FS, bold=True)
            for i, text in enumerate(wrapped):
                self._text(self.M + 12, self.y + 8 + 11 * i, text, self.FS)
            self.y += 11 * len(wrapped) + 2

    def _footers(self) -> None:
        # Numbered against the whole file: the marked-up drawings already follow these pages.
        n = len(self.doc.pages)
        left = self.f.fit(f"{self.project}  ·  Piping takeoff summary", 7, self.W / 2)
        for i in range(self.count):
            self.page = self.doc.pages[i]
            self.shape = pdfdraw.Shape(self.H)
            self._text(self.M, self.H - self.M / 2, left, 7, color=_MUTED)
            self._text(self.W - self.M, self.H - self.M / 2, f"Page {i + 1} of {n}", 7, color=_MUTED, right=True)
            self._flush()


# ------------------------------------------------------------------ page markup

@dataclass
class _PageStats:
    pipe_ft: float = 0.0
    runs: int = 0
    existing_ft: float = 0.0
    unmeasured: int = 0
    by_system: dict[str, float] = field(default_factory=dict)
    fittings: dict[str, int] = field(default_factory=dict)  # marker kind -> count
    fixtures: int = 0
    not_counted: int = 0  # auto items in riser/detail views (shown faded)
    existing_fittings: int = 0  # existing (E) fittings left out of the takeoff (shown faded)


_MARKER_KIND = {
    "elbow_90": "circle", "elbow_45": "circle", "elbow_other": "circle",
    "tee": "diamond", "wye": "diamond", "cross": "diamond",
    "reducer": "triangle", "transition": "triangle",
}
_MARKER_LABEL = {"circle": "Elbow", "diamond": "Tee / wye / cross", "triangle": "Reducer / transition",
                 "square": "Other fitting"}


class _PageMarker:
    """Draws the takeoff overlay, legend and footer onto one copied drawing page.

    Item geometry is in display space (top-left origin after /Rotate); PDF drawing
    happens in unrotated page space (top-left of the visible page box, y down), so
    every point goes through the derotation matrix and text is rotated by the page's
    /Rotate to read upright on screen. ``view`` is the same page opened in the PDF
    engine (geometry, and a render for legend placement); the legend goes where it
    hides the least (see :meth:`_legend_rect`).
    """

    def __init__(self, doc: pikepdf.Pdf, page: pikepdf.Page, view: pdf_engine.Page, mp: MarkedPage, fonts: _Fonts,
                 project: str, takeoff: Takeoff, include_existing: bool) -> None:
        self.doc = doc
        self.page = page
        self.view = view
        self.mp = mp
        self.f = fonts
        self.project = project
        self.takeoff = takeoff
        self.include_existing = include_existing
        self.W = float(view.width)
        self.H = float(view.height)
        self.k = min(3.0, max(0.75, max(self.W, self.H) / 1224.0))  # stroke/text scale vs an 11x17 sheet
        self.box = view.box  # the page box, kept for stamp_page_number after the view is closed
        self.m = pdf_engine.invert(view.rotation_matrix)  # display -> unrotated page space
        self.rot = int(view.rotation) % 360
        self.ink = np.zeros((1, 1), dtype=np.float32)
        # Item geometry is relative to the stored sheet size, which normally equals the page's
        # display size. If it differs (e.g. the PDF's page box was edited since analysis), scale
        # proportionally; a swapped width/height means a rotation mismatch that scaling cannot fix.
        sw, sh = float(mp.sheet.width or 0), float(mp.sheet.height or 0)
        mismatch = sw > 0 and sh > 0 and (abs(sw - self.W) > 0.01 * self.W or abs(sh - self.H) > 0.01 * self.H)
        swapped = mismatch and abs(sw - self.H) <= 0.01 * self.H and abs(sh - self.W) <= 0.01 * self.W
        if mismatch:
            log.warning("marked pdf: sheet %s size %.0fx%.0f differs from page %.0fx%.0f",
                        mp.title_label, sw, sh, self.W, self.H)
        self.sx = self.W / sw if mismatch and not swapped else 1.0
        self.sy = self.H / sh if mismatch and not swapped else 1.0
        self.repeat_views = (set(mp.uncounted_views) if mp.uncounted_views is not None
                             else {v.id for v in mp.sheet.views if v.kind in REPEAT_VIEW_KINDS})
        self.stats = _PageStats()
        # Display-space overlay geometry, used to keep the legend off our own markup.
        self.overlay_lines: list[list[tuple[float, float]]] = []
        self.overlay_boxes: list[tuple[float, float, float, float]] = []

    # -- coordinate helpers
    def _xf(self, x: float, y: float) -> tuple[float, float]:
        """Display -> unrotated page space."""
        a, b, c, d, e, f = self.m
        return (x * a + y * c + e, x * b + y * d + f)

    def _pt(self, x: float, y: float) -> Optional[tuple[float, float]]:
        if not (math.isfinite(x) and math.isfinite(y)):
            return None
        return self._xf(x * self.sx, y * self.sy)

    def _rect(self, x0: float, y0: float, x1: float, y1: float) -> tuple[float, float, float, float]:
        return pdf_engine.transform_rect((min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)), self.m)

    def _text(self, shape: pdfdraw.Shape, x: float, y: float, text: str, size: float, *, bold: bool = False,
              color: tuple[float, float, float] = _INK) -> None:
        """Text with its baseline-left at display (x, y), upright on screen."""
        _text(shape, self._xf(x, y), text, size, bold=bold, color=color, rotate=self.rot)

    def _counted(self, view_id: Optional[int], source: str) -> bool:
        return source == "manual" or view_id is None or view_id not in self.repeat_views

    # -- main
    def draw(self) -> None:
        self.ink = self._ink_mask()  # display-space render of the clean page, before anything changes
        x0, _, _, y1 = self.box  # unrotated page space -> PDF: origin at the box's top-left
        shape = pdfdraw.Shape(y1, x0)
        self._draw_pipes(shape)
        self._draw_fittings(shape)
        self._draw_fixtures(shape)
        rows = self._legend_rows()
        self._draw_legend(shape, self._legend_rect(*self._legend_size(rows)), rows)
        self._draw_footer(shape)
        shape.commit(self.doc, self.page)

    def _draw_pipes(self, shape: pdfdraw.Shape) -> None:
        k = self.k
        for p in self.mp.pipes:
            try:
                pts = [self._pt(float(x), float(y)) for x, y in p.points]
                pts = [q for q in pts if q is not None]
                if len(pts) < 2:
                    continue
                system = (p.system or "UNKNOWN").upper()
                size = p.size_in if p.size_in and math.isfinite(p.size_in) and p.size_in > 0 else None
                width = k * (min(5.0, max(1.3, 1.0 + 0.45 * size)) if size else 1.6)
                measured = p.length_ft is not None and math.isfinite(p.length_ft) and p.length_ft >= 0
                in_view = not self._counted(p.view_id, p.source)  # riser/detail: repeats the plans
                counted = measured and not in_view and (self.include_existing or not p.existing)
                opacity = 0.62 if counted else 0.32
                shape.draw_polyline(pts)
                shape.finish(color=_hex_to_rgb(_system_color(system)), width=width, close_path=False, line_cap=1,
                             line_join=1, dashes=_dashes(width) if p.existing else None, stroke_opacity=opacity)
                self.overlay_lines.append(
                    [(x * self.sx, y * self.sy) for x, y in p.points if math.isfinite(x) and math.isfinite(y)]
                )
                if measured and in_view:
                    self.stats.by_system.setdefault(system, 0.0)
                    self.stats.not_counted += 1
                else:
                    self._tally_pipe(system, p.length_ft if measured else None, p.existing, counted)
            except Exception:
                log.debug("marked pdf: bad pipe %s", getattr(p, "id", "?"), exc_info=True)

    def _tally_pipe(self, system: str, length_ft: Optional[float], existing: bool, counted: bool) -> None:
        st = self.stats
        st.by_system.setdefault(system, 0.0)  # every drawn color gets a legend row
        if length_ft is None:
            st.unmeasured += 1
            return
        if existing:
            st.existing_ft += length_ft
        if counted:
            st.pipe_ft += length_ft
            st.runs += 1
            st.by_system[system] += length_ft

    def _marker(self, shape: pdfdraw.Shape, kind: str, x: float, y: float, r: float) -> None:
        """Marker centered at display (x, y); shapes are symmetric so rotation does not matter."""
        if kind == "circle":
            shape.draw_circle(self._xf(x, y), r)
        elif kind == "diamond":
            shape.draw_polyline([self._xf(x, y - r * 1.25), self._xf(x + r * 1.25, y), self._xf(x, y + r * 1.25),
                                 self._xf(x - r * 1.25, y), self._xf(x, y - r * 1.25)])
        elif kind == "triangle":
            shape.draw_polyline([self._xf(x, y - r * 1.2), self._xf(x + r * 1.15, y + r * 0.8),
                                 self._xf(x - r * 1.15, y + r * 0.8), self._xf(x, y - r * 1.2)])
        else:
            shape.draw_rect(self._rect(x - r, y - r, x + r, y + r))

    def _draw_fittings(self, shape: pdfdraw.Shape) -> None:
        r = 3.2 * self.k
        for ft in self.mp.fittings:
            try:
                x, y = float(ft.x) * self.sx, float(ft.y) * self.sy
                if not (math.isfinite(x) and math.isfinite(y)):
                    continue
                kind = _MARKER_KIND.get(ft.type, "square")
                # Same order as the takeoff: riser/detail view first, then existing (E).
                in_view = not self._counted(ft.view_id, ft.source)
                skip_existing = bool(getattr(ft, "existing", False)) and not self.include_existing
                counted = not in_view and not skip_existing
                self._marker(shape, kind, x, y, r)
                shape.finish(color=_WHITE, fill=_hex_to_rgb(_system_color((ft.system or "").upper())),
                             width=0.6 * self.k, fill_opacity=0.92 if counted else 0.35,
                             stroke_opacity=0.9 if counted else 0.35, close_path=True)
                self.overlay_boxes.append((x - r, y - r, x + r, y + r))
                if counted and (ft.type or "") == RISER_TYPE:
                    pass  # a riser mark: vertical pipe, not a fitting (nor an existing one)
                elif counted:
                    self.stats.fittings[kind] = self.stats.fittings.get(kind, 0) + 1
                elif in_view:
                    self.stats.not_counted += 1
                else:
                    self.stats.existing_fittings += 1
            except Exception:
                log.debug("marked pdf: bad fitting %s", getattr(ft, "id", "?"), exc_info=True)

    def _draw_fixtures(self, shape: pdfdraw.Shape) -> None:
        k = self.k
        pad = 2.0 * k
        size = 6.0 * k
        for fx in self.mp.fixtures:
            try:
                x0, y0, x1, y1 = (float(v) for v in fx.bbox)
                x0, x1 = sorted((x0 * self.sx, x1 * self.sx))
                y0, y1 = sorted((y0 * self.sy, y1 * self.sy))
                if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
                    continue
                counted = self._counted(fx.view_id, fx.source)
                rect = self._rect(x0 - pad, y0 - pad, x1 + pad, y1 + pad)
                shape.draw_rect(rect, radius=0.25)
                shape.finish(color=_FIXTURE_STROKE, fill=_FIXTURE_FILL, width=1.1 * k,
                             fill_opacity=0.28 if counted else 0.08, stroke_opacity=0.85 if counted else 0.35,
                             dashes=None if counted else "[2 2] 0")
                self.overlay_boxes.append((x0 - pad, y0 - pad, x1 + pad, y1 + pad))
                if counted:
                    self.stats.fixtures += 1
                else:
                    self.stats.not_counted += 1
                tag = (fx.tag or "").strip()
                if tag:
                    tw = self.f.width(tag, size, True)
                    bx0, by1 = x0 - pad, y0 - pad - 0.8 * k
                    shape.draw_rect(self._rect(bx0, by1 - size - 2 * k, bx0 + tw + 4 * k, by1), radius=0.3)
                    shape.finish(color=None, fill=_FIXTURE_STROKE, fill_opacity=0.85 if counted else 0.35)
                    self._text(shape, bx0 + 2 * k, by1 - 2.2 * k, tag, size, bold=True, color=_WHITE)
            except Exception:
                log.debug("marked pdf: bad fixture %s", getattr(fx, "id", "?"), exc_info=True)

    # -- legend
    def _legend_rows(self) -> list[tuple[str, Any, str]]:
        """(kind, payload, text) rows of the legend, in display order."""
        st = self.stats
        rows: list[tuple[str, Any, str]] = []
        order = {code: i for i, code in enumerate(SYSTEMS)}
        for code in sorted(st.by_system, key=lambda c: (order.get(c, len(order)), c)):
            lf = st.by_system[code]
            rows.append(("system", code, f"{system_name(code)}  {_lf(lf)} LF" if lf > 0 else f"{system_name(code)}"))
        if st.existing_ft > 0 or any(p.existing for p in self.mp.pipes):
            note = "counted" if self.include_existing else "not counted"
            rows.append(("existing", None, f"Existing, {note}  {_lf(st.existing_ft)} LF"))
        if st.unmeasured:
            runs = "pipe" if st.unmeasured == 1 else "pipes"
            rows.append(("unmeasured", None, f"No length (not to scale)  {st.unmeasured} {runs}"))
        for kind in ("circle", "diamond", "triangle", "square"):
            if st.fittings.get(kind):
                rows.append(("marker", kind, f"{_MARKER_LABEL[kind]}  {st.fittings[kind]:,}"))
        if st.fixtures:
            rows.append(("fixture", None, f"Fixture / equipment  {st.fixtures:,}"))
        if st.not_counted:
            rows.append(("faded", None, f"Riser / detail view items (not counted)  {st.not_counted:,}"))
        if st.existing_fittings:
            rows.append(("faded", None, f"Existing fittings (not counted)  {st.existing_fittings:,}"))
        if not rows:
            rows.append(("empty", None, "No takeoff items on this sheet"))
        return rows

    def _legend_size(self, rows: Sequence[tuple[str, Any, str]]) -> tuple[float, float]:
        k = self.k * _LEGEND_SCALE
        fs = 7.0 * k
        text_w = max([self.f.width(text, fs) for _, _, text in rows] + [self.f.width("TAKEOFF MARKUP", fs, True)])
        return text_w + 36 * k, (16 + 11 * len(rows) + 5) * k

    def _legend_rect(self, w: float, h: float) -> tuple[float, float, float, float]:
        """Least-cluttered spot along the sheet edges for a ``w`` x ``h`` legend (display space).

        Candidates slide along the four edges inside the sheet margin. Each is scored
        by how much drawing ink (from a low-res render of the un-marked page) and how
        much of our own overlay it would cover, with mild penalties for the usual
        title-block zone (right strip / bottom-right) and for non-corner spots.
        """
        k = self.k
        margin = max(0.035 * min(self.W, self.H), 14.0)
        footer = 18.0 * k
        w = max(1.0, min(w, self.W - 2 * margin))
        h = max(1.0, min(h, self.H - 2 * margin - footer))
        x_lo, x_hi = margin, max(margin, self.W - margin - w)
        y_lo, y_hi = margin, max(margin, self.H - margin - footer - h)
        xs, ys = np.linspace(x_lo, x_hi, 9), np.linspace(y_lo, y_hi, 7)
        candidates = sorted(
            {(float(x), y_lo) for x in xs} | {(float(x), y_hi) for x in xs}
            | {(x_lo, float(y)) for y in ys} | {(x_hi, float(y)) for y in ys}
        )
        clutter = self._clutter(candidates, w, h)
        best, best_score = (x_lo, y_lo), math.inf
        for (x, y), frac in zip(candidates, clutter):
            cx, cy = x + w / 2, y + h / 2
            score = frac
            score += 0.02 if cx > 0.8 * self.W else 0.0  # right-hand title strip
            score += 0.03 if cx > 0.6 * self.W and cy > 0.6 * self.H else 0.0  # bottom-right title block
            score += 0.0 if (x in (x_lo, x_hi) and y in (y_lo, y_hi)) else 0.004  # corners read best
            score += 0.001 * ((x - x_lo) / self.W + (y - y_lo) / self.H)  # deterministic tie-break
            if score < best_score:
                best, best_score = (x, y), score
        return (best[0], best[1], best[0] + w, best[1] + h)

    def _grid(self) -> tuple[float, int, int]:
        """(zoom, width, height) of the coarse display-space raster used for legend placement."""
        zoom = min(1.0, 360.0 / max(self.W, self.H))
        return zoom, max(1, int(math.ceil(self.W * zoom))), max(1, int(math.ceil(self.H * zoom)))

    def _ink_mask(self) -> np.ndarray:
        """Dark pixels of the un-marked page on the placement grid (all clear if rendering fails)."""
        zoom, gw, gh = self._grid()
        mask = np.zeros((gh, gw), dtype=np.float32)
        try:
            img = self.view.render(zoom * 72.0, gray=True, annots=False)
            hh, ww = min(gh, img.shape[0]), min(gw, img.shape[1])
            mask[:hh, :ww] = img[:hh, :ww] < 225  # thin anti-aliased linework renders light grey here
        except Exception:
            log.debug("marked pdf: page render for legend placement failed", exc_info=True)
        return mask

    def _clutter(self, origins: Sequence[tuple[float, float]], w: float, h: float) -> list[float]:
        """Covered-clutter fraction for a ``w`` x ``h`` box at each origin (summed-area table)."""
        zoom, gw, gh = self._grid()
        weight = self.ink.copy()
        overlay = np.zeros((gh, gw), dtype=np.uint8)
        for line in self.overlay_lines:
            pts = np.round(np.asarray(line, dtype=np.float64) * zoom).astype(np.int32)
            cv2.polylines(overlay, [pts.reshape(-1, 1, 2)], False, 1, thickness=2)
        for x0, y0, x1, y1 in self.overlay_boxes:
            cv2.rectangle(overlay, (int(x0 * zoom), int(y0 * zoom)), (int(x1 * zoom), int(y1 * zoom)), 1, thickness=-1)
        weight += 3.0 * overlay  # never hide our own markup
        sat = np.zeros((gh + 1, gw + 1), dtype=np.float64)
        sat[1:, 1:] = weight.cumsum(0).cumsum(1)
        out = []
        for x, y in origins:
            c0, r0 = int(np.clip(x * zoom, 0, gw)), int(np.clip(y * zoom, 0, gh))
            c1, r1 = int(np.clip((x + w) * zoom, 0, gw)), int(np.clip((y + h) * zoom, 0, gh))
            area = (c1 - c0) * (r1 - r0)
            total = sat[r1, c1] - sat[r0, c1] - sat[r1, c0] + sat[r0, c0]
            out.append(float(total / area) if area > 0 else 1.0)
        return out

    def _draw_legend(self, shape: pdfdraw.Shape, rect: tuple[float, float, float, float],
                     rows: Sequence[tuple[str, Any, str]]) -> None:
        k = self.k * _LEGEND_SCALE
        fs = 7.0 * k
        rx0, ry0, rx1, ry1 = rect
        shape.draw_rect(self._rect(rx0, ry0, rx1, ry1))
        shape.finish(color=_INK, fill=_WHITE, width=0.8 * k, fill_opacity=0.93)
        self._text(shape, rx0 + 7 * k, ry0 + 12 * k, "TAKEOFF MARKUP", fs, bold=True)
        y = ry0 + 16 * k
        sx0, sx1 = rx0 + 7 * k, rx0 + 25 * k
        for kind, payload, text in rows:
            cy = y + 6.5 * k
            if y + 11 * k > ry1 + 0.5:
                break
            if kind in ("system", "existing", "unmeasured"):
                color = _hex_to_rgb(_system_color(payload)) if kind == "system" else _MUTED
                shape.draw_line(self._xf(sx0, cy), self._xf(sx1, cy))
                shape.finish(color=color, width=2.6 * k, line_cap=1, close_path=False,
                             dashes=_dashes(2.6 * k) if kind == "existing" else None,
                             stroke_opacity=0.32 if kind == "unmeasured" else 0.8)
            elif kind == "marker":
                self._marker(shape, payload, (sx0 + sx1) / 2, cy, 3.0 * k)
                shape.finish(color=_WHITE, fill=_MUTED, width=0.5 * k, close_path=True)
            elif kind in ("fixture", "faded"):
                shape.draw_rect(self._rect(sx0 + 3 * k, cy - 3.5 * k, sx1 - 3 * k, cy + 3.5 * k), radius=0.25)
                shape.finish(color=_FIXTURE_STROKE, fill=_FIXTURE_FILL, width=0.9 * k,
                             fill_opacity=0.35 if kind == "fixture" else 0.08,
                             stroke_opacity=1.0 if kind == "fixture" else 0.35,
                             dashes=None if kind == "fixture" else "[2 2] 0")
            text = self.f.fit(text, fs, rx1 - (sx1 + 5 * k) - 5 * k)
            self._text(shape, sx1 + 5 * k, cy + 2.4 * k, text, fs)
            y += 11 * k

    # -- footer
    def _draw_footer(self, shape: pdfdraw.Shape) -> None:
        k = self.k
        fs = 7.0 * k
        sheet = self.mp.sheet
        st = self.stats
        label = self.mp.title_label
        title = f"{label} — {sheet.title}" if sheet.title else label
        scale = provisional_scale_text(sheet.scale) or sheet.scale.text or (
            "calibrated" if sheet.scale.source == "calibrated" else ("NTS" if sheet.scale.nts else "not set"))
        n_fit = sum(st.fittings.values())
        runs = f"{st.runs} {'pipe' if st.runs == 1 else 'pipes'}"
        pipe = f"Pipe {_lf(st.pipe_ft)} LF ({runs})"
        existing = None
        if st.existing_ft > 0:
            # Existing (E) pipe is counted only when the takeoff includes it; say which.
            if self.include_existing:
                pipe = f"Pipe {_lf(st.pipe_ft)} LF ({runs}, incl. {_lf(st.existing_ft)} LF existing)"
            else:
                existing = f"Existing {_lf(st.existing_ft)} LF not counted"
        parts = [
            title,
            pipe,
            f"Fittings {n_fit:,}",
            f"Fixtures {st.fixtures:,}",
            *([existing] if existing else []),
            f"Scale {scale}",
        ]
        if not sheet.included:
            parts.append("NOT INCLUDED IN TAKEOFF")
        parts.append(f"{self.project} · {_date_text(self.takeoff.generated_at)}")
        text = "   |   ".join(parts)
        # Room on the right for the page number (stamp_page_number, once the summary is in).
        max_w = self.W - 2 * max(10.0, 0.012 * self.W) - 10 * k - self._page_number_width() - 6 * k
        text = self.f.fit(text, fs, max_w)
        x0 = max(10.0, 0.012 * self.W)
        y1 = self.H - max(4.0, 0.006 * self.H)
        box = (x0, y1 - 12 * k, x0 + self.f.width(text, fs) + 10 * k, y1)
        shape.draw_rect(self._rect(*box))
        shape.finish(color=_RULE, fill=_WHITE, width=0.5 * k, fill_opacity=0.9)
        self._text(shape, x0 + 5 * k, y1 - 3.8 * k, text, fs, bold=False)

    def _page_number_width(self, text: str = "Page 999 of 999") -> float:
        return self.f.width(text, 7.0 * self.k) + 10 * self.k

    def stamp_page_number(self, number: int, total: int) -> None:
        """"Page 5 of 8" at the bottom right, in a box like the footer's (after the summary is
        written, when the page's place in the file is known)."""
        k = self.k
        fs = 7.0 * k
        text = f"Page {number} of {total}"
        x1 = self.W - max(10.0, 0.012 * self.W)
        y1 = self.H - max(4.0, 0.006 * self.H)
        box = (x1 - self._page_number_width(text), y1 - 12 * k, x1, y1)
        x0, _, _, top = self.box
        shape = pdfdraw.Shape(top, x0)
        shape.draw_rect(self._rect(*box))
        shape.finish(color=_RULE, fill=_WHITE, width=0.5 * k, fill_opacity=0.9)
        self._text(shape, box[0] + 5 * k, y1 - 3.8 * k, text, fs, bold=False)
        shape.commit(self.doc, self.page)

