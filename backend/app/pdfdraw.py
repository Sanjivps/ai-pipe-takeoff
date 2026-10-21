"""Vector drawing and base-14 text on PDF pages, written with pikepdf.

Used by the marked-up PDF export (``app.takeoff.export``) and by the synthetic test
drawings (``tests/fixtures/synth``). A :class:`Shape` collects paths and text for one
page in *page space* -- origin at the top-left of the page box, y down, 1 unit = 1 pt
(the pipeline's unrotated space) -- and :meth:`Shape.commit` appends them to the page
as one content stream, after wrapping the existing content in ``q``/``Q`` so its
graphics state cannot leak into the overlay.

Each finished path is its own ``q ... Q`` block (line join / cap / dashes, optional
``/OC`` layer, path, width, close, colors, paint operator); text blocks follow all
paths of the shape. Points are rounded to float32 before the page-space -> PDF
transform and numbers are written so they read back as exactly the float32 values PDF
readers use (no exponents): drawings made this way extract bit-identically to the same
drawings made by the MuPDF-based generator this replaced.

Text uses the standard Helvetica fonts (not embedded, every viewer has them) with
WinAnsi encoding; :func:`text_width` gives advance widths from their Adobe metrics.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from typing import Any, Optional, Union

import numpy as np
import pikepdf

Point = tuple[float, float]
Color = Optional[Sequence[float]]

#: Font resource name -> base-14 font. The names are what content streams reference.
BASE14_FONTS = {
    "helv": "Helvetica",
    "hebo": "Helvetica-Bold",
    "heit": "Helvetica-Oblique",
    "hebi": "Helvetica-BoldOblique",
    "tiro": "Times-Roman",
    "cour": "Courier",
}
_KAPPA = 0.55228474983  # bezier handle length of a quarter circle


# ======================================================================= numbers


def fmt(value: float) -> str:
    """``value`` as a PDF number that parses to the same float32 (no exponent).

    Values below 1 drop their leading zero (``.35``).
    """
    f = float(np.float32(value))
    if f == 0:
        return "-0" if math.copysign(1.0, f) < 0 else "0"
    if 1e-4 <= abs(f) < 1e9:
        s = "%.9g" % f
        if "e" not in s:
            if "." in s:
                s = s.rstrip("0").rstrip(".")
            if s.startswith("0."):
                s = s[1:]
            elif s.startswith("-0."):
                s = "-" + s[2:]
            return s
    s = np.format_float_positional(np.float32(f), trim="-")
    if s.startswith("0."):
        s = s[1:]
    elif s.startswith("-0."):
        s = "-" + s[2:]
    return s


def fmt_seq(values: Iterable[float]) -> str:
    return " ".join(fmt(v) for v in values)


def color_ops(color: Color, kind: str) -> str:
    """``"r g b RG "`` (stroke, ``kind == "c"``) / ``"r g b rg "`` (fill, ``"f"``); gray and
    CMYK use ``G``/``g`` and ``K``/``k``. Empty for None."""
    if color is None:
        return ""
    if isinstance(color, (int, float)):
        color = (color,)
    ops = {1: ("G", "g"), 3: ("RG", "rg"), 4: ("K", "k")}.get(len(color))
    if ops is None:
        raise ValueError(f"bad color {color!r}")
    return f"{fmt_seq(color)} {ops[0] if kind == 'c' else ops[1]} "


# ========================================================================== text

_widths: dict[str, list[float]] = {}


def _width_table(base_font: str) -> list[float]:
    """Advance widths (fraction of the font size, float32-rounded) of codes 0..255."""
    table = _widths.get(base_font)
    if table is None:
        from reportlab.pdfbase.pdfmetrics import getFont

        font = getFont(base_font)
        table = []
        for code in range(256):
            try:
                w = font.stringWidth(chr(code), 1000.0) if 32 <= code < 128 or code >= 160 else 0.0
            except Exception:  # noqa: BLE001 - glyph without metrics
                w = 0.0
            table.append(float(np.float32(w / 1000.0)))
        _widths[base_font] = table
    return table


def text_width(text: str, size: float, font: str = "helv") -> float:
    """Advance width of ``text`` at ``size`` pt in a base-14 font (resource name or base name).

    Characters outside Windows-1252 count as a middle dot, as they are written.
    """
    table = _width_table(BASE14_FONTS.get(font, font))
    w = 0.0
    for ch in text:
        w += table[_cp1252(ch)]
    return w * size


def _cp1252(ch: str) -> int:
    try:
        return ch.encode("cp1252")[0]
    except (UnicodeEncodeError, IndexError):
        return 0xB7


def encode_text(text: str) -> bytes:
    """WinAnsi bytes of ``text`` (unencodable characters become a middle dot)."""
    return bytes(_cp1252(ch) for ch in text)


def rotation(degrees: float) -> tuple[float, ...]:
    """Rotation matrix (row-vector convention; exact for multiples of 90 degrees)."""
    deg = degrees % 360
    if deg in (0, 90, 180, 270):
        c, s = {0: (1.0, 0.0), 90: (0.0, 1.0), 180: (-1.0, 0.0), 270: (0.0, -1.0)}[int(deg)]
    else:
        r = math.radians(degrees)
        c, s = math.cos(r), math.sin(r)
    return (c, s, -s, c, 0.0, 0.0)


# ========================================================================= shapes


class Shape:
    """Paths and text for one page, in page space (see module docstring).

    ``height`` is the PDF y of the page box top, ``x`` / ``y`` its offset: a page-space
    point ``(px, py)`` is written at PDF ``(px + x, height - py - y)``.
    """

    def __init__(self, height: float, x: float = 0.0, y: float = 0.0) -> None:
        self.height = float(height)
        self.x = float(x)
        self.y = float(y)
        self.draw_cont = ""
        self.text_cont = ""
        self.total = ""
        self.last_point: Optional[Point] = None
        self.fonts: dict[str, str] = {}  # resource name -> base-14 font
        self.layers: set[str] = set()
        self.alphas: dict[str, tuple[float, float]] = {}

    # ------------------------------------------------------------------ geometry
    def _pdf(self, p: Point) -> str:
        # float32 in, one rounding out, then 5 decimals: what the MuPDF-based writer
        # produced (so regenerated drawings extract exactly like the old ones)
        x, y = float(np.float32(p[0])), float(np.float32(p[1]))
        return f"{fmt(_r5(float(np.float32(x + self.x))))} {fmt(_r5(float(np.float32(self.height - y - self.y))))}"

    def draw_line(self, p1: Point, p2: Point) -> Point:
        p1, p2 = _pt(p1), _pt(p2)
        if self.last_point != p1:
            self.draw_cont += self._pdf(p1) + " m\n"
        self.draw_cont += self._pdf(p2) + " l\n"
        self.last_point = p2
        return p2

    def draw_polyline(self, points: Sequence[Point]) -> Point:
        pts = [_pt(p) for p in points]
        for i, p in enumerate(pts):
            if i == 0:
                if self.last_point != p:
                    self.draw_cont += self._pdf(p) + " m\n"
            else:
                self.draw_cont += self._pdf(p) + " l\n"
        self.last_point = pts[-1]
        return pts[-1]

    def draw_bezier(self, p1: Point, p2: Point, p3: Point, p4: Point) -> Point:
        p1, p2, p3, p4 = _pt(p1), _pt(p2), _pt(p3), _pt(p4)
        if self.last_point != p1:
            self.draw_cont += self._pdf(p1) + " m\n"
        self.draw_cont += f"{self._pdf(p2)} {self._pdf(p3)} {self._pdf(p4)} c\n"
        self.last_point = p4
        return p4

    def draw_curve(self, p1: Point, p2: Point, p3: Point) -> Point:
        """Quarter-ellipse-like curve from ``p1`` to ``p3`` bending towards ``p2``."""
        p1, p2, p3 = _pt(p1), _pt(p2), _pt(p3)
        k1 = (p1[0] + (p2[0] - p1[0]) * _KAPPA, p1[1] + (p2[1] - p1[1]) * _KAPPA)
        k2 = (p3[0] + (p2[0] - p3[0]) * _KAPPA, p3[1] + (p2[1] - p3[1]) * _KAPPA)
        return self.draw_bezier(p1, k1, k2, p3)

    def draw_oval(self, rect: Sequence[float]) -> Point:
        """Ellipse inscribed in ``rect`` (x0, y0, x1, y1), starting at its left middle."""
        x0, y0, x1, y1 = (float(v) for v in rect)
        ul, ur, ll, lr = (x0, y0), (x1, y0), (x0, y1), (x1, y1)
        mt = (ul[0] + (ur[0] - ul[0]) * 0.5, ul[1] + (ur[1] - ul[1]) * 0.5)
        mr = (ur[0] + (lr[0] - ur[0]) * 0.5, ur[1] + (lr[1] - ur[1]) * 0.5)
        mb = (ll[0] + (lr[0] - ll[0]) * 0.5, ll[1] + (lr[1] - ll[1]) * 0.5)
        ml = (ul[0] + (ll[0] - ul[0]) * 0.5, ul[1] + (ll[1] - ul[1]) * 0.5)
        if self.last_point != ml:
            self.draw_cont += self._pdf(ml) + " m\n"
            self.last_point = ml
        self.draw_curve(ml, ll, mb)
        self.draw_curve(mb, lr, mr)
        self.draw_curve(mr, ur, mt)
        self.draw_curve(mt, ul, ml)
        self.last_point = ml
        return ml

    def draw_circle(self, center: Point, radius: float) -> Point:
        """Full circle starting left of ``center`` (four bezier arcs)."""
        if not radius > 1e-5:
            raise ValueError("radius must be positive")
        c = _pt(center)
        return self.draw_sector(c, (c[0] - radius, c[1]), 360.0)

    def draw_sector(self, center: Point, point: Point, beta: float) -> Point:
        """Circular arc around ``center`` from ``point`` over ``beta`` degrees
        (positive = counter-clockwise on screen): 90-degree beziers plus a remainder."""
        cx, cy = _pt(center)
        p = _pt(point)
        betar = math.radians(-beta)
        w360 = math.radians(math.copysign(360, betar)) * (-1)
        w90 = math.radians(math.copysign(90, betar))
        w45 = w90 / 2
        while abs(betar) > 2 * math.pi:
            betar += w360
        if self.last_point != p:
            self.draw_cont += self._pdf(p) + " m\n"
            self.last_point = p
        rad = _norm(p[0] - cx, p[1] - cy)
        if not rad > 1e-5:
            raise ValueError("radius must be positive")
        alfa = _horizontal_angle(cx, cy, p)
        q = p
        while abs(betar) > abs(w90):  # 90 degree arcs
            q = (cx + math.cos(alfa + w90) * rad, cy + math.sin(alfa + w90) * rad)
            r = (cx + math.cos(alfa + w45) * rad / math.cos(w45), cy + math.sin(alfa + w45) * rad / math.cos(w45))
            kappah = (1 - math.cos(w45)) * 4 / 3 / _norm(r[0] - q[0], r[1] - q[1])
            kappa = kappah * _norm(p[0] - q[0], p[1] - q[1])
            self._arc(p, q, r, kappa)
            betar -= w90
            alfa += w90
            p = q
        if abs(betar) > 1e-3:  # the remaining arc
            beta2 = betar / 2
            q = (cx + math.cos(alfa + betar) * rad, cy + math.sin(alfa + betar) * rad)
            r = (cx + math.cos(alfa + beta2) * rad / math.cos(beta2),
                 cy + math.sin(alfa + beta2) * rad / math.cos(beta2))
            kappah = (1 - math.cos(beta2)) * 4 / 3 / _norm(r[0] - q[0], r[1] - q[1])
            kappa = kappah * _norm(p[0] - q[0], p[1] - q[1]) / (1 - math.cos(betar))
            self._arc(p, q, r, kappa)
        self.last_point = q
        return q

    def _arc(self, p: Point, q: Point, r: Point, kappa: float) -> None:
        """Bezier from ``p`` to ``q`` with handles towards the tangent crossing ``r``."""
        cp1 = (p[0] + (r[0] - p[0]) * kappa, p[1] + (r[1] - p[1]) * kappa)
        cp2 = (q[0] + (r[0] - q[0]) * kappa, q[1] + (r[1] - q[1]) * kappa)
        self.draw_cont += f"{self._pdf(cp1)} {self._pdf(cp2)} {self._pdf(q)} c\n"

    def draw_rect(self, rect: Sequence[float], *, radius: Optional[float] = None) -> Point:
        """Rectangle (x0, y0, x1, y1); ``radius`` rounds the corners (fraction of the
        shorter side, 0 < radius <= 0.5)."""
        x0, y0, x1, y1 = (float(v) for v in rect)
        if radius is None:
            w, h = x1 - x0, y1 - y0
            self.draw_cont += f"{self._pdf((x0, y1))} {fmt(_r5(w))} {fmt(_r5(h))} re\n"
            self.last_point = (x0, y0)
            return self.last_point
        if not 0 < radius <= 0.5:
            raise ValueError(f"bad radius value {radius}")
        d = min(abs(x1 - x0), abs(y1 - y0)) * radius
        tl, tr, bl, br = (x0, y0), (x1, y0), (x0, y1), (x1, y1)
        lp = self.draw_line((tl[0], tl[1] + d), (bl[0], bl[1] - d))
        lp = self.draw_curve(lp, bl, (bl[0] + d, bl[1]))
        lp = self.draw_line(lp, (br[0] - d, br[1]))
        lp = self.draw_curve(lp, br, (br[0], br[1] - d))
        lp = self.draw_line(lp, (tr[0], tr[1] + d))
        lp = self.draw_curve(lp, tr, (tr[0] - d, tr[1]))
        lp = self.draw_line(lp, (tl[0] + d, tl[1]))
        self.last_point = self.draw_curve(lp, tl, (tl[0], tl[1] + d))
        return self.last_point

    # ------------------------------------------------------------------ painting
    def finish(
        self,
        width: float = 1.0,
        color: Color = (0.0,),
        fill: Color = None,
        line_cap: int = 0,
        line_join: int = 0,
        dashes: Optional[str] = None,
        close_path: bool = True,
        even_odd: bool = False,
        stroke_opacity: float = 1.0,
        fill_opacity: float = 1.0,
        oc: Optional[str] = None,
    ) -> None:
        """Paint the path drawn since the last ``finish`` (no-op if there is none).

        ``width`` 0 or ``color`` None: fill only. ``dashes`` is a PDF dash string
        (``"[6 3] 0"``). ``oc`` is the page's optional-content resource name.
        """
        if not self.draw_cont:
            return
        if width == 0:
            color = None
        elif color is None:
            width = 0
        cont = self.draw_cont
        if oc:
            self.layers.add(oc)
            cont = f"/OC /{oc} BDC\n" + cont
            emc = "EMC\n"
        else:
            emc = ""
        alpha = self._alpha(stroke_opacity, fill_opacity)
        if alpha:
            cont = f"/{alpha} gs\n" + cont
        if width not in (0, 1):
            cont += fmt(width) + " w\n"
        if line_cap:
            cont = f"{line_cap} J\n" + cont
        if line_join:
            cont = f"{line_join} j\n" + cont
        if dashes not in (None, "", "[] 0"):
            cont = f"{dashes} d\n" + cont
        if close_path:
            cont += "h\n"
        cont += color_ops(color, "c")
        if fill is not None:
            cont += color_ops(fill, "f")
            if color is not None:
                cont += "B*\n" if even_odd else "B\n"
            else:
                cont += "f*\n" if even_odd else "f\n"
        else:
            cont += "S\n"
        cont += emc
        self.total += "\nq\n" + cont + "Q\n"
        self.draw_cont = ""
        self.last_point = None

    def _alpha(self, stroke: float, fill: float) -> Optional[str]:
        if stroke >= 1 and fill >= 1:
            return None
        key = (round(max(0.0, min(1.0, stroke)), 4), round(max(0.0, min(1.0, fill)), 4))
        name = f"Alp{int(key[0] * 10000):05d}_{int(key[1] * 10000):05d}"
        self.alphas[name] = key
        return name

    # ------------------------------------------------------------------ text
    def insert_text(
        self,
        point: Point,
        text: str,
        *,
        fontsize: float = 11.0,
        fontname: str = "helv",
        basefont: Optional[str] = None,
        color: Color = None,
        rotate: int = 0,
        morph: Optional[tuple[Point, Sequence[float]]] = None,
        stroke_opacity: float = 1.0,
        fill_opacity: float = 1.0,
        oc: Optional[str] = None,
    ) -> None:
        """One line of text, baseline start at ``point`` (page space).

        ``fontname`` is the font's resource name, ``basefont`` the standard font behind it
        (default: :data:`BASE14_FONTS` lookup). ``rotate`` (multiple of 90) turns the text
        counter-clockwise on the page; ``morph`` ``(fixpoint, matrix)`` additionally
        transforms it around ``fixpoint``.
        """
        if not text:
            return
        if rotate % 90:
            raise ValueError("bad rotate value")
        self.fonts[fontname] = basefont or BASE14_FONTS.get(fontname, fontname)
        rot = rotate % 360
        px, py = float(point[0]), float(point[1])
        height = self.height
        if morph is not None:
            (mx, my), mat = morph
            tx, ty = _f32(mx + self.x), _f32(height - my - self.y)
            m1 = (1.0, 0.0, 0.0, 1.0, tx, ty)
            inv = (1.0, -0.0, -0.0, 1.0, -tx, -ty)
            cm = fmt_seq(_r5(v) for v in _concat_f32(_concat_f32(inv, tuple(_f32(v) for v in mat)), m1)) + " cm\n"
        else:
            cm = ""
        top = height - py - self.y
        left = px + self.x
        if rot == 90:
            left, top = height - py - self.y, -px - self.x
            cm += "0 1 -1 0 0 0 cm\n"
        elif rot == 270:
            left, top = -height + py + self.y, px + self.x
            cm += "0 -1 1 0 0 0 cm\n"
        elif rot == 180:
            left, top = -px - self.x, -height + py + self.y
            cm += "-1 0 0 -1 0 0 cm\n"
        bdc, emc = (f"/OC /{oc} BDC\n", "EMC\n") if oc else ("", "")
        if oc:
            self.layers.add(oc)
        alpha = self._alpha(stroke_opacity, fill_opacity)
        gs = f"/{alpha} gs\n" if alpha else ""
        hexed = encode_text(text).hex()
        self.text_cont += (f"\nq\n{bdc}{gs}BT\n{cm}1 0 0 1 {fmt(left)} {fmt(top)} Tm\n/{fontname} {fmt(fontsize)} Tf "
                           f"{color_ops(color, 'c')}{color_ops(color, 'f')}[<{hexed}>]TJ\nET\n{emc}Q\n")

    # ------------------------------------------------------------------ output
    def content(self) -> bytes:
        return (self.total + self.text_cont).encode("latin-1")

    def commit(self, pdf: pikepdf.Pdf, page: Union[pikepdf.Page, pikepdf.Dictionary],
               layers: Optional[dict[str, Any]] = None) -> None:
        """Append the shape to ``page`` (on top of its content) and register its resources.

        ``layers`` maps the optional-content names used with ``oc=`` to their OCG
        dictionaries.
        """
        data = self.content()
        if not data:
            return
        obj = page.obj if isinstance(page, pikepdf.Page) else page
        res = obj.get("/Resources")
        res = pikepdf.Dictionary() if not isinstance(res, pikepdf.Dictionary) else pikepdf.Dictionary(res)
        if self.fonts:
            fonts = pikepdf.Dictionary(res.get("/Font", pikepdf.Dictionary()))
            for name, base in self.fonts.items():
                fonts[pikepdf.Name("/" + name)] = base14_font(pdf, base)
            res.Font = fonts
        if self.alphas:
            gstates = pikepdf.Dictionary(res.get("/ExtGState", pikepdf.Dictionary()))
            for name, (ca_stroke, ca_fill) in self.alphas.items():
                gstates[pikepdf.Name("/" + name)] = pikepdf.Dictionary(Type=pikepdf.Name.ExtGState, CA=ca_stroke,
                                                                      ca=ca_fill)
            res.ExtGState = gstates
        if self.layers:
            props = pikepdf.Dictionary(res.get("/Properties", pikepdf.Dictionary()))
            for name in self.layers:
                if layers is None or name not in layers:
                    raise KeyError(f"optional content {name!r} is not defined")
                props[pikepdf.Name("/" + name)] = layers[name]
            res.Properties = props
        obj.Resources = res
        wrap_contents(pdf, obj)
        append_contents(pdf, obj, data)
        self.total = self.text_cont = self.draw_cont = ""
        self.fonts, self.layers, self.alphas = {}, set(), {}


def _pt(p: Any) -> Point:
    return (float(p[0]), float(p[1]))


def _f32(v: float) -> float:
    return float(np.float32(v))


def _r5(v: float) -> float:
    """5 decimals; 0 below 1e-4."""
    return round(v, 5) if abs(v) >= 1e-4 else 0.0


def _fma32(a: float, b: float, c: float) -> float:
    return _f32(a * b + c)  # float32 inputs: the float64 product is exact


def _concat_f32(one: Sequence[float], two: Sequence[float]) -> tuple[float, ...]:
    """Matrix product in float32 the way MuPDF's compiled ``fz_concat`` evaluates it."""
    a, b, c, d, e, f = one
    A, B, C, D, E, F = two
    return (_fma32(a, A, _f32(b * C)), _fma32(a, B, _f32(b * D)), _fma32(c, A, _f32(d * C)),
            _fma32(c, B, _f32(d * D)), _f32(_fma32(e, A, _f32(f * C)) + E), _f32(_fma32(e, B, _f32(f * D)) + F))


def _norm(x: float, y: float) -> float:
    return math.sqrt(x * x + y * y)


def _horizontal_angle(cx: float, cy: float, p: Point) -> float:
    """Angle of the direction centre -> ``p`` against the x axis (page space, y down)."""
    x, y = p[0] - cx, p[1] - cy
    n = x * x + y * y
    if n < 1e-5:
        ux = uy = 0.0
    else:
        n = math.sqrt(n)
        ux, uy = x / n, y / n
    alfa = math.asin(abs(uy))
    if ux < 0:
        alfa = -(math.pi - alfa) if uy <= 0 else math.pi - alfa
    elif uy < 0:
        alfa = -alfa
    return alfa


_font_cache: dict[tuple[int, str], pikepdf.Object] = {}


def base14_font(pdf: pikepdf.Pdf, base_font: str) -> pikepdf.Object:
    """An indirect WinAnsi-encoded font dictionary for a standard font (one per document)."""
    key = (id(pdf), base_font)
    obj = _font_cache.get(key)
    if obj is not None and obj.is_owned_by(pdf):
        return obj
    obj = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1,
                                               BaseFont=pikepdf.Name("/" + base_font),
                                               Encoding=pikepdf.Name.WinAnsiEncoding))
    _font_cache[key] = obj
    return obj


def _contents_list(obj: pikepdf.Dictionary) -> list:
    contents = obj.get("/Contents")
    if contents is None:
        return []
    if isinstance(contents, pikepdf.Array):
        return list(contents)
    return [contents]


_WRAP_OPEN, _WRAP_CLOSE = b"q\n", b"\nQ\n"


def wrap_contents(pdf: pikepdf.Pdf, obj: pikepdf.Dictionary) -> None:
    """Enclose the page's existing content in ``q``/``Q`` (balanced graphics state), unless
    an earlier :meth:`Shape.commit` did (everything appended since is balanced)."""
    parts = _contents_list(obj)
    if not parts:
        return
    if len(parts) >= 2 and isinstance(parts[0], pikepdf.Stream) and parts[0].read_raw_bytes() == _WRAP_OPEN and any(
            isinstance(p, pikepdf.Stream) and p.read_raw_bytes() == _WRAP_CLOSE for p in parts[1:]):
        return
    obj.Contents = pikepdf.Array([pdf.make_stream(_WRAP_OPEN), *parts, pdf.make_stream(_WRAP_CLOSE)])


def append_contents(pdf: pikepdf.Pdf, obj: pikepdf.Dictionary, data: bytes) -> None:
    stream = pdf.make_stream(data)
    parts = _contents_list(obj)
    obj.Contents = pikepdf.Array([*parts, stream]) if parts else stream


# ====================================================================== documents


def new_page(pdf: pikepdf.Pdf, width: float, height: float, rotation: int = 0,
             index: Optional[int] = None) -> pikepdf.Page:
    """Add an empty ``width`` x ``height`` pt page (unrotated size) with ``/Rotate``, at the
    end or before page ``index``."""
    if index is None:
        page = pdf.add_blank_page(page_size=(width, height))
    else:
        obj = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name.Page, MediaBox=pikepdf.Array([0, 0, width, height]),
                                                   Resources=pikepdf.Dictionary()))
        pdf.pages.insert(index, pikepdf.Page(obj))
        page = pdf.pages[index]
    if rotation % 360:
        page.obj.Rotate = int(rotation % 360)
    return page


def add_ocg(pdf: pikepdf.Pdf, name: str, on: bool = True) -> pikepdf.Object:
    """Create an optional-content group (CAD layer) named ``name``, visible if ``on``."""
    ocg = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name.OCG, Name=pikepdf.String(name),
                                               Intent=pikepdf.Array([pikepdf.Name.View])))
    ocp = pdf.Root.get("/OCProperties")
    if not isinstance(ocp, pikepdf.Dictionary):
        ocp = pdf.Root.OCProperties = pikepdf.Dictionary(
            OCGs=pikepdf.Array(), D=pikepdf.Dictionary(ON=pikepdf.Array(), OFF=pikepdf.Array(), Order=pikepdf.Array()))
    ocp.OCGs.append(ocg)
    ocp.D.Order.append(ocg)
    (ocp.D.ON if on else ocp.D.OFF).append(ocg)
    return ocg
