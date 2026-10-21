"""Builders for hand-made PageData used by test_sheet_meta.py and test_scale_views.py.

Geometry is display space (pt, y down). Text bboxes are approximated the way CAD
exports look: glyph advance ~0.6 x size, line box height = size.
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from app.pipeline.types import PageData, Segment, Style, TextSpan, VPath

ARCH_D = (2592.0, 1728.0)  # 36x24 in
HALF_11X17 = (1224.0, 792.0)


def text_width(text: str, size: float) -> float:
    return 0.6 * size * max(len(text), 1)


@dataclass
class PageBuilder:
    width: float = ARCH_D[0]
    height: float = ARCH_D[1]
    index: int = 0
    rotation: int = 0
    texts: list[TextSpan] = field(default_factory=list)
    segments: list[Segment] = field(default_factory=list)
    paths: list[VPath] = field(default_factory=list)
    styles: dict[str, Style] = field(default_factory=dict)

    # ------------------------------------------------------------------ primitives
    def _style(self, width: float, dashes: str = "", layer: str = "") -> str:
        key = f"w{width:.2f}|#000000|{dashes}|{layer}"
        if key not in self.styles:
            self.styles[key] = Style(key=key, width=width, color="#000000", dashes=dashes, layer=layer)
        return key

    def text(self, text: str, x: float, y: float, size: float = 8.0, angle: float = 0.0,
             center: bool = False) -> TextSpan:
        """Place text with its box's top-left at (x, y) (or centered on (x, y))."""
        w = text_width(text, size)
        if angle in (90.0, -90.0):
            bw, bh = size, w
        else:
            bw, bh = w, size
        if center:
            x, y = x - bw / 2.0, y - bh / 2.0
        span = TextSpan(id=len(self.texts), text=text, bbox=(x, y, x + bw, y + bh), size=size, angle=angle)
        self.texts.append(span)
        return span

    def line(self, x1: float, y1: float, x2: float, y2: float, width: float = 0.5, dashes: str = "",
             layer: str = "", curve: bool = False) -> Segment:
        key = self._style(width, dashes, layer)
        sid = len(self.segments)
        seg = Segment(id=sid, x1=x1, y1=y1, x2=x2, y2=y2, style=key, path_id=len(self.paths), curve=curve)
        self.segments.append(seg)
        self.paths.append(VPath(id=len(self.paths), bbox=(min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)),
                                style=key, fill=None, closed=False, seg_ids=[sid], n_curves=int(curve),
                                seqno=len(self.paths)))
        return seg

    def polyline(self, pts: list[tuple[float, float]], **kw) -> None:
        for (a, b), (c, d) in zip(pts, pts[1:]):
            self.line(a, b, c, d, **kw)

    def rect(self, x0: float, y0: float, x1: float, y1: float, **kw) -> None:
        self.polyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)], **kw)

    def circle(self, cx: float, cy: float, r: float, n: int = 16, **kw) -> None:
        pts = [(cx + r * math.cos(2 * math.pi * k / n), cy + r * math.sin(2 * math.pi * k / n)) for k in range(n + 1)]
        for (a, b), (c, d) in zip(pts, pts[1:]):
            self.line(a, b, c, d, curve=True, **kw)

    # ------------------------------------------------------------------ drawing parts
    def border(self, margin: float = 36.0) -> tuple[float, float, float, float]:
        box = (margin, margin, self.width - margin, self.height - margin)
        self.rect(*box, width=1.4)
        return box

    def right_title_block(self, sheet_no: Optional[str], title_lines: list[str], strip_w: float = 288.0,
                          margin: float = 36.0, number_size: float = 36.0, title_size: float = 14.0,
                          project: bool = True) -> tuple[float, float, float, float]:
        """Border + right title strip modelled on the client's set."""
        x0, y0, x1, y1 = self.border(margin)
        sx = x1 - strip_w
        self.line(sx, y0, sx, y1, width=1.4)
        if project:
            self.text("PROJECT NAME", sx + 20, y0 + 30, size=8)
            self.text("STORE 135 - PRIMARY", sx + 20, y0 + 44, size=12)
            self.text("3000 MARKET PLACE DR.", sx + 20, y0 + 62, size=9)
            self.text("DATE: 01/11/2019", sx + 20, y0 + 90, size=7)
            self.text("JOB NO: 33461", sx + 20, y0 + 100, size=7)
            self.text("CONSTRUCTION SET", sx + 20, y1 - 360, size=16)
            self.text("REVISIONS", sx + 20, y1 - 320, size=7)
            self.text("ADDENDUM 1", sx + 20, y1 - 305, size=7)
        # Sheet title cell.
        cell_top = y1 - 220
        self.line(sx, cell_top, x1, cell_top)
        self.text("SHEET TITLE:", sx + 10, cell_top + 6, size=7)
        ty = cell_top + 40
        for t in title_lines:
            self.text(t, sx + strip_w / 2, ty, size=title_size, center=True)
            ty += title_size * 1.4
        no_top = y1 - 90
        self.line(sx, no_top, x1, no_top)
        self.text("SHEET NO.", sx + 10, no_top + 6, size=7)
        if sheet_no:
            self.text(sheet_no, sx + strip_w / 2, no_top + 50, size=number_size, center=True)
        return (x0, y0, sx, y1)

    def bottom_title_block(self, sheet_no: Optional[str], title_lines: list[str], band_h: float = 160.0,
                           margin: float = 36.0) -> tuple[float, float, float, float]:
        x0, y0, x1, y1 = self.border(margin)
        by = y1 - band_h
        self.line(x0, by, x1, by, width=1.4)
        self.line(x1 - 300, by, x1 - 300, y1)
        self.line(x1 - 700, by, x1 - 700, y1)
        self.text("ACME ENGINEERING INC.", x0 + 20, by + 30, size=12)
        self.text("123 MAIN ST, SUITE 100", x0 + 20, by + 50, size=8)
        self.text("DRAWING TITLE", x1 - 690, by + 10, size=7)
        ty = by + 50
        for t in title_lines:
            self.text(t, x1 - 680, ty, size=18)
            ty += 26
        self.text("SHEET", x1 - 290, by + 10, size=7)
        if sheet_no:
            self.text(sheet_no, x1 - 150, by + 85, size=40, center=True)
        return (x0, y0, x1, by)

    def view_title(self, x: float, y: float, number: Optional[str], title: str, scale: Optional[str],
                   size: float = 12.0, scale_size: float = 8.0, north: bool = False,
                   underline_extra: float = 0.0) -> None:
        """Bubble + title (top-left at x, y) + underline + scale note below; optionally a
        north arrow right of the title (placed like the synthetic generator does)."""
        tx = x
        if number is not None:
            r = size * 1.1
            self.circle(x + r, y + size / 2, r)
            self.text(number, x + r, y + size / 2, size=size, center=True)
            tx = x + 2 * r + size * 0.6
        self.text(title, tx, y, size=size)
        w = text_width(title, size)
        self.line(tx, y + size + 2, tx + w + underline_extra, y + size + 2, width=1.0)
        if scale:
            self.text(scale, tx, y + size + 5, size=scale_size)
        if north:
            cx, cy = tx + w + 60.0, y + size / 2
            self.circle(cx, cy, 9.0)
            self.polyline([(cx, cy - 12), (cx + 4.5, cy + 5.4), (cx, cy + 2.2), (cx - 4.5, cy + 5.4), (cx, cy - 12)])
            self.text("N", cx + 12, cy - 7, size=7)

    def dimension(self, x0: float, y0: float, x1: float, y1: float, label: str, size: float = 6.0,
                  style: str = "tick", ext: float = 12.0, break_line: bool = False) -> None:
        """An aligned dimension between (x0, y0) and (x1, y1) (horizontal or vertical)
        with ticks or arrows, extension lines and the text above / left of the line."""
        horizontal = abs(y1 - y0) < 1e-6
        if horizontal:
            a, b = sorted((x0, x1))
            w = text_width(label, size)
            mid = (a + b) / 2
            if break_line:
                self.line(a - 3, y0, mid - w / 2 - 2, y0, width=0.25)
                self.line(mid + w / 2 + 2, y0, b + 3, y0, width=0.25)
                self.text(label, mid, y0, size=size, center=True)
            else:
                self.line(a - 3, y0, b + 3, y0, width=0.25)
                self.text(label, mid - w / 2, y0 - size - 1.5, size=size)
            for xe in (a, b):
                self.line(xe, y0 - ext, xe, y0 + 2, width=0.25)
                if style == "tick":
                    self.line(xe - 2.5, y0 + 2.5, xe + 2.5, y0 - 2.5, width=0.7)
                else:  # arrows pointing outward to the extension lines
                    d = 6.0 if xe == a else -6.0
                    self.line(xe, y0, xe + d, y0 - 1.5, width=0.25)
                    self.line(xe, y0, xe + d, y0 + 1.5, width=0.25)
                    self.line(xe + d, y0 - 1.5, xe + d, y0 + 1.5, width=0.25)
        else:
            a, b = sorted((y0, y1))
            w = text_width(label, size)
            mid = (a + b) / 2
            self.line(x0, a - 3, x0, b + 3, width=0.25)
            # text reads bottom-to-top, sitting left of the line
            self.texts.append(TextSpan(id=len(self.texts), text=label,
                                       bbox=(x0 - size - 1.5, mid - w / 2, x0 - 1.5, mid + w / 2),
                                       size=size, angle=90.0))
            for ye in (a, b):
                self.line(x0 - 2, ye, x0 + ext, ye, width=0.25)
                self.line(x0 - 2.5, ye + 2.5, x0 + 2.5, ye - 2.5, width=0.7)

    def build(self, has_vector: Optional[bool] = None, is_raster: bool = False) -> PageData:
        return PageData(
            index=self.index,
            width=self.width,
            height=self.height,
            rotation=self.rotation,
            has_vector=bool(self.segments) if has_vector is None else has_vector,
            is_raster=is_raster,
            image=f"pages/page_{self.index:03d}.png",
            image_dpi=150,
            thumb=f"pages/thumb_{self.index:03d}.png",
            styles=dict(self.styles),
            paths=list(self.paths),
            segments=list(self.segments),
            texts=list(self.texts),
            layers=[],
        )


def plan_linework(pb: PageBuilder, x0: float, y0: float, x1: float, y1: float, rooms: int = 4) -> None:
    """Building-ish linework filling a box: outline, room partitions, some pipes."""
    pb.rect(x0, y0, x1, y1, width=0.7)
    dx = (x1 - x0) / rooms
    for k in range(1, rooms):
        xx = x0 + k * dx
        pb.line(xx, y0, xx, y0 + 0.4 * (y1 - y0), width=0.35)
        pb.line(xx, y0 + 0.55 * (y1 - y0), xx, y1, width=0.35)
    ym = (y0 + y1) / 2
    pb.line(x0, ym, x0 + 0.45 * (x1 - x0), ym, width=0.35)
    pb.line(x0 + 0.55 * (x1 - x0), ym, x1, ym, width=0.35)
    # a pipe run
    pb.polyline([(x0 + 20, y0 + 30), (x1 - 40, y0 + 30), (x1 - 40, y1 - 30)], width=1.4)


def riser_linework(pb: PageBuilder, x0: float, y0: float, x1: float, y1: float) -> None:
    """Isometric-ish riser: verticals and 30-degree branches."""
    cx = (x0 + x1) / 2
    pb.line(cx, y0, cx, y1, width=1.4)
    dx = (x1 - cx) * 0.9
    dy = min(dx * math.tan(math.radians(30)), 0.2 * (y1 - y0))
    for k in range(4):
        yy = y0 + dy + k * (y1 - y0 - dy) / 4
        pb.line(cx, yy, cx + dx, yy - dy, width=1.4)
        pb.line(cx, yy, cx - dx, yy - dy, width=1.4)


def corner_box_sheet() -> PageBuilder:
    """Revit-style: border plus a boxed title block in the bottom-right corner."""
    pb = PageBuilder()
    x0, y0, x1, y1 = pb.border()
    bx, by = x1 - 420, y1 - 260
    pb.rect(bx, by, x1, y1)
    pb.line(bx, by + 80, x1, by + 80)
    pb.line(bx, by + 180, x1, by + 180)
    pb.line(x1 - 140, by + 180, x1 - 140, y1)
    pb.text("ACME MEP ENGINEERS", bx + 10, by + 10, size=10)
    pb.text("TENANT IMPROVEMENT - BUILDING 4", bx + 10, by + 30, size=9)
    pb.text("PLUMBING FLOOR PLAN", bx + 20, by + 110, size=18)
    pb.text('SCALE: 1/4" = 1\'-0"', bx + 10, by + 190, size=7)
    pb.text("DATE: 03/02/2026", bx + 10, by + 205, size=7)
    pb.text("SHEET NUMBER", x1 - 130, by + 186, size=6)
    pb.text("P-101", x1 - 120, by + 210, size=32)
    return pb


# ----------------------------------------------------------------------------- generated sets

# TAKEOFF_GENERATED_DIR lets a developer point these checks at a freshly built set.
GENERATED_DIR = Path(os.environ.get("TAKEOFF_GENERATED_DIR") or Path(__file__).resolve().parent / "fixtures" / "generated")


def generated_pages() -> list[tuple[Path, int, dict]]:
    """``(pdf, page index, page truth)`` for every generated synthetic set
    (``fixtures/generated/<name>.pdf`` + ``<name>.truth.json``); empty when none exist.
    The set's variant info is attached to each page truth as ``_variant``."""
    out: list[tuple[Path, int, dict]] = []
    for pdf in sorted(GENERATED_DIR.glob("*.pdf")):
        truth_path = pdf.with_name(pdf.stem + ".truth.json")
        if not truth_path.exists():
            continue
        try:
            truth = json.loads(truth_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        variant = truth.get("variant", {}) or {}
        for i, pg in enumerate(truth.get("pages", [])):
            out.append((pdf, i, {**pg, "_variant": variant}))
    return out


def extract_generated_page(pdf: Path, index: int) -> PageData:
    """Extract one page with the real extractor."""
    from app.pipeline import pdf_extract

    with pdf_extract.PDF_LOCK, pdf_extract.open_pdf(str(pdf)) as doc:
        return pdf_extract.extract_page(doc.load_page(index), index)


def has_text_layer(page_truth: dict) -> bool:
    """False for flattened (raster) pages, SHX-text and outlined-text variants: nothing to
    read from the extracted page (outlined text is read by the pipeline's OCR step, which
    test_e2e covers end to end)."""
    v = page_truth.get("_variant", {})
    return (not page_truth.get("raster") and not v.get("raster_dpi") and not v.get("shx_text")
            and not v.get("outlined_text"))


# ----------------------------------------------------------------------------- real PDFs

def write_vector_pdf(path: Path, rotations: tuple[int, ...] = (0, 90)) -> None:
    """A small 11x17 vector sheet per rotation, drawn in DISPLAY space through
    ``page.derotation_matrix`` (so every page looks identical when displayed):
    right title strip "P1.0A / PLUMBING PLAN", a plan titled 1/4" = 1'-0" whose
    dimension strings measure 1/8" = 1'-0" (half-size print), and an NTS riser."""
    try:
        import pdf_testkit as kit
    except ImportError:  # tests/ became a package
        from tests import pdf_testkit as kit  # type: ignore[no-redef]

    doc = kit.Document()
    for rot in rotations:
        W, H = HALF_11X17
        page = doc.new_page(width=H, height=W) if rot in (90, 270) else doc.new_page(width=W, height=H)
        if rot:
            page.set_rotation(rot)
        M = page.derotation_matrix

        def P(x: float, y: float) -> "kit.Point":
            return kit.Point(x, y) * M

        sh = page.new_shape()

        def line(x1: float, y1: float, x2: float, y2: float, w: float = 0.5) -> None:
            sh.draw_line(P(x1, y1), P(x2, y2))
            sh.finish(width=w, color=(0, 0, 0))

        def text(x: float, y: float, s: str, size: float = 8.0) -> None:
            page.insert_text(P(x, y + size * 0.8), s, fontsize=size, rotate=page.rotation)

        for a, b, c, d in [(18, 18, 1206, 18), (1206, 18, 1206, 774), (1206, 774, 18, 774), (18, 774, 18, 18)]:
            line(a, b, c, d, 1.4)
        line(1060, 18, 1060, 774, 1.4)
        line(1060, 600, 1206, 600)
        text(1066, 606, "SHEET TITLE:", 5)
        text(1080, 630, "PLUMBING PLAN", 9)
        line(1060, 700, 1206, 700)
        text(1066, 706, "SHEET NO.", 5)
        text(1100, 730, "P1.0A", 20)
        for a, b, c, d in [(60, 60, 700, 60), (700, 60, 700, 500), (700, 500, 60, 500), (60, 500, 60, 60),
                           (300, 60, 300, 500), (60, 250, 300, 250)]:
            line(a, b, c, d, 0.7)
        sh.draw_circle(P(72, 536), 11)
        sh.finish(width=0.5, color=(0, 0, 0))
        text(68, 530, "1", 10)
        text(90, 530, "PLUMBING PLAN", 10)
        line(90, 543, 170, 543, 1)
        text(90, 546, 'SCALE: 1/4" = 1\'-0"', 6)
        x = 60.0
        for ft in (24, 10, 16, 20):
            L = ft * 9.0
            line(x - 3, 40, x + L + 3, 40, 0.25)
            for xe in (x, x + L):
                line(xe, 28, xe, 42, 0.25)
                line(xe - 2.5, 42.5, xe + 2.5, 37.5, 0.7)
            label = f"{ft}'-0\""
            text(x + L / 2 - len(label) * 1.8, 31, label, 6)
            x += L + 12
        line(900, 100, 900, 450, 1.4)
        for k in range(4):
            line(900, 150 + k * 80, 980, 110 + k * 80, 1.4)
            line(900, 150 + k * 80, 820, 110 + k * 80, 1.4)
        sh.draw_circle(P(832, 486), 11)
        sh.finish(width=0.5, color=(0, 0, 0))
        text(828, 480, "2", 10)
        text(850, 480, "WATER RISER DIAGRAM", 10)
        text(850, 496, "SCALE: NONE", 6)
        sh.commit()
    doc.save(path)
    doc.close()
