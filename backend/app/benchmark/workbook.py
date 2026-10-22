"""The comparison as an Excel workbook (``GET /api/benchmarks/{id}/comparison.xlsx``).

Tabs: **Summary** (key figures, pipe by system, acceptance checklist), **Comparison**
(every row with takeoff, manual, difference, status, takeoff sheets and the manual rows it comes
from), **Manual lines** (each spreadsheet row as it was read, with the reason when not
compared) and **Correction effort**. Styled like the takeoff export; strings are always
written as text, never as formulas.
"""
from __future__ import annotations

import io
from datetime import datetime
from typing import Any, Optional, Sequence

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE, Cell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from app.benchmark.compare import STATUS_LABELS
from app.schemas_benchmark import Comparison, ManualLine

_HEADER_FONT = Font(bold=True, color="FFFFFF")
_HEADER_FILL = PatternFill("solid", fgColor="1F2937")
_TOTAL_FONT = Font(bold=True)
_TOTAL_FILL = PatternFill("solid", fgColor="F3F4F6")
_TITLE_FONT = Font(bold=True, size=16, color="111827")
_SECTION_FONT = Font(bold=True, size=12, color="111827")
_LABEL_FONT = Font(color="6B7280")
_STATUS_FILLS = {
    "match": ("166534", "DCFCE7"),
    "over": ("92400E", "FEF3C7"),
    "under": ("92400E", "FEF3C7"),
    "missing": ("991B1B", "FEE2E2"),
    "extra": ("5B21B6", "EDE9FE"),
}
_RESULT_FILLS = {"Pass": ("166534", "DCFCE7"), "Fail": ("991B1B", "FEE2E2"), "To confirm": ("374151", "F3F4F6")}
LF = "#,##0.0"
EA = "#,##0"
PCT = '+0.0"%";-0.0"%";0.0"%"'


def _set(cell: Cell, value: Any, fmt: Optional[str] = None) -> Cell:
    if isinstance(value, str):
        value = ILLEGAL_CHARACTERS_RE.sub("", value)
    cell.value = value
    if isinstance(value, str) and value.startswith("="):
        cell.data_type = "s"
    if fmt:
        cell.number_format = fmt
    return cell


def _header(ws: Worksheet, row: int, headers: Sequence[str]) -> None:
    for i, h in enumerate(headers, start=1):
        c = _set(ws.cell(row=row, column=i), h)
        c.font = _HEADER_FONT
        c.fill = _HEADER_FILL
        c.alignment = Alignment(vertical="center", wrap_text=True)


def _widths(ws: Worksheet, widths: Sequence[float]) -> None:
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w


def _status_cell(cell: Cell, status: str) -> None:
    _set(cell, STATUS_LABELS.get(status, status))
    fg, bg = _STATUS_FILLS.get(status, ("374151", "F3F4F6"))
    cell.font = Font(bold=True, color=fg)
    cell.fill = PatternFill("solid", fgColor=bg)


def to_xlsx(comparison: Comparison, lines: Sequence[ManualLine], project_name: str, benchmark_name: str) -> bytes:
    wb = Workbook()
    _summary(wb.active, comparison, project_name, benchmark_name)
    _rows(wb.create_sheet("Comparison"), comparison)
    _lines(wb.create_sheet("Manual lines"), lines, comparison)
    _effort(wb.create_sheet("Correction effort"), comparison)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _summary(ws: Worksheet, c: Comparison, project_name: str, benchmark_name: str) -> None:
    ws.title = "Summary"
    _set(ws["A1"], f"Takeoff comparison — {project_name}").font = _TITLE_FONT
    _set(ws["A2"], f"Manual takeoff: {benchmark_name}").font = _LABEL_FONT
    generated = c.generated_at.astimezone().strftime("%Y-%m-%d %H:%M") if isinstance(c.generated_at, datetime) else ""
    _set(ws["A3"], f"Generated {generated}. Existing work {'included' if c.include_existing else 'left out'}.").font = _LABEL_FONT
    s = c.settings
    _set(ws["A4"], (
        f"Tolerances: pipe ±{s.pipe_tolerance_pct:g}% or ±{s.pipe_tolerance_lf:g} LF; fittings ±{s.fitting_tolerance_pct:g}%; "
        f"valves ±{s.valve_tolerance_pct:g}%; fixtures ±{s.fixture_tolerance_pct:g}% (0 = exact)."
    )).font = _LABEL_FONT

    row = 6
    _set(ws.cell(row=row, column=1), "Totals").font = _SECTION_FONT
    row += 1
    _header(ws, row, ["Category", "Unit", "Takeoff", "Manual", "Difference", "Difference %", "Status", "Rows matching"])
    for t in c.categories:
        row += 1
        fmt = LF if t.unit == "LF" else EA
        _set(ws.cell(row=row, column=1), t.label)
        _set(ws.cell(row=row, column=2), t.unit)
        _set(ws.cell(row=row, column=3), t.ours, fmt)
        _set(ws.cell(row=row, column=4), t.theirs, fmt)
        _set(ws.cell(row=row, column=5), t.difference, fmt)
        _set(ws.cell(row=row, column=6), t.difference_pct, PCT)
        _status_cell(ws.cell(row=row, column=7), t.status)
        _set(ws.cell(row=row, column=8), f"{t.rows_matched} of {t.rows}")

    row += 2
    _set(ws.cell(row=row, column=1), "Pipe by system").font = _SECTION_FONT
    row += 1
    _header(ws, row, ["System", "Unit", "Takeoff", "Manual", "Difference", "Difference %", "Status", "Sizes matching"])
    for t in c.systems:
        row += 1
        _set(ws.cell(row=row, column=1), t.label)
        _set(ws.cell(row=row, column=2), "LF")
        _set(ws.cell(row=row, column=3), t.ours, LF)
        _set(ws.cell(row=row, column=4), t.theirs, LF)
        _set(ws.cell(row=row, column=5), t.difference, LF)
        _set(ws.cell(row=row, column=6), t.difference_pct, PCT)
        _status_cell(ws.cell(row=row, column=7), t.status)
        _set(ws.cell(row=row, column=8), f"{t.rows_matched} of {t.rows}")

    row += 2
    _set(ws.cell(row=row, column=1), "Proposed acceptance checklist (thresholds to agree with the client)").font = _SECTION_FONT
    row += 1
    _header(ws, row, ["Criterion", "Proposed threshold", "How it is measured", "This project", "Result"])
    for a in c.acceptance:
        row += 1
        _set(ws.cell(row=row, column=1), a.criterion)
        _set(ws.cell(row=row, column=2), a.threshold)
        _set(ws.cell(row=row, column=3), a.method)
        _set(ws.cell(row=row, column=4), a.measured)
        result = "Pass" if a.passed is True else "Fail" if a.passed is False else "To confirm"
        cell = _set(ws.cell(row=row, column=5), result)
        fg, bg = _RESULT_FILLS[result]
        cell.font = Font(bold=True, color=fg)
        cell.fill = PatternFill("solid", fgColor=bg)
        for col in range(1, 5):
            ws.cell(row=row, column=col).alignment = Alignment(wrap_text=True, vertical="top")

    if c.notes:
        row += 2
        _set(ws.cell(row=row, column=1), "Notes").font = _SECTION_FONT
        for note in c.notes:
            row += 1
            _set(ws.cell(row=row, column=1), note).font = _LABEL_FONT
    _widths(ws, [34, 30, 44, 34, 12, 13, 16, 15])


def _rows(ws: Worksheet, c: Comparison) -> None:
    headers = [
        "Category", "System", "Size", "Item", "Existing", "Unit", "Takeoff", "Manual", "Difference", "Difference %",
        "Status", "Takeoff sheets", "Takeoff material", "Manual rows", "Manual descriptions",
    ]
    _header(ws, 1, headers)
    r = 1
    for row in c.rows:
        r += 1
        fmt = LF if row.unit == "LF" else EA
        values = [
            row.category.capitalize(), row.system_name or ("All systems" if row.category in ("fitting", "valve") else ""),
            row.size_label or "", row.item_name or row.label, "Yes" if row.existing else "", row.unit,
        ]
        for i, v in enumerate(values, start=1):
            _set(ws.cell(row=r, column=i), v)
        _set(ws.cell(row=r, column=7), row.ours, fmt)
        _set(ws.cell(row=r, column=8), row.theirs, fmt)
        _set(ws.cell(row=r, column=9), row.difference, fmt)
        _set(ws.cell(row=r, column=10), row.difference_pct, PCT)
        _status_cell(ws.cell(row=r, column=11), row.status)
        _set(ws.cell(row=r, column=12), ", ".join(
            f"{k} ({v:g})" for k, v in row.our_by_sheet.items()
        ) or ", ".join(row.our_sheets))
        _set(ws.cell(row=r, column=13), row.our_material or "")
        _set(ws.cell(row=r, column=14), ", ".join(f"{ref.worksheet}!{ref.row}" for ref in row.manual_refs))
        _set(ws.cell(row=r, column=15), " | ".join(dict.fromkeys(ref.text for ref in row.manual_refs)))
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(r, 2)}"
    _widths(ws, [10, 26, 8, 22, 9, 6, 11, 11, 11, 12, 16, 30, 26, 22, 50])


def _lines(ws: Worksheet, lines: Sequence[ManualLine], c: Comparison) -> None:
    headers = [
        "Worksheet", "Row", "Description as written", "Read as", "System", "Size", "Item", "Quantity", "Unit",
        "Existing", "Compared", "Reason not compared", "How it was read",
    ]
    _header(ws, 1, headers)
    skipped = {(line.worksheet, line.row): line for line in c.not_compared}
    r = 1
    for line in lines:
        r += 1
        final = skipped.get((line.worksheet, line.row), line)
        values = [
            line.worksheet, line.row, line.text, (line.category or "").capitalize(), line.system or "", line.size_label or "",
            (line.item_type or "").replace("_", " "), line.quantity, line.unit or "", "Yes" if line.existing else "",
            "Yes" if final.compared else "No", final.reason or "", " ".join(line.notes),
        ]
        for i, v in enumerate(values, start=1):
            _set(ws.cell(row=r, column=i), v, LF if i == 8 and line.unit == "LF" else (EA if i == 8 else None))
        if not final.compared:
            for col in range(1, len(headers) + 1):
                ws.cell(row=r, column=col).font = _LABEL_FONT
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(r, 2)}"
    _widths(ws, [16, 6, 44, 10, 9, 8, 16, 10, 6, 9, 10, 50, 50])


def _effort(ws: Worksheet, c: Comparison) -> None:
    e = c.correction
    _set(ws["A1"], "Correction effort").font = _SECTION_FONT
    if e is None:
        _set(ws["A2"], "No corrections recorded.").font = _LABEL_FONT
        return
    _set(ws["A2"], e.note).font = _LABEL_FONT
    _header(ws, 4, ["Sheet", "Added", "Edited", "Deleted", "Verified", "Other changes", "Active minutes"])
    r = 4
    for s in e.sheets:
        r += 1
        values = [s.sheet, s.additions, s.edits, None if e.deletions is None else s.deletions, s.verified, s.other, s.active_minutes]
        for i, v in enumerate(values, start=1):
            _set(ws.cell(row=r, column=i), v)
    r += 1
    totals = ["Total", e.additions, e.edits, e.deletions, e.verified, sum(s.other for s in e.sheets), e.active_minutes]
    for i, v in enumerate(totals, start=1):
        cell = _set(ws.cell(row=r, column=i), v)
        cell.font = _TOTAL_FONT
        cell.fill = _TOTAL_FILL
    _widths(ws, [24, 10, 10, 10, 10, 14, 15])
