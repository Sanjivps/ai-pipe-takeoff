"""Document assembly: sheets -> PDF pages + ground truth, and the variant catalogue."""
from __future__ import annotations

import ctypes
import io
import random
import zlib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

import cv2
import pikepdf
import pypdfium2.raw as pdfium_c

from app import pdfdraw
from app.pipeline import pdf_engine

from .canvas import Canvas
from .context import SheetContext
from .frame import PRINT_PAPER, SHEET_SIZES
from .styles import RenderOptions
from .truth import PageTruth, dumps, set_truth


@dataclass(frozen=True)
class SheetDef:
    number: str
    title: str
    discipline: str
    sheet_type: str
    builder: Callable[[SheetContext], None]


def _sheet_defs() -> dict[str, SheetDef]:
    # Imported lazily so importing the package stays cheap.
    from . import sheet_g00, sheet_m10, sheet_mp10, sheet_p10a, sheet_p10b, sheet_p11, sheet_p20

    defs = [
        SheetDef("G0.0", "COVER SHEET AND SHEET INDEX", "other", "cover", sheet_g00.build),
        SheetDef("MP1.0", "MECHANICAL AND PLUMBING SYMBOLS LEGEND", "mep", "legend", sheet_mp10.build),
        SheetDef("P1.0A", "PLUMBING PLAN", "plumbing", "plan", sheet_p10a.build),
        SheetDef("P1.0B", "PLUMBING PLAN - AREA B", "plumbing", "plan", sheet_p10b.build),
        SheetDef("P1.1", "PLUMBING PARTIAL PLANS AND RISERS", "plumbing", "enlarged_plan", sheet_p11.build),
        SheetDef("P2.0", "PLUMBING SCHEDULES AND DETAILS", "plumbing", "schedule", sheet_p20.build),
        SheetDef("M1.0", "MECHANICAL PLAN", "mechanical", "plan", sheet_m10.build),
    ]
    return {d.number: d for d in defs}


ALL_SHEETS = ("G0.0", "MP1.0", "P1.0A", "P1.0B", "P1.1", "P2.0", "M1.0")


@dataclass(frozen=True)
class Variant:
    name: str
    description: str
    sheets: tuple[str, ...]
    opts: RenderOptions = field(default_factory=RenderOptions)
    sheet_size: str = "ARCH_D"
    raster_dpi: int | None = None  # set -> pages are flattened to JPEG images

    def variant_info(self) -> dict[str, Any]:
        info: dict[str, Any] = {
            "pen_mode": self.opts.pen_mode,
            "layers": self.opts.layers,
            "exploded": self.opts.exploded,
            "shx_text": self.opts.shx,
            "rotation": self.opts.rotation,
            "display_scale": self.opts.scale,
            "sheet_size": self.sheet_size,
            "raster_dpi": self.raster_dpi,
        }
        if self.opts.outlined:
            info["outlined_text"] = True
        if self.opts.print_to:
            info["print_to"] = self.opts.print_to
        if not self.opts.dimensions:
            info["dimension_strings"] = False
        return info


_NONPIPE = RenderOptions(grid_exploded=True, grid_beside_pipe=True, north_arrow_style="hatched",
                         title_underline_in_pipe_pen=True, panel_outlines_in_pipe_pen=True,
                         equipment_outlines_in_pipe_pen=True, looped_header=True)

VARIANTS: dict[str, Variant] = {v.name: v for v in [
    Variant("set_basic", "Full 7-sheet set, ARCH D, vector, distinct pen per piping system.", ALL_SHEETS),
    Variant("plan_rotated", "P1.0A on a page with /Rotate 90 (truth in display space).", ("P1.0A",),
            RenderOptions(rotation=90)),
    Variant("plan_layers", "P1.0A monochrome with AIA CAD layers as PDF optional content groups.", ("P1.0A",),
            RenderOptions(pen_mode="mono", layers=True)),
    Variant("plan_exploded", "P1.0A with dashes exploded to loose segments, split polylines and sloppy joints.",
            ("P1.0A",), RenderOptions(exploded=True)),
    Variant("plan_samestyle", "P1.0A with every pipe drawn with the same pen (vents still dashed).", ("P1.0A",),
            RenderOptions(pen_mode="same")),
    Variant("plan_halfsize", "P1.0A on a 34x22 sheet printed half-size on 11x17: text says 1/4\" but true "
            "scale is 1/8\".", ("P1.0A",), RenderOptions(scale=0.5), sheet_size="ANSI_D"),
    Variant("plan_shx", "P1.0A with most text as stroked SHX-style vectors (no text layer); pipe labels are "
            "real text.", ("P1.0A",), RenderOptions(shx=True)),
    Variant("plan_outlined", "P1.0A printed half-size on 11x17 with every glyph drawn as a filled outline and no "
            "text layer, like a set printed with Microsoft Print to PDF.", ("P1.0A",),
            RenderOptions(scale=0.5, outlined=True), sheet_size="ANSI_D"),
    Variant("set_raster", "Full set flattened to ~170 dpi grayscale JPEG pages on 11x17 (half-size), like a "
            "scanned set: no vector, no text.", ALL_SHEETS, RenderOptions(scale=0.5), sheet_size="ANSI_D",
            raster_dpi=170),
    # Non-pipe linework in piping pens (Track C, synth/nonpipe.py): none of it is pipe.
    Variant("plan_nonpipe", "P1.0A with non-pipe linework in piping pens: dash-dot grid lines as loose pieces "
            "(one 2.4 pt beside the labelled gas main), a hatched north arrow and the title underline in a pipe "
            "pen, electrical panels, the rooftop unit (crossed duct opening, fans) in the condensate pen; plus a "
            "labelled looped water header (real pipe).", ("P1.0A",), _NONPIPE),
    Variant("plan_nonpipe_same", "plan_nonpipe with every pipe in one pen and every line printed as loose "
            "segments (a Print-to-PDF set).", ("P1.0A",), replace(_NONPIPE, pen_mode="same", exploded=True)),
    Variant("plan_nonpipe_outlined", "plan_nonpipe printed half size on 11x17 with every glyph a filled outline "
            "and no text layer (grid names and labels read with OCR).", ("P1.0A",),
            replace(_NONPIPE, scale=0.5, outlined=True), sheet_size="ANSI_D"),
    Variant("set_nonpipe", "Legend, P1.0A and M1.0 with the legend's line types collapsed onto two plain pens, "
            "lines printed as loose segments, the plan_nonpipe graphics and an electrical one-line diagram on M1.0 "
            "wired in a piping pen.", ("MP1.0", "P1.0A", "M1.0"),
            replace(_NONPIPE, legend_pens_collapsed=True, exploded=True, electrical_one_line_view=True)),
]}


def _seed(*parts: str) -> int:
    return zlib.crc32("|".join(parts).encode("utf-8"))


def render_variant(variant: Variant) -> tuple[bytes, dict[str, Any]]:
    """Build one variant in memory: (pdf bytes, truth dict)."""
    if hasattr(variant, "render"):  # extended variants (synth/extended) render themselves
        return variant.render()
    # a variant may bring sheets of its own (synth/landlord: the MEP1.0 landlord sheet;
    # print-reduction variants: extra_sheets)
    defs = variant.sheet_defs() if hasattr(variant, "sheet_defs") else _sheet_defs()
    defs = {**defs, **getattr(variant, "extra_sheets", {})}
    w_sheet, h_sheet = SHEET_SIZES[variant.sheet_size]
    opts = fitted(variant.opts, w_sheet, h_sheet)
    doc = pikepdf.new()
    ocgs: dict[str, tuple[str, Any]] = {}
    pages: list[dict[str, Any]] = []
    for idx, number in enumerate(variant.sheets):
        sd = defs[number]
        wd, hd = PRINT_PAPER[opts.print_to] if opts.print_to else (w_sheet * opts.scale, h_sheet * opts.scale)
        if opts.rotation in (90, 270):
            page = pdfdraw.new_page(doc, hd, wd, opts.rotation)
        else:
            page = pdfdraw.new_page(doc, wd, hd, opts.rotation)
        rng = random.Random(_seed("canvas", str(opts.seed), number, variant.name))
        cv = Canvas(doc, page, opts, ocgs, rng)
        truth = PageTruth(index=idx, sheet_number=sd.number, title=sd.title, discipline=sd.discipline,
                          sheet_type=sd.sheet_type, width=wd, height=hd, rotation=opts.rotation, scale=opts.scale,
                          offset=opts.offset)
        sc = SheetContext(cv, truth, w_sheet, h_sheet, seed=_seed("layout", number))
        sd.builder(sc)
        cv.commit()
        page_truth = truth.to_dict()
        post = getattr(variant, "post_truth", None)
        pages.append(post(page_truth) if post else page_truth)
    pdf = _save(doc, variant.name)
    if opts.outlined:
        pdf = outline_text(pdf, variant.name)
    if variant.raster_dpi:
        pdf = rasterize(pdf, variant.raster_dpi, variant.name)
    for pg in pages:
        if variant.raster_dpi:
            pg["raster"] = True
    truth_doc = set_truth(variant.name, f"{variant.name}.pdf", variant.description, variant.variant_info(), pages)
    return pdf, truth_doc


def fitted(opts: RenderOptions, w_sheet: float, h_sheet: float) -> RenderOptions:
    """``opts`` with the scale and centring offset of a fit-to-page print (``print_to``)."""
    if not opts.print_to:
        return opts
    if opts.rotation:
        raise ValueError("fit-to-page prints are drawn unrotated")
    pw, ph = PRINT_PAPER[opts.print_to]
    m = opts.print_margin_pt
    k = min((pw - 2.0 * m) / w_sheet, (ph - 2.0 * m) / h_sheet)
    return replace(opts, scale=k, offset=((pw - w_sheet * k) / 2.0, (ph - h_sheet * k) / 2.0))


def _save(doc: pikepdf.Pdf, name: str) -> bytes:
    """Deterministic PDF bytes: fixed metadata, /ID derived from the content."""
    doc.docinfo = doc.make_indirect(pikepdf.Dictionary(Title=pikepdf.String(f"Synthetic plumbing set - {name}"),
                                     Producer=pikepdf.String("tests.fixtures.synth"),
                                     Creator=pikepdf.String("tests.fixtures.synth")))
    buf = io.BytesIO()
    doc.save(buf, compress_streams=True, deterministic_id=True)
    return buf.getvalue()


def outline_text(pdf: bytes, name: str) -> bytes:
    """Replace the text layer by filled glyph outlines ("Microsoft Print to PDF" look).

    Every character's glyph outline (from PDFium, which substitutes its own fonts for the
    standard 14) is filled in the text's colour over the page, and the text objects
    (``BT`` ... ``ET``) are removed from the page content.
    """
    out = pikepdf.open(io.BytesIO(pdf))
    with pdf_engine.PDF_LOCK, pdf_engine.PdfFile(pdf) as src:
        for page, dst in zip(src, out.pages):
            assert page.rotation == 0 and page.box[:2] == (0.0, 0.0), "outline_text expects plain pages"
            outlines = _glyph_outlines(page.raw.raw)
            page.close()
            kept = pikepdf.unparse_content_stream(list(_without_text(dst)))
            dst.obj.Contents = out.make_stream(kept + b"\n" + outlines)
    return _save(out, name)


def _without_text(page: pikepdf.Page):
    """The page's content-stream instructions outside ``BT`` ... ``ET``."""
    in_text = False
    for operands, op in pikepdf.parse_content_stream(page):
        if str(op) == "BT":
            in_text = True
        elif str(op) == "ET":
            in_text = False
        elif not in_text:
            yield operands, op


def _glyph_outlines(handle: Any) -> bytes:
    """Content-stream operators filling the glyph outline of every visible character."""
    tp = pdfium_c.FPDFText_LoadPage(handle)
    ox, oy = ctypes.c_double(), ctypes.c_double()
    x, y, size = ctypes.c_float(), ctypes.c_float(), ctypes.c_float()
    r, g, b, a = (ctypes.c_uint() for _ in range(4))
    m = pdfium_c.FS_MATRIX()
    ops: list[str] = []
    try:
        for i in range(pdfium_c.FPDFText_CountChars(tp)):
            u = pdfium_c.FPDFText_GetUnicode(tp, i)
            if pdfium_c.FPDFText_IsGenerated(tp, i) == 1 or chr(u).isspace():
                continue
            obj = pdfium_c.FPDFText_GetTextObject(tp, i)
            if not (obj and pdfium_c.FPDFText_GetCharOrigin(tp, i, ox, oy) and pdfium_c.FPDFText_GetMatrix(tp, i, m)
                    and pdfium_c.FPDFTextObj_GetFontSize(obj, size)):
                continue
            glyph = pdfium_c.FPDFFont_GetGlyphPath(pdfium_c.FPDFTextObj_GetFont(obj), u, size.value)
            n = pdfium_c.FPDFGlyphPath_CountGlyphSegments(glyph) if glyph else 0
            if n <= 0:
                continue
            # glyph points are in em units: scale by the font size, then the text matrix
            ta, tb, tc, td = (v * size.value for v in (m.a, m.b, m.c, m.d))
            body: list[str] = []
            curve: list[str] = []
            for j in range(n):
                seg = pdfium_c.FPDFGlyphPath_GetGlyphPathSegment(glyph, j)
                pdfium_c.FPDFPathSegment_GetPoint(seg, x, y)
                pt = (f"{pdfdraw.fmt(ox.value + ta * x.value + tc * y.value)} "
                      f"{pdfdraw.fmt(oy.value + tb * x.value + td * y.value)}")
                kind = pdfium_c.FPDFPathSegment_GetType(seg)
                if kind == pdfium_c.FPDF_SEGMENT_BEZIERTO:  # two control points, then the end point
                    curve.append(pt)
                    if len(curve) < 3:
                        continue
                    body.append(" ".join(curve) + " c")
                    curve = []
                else:
                    body.append(pt + (" m" if kind == pdfium_c.FPDF_SEGMENT_MOVETO else " l"))
                if pdfium_c.FPDFPathSegment_GetClose(seg):
                    body.append("h")
            pdfium_c.FPDFPageObj_GetFillColor(obj, r, g, b, a)
            color = pdfdraw.color_ops((r.value / 255, g.value / 255, b.value / 255), "f")
            ops.append(f"{color}\n" + "\n".join(body) + "\nf")
    finally:
        pdfium_c.FPDFText_ClosePage(tp)
    return ("q\n" + "\n".join(ops) + "\nQ\n").encode() if ops else b""


def rasterize(pdf: bytes, dpi: int, name: str) -> bytes:
    """Flatten every page to one grayscale JPEG image covering the page (scanned-set look)."""
    out = pikepdf.new()
    with pdf_engine.PDF_LOCK, pdf_engine.PdfFile(pdf) as src:
        for page in src:
            img = page.render(dpi, gray=True)
            ok, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 72])
            if not ok:
                raise RuntimeError("JPEG encoding failed")
            w, h = page.width, page.height
            dst = pdfdraw.new_page(out, w, h)
            image = out.make_stream(jpg.tobytes(), Type=pikepdf.Name.XObject, Subtype=pikepdf.Name.Image,
                                    Width=img.shape[1], Height=img.shape[0], ColorSpace=pikepdf.Name.DeviceGray,
                                    BitsPerComponent=8, Filter=pikepdf.Name.DCTDecode)
            dst.obj.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=image))
            dst.obj.Contents = out.make_stream(f"q\n{pdfdraw.fmt(w)} 0 0 {pdfdraw.fmt(h)} 0 0 cm\n/Im0 Do\nQ\n".encode())
            page.close()
    return _save(out, name)


def build_variant(name: str, out_dir: str | Path) -> Path:
    """Write ``<name>.pdf`` and ``<name>.truth.json`` into ``out_dir``; returns the PDF path."""
    variant = VARIANTS[name]
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    pdf, truth = render_variant(variant)
    pdf_path = out / f"{name}.pdf"
    pdf_path.write_bytes(pdf)
    (out / f"{name}.truth.json").write_text(dumps(truth), encoding="utf-8")
    return pdf_path


def build_set(out_dir: str | Path, names: list[str] | None = None) -> dict[str, Path]:
    """Generate every variant (or ``names``) into ``out_dir``. Returns {name: pdf path}."""
    return {n: build_variant(n, out_dir) for n in (names or list(VARIANTS))}


# Extended set (risers, valves, materials, notes, enlarged-plan callouts): see synth/extended.
from .extended import register as _register_extended  # noqa: E402

_register_extended(VARIANTS)

# Sheet scope (reference-only / landlord sheets): see synth/landlord.
from .landlord import register as _register_landlord  # noqa: E402

_register_landlord(VARIANTS)
