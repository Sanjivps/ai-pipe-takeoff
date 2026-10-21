"""Document assembly: sheets -> PDF pages + ground truth, and the variant catalogue."""
from __future__ import annotations

import hashlib
import random
import re
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import pymupdf

from .canvas import Canvas
from .context import SheetContext
from .frame import SHEET_SIZES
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
        return info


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
]}


def _seed(*parts: str) -> int:
    return zlib.crc32("|".join(parts).encode("utf-8"))


def render_variant(variant: Variant) -> tuple[bytes, dict[str, Any]]:
    """Build one variant in memory: (pdf bytes, truth dict)."""
    defs = _sheet_defs()
    w_sheet, h_sheet = SHEET_SIZES[variant.sheet_size]
    opts = variant.opts
    doc = pymupdf.open()
    ocgs: dict[str, int] = {}
    pages: list[dict[str, Any]] = []
    for idx, number in enumerate(variant.sheets):
        sd = defs[number]
        wd, hd = w_sheet * opts.scale, h_sheet * opts.scale
        if opts.rotation in (90, 270):
            page = doc.new_page(width=hd, height=wd)
        else:
            page = doc.new_page(width=wd, height=hd)
        if opts.rotation:
            page.set_rotation(opts.rotation)
        rng = random.Random(_seed("canvas", str(opts.seed), number, variant.name))
        cv = Canvas(doc, page, opts, ocgs, rng)
        truth = PageTruth(index=idx, sheet_number=sd.number, title=sd.title, discipline=sd.discipline,
                          sheet_type=sd.sheet_type, width=wd, height=hd, rotation=opts.rotation, scale=opts.scale)
        sc = SheetContext(cv, truth, w_sheet, h_sheet, seed=_seed("layout", number))
        sd.builder(sc)
        cv.commit()
        pages.append(truth.to_dict())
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


def _save(doc: pymupdf.Document, name: str) -> bytes:
    """Deterministic PDF bytes: empty metadata, fixed /ID derived from the variant name."""
    doc.set_metadata({"title": f"Synthetic plumbing set - {name}", "producer": "tests.fixtures.synth",
                      "creator": "tests.fixtures.synth"})
    ident = hashlib.md5(name.encode("utf-8")).hexdigest().upper()
    doc.xref_set_key(-1, "ID", f"[<{ident}><{ident}>]")
    return doc.tobytes(garbage=3, deflate=True, no_new_id=True)


def outline_text(pdf: bytes, name: str) -> bytes:
    """Replace the text layer by filled glyph outlines ("Microsoft Print to PDF" look).

    MuPDF's SVG export draws every glyph as a path; those paths (only) are converted back
    to PDF and laid over the page after its text has been redacted away.
    """
    src = pymupdf.open(stream=pdf, filetype="pdf")
    for page in src:
        assert page.rotation == 0, "outline_text expects unrotated pages"
        svg = page.get_svg_image(text_as_path=True)
        head = svg[: svg.index(">", svg.index("<svg")) + 1]
        defs = re.search(r"<defs>.*?</defs>", svg, re.S)
        uses = "".join(re.findall(r"<use [^>]*/>", svg))
        glyphs = pymupdf.open("svg", (head + (defs.group(0) if defs else "") + uses + "</svg>").encode())
        outlines = pymupdf.open("pdf", glyphs.convert_to_pdf())
        page.add_redact_annot(page.rect, fill=False)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                              text=pymupdf.PDF_REDACT_TEXT_REMOVE)
        page.show_pdf_page(page.rect, outlines, 0)
    return _save(src, name)


def rasterize(pdf: bytes, dpi: int, name: str) -> bytes:
    """Flatten every page to one grayscale JPEG image covering the page (scanned-set look)."""
    src = pymupdf.open(stream=pdf, filetype="pdf")
    out = pymupdf.open()
    for page in src:
        pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
        jpg = pix.tobytes("jpeg", jpg_quality=72)
        r = page.rect
        dst = out.new_page(width=r.width, height=r.height)
        dst.insert_image(dst.rect, stream=jpg)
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
