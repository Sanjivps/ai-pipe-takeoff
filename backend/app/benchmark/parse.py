"""Read an estimator's manual takeoff (.xlsx / .xlsm / .csv) into comparable lines.

Three steps, each usable on its own:

1. :func:`read_file` -> :class:`Grid` per worksheet (cell values as ``str`` / ``float`` /
   ``None``; formula cells saved without a value are remembered).
2. :func:`detect_mapping` finds the header row (the row whose cells best match known
   column names: *Description, Size, System / Service, Material, Qty, Unit, Length, Count,
   Category / Section, Sheet, Tag*; pricing columns are recognized and ignored) and the
   column of each role, then checks the guesses against the column contents. Without a
   header row the columns are guessed from their contents alone.
3. :func:`read_lines` turns rows into :class:`~app.schemas_benchmark.ManualLine` objects:

   * heading rows (text, no quantity: ``DOMESTIC COLD WATER``, ``FITTINGS``) and the
     worksheet name give the system / category of the rows below them;
   * subtotal rows (``TOTAL``, ``Subtotal CW``) are skipped so nothing counts twice;
   * size, system, material, item type and existing ``(E)`` are read from their columns or
     from the description (``2" CW TYPE L COPPER``, ``4" NH CI SANITARY``,
     ``3/4" BALL VALVE``, ``WATER CLOSET WC-1``, ``2"V``) with the shared label grammar
     (:mod:`app.pipeline.labels`) and :mod:`app.benchmark.vocab`;
   * quantities accept numbers, ``1,234.5``, ``125'-6"``, ``12 LF``, ``3 EA``; meters are
     converted to feet;
   * every row that cannot be compared is kept, with the reason.

Nothing here raises on odd content; :class:`ParseError` is raised only for a file that
cannot be read at all, with a sentence for the estimator.
"""
from __future__ import annotations

import csv
import io
import math
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Iterable, Optional, Sequence

from app.benchmark import vocab
from app.pipeline.labels import normalize_label_text, parse_pipe_label, parse_size, snap_to_nominal
from app.schemas_benchmark import ManualLine, WorksheetMapping, WorksheetPreview
from app.systems import size_label

Cell = Optional[str | float]

#: Reading limits (a manual takeoff is a few hundred rows; anything far bigger is not one).
MAX_ROWS = 20_000
MAX_COLS = 60
MAX_SHEETS = 40
MAX_CELL_CHARS = 400
#: Rows scanned for the header.
HEADER_SCAN_ROWS = 40
#: Rows sampled to check column contents.
CONTENT_SAMPLE_ROWS = 300
PREVIEW_ROWS = 14

ACCEPTED_SUFFIXES = (".xlsx", ".xlsm", ".csv", ".tsv", ".txt")


class ParseError(ValueError):
    """The file cannot be read at all (message is written for the estimator)."""


@dataclass
class Grid:
    name: str
    rows: list[list[Cell]]
    #: (row, col) 0-based of formula cells saved without a computed value.
    formulas: set[tuple[int, int]] = field(default_factory=set)
    truncated: bool = False

    @property
    def n_cols(self) -> int:
        return max((len(r) for r in self.rows), default=0)

    def cell(self, r: int, c: Optional[int]) -> Cell:
        if c is None or r >= len(self.rows) or c < 0:
            return None
        row = self.rows[r]
        return row[c] if c < len(row) else None


# ============================================================================ reading

def read_file(data: bytes, filename: str) -> tuple[list[Grid], list[str]]:
    """Worksheets of an uploaded manual takeoff, and warnings about what was not read."""
    name = (filename or "").lower()
    warnings: list[str] = []
    if name.endswith(".xls"):
        raise ParseError("Old Excel .xls files can’t be read. Save the file as .xlsx (File > Save As) and upload it again.")
    if name.endswith((".numbers", ".ods", ".pdf")):
        raise ParseError("Upload the manual takeoff as an Excel (.xlsx) or CSV file.")
    if not data:
        raise ParseError("The file is empty.")
    is_zip = data[:4] == b"PK\x03\x04"
    if name.endswith((".xlsx", ".xlsm")) or is_zip:
        grids = _read_xlsx(data)
    else:
        grids = [_read_csv(data, filename)]
    grids = [g for g in grids if any(any(v is not None for v in row) for row in g.rows)]
    if not grids:
        raise ParseError("No rows were found in the file.")
    for g in grids:
        if g.truncated:
            warnings.append(f"Only the first {MAX_ROWS:,} rows of {g.name} were read.")
    return grids, warnings


def _cell_value(v: object) -> Cell:
    if v is None:
        return None
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        f = float(v)
        return f if math.isfinite(f) else None
    if isinstance(v, (datetime, date, time)):
        return v.isoformat()
    s = str(v).replace("\x00", "").strip()
    if not s:
        return None
    return s[:MAX_CELL_CHARS]


def _trim(rows: list[list[Cell]]) -> list[list[Cell]]:
    out = []
    for row in rows:
        row = list(row[:MAX_COLS])
        while row and row[-1] is None:
            row.pop()
        out.append(row)
    while out and not out[-1]:
        out.pop()
    return out


#: The Excel manual takeoff could not be opened (damaged, encrypted, not really .xlsx).
EXCEL_UNREADABLE = ("Couldn’t read this Excel file. It may be damaged or password-protected. Save a copy as "
                    ".xlsx and upload it again.")


def _read_xlsx(data: bytes) -> list[Grid]:
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, OSError, ValueError, TypeError) as exc:
        raise ParseError(EXCEL_UNREADABLE) from exc
    except Exception as exc:  # openpyxl raises a variety of errors on odd files
        raise ParseError(EXCEL_UNREADABLE) from exc
    grids: list[Grid] = []
    try:
        for ws in wb.worksheets[:MAX_SHEETS]:
            rows: list[list[Cell]] = []
            truncated = False
            try:
                for i, row in enumerate(ws.iter_rows(values_only=True)):
                    if i >= MAX_ROWS:
                        truncated = True
                        break
                    rows.append([_cell_value(v) for v in row[:MAX_COLS]])
            except Exception:  # a broken worksheet must not lose the others
                continue
            grids.append(Grid(name=str(ws.title)[:100], rows=_trim(rows), truncated=truncated))
    finally:
        wb.close()
    _find_unsaved_formulas(data, grids)
    return grids


def _find_unsaved_formulas(data: bytes, grids: list[Grid]) -> None:
    """Remember formula cells that have no saved value (files written by scripts, not Excel)."""
    if not any(any(v is None for row in g.rows for v in row) for g in grids):
        return
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=False)
    except Exception:
        return
    try:
        by_name = {g.name: g for g in grids}
        for ws in wb.worksheets[:MAX_SHEETS]:
            g = by_name.get(str(ws.title)[:100])
            if g is None:
                continue
            for r, row in enumerate(ws.iter_rows(values_only=True)):
                if r >= len(g.rows):
                    break
                for c, v in enumerate(row[:MAX_COLS]):
                    if isinstance(v, str) and v.startswith("=") and g.cell(r, c) is None:
                        g.formulas.add((r, c))
    except Exception:
        pass
    finally:
        wb.close()


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", errors="replace")  # pragma: no cover - latin-1 always decodes


def _read_csv(data: bytes, filename: str) -> Grid:
    if b"\x00" in data[:4096]:
        raise ParseError("The file is not a spreadsheet. Upload the manual takeoff as .xlsx or .csv.")
    text = _decode(data)
    sample = text[:20000]
    delimiter = "\t" if (filename or "").lower().endswith(".tsv") else ","
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        pass
    rows: list[list[Cell]] = []
    truncated = False
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    try:
        for i, row in enumerate(reader):
            if i >= MAX_ROWS:
                truncated = True
                break
            rows.append([_cell_value(v) for v in row[:MAX_COLS]])
    except csv.Error as exc:
        raise ParseError("Couldn’t read this CSV file. Check that it is a plain comma-separated file, then upload it again.") from exc
    stem = re.sub(r"\.[A-Za-z0-9]+$", "", (filename or "Sheet1").rsplit("/", 1)[-1].rsplit("\\", 1)[-1]) or "Sheet1"
    return Grid(name=stem[:100], rows=_trim(rows), truncated=truncated)


def previews(grids: Sequence[Grid], mappings: Sequence[WorksheetMapping] = ()) -> list[WorksheetPreview]:
    """First rows of each worksheet as text (enough to show the header and a few lines below it)."""
    headers = {m.name: m.header_row or 0 for m in mappings}
    out = []
    for g in grids:
        n = max(PREVIEW_ROWS, headers.get(g.name, 0) + 10)
        out.append(
            WorksheetPreview(
                name=g.name,
                rows=[[cell_text(v) for v in row] for row in g.rows[:n]],
                n_rows=len(g.rows),
                n_cols=g.n_cols,
            )
        )
    return out


def cell_text(v: Cell) -> str:
    if v is None:
        return ""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return f"{v:g}" if abs(v) < 1e15 else str(v)
    return str(v)


# ============================================================================ numbers

_NUM_RE = re.compile(r"^[+]?(\d+(?:\.\d*)?|\.\d+)$")
_FT_IN_RE = re.compile(
    r"^(?P<ft>\d+(?:\.\d+)?)\s*(?:'|FT\.?|FEET)\s*-?\s*"
    r"(?:(?P<inch>\d+(?:\.\d+)?)(?:\s+(?P<n>\d+)\s*/\s*(?P<d>\d+))?\s*(?:\"|IN\.?|INCH(?:ES)?)?)?$"
)
_INCH_ONLY_RE = re.compile(r"^(?P<inch>\d+(?:\.\d+)?)\s*(?:\"|IN\.?|INCHES)$")
_NUM_UNIT_RE = re.compile(r"^(?P<num>\d+(?:\.\d*)?|\.\d+)\s*(?P<unit>[A-Z.' #]+)$")


def parse_quantity(value: Cell) -> tuple[Optional[float], Optional[str]]:
    """``(number, unit)``: ``125.5`` / ``"1,234.5"`` / ``"125'-6\\""`` (LF) / ``"12 LF"`` / ``"3 EA"``.

    The unit is ``"LF"``, ``"EA"``, ``"M"``, ``"LOT"`` or ``None`` when not written.
    Negative numbers come back negative (the caller reports them).
    """
    if value is None or isinstance(value, bool):
        return None, None
    if isinstance(value, (int, float)):
        return (float(value), None) if math.isfinite(value) else (None, None)
    s = normalize_label_text(str(value)).replace(",", "").replace("$", "").strip()
    if not s:
        return None, None
    neg = s.startswith("-") or (s.startswith("(") and s.endswith(")"))
    s = s.strip("-() ").strip()
    sign = -1.0 if neg else 1.0
    if _NUM_RE.match(s):
        return sign * float(s), None
    m = _FT_IN_RE.match(s)
    if m:
        ft = float(m.group("ft"))
        inch = float(m.group("inch") or 0)
        if m.group("n") and m.group("d") and int(m.group("d")):
            inch += int(m.group("n")) / int(m.group("d"))
        return sign * (ft + inch / 12.0), "LF"
    m = _INCH_ONLY_RE.match(s)
    if m:
        return sign * float(m.group("inch")) / 12.0, "LF"
    m = _NUM_UNIT_RE.match(s)
    if m:
        unit = vocab.unit_of(m.group("unit"))
        if unit:
            return sign * float(m.group("num")), unit
    return None, None


# ============================================================================== sizes

_SIZE_IN_TEXT_RE = re.compile(
    r"(?<![\d/.'-])(?P<num>\d{1,2}\s*-\s*\d{1,2}/\d{1,2}|\d{1,2}\s+\d{1,2}/\d{1,2}|\d{1,2}/\d{1,2}|\d{1,2}(?:\.\d{1,3})?|\.\d{1,3})"
    r"\s*(?:\"|IN\b\.?|INCH(?:ES)?\b)"
)
_SIZE_PAIR_RE = re.compile(
    r"(?P<a>(?:\d{1,2}[ -])?\d{1,2}(?:/\d{1,2})?(?:\.\d+)?)\s*\"?\s*[X×]\s*(?P<b>(?:\d{1,2}[ -])?\d{1,2}(?:/\d{1,2})?(?:\.\d+)?)\s*\"?"
)
_LEADING_BARE_SIZE_RE = re.compile(r"^(?P<num>\d{1,2}\s*-\s*\d{1,2}/\d{1,2}|\d{1,2}\s+\d{1,2}/\d{1,2}|\d{1,2}/\d{1,2}|\d{1,2}(?:\.\d{1,3})?)\s+(?=[A-Z])")


def size_from_cell(value: Cell) -> Optional[float]:
    """A Size cell: ``2``, ``1.5``, ``"1-1/2\\""``, ``"3/4"``, ``"2 IN"``."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return snap_to_nominal(float(value))
    s = normalize_label_text(str(value))
    got = parse_size(s, require_unit=False)
    if got is not None:
        return got
    sizes = sizes_in_text(s)
    return sizes[0] if sizes else None


def sizes_in_text(norm: str) -> list[float]:
    """Nominal sizes written with an inch mark in a description (``2" x 1-1/2" REDUCER`` -> [2, 1.5])."""
    out: list[float] = []
    m = _SIZE_PAIR_RE.search(norm)
    if m:
        a = parse_size(m.group("a").strip(), require_unit=False)
        b = parse_size(m.group("b").strip(), require_unit=False)
        if a is not None and b is not None:
            return [a, b]
    for m in _SIZE_IN_TEXT_RE.finditer(norm):
        v = parse_size(m.group("num") + '"')
        if v is not None:
            out.append(v)
    return out


def leading_bare_size(norm: str) -> Optional[float]:
    """``4 NH CI SANITARY`` -> 4.0 (a size written without the inch mark at the start)."""
    m = _LEADING_BARE_SIZE_RE.match(norm)
    if not m:
        return None
    return parse_size(m.group("num"), require_unit=False)


# =========================================================================== headers

def canon(text: object) -> str:
    """Header text reduced to upper-case words: ``"Qty."`` -> ``"QTY"``, ``"U/M"`` -> ``"U M"``."""
    return " ".join(re.sub(r"[^A-Z0-9#$%]+", " ", str(text).upper()).split())


_HEADER_SYNONYMS: dict[str, list[str]] = {
    "description": [
        "DESCRIPTION", "DESC", "ITEM DESCRIPTION", "ITEM DESC", "MATERIAL DESCRIPTION", "COMPONENT", "SUBJECT",
        "LABEL", "PRODUCT", "PART DESCRIPTION", "TAKEOFF ITEM", "LINE ITEM", "ASSEMBLY", "ITEM NAME", "MATERIAL ITEM",
        "SCOPE", "DESCRIPTION OF WORK", "PRODUCT DESCRIPTION", "MATERIAL",
    ],
    "size": ["SIZE", "DIA", "DIAMETER", "PIPE SIZE", "NOMINAL SIZE", "NPS", "SIZE IN", "SIZE INCHES", "NOM SIZE", "SZ", "PIPE DIA"],
    "system": [
        "SYSTEM", "SERVICE", "SYS", "SYSTEM SERVICE", "PIPE SYSTEM", "SYSTEM TYPE", "SERVICE TYPE", "LINE TYPE",
        "PIPING SYSTEM", "SYSTEM NAME", "SVC",
    ],
    "material": ["MATERIAL", "MAT L", "MATL", "MAT", "PIPE MATERIAL", "SPEC", "SPECIFICATION", "PIPE TYPE", "PIPE SPEC"],
    "quantity": [
        "QTY", "QUANTITY", "TOTAL QTY", "TOTAL QUANTITY", "TAKEOFF QTY", "TAKEOFF QUANTITY", "QTY TOTAL",
        "MEASUREMENT", "VALUE", "QUAN", "QNTY", "TOTAL",
    ],
    "length": [
        "LENGTH", "LF", "LIN FT", "LINEAR FEET", "LINEAL FEET", "FEET", "FT", "TOTAL LENGTH", "LENGTH FT",
        "LENGTH LF", "TOTAL LF", "LINEAR FT", "PIPE LENGTH", "FOOTAGE", "TOTAL FEET",
    ],
    "count": ["COUNT", "EA", "EACH", "PCS", "PIECES", "TOTAL COUNT", "QTY EA", "NUMBER OF", "COUNT EA"],
    "unit": ["UNIT", "UNITS", "UOM", "U M", "UM", "MEASUREMENT UNIT", "UNIT OF MEASURE", "MEASURE", "MEASUREMENT UNITS"],
    "category": [
        "CATEGORY", "CAT", "ITEM TYPE", "CLASS", "SECTION", "GROUP", "KIND", "COMPONENT TYPE", "TYPE", "ITEM CLASS",
        "COST CODE", "PHASE",
    ],
    "sheet": [
        "SHEET", "SHEET #", "SHEET NO", "SHEET NUMBER", "PAGE", "PAGE LABEL", "DRAWING", "DWG", "DWG NO",
        "DRAWING NO", "DRAWING NUMBER", "PAGE NUMBER", "PAGE #", "PAGE INDEX", "SHEET REF",
    ],
    "tag": ["TAG", "MARK", "FIXTURE TAG", "SYMBOL", "PLAN TAG", "FIXTURE MARK", "TAG #"],
    "notes": ["NOTES", "NOTE", "REMARKS", "REMARK", "COMMENT", "COMMENTS", "LOCATION", "AREA", "LEVEL", "FLOOR", "LAYER", "ROOM"],
}
#: Headers whose meaning depends on the column contents (checked by :func:`_refine`), with
#: the roles they may hold in order of preference.
_WEAK: dict[str, tuple[str, ...]] = {
    "TYPE": ("category", "material"),
    "ITEM": ("description",),
    "TOTAL": ("quantity",),
    "MATERIAL": ("material", "description"),
    "VALUE": ("quantity",),
}
#: Pricing and bookkeeping columns: never a quantity.
_IGNORE_WORDS = frozenset({
    "$", "COST", "COSTS", "PRICE", "PRICES", "PRICING", "LABOR", "LABOUR", "HOURS", "HRS", "HR", "AMOUNT", "EXTENSION",
    "EXTENDED", "EXT", "MARKUP", "MH", "MANHOURS", "DOLLARS", "USD", "BID", "SELL", "MARGIN", "WASTE", "FACTOR",
})
_IGNORE_EXACT = frozenset({"NO", "#", "ITEM #", "ITEM NO", "LINE", "LINE #", "LINE NO", "ID", "REF", "SEQ", "ROW", "INDEX", "CODE"})
_QTY_ROLES = ("quantity", "length", "count")
_DESC_ROLES = ("description", "size", "system", "material", "category", "tag")
_SUMMARY_SHEET_RE = re.compile(r"\b(SUMMARY|RECAP|TOTALS?|COVER|INSTRUCTIONS?|README|NOTES|PRICING|BID|PROPOSAL|ESTIMATE SUMMARY|INDEX|LISTS?|LOOKUP)\b")


def _header_roles(text: str) -> list[tuple[str, int]]:
    """Roles a header cell may name, best first: ``[(role, strength)]`` with strength 3 for an
    exact name, 2 for a name contained in the header, 1 for an ambiguous name.

    Pricing / numbering columns come back as ``[("ignore", 4)]``.
    """
    c = canon(text)
    if not c or len(c) > 40:
        return []
    ws = c.split()
    if c in _IGNORE_EXACT or any(w in _IGNORE_WORDS for w in ws):
        return [("ignore", 4)]
    if c in _WEAK:
        return [(role, 1) for role in _WEAK[c]]
    if len(ws) > 4:
        return []  # a phrase, not a column name
    best = _best_header_role(c, ws)
    return [best] if best else []


def _best_header_role(c: str, ws: list[str]) -> Optional[tuple[str, int]]:
    best: Optional[tuple[str, int]] = None
    for role, syns in _HEADER_SYNONYMS.items():
        for syn in syns:
            if c == syn:
                strength = 3
            else:
                sw = syn.split()
                n = len(sw)
                if n > len(ws) or not any(ws[i : i + n] == sw for i in range(len(ws) - n + 1)):
                    continue
                strength = 2
            if best is None or strength > best[1]:
                best = (role, strength)
    if best and best[0] == "quantity":
        # 'QTY (LF)', 'QUANTITY EA': the unit in the header decides length / count.
        qty_words = {w for syn in _HEADER_SYNONYMS["quantity"] for w in syn.split()}
        units = {vocab.unit_of(w) for w in ws if w not in qty_words}
        if "LF" in units or "M" in units:
            return ("length", best[1])
        if "EA" in units:
            return ("count", best[1])
    return best


Hits = dict[int, list[tuple[str, int]]]


def _assign(hits: Hits) -> tuple[dict[str, int], dict[int, int]]:
    """Give each role to its strongest column (leftmost on ties); each column gets one role.

    Returns ``(role -> column, column -> strength of the role it got)``.
    """
    columns: dict[str, int] = {}
    strengths: dict[int, int] = {}
    triples = sorted(
        ((col, alt, role, strength) for col, roles in hits.items() for alt, (role, strength) in enumerate(roles)),
        key=lambda t: (-t[3], t[1], t[0]),
    )
    for col, _alt, role, strength in triples:
        if role == "ignore" or role in columns or col in strengths:
            continue
        columns[role] = col
        strengths[col] = strength
    return columns, strengths


def _header_candidate(grid: Grid, r: int) -> Optional[tuple[float, dict[str, int], Hits, dict[int, int]]]:
    row = grid.rows[r] if r < len(grid.rows) else []
    hits: Hits = {}
    for c, v in enumerate(row):
        if v is None:
            continue
        # A header row holds names only: a number or a pipe size means this is a data row.
        if isinstance(v, (int, float)) or parse_quantity(v)[0] is not None or sizes_in_text(normalize_label_text(v)):
            return None
        roles = _header_roles(v)
        if roles:
            hits[c] = roles
    if not hits:
        return None
    columns, strengths = _assign(hits)
    if not any(r in columns for r in _QTY_ROLES) or not any(r in columns for r in _DESC_ROLES):
        return None
    score = sum(strengths.values()) + len(columns)
    return score, columns, hits, strengths


def _content_profile(grid: Grid, start: int, col: int) -> dict[str, float]:
    """Share of non-empty sampled cells of a column that look like each kind of value."""
    values = [grid.cell(r, col) for r in range(start, min(len(grid.rows), start + CONTENT_SAMPLE_ROWS))]
    values = [v for v in values if v is not None]
    n = len(values)
    if not n:
        return {"n": 0}
    numeric = sum(1 for v in values if isinstance(v, float) or parse_quantity(v)[0] is not None)
    unit = sum(1 for v in values if isinstance(v, str) and vocab.unit_of(v))
    size = sum(1 for v in values if isinstance(v, str) and parse_size(normalize_label_text(v)) is not None)
    short = [v for v in values if isinstance(v, str) and len(v.split()) <= 4]  # column values, not descriptions
    system = sum(1 for v in short if vocab.system_from_cell(v))
    category = sum(1 for v in short if vocab.category_from_cell(v))
    material = sum(1 for v in values if isinstance(v, str) and vocab.material_in(vocab.words(normalize_label_text(v))))
    text_len = sum(len(v) for v in values if isinstance(v, str)) / n
    return {
        "n": n, "numeric": numeric / n, "unit": unit / n, "size": size / n, "system": system / n,
        "category": category / n, "material": material / n, "text_len": text_len,
    }


def _refine(
    grid: Grid, start: int, columns: dict[str, int], hits: Hits, strengths: dict[int, int], n_cols: int
) -> dict[str, int]:
    """Check weak header guesses against the contents and fill roles the header did not name."""
    columns = dict(columns)
    profiles = {c: _content_profile(grid, start, c) for c in range(n_cols)}
    # A weak guess the contents contradict is dropped ('Type' holding materials is material).
    for role, col in list(columns.items()):
        if strengths.get(col, 3) > 1:
            continue
        p = profiles[col]
        if role == "category" and p.get("category", 0) < 0.5:
            del columns[role]
            if p.get("material", 0) >= 0.5 and "material" not in columns:
                columns["material"] = col
        elif role == "quantity" and p.get("numeric", 0) < 0.5:
            del columns[role]
    used = set(columns.values())
    ignored = {c for c, roles in hits.items() if any(role == "ignore" for role, _ in roles)}
    free = [c for c in range(n_cols) if c not in used and c not in ignored and profiles[c].get("n", 0)]
    if "description" not in columns:
        texty = [c for c in free if profiles[c].get("numeric", 1) < 0.5 and profiles[c].get("unit", 0) < 0.6]
        best = max(texty, key=lambda c: profiles[c].get("text_len", 0), default=None)
        if best is not None and profiles[best].get("text_len", 0) >= 3:
            columns["description"] = best
            free.remove(best)
    for role, key in (("unit", "unit"), ("system", "system"), ("category", "category"), ("size", "size")):
        if role in columns:
            continue
        best = max(free, key=lambda c: profiles[c].get(key, 0), default=None)
        if best is not None and profiles[best].get(key, 0) >= 0.6:
            columns[role] = best
            free.remove(best)
    if not any(r in columns for r in _QTY_ROLES):
        numeric = [c for c in free if profiles[c].get("numeric", 0) >= 0.6 and profiles[c].get("size", 0) < 0.5]
        if numeric:
            columns["quantity"] = numeric[-1]  # quantities sit to the right of descriptions
    return columns


def detect_mapping(grid: Grid) -> WorksheetMapping:
    """Header row and column roles of one worksheet (see the module docstring)."""
    best: Optional[tuple[float, int, dict[str, int], Hits, dict[int, int]]] = None
    for r in range(min(HEADER_SCAN_ROWS, len(grid.rows))):
        cand = _header_candidate(grid, r)
        if cand and (best is None or cand[0] > best[0]):
            best = (cand[0], r, cand[1], cand[2], cand[3])
    n_cols = grid.n_cols
    note: Optional[str] = None
    if best is not None:
        _, r, columns, hits, strengths = best
        header_row: Optional[int] = r + 1
        columns = _refine(grid, r + 1, columns, hits, strengths, n_cols)
    else:
        header_row = None
        columns = _refine(grid, 0, {}, {}, {}, n_cols)
        note = "No header row was found, so the columns were guessed from their contents. Check them."
    included = any(r in columns for r in _QTY_ROLES)
    if not included:
        note = "No quantity column was found; this worksheet is not read."
    elif _SUMMARY_SHEET_RE.search(canon(grid.name)):
        included = False
        note = "Looks like a summary or cover worksheet, so it is not read (its totals would count twice). Include it if it holds takeoff lines."
    return WorksheetMapping(name=grid.name, included=included, header_row=header_row, columns=columns, note=note)


def detect_mappings(grids: Sequence[Grid]) -> list[WorksheetMapping]:
    """Mappings of every worksheet; summaries and worksheets repeating others are left out."""
    mappings = [detect_mapping(g) for g in grids]
    if mappings and not any(m.included for m in mappings):
        # Nothing qualified: read the summary-looking sheets after all rather than nothing.
        for m in mappings:
            if any(r in m.columns for r in _QTY_ROLES):
                m.included = True
                m.note = None
    _exclude_repeats(grids, mappings)
    return mappings


def _exclude_unrecognized(grids: Sequence[Grid], mappings: list[WorksheetMapping], compared: dict[str, int]) -> None:
    """Leave out worksheets where nothing was recognized, when other worksheets were read."""
    if not any(compared.get(m.name, 0) for m in mappings if m.included):
        return
    for m in mappings:
        if m.included and compared.get(m.name, 0) == 0:
            m.included = False
            m.note = (
                "No line on this worksheet can be compared (pipe, fittings, valves or fixtures), so it is not read. "
                "Check its columns if it holds takeoff lines."
            )


#: A worksheet repeats the ones before it when at least this share of its comparison keys
#: (and at least REPEAT_MIN_KEYS of them) carry the same total as those worksheets together,
#: or, for a per-item listing (an "Item ID" column, like the app's own Items tab), when every key
#: is covered by them (no more than their total) and at least REPEAT_SUBSET_SHARE carry the same
#: total: it leaves out calculated lines (vertical pipe worked out from heights has no drawing
#: item of its own). A floor-by-floor tab that is smaller than the one before it is still read.
REPEAT_MIN_SHARE = 0.9
REPEAT_SUBSET_SHARE = 0.5
REPEAT_MIN_KEYS = 3


def _line_key(line: ManualLine) -> tuple:
    return (line.category, line.system, line.item_type, line.size_in, line.existing, line.unit)


def _per_item(grid: Grid, mapping: WorksheetMapping) -> bool:
    """The worksheet lists drawing items one per row (its header names an item ID column)."""
    if not mapping.header_row or mapping.header_row > len(grid.rows):
        return False
    head = {" ".join(str(c or "").upper().replace("_", " ").split()) for c in grid.rows[mapping.header_row - 1]}
    return bool(head & {"ITEM ID", "ITEM IDS"})


def _exclude_repeats(grids: Sequence[Grid], mappings: list[WorksheetMapping]) -> None:
    """Leave out worksheets that only repeat quantities already read ('By sheet', 'All items')."""
    kept: dict[tuple, float] = {}
    kept_names: list[str] = []
    compared: dict[str, int] = {}
    for grid, mapping in zip(grids, mappings):
        if not mapping.included:
            continue
        totals: dict[tuple, float] = {}
        for line in _sheet_lines(grid, mapping):
            if line.compared and line.quantity is not None:
                key = _line_key(line)
                totals[key] = totals.get(key, 0.0) + line.quantity
                compared[mapping.name] = compared.get(mapping.name, 0) + 1
        if not totals:
            continue
        same = sum(
            1 for k, q in totals.items() if k in kept and abs(kept[k] - q) <= max(0.02 * abs(q), 0.51)
        )
        covered = _per_item(grid, mapping) and all(
            k in kept and q <= kept[k] + max(0.02 * abs(kept[k]), 0.51) for k, q in totals.items())
        if kept and same >= REPEAT_MIN_KEYS and (same >= REPEAT_MIN_SHARE * len(totals)
                                                 or (covered and same >= REPEAT_SUBSET_SHARE * len(totals))):
            mapping.included = False
            mapping.note = (
                f"Repeats the quantities of {', '.join(kept_names)}, so it is not read (they would count twice). "
                "Include it if it holds other lines."
            )
            continue
        for k, q in totals.items():
            kept[k] = kept.get(k, 0.0) + q
        kept_names.append(mapping.name)
    _exclude_unrecognized(grids, mappings, compared)


# ============================================================================== lines

@dataclass
class _Context:
    system: Optional[str] = None
    category: Optional[str] = None
    heading: Optional[str] = None
    heading_row: Optional[int] = None
    several: tuple[str, ...] = ()


_EXISTING_RE = re.compile(r"\(\s*E\s*\)|\(\s*EX\s*\)|\bEXISTING\b|\bEXIST\b\.?|\bEX\.")
_GLUED_INCH_RE = re.compile(r'(?<=")(?=[A-Z(])')
_SLASH_SPLIT_RE = re.compile(r"(?<=[A-Z])/(?=[A-Z])")

REASONS: dict[str, str] = {
    "subtotal": "Subtotal row; not counted again.",
    "no_quantity": "No quantity on this row.",
    "formula": "The quantity is a formula saved without its value. Open the file in Excel, save it and upload it again.",
    "zero": "The quantity is zero.",
    "negative": "The quantity is negative.",
    "lump_sum": "Lump-sum (LOT) line; only lengths and counts are compared.",
    "pipe_in_pieces": "Pipe listed in pieces (EA); pipe is compared in linear feet.",
    "count_in_lf": "Listed in linear feet; fittings, valves and fixtures are compared by count (EA).",
    "unknown_fitting": "Fitting type not recognized. Write it as 90, 45, tee, wye, cross, reducer, coupling or cap.",
    "unknown_fixture": "Fixture type not recognized.",
    "not_recognized": "Not recognized as pipe, a fitting, a valve or a fixture. Check the description or the column mapping.",
    "existing": "Existing work, left out like the project takeoff. Set Existing work to Compare in Tolerances to include it.",
}
for _code, (_phrases_, _sentence) in vocab.OUT_OF_SCOPE.items():
    REASONS[_code] = _sentence


def _text_of(v: Cell) -> str:
    return cell_text(v).strip()


def _row_text(grid: Grid, r: int, mapping: WorksheetMapping) -> str:
    """The row's description, or its text cells joined when the description cell is empty."""
    desc = _text_of(grid.cell(r, mapping.columns.get("description")))
    if desc:
        return desc
    skip = {mapping.columns.get(k) for k in ("quantity", "length", "count", "unit", "sheet", "notes")}
    parts = []
    for c, v in enumerate(grid.rows[r] if r < len(grid.rows) else []):
        if c in skip or v is None or isinstance(v, (int, float)):
            continue
        parts.append(_text_of(v))
    return " ".join(p for p in parts if p)


def _context_from(text: str) -> tuple[list[str], Optional[str]]:
    norm = _SLASH_SPLIT_RE.sub(" / ", normalize_label_text(text))
    ws = vocab.words(norm)
    systems = vocab.systems_in(ws)
    cats = {h[2] for h in vocab.find_phrases(ws, vocab.CATEGORY_PHRASES)}
    category = cats.pop() if len(cats) == 1 else None
    return systems, category


def _apply_heading(ctx: _Context, text: str, row: int) -> None:
    systems, category = _context_from(text)
    if not systems and category is None:
        return  # a location heading ('LEVEL 1', 'AREA B'): context unchanged
    if systems:
        ctx.system = systems[0] if len(systems) == 1 else None
        ctx.several = tuple(systems) if len(systems) > 1 else ()
        ctx.category = category
    elif category is not None:
        ctx.category = category
    ctx.heading = text.strip()[:80]
    ctx.heading_row = row


def _quantityless_kind(text: str) -> str:
    """A row without a quantity is a ``heading`` (names a system or category), an ``item``
    missing its quantity (has a size or names a fitting / valve / fixture) or a ``note``."""
    norm = normalize_label_text(text)
    ws = vocab.words(_GLUED_INCH_RE.sub(" ", norm))
    if not ws:
        return "note"
    if sizes_in_text(norm):
        return "item"
    systems, category = _context_from(text)
    if (systems or category) and len(ws) <= 8:
        return "heading"
    if vocab.fixture_in(ws) or vocab.fitting_in(ws) or vocab.valve_in(ws):
        return "item"
    return "note"


def _header_echo(grid: Grid, r: int, header_row: Optional[int]) -> bool:
    if header_row is None or r == header_row - 1:
        return False
    a = [canon(v) for v in grid.rows[r] if v is not None]
    b = [canon(v) for v in grid.rows[header_row - 1] if v is not None]
    return bool(a) and a == b


def read_lines(grids: Sequence[Grid], mappings: Sequence[WorksheetMapping]) -> list[ManualLine]:
    """Every takeoff row of the included worksheets (compared or with the reason it is not)."""
    by_name = {g.name: g for g in grids}
    lines: list[ManualLine] = []
    for mapping in mappings:
        grid = by_name.get(mapping.name)
        if grid is None or not mapping.included:
            continue
        lines.extend(_sheet_lines(grid, mapping))
    return lines


def _sheet_lines(grid: Grid, mapping: WorksheetMapping) -> list[ManualLine]:
    cols = mapping.columns
    tab_systems, tab_category = _context_from(grid.name)
    tab = _Context(system=tab_systems[0] if len(tab_systems) == 1 else None, category=tab_category)
    ctx = _Context()
    out: list[ManualLine] = []
    start = mapping.header_row or 0
    qty_cols = [cols.get(k) for k in _QTY_ROLES if cols.get(k) is not None]
    for r in range(start, len(grid.rows)):
        row = grid.rows[r]
        if not any(v is not None for v in row):
            continue
        if _header_echo(grid, r, mapping.header_row):
            continue
        text = _row_text(grid, r, mapping)
        q_len = parse_quantity(grid.cell(r, cols.get("length")))
        q_cnt = parse_quantity(grid.cell(r, cols.get("count")))
        q_gen = parse_quantity(grid.cell(r, cols.get("quantity")))
        has_qty = any(q[0] is not None for q in (q_len, q_cnt, q_gen))
        base = ManualLine(worksheet=grid.name, row=r + 1, text=text[:300])
        if text and vocab.is_total_row(text):
            out.append(_skip(base, "subtotal"))
            continue
        if not has_qty:
            if not text:
                continue
            kind = _quantityless_kind(text)
            if any((r, c) in grid.formulas for c in qty_cols) and kind != "heading":
                out.append(_skip(base, "formula"))
            elif kind == "heading":
                _apply_heading(ctx, text, r + 1)
            elif kind == "item":
                out.append(_skip(base, "no_quantity"))
            continue  # a note or a location heading ('LEVEL 1'): nothing to compare
        if not text:
            out.append(_skip(base, "not_recognized"))
            continue
        out.append(_interpret(base, grid, r, cols, q_len, q_cnt, q_gen, ctx, tab))
    return out


def _skip(line: ManualLine, code: str) -> ManualLine:
    line.compared = False
    line.reason_code = code
    line.reason = REASONS.get(code, code)
    return line


def _interpret(
    line: ManualLine,
    grid: Grid,
    r: int,
    cols: dict[str, int],
    q_len: tuple[Optional[float], Optional[str]],
    q_cnt: tuple[Optional[float], Optional[str]],
    q_gen: tuple[Optional[float], Optional[str]],
    ctx: _Context,
    tab: _Context,
) -> ManualLine:
    notes: list[str] = []
    norm = normalize_label_text(line.text)
    extra = " ".join(
        _text_of(grid.cell(r, cols.get(k))) for k in ("size", "system", "material", "tag") if cols.get(k) is not None
    )
    norm_all = normalize_label_text(f"{line.text} {extra}")
    spaced = _GLUED_INCH_RE.sub(" ", norm_all)
    ws = vocab.words(spaced)

    # ---------------------------------------------------------------- existing
    line.existing = bool(_EXISTING_RE.search(norm_all))

    # ------------------------------------------------------------------- sizes
    size_cell = grid.cell(r, cols.get("size"))
    sizes = sizes_in_text(norm)
    size = size_from_cell(size_cell) if size_cell is not None else None
    if size is None and sizes:
        size = sizes[0]
    size2 = sizes[1] if len(sizes) > 1 and sizes[0] == size else None
    if size is None:
        bare = leading_bare_size(norm)
        if bare is not None:
            size = bare
            notes.append("Size read without an inch mark.")

    # ------------------------------------------------------------------ system
    system: Optional[str] = None
    sys_cell = _text_of(grid.cell(r, cols.get("system")))
    if sys_cell:
        system = vocab.system_from_cell(sys_cell)
    if system is None:
        system = _compact_label_system(" ".join(vocab.without_fitting_names(norm.split())))
    several: list[str] = []
    if system is None:
        found = vocab.systems_in(vocab.without_fitting_names(vocab.words(_SLASH_SPLIT_RE.sub(" / ", spaced))))
        if len(found) == 1:
            system = found[0]
        elif len(found) > 1:
            several = found

    # ---------------------------------------------------------------- material
    material = _text_of(grid.cell(r, cols.get("material"))) or None
    if material is None:
        material = vocab.material_in(ws)

    # ------------------------------------------------------------- quantities
    unit_cell = vocab.unit_of(_text_of(grid.cell(r, cols.get("unit")))) if cols.get("unit") is not None else None
    gen_unit = unit_cell or q_gen[1]
    if q_len[0] is not None and q_cnt[0] is None and q_gen[0] is None:
        hint: Optional[str] = "LF"
    elif q_cnt[0] is not None and q_len[0] is None and q_gen[0] is None:
        hint = "EA"
    else:
        hint = gen_unit if gen_unit in ("LF", "EA", "M", "LOT") else (q_len[1] or None)
    if hint == "M":
        hint = "LF"
    if hint == "LOT":
        return _skip(line, "lump_sum")

    # ---------------------------------------------------------------- category
    oos = vocab.out_of_scope_in(ws)
    if oos:
        _fill(line, None, system, size, size2, material, notes)
        line.category = "other"
        return _skip(line, oos)
    cat_cell = vocab.category_from_cell(_text_of(grid.cell(r, cols.get("category")))) if cols.get("category") is not None else None
    # '6" Tee — Storm / Roof Drain': with a fitting named, 'ROOF DRAIN' is the system, not a fixture.
    fixture = vocab.fixture_in(vocab.without_system_names(ws) if vocab.fitting_in(ws, strict=True) else ws)
    tag_cell = _text_of(grid.cell(r, cols.get("tag")))
    if fixture is None and tag_cell:
        t = vocab.fixture_tag(normalize_label_text(tag_cell).replace(" ", ""))
        if t:
            fixture = t
    valve = vocab.valve_in(ws)
    fitting = vocab.fitting_in(ws)
    strong_fixture = fixture is not None and (_multiword_fixture(ws) or bool(fixture[1]))

    category: Optional[str]
    if cat_cell:
        category = cat_cell
    elif fixture and fixture[0] in vocab.VALVE_LIKE_FIXTURES:
        category = "fixture"
    elif valve:
        category = "valve"
    elif hint == "LF" and not vocab.fitting_in(ws, strict=True) and (
        size is not None or system or material or several or _names_pipe(ws) or ctx.system or tab.system
        or ctx.category == "pipe" or tab.category == "pipe"
    ):
        category = "pipe"  # a length with something that says pipe (not a sheet title such as 'PLUMBING PLAN')
    elif strong_fixture:
        category = "fixture"
    elif fitting:
        category = "fitting"
    elif fixture and not (size is not None and system):
        category = "fixture"  # a bare abbreviation ('LAV') in a sized pipe line names where it goes
    elif ctx.category:
        category = ctx.category
        notes.append(f"Category from the heading “{ctx.heading}” (row {ctx.heading_row}).")
    elif tab.category:
        category = tab.category
        notes.append(f"Category from the worksheet name “{line.worksheet}”.")
    elif size is not None and (system or material or ctx.system or tab.system):
        category = "pipe"
    else:
        category = None

    if category == "fixture" and hint == "LF" and not cat_cell:
        category = "pipe"  # '4" ROOF DRAIN' in LF is the storm pipe, not the drain
        if system is None and fixture and fixture[0] == "roof_drain":
            system = "STORM"

    # Inherit the system from the heading / worksheet when the row names none.
    if system is None and category in ("pipe", "fitting", "valve"):
        if several:
            notes.append(f"The description names several systems ({', '.join(several)}); none was used.")
        elif ctx.system:
            system = ctx.system
            notes.append(f"System from the heading “{ctx.heading}” (row {ctx.heading_row}).")
        elif ctx.several:
            notes.append(f"The heading “{ctx.heading}” names several systems ({', '.join(ctx.several)}); none was used.")
        elif tab.system:
            system = tab.system
            notes.append(f"System from the worksheet name “{line.worksheet}”.")

    _fill(line, category, system, size, size2, material, notes)
    if category is None or category == "other":
        line.category = "other"
        return _skip(line, vocab.out_of_scope_in(ws, weak=True) or "not_recognized")

    if category == "fixture":
        line.system = None
        line.size_in = line.size_label = line.size2_in = None
        line.material = None
        if fixture is None:
            return _skip(line, "unknown_fixture")
        line.item_type = fixture[0]
        line.tag = fixture[1] or (tag_cell or None)
    elif category == "fitting":
        if fitting is None:
            return _skip(line, "unknown_fitting")
        line.item_type, note = fitting
        if note:
            notes.append(note)
    elif category == "valve":
        line.item_type = "valve"
        if valve and valve != "valve":
            notes.append(f"Valve kind: {valve}.")
        if fixture and fixture[0] in vocab.VALVE_LIKE_FIXTURES:
            line.category = "fixture"
            line.item_type = fixture[0]
            line.system = line.size_in = line.size_label = None

    # --------------------------------------------------------------- quantity
    qty: Optional[float] = None
    unit: Optional[str] = None
    if line.category == "pipe":
        if q_len[0] is not None:
            qty, unit = q_len[0], "LF"
            if q_len[1] == "M":
                qty *= vocab.FEET_PER_METER
                notes.append("Converted from meters.")
        elif q_gen[0] is not None and gen_unit in (None, "LF", "M"):
            qty, unit = q_gen[0], "LF"
            if gen_unit == "M":
                qty *= vocab.FEET_PER_METER
                notes.append("Converted from meters.")
            elif gen_unit is None:
                notes.append("Unit not stated; read as linear feet.")
        else:
            return _skip(line, "pipe_in_pieces")
    else:
        if q_cnt[0] is not None:
            qty, unit = q_cnt[0], "EA"
        elif q_gen[0] is not None and gen_unit in (None, "EA"):
            qty, unit = q_gen[0], "EA"
        else:
            return _skip(line, "count_in_lf")
        if qty is not None and abs(qty - round(qty)) > 1e-6:
            notes.append("Count is not a whole number.")
    line.quantity = round(float(qty), 4) if qty is not None else None
    line.unit = unit  # type: ignore[assignment]
    sheet_ref = _text_of(grid.cell(r, cols.get("sheet")))
    line.sheet_ref = sheet_ref[:60] or None
    if line.quantity is None:
        return _skip(line, "no_quantity")
    if line.quantity == 0:
        return _skip(line, "zero")
    if line.quantity < 0:
        return _skip(line, "negative")
    if line.category == "pipe" and line.size_in is None:
        notes.append("No size found.")
    if line.category in ("pipe", "fitting", "valve") and line.system is None and not several:
        notes.append("No system found.")
    return line


def _fill(
    line: ManualLine,
    category: Optional[str],
    system: Optional[str],
    size: Optional[float],
    size2: Optional[float],
    material: Optional[str],
    notes: list[str],
) -> None:
    line.category = category  # type: ignore[assignment]
    line.system = system
    line.size_in = size
    line.size2_in = size2
    line.size_label = size_label(size)
    line.material = material[:80] if material else None
    line.notes = notes


def _compact_label_system(norm: str) -> Optional[str]:
    """System of a compact pipe label inside the text: ``2"CW``, ``4"S``, ``3/4" V``."""
    ws = norm.split()
    for i, w in enumerate(ws):
        if '"' not in w or not w[:1].isdigit() and not w.startswith("("):
            continue
        for window in (w, " ".join(ws[i : i + 2])):
            label = parse_pipe_label(window)
            if label is not None and label.system:
                return label.system
    return None


_PIPE_WORDS = frozenset({"PIPE", "PIPING", "PIPES", "TUBE", "TUBING", "LINE", "MAIN", "RISER", "BRANCH", "RUNOUT"})


def _names_pipe(ws: list[str]) -> bool:
    return any(w in _PIPE_WORDS for w in ws)


def _multiword_fixture(ws: list[str]) -> bool:
    return any(len(phrase) > 1 for phrase, _ in _fixture_hits(ws))


def _fixture_hits(ws: list[str]) -> Iterable[tuple[tuple[str, ...], str]]:
    for start, end, code in vocab.find_phrases(ws, vocab.FIXTURE_PHRASES):
        yield tuple(ws[start:end]), code


def stats(lines: Sequence[ManualLine], rows_read: int) -> dict:
    """Counts for :class:`~app.schemas_benchmark.BenchmarkStats`."""
    by_cat: dict[str, int] = {}
    by_reason: dict[str, int] = {}
    for line in lines:
        if line.compared:
            by_cat[line.category or "other"] = by_cat.get(line.category or "other", 0) + 1
        else:
            by_reason[line.reason_code or "other"] = by_reason.get(line.reason_code or "other", 0) + 1
    compared = sum(by_cat.values())
    return {
        "rows_read": rows_read,
        "lines": len(lines),
        "compared": compared,
        "not_compared": len(lines) - compared,
        "by_category": by_cat,
        "not_compared_by_reason": by_reason,
    }


def rows_read(grids: Sequence[Grid], mappings: Sequence[WorksheetMapping]) -> int:
    by_name = {g.name: g for g in grids}
    n = 0
    for m in mappings:
        g = by_name.get(m.name)
        if g is None or not m.included:
            continue
        n += sum(1 for row in g.rows[(m.header_row or 0):] if any(v is not None for v in row))
    return n
