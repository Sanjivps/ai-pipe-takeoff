"""Draw small legend / schedule sheets with PyMuPDF and extract them to PageData.

The drawings imitate the client's MP1.0 legend (line samples broken by inline
abbreviations, symbol glyphs left of fixture names, a long abbreviation list) and its
P2.0 schedules (gridded tables, combined ``TAG - DESCRIPTION`` cells, a paragraph-style
fixture list).
"""
from __future__ import annotations

import math
from typing import Optional, Sequence

import pymupdf

from app.pipeline.types import PageData, Segment, Style, TextSpan, VPath

FONT = "helv"
FS = 6.0
BLACK = (0, 0, 0)


def baseline_for(center_y: float, size: float = FS) -> float:
    """Baseline that vertically centres Helvetica text of ``size`` on ``center_y``."""
    return center_y + 0.39 * size


def text_width(text: str, size: float = FS) -> float:
    return pymupdf.get_text_length(text, fontname=FONT, fontsize=size)


def put_text(page: pymupdf.Page, x: float, cy: float, text: str, size: float = FS) -> None:
    page.insert_text((x, baseline_for(cy, size)), text, fontname=FONT, fontsize=size, color=BLACK)


def put_centered(page: pymupdf.Page, cx: float, cy: float, text: str, size: float = FS) -> None:
    put_text(page, cx - text_width(text, size) / 2.0, cy, text, size)


# ------------------------------------------------------------------------- legend parts


def line_type(
    page: pymupdf.Page,
    x: float,
    y: float,
    description: str,
    abbr: Optional[str] = None,
    length: float = 70.0,
    width: float = 0.8,
    dashes: Optional[str] = None,
    color: tuple[float, float, float] = BLACK,
) -> tuple[float, float, float, float]:
    """A legend line sample (broken by ``abbr`` if given) followed by its description."""
    if abbr:
        tw = text_width(abbr)
        gap0 = x + (length - tw) / 2.0 - 2.5
        gap1 = x + (length + tw) / 2.0 + 2.5
        page.draw_line((x, y), (gap0, y), color=color, width=width, dashes=dashes)
        page.draw_line((gap1, y), (x + length, y), color=color, width=width, dashes=dashes)
        put_centered(page, x + length / 2.0, y, abbr)
    else:
        page.draw_line((x, y), (x + length, y), color=color, width=width, dashes=dashes)
    put_text(page, x + length + 8.0, y, description)
    return (x, y, x + length, y)


def symbol(page: pymupdf.Page, x: float, y: float, kind: str, description: str, tag: Optional[str] = None) -> None:
    """A symbol glyph whose right edge is ~x+24, then the description at x+30."""
    if kind == "floor_drain":
        page.draw_circle((x + 18, y), 5.0, color=BLACK, width=0.5)
        page.draw_line((x + 14.5, y - 3.5), (x + 21.5, y + 3.5), color=BLACK, width=0.5)
        page.draw_line((x + 14.5, y + 3.5), (x + 21.5, y - 3.5), color=BLACK, width=0.5)
    elif kind == "cleanout":
        page.draw_circle((x + 18, y), 3.0, color=BLACK, fill=BLACK, width=0.5)
    elif kind == "wall_cleanout":
        page.draw_line((x, y), (x + 20, y), color=BLACK, width=0.8)
        page.draw_line((x + 20, y - 4), (x + 20, y + 4), color=BLACK, width=0.8)
        page.draw_circle((x + 23, y), 2.0, color=BLACK, width=0.5)
    elif kind == "valve":  # pipe stubs through a bow-tie
        page.draw_line((x - 10, y), (x + 13, y), color=BLACK, width=0.8)
        page.draw_line((x + 23, y), (x + 40, y), color=BLACK, width=0.8)
        page.draw_polyline([(x + 13, y - 4), (x + 23, y + 4), (x + 23, y - 4), (x + 13, y + 4), (x + 13, y - 4)],
                           color=BLACK, width=0.5)
        description_x = x + 46
        put_text(page, description_x, y, description)
        return
    elif kind == "water_closet":
        page.draw_rect(pymupdf.Rect(x - 20, y - 5, x - 8, y + 5), color=BLACK, width=0.5)
        page.draw_oval(pymupdf.Rect(x, y - 4.5, x + 24, y + 4.5), color=BLACK, width=0.5)
        if tag:
            put_centered(page, x + 12, y, tag, 5.0)
    elif kind == "arrow":
        page.draw_line((x, y), (x + 20, y), color=BLACK, width=0.8)
        page.draw_polyline([(x + 18, y - 2), (x + 24, y), (x + 18, y + 2)], color=BLACK, fill=BLACK, closePath=True)
    put_text(page, x + 30, y, description)


def abbreviation_rows(page: pymupdf.Page, x: float, y: float, rows: Sequence[tuple[str, str]], pitch: float = 10.0,
                      def_dx: float = 40.0) -> None:
    for i, (tok, definition) in enumerate(rows):
        cy = y + i * pitch
        put_text(page, x, cy, tok)
        put_text(page, x + def_dx, cy, definition)


def table(
    page: pymupdf.Page,
    x: float,
    y: float,
    title: Optional[str],
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    widths: Sequence[float],
    row_h: float = 12.0,
    left_align_first: bool = True,
    header_lines: Optional[Sequence[Sequence[str]]] = None,
) -> tuple[float, float, float, float]:
    """A gridded schedule: title above, one header row (or stacked header lines), data rows."""
    if title:
        put_text(page, x, y - 8.0, title, 8.0)
    total_w = sum(widths)
    n_header = 2 if header_lines else 1
    total_h = row_h * (len(rows) + n_header)
    page.draw_rect(pymupdf.Rect(x, y, x + total_w, y + total_h), color=BLACK, width=0.6)
    cx = x
    for w in widths[:-1]:
        cx += w
        page.draw_line((cx, y), (cx, y + total_h), color=BLACK, width=0.4)
    for r in range(n_header, len(rows) + n_header):
        page.draw_line((x, y + r * row_h), (x + total_w, y + r * row_h), color=BLACK, width=0.4)
    cx = x
    for c, w in enumerate(widths):
        if header_lines:
            for k, line in enumerate(header_lines):
                if line[c]:
                    put_centered(page, cx + w / 2.0, y + (k + 0.5) * row_h, line[c])
        else:
            put_centered(page, cx + w / 2.0, y + 0.5 * row_h, headers[c])
        cx += w
    for r, row in enumerate(rows):
        cy = y + (r + n_header + 0.5) * row_h
        cx = x
        for c, (w, cell) in enumerate(zip(widths, row)):
            if cell:
                if c == 0 and left_align_first:
                    put_text(page, cx + 3.0, cy, cell)
                else:
                    put_centered(page, cx + w / 2.0, cy, cell)
            cx += w
    return (x, y, x + total_w, y + total_h)


# --------------------------------------------------------------------------- extraction


def extract(page: pymupdf.Page, index: int = 0) -> PageData:
    """PageData via the real extractor when present, else a minimal local stand-in."""
    try:
        from app.pipeline.pdf_extract import extract_page
    except ImportError:  # pragma: no cover - only while pdf_extract is being written
        return _fallback_extract(page, index)
    return extract_page(page, index)


def _hex(c) -> str:  # noqa: ANN001
    if not c:
        return "none"
    return "#" + "".join(f"{int(round(v * 255)):02x}" for v in c[:3])


def _fallback_extract(page: pymupdf.Page, index: int) -> PageData:  # pragma: no cover
    styles: dict[str, Style] = {}
    segs: list[Segment] = []
    paths: list[VPath] = []
    for d in page.get_drawings():
        stroke = d.get("color")
        dashes = (d.get("dashes") or "").replace("[", "").split("]")[0].strip()
        if stroke is not None:
            w = round(float(d.get("width") or 0) / 0.05) * 0.05
            key = f"w{w:.2f}|{_hex(stroke)}|{dashes}|{d.get('layer') or ''}"
            styles.setdefault(key, Style(key, w, _hex(stroke), dashes, d.get("layer") or ""))
        else:
            key = f"fill|{_hex(d.get('fill'))}|{d.get('layer') or ''}"
            styles.setdefault(key, Style(key, 0.0, _hex(d.get("fill")), "", d.get("layer") or ""))
        pid = len(paths)
        ids: list[int] = []
        ncurve = 0
        for it in d["items"]:
            pts: list[tuple[float, float]] = []
            curve = False
            if it[0] == "l":
                pts = [tuple(it[1]), tuple(it[2])]
            elif it[0] == "re":
                r = it[1]
                pts = [(r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1), (r.x0, r.y1), (r.x0, r.y0)]
            elif it[0] == "qu":
                q = it[1]
                pts = [tuple(q.ul), tuple(q.ur), tuple(q.lr), tuple(q.ll), tuple(q.ul)]
            elif it[0] == "c":
                curve = True
                ncurve += 1
                p0, p1, p2, p3 = (tuple(p) for p in it[1:5])
                pts = []
                for k in range(9):
                    t = k / 8
                    pts.append(tuple((1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t * t * c + t ** 3 * e
                                     for a, b, c, e in zip(p0, p1, p2, p3)))
            for a, b in zip(pts, pts[1:]):
                if math.dist(a, b) > 1e-6:
                    ids.append(len(segs))
                    segs.append(Segment(len(segs), a[0], a[1], b[0], b[1], key, pid, curve))
        r = d["rect"]
        paths.append(VPath(pid, (r.x0, r.y0, r.x1, r.y1), key if stroke is not None else "", _hex(d.get("fill")) if d.get("fill") else None,
                           bool(d.get("closePath")), ids, ncurve, int(d.get("seqno", pid))))
    texts: list[TextSpan] = []
    for b in page.get_text("dict")["blocks"]:
        for line in b.get("lines", []):
            ux, uy = line["dir"]
            angle = math.degrees(math.atan2(-uy, ux))
            for s in line["spans"]:
                if s["text"].strip():
                    texts.append(TextSpan(len(texts), s["text"].strip(), tuple(s["bbox"]), s["size"], angle))
    return PageData(index=index, width=page.rect.width, height=page.rect.height, rotation=page.rotation,
                    has_vector=len(segs) > 50, is_raster=False, image="", image_dpi=150, thumb="", styles=styles,
                    paths=paths, segments=segs, texts=texts)


# ------------------------------------------------------------------------ whole sheets

#: (inline abbreviation, description, dash pattern) of the MP1.0-like piping legend column.
PIPING_ENTRIES: list[tuple[Optional[str], str, Optional[str]]] = [
    ("CW", "DOMESTIC COLD WATER", None),
    ("HW", "DOMESTIC HOT WATER", "[4 2] 0"),
    ("HWR", "DOMESTIC HOT WATER RECIRC.", "[6 2 1 2] 0"),
    ("S", "SOIL PIPING - ABOVE FLOOR (S)", None),
    ("W", "WASTE PIPING - ABOVE FLOOR (W)", None),
    ("V", "VENT PIPING (V)", "[6 3] 0"),
    ("G", "NATURAL GAS (G)", None),
    ("CD", "CONDENSATE DRAIN (CD)", None),
    ("T", "TRAP PRIMER LINE (T)", None),
    ("SCW", "SOFTENED COLD WATER (SCW)", None),
    ("FP", "FIRE PROTECTION (FP)", None),
    ("MA", "MEDICAL AIR (MA)", None),
    (None, "STORM DRAIN (ST)", "[8 3] 0"),
]

ABBREVIATION_LIST: list[tuple[str, str]] = [
    ("AFF", "ABOVE FINISHED FLOOR"), ("CWS", "CHILLED WATER SUPPLY"), ("D", "DRAIN"), ("G", "GROUND"),
    ("HWP", "HEATING WATER PUMP"), ("HWR", "HEATING HOT WATER RETURN"), ("RD", "ROOF DRAIN"), ("RD", "RETURN DUCT"),
    ("T", "TRAP PRIMER"), ("TW", "TEMPERED WATER"), ("V", "VOLT"), ("W", "WASTE"), ("WH", "WATER HEATER"),
    ("EWC", "ELECTRIC WATER COOLER"),
]


def draw_legend_sheet(page: pymupdf.Page) -> None:
    """An MP1.0-like symbols legend: piping line types, symbols, an abbreviation list, notes."""
    put_text(page, 60, 50, "PIPING", 8)
    y = 70.0
    for abbr, desc, dashes in PIPING_ENTRIES:
        line_type(page, 60, y, desc, abbr, dashes=dashes)
        y += 12
    put_text(page, 360, 50, "SYMBOLS", 8)
    y = 70.0
    for kind, desc, tag in [("floor_drain", "FLOOR DRAIN (FD)", None), ("cleanout", "CLEANOUT", None),
                            ("wall_cleanout", "WALL CLEANOUT (WCO)", None), ("valve", "BALL VALVE", None),
                            ("water_closet", "TANK TYPE WATER CLOSET & TYPE", "WC-1"), ("arrow", "DIRECTION OF FLOW", None)]:
        symbol(page, 340, y, kind, desc, tag)
        y += 16
    put_text(page, 600, 50, "ABBREVIATIONS", 8)
    abbreviation_rows(page, 600, 70, ABBREVIATION_LIST)
    put_text(page, 800, 70, "DCW - DOMESTIC COLD WATER")
    put_text(page, 800, 80, "IW = INDIRECT WASTE")
    put_text(page, 800, 90, "GW: GREASE WASTE")
    # general notes: list markers and numbers are not abbreviations
    put_text(page, 60, 400, "GENERAL NOTES", 8)
    for i, note in enumerate(["ALL PIPING SHALL BE INSTALLED PER CODE AND THE SPECIFICATIONS OF THE PROJECT MANUAL.",
                              "COORDINATE ALL WORK WITH OTHER TRADES PRIOR TO ROUGH-IN AND FABRICATION OF PIPING."]):
        put_text(page, 60, 415 + 10 * i, f"{chr(65 + i)}.")
        put_text(page, 75, 415 + 10 * i, note)
    for i, note in enumerate(["PROVIDE ACCESS PANELS AT ALL CONCEALED VALVES AND DEVICES REQUIRING SERVICE.",
                              "VERIFY EXISTING INVERT ELEVATIONS BEFORE STARTING ANY NEW SANITARY WORK HERE."]):
        put_text(page, 60, 445 + 10 * i, f"{i + 1}")
        put_text(page, 75, 445 + 10 * i, note)


SCHEDULE_ROWS = [
    ["WC-1", "WATER CLOSET, FLOOR MOUNTED, FLUSH VALVE", "AMERICAN STANDARD", '1"', "–", '4"', '2"'],
    ["LV-1", "LAVATORY, WALL HUNG", "KOHLER", '1/2"', '1/2"', '1-1/2"', '1-1/2"'],
    ["", "ADA COMPLIANT, OFFSET DRAIN", "", "", "", "", ""],
    ["MS-1", "MOP SINK", "FIAT", '3/4"', '3/4"', '3"', '2"'],
    ["FD-1", "FLOOR DRAIN", "J.R. SMITH", "–", "–", '3"', '2"'],
    ["WH-1", "ELECTRIC WATER HEATER 50 GAL", "A.O. SMITH", '3/4"', '3/4"', "–", "–"],
    ["EWC-1", "ELECTRIC WATER COOLER, BI-LEVEL", "ELKAY", '1/2"', "–", '1-1/4"', '1-1/4"'],
]

BRANCH_ROWS = [
    ["EWC - ELECTRIC WATER COOLER", '1/2"', "–", '2"', '2"'],
    ["FD - FLOOR DRAIN", "–", "–", '3"', '2"'],
    ["JS - JANITOR SINK", '3/4"', '3/4"', '3"', '2"'],
    ["LV - LAVATORY", '1/2"', '1/2"', '2"', '2"'],
    ["SINK - BREAK SINK", '1/2"', '1/2"', '2"', '2"'],
    ["WC - WATER CLOSET", '1-1/4"', "–", '4"', '3"'],
    ["", "", "", "", ""],
]

TAG_LIST = [
    ("DCV", "DOUBLE CHECK VALVE BACKFLOW PREVENTER: WATTS #719QT, MEETING ASSE 1015."),
    ("EWC", "ELECTRIC WATER COOLER (ADA ACCESSIBLE): ELKAY # EZSTL8C WALL-MOUNTED."),
    ("JS", "JANITOR'S SINK: STERN-WILLIAMS # MTB-2424, 24\" X 24\" X 10\" HIGH."),
    ("TP", "TRAP PRIMER: PRECISION PLUMBING PRODUCTS # PR-500 'PRIME RITE'."),
    ("TS", "TIME SWITCH: INTERMATIC # ET1705CSPST, 7 DAY, RECIRCULATION PUMP CONTROL."),
    ("WC", "FLOOR-MOUNTED WATER CLOSET (ADA ACCESSIBLE): AMERICAN STANDARD."),
    ("WHA", "WATER HAMMER ARRESTER: PRECISION PLUMBING PRODUCTS, PDI SIZES."),
]


def draw_schedule_sheet(page: pymupdf.Page) -> None:
    """A P2.0-like sheet: a MARK/DESCRIPTION schedule, the client's branch-connection schedule,
    equipment schedules without descriptions, a responsibility matrix and a paragraph tag list."""
    table(page, 60, 80, "PLUMBING FIXTURE SCHEDULE", ["MARK", "DESCRIPTION", "MANUFACTURER", "CW", "HW", "W", "V"],
          SCHEDULE_ROWS, [40, 170, 90, 30, 30, 34, 34])
    table(page, 520, 80, "FIXTURE BRANCH CONNECTION SCHEDULE", ["FIXTURE", "COLD WATER", "HOT WATER", "WASTE", "VENT"],
          BRANCH_ROWS, [120, 50, 50, 40, 40])
    put_text(page, 520, 250, "NOTE:")
    put_text(page, 530, 260, "PIPE SIZES SHOWN ARE MINIMUM.")
    table(page, 860, 80, "WATER HEATER SCHEDULE", ["MARK", "MANUFACTURER", "MODEL", "GALLONS"],
          [["WH", "A.O. SMITH", "DEL-40", "40"]], [40, 70, 60, 40])
    table(page, 860, 160, "EXPANSION TANK SCHEDULE", ["MARK", "MANUFACTURER / MODEL #", "TANK VOLUME (GAL)"],
          [["ET", "AMTROL THERM-X-TROL #ST-5", "2"]], [40, 110, 60])
    table(page, 860, 240, "PLUMBING RESPONSIBILITY SCHEDULE", ["ITEM", "EXISTING", "LANDLORD", "TENANT"],
          [["GAS METER", "X", "-", "-"], ["WATER METER", "X", "-", "-"]], [90, 40, 40, 40])
    put_text(page, 60, 400, "PLUMBING FIXTURE SCHEDULE:", 8)
    y = 420.0
    for tag, desc in TAG_LIST:
        put_text(page, 60, y, tag)
        put_text(page, 90, y, desc)
        put_text(page, 90, y + 9, "FAUCET- CHICAGO FAUCET # 895-317ABXKCP 4\" CENTERSET.")
        y += 24


def new_page(doc: pymupdf.Document, width: float = 1224.0, height: float = 792.0) -> pymupdf.Page:
    return doc.new_page(width=width, height=height)
