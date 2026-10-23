"""Ruled schedule tables drawn with lines + text (as CAD tables are exported)."""
from __future__ import annotations

from typing import TYPE_CHECKING, Sequence

from .geom import BBox

if TYPE_CHECKING:
    from .context import SheetContext


def table(sc: "SheetContext", x: float, y: float, title: str, columns: Sequence[tuple[str, float, str]],
          rows: Sequence[Sequence[str]], *, row_h: float = 19.0, size: float = 6.5, rules: bool = True) -> BBox:
    """Draw a schedule. ``columns`` = (header, width, align 'l'|'c'). Returns the table bbox.

    Layout: title bar, header row, body rows; all rules are line segments of one path
    (``rules=False``: text only, as tables exported without their grid)."""
    cv = sc.cv
    pen = sc.pen("table")
    width = sum(w for _, w, _ in columns)
    title_h, head_h = 24.0, 20.0
    y_head = y + title_h
    y_body = y_head + head_h
    y_end = y_body + row_h * len(rows)
    segs = [((x, y), (x + width, y)), ((x, y_head), (x + width, y_head)), ((x, y_body), (x + width, y_body)),
            ((x, y_end), (x + width, y_end)), ((x, y), (x, y_end)), ((x + width, y), (x + width, y_end))]
    for i in range(1, len(rows)):
        segs.append(((x, y_body + row_h * i), (x + width, y_body + row_h * i)))
    cx = x
    for _, w, _ in columns[:-1]:
        cx += w
        segs.append(((cx, y_head), (cx, y_end)))
    for a, b in segs if rules else ():
        cv.line(a, b, pen)
    cv.text((x + width / 2, y + title_h / 2), title, 10.0, anchor="c", valign="mid", role="table", bold=True)
    cx = x
    for head, w, _ in columns:
        cv.text((cx + w / 2, y_head + head_h / 2), head, size, anchor="c", valign="mid", role="table", bold=True)
        cx += w
    for r, row in enumerate(rows):
        cx = x
        cy = y_body + row_h * r + row_h / 2
        for (head, w, align), cell in zip(columns, row):
            if align == "c":
                cv.text((cx + w / 2, cy), cell, size, anchor="c", valign="mid", role="table")
            else:
                cv.text((cx + 5.0, cy), cell, size, anchor="l", valign="mid", role="table")
            cx += w
    return (x, y, x + width, y_end)
