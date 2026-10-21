"""PDF engine: the only module that talks to the PDF libraries.

PDFium (``pypdfium2``, Apache-2.0/BSD-3) parses and renders page content; ``pikepdf``
(MPL-2.0, on qpdf) reads document structure PDFium does not expose (optional-content
configuration, annotation dictionaries, font descriptors). Both are permissively
licensed, so the product can ship closed-source.

What this module provides (all coordinates in *unrotated page space*: origin at the
top-left of the visible page box, y down, 1 unit = 1 pt; ``Page.rotation_matrix``
maps it to display space):

* :class:`PdfFile` / :class:`Page` -- open a document, page boxes, rotation, rendering.
* :func:`line_art` -- every visible path of a page as straight segments + cubic
  beziers with paint attributes, layer and clip box, ready for ``pdf_extract``.
* :func:`text_lines` -- characters grouped into lines and style runs ("spans") with
  per-character boxes.
* :func:`image_boxes` -- placements of images (and shadings) for raster detection.

The extraction rules deliberately reproduce what the pipeline was tuned on (MuPDF's
line-art and structured-text devices, which the app used before): a path's straight
pieces become ``l`` items, an axis-aligned closed 3-line subpath becomes a
rectangle, four explicit lines closing on themselves become a quad (stroked paths
only), degenerate beziers become lines, a fill immediately followed by an identical
stroke is one ``fs`` path, widths and dash lengths scale with ``sqrt(|det CTM|)``,
character boxes span the font's ascender..descender from the glyph origin over its
advance, and lines / spans / synthetic spaces follow the same distance thresholds.

Threading: PDFium is not thread-safe. Every call into this module (and anything that
holds a :class:`PdfFile`) must run under :data:`PDF_LOCK` (re-entrant).
"""
from __future__ import annotations

import ctypes
import io
import logging
import math
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Optional, Sequence, Union

import numpy as np
import pikepdf
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

log = logging.getLogger(__name__)

#: Re-entrant lock serializing all PDF engine use (PDFium is not thread-safe).
PDF_LOCK = threading.RLock()

Matrix = tuple[float, float, float, float, float, float]
Rect = tuple[float, float, float, float]
Source = Union[str, os.PathLike, bytes, bytearray, memoryview]

IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

#: Nesting limit for form XObjects (PDFium itself stops at a similar depth).
MAX_FORM_DEPTH = 32
#: Page size used when a page does not report a usable box (US letter).
FALLBACK_SIZE = (612.0, 792.0)

# Ascender / descender (fractions of the font size) of the standard 14 fonts as the
# pipeline measured them: the bounding boxes of the URW base-14 substitutes.
BASE14_METRICS: dict[str, tuple[float, float]] = {
    "Helvetica": (1.075, -0.299),
    "Helvetica-Oblique": (1.07, -0.284),
    "Helvetica-Bold": (1.07, -0.307),
    "Helvetica-BoldOblique": (1.073, -0.309),
    "Courier": (0.932, -0.317),
    "Courier-Oblique": (0.92, -0.317),
    "Courier-Bold": (1.007, -0.393),
    "Courier-BoldOblique": (0.997, -0.393),
    "Times-Roman": (1.053, -0.281),
    "Times-Italic": (0.951, -0.27),
    "Times-Bold": (1.044, -0.341),
    "Times-BoldItalic": (0.972, -0.324),
    "Symbol": (1.01, -0.293),
    "ZapfDingbats": (0.819, -0.144),
}
_BASE14_ALIASES: dict[str, str] = {}
for _name, _aliases in {
    "Courier": ("CourierNew", "CourierNewPSMT"),
    "Courier-Bold": ("CourierNew,Bold", "Courier,Bold", "CourierNewPS-BoldMT", "CourierNew-Bold"),
    "Courier-Oblique": ("CourierNew,Italic", "Courier,Italic", "CourierNewPS-ItalicMT", "CourierNew-Italic"),
    "Courier-BoldOblique": ("CourierNew,BoldItalic", "Courier,BoldItalic", "CourierNewPS-BoldItalicMT",
                            "CourierNew-BoldItalic"),
    "Helvetica": ("ArialMT", "Arial"),
    "Helvetica-Bold": ("Arial-BoldMT", "Arial,Bold", "Arial-Bold", "Helvetica,Bold"),
    "Helvetica-Oblique": ("Arial-ItalicMT", "Arial,Italic", "Arial-Italic", "Helvetica,Italic", "Helvetica-Italic"),
    "Helvetica-BoldOblique": ("Arial-BoldItalicMT", "Arial,BoldItalic", "Arial-BoldItalic", "Helvetica,BoldItalic",
                              "Helvetica-BoldItalic"),
    "Times-Roman": ("TimesNewRomanPSMT", "TimesNewRoman", "TimesNewRomanPS"),
    "Times-Bold": ("TimesNewRomanPS-BoldMT", "TimesNewRoman,Bold", "TimesNewRomanPS-Bold", "TimesNewRoman-Bold"),
    "Times-Italic": ("TimesNewRomanPS-ItalicMT", "TimesNewRoman,Italic", "TimesNewRomanPS-Italic",
                     "TimesNewRoman-Italic"),
    "Times-BoldItalic": ("TimesNewRomanPS-BoldItalicMT", "TimesNewRoman,BoldItalic", "TimesNewRomanPS-BoldItalic",
                         "TimesNewRoman-BoldItalic"),
    "Symbol": ("Symbol,Italic", "Symbol,Bold", "Symbol,BoldItalic", "SymbolMT", "SymbolMT,Italic", "SymbolMT,Bold",
               "SymbolMT,BoldItalic"),
    "ZapfDingbats": (),
}.items():
    for _alias in (_name, *_aliases):
        _BASE14_ALIASES[_alias.replace(" ", "")] = _name
DEFAULT_ASCENT, DEFAULT_DESCENT = 0.8, -0.2


class PdfOpenError(ValueError):
    """The file could not be opened as a PDF."""


class PdfPasswordError(PdfOpenError):
    """The PDF needs a password to open."""


# ======================================================================== matrices


def concat(m: Sequence[float], n: Sequence[float]) -> Matrix:
    """``m`` then ``n`` (row-vector convention, as in PDF: ``p' = p * m * n``)."""
    a, b, c, d, e, f = m
    A, B, C, D, E, F = n
    return (a * A + b * C, a * B + b * D, c * A + d * C, c * B + d * D, e * A + f * C + E, e * B + f * D + F)


def invert(m: Sequence[float]) -> Optional[Matrix]:
    a, b, c, d, e, f = m
    det = a * d - b * c
    if det == 0 or not math.isfinite(det):
        return None
    ia, ib, ic, id_ = d / det, -b / det, -c / det, a / det
    return (ia, ib, ic, id_, -(e * ia + f * ic), -(e * ib + f * id_))


def transform_rect(r: Sequence[float], m: Sequence[float]) -> Rect:
    x0, y0, x1, y1 = r
    a, b, c, d, e, f = m
    xs = (a * x0 + c * y0 + e, a * x1 + c * y0 + e, a * x0 + c * y1 + e, a * x1 + c * y1 + e)
    ys = (b * x0 + d * y0 + f, b * x1 + d * y0 + f, b * x0 + d * y1 + f, b * x1 + d * y1 + f)
    return (min(xs), min(ys), max(xs), max(ys))


def _intersect(a: Optional[Rect], b: Optional[Rect]) -> Optional[Rect]:
    if a is None:
        return b
    if b is None:
        return a
    return (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))


def _rotation_matrix(rotation: int, width: float, height: float) -> Matrix:
    """Unrotated page space (``width`` x ``height``) -> display space for ``/Rotate``."""
    if rotation == 90:
        return (0.0, 1.0, -1.0, 0.0, height, 0.0)
    if rotation == 180:
        return (-1.0, 0.0, 0.0, -1.0, width, height)
    if rotation == 270:
        return (0.0, -1.0, 1.0, 0.0, 0.0, width)
    return IDENTITY


# ======================================================================== documents


class PdfFile:
    """An open PDF: PDFium for content, a lazily opened pikepdf view for structure.

    ``source`` is a path or the file's bytes. Raises :class:`PdfPasswordError` for
    password-protected files (an owner password alone does not count) and
    :class:`PdfOpenError` for anything PDFium cannot open. Use under :data:`PDF_LOCK`.
    """

    def __init__(self, source: Source, password: Optional[str] = None) -> None:
        if isinstance(source, (bytes, bytearray, memoryview)):
            self._source: Union[Path, bytes] = bytes(source)
        else:
            self._source = Path(os.fspath(source))
        self._password = password
        try:
            self.doc = pdfium.PdfDocument(
                self._source if isinstance(self._source, bytes) else str(self._source), password=password
            )
        except pdfium.PdfiumError as exc:
            if getattr(exc, "err_code", None) == pdfium_c.FPDF_ERR_PASSWORD:
                raise PdfPasswordError("the PDF is password protected") from exc
            raise PdfOpenError(f"PDFium could not open the file: {exc}") from exc
        self._pike: Any = None  # pikepdf.Pdf, False once opening failed
        self._hidden_layers: Optional[frozenset[str]] = None
        self._font_metrics: dict[str, tuple[float, float]] = {}
        self._type3_metrics: list[Optional[tuple[float, float]]] = []
        self._type3_names: list[str] = []
        self._type3_widths: list[dict[str, float]] = []
        self._fonts_scanned: set[tuple[int, int]] = set()

    # -------------------------------------------------------------- basics
    def __len__(self) -> int:
        return len(self.doc)

    @property
    def page_count(self) -> int:
        return len(self.doc)

    def __getitem__(self, index: int) -> "Page":
        return self.load_page(index)

    def __iter__(self) -> Iterator["Page"]:
        for i in range(len(self)):
            yield self.load_page(i)

    def load_page(self, index: int) -> "Page":
        if not -len(self) <= index < len(self):
            raise IndexError(f"page index {index} out of range (document has {len(self)} pages)")
        return Page(self, index % len(self))

    def close(self) -> None:
        if self._pike:
            try:
                self._pike.close()
            except Exception:  # noqa: BLE001
                pass
        self._pike = False
        self.doc.close()

    def __enter__(self) -> "PdfFile":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # -------------------------------------------------------------- structure (pikepdf)
    @property
    def pike(self) -> Optional[pikepdf.Pdf]:
        """The same document opened with pikepdf, or None if it cannot be (logged once)."""
        if self._pike is None:
            try:
                src: Any = io.BytesIO(self._source) if isinstance(self._source, bytes) else self._source
                self._pike = pikepdf.open(src, password=self._password or "")
            except Exception as exc:  # noqa: BLE001 - structure reads are best effort
                log.warning("could not read the PDF structure (layers, comments, fonts): %s", exc)
                self._pike = False
        return self._pike or None

    def hidden_layers(self) -> frozenset[str]:
        """Names of optional-content groups hidden in the default view configuration.

        A name counts as hidden only if every group carrying it is hidden.
        """
        if self._hidden_layers is None:
            self._hidden_layers = _hidden_layer_names(self.pike)
        return self._hidden_layers

    def font_metrics(self, page_index: int, name: str) -> Optional[tuple[float, float]]:
        """(ascender, descender) the pipeline uses for font ``name`` on that page.

        ``name`` "" stands for a Type3 font (PDFium does not name them): answered only
        when the document has exactly one, with a usable /FontBBox.
        """
        key = _strip_subset(name)
        if key not in self._font_metrics:
            self._scan_fonts(page_index)
        if not key:
            return self._type3_metrics[0] if len(self._type3_metrics) == 1 else None
        return self._font_metrics.get(key)

    def type3_widths(self) -> dict[str, float]:
        """Character -> advance (text space per unit font size) of the document's Type3
        font if there is exactly one (PDFium reports no widths for them)."""
        return self._type3_widths[0] if len(self._type3_widths) == 1 else {}

    def type3_name(self) -> str:
        """Name of the document's Type3 font if there is exactly one (else "")."""
        return self._type3_names[0] if len(self._type3_names) == 1 else ""

    def _scan_fonts(self, page_index: int) -> None:
        pike = self.pike
        if pike is None:
            return
        try:
            page = pike.pages[page_index]
            stack = [page.obj.get("/Resources")]
            for annot in page.obj.get("/Annots", None) or ():
                ap = annot.get("/AP") if isinstance(annot, pikepdf.Dictionary) else None
                n = ap.get("/N") if isinstance(ap, pikepdf.Dictionary) else None
                if isinstance(n, pikepdf.Stream):
                    stack.append(n.get("/Resources"))
            seen = 0
            while stack and seen < 10_000:
                res = stack.pop()
                seen += 1
                if not isinstance(res, pikepdf.Dictionary):
                    continue
                if res.is_indirect:
                    og = res.objgen
                    if og in self._fonts_scanned:
                        continue
                    self._fonts_scanned.add(og)
                fonts = res.get("/Font")
                if isinstance(fonts, pikepdf.Dictionary):
                    for _, font in fonts.items():
                        self._add_font(font)
                xobjects = res.get("/XObject")
                if isinstance(xobjects, pikepdf.Dictionary):
                    for _, xo in xobjects.items():
                        if isinstance(xo, pikepdf.Stream) and xo.get("/Subtype") == pikepdf.Name.Form:
                            if xo.is_indirect and xo.objgen in self._fonts_scanned:
                                continue
                            if xo.is_indirect:
                                self._fonts_scanned.add(xo.objgen)
                            stack.append(xo.get("/Resources"))
        except Exception:  # noqa: BLE001
            log.debug("font scan of page %d failed", page_index, exc_info=True)

    def _add_font(self, font: Any) -> None:
        if not isinstance(font, pikepdf.Dictionary):
            return
        try:
            subtype = font.get("/Subtype")
            if subtype == pikepdf.Name.Type3:
                self._type3_metrics.append(_type3_metrics(font))
                name = font.get("/Name")
                if isinstance(name, pikepdf.Name):
                    self._type3_names.append(str(name)[1:])
                else:
                    self._type3_names.append(f"Type3 ({font.objgen[0]} 0 R)" if font.is_indirect else "Type3")
                self._type3_widths.append(_type3_widths(font))
                return
            base = font.get("/BaseFont")
            name = _strip_subset(str(base)[1:]) if base is not None else ""
            if not name or name in self._font_metrics:
                return
            desc_holder = font
            if subtype == pikepdf.Name.Type0:
                kids = font.get("/DescendantFonts")
                if isinstance(kids, pikepdf.Array) and len(kids):
                    desc_holder = kids[0]
            self._font_metrics[name] = _font_dict_metrics(desc_holder, name)
        except Exception:  # noqa: BLE001
            log.debug("unreadable font dictionary", exc_info=True)


def _strip_subset(name: str) -> str:
    """``ABCDEF+ArialMT`` -> ``ArialMT``."""
    if len(name) > 7 and name[6] == "+" and all("A" <= ch <= "Z" for ch in name[:6]):
        return name[7:]
    return name


def _num(obj: Any) -> Optional[float]:
    try:
        v = float(obj)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _font_dict_metrics(font: Any, name: str) -> tuple[float, float]:
    """Ascender/descender of a simple or CID font dictionary (see module docstring)."""
    desc = font.get("/FontDescriptor") if isinstance(font, pikepdf.Dictionary) else None
    if not isinstance(desc, pikepdf.Dictionary):
        clean = _BASE14_ALIASES.get(name.replace(" ", ""), "Times-Roman")
        return BASE14_METRICS[clean]
    ascent, descent = 800.0, -200.0
    embedded_tt = desc.get("/FontFile2")
    if isinstance(embedded_tt, pikepdf.Stream):
        face = _truetype_ascent_descent(embedded_tt)
        if face is not None:
            ascent, descent = face
    elif not any(isinstance(desc.get(k), pikepdf.Stream) for k in ("/FontFile", "/FontFile3")):
        clean = _BASE14_ALIASES.get(name.replace(" ", ""))
        if clean is not None:
            asc, dsc = BASE14_METRICS[clean]
            ascent, descent = asc * 1000.0, dsc * 1000.0
    a = _num(desc.get("/Ascent"))
    d = _num(desc.get("/Descent"))
    if a is not None:
        ascent = a
    if d is not None:
        descent = d
    if descent > 0:
        descent = -descent
    if ascent <= 0 or ascent > 8000 or descent < -3000:
        return DEFAULT_ASCENT, DEFAULT_DESCENT
    return ascent / 1000.0, descent / 1000.0


def _truetype_ascent_descent(stream: Any) -> Optional[tuple[float, float]]:
    """hhea ascender/descender (per 1000 em) of an embedded TrueType program."""
    try:
        from fontTools.ttLib import TTFont

        tt = TTFont(io.BytesIO(stream.read_bytes()), lazy=True)
        upem = float(tt["head"].unitsPerEm) or 1000.0
        hhea = tt["hhea"]
        asc, dsc = float(hhea.ascent), float(hhea.descent)
        if asc == 0 and dsc == 0 and "OS/2" in tt:
            os2 = tt["OS/2"]
            asc, dsc = float(os2.sTypoAscender), float(os2.sTypoDescender)
            if asc == 0 and dsc == 0:
                asc, dsc = float(os2.usWinAscent), -float(os2.usWinDescent)
        return asc * 1000.0 / upem, dsc * 1000.0 / upem
    except Exception:  # noqa: BLE001
        return None


def _type3_metrics(font: Any) -> Optional[tuple[float, float]]:
    """Ascender/descender of a Type3 font from /FontBBox (x /FontMatrix); None if the box
    is empty (then the glyph boxes decide, which PDFium's own ascent reflects)."""
    try:
        fm = [float(v) for v in font.get("/FontMatrix")]
        bb = [float(v) for v in font.get("/FontBBox")]
        r = transform_rect(bb, fm)
    except Exception:  # noqa: BLE001
        return None
    if not r[3] > r[1]:
        return None
    return r[3], r[1]


def _type3_widths(font: Any) -> dict[str, float]:
    """Character -> advance of a Type3 font, via /Encoding /Differences glyph names."""
    try:
        from fontTools import agl

        fm = [float(v) for v in font.get("/FontMatrix")]
        first = int(font.get("/FirstChar", 0))
        widths = [float(v) for v in font.get("/Widths", ())]
        enc = font.get("/Encoding")
        diffs = enc.get("/Differences") if isinstance(enc, pikepdf.Dictionary) else None
        out: dict[str, float] = {}
        code = 0
        for item in diffs or ():
            if isinstance(item, pikepdf.Name):
                ch = agl.toUnicode(str(item)[1:])
                if len(ch) == 1 and 0 <= code - first < len(widths):
                    out.setdefault(ch, widths[code - first] * fm[0])
                code += 1
            else:
                code = int(item)
        return out
    except Exception:  # noqa: BLE001
        return {}


def _hidden_layer_names(pike: Optional[pikepdf.Pdf]) -> frozenset[str]:
    if pike is None:
        return frozenset()
    try:
        ocp = pike.Root.get("/OCProperties")
        if not isinstance(ocp, pikepdf.Dictionary):
            return frozenset()
        config = ocp.get("/D")
        if not isinstance(config, pikepdf.Dictionary):
            config = pikepdf.Dictionary()
        base_on = config.get("/BaseState", pikepdf.Name.ON) != pikepdf.Name.OFF
        on = {o.objgen for o in config.get("/ON", ()) if isinstance(o, pikepdf.Object) and o.is_indirect}
        off = {o.objgen for o in config.get("/OFF", ()) if isinstance(o, pikepdf.Object) and o.is_indirect}
        hidden: set[str] = set()
        shown: set[str] = set()
        for ocg in ocp.get("/OCGs", ()):
            if not isinstance(ocg, pikepdf.Dictionary):
                continue
            name = ocg.get("/Name")
            label = str(name) if isinstance(name, pikepdf.String) else (str(name)[1:] if name is not None else "")
            og = ocg.objgen if ocg.is_indirect else None
            visible = (og in on) if not base_on else (og not in off)
            (shown if visible else hidden).add(label)
        return frozenset(hidden - shown)
    except Exception:  # noqa: BLE001
        log.debug("optional content configuration unreadable", exc_info=True)
        return frozenset()


class Page:
    """One page: boxes, rotation and the transforms between the coordinate spaces.

    * PDF space -- the page's user space (y up).
    * unrotated space -- ``page_matrix`` (PDF -> top-left origin of the visible box,
      y down); what :func:`line_art` / :func:`text_lines` return.
    * display space -- ``rotation_matrix`` applied (the page as shown, after
      ``/Rotate``); the space of :meth:`render`.
    """

    def __init__(self, file: PdfFile, index: int) -> None:
        self.file = file
        self.index = index
        self.raw = file.doc[index]
        handle = self.raw.raw
        box = pdfium_c.FS_RECTF()
        if pdfium_c.FPDF_GetPageBoundingBox(handle, ctypes.byref(box)):
            x0, x1 = sorted((float(box.left), float(box.right)))
            y0, y1 = sorted((float(box.bottom), float(box.top)))
        else:
            x0, y0, x1, y1 = 0.0, 0.0, *FALLBACK_SIZE
        if not all(math.isfinite(v) for v in (x0, y0, x1, y1)) or x1 - x0 <= 0 or y1 - y0 <= 0:
            x0, y0, x1, y1 = 0.0, 0.0, *FALLBACK_SIZE
        #: visible page box (CropBox clipped to MediaBox) in PDF space
        self.box: Rect = (x0, y0, x1, y1)
        media = self._media_box()
        #: a CropBox smaller than the MediaBox clips all content (unrotated space), as in MuPDF
        self.crop_clip: Optional[Rect] = None
        if media is not None and (x0 > media[0] or y0 > media[1] or x1 < media[2] or y1 < media[3]):
            self.crop_clip = (0.0, 0.0, x1 - x0, y1 - y0)
        self.rotation = int(pdfium_c.FPDFPage_GetRotation(handle)) % 4 * 90
        self.unrotated_width = x1 - x0
        self.unrotated_height = y1 - y0
        self.page_matrix: Matrix = (1.0, 0.0, 0.0, -1.0, -x0, y1)
        self.rotation_matrix = _rotation_matrix(self.rotation, self.unrotated_width, self.unrotated_height)
        if self.rotation in (90, 270):
            self.width, self.height = self.unrotated_height, self.unrotated_width
        else:
            self.width, self.height = self.unrotated_width, self.unrotated_height

    def _media_box(self) -> Optional[Rect]:
        l, b, r, t = (ctypes.c_float() for _ in range(4))
        if pdfium_c.FPDFPage_GetMediaBox(self.raw.raw, ctypes.byref(l), ctypes.byref(b), ctypes.byref(r),
                                         ctypes.byref(t)):
            vals = (float(l.value), float(b.value), float(r.value), float(t.value))
        else:  # inherited from the page tree: PDFium only reads the page itself
            pike = self.file.pike
            try:
                vals = tuple(float(v) for v in pike.pages[self.index].mediabox) if pike is not None else None
            except Exception:  # noqa: BLE001
                vals = None
        if vals is None or not all(math.isfinite(v) for v in vals):
            return None
        return (min(vals[0], vals[2]), min(vals[1], vals[3]), max(vals[0], vals[2]), max(vals[1], vals[3]))

    @property
    def display_matrix(self) -> Matrix:
        """PDF space -> display space."""
        return concat(self.page_matrix, self.rotation_matrix)

    def close(self) -> None:
        self.raw.close()

    def render(self, dpi: float, *, gray: bool = False, clip: Optional[Rect] = None,
               annots: bool = True) -> np.ndarray:
        """Render the page (display space) at ``dpi``.

        Returns ``(h, w, 3)`` uint8 RGB, or ``(h, w)`` gray. The image covers the page
        at exactly ``dpi / 72`` px per pt (the last row / column may be partly outside
        the page), or only ``clip`` (display-space pt rect) when given.
        """
        scale = float(dpi) / 72.0
        if clip is None:
            clip = (0.0, 0.0, self.width, self.height)
        cx0, cy0, cx1, cy1 = (float(v) * scale for v in clip)
        ix0, iy0 = math.floor(cx0 + 0.001), math.floor(cy0 + 0.001)
        ix1, iy1 = math.ceil(cx1 - 0.001), math.ceil(cy1 - 0.001)
        w, h = max(1, ix1 - ix0), max(1, iy1 - iy0)
        fmt = pdfium_c.FPDFBitmap_Gray if gray else pdfium_c.FPDFBitmap_BGR
        bitmap = pdfium_c.FPDFBitmap_CreateEx(w, h, fmt, None, 0)
        if not bitmap:
            raise MemoryError(f"could not allocate a {w}x{h} bitmap")
        try:
            pdfium_c.FPDFBitmap_FillRect(bitmap, 0, 0, w, h, 0xFFFFFFFF)
            matrix = pdfium_c.FS_MATRIX(scale, 0.0, 0.0, scale, -ix0, -iy0)
            rect = pdfium_c.FS_RECTF(0.0, 0.0, float(w), float(h))
            flags = (pdfium_c.FPDF_ANNOT if annots else 0) | (pdfium_c.FPDF_GRAYSCALE if gray else 0)
            pdfium_c.FPDF_RenderPageBitmapWithMatrix(bitmap, self.raw.raw, ctypes.byref(matrix), ctypes.byref(rect),
                                                     flags)
            stride = pdfium_c.FPDFBitmap_GetStride(bitmap)
            buf = pdfium_c.FPDFBitmap_GetBuffer(bitmap)
            n = 1 if gray else 3
            raw = ctypes.string_at(buf, stride * h)
            arr = np.frombuffer(raw, dtype=np.uint8).reshape(h, stride)[:, : w * n]
            if gray:
                return arr.copy()
            return np.ascontiguousarray(arr.reshape(h, w, 3)[:, :, ::-1])
        finally:
            pdfium_c.FPDFBitmap_Destroy(bitmap)


# ======================================================================== object walk

_PATH, _TEXT, _IMAGE, _SHADING, _FORM = (
    pdfium_c.FPDF_PAGEOBJ_PATH,
    pdfium_c.FPDF_PAGEOBJ_TEXT,
    pdfium_c.FPDF_PAGEOBJ_IMAGE,
    pdfium_c.FPDF_PAGEOBJ_SHADING,
    pdfium_c.FPDF_PAGEOBJ_FORM,
)
_POINT_DTYPE = np.dtype([("x", "<f4"), ("y", "<f4"), ("t", "u1"), ("c", "u1"), ("pad", "u2")])
_fast_points: Optional[bool] = None  # memory layout of path points verified?


def _addr(p: Any) -> int:
    return ctypes.cast(p, ctypes.c_void_p).value or 0


def _points_slow(seg_count: int, get_seg: Any, owner: Any) -> np.ndarray:
    out = np.zeros(seg_count, dtype=_POINT_DTYPE)
    x, y = ctypes.c_float(), ctypes.c_float()
    bx, by = ctypes.byref(x), ctypes.byref(y)
    for k in range(seg_count):
        seg = get_seg(owner, k)
        pdfium_c.FPDFPathSegment_GetPoint(seg, bx, by)
        out[k] = (x.value, y.value, pdfium_c.FPDFPathSegment_GetType(seg), 1 if pdfium_c.FPDFPathSegment_GetClose(seg)
                  else 0, 0)
    return out


def _read_points(seg_count: int, get_seg: Any, owner: Any) -> np.ndarray:
    """All points of a path (``x, y, t, c`` records) in one memory read.

    PDFium hands out pointers into the path's contiguous point array; the layout
    (2 float32 + type byte + close byte, 12-byte stride) is verified against the
    accessor API once per process, and per call by the address of the last point.
    Falls back to one API call per point if anything does not match.
    """
    global _fast_points
    if seg_count <= 0:
        return np.zeros(0, dtype=_POINT_DTYPE)
    if _fast_points is not False:
        first = _addr(get_seg(owner, 0))
        last = _addr(get_seg(owner, seg_count - 1)) if seg_count > 1 else first
        if first and last - first == (seg_count - 1) * _POINT_DTYPE.itemsize:
            arr = np.frombuffer(ctypes.string_at(first, seg_count * _POINT_DTYPE.itemsize), dtype=_POINT_DTYPE)
            if _fast_points is None:
                slow = _points_slow(seg_count, get_seg, owner)
                ok = (np.array_equal(arr["x"], slow["x"]) and np.array_equal(arr["y"], slow["y"])
                      and np.array_equal(arr["t"], slow["t"]) and np.array_equal(arr["c"] != 0, slow["c"] != 0))
                _fast_points = ok
                if not ok:
                    log.warning("PDFium path layout differs from the expected one; using the slow reader")
                    return slow
            return arr
    return _points_slow(seg_count, get_seg, owner)


@dataclass
class _ClipCache:
    by_key: dict[tuple, Optional[Rect]] = field(default_factory=dict)


def _clip_rect(obj: Any, to_unrot: Matrix, cache: _ClipCache) -> tuple[bool, Optional[Rect], Optional[tuple]]:
    """(has_clip, bbox of the intersected clip paths in unrotated space, identity) of an object.

    Clip paths with fewer than two points are ignored (they draw nothing; MuPDF's
    line-art device ignored them too). The identity is the same for objects sharing
    one clip state (PDFium shares the point data). Note that PDFium drops a single
    rectangular clip from an object lying entirely inside it.
    """
    clip = pdfium_c.FPDFPageObj_GetClipPath(obj)
    if not clip:
        return False, None, None
    n = pdfium_c.FPDFClipPath_CountPaths(clip)
    if n <= 0:
        return False, None, None
    parts = []
    for i in range(n):
        m = pdfium_c.FPDFClipPath_CountPathSegments(clip, i)
        if m < 2:
            continue
        seg0 = _addr(pdfium_c.FPDFClipPath_GetPathSegment(clip, i, 0))
        parts.append((i, m, seg0))
    if not parts:
        return False, None, None
    ident = tuple((m, seg0) for _, m, seg0 in parts)
    key = (to_unrot, ident)
    try:
        return True, cache.by_key[key], ident
    except KeyError:
        pass
    rect: Optional[Rect] = None
    for i, m, _ in parts:
        pts = _read_points(m, lambda owner, k, i=i: pdfium_c.FPDFClipPath_GetPathSegment(owner, i, k), clip)
        if not len(pts):
            continue
        x = pts["x"].astype(np.float64)
        y = pts["y"].astype(np.float64)
        a, b, c, d, e, f = to_unrot
        ux, uy = a * x + c * y + e, b * x + d * y + f
        r = (float(ux.min()), float(uy.min()), float(ux.max()), float(uy.max()))
        rect = _intersect(rect, r)
    cache.by_key[key] = rect
    return True, rect, ident


class _MarkReader:
    """Optional-content marks of page objects -> layer names (memoized per mark item)."""

    def __init__(self) -> None:
        self._names: dict[int, Optional[str]] = {}
        self._buf = (ctypes.c_ushort * 512)()
        self._len = ctypes.c_ulong()

    def oc_marks(self, obj: Any) -> tuple[tuple[int, str], ...]:
        n = pdfium_c.FPDFPageObj_CountMarks(obj)
        if n <= 0:
            return ()
        out = []
        for i in range(n):
            mark = pdfium_c.FPDFPageObj_GetMark(obj, i)
            key = _addr(mark)
            try:
                name = self._names[key]
            except KeyError:
                name = self._names[key] = self._layer_name(mark)
            if name is not None:
                out.append((key, name))
        return tuple(out)

    def _string(self, getter: Any, *args: Any) -> Optional[str]:
        if not getter(*args, self._buf, ctypes.sizeof(self._buf), ctypes.byref(self._len)):
            return None
        n = int(self._len.value)
        if n <= 0:
            return ""
        raw = bytes(ctypes.string_at(self._buf, min(n, ctypes.sizeof(self._buf))))
        return raw.decode("utf-16-le", errors="replace").rstrip("\x00")

    def _layer_name(self, mark: Any) -> Optional[str]:
        """The layer name an OC mark opens; None for other marks."""
        tag = self._string(pdfium_c.FPDFPageObjMark_GetName, mark)
        if tag != "OC":
            return None
        key = b"Name"
        kind = pdfium_c.FPDFPageObjMark_GetParamValueType(mark, key)
        if kind in (pdfium_c.FPDF_OBJECT_STRING, pdfium_c.FPDF_OBJECT_NAME):
            value = self._string(pdfium_c.FPDFPageObjMark_GetParamStringValue, mark, key)
            if value is not None:
                return value
        return ""


@dataclass
class _ObjInfo:
    """What the walk knows about one visible page object."""

    kind: int
    matrix: Matrix  # object space -> unrotated page space
    scissor: Optional[Rect]  # bbox of its clip in unrotated space (None: unclipped or empty)
    clipped: bool  # it has a clip at all
    layer: str
    clip_id: Optional[tuple]  # identity of its clip state (None: no clip)


@dataclass
class PathAttrs:
    """Paint attributes of one path (the drawing-dict vocabulary ``pdf_extract`` uses)."""

    type: str  # "s", "f" or "fs"
    width: Optional[float]
    color: Optional[tuple[float, ...]]
    dashes: Optional[tuple[float, ...]]
    layer: str
    fill: Optional[tuple[float, ...]]
    stroke_opacity: Optional[float]
    fill_opacity: Optional[float]
    close_path: bool
    n_curves: int
    seqno: int
    rect_only: bool
    scissor: Optional[Rect]

    @property
    def style_raw(self) -> tuple:
        """The tuple ``pdf_extract`` keys its style cache on."""
        return (self.type, self.width, self.color, self.dashes, self.layer, self.fill, self.stroke_opacity,
                self.fill_opacity)


@dataclass
class LineArt:
    """Straight segments + beziers of a page's visible paths (unrotated space).

    ``lines`` is ``(n, 4)`` (x1 y1 x2 y2), ``curves`` ``(m, 8)`` (P0..P3); every row
    has its path index (into ``paths``) and drawing order (``*_order``: one counter
    over all primitives of the page, so lines and curves interleave correctly).
    """

    lines: np.ndarray
    line_path: np.ndarray
    line_order: np.ndarray
    curves: np.ndarray
    curve_path: np.ndarray
    curve_order: np.ndarray
    paths: list[PathAttrs]
    n_drawings: int = 0  # drawing entries (paths + clip changes), for the complexity guard
    n_bad: int = 0  # path objects dropped because they could not be read


class _Walk:
    """Depth-first walk over a page's objects (forms expanded) in paint order."""

    def __init__(self, page: Page) -> None:
        self.page = page
        self.hidden = page.file.hidden_layers()
        self.marks = _MarkReader()
        self.clips = _ClipCache()
        self.layer = ""  # last layer begun; "" once any layer ended (as MuPDF reported it)
        self._open_marks: tuple[tuple[int, str], ...] = ()

    def layer_for(self, obj: Any) -> Optional[str]:
        """Layer name for ``obj`` (None if it is on a hidden layer)."""
        marks = self.marks.oc_marks(obj)
        if marks != self._open_marks:
            prev = self._open_marks
            k = 0
            while k < len(prev) and k < len(marks) and prev[k][0] == marks[k][0]:
                k += 1
            if k < len(prev):
                self.layer = ""
            for _, name in marks[k:]:
                self.layer = name
            self._open_marks = marks
        if self.hidden and any(name in self.hidden for _, name in marks):
            return None
        return self.layer

    def objects(self) -> Iterator[tuple[Any, int, Matrix, Matrix, int]]:
        """Yield ``(handle, type, object -> unrotated, container -> unrotated, form depth)``
        in paint order (a form is yielded before its content)."""
        page_handle = self.page.raw.raw
        get_matrix = pdfium_c.FPDFPageObj_GetMatrix
        get_type = pdfium_c.FPDFPageObj_GetType
        m = pdfium_c.FS_MATRIX()
        bm = ctypes.byref(m)
        # (getter, owner, count, next index, container -> unrotated, depth)
        stack = [(pdfium_c.FPDFPage_GetObject, page_handle, pdfium_c.FPDFPage_CountObjects(page_handle), 0,
                  self.page.page_matrix, 0)]
        while stack:
            getter, owner, count, i, parent, depth = stack[-1]
            if i >= count:
                stack.pop()
                continue
            stack[-1] = (getter, owner, count, i + 1, parent, depth)
            obj = getter(owner, i)
            if not obj:
                continue
            kind = get_type(obj)
            own = (m.a, m.b, m.c, m.d, m.e, m.f) if get_matrix(obj, bm) else IDENTITY
            total = concat(own, parent)
            if kind == _FORM:
                if depth < MAX_FORM_DEPTH:
                    n = pdfium_c.FPDFFormObj_CountObjects(obj)
                    if n > 0:
                        yield obj, kind, total, parent, depth
                        stack.append((pdfium_c.FPDFFormObj_GetObject, obj, n, 0, total, depth + 1))
                continue
            yield obj, kind, total, parent, depth


def walk_objects(page: Page) -> Iterator[tuple[Any, _ObjInfo]]:
    """Visible page objects in paint order with their placement, clip box and layer.

    Objects on hidden optional-content layers are skipped. Form XObjects themselves
    are not yielded, but their clip applies to their content.
    """
    walk = _Walk(page)
    # (depth, clipped, rect, identity) of the enclosing forms; the page's crop clip encloses all
    form_clips: list[tuple[int, bool, Optional[Rect], Optional[tuple]]] = []
    if page.crop_clip is not None:
        form_clips.append((-1, True, page.crop_clip, ("crop",)))
    for obj, kind, matrix, parent, depth in walk.objects():
        while form_clips and form_clips[-1][0] >= depth:
            form_clips.pop()
        has, rect, ident = _clip_rect(obj, parent, walk.clips)  # a clip lives in its container's space
        if form_clips and form_clips[-1][1]:
            _, _, outer, outer_id = form_clips[-1]
            rect = _intersect(rect, outer) if has else outer
            ident = (outer_id, ident)
            has = True
        if kind == _FORM:
            form_clips.append((depth, has, rect, ident))
            continue
        layer = walk.layer_for(obj)
        if layer is None:
            continue
        yield obj, _ObjInfo(kind, matrix, rect, has, layer, ident)


# ======================================================================== line art


def _rgba(get: Any, obj: Any, c4: Sequence[Any], refs: Sequence[Any]) -> Optional[tuple[tuple[float, ...], float]]:
    if not get(obj, *refs):
        return None
    return (c4[0].value / 255.0, c4[1].value / 255.0, c4[2].value / 255.0), c4[3].value / 255.0


@dataclass
class PageScan:
    """What one walk over a page's objects yields (see :func:`scan_page`)."""

    line_art: LineArt
    text_objects: dict[int, tuple[int, "_ObjInfo"]]  # object address -> (paint index, info)
    images: list[Rect]  # unrotated-space boxes of images / shadings (see :func:`image_boxes`)


def line_art(page: Page, max_drawings: Optional[int] = None) -> LineArt:
    """All visible paths of ``page`` (see :class:`LineArt` and :func:`scan_page`)."""
    return scan_page(page, max_drawings).line_art


def scan_page(page: Page, max_drawings: Optional[int] = None) -> PageScan:
    """Walk the page's objects once: line art, text objects and image placements.

    ``max_drawings``: once the page has more drawing entries than this, its line art is
    given up (no geometry, ``n_drawings > max_drawings``) so absurd pages cost little;
    text objects and images are still collected.
    """
    c4 = [ctypes.c_uint() for _ in range(4)]
    refs = [ctypes.byref(v) for v in c4]
    width = ctypes.c_float()
    fillmode, stroke = ctypes.c_int(), ctypes.c_int()
    b_fill, b_stroke, b_width = ctypes.byref(fillmode), ctypes.byref(stroke), ctypes.byref(width)
    get_stroke_color, get_fill_color = pdfium_c.FPDFPageObj_GetStrokeColor, pdfium_c.FPDFPageObj_GetFillColor
    get_draw_mode, get_stroke_width = pdfium_c.FPDFPath_GetDrawMode, pdfium_c.FPDFPageObj_GetStrokeWidth
    count_segments, get_segment = pdfium_c.FPDFPath_CountSegments, pdfium_c.FPDFPath_GetPathSegment
    get_dash_count = pdfium_c.FPDFPageObj_GetDashCount

    builder: Optional[_PathBuilder] = _PathBuilder()
    texts: dict[int, tuple[int, _ObjInfo]] = {}
    images: list[Rect] = []
    seqno = 0  # one per paint call, like MuPDF's device (fill + stroke = 2)
    n_drawings = 0
    last_clip: Any = None
    for obj, info in walk_objects(page):
        kind = info.kind
        if kind != _PATH:
            seqno += 1  # text / image / shading paint calls
            if kind == _TEXT:
                texts[_addr(obj)] = (len(texts), info)
            else:
                try:
                    box = _image_box(page, obj, info, c4, refs)
                except Exception:  # noqa: BLE001
                    log.debug("unreadable image object", exc_info=True)
                    box = None
                if box is not None:
                    images.append(box)
            continue
        if builder is None:
            continue
        try:
            if not get_draw_mode(obj, b_fill, b_stroke):
                continue
            filled = fillmode.value != pdfium_c.FPDF_FILLMODE_NONE
            stroked = bool(stroke.value)
            if not filled and not stroked:
                continue
            n = count_segments(obj)
            cmds = _commands(_read_points(n, get_segment, obj), info.matrix) if n >= 2 else None
            if not cmds:
                continue  # draws nothing (MuPDF listed nothing for it either)
            n_drawings += 1 + (filled and stroked)
            if info.clip_id is not None and info.clip_id != last_clip:
                n_drawings += 1  # a new clip state: MuPDF listed a clip entry here
                last_clip = info.clip_id
            if max_drawings is not None and n_drawings > max_drawings:
                builder = None  # too complex: keep walking for text and images only
                continue
            a, b, c, d, _, _ = info.matrix
            factor = math.sqrt(abs(a * d - b * c))
            fill = fill_alpha = color = stroke_alpha = None
            w = dashes = None
            if filled:
                got = _rgba(get_fill_color, obj, c4, refs)
                if got is not None:
                    fill, fill_alpha = got
            if stroked:
                got = _rgba(get_stroke_color, obj, c4, refs)
                if got is not None:
                    color, stroke_alpha = got
                w = (float(width.value) if get_stroke_width(obj, b_width) else 1.0) * factor
                nd = get_dash_count(obj)
                if nd > 0:
                    arr = (ctypes.c_float * nd)()
                    if pdfium_c.FPDFPageObj_GetDashArray(obj, arr, nd):
                        dashes = tuple(float(v) * factor for v in arr)
            seqno = builder.add(cmds, info, seqno, filled, stroked, w, color, dashes, fill, stroke_alpha,
                                fill_alpha)
        except Exception:  # noqa: BLE001 - one unreadable path must not cost the page
            builder.n_bad += 1
            log.debug("unreadable path object", exc_info=True)
    art = builder.finish() if builder is not None else LineArt(*_empty_arrays(), paths=[])
    art.n_drawings = n_drawings
    return PageScan(art, texts, images)


def _empty_arrays() -> tuple[np.ndarray, ...]:
    return (np.zeros((0, 4)), np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64),
            np.zeros((0, 8)), np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64))


_LINE, _CURVE, _MOVE = 0, 1, 2


class _PathBuilder:
    """Collects the primitives of all paths of a page in flat lists."""

    def __init__(self) -> None:
        self.line_xy: list[float] = []
        self.line_path: list[int] = []
        self.line_order: list[int] = []
        self.curve_xy: list[float] = []
        self.curve_path: list[int] = []
        self.curve_order: list[int] = []
        self.paths: list[PathAttrs] = []
        self.order = 0
        self.n_bad = 0
        # the last path, if fill-only: (items, attributes, clip identity)
        self._last_fill: Optional[tuple[list, PathAttrs, Optional[tuple]]] = None

    def add(self, cmds: list[tuple], info: _ObjInfo, seqno: int, filled: bool, stroked: bool,
            width: Optional[float], color: Any, dashes: Any, fill: Any, stroke_alpha: Any, fill_alpha: Any) -> int:
        """Add one path object; returns the next sequence number.

        Like MuPDF, a fill and a stroke of the same path become one ``fs`` path when the
        stroke's items equal the fill's (also across two consecutive objects in the same
        clip state); fill-only paths carry no closePath flag. An object without a clip
        matches any clip state: PDFium drops a rectangular clip containing the object.
        """
        layer, scissor = info.layer, info.scissor
        if filled:
            items, _, rect_only = _walk_items(cmds, quads=False)
            if items:
                attrs = PathAttrs("f", None, None, None, layer, fill, None, fill_alpha, False, 0, seqno, rect_only,
                                  scissor)
                self._emit(items, attrs)
                self._last_fill = (items, attrs, info.clip_id)
                seqno += 1
        if stroked:
            items, close_path, rect_only = _walk_items(cmds, quads=True)
            if items:
                last = self._last_fill
                if last is not None and last[0] == items and (
                        last[2] is None or info.clip_id is None or last[2] == info.clip_id):
                    merged = last[1]
                    merged.type = "fs"
                    merged.width, merged.color, merged.dashes = width, color, dashes
                    merged.stroke_opacity, merged.close_path = stroke_alpha, close_path
                else:
                    self._emit(items, PathAttrs("s", width, color, dashes, layer, None, stroke_alpha, None,
                                                close_path, 0, seqno, rect_only, scissor))
                self._last_fill = None
                seqno += 1
        return seqno

    def _emit(self, items: list, attrs: PathAttrs) -> None:
        pidx = len(self.paths)
        n_curves = 0
        lx, lp, lo = self.line_xy, self.line_path, self.line_order
        order = self.order
        for it in items:
            k = len(it)
            if k == 4:
                lx += it
                lp.append(pidx)
                lo.append(order)
                order += 1
            elif k == 8:
                self.curve_xy += it
                self.curve_path.append(pidx)
                self.curve_order.append(order)
                order += 1
                n_curves += 1
            else:  # rectangle / quad: four lines
                lx += it
                lp += (pidx, pidx, pidx, pidx)
                lo += (order, order + 1, order + 2, order + 3)
                order += 4
        self.order = order
        attrs.n_curves = n_curves
        self.paths.append(attrs)

    def finish(self) -> LineArt:
        return LineArt(
            np.asarray(self.line_xy, dtype=np.float64).reshape(-1, 4),
            np.asarray(self.line_path, dtype=np.int64),
            np.asarray(self.line_order, dtype=np.int64),
            np.asarray(self.curve_xy, dtype=np.float64).reshape(-1, 8),
            np.asarray(self.curve_path, dtype=np.int64),
            np.asarray(self.curve_order, dtype=np.int64),
            self.paths,
            n_bad=self.n_bad,
        )


def _commands(pts: np.ndarray, m: Matrix) -> Optional[list[tuple]]:
    """PDFium points -> MuPDF path commands, coordinates in unrotated space.

    Returns ``[(op, ...)]`` with ``op`` in ``"m" "l" "c" "h"``, or None for a
    malformed point list. Applies MuPDF's path-construction rules (on user-space
    coordinates): a line to the current point is dropped unless it directly follows
    a move; a degenerate bezier becomes a line (or nothing); a line back to the
    subpath start flagged as closing is the implicit ``h`` segment, not a drawn line.
    """
    xs = pts["x"].tolist()
    ys = pts["y"].tolist()
    ts = pts["t"].tolist()
    cs = pts["c"].tolist()
    a, b, c, d, e, f = m
    out: list[tuple] = []
    append = out.append
    n = len(xs)
    i = 0
    cx = cy = sx = sy = 0.0
    have_point = False
    last = ""  # last command op
    while i < n:
        t = ts[i]
        x, y = xs[i], ys[i]
        if t == _LINE:
            if not have_point:
                i += 1
                continue
            if cs[i] and x == sx and y == sy and (cx != sx or cy != sy):
                # PDFium adds this point for ``h`` when the pen is away from the start. (It
                # also stores an explicit line back to the start followed by ``h`` this
                # way; MuPDF kept that one as a line. The two cannot be told apart.)
                if last != "h":
                    append(("h",))
                    last = "h"
                cx, cy = sx, sy
            else:
                if not (x == cx and y == cy and last != "m"):
                    append(("l", a * x + c * y + e, b * x + d * y + f))
                    last = "l"
                cx, cy = x, y
                if cs[i]:
                    if last != "h":
                        append(("h",))
                        last = "h"
                    cx, cy = sx, sy
            i += 1
        elif t == _MOVE:
            if last == "m":
                out.pop()
            append(("m", a * x + c * y + e, b * x + d * y + f))
            cx = sx = x
            cy = sy = y
            have_point = True
            last = "m"
            i += 1
        elif t == _CURVE:
            if i + 2 >= n or ts[i + 1] != _CURVE or ts[i + 2] != _CURVE:
                return None
            if not have_point:
                i += 3
                continue
            x1, y1, x2, y2, x3, y3 = x, y, xs[i + 1], ys[i + 1], xs[i + 2], ys[i + 2]
            kind = "c"
            if cx == x1 and cy == y1:
                if x2 == x3 and y2 == y3:
                    kind = "" if (x1 == x2 and y1 == y2 and last != "m") else "l"
                elif x1 == x2 and y1 == y2:
                    kind = "l"
            elif x2 == x3 and y2 == y3 and x1 == x2 and y1 == y2:
                kind = "l"
            if kind == "c":
                append(("c", a * x1 + c * y1 + e, b * x1 + d * y1 + f, a * x2 + c * y2 + e, b * x2 + d * y2 + f,
                        a * x3 + c * y3 + e, b * x3 + d * y3 + f))
                last = "c"
            elif kind == "l" and not (x3 == cx and y3 == cy and last != "m"):
                append(("l", a * x3 + c * y3 + e, b * x3 + d * y3 + f))
                last = "l"
            cx, cy = x3, y3
            if cs[i + 2]:
                if last != "h":
                    append(("h",))
                    last = "h"
                cx, cy = sx, sy
            i += 3
        else:
            return None
    return out


def _walk_items(cmds: list[tuple], quads: bool) -> tuple[list, bool, bool]:
    """MuPDF's line-art walker over path commands -> ``(items, closePath, rect_only)``.

    Items are flat float tuples: 4 (line), 8 (bezier) or 16 (a rectangle or quad as
    four lines, in the order ``pdf_extract`` always produced for them). Three lines
    closed by ``h`` that form an axis-aligned rectangle become one; with ``quads``
    (stroke paths), four consecutive lines ending where they started become a quad.
    """
    items: list = []
    lx = ly = fx = fy = 0.0
    havemove = False
    linecount = 0
    close_path = False
    for cmd in cmds:
        op = cmd[0]
        if op == "l":
            x, y = cmd[1], cmd[2]
            items.append((lx, ly, x, y))
            lx, ly = x, y
            linecount += 1
            if linecount == 4 and quads:
                q0, q1, q2, q3 = items[-4:]
                if q3[2] == q0[0] and q3[3] == q0[1]:
                    # quad (ul, ur, ll, lr) = starts of lines 1, 4, 2, 3; edges ul-ur-lr-ll-ul
                    del items[-4:]
                    items.append((q0[0], q0[1], q3[0], q3[1], q3[0], q3[1], q2[0], q2[1],
                                  q2[0], q2[1], q1[0], q1[1], q1[0], q1[1], q0[0], q0[1]))
                    linecount = 0
        elif op == "m":
            lx = fx = cmd[1]
            ly = fy = cmd[2]
            havemove = True
            linecount = 0
        elif op == "c":
            linecount = 0
            items.append((lx, ly, *cmd[1:]))
            lx, ly = cmd[5], cmd[6]
        else:  # "h"
            if linecount == 3:
                linecount = 0
                llx, lly, lrx, lry = items[-3]
                urx, ury, ulx, uly = items[-1]
                if lly == lry and llx == ulx and ury == uly and urx == lrx:
                    lx, ly = llx, lly
                    if uly < lry:
                        x0, y0, x1, y1 = ulx, uly, lrx, lry
                    else:
                        x0, y0, x1, y1 = llx, lly, urx, ury
                    del items[-3:]
                    items.append((x0, y0, x1, y0, x1, y0, x1, y1, x1, y1, x0, y1, x0, y1, x0, y0))
                    continue
            linecount = 0
            if havemove:
                if lx != fx or ly != fy:
                    items.append((lx, ly, fx, fy))
                    lx, ly = fx, fy
                close_path = False
            else:
                close_path = True
            havemove = False
    rect_only = all(len(it) == 16 for it in items)
    return items, close_path, rect_only


# ======================================================================== text


@dataclass
class _FontInfo:
    name: str
    ascender: float
    descender: float
    handle: Any
    widths: dict[str, float] = field(default_factory=dict)  # fallback advances (Type3)


class _FontTable:
    def __init__(self, page: Page) -> None:
        self.page = page
        self.by_addr: dict[int, _FontInfo] = {}
        self._buf = ctypes.create_string_buffer(512)

    def get(self, font: Any) -> _FontInfo:
        key = _addr(font)
        try:
            return self.by_addr[key]
        except KeyError:
            pass
        n = pdfium_c.FPDFFont_GetBaseFontName(font, self._buf, ctypes.sizeof(self._buf)) if font else 0
        name = self._buf.raw[: max(0, min(n, ctypes.sizeof(self._buf)) - 1)].decode("latin-1") if n else ""
        name = _strip_subset(name)
        metrics = self.page.file.font_metrics(self.page.index, name)
        if metrics is None:
            metrics = self._pdfium_metrics(font, name)
        widths: dict[str, float] = {}
        if not name:
            name = self.page.file.type3_name()
            widths = self.page.file.type3_widths()
        info = self.by_addr[key] = _FontInfo(name, metrics[0], metrics[1], font, widths)
        return info

    def _pdfium_metrics(self, font: Any, name: str) -> tuple[float, float]:
        clean = _BASE14_ALIASES.get(name.replace(" ", ""))
        if clean is not None and not (font and pdfium_c.FPDFFont_GetIsEmbedded(font)):
            return BASE14_METRICS[clean]
        asc, dsc = ctypes.c_float(), ctypes.c_float()
        if font and pdfium_c.FPDFFont_GetAscent(font, 1.0, ctypes.byref(asc)) and \
                pdfium_c.FPDFFont_GetDescent(font, 1.0, ctypes.byref(dsc)):
            a, d = float(asc.value), float(dsc.value)
            d = -abs(d)
            if 0 < a <= 8 and d >= -3:
                return a, d
        return DEFAULT_ASCENT, DEFAULT_DESCENT


# MuPDF structured-text thresholds (fractions of the font size)
_SPACE_DIST = 0.15
_SPACE_MAX_DIST = 0.8
_BASE_MAX_DIST = 0.8
_FAKE_BOLD_MAX_DIST = 0.1


def _may_add_space(c: str) -> bool:
    o = ord(c) if c else 0
    return c != " " and (o < 0x700 or 0x2000 <= o <= 0x20CF)


@dataclass
class _Char:
    c: str
    origin: tuple[float, float]
    bbox: Rect
    size: float
    font: str
    style: tuple  # span-splitting attributes (flags, color)


def text_lines(page: Page, text_objects: Optional[dict[int, tuple[int, _ObjInfo]]] = None) -> list[dict]:
    """Characters of ``page`` as rawdict-like lines (unrotated space).

    ``[{"dir": (ux, uy), "spans": [{"size", "font", "chars": [{"c", "bbox", "origin"}]}]}]``
    in content order. ``text_objects`` (from :func:`scan_page`) saves a walk. Text on hidden layers or entirely outside its clip / the page
    is dropped; MuPDF's line, span and synthetic-space rules apply (module docstring).
    """
    infos = text_objects
    if infos is None:  # walk the page for them (scan_page already did)
        infos = {}
        for obj, info in walk_objects(page):
            if info.kind == _TEXT:
                infos[_addr(obj)] = (len(infos), info)
    if not infos:
        return []
    handle = page.raw.raw
    tp = pdfium_c.FPDFText_LoadPage(handle)
    if not tp:
        raise RuntimeError("PDFium could not load the text of the page")
    try:
        return _build_lines(page, tp, infos)
    finally:
        pdfium_c.FPDFText_ClosePage(tp)


class _LineBuilder:
    """Groups characters into lines the way MuPDF's structured-text device did."""

    def __init__(self) -> None:
        self.lines: list[dict] = []
        self.cur: Optional[dict] = None
        self.cur_chars: list[_Char] = []
        self.cur_dir: Optional[tuple[float, float]] = None
        self.pen = (0.0, 0.0)
        self.lag_pen = (0.0, 0.0)
        self.lastchar = ""

    def flush(self) -> None:
        if self.cur is not None and self.cur_chars:
            self.cur["spans"] = _spans(self.cur_chars, self.cur["dir"])
            if self.cur["spans"]:
                self.lines.append(self.cur)
        self.cur = None
        self.cur_chars = []

    def add(self, c: str, p: tuple[float, float], trm: tuple[float, float, float, float], adv: float,
            font: _FontInfo, style: tuple) -> None:
        ta, tb, tc, td = trm
        dx, dy = ta, tb
        norm = math.hypot(dx, dy)
        ndir = (dx / norm, dy / norm) if norm > 0 else (1.0, 0.0)
        size = math.sqrt(abs(ta * td - tb * tc))
        q = (p[0] + adv * dx, p[1] + adv * dy)
        new_line = True
        add_space = 0
        if self.cur is not None and self.cur_dir is not None and \
                ndir[0] * self.cur_dir[0] + ndir[1] * self.cur_dir[1] >= 0.999 and size > 0:
            dist = math.hypot(p[0] - self.lag_pen[0], p[1] - self.lag_pen[1]) / size
            if dist < _FAKE_BOLD_MAX_DIST and c == self.lastchar:
                return
            ddx, ddy = p[0] - self.pen[0], p[1] - self.pen[1]
            spacing = (ndir[0] * ddx + ndir[1] * ddy) / size
            base_offset = (-ndir[1] * ddx + ndir[0] * ddy) / size
            if abs(base_offset) < _BASE_MAX_DIST:
                if abs(spacing) < _SPACE_DIST:
                    new_line = False
                elif -_SPACE_MAX_DIST < spacing < 0:
                    new_line = False
                elif 0 < spacing < _SPACE_MAX_DIST:
                    if _may_add_space(self.lastchar):
                        add_space = 1 + (spacing > _SPACE_DIST * 2)
                    new_line = False
        if new_line:
            self.flush()
            self.cur = {"dir": ndir}
            self.cur_dir = ndir
        if add_space and c != " ":
            # MuPDF flags a space for a gap over 0.3 em as "large": a span of its own
            sp_style = (style, "large") if add_space > 1 else style
            self.cur_chars.append(self._char(" ", self.pen, p, trm, font, size, sp_style))
        self.cur_chars.append(self._char(c, p, q, trm, font, size, style))
        self.lastchar = c
        self.lag_pen = p
        self.pen = q

    @staticmethod
    def _char(c: str, p: tuple[float, float], q: tuple[float, float], trm: tuple[float, float, float, float],
              font: _FontInfo, size: float, style: tuple) -> _Char:
        _, _, tc, td = trm
        ax, ay = font.ascender * tc, font.ascender * td
        dx, dy = font.descender * tc, font.descender * td
        xs = (p[0] + dx, p[0] + ax, q[0] + dx, q[0] + ax)
        ys = (p[1] + dy, p[1] + ay, q[1] + dy, q[1] + ay)
        return _Char(c, p, (min(xs), min(ys), max(xs), max(ys)), size, font.name, style)


def _spans(chars: list[_Char], ndir: tuple[float, float]) -> list[dict]:
    """Group a line's chars into spans (new span when font / size / style changes)."""
    spans: list[dict] = []
    first = chars[0]
    horizontal = ndir == (1.0, 0.0)
    prev_key = None
    for ch in chars:
        sup = horizontal and ch.origin[1] < first.origin[1] - ch.size * 0.1
        key = (ch.size, ch.font, ch.style, sup)
        if key != prev_key:
            spans.append({"size": ch.size, "font": ch.font, "chars": []})
            prev_key = key
        spans[-1]["chars"].append({"c": ch.c, "bbox": ch.bbox, "origin": ch.origin})
    return spans


def _build_lines(page: Page, tp: Any, infos: dict[int, tuple[int, _ObjInfo]]) -> list[dict]:
    fonts = _FontTable(page)
    n = pdfium_c.FPDFText_CountChars(tp)
    ox, oy = ctypes.c_double(), ctypes.c_double()
    bo = (ctypes.byref(ox), ctypes.byref(oy))
    m = pdfium_c.FS_MATRIX()
    bm = ctypes.byref(m)
    c4 = [ctypes.c_uint() for _ in range(4)]
    refs = [ctypes.byref(v) for v in c4]
    gw = ctypes.c_float()
    bgw = ctypes.byref(gw)
    fsize = ctypes.c_float()
    pa, pb, pc, pd, pe, pf = page.page_matrix
    W, H = page.unrotated_width, page.unrotated_height
    builder = _LineBuilder()
    obj_cache: dict[int, Optional[tuple]] = {}
    # PDFium's text page orders the objects of one baseline left to right; restore
    # content (paint) order, keeping each object's own character order.
    order: list[tuple[int, int, int, Any]] = []
    for i in range(n):
        if pdfium_c.FPDFText_IsGenerated(tp, i) == 1:
            continue
        obj = pdfium_c.FPDFText_GetTextObject(tp, i)
        key = _addr(obj)
        entry = infos.get(key)
        if entry is not None:  # else: hidden layer, or not reachable by the walk
            order.append((entry[0], i, key, obj))
    order.sort(key=lambda t: (t[0], t[1]))
    recs: list[_CharRec] = []
    for _, i, key, obj in order:
        u = pdfium_c.FPDFText_GetUnicode(tp, i)
        if u == 0 or u == 0xFFFE:
            continue
        ch = " " if 8 <= u <= 13 else chr(u)
        try:
            cached = obj_cache[key]
        except KeyError:
            cached = obj_cache[key] = _text_object_attrs(obj, fonts, fsize)
        if cached is None:
            continue
        font, font_size, mode = cached
        if not pdfium_c.FPDFText_GetCharOrigin(tp, i, *bo) or not pdfium_c.FPDFText_GetMatrix(tp, i, bm):
            continue
        # glyph origin and text rendering matrix in unrotated space
        x, y = ox.value, oy.value
        p = (pa * x + pc * y + pe, pb * x + pd * y + pf)
        ta, tb, tc, td = m.a * font_size, m.b * font_size, m.c * font_size, m.d * font_size
        trm = (ta * pa + tb * pc, ta * pb + tb * pd, tc * pa + td * pc, tc * pb + td * pd)
        adv = 0.0
        if font.handle and pdfium_c.FPDFFont_GetGlyphWidth(font.handle, u, 1.0, bgw):
            adv = float(gw.value)
        if adv == 0 and font.widths:
            adv = font.widths.get(ch, 0.0)
        if not (math.isfinite(adv) and math.isfinite(p[0]) and math.isfinite(p[1])):
            continue
        if mode in (1, 5):
            got = pdfium_c.FPDFText_GetStrokeColor(tp, i, *refs)
            flags = 2
        elif mode in (3, 7):
            got, flags = False, (1 if mode == 7 else 0)
        else:
            got = pdfium_c.FPDFText_GetFillColor(tp, i, *refs)
            flags = 1
        color = (c4[0].value, c4[1].value, c4[2].value, c4[3].value) if got else 0
        recs.append(_CharRec(key, ch, p, trm, adv, font, (flags, color), adv > 0 or ch in font.widths))
    _fill_missing_advances(recs)
    for r in _restore_space_runs(recs):
        info = infos[r.key][1]
        # drop glyphs entirely outside their clip or the page (MuPDF TEXT_CLIP)
        q = (r.p[0] + r.adv * r.trm[0], r.p[1] + r.adv * r.trm[1])
        bb = _LineBuilder._char(r.ch, r.p, q, r.trm, r.font, 0.0, ()).bbox
        clip = info.scissor
        if bb[2] < 0 or bb[3] < 0 or bb[0] > W or bb[1] > H:
            continue
        if info.clipped and (clip is None or bb[2] < clip[0] or bb[3] < clip[1] or bb[0] > clip[2] or bb[1] > clip[3]):
            continue
        builder.add(r.ch, r.p, r.trm, r.adv, r.font, r.style)
    builder.flush()
    return builder.lines


@dataclass
class _CharRec:
    key: int  # text object
    ch: str
    p: tuple[float, float]  # origin
    trm: tuple[float, float, float, float]  # text rendering matrix (2x2)
    adv: float  # advance in text space (per unit font size)
    font: _FontInfo
    style: tuple
    adv_known: bool = True  # False: PDFium reported no width for the glyph


def _fill_missing_advances(recs: list[_CharRec]) -> None:
    """Glyph widths PDFium cannot report (e.g. Type3 fonts it cannot map back to codes):
    use the distance to the next glyph of the same text object, else the width seen
    for the same character in the same font, else the object's typical width. A blank
    gets the smallest such distance seen after a blank in its font (one space: PDFium
    may have dropped the rest of a run, see :func:`_restore_space_runs`)."""
    if all(r.adv_known for r in recs):
        return
    known: dict[tuple[int, str], float] = {}
    space: dict[int, float] = {}
    missing = []
    for i, r in enumerate(recs):
        font = _addr(r.font.handle)
        if r.adv_known:
            known.setdefault((font, r.ch), r.adv)
            continue
        nxt = recs[i + 1] if i + 1 < len(recs) else None
        norm = math.hypot(r.trm[0], r.trm[1])
        if nxt is not None and nxt.key == r.key and norm > 0:
            d = ((nxt.p[0] - r.p[0]) * r.trm[0] + (nxt.p[1] - r.p[1]) * r.trm[1]) / norm / norm
            if d > 0:
                if r.ch == " ":
                    space[font] = min(space.get(font, d), d)
                else:
                    r.adv = d
                    known.setdefault((font, r.ch), d)
                    continue
        missing.append(r)
    for r in missing:
        font = _addr(r.font.handle)
        adv = space.get(font) if r.ch == " " else known.get((font, r.ch))
        if adv is None and r.ch != " ":
            same = sorted(o.adv for o in recs if o.key == r.key and o.adv > 0 and o.ch != " ")
            adv = same[len(same) // 2] if same else 0.0
        r.adv = adv or 0.0


def _restore_space_runs(recs: list[_CharRec]) -> list[_CharRec]:
    """Put back the blanks PDFium's text page dropped.

    PDFium keeps only the first of several consecutive spaces (CAD pads separate labels
    with space runs, which the pipeline splits on). The run length follows from the
    distance to the next glyph of the same text object, measured in space advances
    (plus the object's character spacing, estimated from its other glyph pairs).
    """
    out: list[_CharRec] = []
    tc_cache: dict[int, float] = {}
    n = len(recs)
    for i, r in enumerate(recs):
        out.append(r)
        if r.ch != " " or i + 1 >= n:
            continue
        nxt = recs[i + 1]
        if nxt.key != r.key or nxt.ch == " ":
            continue
        dx, dy = r.trm[0], r.trm[1]
        norm = math.hypot(dx, dy)
        if norm <= 0 or r.adv <= 0:
            continue
        ux, uy = dx / norm, dy / norm
        dist = (nxt.p[0] - r.p[0]) * ux + (nxt.p[1] - r.p[1]) * uy
        if r.key not in tc_cache:
            tc_cache[r.key] = _char_spacing(recs, r.key)
        step = r.adv * norm + tc_cache[r.key]
        if step <= 0:
            continue
        k = round(dist / step)
        if k < 2 or abs(dist - k * step) > 0.2 * step:
            continue
        for j in range(1, k):
            out.append(_CharRec(r.key, " ", (r.p[0] + ux * step * j, r.p[1] + uy * step * j), r.trm, r.adv,
                                r.font, r.style, r.adv_known))
    return out


def _char_spacing(recs: list[_CharRec], key: int) -> float:
    """Median extra advance between consecutive non-blank glyphs of one text object."""
    gaps = []
    prev = None
    for r in recs:
        if r.key != key:
            continue
        if prev is not None and prev.ch != " " and r.ch != " ":
            dx, dy = prev.trm[0], prev.trm[1]
            norm = math.hypot(dx, dy)
            if norm > 0:
                d = ((r.p[0] - prev.p[0]) * dx + (r.p[1] - prev.p[1]) * dy) / norm
                gaps.append(d - prev.adv * norm)
        prev = r
    if not gaps:
        return 0.0
    gaps.sort()
    return gaps[len(gaps) // 2]


def _text_object_attrs(obj: Any, fonts: _FontTable, fsize: ctypes.c_float) -> Optional[tuple]:
    font = pdfium_c.FPDFTextObj_GetFont(obj)
    if not pdfium_c.FPDFTextObj_GetFontSize(obj, ctypes.byref(fsize)):
        return None
    mode = int(pdfium_c.FPDFTextObj_GetTextRenderMode(obj))
    return fonts.get(font), float(fsize.value), mode


# ======================================================================== images


def image_boxes(page: Page) -> list[Rect]:
    """Unrotated-space bounding boxes of placed images (and shadings, clipped to their
    clip box like MuPDF's image blocks); translucent (< 50 % alpha) images are skipped."""
    return scan_page(page, max_drawings=0).images


def _image_box(page: Page, obj: Any, info: _ObjInfo, c4: Sequence[Any], refs: Sequence[Any]) -> Optional[Rect]:
    if info.kind == _IMAGE:
        if pdfium_c.FPDFPageObj_GetFillColor(obj, *refs) and c4[3].value < 128:
            return None
        return transform_rect((0.0, 0.0, 1.0, 1.0), info.matrix)
    if info.kind != _SHADING:
        return None
    l, b, r, t = ctypes.c_float(), ctypes.c_float(), ctypes.c_float(), ctypes.c_float()
    if not pdfium_c.FPDFPageObj_GetBounds(obj, ctypes.byref(l), ctypes.byref(b), ctypes.byref(r), ctypes.byref(t)):
        return None
    box: Optional[Rect] = transform_rect((l.value, b.value, r.value, t.value), page.page_matrix)
    box = _intersect(box, (0.0, 0.0, page.unrotated_width, page.unrotated_height))
    if info.clipped:
        box = _intersect(box, info.scissor) if info.scissor is not None else None
    if box is None or not (box[2] > box[0] and box[3] > box[1]):
        return None
    return (math.floor(box[0]), math.floor(box[1]), math.ceil(box[2]), math.ceil(box[3]))


# ======================================================================== annotations


def annotations(file: PdfFile, page_index: int) -> list[Any]:
    """The page's annotation dictionaries (pikepdf objects), [] if unreadable."""
    pike = file.pike
    if pike is None:
        return []
    try:
        annots = pike.pages[page_index].obj.get("/Annots")
    except Exception:  # noqa: BLE001
        return []
    if not isinstance(annots, pikepdf.Array):
        return []
    return [a for a in annots if isinstance(a, pikepdf.Dictionary)]


def pdf_text(obj: Any) -> str:
    """A PDF string value as text ("" if missing / not a string)."""
    if isinstance(obj, pikepdf.String):
        try:
            return str(obj)
        except Exception:  # noqa: BLE001
            return bytes(obj).decode("latin-1", errors="replace")
    return ""


def pdf_numbers(obj: Any) -> list[float]:
    """Numbers of a PDF number or array value ([] if not numeric)."""
    if isinstance(obj, pikepdf.Array):
        out = []
        for v in obj:
            f = _num(v)
            if f is None:
                return []
            out.append(f)
        return out
    f = _num(obj) if not isinstance(obj, (pikepdf.Dictionary, pikepdf.Name, pikepdf.String)) and obj is not None else None
    return [f] if f is not None else []

