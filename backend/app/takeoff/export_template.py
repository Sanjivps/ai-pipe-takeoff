"""Client Excel templates: find where the takeoff goes, then fill it.

An estimator's company form (``.xlsx``) usually has a header block (logo, company, project,
date), a row of column headers, a block of empty styled rows, and often a totals row or a
signature block below. This module:

* **detects the layout** (:func:`detect_layout`): the worksheet and header row whose cells
  best match our fields (fuzzy: "Desc.", "Qty", "U/M", "Pipe Size", "Qty w/ Waste" …), the
  first data row, and the column of each field;
* **finds the data block** (:func:`data_block`): the rows between the header and the first
  totals row (a "Total" label or a ``SUM``-style formula over a range) or the first content
  after a blank row (notes, signatures);
* **fills it** (:func:`fill_template`): one row per takeoff line in the mapped columns. When
  the block is too short, rows are inserted above the footer and everything below moves down
  consistently: formulas on every sheet (a ``SUM`` ending at the block's last row grows with
  it), merged cells, row heights, conditional formats, data validation, images and charts,
  tables, defined names, the print area and page breaks. New rows take the style (and
  per-row formulas of unmapped columns, e.g. ``=E8*F8``) of the first data row. Unused sample
  values in mapped columns are cleared; everything outside the data block is left as it was.
  ``{{project}}``, ``{{client}}``, ``{{date}}`` and ``{{status}}`` placeholders, and empty
  cells right of "Project:", "Client:", "Date:" or "Status:" labels above the header, are
  filled in.

openpyxl keeps cell styles, formulas, merged cells, images (with Pillow installed), charts,
conditional formats and data validation; it drops shapes / text boxes and header/footer
pictures, which :func:`package_warnings` reports in plain words. Pure functions: bytes in,
bytes out.
"""
from __future__ import annotations

import io
import re
import warnings
import zipfile
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from copy import copy
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from difflib import SequenceMatcher
from typing import Any, Optional

from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE, Cell, MergedCell
from openpyxl.formatting.formatting import ConditionalFormattingList
from openpyxl.formula.tokenizer import Token, Tokenizer
from openpyxl.formula.translate import Translator
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.cell_range import CellRange, MultiCellRange
from openpyxl.worksheet.merge import MergedCellRange
from openpyxl.worksheet.worksheet import Worksheet

from app import timefmt
from app.schemas import Takeoff, TakeoffLine
from app.schemas_exports import ExportTemplate, column_index

__all__ = [
    "MAX_TEMPLATE_BYTES",
    "Layout",
    "TemplateError",
    "data_block",
    "detect_columns",
    "detect_layout",
    "field_value",
    "fill_template",
    "header_cells",
    "load_template",
    "package_warnings",
    "preview_rows",
]

MAX_TEMPLATE_BYTES = 10 * 1024 * 1024
_MAX_UNPACKED_BYTES = 120 * 1024 * 1024  # zip-bomb guard: the XML openpyxl would have to parse
_SCAN_ROWS = 60  # header search depth
_SCAN_COLS = 60
_MAX_COLS = 200  # columns styled / formula-copied per written row


_SHAPE_RE = re.compile(rb"<(?:\w+:)?(?:sp|grpSp|cxnSp)[\s>/]")  # shapes, groups, connectors (not spPr)


class TemplateError(ValueError):
    """A template problem, worded for the estimator."""


# ============================================================== loading

def package_warnings(data: bytes) -> list[str]:
    """Check the file is a usable .xlsx and list what will not carry over (plain sentences).

    Raises :class:`TemplateError` for files that cannot be used at all.
    """
    if len(data) > MAX_TEMPLATE_BYTES:
        raise TemplateError(f"The template is larger than {MAX_TEMPLATE_BYTES // (1024 * 1024)} MB.")
    if data[:2] == b"\xd0\xcf":
        raise TemplateError("This is an old-style .xls workbook. Open it in Excel and save it as .xlsx, then upload it.")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise TemplateError("This file is not an Excel workbook (.xlsx).") from exc
    with zf:
        names = set(zf.namelist())
        if "xl/workbook.xml" not in names:
            raise TemplateError("This file is not an Excel workbook (.xlsx).")
        if sum(info.file_size for info in zf.infolist()) > _MAX_UNPACKED_BYTES:
            raise TemplateError("This workbook is too large to use as a template.")
        types = zf.read("[Content_Types].xml").decode("utf-8", "replace") if "[Content_Types].xml" in names else ""
        if "xl/vbaProject.bin" in names or "macroEnabled" in types:
            raise TemplateError("Macro-enabled workbooks can't be used. Save a copy as .xlsx (no macros) and upload that.")
        notes: list[str] = []
        drawings = [n for n in names if n.startswith("xl/drawings/drawing") and n.endswith(".xml")]
        if any(_SHAPE_RE.search(zf.read(n)) for n in drawings):
            notes.append("Text boxes and shapes in the template are not kept in the export; pictures and charts are.")
        if any(n.startswith("xl/drawings/vmlDrawing") for n in names) and any(
            b"legacyDrawingHF" in zf.read(n) for n in names if n.startswith("xl/worksheets/sheet")
        ):
            notes.append("Pictures in the page header or footer are not kept in the export.")
        if any(n.startswith("xl/pivotTables/") for n in names):
            notes.append("Pivot tables in the template are not refreshed by the export.")
    return notes


def load_template(data: bytes) -> tuple[Workbook, list[str]]:
    """Open template bytes with openpyxl; returns the workbook and plain-language warnings."""
    notes = package_warnings(data)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            wb = load_workbook(io.BytesIO(data), rich_text=False)
        except Exception as exc:  # corrupt XML, unsupported parts
            raise TemplateError("The workbook could not be read. Open it in Excel, save it again as .xlsx and retry.") \
                from exc
    for w in caught:
        text = str(w.message)
        if "extension is not supported" in text:
            what = text.split(" extension")[0].strip() or "Some Excel features"
            notes.append(f"{what} rules from newer Excel versions are not kept in the export.")
        elif "Pillow" in text or "image" in text.lower():
            notes.append("Pictures in the template could not be kept (image support is not installed on the server).")
    if not wb.worksheets:
        raise TemplateError("The workbook has no worksheets.")
    return wb, list(dict.fromkeys(notes))


def worksheet(wb: Workbook, name: str) -> Worksheet:
    for ws in wb.worksheets:
        if ws.title == name:
            return ws
    for ws in wb.worksheets:
        if ws.title.casefold() == name.casefold():
            return ws
    raise TemplateError(f"The template has no worksheet named “{name}”.")


# ============================================================== header matching

_PRICE_WORDS = frozenset({
    "cost", "costs", "price", "prices", "pricing", "amount", "extended", "ext", "extension", "labor", "labour",
    "hours", "hrs", "hr", "rate", "dollars", "usd", "markup", "tax", "value", "subtotal", "margin", "bid",
})

#: Field -> header synonyms (normalized: lower case, words only; "#" reads "no", "w/" reads "with").
FIELD_SYNONYMS: dict[str, tuple[str, ...]] = {
    "line_no": ("item", "item no", "item number", "no", "line", "line no", "line number", "ln", "row", "seq",
                "sequence", "ref no", "item ref"),
    "category": ("category", "cat", "class", "group", "item category", "work type"),
    "description": ("description", "desc", "item description", "material description", "description of work",
                    "line item", "product", "product description", "part description", "items", "item name",
                    "scope", "component description", "takeoff item"),
    "system": ("system code", "sys", "sys code", "service code", "system abbreviation", "system abbr", "code"),
    "system_name": ("system", "system name", "service", "piping system", "system description", "system type"),
    "size_label": ("size", "pipe size", "nominal size", "dia", "diameter", "nps", "main size", "size 1",
                   "run size", "size in", "nominal dia"),
    "size2_label": ("size 2", "branch size", "reducing size", "outlet size", "reduced size", "second size",
                    "branch", "size2", "branch reducing size", "reducer size"),
    "material": ("material", "pipe material", "mat", "mat l", "material type", "material spec", "spec",
                 "specification", "pipe type", "pipe spec"),
    "item_type": ("type", "item type", "fitting type", "fixture type", "type code", "component", "component type"),
    "quantity": ("qty", "quantity", "qnty", "count", "takeoff qty", "net qty", "measured qty", "takeoff quantity",
                 "net quantity", "measured quantity", "qty net", "quantity takeoff"),
    "unit": ("unit", "units", "uom", "u m", "um", "unit of measure", "measure", "u o m", "unit measure"),
    "quantity_with_waste": ("qty with waste", "quantity with waste", "total qty", "order qty", "qty incl waste",
                            "gross qty", "adjusted qty", "total quantity", "purchase qty", "qty plus waste",
                            "quantity incl waste", "order quantity", "qty including waste", "gross quantity"),
    "sticks": ("sticks", "lengths", "pcs", "pieces", "joints", "no of sticks", "full lengths", "stick count",
               "no sticks", "number of sticks"),
    "existing": ("existing", "exist", "new existing", "new or existing", "existing new", "e", "existing work"),
    "sheets": ("sheets", "sheet", "sheet no", "sheet number", "drawing", "drawings", "dwg", "dwg no", "drawing no",
               "drawing ref", "reference", "ref", "source", "plan ref", "sheet ref", "dwg ref", "drawing number",
               "plan sheet", "sheet s"),
    "tag": ("tag", "mark", "fixture tag", "plan tag", "symbol", "tag no", "fixture mark", "equipment tag",
            "plan mark"),
    "notes": ("notes", "note", "remarks", "comments", "comment", "remark", "memo"),
}

#: Priority when two fields score the same on one column (lower first).
_FIELD_PRIORITY = {f: i for i, f in enumerate((
    "description", "quantity", "unit", "size_label", "material", "system_name", "quantity_with_waste", "line_no",
    "size2_label", "system", "item_type", "tag", "existing", "sheets", "sticks", "category", "notes",
))}
_MATCH_THRESHOLD = 0.8


def normalize_header(text: Any) -> str:
    """'Qty w/ Waste' -> 'qty with waste', 'Item #' -> 'item no', 'U/M' -> 'u m'."""
    if text is None:
        return ""
    s = str(text).lower().replace("\n", " ")
    s = re.sub(r"\bw/\s*", "with ", s)
    s = s.replace("#", " no ").replace("&", " and ").replace("’", "'")
    bare = re.sub(r"\(.*?\)", " ", s)  # "Qty (LF)" -> "qty", but "(E)" alone stays "e"
    s = bare if re.sub(r"[^a-z0-9]+", "", bare) else s
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def _score(header: str, synonym: str) -> float:
    if header == synonym:
        return 1.0
    h_tokens, s_tokens = header.split(), synonym.split()
    if sorted(h_tokens) == sorted(s_tokens):
        return 0.95
    score = 0.0
    if len(header) >= 3 and len(synonym) >= 3:
        score = SequenceMatcher(None, header, synonym).ratio() * 0.95
    if s_tokens and set(s_tokens) <= set(h_tokens) and len(h_tokens) <= len(s_tokens) + 2:
        score = max(score, 0.86 - 0.03 * (len(h_tokens) - len(s_tokens)))
    return score


def field_scores(header_text: Any) -> dict[str, float]:
    """Best score of every field for one header cell (empty for pricing / blank headers)."""
    header = normalize_header(header_text)
    if not header or set(header.split()) & _PRICE_WORDS:
        return {}
    out: dict[str, float] = {}
    for fld, synonyms in FIELD_SYNONYMS.items():
        best = max(_score(header, s) for s in synonyms)
        if best >= _MATCH_THRESHOLD:
            out[fld] = best
    return out


def detect_columns(headers: Mapping[int, Any]) -> dict[str, int]:
    """Our field -> column index for one header row (``{column index: header text}``).

    Greedy best-first assignment: every field and every column is used at most once.
    """
    pairs: list[tuple[float, int, int, str]] = []
    for col, text in headers.items():
        for fld, score in field_scores(text).items():
            pairs.append((-score, _FIELD_PRIORITY.get(fld, 99), col, fld))
    pairs.sort()
    taken_cols: set[int] = set()
    out: dict[str, int] = {}
    for _, _, col, fld in pairs:
        if fld in out or col in taken_cols:
            continue
        out[fld] = col
        taken_cols.add(col)
    # A lone "Item" column next to no "Description" is the description, not a line number.
    if "description" not in out and "line_no" in out:
        header = normalize_header(headers.get(out["line_no"]))
        if header in ("item", "items", "item name", "line item"):
            out["description"] = out.pop("line_no")
    return out


def header_cells(ws: Worksheet, header_row: int, max_col: int = _MAX_COLS) -> dict[int, str]:
    """Non-blank header texts of a row: ``{column index: text}``."""
    out: dict[int, str] = {}
    for (r, c), cell in list(ws._cells.items()):
        if r == header_row and c <= max_col and not isinstance(cell, MergedCell):
            value = cell.value
            if value is not None and str(value).strip() and not _is_formula(value):
                out[c] = " ".join(str(value).split())
    return dict(sorted(out.items()))


_WEIGHTS = {"description": 3.0, "quantity": 3.0, "size_label": 2.0, "unit": 1.5, "material": 1.5}


@dataclass
class Layout:
    sheet: str
    header_row: int
    start_row: int
    columns: dict[str, int]  # field -> column index
    score: float = 0.0

    def letters(self) -> dict[str, str]:
        return {f: get_column_letter(c) for f, c in self.columns.items()}


def first_data_row(ws: Worksheet, header_row: int, columns: Iterable[int]) -> int:
    """Row after the header, below any header cell merged over several rows."""
    start = header_row + 1
    cols = set(columns)
    for mr in ws.merged_cells.ranges:
        if mr.min_row <= header_row <= mr.max_row and any(mr.min_col <= c <= mr.max_col for c in cols):
            start = max(start, mr.max_row + 1)
    return start


def detect_layout(wb: Workbook) -> Optional[Layout]:
    """The best header row across visible worksheets (``None`` when nothing looks like one).

    A header row needs a description or quantity column plus at least one more of our fields.
    """
    best: Optional[Layout] = None
    sheets = [ws for ws in wb.worksheets if ws.sheet_state == "visible"] or list(wb.worksheets)
    for order, ws in enumerate(sheets):
        rows: dict[int, dict[int, Any]] = defaultdict(dict)
        for (r, c), cell in list(ws._cells.items()):
            if r <= _SCAN_ROWS and c <= _SCAN_COLS and not isinstance(cell, MergedCell):
                if cell.value is not None and str(cell.value).strip() and not _is_formula(cell.value):
                    rows[r][c] = cell.value
        for r in sorted(rows):
            cols = detect_columns(rows[r])
            if len(cols) < 2 or not ({"description", "quantity"} & cols.keys()):
                continue
            score = sum(_WEIGHTS.get(f, 1.0) for f in cols) - 0.01 * order
            if best is None or score > best.score + 1e-9:
                best = Layout(ws.title, r, first_data_row(ws, r, cols.values()), cols, score)
    return best


# ============================================================== data block

_TOTAL_RE = re.compile(r"\b(sub\s*-?\s*total|grand\s+total|totals?)\b", re.I)
_AGGREGATE_RE = re.compile(r"\b(SUM|SUBTOTAL|AGGREGATE|SUMIFS?|SUMPRODUCT|COUNTA?|COUNTIFS?|AVERAGE|MAX|MIN)\s*\(",
                           re.I)


def _is_formula(value: Any) -> bool:
    return isinstance(value, str) and value.startswith("=") and len(value) > 1


def _is_footer(cells: Sequence[Cell]) -> bool:
    for cell in cells:
        value = cell.value
        text = getattr(value, "text", value)  # ArrayFormula
        if isinstance(text, str):
            if _is_formula(text) and _AGGREGATE_RE.search(text) and ":" in text:
                return True
            if not _is_formula(text) and _TOTAL_RE.search(text):
                return True
    return False


def _contents(ws: Worksheet, col_span: Optional[tuple[int, int]] = None) -> dict[int, list[Cell]]:
    rows: dict[int, list[Cell]] = defaultdict(list)
    for (r, c), cell in list(ws._cells.items()):
        if col_span and not col_span[0] <= c <= col_span[1]:
            continue
        value = cell.value
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        rows[r].append(cell)
    return rows


def data_block(ws: Worksheet, start_row: int, col_span: Optional[tuple[int, int]] = None) -> tuple[Optional[int], Optional[int]]:
    """``(footer_row, rows_available)`` below ``start_row``; ``(None, None)`` when open-ended.

    The footer is the first row (looking only at the table's columns) with a totals label
    or an aggregate formula over a range, or the first content after a blank row.
    """
    rows = _contents(ws, col_span)
    if start_row in rows and _is_footer(rows[start_row]):
        return start_row, 0
    last = max(rows) if rows else start_row
    seen_gap = False
    for r in range(start_row + 1, last + 1):
        cells = rows.get(r)
        if not cells:
            seen_gap = True
            continue
        if seen_gap or _is_footer(cells):
            return r, r - start_row
    return None, None


def _sample_end(ws: Worksheet, start_row: int, col_span: Optional[tuple[int, int]]) -> int:
    """Last row of the contiguous non-empty run from ``start_row`` (open-ended blocks)."""
    rows = _contents(ws, col_span)
    r = start_row
    while r + 1 in rows:
        r += 1
    return r


# ============================================================== reference shifting

_CELL_RE = re.compile(r"^(\$?)([A-Za-z]{1,3})(\$?)(\d+)$")
_ROWS_RE = re.compile(r"^(\$?)(\d+):(\$?)(\d+)$")
_SHEET_REF_RE = re.compile(r"^(?:(?P<sheet>'(?:[^']|'')+'|[A-Za-z0-9_.]+)!)?(?P<ref>[^!]+)$")


@dataclass(frozen=True)
class _Shift:
    """Rows inserted at ``at`` (``count`` of them) in sheet ``sheet``; ranges ending at
    ``block_end`` (the data block's last row) grow with the block."""

    sheet: str
    at: int
    count: int
    block_end: int

    def row(self, r: int) -> int:
        return r + self.count if r >= self.at else r

    def pair(self, r1: int, r2: int) -> tuple[int, int]:
        lo, hi = min(r1, r2), max(r1, r2)
        n1, n2 = self.row(lo), self.row(hi)
        if hi == self.block_end and lo <= self.block_end and hi < self.at:
            n2 = hi + self.count
        return n1, n2

    def targets(self, sheet: Optional[str], home: Optional[str]) -> bool:
        name = sheet if sheet is not None else home
        return name is not None and name.casefold() == self.sheet.casefold()


def _shift_ref(text: str, shift: _Shift, home: Optional[str]) -> str:
    m = _SHEET_REF_RE.match(text)
    if not m or "[" in text:
        return text
    raw_sheet, ref = m.group("sheet"), m.group("ref")
    sheet = None
    if raw_sheet is not None:
        sheet = raw_sheet[1:-1].replace("''", "'") if raw_sheet.startswith("'") else raw_sheet
    if not shift.targets(sheet, home):
        return text
    prefix = f"{raw_sheet}!" if raw_sheet is not None else ""
    parts = ref.split(":")
    if len(parts) == 1:
        c = _CELL_RE.match(parts[0])
        if not c:
            return text
        return f"{prefix}{c.group(1)}{c.group(2)}{c.group(3)}{shift.row(int(c.group(4)))}"
    if len(parts) == 2:
        a, b = _CELL_RE.match(parts[0]), _CELL_RE.match(parts[1])
        if a and b:
            r1, r2 = int(a.group(4)), int(b.group(4))
            n1, n2 = shift.pair(r1, r2)
            if r1 > r2:
                n1, n2 = n2, n1
            return (f"{prefix}{a.group(1)}{a.group(2)}{a.group(3)}{n1}:"
                    f"{b.group(1)}{b.group(2)}{b.group(3)}{n2}")
        rows = _ROWS_RE.match(ref)
        if rows:
            r1, r2 = int(rows.group(2)), int(rows.group(4))
            n1, n2 = shift.pair(r1, r2)
            if r1 > r2:
                n1, n2 = n2, n1
            return f"{prefix}{rows.group(1)}{n1}:{rows.group(3)}{n2}"
    return text  # whole columns, 3-D or external references: unchanged


def shift_formula(formula: str, shift: _Shift, home: Optional[str]) -> str:
    """Rewrite the row references of ``formula`` (``"=..."``) that point into the shifted sheet."""
    if not _is_formula(formula):
        return formula
    try:
        tok = Tokenizer(formula)
    except Exception:  # unparsable: leave as is
        return formula
    out = ["="]
    changed = False
    for token in tok.items:
        if token.type == Token.OPERAND and token.subtype == Token.RANGE:
            new = _shift_ref(token.value, shift, home)
            changed |= new != token.value
            out.append(new)
        else:
            out.append(token.value)
    return "".join(out) if changed else formula


def _shift_sqref(sqref: Any, shift: _Shift) -> str:
    parts = []
    for rng in str(sqref).split():
        try:
            cr = CellRange(rng)
        except Exception:
            parts.append(rng)
            continue
        n1, n2 = shift.pair(cr.min_row, cr.max_row)
        parts.append(CellRange(min_col=cr.min_col, min_row=n1, max_col=cr.max_col, max_row=n2).coord)
    return " ".join(parts)


def _shift_bare(expr: Optional[str], shift: _Shift, home: Optional[str]) -> Optional[str]:
    """Shift a formula stored without its leading ``=`` (validation, conditional formats, names)."""
    if not expr or not isinstance(expr, str):
        return expr
    return shift_formula("=" + expr, shift, home)[1:]


def insert_rows(wb: Workbook, ws: Worksheet, at: int, count: int, block_end: int) -> None:
    """Insert ``count`` rows before row ``at`` of ``ws`` and keep the workbook consistent."""
    if count <= 0:
        return
    shift = _Shift(ws.title, at, count, block_end)
    # 1. formulas everywhere (before the cells move: references are rewritten in place)
    for sheet in wb.worksheets:
        for cell in list(sheet._cells.values()):
            value = cell.value
            if _is_formula(value):
                cell.value = shift_formula(value, shift, sheet.title)
            elif hasattr(value, "text") and hasattr(value, "ref") and _is_formula(getattr(value, "text", None)):
                value.text = shift_formula(value.text, shift, sheet.title)  # ArrayFormula
                if sheet is ws:
                    value.ref = _shift_sqref(value.ref, shift)
        _shift_sheet_features(sheet, shift)
    # 2. the cells below the insertion point
    ws.insert_rows(at, count)
    for cell in ws._cells.values():
        if cell.hyperlink is not None and getattr(cell.hyperlink, "ref", None) != cell.coordinate:
            cell.hyperlink.ref = cell.coordinate
    # 3. merged cells (rebuilt: ranges are hashed by position)
    merged = [mr.coord for mr in ws.merged_cells.ranges]
    ws.merged_cells = MultiCellRange()
    for coord in merged:
        cr = CellRange(coord)
        n1, n2 = shift.pair(cr.min_row, cr.max_row)
        new = CellRange(min_col=cr.min_col, min_row=n1, max_col=cr.max_col, max_row=n2)
        ws.merged_cells.add(MergedCellRange(ws, new.coord))
    # 4. row heights / hidden rows
    dims = ws.row_dimensions
    moved = sorted((r for r in list(dims.keys()) if r >= at), reverse=True)
    for r in moved:
        dim = dims.pop(r)
        dim.index = r + count
        dims[r + count] = dim
    # 5. drawings
    for obj in [*getattr(ws, "_images", []), *getattr(ws, "_charts", [])]:
        anchor = getattr(obj, "anchor", None)
        for part in ("_from", "to"):
            marker = getattr(anchor, part, None)
            if marker is not None and getattr(marker, "row", None) is not None and marker.row + 1 >= at:
                marker.row += count
    # 6. tables, filters, print setup, page breaks
    for table in ws.tables.values():
        table.ref = _shift_sqref(table.ref, shift)
        if table.autoFilter is not None and table.autoFilter.ref:
            table.autoFilter.ref = _shift_sqref(table.autoFilter.ref, shift)
    if ws.auto_filter.ref:
        ws.auto_filter.ref = _shift_sqref(ws.auto_filter.ref, shift)
    try:
        if ws._print_area is not None and str(ws._print_area):
            ws.print_area = [_shift_bare(p, shift, None) for p in ws.print_area.split(",")]
    except Exception:  # an unusual print area is not worth failing the export
        pass
    for brk in getattr(ws.row_breaks, "brk", []):
        if brk.id is not None and brk.id >= at:
            brk.id += count
    # 7. names defined on the workbook or on any sheet
    for names in [wb.defined_names, *[getattr(s, "defined_names", {}) for s in wb.worksheets]]:
        for dn in list(names.values()):
            if dn.attr_text and not dn.attr_text.startswith("#"):
                dn.attr_text = _shift_bare(dn.attr_text, shift, None)


def _shift_sheet_features(sheet: Worksheet, shift: _Shift) -> None:
    """Conditional formats and data validation of one sheet (formulas may point at the
    shifted sheet; their own ranges move only when they are on it)."""
    on_sheet = sheet.title == shift.sheet
    old = sheet.conditional_formatting
    new = ConditionalFormattingList()
    for cf in old:
        sqref = _shift_sqref(cf.sqref, shift) if on_sheet else str(cf.sqref)
        for rule in cf.rules:
            if rule.formula:
                rule.formula = [_shift_bare(f, shift, sheet.title) for f in rule.formula]
            new.add(sqref, rule)
    sheet.conditional_formatting = new
    for dv in sheet.data_validations.dataValidation:
        if on_sheet:
            dv.sqref = MultiCellRange(_shift_sqref(dv.sqref, shift))
        dv.formula1 = _shift_bare(dv.formula1, shift, sheet.title)
        dv.formula2 = _shift_bare(dv.formula2, shift, sheet.title)


# ============================================================== values

_CATEGORY_TITLES = {"pipe": "Pipe", "fitting": "Fitting", "fixture": "Fixture", "hanger": "Hanger"}


def _num(value: float, unit: str) -> float | int:
    return round(value, 2) if unit == "LF" else int(round(value))


def field_value(fld: str, line: TakeoffLine, number: int, header: str = "") -> Any:
    """What a template cell mapped to ``fld`` gets for ``line`` (``number`` is 1-based)."""
    if fld == "line_no":
        return number
    if fld == "category":
        return _CATEGORY_TITLES.get(line.category, line.category)
    if fld == "quantity":
        return _num(line.quantity, line.unit)
    if fld == "quantity_with_waste":
        return _num(line.quantity_with_waste, line.unit)
    if fld == "sticks":
        return line.sticks
    if fld == "existing":
        if "new" in normalize_header(header).split():
            return "Existing" if line.existing else "New"
        return "Yes" if line.existing else "No"
    if fld == "sheets":
        return ", ".join(line.sheets) or None
    if fld == "notes":
        parts = []
        if line.existing:
            parts.append("Existing work")
        if line.sheets:
            named = all(s.startswith("Sheet ") for s in line.sheets)  # "Sheet 3 (unnumbered)" says it already
            prefix = "" if named else ("Sheet " if len(line.sheets) == 1 else "Sheets ")
            parts.append(prefix + ", ".join(line.sheets))
        return "; ".join(parts) or None
    if fld in ("description", "system", "system_name", "size_label", "size2_label", "material", "item_type", "unit",
               "tag"):
        return getattr(line, fld)
    return None


def _set_text_safe(cell: Cell, value: Any) -> None:
    """Write a value; strings are always text (a drawing label never becomes a formula)."""
    if isinstance(value, str):
        value = ILLEGAL_CHARACTERS_RE.sub("", value)
    cell.value = value
    if isinstance(value, str) and value.startswith("="):
        cell.data_type = "s"


def template_lines(t: Takeoff, tpl: ExportTemplate) -> list[TakeoffLine]:
    wanted = set(tpl.categories)
    return [line for line in t.lines if line.category in wanted]


def preview_rows(t: Takeoff, tpl: ExportTemplate, headers: Mapping[int, str], limit: int = 5) -> list[dict[str, Any]]:
    """The first rows as they will be written: ``{column letter: value}``."""
    out = []
    for i, line in enumerate(template_lines(t, tpl)[:limit], start=1):
        row: dict[str, Any] = {}
        for fld, letter in tpl.columns.items():
            value = field_value(fld, line, i, headers.get(column_index(letter), ""))
            row[letter] = value if isinstance(value, (str, int, float)) or value is None else str(value)
        out.append(row)
    return out


# ============================================================== fill

_LABELS: dict[str, tuple[str, ...]] = {
    "project": ("project", "project name", "job", "job name", "project title", "job title", "project job"),
    "client": ("client", "customer", "owner", "general contractor", "gc", "contractor", "client name",
               "customer name"),
    "date": ("date", "takeoff date", "date prepared", "prepared on", "estimate date", "bid date"),
    "status": ("status", "approval", "approval status", "takeoff status"),
    "approved_by": ("estimator", "estimated by", "prepared by", "takeoff by", "taken off by", "approved by"),
}
_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z_]+)\s*\}\}")
_DECIMALS_RE = re.compile(r"0\.0+")


@dataclass
class FillContext:
    project_name: str
    client: Optional[str] = None
    status: Optional[str] = None  # approval stamp text
    approved_by: Optional[str] = None
    approved_on: Optional[str] = None
    when: Optional[datetime] = None
    extras: dict[str, Any] = field(default_factory=dict)

    def values(self) -> dict[str, Any]:
        day = timefmt.local_day(self.when or datetime.now(timezone.utc))  # the site's day, not UTC's
        out = {
            "project": self.project_name, "client": self.client, "date": day, "status": self.status,
            "approved_by": self.approved_by, "approved_on": self.approved_on,
        }
        out.update(self.extras)
        return out


def _merged_lookup(ws: Worksheet) -> dict[tuple[int, int], CellRange]:
    out = {}
    for mr in ws.merged_cells.ranges:
        for r in range(mr.min_row, mr.max_row + 1):
            for c in range(mr.min_col, mr.max_col + 1):
                out[(r, c)] = mr
    return out


def _fill_header_block(ws: Worksheet, header_row: int, ctx: FillContext, skip_rows: range,
                       *, labels_below: int = 0) -> set[str]:
    """Placeholders anywhere on ``ws`` (outside ``skip_rows``), and label neighbours above
    ``header_row`` (or, on another sheet, in its first ``labels_below`` rows). Returns the
    keys written."""
    values = ctx.values()
    written: set[str] = set()

    def text_of(key: str) -> Any:
        return values.get(key)

    # {{placeholders}} anywhere outside the data rows
    for (r, c), cell in list(ws._cells.items()):
        if r in skip_rows or isinstance(cell, MergedCell) or not isinstance(cell.value, str):
            continue
        if "{{" not in cell.value:
            continue
        whole = _PLACEHOLDER_RE.fullmatch(cell.value.strip())
        if whole and whole.group(1).lower() in values:
            written.add(whole.group(1).lower())
            value = text_of(whole.group(1).lower())
            _set_text_safe(cell, value if value is not None else "")
            if isinstance(value, date) and cell.number_format == "General":
                cell.number_format = "yyyy-mm-dd"
            continue

        def repl(m: re.Match) -> str:
            key = m.group(1).lower()
            if key not in values:
                return m.group(0)
            written.add(key)
            v = values[key]
            return v.isoformat() if isinstance(v, date) else ("" if v is None else str(v))

        _set_text_safe(cell, _PLACEHOLDER_RE.sub(repl, cell.value))

    # "Project:" / "Client:" / "Date:" / "Status:" labels above the header: fill the empty cell to the right
    merged = _merged_lookup(ws)
    last_label_row = max(header_row - 1, labels_below)
    for (r, c), cell in list(ws._cells.items()):
        if r > last_label_row or isinstance(cell, MergedCell) or not isinstance(cell.value, str):
            continue
        label = normalize_header(cell.value)
        key = next((k for k, names in _LABELS.items() if label in names), None)
        if key is None:
            continue
        value = text_of(key)
        if value is None or value == "":
            continue
        right = merged[(r, c)].max_col + 1 if (r, c) in merged else c + 1
        target = ws.cell(row=r, column=right)
        if isinstance(target, MergedCell) or (target.value is not None and str(target.value).strip()):
            continue
        _set_text_safe(target, value)
        written.add(key)
        if isinstance(value, date) and target.number_format == "General":
            target.number_format = "yyyy-mm-dd"
    return written


def fill_template(
    data: bytes,
    tpl: ExportTemplate,
    t: Takeoff,
    ctx: FillContext,
    *,
    extra_sheets: Optional[Callable[[Workbook], None]] = None,
) -> bytes:
    """The client template with the takeoff written into it (see module docstring)."""
    wb, _ = load_template(data)
    ws = worksheet(wb, tpl.sheet)
    cols = {fld: column_index(letter) for fld, letter in tpl.columns.items() if column_index(letter)}
    if not cols:
        raise TemplateError("No template column is matched to a takeoff field. Choose at least one column.")
    if tpl.start_row <= tpl.header_row:
        raise TemplateError("The first data row must be below the header row.")
    headers = header_cells(ws, tpl.header_row)
    span_cols = list(headers) + list(cols.values())
    col_span = (min(span_cols), max(span_cols))
    lines = template_lines(t, tpl)
    n = len(lines)
    start = tpl.start_row

    footer, capacity = data_block(ws, start, col_span)
    style_row = start if capacity != 0 else None
    last_col = min(_MAX_COLS, max(col_span[1], max((c for (r, c) in ws._cells if r == start), default=1)))
    styles: dict[int, Any] = {}
    formulas: dict[int, str] = {}
    height = None
    if style_row is not None:
        for c in range(1, last_col + 1):
            src = ws._cells.get((style_row, c))
            if src is None or isinstance(src, MergedCell):
                continue
            if src.has_style:
                styles[c] = copy(src._style)
            if c not in cols.values() and _is_formula(src.value):
                formulas[c] = src.value
        height = ws.row_dimensions[style_row].height if style_row in ws.row_dimensions else None

    if footer is not None and capacity is not None and n > capacity:
        insert_rows(wb, ws, at=footer, count=n - capacity, block_end=footer - 1)

    for i, line in enumerate(lines):
        r = start + i
        if r != style_row:
            for c, style in styles.items():
                cell = ws.cell(row=r, column=c)
                if not isinstance(cell, MergedCell) and not cell.has_style:
                    cell._style = copy(style)
            for c, formula in formulas.items():
                cell = ws.cell(row=r, column=c)
                if not isinstance(cell, MergedCell) and cell.value is None:
                    origin = f"{get_column_letter(c)}{style_row}"
                    cell.value = Translator(formula, origin).translate_formula(f"{get_column_letter(c)}{r}")
            if height is not None and (r not in ws.row_dimensions or ws.row_dimensions[r].height is None):
                ws.row_dimensions[r].height = height
        for fld, c in cols.items():
            cell = ws.cell(row=r, column=c)
            if isinstance(cell, MergedCell):
                continue
            _set_text_safe(cell, field_value(fld, line, i + 1, headers.get(c, "")))
            if fld in ("quantity", "quantity_with_waste") and line.unit == "EA" and _DECIMALS_RE.search(
                    cell.number_format or ""):
                cell.number_format = _DECIMALS_RE.sub("0", cell.number_format)  # 3 EA, not 3.00 EA

    # Sample values left in mapped columns below what we wrote (the block now ends at end)
    if footer is not None:
        end = footer - 1 if n <= (capacity or 0) else start + n - 1
    else:
        end = _sample_end(ws, start, col_span)
    for r in range(start + n, end + 1):
        for c in cols.values():
            cell = ws._cells.get((r, c))
            if cell is not None and not isinstance(cell, MergedCell) and not _is_formula(cell.value):
                cell.value = None

    # An Excel table whose header row is the template header grows over the written rows.
    for table in ws.tables.values():
        cr = CellRange(table.ref)
        if cr.min_row == tpl.header_row and n:
            grown = CellRange(min_col=cr.min_col, min_row=cr.min_row, max_col=cr.max_col,
                              max_row=max(cr.max_row, start + n - 1))
            table.ref = grown.coord
            if table.autoFilter is not None and table.autoFilter.ref:
                table.autoFilter.ref = grown.coord

    written_end = start + max(n, 1) - 1
    placed = _fill_header_block(ws, tpl.header_row, ctx, range(start, written_end + 1))
    for other in list(wb.worksheets):  # a cover sheet with {{project}} / "Client:" fields
        if other is not ws:
            placed |= _fill_header_block(other, 1, ctx, range(0), labels_below=40)
    before = set(map(id, wb.worksheets))
    if extra_sheets is not None:
        extra_sheets(wb)
    _stamp_approval(wb, ctx, placed, [w for w in wb.worksheets if id(w) not in before])
    wb.calculation.fullCalcOnLoad = True  # totals formulas recalculate when the file is opened
    wb.template = False
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _stamp_approval(wb: Workbook, ctx: FillContext, placed: set[str], added: Sequence[Worksheet]) -> None:
    """Every export carries the approval status: in the file's properties always, and in the
    workbook when the form has no "Status:" label or ``{{status}}`` placeholder for it: below
    the rows of a tab this export added ("Takeoff Items"), else on an "Approval" tab."""
    if not ctx.status:
        return
    wb.properties.subject = _clean_property(ctx.status)
    wb.properties.keywords = _clean_property(f"takeoff; {ctx.status}")
    if "status" in placed:
        return
    if added:
        tab = added[0]
        r = (tab.max_row or 0) + 2
    else:
        tab = wb.create_sheet(unique_sheet_title(wb, "Approval"))
        tab.column_dimensions["A"].width = 18
        tab.column_dimensions["B"].width = max(24, min(80, len(str(ctx.status)) + 2))
        r = 1
    for label, value in (("Takeoff status", ctx.status), ("Project", None if added else ctx.project_name),
                         ("Client", None if added else ctx.client)):
        if value in (None, ""):
            continue
        tab.cell(row=r, column=1, value=label).font = Font(bold=True)
        _set_text_safe(tab.cell(row=r, column=2), value)
        r += 1


def _clean_property(text: str) -> str:
    return " ".join(ILLEGAL_CHARACTERS_RE.sub("", str(text)).split())[:255]


def unique_sheet_title(wb: Workbook, wanted: str) -> str:
    taken = {ws.title.casefold() for ws in wb.worksheets}
    if wanted.casefold() not in taken:
        return wanted
    k = 2
    while f"{wanted} ({k})".casefold() in taken:
        k += 1
    return f"{wanted} ({k})"
