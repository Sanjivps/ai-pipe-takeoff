"""Helpers for tests/test_fixtures.py: synthetic vector sheets drawn with PyMuPDF.

`page_data_from_pdf` converts a PyMuPDF page into the pipeline's `PageData` following
the contract in app/pipeline/types.py (display space, style keys, flattened curves).
It deliberately mirrors what `pipeline/pdf_extract.py` produces so the fixture module
can be tested in isolation; when the real extractor is available the tests also run
through it.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Optional

import pymupdf

from app.pipeline.types import PageData, Segment, Style, TextSpan, VPath

FONT = "helv"


# ----------------------------------------------------------------------------- converter


def _hex(c) -> str:
    if not c:
        return "none"
    return "#%02x%02x%02x" % tuple(int(round(v * 255)) for v in c[:3])


def _dash(d) -> str:
    if not d:
        return ""
    s = str(d).strip()
    if s.startswith("["):
        s = s[1 : s.index("]")]
    return " ".join(s.split())


def _bezier(p0, p1, p2, p3, n=8):
    out = []
    for i in range(n + 1):
        t = i / n
        a, b, c, d = (1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t**3
        out.append((a * p0.x + b * p1.x + c * p2.x + d * p3.x, a * p0.y + b * p1.y + c * p2.y + d * p3.y))
    return out


def page_data_from_pdf(page: pymupdf.Page, index: int = 0) -> PageData:
    m = page.rotation_matrix

    def tp(x: float, y: float) -> tuple[float, float]:
        p = pymupdf.Point(x, y) * m
        return (p.x, p.y)

    styles: dict[str, Style] = {}
    paths: list[VPath] = []
    segs: list[Segment] = []
    for d in page.get_drawings():
        width = round((d.get("width") or 0.0) / 0.05) * 0.05
        layer = d.get("layer") or ""
        stroke = d.get("type") in ("s", "fs")
        if stroke:
            key = f"w{width:.2f}|{_hex(d.get('color'))}|{_dash(d.get('dashes'))}|{layer}"
            styles.setdefault(key, Style(key, width, _hex(d.get("color")), _dash(d.get("dashes")), layer))
        else:
            key = f"fill|{_hex(d.get('fill'))}|{layer}"
            styles.setdefault(key, Style(key, 0.0, "none", "", layer))
        pid = len(paths)
        sids: list[int] = []
        n_curves = 0
        first = last = None

        def add(a, b, curve=False):
            nonlocal first, last
            if first is None:
                first = a
            last = b
            sid = len(segs)
            segs.append(Segment(sid, a[0], a[1], b[0], b[1], key, pid, curve))
            sids.append(sid)

        for it in d["items"]:
            op = it[0]
            if op == "l":
                add(tp(it[1].x, it[1].y), tp(it[2].x, it[2].y))
            elif op == "c":
                n_curves += 1
                pts = [tp(*p) for p in _bezier(it[1], it[2], it[3], it[4])]
                for a, b in zip(pts, pts[1:]):
                    add(a, b, True)
            elif op == "re":
                r = it[1]
                q = [tp(r.x0, r.y0), tp(r.x1, r.y0), tp(r.x1, r.y1), tp(r.x0, r.y1)]
                for a, b in zip(q, q[1:] + q[:1]):
                    add(a, b)
            elif op == "qu":
                qd = it[1]
                q = [tp(qd.ul.x, qd.ul.y), tp(qd.ur.x, qd.ur.y), tp(qd.lr.x, qd.lr.y), tp(qd.ll.x, qd.ll.y)]
                for a, b in zip(q, q[1:] + q[:1]):
                    add(a, b)
        if d.get("closePath") and first is not None and last is not None and math.dist(first, last) > 1e-6:
            add(last, first)
        if not sids:
            continue
        xs = [c for s in sids for c in (segs[s].x1, segs[s].x2)]
        ys = [c for s in sids for c in (segs[s].y1, segs[s].y2)]
        paths.append(
            VPath(pid, (min(xs), min(ys), max(xs), max(ys)), key if stroke else "", _hex(d.get("fill")) if d.get("fill") else None,
                  bool(d.get("closePath")), sids, n_curves, int(d.get("seqno") or 0))
        )

    texts: list[TextSpan] = []
    for b in page.get_text("dict")["blocks"]:
        for line in b.get("lines", []):
            dx, dy = line.get("dir", (1, 0))
            ang = round(math.degrees(math.atan2(-dy, dx)), 1)
            for s in line["spans"]:
                if not s["text"].strip():
                    continue
                r = pymupdf.Rect(s["bbox"]) * m
                r.normalize()
                texts.append(TextSpan(len(texts), s["text"], (r.x0, r.y0, r.x1, r.y1), s["size"], ang, s.get("font", "")))
    rect = page.rect
    return PageData(
        index=index, width=rect.width, height=rect.height, rotation=page.rotation, has_vector=len(segs) > 50,
        is_raster=False, image="", image_dpi=0, thumb="", styles=styles, paths=paths, segments=segs, texts=texts,
    )


# ----------------------------------------------------------------------------- drawing kit


def text_centered(page: pymupdf.Page, cx: float, cy: float, text: str, size: float = 6.0, rotate: int = 0) -> None:
    w = pymupdf.get_text_length(text, fontname=FONT, fontsize=size)
    if rotate == 90:  # reads bottom-to-top
        page.insert_text((cx + 0.35 * size, cy + w / 2), text, fontsize=size, fontname=FONT, rotate=90)
    else:
        page.insert_text((cx - w / 2, cy + 0.35 * size), text, fontsize=size, fontname=FONT)


def tag_oval(page, cx, cy, text, size=6.0, rotate=0) -> pymupdf.Rect:
    w = pymupdf.get_text_length(text, fontname=FONT, fontsize=size) + 1.6 * size
    h = 1.9 * size
    r = pymupdf.Rect(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
    if rotate == 90:
        r = pymupdf.Rect(cx - h / 2, cy - w / 2, cx + h / 2, cy + w / 2)
    page.draw_oval(r, color=(0, 0, 0), width=0.5)
    text_centered(page, cx, cy, text, size, rotate)
    return r


def tag_slot_pieces(page, cx, cy, text, size=6.0) -> pymupdf.Rect:
    """Oval drawn the CAD way: two half-circle arcs and two straight lines, separate paths."""
    tw = pymupdf.get_text_length(text, fontname=FONT, fontsize=size)
    r = 0.95 * size
    xl, xr = cx - tw / 2 - 0.2 * size, cx + tw / 2 + 0.2 * size
    page.draw_line((xl, cy - r), (xr, cy - r), width=0.5)
    page.draw_line((xl, cy + r), (xr, cy + r), width=0.5)
    sh = page.new_shape()
    sh.draw_sector((xr, cy), (xr, cy - r), -180, fullSector=False)
    sh.finish(width=0.5, color=(0, 0, 0), closePath=False)
    sh.commit()
    sh = page.new_shape()
    sh.draw_sector((xl, cy), (xl, cy + r), -180, fullSector=False)
    sh.finish(width=0.5, color=(0, 0, 0), closePath=False)
    sh.commit()
    text_centered(page, cx, cy, text, size)
    return pymupdf.Rect(xl - r, cy - r, xr + r, cy + r)


def tag_rounded(page, cx, cy, text, size=6.0) -> pymupdf.Rect:
    w = pymupdf.get_text_length(text, fontname=FONT, fontsize=size) + 1.4 * size
    h = 1.8 * size
    r = pymupdf.Rect(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
    page.draw_rect(r, color=(0, 0, 0), width=0.5, radius=0.35)
    text_centered(page, cx, cy, text, size)
    return r


def tag_circle(page, cx, cy, text, radius, size=6.0) -> pymupdf.Rect:
    page.draw_circle((cx, cy), radius, color=(0, 0, 0), width=0.5)
    text_centered(page, cx, cy, text, size)
    return pymupdf.Rect(cx - radius, cy - radius, cx + radius, cy + radius)


def hexagon(page, cx, cy, rx, ry, divider=False) -> pymupdf.Rect:
    pts = [(cx - rx, cy), (cx - rx / 2, cy - ry), (cx + rx / 2, cy - ry), (cx + rx, cy), (cx + rx / 2, cy + ry), (cx - rx / 2, cy + ry)]
    page.draw_polyline(pts + [pts[0]], color=(0, 0, 0), width=0.5, closePath=True)
    if divider:
        page.draw_line((cx - rx, cy), (cx + rx, cy), width=0.5)
    return pymupdf.Rect(cx - rx, cy - ry, cx + rx, cy + ry)


def tag_hex_numbered(page, cx, cy, text, num, size=6.0) -> pymupdf.Rect:
    """Equipment tag: hexagon split by a line, letters on top, number below ('HU' / '1')."""
    r = hexagon(page, cx, cy, 1.6 * size + 0.5 * pymupdf.get_text_length(text, fontname=FONT, fontsize=size), 1.45 * size, True)
    text_centered(page, cx, cy - 0.72 * size, text, size)
    text_centered(page, cx, cy + 0.75 * size, num, size)
    return r


def grid_bubble(page, cx, cy, label, radius=14.0, line_to=None, size=14.0) -> None:
    tag_circle(page, cx, cy, label, radius, size)
    if line_to is not None:
        page.draw_line((cx, cy + radius), line_to, width=0.35, dashes="[8 2 2 2] 0")


def delta(page, cx, cy, label, size=6.0) -> None:
    s = 1.6 * size
    page.draw_polyline([(cx, cy - s), (cx + s, cy + s * 0.8), (cx - s, cy + s * 0.8), (cx, cy - s)], width=0.5, closePath=True)
    text_centered(page, cx, cy + 0.2 * size, label, size)


def leader(page, pts: list[tuple[float, float]]) -> None:
    page.draw_polyline(pts, color=(0, 0, 0), width=0.35)
    # small filled arrowhead at the end
    (x0, y0), (x1, y1) = pts[-2], pts[-1]
    a = math.atan2(y1 - y0, x1 - x0)
    l, w = 3.0, 1.2
    p1 = (x1 - l * math.cos(a) + w * math.sin(a), y1 - l * math.sin(a) - w * math.cos(a))
    p2 = (x1 - l * math.cos(a) - w * math.sin(a), y1 - l * math.sin(a) + w * math.cos(a))
    page.draw_polyline([(x1, y1), p1, p2, (x1, y1)], color=(0, 0, 0), fill=(0, 0, 0), width=0.2, closePath=True)


def toilet(page, x, y) -> pymupdf.Rect:
    """Water closet plan symbol: tank rectangle + bowl ellipse (27 x 45 pt at 1/4")."""
    page.draw_rect(pymupdf.Rect(x, y, x + 27, y + 10), width=0.5)
    page.draw_oval(pymupdf.Rect(x + 3, y + 10, x + 24, y + 45), width=0.5)
    return pymupdf.Rect(x, y, x + 27, y + 45)


def floor_drain(page, cx, cy, r=4.0) -> pymupdf.Rect:
    """Floor drain symbol: circle with an inscribed square and a cross."""
    page.draw_circle((cx, cy), r, width=0.5)
    s = r * 0.62
    page.draw_rect(pymupdf.Rect(cx - s, cy - s, cx + s, cy + s), width=0.35)
    page.draw_line((cx - s, cy), (cx + s, cy), width=0.35)
    return pymupdf.Rect(cx - r, cy - r, cx + r, cy + r)


def chiral_block(page, ox, oy, rot=0, mirror=False, scale=1.0, variant="full") -> pymupdf.Rect:
    """Asymmetric test symbol (body + triangle + offset dot), placed with rotation/mirror.

    Local geometry spans x in [0, 24], y in [0, 12]. ``variant='body'`` draws only the
    body rectangle (a look-alike distractor).
    """

    def T(px, py):
        px, py = px * scale, py * scale
        if mirror:
            px = 24 * scale - px
        for _ in range(rot // 90):
            px, py = -py, px
        return (ox + px, oy + py)

    def poly(points, close=True):
        pts = [T(*p) for p in points]
        page.draw_polyline(pts + ([pts[0]] if close else []), width=0.5, closePath=close)

    poly([(0, 2), (16, 2), (16, 10), (0, 10)])
    if variant == "full":
        poly([(16, 0), (24, 6), (16, 12)])
        c = T(4, 6)
        page.draw_circle(c, 1.5 * scale, width=0.5)
        a, b = T(8, 2), T(8, 10)
        page.draw_line(a, b, width=0.5)
    xs = [T(x, y)[0] for x in (0, 24) for y in (0, 12)]
    ys = [T(x, y)[1] for x in (0, 24) for y in (0, 12)]
    return pymupdf.Rect(min(xs), min(ys), max(xs), max(ys))


# ----------------------------------------------------------------------------- the test sheet


@dataclass
class SheetTruth:
    tags: dict[str, int] = field(default_factory=dict)  # expected find_fixture_tags tag -> count
    plan_fixtures: dict[str, int] = field(default_factory=dict)  # expected detect_fixtures type -> count
    toilet_bbox: Optional[pymupdf.Rect] = None
    riser_bbox: Optional[tuple[float, float, float, float]] = None
    plan_bbox: Optional[tuple[float, float, float, float]] = None
    legend_fd_bbox: Optional[tuple[float, float, float, float]] = None
    fd_symbols: list[pymupdf.Rect] = field(default_factory=list)


def _inc(d: dict[str, int], k: str, n: int = 1) -> None:
    d[k] = d.get(k, 0) + n


def build_tag_sheet(path: str) -> SheetTruth:
    """A 36x24 sheet with a plan, a riser view repeating tags, a legend and many distractors."""
    doc = pymupdf.open()
    page = doc.new_page(width=2592, height=1728)
    t = SheetTruth(plan_bbox=(100, 100, 1500, 1200), riser_bbox=(1600, 100, 2400, 900))

    # ---- plan: real tags
    tag_oval(page, 300, 300, "WC"); _inc(t.tags, "WC")
    tag_oval(page, 360, 300, "LV"); _inc(t.tags, "LV")
    tag_slot_pieces(page, 420, 300, "FD"); _inc(t.tags, "FD")
    tag_rounded(page, 480, 300, "EWC"); _inc(t.tags, "EWC")
    tag_oval(page, 540, 300, "WH"); _inc(t.tags, "WH")
    tag_oval(page, 600, 300, "TMV"); _inc(t.tags, "TMV")
    tag_oval(page, 660, 300, "WC-1"); _inc(t.tags, "WC-1")
    tag_circle(page, 720, 300, "S", 6.0); _inc(t.tags, "S")
    tag_hex_numbered(page, 780, 300, "HU", "1"); _inc(t.tags, "HU-1")
    tag_oval(page, 300, 420, "CO", rotate=90); _inc(t.tags, "CO")
    tag_oval(page, 360, 420, "RP"); _inc(t.tags, "RP")
    tag_oval(page, 360, 434, "TS"); _inc(t.tags, "TS")  # stacked, touching ovals (as in the client set)
    tag_oval(page, 420, 420, "DCV"); _inc(t.tags, "DCV")
    tag_oval(page, 480, 420, "WHA"); _inc(t.tags, "WHA")  # unknown equipment tag in an oval
    # multipliers
    tag_oval(page, 300, 520, "LV"); _inc(t.tags, "LV")
    text_centered(page, 330, 520, "TYP. 3")
    tag_oval(page, 400, 520, "FD"); _inc(t.tags, "FD")
    text_centered(page, 400, 534, "(2)")
    tag_oval(page, 480, 520, "UR"); _inc(t.tags, "UR")
    text_centered(page, 505, 520, "x2")
    tag_oval(page, 560, 520, "MS"); _inc(t.tags, "MS")
    text_centered(page, 560, 534, "3 TOTAL")
    # leader to a toilet symbol
    t.toilet_bbox = toilet(page, 700, 600)
    tag_oval(page, 640, 560, "WC"); _inc(t.tags, "WC")
    leader(page, [(646.3, 564.4), (690.0, 600.0), (712.0, 625.0)])
    # untagged floor drains matching the legend symbol (one rotated; one with a nearby tag)
    for (x, y) in [(900, 700), (960, 720), (1020, 760)]:
        t.fd_symbols.append(floor_drain(page, x, y))
    tag_oval(page, 1035, 745, "FD"); _inc(t.tags, "FD")  # tags the third drain -> dedup

    # ---- plan: distractors
    text_centered(page, 300, 700, "MENS", 8)
    page.draw_rect(pymupdf.Rect(290, 708, 310, 718), width=0.5); text_centered(page, 300, 713, "128")
    text_centered(page, 380, 700, "JANITOR", 8)
    text_centered(page, 300, 760, "PROVIDE WC PER SPECIFICATION AND CONNECT TO 4\"S", 6)
    text_centered(page, 300, 780, "S", 6)  # bare single letter
    text_centered(page, 330, 780, '2"V', 6)
    text_centered(page, 360, 780, '1/2"CW', 6)
    text_centered(page, 400, 780, "(E)", 6)
    tag_circle(page, 450, 800, "3", 6.0)  # keyed note
    hexagon(page, 480, 800, 8, 7); text_centered(page, 480, 800, "4")  # keyed note hexagon
    delta(page, 520, 800, "1")  # revision delta
    tag_circle(page, 560, 800, "6", 7.0); text_centered(page, 560, 812, "P2.0")  # detail callout
    grid_bubble(page, 200, 140, "A", line_to=(200, 1100))
    grid_bubble(page, 260, 140, "S", line_to=(260, 1100))  # grid letter that is also a tag token
    grid_bubble(page, 140, 220, "1")
    tag_circle(page, 300, 1100, "1", 9.0, 9)  # view bubble
    text_centered(page, 380, 1100, "PLUMBING PLAN", 12)
    # abbreviation list (no enclosures)
    for k, (a, desc) in enumerate([("WC", "WATER CLOSET"), ("LV", "LAVATORY"), ("FD", "FLOOR DRAIN"), ("CO", "CLEANOUT")]):
        page.insert_text((1200, 300 + 10 * k), a, fontsize=6, fontname=FONT)
        page.insert_text((1230, 300 + 10 * k), desc, fontsize=6, fontname=FONT)

    # ---- legend block (tags in ovals with descriptions) + floor-drain legend symbol
    for k, (a, desc) in enumerate([("WC", "WATER CLOSET"), ("LV", "LAVATORY"), ("EWC", "ELECTRIC WATER COOLER")]):
        tag_oval(page, 1215, 420 + 16 * k, a)
        page.insert_text((1240, 422 + 16 * k), desc, fontsize=6, fontname=FONT)
    fd = floor_drain(page, 1215, 480)
    t.legend_fd_bbox = (fd.x0 - 1, fd.y0 - 1, fd.x1 + 1, fd.y1 + 1)
    page.insert_text((1240, 482), "FLOOR DRAIN", fontsize=6, fontname=FONT)

    # ---- riser view repeating plan tags
    page.draw_line((1700, 300), (1900, 200), width=0.7)
    tag_oval(page, 1750, 250, "WC"); _inc(t.tags, "WC")
    tag_oval(page, 1800, 250, "LV"); _inc(t.tags, "LV")
    tag_oval(page, 1850, 250, "FD"); _inc(t.tags, "FD")
    text_centered(page, 1800, 850, "WASTE & VENT RISER DIAGRAM", 12)

    doc.save(path)
    doc.close()

    # Expected plan fixtures (detect_fixtures, riser excluded, legend excluded by list rule)
    pf: dict[str, int] = {}
    for k, n in {
        "water_closet": 3, "lavatory": 4, "floor_drain": 1 + 2 + 1 + 2, "drinking_fountain": 1, "water_heater": 1,
        "mixing_valve": 1, "sink": 1, "humidifier": 1, "cleanout": 1, "backflow_preventer": 2, "other": 2,
        "urinal": 2, "mop_sink": 3,
    }.items():
        pf[k] = n
    t.plan_fixtures = pf
    return t


def iter_text(pd: PageData, text: str) -> Iterable[TextSpan]:
    return (s for s in pd.texts if s.text.strip() == text)
