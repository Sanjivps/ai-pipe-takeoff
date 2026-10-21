"""Synthetic look-alikes of the client's real sheets (reduced "Print to PDF" set) for the
view / scale / ductwork / symbol regression tests in ``test_realacc.py``.

Each builder reproduces one convention seen on the real set, with numbers only (no client
imagery): two partial plans of the same restroom side by side (water / waste & vent),
isometric riser diagrams, an enlarged-plan callout box with ``1/P1.1`` bubbles, an 11x17
half-size print with tiny lettering and no dimensions, mechanical ductwork drawn with the
same pen as condensate / refrigerant piping.
"""
from __future__ import annotations

import math
from typing import Optional

from app.pipeline.types import PageData, Segment, Style, TextSpan, VPath

from sheet_meta_helpers import HALF_11X17, PageBuilder

ISO_COS, ISO_SIN = math.cos(math.radians(30)), math.sin(math.radians(30))


def restroom(pb: PageBuilder, ox: float, oy: float, *, tags: bool = True, cleanouts: bool = False,
             size: float = 3.0) -> None:
    """A small restroom block (two rooms, a corridor) with room names and fixture tags,
    top-left at (ox, oy); 160 x 120 pt."""
    pb.rect(ox, oy, ox + 160, oy + 120, width=0.25)
    pb.line(ox + 80, oy, ox + 80, oy + 80, width=0.25)
    pb.line(ox, oy + 80, ox + 160, oy + 80, width=0.25)
    for name, x, y in (("MENS", ox + 20, oy + 10), ("WOMENS", ox + 100, oy + 10), ("JANITOR", ox + 60, oy + 95),
                       ("128", ox + 22, oy + 18), ("127", ox + 102, oy + 18), ("136", ox + 62, oy + 103)):
        pb.text(name, x, y, size=size)
    if tags:
        for tag, x, y in (("WC", ox + 15, oy + 40), ("WC", ox + 95, oy + 40), ("LV", ox + 15, oy + 60),
                          ("LV", ox + 95, oy + 60), ("FD", ox + 45, oy + 50), ("FD", ox + 125, oy + 50),
                          ("JS", ox + 30, oy + 100), ("WH", ox + 130, oy + 100)):
            pb.text(tag, x, y, size=size)
            pb.circle(x + 0.6 * size * len(tag) / 2, y + size / 2, 1.2 * size, n=12, width=0.35)
    if cleanouts:
        for x, y in ((ox + 60, oy + 30), (ox + 140, oy + 30)):
            pb.text("WCO", x, y, size=size)


def partial_plans_sheet(water_title: str = "PARTIAL WATER PLUMBING PLAN",
                        waste_title: str = "PARTIAL WASTE & VENT PLUMBING PLAN",
                        bubble_merge: bool = True) -> PageData:
    """11x17 sheet like the client's P1.1: two partial plans of one restroom side by side,
    tied together by a grid line, each titled with a bubble whose number is larger than the
    title text (the OCR'd 'Print to PDF' layout), plus an isometric riser below each."""
    pb = PageBuilder(*HALF_11X17)
    pb.right_title_block("P1.1", ["PLUMBING PARTIAL", "PLANS AND RISERS"], strip_w=150.0, number_size=18.0,
                         title_size=9.0, margin=18.0)
    restroom(pb, 150, 120)
    restroom(pb, 600, 120, cleanouts=True)
    # one grid line across both plans (joins them into one linework blob)
    pb.line(100, 110, 820, 110, width=0.25, dashes="12 3 2 3")
    for k, x in enumerate((180, 630)):  # some pipe-ish linework in each plan
        pb.line(x, 140, x, 230, width=0.5)
        pb.line(x, 230, x + 100, 230, width=0.5)
    for x, number, title in ((170, "2", water_title), (620, "1", waste_title)):
        # bubble number (9 pt) beside the 6 pt title, scale note right under the title
        if bubble_merge:
            pb.text(number, x, 300, size=9.0)
            pb.circle(x + 2.7, 304.5, 7.0, n=16, width=0.35)
        pb.text(title, x + 12, 301, size=6.2)
        pb.line(x + 12, 307.5, x + 12 + 0.6 * 6.2 * len(title), 307.5, width=0.6)
        pb.text("SCALE: 3/8\"=1'-0\"", x + 12, 308.5, size=3.9)
    iso_riser(pb, 200, 420)
    pb.text("4", 170, 560, size=9.0)
    pb.text("WATER RISER DIAGRAM", 182, 561, size=6.2)
    pb.text("SCALE: NONE", 182, 568, size=3.9)
    iso_riser(pb, 650, 420)
    pb.text("3", 620, 560, size=9.0)
    pb.text("WASTE & VENT RISER DIAGRAM", 632, 561, size=6.2)
    pb.text("SCALE: NONE", 632, 568, size=3.9)
    return pb.build()


def iso_riser(pb: PageBuilder, ox: float, oy: float, n: int = 4, length: float = 60.0, width: float = 0.5) -> None:
    """An isometric riser diagram: runs along the 30 / 150 degree axes with vertical drops."""
    x, y = ox, oy + 100
    for k in range(n):
        dx, dy = (ISO_COS * length, -ISO_SIN * length) if k % 2 == 0 else (-ISO_COS * length * 0.6,
                                                                          -ISO_SIN * length * 0.6)
        pb.line(x, y, x + dx, y + dy, width=width)
        pb.line(x + dx, y + dy, x + dx, y + dy + 25, width=width)  # a drop to a fixture
        x, y = x + dx, y + dy
    pb.line(ox, oy + 100, ox - ISO_COS * 40, oy + 100 - ISO_SIN * 40, width=width)
    pb.line(ox - ISO_COS * 40, oy + 100 - ISO_SIN * 40, ox - ISO_COS * 40 + ISO_COS * 70,
            oy + 100 - ISO_SIN * 40 - ISO_SIN * 70, width=width)


def plan_with_untitled_riser() -> PageData:
    """One titled plan (single anchor: the whole drawing area) with an isometric riser
    drawn in a corner of the same region and no title of its own."""
    pb = PageBuilder()
    pb.right_title_block("P1.0", ["PLUMBING PLAN"])
    for k in range(6):  # plan rooms
        x = 150 + 220 * k
        pb.rect(x, 200, x + 200, 600, width=0.25)
        pb.line(x + 20, 300, x + 180, 300, width=1.0)
    pb.line(150, 300, 1450, 300, width=1.0)
    iso_riser(pb, 1700, 900, n=6, length=120.0, width=1.0)
    pb.view_title(150, 1500, "1", "PLUMBING PLAN", "SCALE: 1/4\" = 1'-0\"")
    return pb.build()


def callout_sheet(bubble: bool = True, text_inside: bool = False, l_shape: bool = False,
                  detail_refs: int = 0, dashed_fill: bool = False) -> PageData:
    """11x17 main plan with an enlarged-plan callout: a heavy dashed outline around the
    restroom, '1/P1.1' bubbles beside it (or 'SEE ENLARGED PLAN 1/P1.1' inside)."""
    pb = PageBuilder(*HALF_11X17)
    pb.right_title_block("P1.0B", ["PLUMBING PLAN"], strip_w=150.0, number_size=18.0, title_size=9.0, margin=18.0)
    for k in range(8):  # building rooms
        x = 80 + 110 * k
        pb.rect(x, 80, x + 100, 520, width=0.25)
    restroom(pb, 600, 120, tags=False)
    box = [(590, 110), (770, 110), (770, 250), (590, 250)]
    if l_shape:  # the restroom block is wider at the top: an L
        box = [(560, 110), (770, 110), (770, 250), (620, 250), (620, 180), (560, 180)]
    pts = box + [box[0]]
    for (a, b), (c, d) in zip(pts, pts[1:]):
        if dashed_fill:
            _filled_dashes(pb, (a, b), (c, d))
        else:
            pb.line(a, b, c, d, width=0.7, dashes="6 2 1 2")
    if bubble:
        pb.text("1", 548, 150, size=3.2)
        pb.text("P1.1", 545, 156, size=3.2)
        pb.text("2", 562, 150, size=3.2)
        pb.text("P1.1", 559, 156, size=3.2)
    if text_inside:
        pb.text("SEE ENLARGED PLAN 1/P1.1", 640, 230, size=3.2)
    for k in range(detail_refs):  # equipment detail tags all over the plan: 'M2.0'
        pb.text("M2.0", 100 + 90 * k, 400, size=3.2)
    # pipes: one outside the callout, one inside
    pb.line(300, 300, 500, 300, width=0.5)
    pb.line(650, 150, 650, 230, width=0.5)
    pb.view_title(300, 600, "1", "PLUMBING PLAN", "SCALE: 3/16\" = 1'-0\"", size=6.2, scale_size=3.9)
    return pb.build()


def _filled_dashes(pb: PageBuilder, a: tuple[float, float], b: tuple[float, float], on: float = 6.0,
                   off: float = 1.5, w: float = 0.7) -> None:
    """A heavy dashed stroke the way 'Print to PDF' writes it: one small filled outline
    per dash (no stroke, fill only)."""
    L = math.dist(a, b)
    ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
    nx, ny = -uy * w / 2, ux * w / 2
    t = 0.0
    key = "fill|#000000|"
    if key not in pb.styles:
        pb.styles[key] = Style(key=key, width=0.0, color="none", dashes="", layer="")
    while t < L - 1e-9:
        t1 = min(L, t + on)
        p0 = (a[0] + ux * t, a[1] + uy * t)
        p1 = (a[0] + ux * t1, a[1] + uy * t1)
        quad = [(p0[0] + nx, p0[1] + ny), (p1[0] + nx, p1[1] + ny), (p1[0] - nx, p1[1] - ny), (p0[0] - nx, p0[1] - ny)]
        pid = len(pb.paths)
        ids = []
        for (x1, y1), (x2, y2) in zip(quad, quad[1:] + quad[:1]):
            sid = len(pb.segments)
            pb.segments.append(Segment(id=sid, x1=x1, y1=y1, x2=x2, y2=y2, style=key, path_id=pid))
            ids.append(sid)
        xs, ys = [q[0] for q in quad], [q[1] for q in quad]
        pb.paths.append(VPath(id=pid, bbox=(min(xs), min(ys), max(xs), max(ys)), style="", fill="#000000",
                              closed=True, seg_ids=ids, n_curves=0, seqno=pid))
        t = t1 + off


def reduced_print_plan(label_size: float = 2.9, page: tuple[float, float] = HALF_11X17,
                       dims: bool = False) -> PageData:
    """A plan sheet with a 3/16" note, many short annotations of ``label_size`` and (by
    default) no dimension strings."""
    pb = PageBuilder(*page)
    pb.right_title_block("P1.0A", ["PLUMBING PLAN"], strip_w=150.0, number_size=18.0, title_size=9.0, margin=18.0)
    for k in range(40):
        x, y = 80 + 20 * (k % 20), 100 + 30 * (k // 20)
        pb.text(f'{(k % 3) + 1}"CW', x, y, size=label_size)
        pb.text("LV", x, y + 200, size=label_size)
    for k in range(6):
        pb.rect(80 + 120 * k, 80, 190 + 120 * k, 520, width=0.25)
    if dims:
        for k in range(4):  # 10'-0" at 3/32" = 1'-0" (6.75 pt per foot): 67.5 pt
            pb.dimension(100 + 100 * k, 560, 167.5 + 100 * k, 560, "10'-0\"", size=label_size)
    pb.view_title(300, 600, "1", "PLUMBING PLAN", "SCALE: 3/16\" = 1'-0\"", size=6.2, scale_size=3.9)
    return pb.build()


def text_span(tid: int, text: str, x: float, y: float, size: float) -> TextSpan:
    return TextSpan(id=tid, text=text, bbox=(x, y, x + 0.6 * size * len(text), y + size), size=size, angle=0.0)


def find_view(views, title_part: str):
    return next(v for v in views if v.title and title_part in v.title)


def opt(v) -> Optional[dict]:
    return v.reference if v is not None else None
