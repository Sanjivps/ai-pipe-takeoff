"""Source references: every drawing item counted in the takeoff, with where it is.

:func:`item_rows` lists, for each takeoff line, the pipes / fittings / fixtures counted in
it: their sheet, location on the sheet, view, review status, confidence and source, plus the
line's technical classification (system code and name, material, sizes, item type code,
existing flag). The rows of one line add up to the line's quantity (pipe LF before waste,
one EA per fitting or fixture). Hangers are calculated from pipe length and have no drawing
item of their own.

The line an item belongs to comes from ``TakeoffLine.item_refs`` when the takeoff carries
them; otherwise it is derived here with the takeoff engine's own counting and grouping rules
(:mod:`app.takeoff.compute`).

:func:`write_items_sheet` writes the rows as the Excel "Items" tab; :func:`items_csv` as CSV.
Pure functions over API schema objects; no database access.
"""
from __future__ import annotations

import csv
import io
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Optional

from openpyxl.styles import Alignment
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from app.schemas import FittingOut, FixtureOut, PipeOut, ProjectSettings, SheetOut, Takeoff, TakeoffLine
from app.schemas_views import fixture_repeats, reference_view_ids, uncounted_pipe_view_ids
from app.systems import size_label
from app.takeoff import compute
from app.takeoff.catalog import default_materials

__all__ = ["ITEM_COLUMNS", "ItemRow", "item_rows", "items_csv", "write_items_sheet"]

_CATEGORY_TITLES = {"pipe": "Pipe", "fitting": "Fitting", "fixture": "Fixture", "hanger": "Hanger"}
_VIEW_KIND_TITLES = {"plan": "Plan view", "riser": "Riser diagram", "detail": "Detail", "other": "View"}


@dataclass(frozen=True)
class ItemRow:
    """One counted drawing item and the takeoff line it is counted in."""

    line: TakeoffLine
    line_index: int  # position of the line in ``Takeoff.lines``
    kind: str  # pipe / fitting / fixture
    item_id: str
    sheet_id: str
    sheet_label: str
    sheet_title: Optional[str]
    view_title: Optional[str]
    x: Optional[float]  # location from the sheet's top-left corner
    y: Optional[float]
    location_unit: str  # "ft" (sheet scale) or "pt" (unscaled sheet: PDF points)
    quantity: float  # LF for pipe, 1 EA otherwise
    unit: str
    status: str  # Detected / Edited / Verified / Added by hand
    confidence: Optional[float]  # 0..1, detections only
    source: str  # automatic / manual


# ----------------------------------------------------------------- derivation

def _status_text(item: Any) -> str:
    status = getattr(item, "status", "auto")
    if status == "verified":
        return "Verified"
    if getattr(item, "source", "auto") == "manual":
        return "Added by hand"
    if status == "edited":
        return "Edited"
    return "Detected"


def _valid_ppf(value: Optional[float]) -> Optional[float]:
    return value if value is not None and math.isfinite(value) and value > 0 else None


def _midpoint(points: Sequence[Sequence[float]]) -> Optional[tuple[float, float]]:
    """Point halfway along a polyline (it lies on the pipe, unlike the bbox center)."""
    pts = [(float(p[0]), float(p[1])) for p in points if len(p) >= 2 and all(math.isfinite(float(c)) for c in p[:2])]
    if not pts:
        return None
    if len(pts) == 1:
        return pts[0]
    seglens = [math.dist(a, b) for a, b in zip(pts, pts[1:])]
    half = sum(seglens) / 2.0
    for (a, b), length in zip(zip(pts, pts[1:]), seglens):
        if half <= length and length > 0:
            t = half / length
            return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
        half -= length
    return pts[-1]


def _location(item: Any, kind: str) -> Optional[tuple[float, float]]:
    try:
        if kind == "pipe":
            return _midpoint(item.points)
        if kind == "fitting":
            x, y = float(item.x), float(item.y)
            return (x, y) if math.isfinite(x) and math.isfinite(y) else None
        x0, y0, x1, y1 = (float(v) for v in item.bbox)
        if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
            return None
        return (x0 + x1) / 2.0, (y0 + y1) / 2.0
    except (TypeError, ValueError, AttributeError):
        return None


class _Assigner:
    """Which takeoff line each counted item belongs to, by the engine's own rules."""

    def __init__(self, t: Takeoff, sheets: Mapping[str, SheetOut], settings: ProjectSettings, include_existing: bool):
        self.sheets = sheets
        self.include_existing = include_existing
        self.rules = list(settings.materials) or default_materials()
        # the takeoff's own rule: riser / detail views and reference-only views repeat items
        numbers = [s.sheet_number for s in sheets.values() if s.sheet_number]
        self.repeat = {sid: uncounted_pipe_view_ids(s.views, s.sheet_number, numbers) for sid, s in sheets.items()}
        self.fixture_repeat = {sid: reference_view_ids(s.views, s.sheet_number, numbers)[1]
                               for sid, s in sheets.items()}
        self.pipe_lines: dict[tuple, int] = {}
        self.fitting_lines: dict[tuple, int] = {}
        self.fixture_lines: dict[tuple, int] = {}
        for i, line in enumerate(t.lines):
            if _derived(line):
                continue
            if line.category == "pipe":
                self.pipe_lines[(line.system, line.size_in, line.material, line.existing)] = i
            elif line.category == "fitting":
                self.fitting_lines[(line.item_type, line.system, line.size_in, line.size2_label, line.existing)] = i
            elif line.category == "fixture":
                self.fixture_lines[(line.item_type, line.tag)] = i
        self._materials: dict[tuple, Optional[str]] = {}

    def _in_repeat(self, item: Any) -> bool:
        view_id = getattr(item, "view_id", None)
        return getattr(item, "source", "auto") != "manual" and view_id is not None and view_id in self.repeat.get(
            item.sheet_id, ())

    def pipe(self, p: PipeOut) -> Optional[int]:
        if p.sheet_id not in self.sheets:
            return None
        length = compute._clean_length(p.length_ft)
        if length is not None and length > 0 and self._in_repeat(p):
            return None
        if p.existing and not self.include_existing:
            return None
        if length is None or length <= 0 or length > compute._MAX_RUN_FT:
            return None
        system = compute._system_code(p.system)
        size = compute._clean_size(p.size_in)
        mkey = (system, size, p.material)
        if mkey not in self._materials:
            self._materials[mkey] = compute._resolve_material(self.rules, system, size, p.material)[0]
        return self.pipe_lines.get((system, size, self._materials[mkey], bool(p.existing)))

    def fitting(self, f: FittingOut) -> Optional[int]:
        if f.sheet_id not in self.sheets or self._in_repeat(f) or compute.is_suggestion(f):
            return None
        existing = bool(getattr(f, "existing", False))
        if existing and not self.include_existing:
            return None
        type_code = (f.type or "").strip() or "other"
        key = (type_code, compute._system_code(f.system), compute._clean_size(f.size_in),
               size_label(compute._clean_size(f.size2_in)), existing)
        return self.fitting_lines.get(key)

    def fixture(self, fx: FixtureOut) -> Optional[int]:
        if fx.sheet_id not in self.sheets or self._in_repeat(fx) or compute.is_suggestion(fx):
            return None
        dup = self.fixture_repeat.get(fx.sheet_id, {})
        if fx.source != "manual" and fx.view_id in dup and fixture_repeats(dup[fx.view_id], fx.tag):
            return None
        type_code = (fx.type or "").strip() or "other"
        tag = (fx.tag or "").strip().upper() or None
        return self.fixture_lines.get((type_code, tag))


def _derived(line: TakeoffLine) -> bool:
    """Vertical riser pipe and computed couplings: worked out from riser marks / pipe length
    (see ``TakeoffLine.basis``), like hangers they have no drawing item rows of their own."""
    return bool(getattr(line, "basis", None)) and line.item_type in ("riser", "coupling")


def _ref_key(ref: Any) -> Optional[tuple[str, str]]:
    """(kind, id) of an ``ItemRef`` (object or dict); None when unreadable."""
    kind = ref.get("kind") if isinstance(ref, dict) else getattr(ref, "kind", None)
    rid = ref.get("id") if isinstance(ref, dict) else getattr(ref, "id", None)
    return (str(kind), str(rid)) if kind and rid else None


def item_rows(
    t: Takeoff,
    sheets: Sequence[SheetOut],
    pipes: Sequence[PipeOut],
    fittings: Sequence[FittingOut],
    fixtures: Sequence[FixtureOut],
    settings: ProjectSettings,
    include_existing: Optional[bool] = None,
    filenames: Optional[Mapping[str, str]] = None,
) -> list[ItemRow]:
    """Counted items in takeoff-line order, then sheet order, then top-to-bottom on the sheet.

    ``include_existing`` must be the value the takeoff was built with (default: the project
    setting); ``sheets`` / items are the ones the takeoff was built from.
    """
    included = {s.id: s for s in sheets if s.included}
    labels = compute.sheet_labels(list(included.values()), filenames)
    sheet_order = {s.id: i for i, s in enumerate(sheets)}
    effective_existing = settings.include_existing if include_existing is None else bool(include_existing)
    items: dict[tuple[str, str], Any] = {}
    for kind, group in (("pipe", pipes), ("fitting", fittings), ("fixture", fixtures)):
        for item in group:
            items[(kind, item.id)] = item

    assigned: dict[int, list[tuple[str, Any]]] = {}
    assigner: Optional[_Assigner] = None
    derived: dict[int, list[tuple[str, Any]]] = {}
    for index, line in enumerate(t.lines):
        if line.category == "hanger" or _derived(line):
            continue
        refs = [k for k in (_ref_key(r) for r in (getattr(line, "item_refs", None) or [])) if k]
        found = [(kind, items[(kind, rid)]) for kind, rid in refs if (kind, rid) in items]
        if refs and found:
            assigned[index] = found
            continue
        if assigner is None:  # derive every line once
            assigner = _Assigner(t, included, settings, effective_existing)
            for p in pipes:
                if (i := assigner.pipe(p)) is not None:
                    derived.setdefault(i, []).append(("pipe", p))
            for f in fittings:
                if (i := assigner.fitting(f)) is not None:
                    derived.setdefault(i, []).append(("fitting", f))
            for fx in fixtures:
                if (i := assigner.fixture(fx)) is not None:
                    derived.setdefault(i, []).append(("fixture", fx))
        if index in derived:
            assigned[index] = derived[index]

    rows: list[ItemRow] = []
    for index in sorted(assigned):
        line = t.lines[index]
        line_rows: list[tuple[tuple, ItemRow]] = []
        for kind, item in assigned[index]:
            sheet = included.get(item.sheet_id)
            if sheet is None:
                continue
            row = _row(line, index, kind, item, sheet, labels.get(sheet.id) or compute.sheet_label(sheet))
            loc = _location(item, kind)
            line_rows.append(((sheet_order.get(sheet.id, 0), loc[1] if loc else 0.0, loc[0] if loc else 0.0,
                               item.id), row))
        rows += [row for _, row in sorted(line_rows, key=lambda pair: pair[0])]
    return rows


def _row(line: TakeoffLine, index: int, kind: str, item: Any, sheet: SheetOut, label: str) -> ItemRow:
    view = next((v for v in sheet.views if v.id == getattr(item, "view_id", None)), None)
    view_title = None
    if view is not None:
        view_title = (view.title or "").strip() or _VIEW_KIND_TITLES.get(view.kind, "View")
    ppf = _valid_ppf(sheet.scale.pts_per_ft) or (_valid_ppf(view.scale.pts_per_ft) if view is not None else None)
    loc = _location(item, kind)
    x = y = None
    if loc is not None:
        x, y = (loc[0] / ppf, loc[1] / ppf) if ppf else loc
        x, y = round(x, 2), round(y, 2)
    if kind == "pipe":
        quantity, unit = float(compute._clean_length(item.length_ft) or 0.0), "LF"
    else:
        quantity, unit = 1.0, "EA"
    confidence = None
    if getattr(item, "source", "auto") == "auto":
        try:
            c = float(item.confidence)
            confidence = c if math.isfinite(c) else None
        except (TypeError, ValueError):
            confidence = None
    return ItemRow(
        line=line,
        line_index=index,
        kind=kind,
        item_id=str(item.id),
        sheet_id=sheet.id,
        sheet_label=label,
        sheet_title=sheet.title,
        view_title=view_title,
        x=x,
        y=y,
        location_unit="ft" if ppf else "pt",
        quantity=quantity,
        unit=unit,
        status=_status_text(item),
        confidence=confidence,
        source="manual" if getattr(item, "source", "auto") == "manual" else "automatic",
    )


# ----------------------------------------------------------------- columns

@dataclass(frozen=True)
class _ItemCol:
    header: str
    get: Any  # Callable[[ItemRow], Any]
    fmt: Optional[str] = None
    width: Optional[float] = None


def _qty(row: ItemRow) -> float:
    return round(row.quantity, 2) if row.unit == "LF" else row.quantity


def _location_text(row: ItemRow) -> str:
    return "ft from top-left (sheet scale)" if row.location_unit == "ft" else "pt from top-left (no scale)"


ITEM_COLUMNS: tuple[_ItemCol, ...] = (
    _ItemCol("Takeoff Line", lambda r: r.line.description, width=44),
    _ItemCol("Category", lambda r: _CATEGORY_TITLES.get(r.line.category, r.line.category), width=10),
    _ItemCol("System Code", lambda r: r.line.system, width=11),
    _ItemCol("System", lambda r: r.line.system_name, width=22),
    _ItemCol("Material", lambda r: r.line.material, width=22),
    _ItemCol("Size", lambda r: r.line.size_label, width=8),
    _ItemCol("Size 2", lambda r: r.line.size2_label, width=8),
    _ItemCol("Item Type", lambda r: r.line.item_type, width=14),
    _ItemCol("Tag", lambda r: r.line.tag, width=8),
    _ItemCol("Existing", lambda r: "Yes" if r.line.existing else "No", width=9),
    _ItemCol("Quantity", _qty, "#,##0.00", width=10),
    _ItemCol("Unit", lambda r: r.unit, width=6),
    _ItemCol("Sheet", lambda r: r.sheet_label, width=12),
    _ItemCol("View", lambda r: r.view_title, width=22),
    _ItemCol("X", lambda r: r.x, "#,##0.0", width=9),
    _ItemCol("Y", lambda r: r.y, "#,##0.0", width=9),
    _ItemCol("Location Unit", _location_text, width=26),
    _ItemCol("Status", lambda r: r.status, width=13),
    _ItemCol("Confidence", lambda r: r.confidence, "0%", width=11),
    _ItemCol("Source", lambda r: r.source, width=10),
    _ItemCol("Item ID", lambda r: r.item_id, width=34),
)


def write_items_sheet(ws: Worksheet, rows: Sequence[ItemRow], *, set_cell: Any, header_font: Any, header_fill: Any,
                      border: Any, note_font: Any) -> None:
    """The "Items" tab: one row per counted item (styles passed in by ``export.py``)."""
    cols = ITEM_COLUMNS
    for c, col in enumerate(cols, start=1):
        cell = set_cell(ws.cell(row=1, column=c), col.header)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(vertical="center", horizontal="center" if col.fmt else "left", wrap_text=True)
        ws.column_dimensions[get_column_letter(c)].width = col.width or 12
    ws.row_dimensions[1].height = 30
    for r, row in enumerate(rows, start=2):
        for c, col in enumerate(cols, start=1):
            value = col.get(row)
            fmt = col.fmt
            if col.header == "Quantity" and row.unit == "EA":
                fmt = "#,##0"
            cell = set_cell(ws.cell(row=r, column=c), value, fmt)
            cell.border = border
    last = len(rows) + 1
    if not rows:
        set_cell(ws.cell(row=2, column=1), "No counted drawing items").font = note_font
        last = 2
    note_row = last + 2
    set_cell(ws.cell(row=note_row, column=1),
             "Each row is one pipe, fitting or fixture on the drawings. The rows of a takeoff line add up to its "
             "quantity (pipe LF before waste). Hangers are calculated from pipe length. X / Y locate the item "
             "from the sheet's top-left corner.").font = note_font
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(cols))}{last}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = "1:1"


def _csv_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.2f}"
    text = str(value)
    return "'" + text if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


def items_csv(rows: Sequence[ItemRow], comment_lines: Sequence[str] = ()) -> bytes:
    """Counted items as CSV (UTF-8 with BOM, CRLF), optional ``# ...`` comment lines first."""
    buf = io.StringIO()
    for text in comment_lines:
        buf.write(f"# {' '.join(text.split())}\r\n")
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow([col.header for col in ITEM_COLUMNS])
    for row in rows:
        out = []
        for col in ITEM_COLUMNS:
            value = col.get(row)
            if col.header == "Quantity":
                value = f"{row.quantity:.2f}" if row.unit == "LF" else f"{int(round(row.quantity))}"
            elif col.header in ("X", "Y"):
                value = "" if value is None else f"{value:.2f}"
            elif col.header == "Confidence":
                value = "" if value is None else f"{value:.2f}"
            out.append(_csv_text(value))
        writer.writerow(out)
    return buf.getvalue().encode("utf-8-sig")
