"""Drawing surface that maps *sheet space* onto a PDF page (``app.pdfdraw`` on pikepdf).

Sheet builders draw in sheet points (y down, origin top-left of the sheet as the
reader sees it). The canvas applies, in order:

1. ``scale``  — sheet -> display space (0.5 for the half-size 11x17 variants), plus
   ``offset`` for a sheet printed fit-to-page and centred on smaller paper;
2. the page's derotation matrix — display -> unrotated PDF space, so a page with
   ``/Rotate 90`` still *displays* exactly like the unrotated variants.

It also implements the variant switches that only change *how* geometry is emitted:
CAD layers (OCGs), SHX stroked text, and "exploded" sloppy-CAD pipe linework.
Ground truth never depends on those switches, only on ``scale``/``rotation``.
"""
from __future__ import annotations

import math
import random
from typing import Any, Literal, Optional, Sequence

import numpy as np
import pikepdf

from app import pdfdraw

from . import shxfont
from .geom import BBox, Pt, bbox_of, dist, text_axes
from .styles import Pen, RenderOptions

Anchor = Literal["l", "c", "r"]
VAlign = Literal["base", "mid", "top", "bottom"]

FONT_ASC = 1.075  # Helvetica ascender (what the PDF engine reports for span bboxes)
FONT_DESC = 0.299
CAP = 0.72  # cap height / font size


def text_width(s: str, size: float, bold: bool = False) -> float:
    """Advance width of ``s`` in Helvetica. Used for ALL layout (also in SHX mode)."""
    return pdfdraw.text_width(s, size, "hebo" if bold else "helv")


def _f32(v: float) -> float:
    return float(np.float32(v))


class Canvas:
    def __init__(self, pdf: pikepdf.Pdf, page: pikepdf.Page, opts: RenderOptions,
                 ocgs: dict[str, tuple[str, Any]], rng: random.Random):
        self.pdf = pdf
        self.page = page
        self.opts = opts
        self.scale = opts.scale
        self.offset = tuple(opts.offset) if any(opts.offset) else None  # fitted prints: sheet centred on the page
        self._ocgs = ocgs  # layer -> (resource name, OCG dictionary), shared by the document's pages
        self._rng = rng
        x0, y0, x1, y1 = (float(v) for v in page.obj.MediaBox)
        width, height = x1 - x0, y1 - y0
        self._rot = int(page.obj.get("/Rotate", 0)) % 360
        # display -> unrotated page space (inverse of the /Rotate display transform)
        self._derot = {0: (1.0, 0.0, 0.0, 1.0, 0.0, 0.0), 90: (0.0, -1.0, 1.0, 0.0, 0.0, height),
                       180: (-1.0, 0.0, 0.0, -1.0, width, height), 270: (0.0, 1.0, -1.0, 0.0, width, 0.0)}[self._rot]
        self._shape = pdfdraw.Shape(height)

    # ------------------------------------------------------------------ transforms
    def D(self, p: Sequence[float]) -> Pt:
        """Sheet -> display space."""
        if self.offset:
            return (p[0] * self.scale + self.offset[0], p[1] * self.scale + self.offset[1])
        return (p[0] * self.scale, p[1] * self.scale)

    def D_bbox(self, b: BBox) -> BBox:
        (x0, y0), (x1, y1) = self.D((b[0], b[1])), self.D((b[2], b[3]))
        return (x0, y0, x1, y1)

    def _P(self, p: Sequence[float]) -> tuple[float, float]:
        """Sheet -> unrotated page space, rounded to float32 like a PDF reader would."""
        if self.offset:
            x, y = _f32(p[0] * self.scale + self.offset[0]), _f32(p[1] * self.scale + self.offset[1])
        else:
            x, y = _f32(p[0] * self.scale), _f32(p[1] * self.scale)
        a, b, c, d, e, f = self._derot
        return _f32(x * a + y * c + e), _f32(x * b + y * d + f)

    def _oc(self, layer: str | None) -> Optional[str]:
        if not layer:
            return None
        if layer not in self._ocgs:
            self._ocgs[layer] = (f"MC{len(self._ocgs)}", pdfdraw.add_ocg(self.pdf, layer, on=True))
        return self._ocgs[layer][0]

    def _finish(self, pen: Pen, *, fill: Sequence[float] | None = None, close: bool = False,
                stroke: bool = True) -> None:
        dashes = None
        if pen.dashes:
            dashes = "[" + " ".join(f"{d * self.scale:g}" for d in pen.dashes) + "] 0"
        self._shape.finish(
            width=pen.width * self.scale if stroke else 0,
            color=pen.color if stroke else None,
            fill=fill,
            dashes=dashes,
            close_path=close,
            line_cap=0,
            line_join=1,
            oc=self._oc(pen.layer),
        )

    # ------------------------------------------------------------------ primitives
    def polyline(self, pts: Sequence[Pt], pen: Pen, *, closed: bool = False,
                 fill: Sequence[float] | None = None, stroke: bool = True) -> None:
        if len(pts) < 2:
            return
        self._shape.draw_polyline([self._P(p) for p in pts])
        self._finish(pen, fill=fill, close=closed, stroke=stroke)

    def line(self, a: Pt, b: Pt, pen: Pen) -> None:
        self._shape.draw_line(self._P(a), self._P(b))
        self._finish(pen)

    def lines(self, segs: Sequence[tuple[Pt, Pt]], pen: Pen) -> None:
        """Several disjoint segments as ONE path (one CAD block)."""
        if not segs:
            return
        for a, b in segs:
            self._shape.draw_line(self._P(a), self._P(b))
        self._finish(pen)

    def rect(self, b: BBox, pen: Pen, fill: Sequence[float] | None = None, stroke: bool = True) -> None:
        x0, y0, x1, y1 = b
        self._shape.draw_polyline([self._P(p) for p in [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]])
        self._finish(pen, fill=fill, close=True, stroke=stroke)

    def circle(self, c: Pt, r: float, pen: Pen, fill: Sequence[float] | None = None) -> None:
        self._shape.draw_circle(self._P(c), r * self.scale)
        self._finish(pen, fill=fill, close=True)

    def oval(self, b: BBox, pen: Pen, fill: Sequence[float] | None = None) -> None:
        """Ellipse inscribed in a sheet-space box (box edges are axis-aligned)."""
        (ax, ay), (bx, by) = self._P((b[0], b[1])), self._P((b[2], b[3]))
        self._shape.draw_oval((min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)))
        self._finish(pen, fill=fill, close=True)

    def arc(self, c: Pt, r: float, a0: float, a1: float, pen: Pen) -> None:
        """Circular arc (screen degrees, ccw from +x) as cubic Beziers of <= 90 deg."""
        n = max(1, int(math.ceil(abs(a1 - a0) / 90.0 - 1e-9)))
        step = (a1 - a0) / n
        for i in range(n):
            s0 = math.radians(a0 + step * i)
            s1 = math.radians(a0 + step * (i + 1))
            k = 4.0 / 3.0 * math.tan((s1 - s0) / 4.0) * r
            p0 = (c[0] + r * math.cos(s0), c[1] - r * math.sin(s0))
            p3 = (c[0] + r * math.cos(s1), c[1] - r * math.sin(s1))
            p1 = (p0[0] - k * math.sin(s0), p0[1] - k * math.cos(s0))
            p2 = (p3[0] + k * math.sin(s1), p3[1] + k * math.cos(s1))
            self._shape.draw_bezier(self._P(p0), self._P(p1), self._P(p2), self._P(p3))
        self._finish(pen)

    def cloud(self, pts: Sequence[Pt], pen: Pen, bump: float = 9.0) -> None:
        """Revision cloud along a closed polygon: a chain of outward bulging arcs."""
        path: list[tuple[Pt, Pt, Pt, Pt]] = []
        n = len(pts)
        for i in range(n):
            a, b = pts[i], pts[(i + 1) % n]
            L = dist(a, b)
            m = max(1, int(round(L / bump)))
            for j in range(m):
                p0 = (a[0] + (b[0] - a[0]) * j / m, a[1] + (b[1] - a[1]) * j / m)
                p3 = (a[0] + (b[0] - a[0]) * (j + 1) / m, a[1] + (b[1] - a[1]) * (j + 1) / m)
                dx, dy = (p3[0] - p0[0]), (p3[1] - p0[1])
                # outward normal for a clockwise (screen) polygon is the left normal
                nx, ny = dy * 0.55, -dx * 0.55
                p1 = (p0[0] + nx, p0[1] + ny)
                p2 = (p3[0] + nx, p3[1] + ny)
                path.append((p0, p1, p2, p3))
        for p0, p1, p2, p3 in path:
            self._shape.draw_bezier(self._P(p0), self._P(p1), self._P(p2), self._P(p3))
        self._finish(pen)

    # ------------------------------------------------------------------ pipes
    def pipe(self, pts: Sequence[Pt], pen: Pen, *, jitter_start: bool = False, jitter_end: bool = False) -> None:
        """A piece of pipe linework. In the exploded variant dashed lines become loose
        dash segments, polylines are split at vertices and random points, and joints
        get small random gaps/overlaps."""
        if len(pts) < 2:
            return
        if not self.opts.exploded:
            self.polyline(pts, pen)
            return
        solid = Pen(pen.width, pen.color, (), pen.layer)
        if pen.dashes:
            for a, b in _dash_pieces(pts, pen.dashes):
                self.line(a, b, solid)
            return
        pieces = self._split_random(list(pts))
        for i, piece in enumerate(pieces):
            js = jitter_start if i == 0 else True
            je = jitter_end if i == len(pieces) - 1 else True
            self.polyline(self._jitter(piece, js, je), solid)

    def _split_random(self, pts: list[Pt]) -> list[list[Pt]]:
        """Split at every vertex and at random interior points of long segments."""
        pieces: list[list[Pt]] = []
        for i in range(len(pts) - 1):
            a, b = pts[i], pts[i + 1]
            L = dist(a, b)
            cuts = [0.0]
            if L > 60.0:
                k = self._rng.randint(1, max(1, int(L // 90.0)))
                cuts += sorted(self._rng.uniform(0.2, 0.8) for _ in range(k))
            cuts.append(1.0)
            for c0, c1 in zip(cuts, cuts[1:]):
                if c1 - c0 <= 1e-6:
                    continue
                pieces.append([(a[0] + (b[0] - a[0]) * c0, a[1] + (b[1] - a[1]) * c0),
                               (a[0] + (b[0] - a[0]) * c1, a[1] + (b[1] - a[1]) * c1)])
        return pieces

    def _jitter(self, piece: list[Pt], js: bool, je: bool) -> list[Pt]:
        a, b = piece[0], piece[-1]
        L = dist(a, b)
        if L < 6.0:
            return piece
        ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L

        def amount() -> float:
            return self._rng.choice((-1.0, 1.0)) * self._rng.uniform(0.3, 1.5)

        if js:
            d = amount()  # >0 overlap (extend back), <0 gap
            a = (a[0] - ux * d, a[1] - uy * d)
        if je:
            d = amount()
            b = (b[0] + ux * d, b[1] + uy * d)
        return [a, b]

    # ------------------------------------------------------------------ text
    def text(self, pos: Pt, s: str, size: float, *, angle: float = 0.0, anchor: Anchor = "l",
             valign: VAlign = "base", role: str = "anno", bold: bool = False, real: bool | None = None,
             color: Sequence[float] | None = None) -> BBox:
        """Draw one line of text; returns its sheet-space bbox (span-style: ascender..descender).

        ``real=None`` -> real PDF text unless the SHX variant is active. Pipe labels pass
        ``real=True``: in the SHX variant they stay real text by design."""
        if not s:
            return (pos[0], pos[1], pos[0], pos[1])
        base, corners, w = text_geometry(pos, s, size, angle=angle, anchor=anchor, valign=valign, bold=bold)
        col = tuple(color) if color is not None else self.opts.text_color(role)
        is_real = (not self.opts.shx) if real is None else real
        if is_real:
            self._real_text(base, s, size, angle, bold, col, self.opts.layer(role))
        else:
            self._shx_text(base, s, size, angle, w, bold, col, self.opts.layer(role))
        return bbox_of(corners)

    def _real_text(self, base: Pt, s: str, size: float, angle: float, bold: bool, color: Sequence[float],
                   layer: str | None) -> None:
        P = self._P(base)
        tot = (angle + self._rot) % 360.0
        kw: dict[str, Any] = dict(fontsize=size * self.scale, fontname="hebo" if bold else "helv", color=color,
                                  oc=self._oc(layer))
        if abs(tot - round(tot / 90.0) * 90.0) < 1e-6:
            self._shape.insert_text(P, s, rotate=int(round(tot)) % 360, **kw)
        else:
            theta = math.radians(tot)
            c, s_ = round(math.cos(theta), 8), round(math.sin(theta), 8)
            self._shape.insert_text(P, s, morph=(P, (c, s_, -s_, c, 0.0, 0.0)), **kw)

    def _shx_text(self, base: Pt, s: str, size: float, angle: float, width: float, bold: bool,
                  color: Sequence[float], layer: str | None) -> None:
        u, v = text_axes(angle)
        strokes = shxfont.layout(s, CAP * size, target_width=width)
        pen = Pen(max(0.22, size * (0.11 if bold else 0.075)), tuple(color), (), layer)  # type: ignore[arg-type]
        for st in strokes:
            pts = [(base[0] + u[0] * x + v[0] * y, base[1] + u[1] * x + v[1] * y) for x, y in st]
            self._shape.draw_polyline([self._P(p) for p in pts])
        self._finish(pen)

    def commit(self) -> None:
        self._shape.commit(self.pdf, self.page, {res: ocg for res, ocg in self._ocgs.values()})

    def clip_begin(self, b: BBox) -> None:
        """Everything drawn until :meth:`clip_end` is clipped to the sheet-space box ``b``
        (a rectangular clip path, like a CAD viewport cropping a plan)."""
        self.commit()
        (ax, ay), (bx, by) = self._P((b[0], b[1])), self._P((b[2], b[3]))
        x0, x1 = min(ax, bx), max(ax, bx)
        h = float(self.page.obj.MediaBox[3])
        y0, y1 = h - max(ay, by), h - min(ay, by)  # page space is y down; PDF space y up
        pdfdraw.wrap_contents(self.pdf, self.page.obj)
        pdfdraw.append_contents(self.pdf, self.page.obj, (
            f"q\n{pdfdraw.fmt(x0)} {pdfdraw.fmt(y0)} {pdfdraw.fmt(x1 - x0)} {pdfdraw.fmt(y1 - y0)} re W n\n").encode())

    def clip_end(self) -> None:
        self.commit()
        pdfdraw.append_contents(self.pdf, self.page.obj, b"Q\n")


def text_geometry(pos: Pt, s: str, size: float, *, angle: float = 0.0, anchor: Anchor = "l",
                  valign: VAlign = "base", bold: bool = False) -> tuple[Pt, list[Pt], float]:
    """Baseline start, span-style corner points and advance width of a text line.

    Single source of truth for text placement: the drawing code and the ground-truth
    label boxes both use it, so they always agree."""
    w = text_width(s, size, bold)
    u, v = text_axes(angle)
    frac = {"l": 0.0, "c": 0.5, "r": 1.0}[anchor]
    down = {"base": 0.0, "mid": CAP * size / 2.0, "top": CAP * size, "bottom": -FONT_DESC * size}[valign]
    bx = pos[0] - u[0] * w * frac - v[0] * down
    by = pos[1] - u[1] * w * frac - v[1] * down
    corners = [(bx + u[0] * t + v[0] * h * size, by + u[1] * t + v[1] * h * size)
               for t, h in ((0.0, -FONT_DESC), (w, -FONT_DESC), (w, FONT_ASC), (0.0, FONT_ASC))]
    return (bx, by), corners, w


def _dash_pieces(pts: Sequence[Pt], pattern: Sequence[float]) -> list[tuple[Pt, Pt]]:
    """Explode a dashed polyline into its visible dash segments (pattern continues
    across vertices, like a PDF renderer would)."""
    out: list[tuple[Pt, Pt]] = []
    pat = list(pattern)
    idx, remaining, on = 0, pat[0], True
    for i in range(len(pts) - 1):
        a, b = pts[i], pts[i + 1]
        L = dist(a, b)
        if L == 0:
            continue
        ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
        pos = 0.0
        while pos < L - 1e-9:
            step = min(remaining, L - pos)
            if on and step > 0.05:
                out.append(((a[0] + ux * pos, a[1] + uy * pos), (a[0] + ux * (pos + step), a[1] + uy * (pos + step))))
            pos += step
            remaining -= step
            if remaining <= 1e-9:
                idx = (idx + 1) % len(pat)
                remaining = pat[idx]
                on = not on
    return out
