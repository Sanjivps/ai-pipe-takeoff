"""Small PDF kit for the tests: build PDFs and read them back.

Writing goes through ``app.pdfdraw`` on pikepdf; reading (text, line art, renders)
through the app's PDF engine, so tests see a file exactly as an upload would be seen.

Coordinates follow the app's conventions: page space has its origin at the top-left
of the visible page box with y down (unrotated), display space is page space after
``/Rotate`` (``Page.rotation_matrix``). ``Rect`` / ``Point`` / ``Matrix`` are small
value types with the arithmetic the tests need.
"""
from __future__ import annotations

import io
import math
import os
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional, Sequence, Union

import cv2
import numpy as np
import pikepdf

from app import pdfdraw
from app.pipeline import pdf_engine as eng

GRAY = "gray"
RGB = "rgb"


# ===================================================================== geometry


class Matrix(tuple):
    """``(a, b, c, d, e, f)``; ``Matrix(degrees)`` is a rotation; ``m1 * m2`` concatenates."""

    def __new__(cls, *args: Any) -> "Matrix":
        if len(args) == 1 and isinstance(args[0], (int, float)):
            return super().__new__(cls, pdfdraw.rotation(float(args[0])))
        if len(args) == 1:
            args = tuple(args[0])
        if len(args) != 6:
            raise ValueError("Matrix needs 6 values")
        return super().__new__(cls, (float(v) for v in args))

    a = property(lambda self: self[0])
    b = property(lambda self: self[1])
    c = property(lambda self: self[2])
    d = property(lambda self: self[3])
    e = property(lambda self: self[4])
    f = property(lambda self: self[5])

    def __mul__(self, other: Any) -> "Matrix":  # type: ignore[override]
        return Matrix(eng.concat(self, other))

    def __invert__(self) -> "Matrix":
        inv = eng.invert(self)
        if inv is None:
            raise ValueError("matrix is not invertible")
        return Matrix(inv)


class Point(tuple):
    def __new__(cls, *args: Any) -> "Point":
        if len(args) == 1:
            args = tuple(args[0])
        return super().__new__(cls, (float(args[0]), float(args[1])))

    x = property(lambda self: self[0])
    y = property(lambda self: self[1])

    def __mul__(self, m: Any) -> "Point":  # type: ignore[override]
        if isinstance(m, (int, float)):
            return Point(self[0] * m, self[1] * m)
        a, b, c, d, e, f = m
        return Point(self[0] * a + self[1] * c + e, self[0] * b + self[1] * d + f)

    def __truediv__(self, k: float) -> "Point":
        return Point(self[0] / k, self[1] / k)

    def __add__(self, o: Any) -> "Point":  # type: ignore[override]
        return Point(self[0] + o[0], self[1] + o[1])

    def __sub__(self, o: Any) -> "Point":
        return Point(self[0] - o[0], self[1] - o[1])

    def __abs__(self) -> float:
        return math.hypot(self[0], self[1])


class Rect(tuple):
    """``(x0, y0, x1, y1)``; ``Rect(p1, p2)`` from two points; ``rect * matrix`` is the
    bounding box of the transformed corners."""

    def __new__(cls, *args: Any) -> "Rect":
        if len(args) == 1:
            args = tuple(args[0])
        if len(args) == 2:
            args = (*args[0], *args[1])
        return super().__new__(cls, (float(v) for v in args))

    x0 = property(lambda self: self[0])
    y0 = property(lambda self: self[1])
    x1 = property(lambda self: self[2])
    y1 = property(lambda self: self[3])
    width = property(lambda self: self[2] - self[0])
    height = property(lambda self: self[3] - self[1])
    tl = property(lambda self: Point(self[0], self[1]))
    br = property(lambda self: Point(self[2], self[3]))

    def __mul__(self, m: Any) -> "Rect":  # type: ignore[override]
        return Rect(eng.transform_rect(self, m))

    def normalize(self) -> "Rect":
        return Rect(min(self[0], self[2]), min(self[1], self[3]), max(self[0], self[2]), max(self[1], self[3]))

    @property
    def is_empty(self) -> bool:
        return self[2] <= self[0] or self[3] <= self[1]

    def __and__(self, other: Any) -> "Rect":  # type: ignore[override]
        o = Rect(other)
        return Rect(max(self[0], o[0]), max(self[1], o[1]), min(self[2], o[2]), min(self[3], o[3]))

    def intersects(self, other: Any) -> bool:
        return not (self & other).is_empty

    def get_area(self) -> float:
        return 0.0 if self.is_empty else self.width * self.height

    def contains(self, other: Any) -> bool:
        o = Rect(other) if len(other) == 4 else Rect(*other, *other)
        return self[0] <= o[0] and self[1] <= o[1] and o[2] <= self[2] and o[3] <= self[3]


class Quad(tuple):
    """Four corners ``(ul, ur, ll, lr)``."""

    def __new__(cls, ul: Any, ur: Any, ll: Any, lr: Any) -> "Quad":
        return super().__new__(cls, (Point(ul), Point(ur), Point(ll), Point(lr)))

    ul = property(lambda self: self[0])
    ur = property(lambda self: self[1])
    ll = property(lambda self: self[2])
    lr = property(lambda self: self[3])


def text_length(text: str, fontname: str = "helv", fontsize: float = 11) -> float:
    """Advance width of ``text`` in a standard font."""
    return pdfdraw.text_width(text, fontsize, fontname)


# ===================================================================== images


class Pixmap:
    """A rendered page or a loaded PNG: ``array`` is ``(h, w)`` gray or ``(h, w, 3)`` RGB."""

    def __init__(self, source: Union[str, Path, np.ndarray]) -> None:
        if isinstance(source, np.ndarray):
            self.array = source
        else:
            img = cv2.imread(str(source), cv2.IMREAD_UNCHANGED)
            if img is None:
                raise ValueError(f"cannot read image {source}")
            self.array = cv2.cvtColor(img, cv2.COLOR_BGR2RGB) if img.ndim == 3 else img

    @property
    def w(self) -> int:
        return int(self.array.shape[1])

    @property
    def h(self) -> int:
        return int(self.array.shape[0])

    width = w
    height = h

    @property
    def n(self) -> int:
        return 1 if self.array.ndim == 2 else int(self.array.shape[2])

    @property
    def samples(self) -> bytes:
        return np.ascontiguousarray(self.array).tobytes()

    def save(self, path: Union[str, Path]) -> None:
        img = self.array if self.array.ndim == 2 else cv2.cvtColor(self.array, cv2.COLOR_RGB2BGR)
        if not cv2.imwrite(str(path), img):
            raise RuntimeError(f"cannot write {path}")


# ===================================================================== documents


class Document:
    """A PDF being built (``Document()``) or opened (``Document(path_or_bytes)``)."""

    def __init__(self, source: Union[None, str, Path, bytes] = None, password: str = "") -> None:
        if source is None:
            self.pdf = pikepdf.new()
        elif isinstance(source, (bytes, bytearray)):
            self.pdf = pikepdf.open(io.BytesIO(bytes(source)), password=password)
        else:
            self.pdf = pikepdf.open(str(source), password=password)
        self._ocgs: list[tuple[str, Any]] = []  # handle - 1 -> (resource name, OCG)
        self._engine: Optional[eng.PdfFile] = None

    # ------------------------------------------------------------------ building
    def new_page(self, width: float = 612, height: float = 792) -> "Page":
        pdfdraw.new_page(self.pdf, width, height)
        self.changed()
        return Page(self, len(self.pdf.pages) - 1)

    def add_ocg(self, name: str, on: bool = True) -> int:
        """Create a layer; returns its handle for the ``oc=`` drawing argument."""
        self._ocgs.append((f"OC{len(self._ocgs)}", pdfdraw.add_ocg(self.pdf, name, on)))
        self.changed()
        return len(self._ocgs)

    def layer(self, handle: Optional[int]) -> Optional[tuple[str, Any]]:
        return self._ocgs[handle - 1] if handle else None

    def get_ocgs(self) -> dict[int, dict[str, Any]]:
        ocp = self.pdf.Root.get("/OCProperties")
        if not isinstance(ocp, pikepdf.Dictionary):
            return {}
        off = {o.objgen for o in ocp.D.get("/OFF", ())}
        return {i + 1: {"name": str(o.Name), "on": o.objgen not in off} for i, o in enumerate(ocp.OCGs)}

    def changed(self) -> None:
        if self._engine is not None:
            self._engine.close()
            self._engine = None

    def _fresh_id(self) -> None:
        """A new file identifier per save, like real exporters (two saves of the same
        drawing are different files to the upload duplicate check)."""
        ident = pikepdf.String(os.urandom(16))
        self.pdf.trailer.ID = pikepdf.Array([ident, ident])

    def tobytes(self) -> bytes:
        self._fresh_id()
        buf = io.BytesIO()
        self.pdf.save(buf)
        return buf.getvalue()

    def save(self, path: Union[str, Path], *, user_pw: Optional[str] = None, owner_pw: Optional[str] = None,
             permissions: Optional[int] = None) -> None:
        kwargs: dict[str, Any] = {}
        if user_pw is not None or owner_pw is not None:
            allow = pikepdf.Permissions() if permissions is None else pikepdf.Permissions(
                **{f: False for f in ("accessibility", "extract", "modify_annotation", "modify_assembly",
                                      "modify_form", "modify_other", "print_lowres", "print_highres")})
            kwargs["encryption"] = pikepdf.Encryption(owner=owner_pw or "", user=user_pw or "", R=6, allow=allow)
        self._fresh_id()
        self.pdf.save(str(path), **kwargs)

    def close(self) -> None:
        self.changed()
        self.pdf.close()

    # ------------------------------------------------------------------ pages
    @property
    def page_count(self) -> int:
        return len(self.pdf.pages)

    def __len__(self) -> int:
        return len(self.pdf.pages)

    def __getitem__(self, index: int) -> "Page":
        if index < 0:
            index += len(self)
        if not 0 <= index < len(self):
            raise IndexError(index)
        return Page(self, index)

    def __iter__(self) -> Iterator["Page"]:
        return (Page(self, i) for i in range(len(self)))

    def __enter__(self) -> "Document":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ------------------------------------------------------------------ reading
    def engine(self) -> eng.PdfFile:
        """The document as the app's PDF engine sees it (re-read after changes)."""
        if self._engine is None:
            self._engine = eng.PdfFile(self.tobytes())
        return self._engine

    def get_toc(self) -> list[list[Any]]:
        out = []
        with self.pdf.open_outline() as outline:
            pages = {p.objgen: i for i, p in enumerate(self.pdf.pages)}
            for item in outline.root:
                dest = item.destination
                page = dest[0] if isinstance(dest, pikepdf.Array) and len(dest) else None
                out.append([1, item.title, pages.get(page.objgen, -1) + 1 if page is not None else -1])
        return out


def reopen(doc: Document) -> Document:
    """``doc`` saved and opened again (what an upload would look like)."""
    return Document(doc.tobytes())


def engine_page(page: "Page") -> eng.Page:
    """The app's engine view of ``page`` (for ``pdf_extract.extract_page``)."""
    return page.doc.engine().load_page(page.index)


class Page:
    """One page of a :class:`Document`."""

    def __init__(self, doc: Document, index: int) -> None:
        self.doc = doc
        self.index = index

    @property
    def obj(self) -> pikepdf.Dictionary:
        return self.doc.pdf.pages[self.index].obj

    @property
    def pike(self) -> pikepdf.Page:
        return self.doc.pdf.pages[self.index]

    # ------------------------------------------------------------------ boxes
    def _boxes(self) -> tuple[tuple[float, ...], tuple[float, ...]]:
        pg = self.pike
        media = tuple(float(v) for v in pg.mediabox)
        crop = tuple(float(v) for v in pg.cropbox)
        media = (min(media[0], media[2]), min(media[1], media[3]), max(media[0], media[2]), max(media[1], media[3]))
        crop = (min(crop[0], crop[2]), min(crop[1], crop[3]), max(crop[0], crop[2]), max(crop[1], crop[3]))
        crop = (max(crop[0], media[0]), max(crop[1], media[1]), min(crop[2], media[2]), min(crop[3], media[3]))
        return media, crop

    @property
    def rotation(self) -> int:
        return int(self.obj.get("/Rotate", 0)) % 360

    def set_rotation(self, rotation: int) -> None:
        self.obj.Rotate = int(rotation) % 360
        self.doc.changed()

    def set_cropbox(self, rect: Sequence[float]) -> None:
        """Crop to ``rect`` given in page space of the MediaBox (top-left origin, y down)."""
        media, _ = self._boxes()
        x0, y0, x1, y1 = rect
        self.obj.CropBox = pikepdf.Array([media[0] + x0, media[3] - y1, media[0] + x1, media[3] - y0])
        self.doc.changed()

    @property
    def unrotated_size(self) -> tuple[float, float]:
        _, crop = self._boxes()
        return crop[2] - crop[0], crop[3] - crop[1]

    @property
    def rect(self) -> Rect:
        w, h = self.unrotated_size
        return Rect(0, 0, h, w) if self.rotation in (90, 270) else Rect(0, 0, w, h)

    @property
    def width(self) -> float:
        return self.rect.width

    @property
    def height(self) -> float:
        return self.rect.height

    @property
    def rotation_matrix(self) -> Matrix:
        w, h = self.unrotated_size
        return Matrix(eng._rotation_matrix(self.rotation, w, h))

    @property
    def derotation_matrix(self) -> Matrix:
        return ~self.rotation_matrix

    # ------------------------------------------------------------------ drawing
    def new_shape(self) -> "Shape":
        return Shape(self)

    def _draw(self, method: str, *args: Any, **kw: Any) -> None:
        finish = {k: kw.pop(k) for k in list(kw) if k in _FINISH_ARGS}
        sh = self.new_shape()
        getattr(sh, method)(*args, **kw)
        sh.finish(**finish)
        sh.commit()

    def draw_line(self, p1: Sequence[float], p2: Sequence[float], **kw: Any) -> None:
        kw.setdefault("close_path", False)
        self._draw("draw_line", p1, p2, **kw)

    def draw_polyline(self, points: Sequence[Sequence[float]], **kw: Any) -> None:
        kw.setdefault("close_path", False)
        self._draw("draw_polyline", points, **kw)

    def draw_rect(self, rect: Sequence[float], radius: Optional[float] = None, **kw: Any) -> None:
        self._draw("draw_rect", rect, radius=radius, **kw)

    def draw_circle(self, center: Sequence[float], radius: float, **kw: Any) -> None:
        self._draw("draw_circle", center, radius, **kw)

    def draw_oval(self, rect: Sequence[float], **kw: Any) -> None:
        self._draw("draw_oval", rect, **kw)

    def draw_bezier(self, p1: Any, p2: Any, p3: Any, p4: Any, **kw: Any) -> None:
        kw.setdefault("close_path", False)
        self._draw("draw_bezier", p1, p2, p3, p4, **kw)

    def insert_text(self, point: Sequence[float], text: str, **kw: Any) -> None:
        sh = self.new_shape()
        sh.insert_text(point, text, **kw)
        sh.commit()

    def set_contents(self, content: Union[str, bytes], *, font: bool = False) -> None:
        """Replace the content stream with raw operators (PDF space: y up); ``font``
        defines ``/F1`` as Helvetica."""
        if isinstance(content, str):
            content = content.encode("latin-1")
        self.obj.Contents = self.doc.pdf.make_stream(content)
        if font:
            res = pikepdf.Dictionary(self.obj.get("/Resources", pikepdf.Dictionary()))
            fonts = pikepdf.Dictionary(res.get("/Font", pikepdf.Dictionary()))
            fonts.F1 = pikepdf.Dictionary(Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1,
                                          BaseFont=pikepdf.Name.Helvetica)
            res.Font = fonts
            self.obj.Resources = res
        self.doc.changed()

    def append_contents(self, content: Union[str, bytes]) -> None:
        """Add a content stream after the existing ones."""
        if isinstance(content, str):
            content = content.encode("latin-1")
        pdfdraw.append_contents(self.doc.pdf, self.obj, content)
        self.doc.changed()

    def insert_image(self, rect: Sequence[float], image: Optional[np.ndarray] = None, *, jpeg: Optional[bytes] = None,
                     xobject: Optional[pikepdf.Object] = None) -> pikepdf.Object:
        """Place an image stretched over ``rect`` (page space): a gray / RGB uint8 array,
        JPEG bytes, or an image returned by an earlier call (shared). Returns the image."""
        pdf = self.doc.pdf
        if xobject is None:
            if jpeg is not None:
                arr = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
                xobject = pdf.make_stream(jpeg, Type=pikepdf.Name.XObject, Subtype=pikepdf.Name.Image,
                                          Width=arr.shape[1], Height=arr.shape[0], BitsPerComponent=8,
                                          ColorSpace=pikepdf.Name.DeviceGray if arr.ndim == 2 else pikepdf.Name.DeviceRGB,
                                          Filter=pikepdf.Name.DCTDecode)
            else:
                assert image is not None
                arr = np.ascontiguousarray(image, dtype=np.uint8)
                xobject = pdf.make_stream(arr.tobytes(), Type=pikepdf.Name.XObject, Subtype=pikepdf.Name.Image,
                                          Width=arr.shape[1], Height=arr.shape[0], BitsPerComponent=8,
                                          ColorSpace=pikepdf.Name.DeviceGray if arr.ndim == 2 else pikepdf.Name.DeviceRGB)
        res = pikepdf.Dictionary(self.obj.get("/Resources", pikepdf.Dictionary()))
        xobjs = pikepdf.Dictionary(res.get("/XObject", pikepdf.Dictionary()))
        name = f"Im{len(xobjs)}"
        xobjs[pikepdf.Name("/" + name)] = xobject
        res.XObject = xobjs
        self.obj.Resources = res
        x0, y0, x1, y1 = Rect(rect)
        _, crop = self._boxes()
        pdfdraw.append_contents(pdf, self.obj, (f"q {pdfdraw.fmt(x1 - x0)} 0 0 {pdfdraw.fmt(y1 - y0)} "
                                                f"{pdfdraw.fmt(crop[0] + x0)} {pdfdraw.fmt(crop[3] - y1)} cm /{name} Do Q\n"
                                                ).encode())
        self.doc.changed()
        return xobject

    def add_rect_annot(self, rect: Sequence[float], **entries: Any) -> pikepdf.Dictionary:
        """A /Square comment over ``rect`` (page space) without appearance stream; extra
        ``entries`` (e.g. ``T``, ``Subj``, ``Contents``, ``RD``) go into its dictionary."""
        x0, y0, x1, y1 = Rect(rect)
        _, crop = self._boxes()
        annot = pikepdf.Dictionary(Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Square,
                                   Rect=pikepdf.Array([crop[0] + x0, crop[3] - y1, crop[0] + x1, crop[3] - y0]),
                                   BS=pikepdf.Dictionary(W=1))
        for k, v in entries.items():
            annot[pikepdf.Name("/" + k)] = pikepdf.String(v) if isinstance(v, str) else v
        annot = self.doc.pdf.make_indirect(annot)
        annots = self.obj.get("/Annots")
        self.obj.Annots = pikepdf.Array([*(annots if isinstance(annots, pikepdf.Array) else []), annot])
        self.doc.changed()
        return annot

    def add_polygon_annot(self, points: Sequence[Sequence[float]], **entries: Any) -> pikepdf.Dictionary:
        """A /Polygon comment through ``points`` (page space), like :meth:`add_rect_annot`."""
        _, crop = self._boxes()
        verts = [v for x, y in points for v in (crop[0] + x, crop[3] - y)]
        xs, ys = verts[0::2], verts[1::2]
        annot = self.add_rect_annot((0, 0, 0, 0), **entries)
        annot.Subtype = pikepdf.Name.Polygon
        annot.Vertices = pikepdf.Array(verts)
        annot.Rect = pikepdf.Array([min(xs), min(ys), max(xs), max(ys)])
        return annot

    def show_pdf_page(self, rect: Sequence[float], src: Document, pno: int = 0,
                      clip: Optional[Sequence[float]] = None) -> None:
        """Place page ``pno`` of ``src`` (only ``clip`` of it, in its page space) into ``rect``
        as a form XObject, scaled uniformly and centred."""
        pdf = self.doc.pdf
        src_page = src.pdf.pages[pno]
        form = pdf.copy_foreign(src_page.as_form_xobject())
        sp = Page(src, pno)
        _, scrop = sp._boxes()
        cx0, cy0, cx1, cy1 = Rect(clip) if clip is not None else Rect(0, 0, *sp.unrotated_size)
        bbox = (scrop[0] + cx0, scrop[3] - cy1, scrop[0] + cx1, scrop[3] - cy0)
        form.BBox = pikepdf.Array(list(bbox))
        x0, y0, x1, y1 = Rect(rect)
        s = min((x1 - x0) / (bbox[2] - bbox[0]), (y1 - y0) / (bbox[3] - bbox[1]))
        _, crop = self._boxes()
        w, h = (bbox[2] - bbox[0]) * s, (bbox[3] - bbox[1]) * s
        tx = crop[0] + x0 + ((x1 - x0) - w) / 2 - bbox[0] * s
        ty = crop[3] - y1 + ((y1 - y0) - h) / 2 - bbox[1] * s
        res = pikepdf.Dictionary(self.obj.get("/Resources", pikepdf.Dictionary()))
        xobjs = pikepdf.Dictionary(res.get("/XObject", pikepdf.Dictionary()))
        name = f"Frm{len(xobjs)}"
        xobjs[pikepdf.Name("/" + name)] = form
        res.XObject = xobjs
        self.obj.Resources = res
        pdfdraw.append_contents(pdf, self.obj, f"q {pdfdraw.fmt_seq((s, 0, 0, s, tx, ty))} cm /{name} Do Q\n".encode())
        self.doc.changed()

    def get_contents(self) -> list[pikepdf.Object]:
        contents = self.obj.get("/Contents")
        if contents is None:
            return []
        return list(contents) if isinstance(contents, pikepdf.Array) else [contents]

    def get_images(self) -> list[tuple]:
        """``(objgen, name)`` of the images placed directly on the page."""
        out = []
        for name, img in self.pike.images.items():
            out.append((img.objgen, name))
        return out

    # ------------------------------------------------------------------ reading
    def engine(self) -> eng.Page:
        return engine_page(self)

    def get_pixmap(self, dpi: float = 72, colorspace: str = RGB, clip: Optional[Sequence[float]] = None,
                   annots: bool = True) -> Pixmap:
        with eng.PDF_LOCK:
            return Pixmap(self.engine().render(dpi, gray=colorspace == GRAY, clip=clip, annots=annots))

    def text_lines(self) -> list[dict]:
        """Engine text lines with display-space spans: ``{"dir", "spans": [{"text", "bbox", "size", "font",
        "chars"}]}``."""
        with eng.PDF_LOCK:
            ep = self.engine()
            m = ep.rotation_matrix
            out = []
            for line in eng.text_lines(ep):
                ux, uy = line["dir"]
                a, b, c, d, _, _ = m
                spans = []
                for s in line["spans"]:
                    chars = [{"c": ch["c"], "bbox": tuple(Rect(ch["bbox"]) * m)} for ch in s["chars"]]
                    xs = [v for ch in chars for v in (ch["bbox"][0], ch["bbox"][2])]
                    ys = [v for ch in chars for v in (ch["bbox"][1], ch["bbox"][3])]
                    spans.append({"text": "".join(ch["c"] for ch in chars), "bbox": (min(xs), min(ys), max(xs), max(ys)),
                                  "size": s["size"], "font": s["font"], "chars": chars})
                out.append({"dir": (a * ux + c * uy, b * ux + d * uy), "spans": spans})
            return out

    def get_text(self) -> str:
        """The page text, one line per text line."""
        return "\n".join("".join(s["text"] for s in line["spans"]) for line in self.text_lines())

    def words(self) -> list[tuple[float, float, float, float, str]]:
        """``(x0, y0, x1, y1, word)`` of whitespace-separated words (display space)."""
        out = []
        for line in self.text_lines():
            word: list[dict] = []
            for ch in [c for s in line["spans"] for c in s["chars"]] + [{"c": " "}]:
                if ch["c"].isspace():
                    if word:
                        b = [c["bbox"] for c in word]
                        out.append((min(v[0] for v in b), min(v[1] for v in b), max(v[2] for v in b),
                                    max(v[3] for v in b), "".join(c["c"] for c in word)))
                    word = []
                else:
                    word.append(ch)
        return out

    def search_for(self, needle: str) -> list[Rect]:
        """Display-space boxes of ``needle`` within text lines."""
        hits = []
        for line in self.text_lines():
            chars = [ch for s in line["spans"] for ch in s["chars"]]
            text = "".join(ch["c"] for ch in chars)
            start = text.find(needle)
            while start >= 0:
                boxes = [chars[k]["bbox"] for k in range(start, start + len(needle))]
                hits.append(Rect(min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes),
                                 max(b[3] for b in boxes)))
                start = text.find(needle, start + 1)
        return hits

    def get_drawings(self) -> list[dict]:
        """Visible paths in page space: ``{"type", "items", "width", "color", "dashes", "fill",
        "layer", "closePath", "seqno"}`` with ``("l", p1, p2)`` / ``("c", p0, p1, p2, p3)`` items."""
        with eng.PDF_LOCK:
            art = eng.line_art(self.engine())
        prims: list[tuple[int, int, tuple]] = []
        for (x1, y1, x2, y2), pid, order in zip(art.lines.tolist(), art.line_path.tolist(), art.line_order.tolist()):
            prims.append((order, pid, ("l", Point(x1, y1), Point(x2, y2))))
        for c, pid, order in zip(art.curves.tolist(), art.curve_path.tolist(), art.curve_order.tolist()):
            prims.append((order, pid, ("c", Point(c[0], c[1]), Point(c[2], c[3]), Point(c[4], c[5]), Point(c[6], c[7]))))
        prims.sort(key=lambda t: t[0])
        items: dict[int, list] = {}
        for _, pid, it in prims:
            items.setdefault(pid, []).append(it)
        for pid, its in items.items():
            items[pid] = _rect_items(its)
        out = []
        for pid, p in enumerate(art.paths):
            out.append({"type": p.type, "items": items.get(pid, []), "width": p.width, "color": p.color,
                        "dashes": p.dashes, "fill": p.fill, "layer": p.layer, "closePath": p.close_path,
                        "seqno": p.seqno, "stroke_opacity": p.stroke_opacity, "fill_opacity": p.fill_opacity})
        return out


def _rect_items(items: list) -> list:
    """Fold the four lines the engine reports for a rectangle back into an ``re`` item."""
    out: list = []
    i = 0
    while i < len(items):
        quad = items[i:i + 4]
        if len(quad) == 4 and all(it[0] == "l" for it in quad):
            (a, b), (c, d), (e, f), (g, h) = ((it[1], it[2]) for it in quad)
            if (b == c and d == e and f == g and h == a and a.y == b.y and b.x == d.x and d.y == f.y
                    and f.x == a.x and a.x != b.x and a.y != d.y):
                out.append(("re", Rect(a.x, a.y, d.x, d.y)))
                i += 4
                continue
        out.append(items[i])
        i += 1
    return out


_FINISH_ARGS = {"width", "color", "fill", "line_cap", "line_join", "dashes", "close_path", "even_odd",
                "stroke_opacity", "fill_opacity", "oc"}


class Shape(pdfdraw.Shape):
    """``pdfdraw.Shape`` bound to a :class:`Page` (page-space coordinates, layer handles)."""

    def __init__(self, page: Page) -> None:
        _, crop = page._boxes()
        super().__init__(crop[3], crop[0])
        self.page = page

    def finish(self, **kw: Any) -> None:  # type: ignore[override]
        layer = self.page.doc.layer(kw.pop("oc", None))
        super().finish(**kw, oc=layer[0] if layer else None)

    def insert_text(self, point: Any, text: str, **kw: Any) -> None:  # type: ignore[override]
        layer = self.page.doc.layer(kw.pop("oc", None))
        super().insert_text(point, text, **kw, oc=layer[0] if layer else None)

    def commit(self) -> None:  # type: ignore[override]
        layers = {name: ocg for name, ocg in self.page.doc._ocgs}
        super().commit(self.page.doc.pdf, self.page.pike, layers)
        self.page.doc.changed()


def iter_pages(doc: Document) -> Iterable[Page]:
    return iter(doc)
