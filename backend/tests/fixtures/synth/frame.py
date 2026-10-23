"""Sheet border and the right-edge title block strip (like the client's set).

The title block carries the rotated project name, firm block, revision list, the
sheet title (bottom right) and the big sheet number (bottom-right corner).
All names and addresses are fictional.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Sequence

from .canvas import text_width
from .geom import BBox
from .styles import Pen
from .symbols import delta

if TYPE_CHECKING:
    from .context import SheetContext

SHEET_SIZES: dict[str, tuple[float, float]] = {
    "ARCH_D": (2592.0, 1728.0),  # 36 x 24 in
    "ANSI_D": (2448.0, 1584.0),  # 34 x 22 in (prints half-size on 11 x 17)
    "ARCH_E1": (3024.0, 2160.0),  # 42 x 30 in (prints at 0.367 on 11 x 17, like the client's set)
    "ARCH_E": (3456.0, 2592.0),  # 48 x 36 in
}
#: Paper a sheet can be printed on, fit to page (landscape, points).
PRINT_PAPER: dict[str, tuple[float, float]] = {"11x17": (1224.0, 792.0)}
MARGIN = 24.0
TB_WIDTH = 200.0

PROJECT = {
    "name": "MERIDIAN MUSIC",
    "store": "STORE 214 - TENANT IMPROVEMENT",
    "addr1": "1200 HARBOR AVENUE",
    "addr2": "SPRINGFIELD, ST 00000",
    "firm": "NORTHWIND",
    "firm2": "MEP ENGINEERS",
    "firm_addr": "400 CENTRAL AVE. SUITE 210 - LAKEVIEW, ST 00000",
    "job": "2611-04",
    "date": "03/02/2026",
}


def drawing_area(sc: "SheetContext") -> BBox:
    """Usable region left of the title block, inside the border."""
    return (MARGIN + 18.0, MARGIN + 18.0, sc.width - MARGIN - TB_WIDTH - 18.0, sc.height - MARGIN - 18.0)


def frame(sc: "SheetContext", sheet_number: str, title_lines: Sequence[str]) -> BBox:
    W, H = sc.width, sc.height
    cv = sc.cv
    border = sc.pen("border")
    tb = sc.pen("titleblock")
    thin = Pen(0.35, tb.color, (), tb.layer)
    x0, x1 = W - MARGIN - TB_WIDTH, W - MARGIN
    if sc.opts.print_to:
        # a sheet printed fit-to-page on smaller paper: its own paper edge is drawn too
        cv.rect((0.0, 0.0, W, H), Pen(0.5, tb.color, (), tb.layer))
    cv.rect((MARGIN, MARGIN, W - MARGIN, H - MARGIN), border)
    cv.line((x0, MARGIN), (x0, H - MARGIN), border)
    # trim marks every 25% along the edges, like plotted sheets
    for k in range(1, 4):
        cv.line((MARGIN + (x0 - MARGIN) * k / 4, MARGIN), (MARGIN + (x0 - MARGIN) * k / 4, MARGIN - 10), thin)
        cv.line((MARGIN + (x0 - MARGIN) * k / 4, H - MARGIN), (MARGIN + (x0 - MARGIN) * k / 4, H - MARGIN + 10),
                thin)
        cv.line((MARGIN, MARGIN + (H - 2 * MARGIN) * k / 4), (MARGIN - 10, MARGIN + (H - 2 * MARGIN) * k / 4), thin)

    tx = x0 + 12.0
    y = MARGIN + 18.0
    for line in (f"DATE: {PROJECT['date']}", f"JOB NO: {PROJECT['job']}", "DRAWN: JRM", "CHECKED BY: TB"):
        cv.text((tx, y), line, 6.0, role="titleblock")
        y += 10.0
    y += 6.0
    cv.line((x0, y), (x1, y), tb)
    y += 22.0
    cv.text((tx, y), PROJECT["firm"], 13.0, role="titleblock", bold=True)
    cv.text((tx + text_width(PROJECT["firm"], 13.0, True) + 4, y), PROJECT["firm2"], 7.0, role="titleblock")
    y += 11.0
    cv.text((tx, y), PROJECT["firm_addr"], 4.6, role="titleblock")
    y += 12.0
    cv.line((x0, y), (x1, y), tb)
    # rotated project name block (reads bottom-to-top, like the client's set)
    band_bot = y + 20.0 + 0.36 * H
    cx = x0 + 44.0
    cv.text((cx, band_bot), PROJECT["name"], 24.0, angle=90.0, role="titleblock", bold=True)
    cv.text((cx + 26.0, band_bot), PROJECT["store"], 11.0, angle=90.0, role="titleblock", bold=True)
    cv.text((cx + 64.0, band_bot), PROJECT["addr1"], 11.0, angle=90.0, role="titleblock", bold=True)
    cv.text((cx + 80.0, band_bot), PROJECT["addr2"], 11.0, angle=90.0, role="titleblock", bold=True)
    y = band_bot + 26.0
    cv.line((x0, y), (x1, y), tb)
    y += 26.0
    cv.text((tx, y), "CONSTRUCTION SET", 14.0, role="titleblock", bold=True)
    y += 10.0
    cv.text((x1 - 12.0, y), f"ISSUE DATE: {PROJECT['date']}", 5.0, anchor="r", role="titleblock")
    y += 14.0
    cv.line((x0, y), (x1, y), tb)
    y += 14.0
    cv.text((tx, y), "REVISIONS:", 6.0, role="titleblock")
    y += 14.0
    delta(sc, (tx + 8.0, y - 2.0), "1", side=11.0)
    cv.text((tx + 20.0, y), "ADDENDUM 1", 6.0, role="titleblock")
    cv.text((x1 - 12.0, y), "03.28.2026", 6.0, anchor="r", role="titleblock")
    cv.line((tx + 18.0, y + 3.0), (x1 - 10.0, y + 3.0), thin)
    for _ in range(5):
        y += 14.0
        cv.line((tx + 18.0, y + 3.0), (x1 - 10.0, y + 3.0), thin)
    # sheet title + number (bottom right)
    yt = H - MARGIN - 150.0
    cv.line((x0, yt), (x1, yt), tb)
    cv.text((tx, yt + 12.0), "SHEET TITLE:", 5.5, role="titleblock")
    ty = yt + 44.0 - 7.0 * (len(title_lines) - 1)
    for line in title_lines:
        cv.text(((x0 + x1) / 2, ty), line, 11.0, anchor="c", role="titleblock")
        ty += 15.0
    yn = H - MARGIN - 72.0
    cv.line((x0, yn), (x1, yn), tb)
    cv.text((tx, yn + 12.0), "SHEET NO:", 5.5, role="titleblock")
    cv.text(((x0 + x1) / 2, H - MARGIN - 18.0), sheet_number, 34.0, anchor="c", role="titleblock")
    _contractor_box(sc, x0)
    return drawing_area(sc)


def _contractor_box(sc: "SheetContext", x_tb: float) -> None:
    H = sc.height
    cv = sc.cv
    pen = sc.pen("titleblock")
    bx0, bx1 = x_tb - 330.0, x_tb - 14.0
    by0, by1 = H - MARGIN - 76.0, H - MARGIN - 12.0
    cv.rect((bx0, by0, bx1, by1), pen)
    cv.text((bx0 + 6.0, by0 + 12.0), "NOTE TO CONTRACTORS", 9.0, role="titleblock")
    lines = ["ALL SUBCONTRACTORS SHALL RECEIVE A COMPLETE SET OF CONSTRUCTION DOCUMENTS AND",
             "SPECIFICATIONS AND SHALL BE RESPONSIBLE FOR THEIR COMPLETE SCOPE OF WORK",
             "REGARDLESS OF WHERE IN THE DOCUMENT SET THE DESCRIPTION OF WORK APPEARS.",
             "VERIFY ALL CONDITIONS IN THE FIELD PRIOR TO STARTING CONSTRUCTION."]
    yy = by0 + 24.0
    for line in lines:
        cv.text((bx0 + 6.0, yy), line, 5.0, role="titleblock")
        yy += 9.0
