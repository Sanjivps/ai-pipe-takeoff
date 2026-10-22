"""CAD intake: turns a DXF (or a DWG converted to DXF) into the pipeline's ``PageData``.

Same contract and artifacts as :mod:`app.pipeline.pdf_extract`, so everything downstream
(title blocks, legend, labels, pipes, fixtures, the viewer, the exports) works unchanged:

* ``pages/page_{i:03d}.png`` + ``pages/thumb_{i:03d}.png`` per sheet,
* ``cache/page_{i:03d}.json.gz`` (read back by ``pdf_extract.load_page``),
* ``source.pdf`` — a vector PDF of the sheets, one page per sheet in the same display
  space, so the marked-up PDF export and the "original file" download work as for PDFs.

Sheets
------
One sheet per paper-space layout (in tab order) that has at least one model-space
viewport: the layout's own entities (title block, notes, view titles) plus model space
seen through each VIEWPORT (its transform, its rectangular or polygonal clip boundary,
its frozen layers). A drawing without such layouts gives one sheet of model space, fitted
on an ARCH D (36x24) sheet (larger if needed) at the largest standard scale that fits.

Coordinates
-----------
Display space as everywhere (``types.py``): points (1/72 in), origin top-left of the
sheet, y down. Paper units come from the layout's plot settings (inches or mm, checked
against the size of the sheet's content) and the layout's plot scale.

Scale
-----
Exact: ``pts_per_ft = viewport scale x paper points per paper unit x model units per
foot`` (``$INSUNITS``). Every viewport becomes a ``View`` in ``PageData.cad_views`` with
``ScaleInfo(source="text", confidence=1.0)``; :func:`with_cad_views` merges them with the
views found from the sheet text (titles, view numbers, NTS risers).

Entities
--------
INSERTs are exploded recursively (nested blocks, MINSERT arrays, mirrored / rotated /
non-uniformly scaled inserts, ATTRIBs, BYBLOCK properties and layer-0 inheritance).
LINE / (LW)POLYLINE / ARC / CIRCLE / ELLIPSE / SPLINE become segments (curves flattened
to 0.25 pt and flagged ``curve``); solids and solid-filled hatches become fill-only
paths; DIMENSION / LEADER / MLEADER / MLINE are drawn from their virtual entities;
pattern hatches, points, images, underlays, wipeouts, 3D solids and proxies are skipped.
TEXT / MTEXT / ATTRIB / dimension text become ``TextSpan`` s (one per MTEXT line) with
their on-screen angle and bounding box. Colors (ACI, true color, BYLAYER, BYBLOCK),
lineweights (``$LWDEFAULT`` for DEFAULT) and linetypes (the simplified dash pattern,
scaled by ``$LTSCALE`` / entity scale / ``$PSLTSCALE``) give the style key
``w{width}|{color}|{dashes}|{layer}``, exactly as ``pdf_extract`` builds it. Layers that
are off, frozen or set not to plot are left out, as on a plot.

Rendering uses ezdxf's drawing add-on with the matplotlib backend.
"""
from __future__ import annotations

import gzip
import json
import logging
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Sequence

import numpy as np

from .types import BBox, PageData, ScaleInfo, Segment, Style, TextSpan, View, VPath

log = logging.getLogger(__name__)

ProgressFn = Callable[[float, str], None]

# ----------------------------------------------------------------------------- limits

#: Same render guards as pdf_extract: huge sheets are rendered at a lower dpi.
MAX_RENDER_PIXELS = 64_000_000
MAX_RENDER_SIDE = 12_000
#: A sheet keeps no geometry above this many segments (manual tools still work).
MAX_SEGMENTS_PER_PAGE = 1_500_000
MAX_TEXTS_PER_PAGE = 100_000
#: Block nesting deeper than this is not followed (guards against reference cycles).
MAX_BLOCK_DEPTH = 24
#: Linework needed for automatic detection (CAD linework is always real drawing content).
VECTOR_MIN_LINEWORK = 20
#: Curves are flattened to this chord deviation, in display points.
FLATTEN_TOL_PT = 0.25
#: Seconds allowed for a DWG -> DXF conversion.
DWG_CONVERT_TIMEOUT = 300

CACHE_FORMAT = 2
WIDTH_STEP = 0.05
#: Helvetica-like cap height / em: TextSpan.size is a font size, CAD text height is a cap height.
CAP_PER_EM = 0.718

WARN_XREF = ("This drawing references other drawings (XREFs) that are not in the file, so their "
             "content is missing. Bind the XREFs in AutoCAD (XREF > Bind) and export the DXF again.")
WARN_IMAGES = ("This drawing contains attached images or PDF underlays, which are not part of the "
               "file and are not shown. Trace anything on them with the manual tools.")
WARN_UNITLESS = ("The drawing has no units set, so {unit} were assumed. Check the scale by "
                 "calibrating a known dimension.")
WARN_TOO_COMPLEX = ("This sheet has too much linework to analyze automatically. "
                    "Take it off with the manual tools.")
WARN_TOO_MUCH_TEXT = ("This sheet has more text than can be read automatically, so some labels may be "
                      "missing. Check the takeoff on this sheet.")
WARN_RENDER_FAILED = "The sheet image could not be drawn, so a blank placeholder is shown."
WARN_3D_VIEW = ("A viewport on this sheet shows a 3D view, which is not drawn. "
                "Take that view off with the manual tools.")
WARN_MODEL_FIT = ("This drawing has no plot layouts, so model space is shown on an {sheet} sheet at "
                  "{scale}. Lengths are measured from the CAD units.")

UNREADABLE_DXF = "The DXF file could not be read (it may be damaged). Export it again from your CAD program."
EMPTY_DXF = "The DXF file has no drawing content. Check the file opens in your CAD program and upload it again."
NO_DWG_CONVERTER = ("DWG files can’t be read here yet. Save the drawing as PDF or DXF from AutoCAD or Revit and "
                    "upload that. An administrator can turn on DWG uploads by installing the ODA File Converter.")
DWG_CONVERT_FAILED = ("The DWG file could not be converted. Save it as DXF or PDF from AutoCAD/Revit "
                      "and upload that instead.")

# feet per drawing unit, by $INSUNITS
_FT_PER_UNIT: dict[int, float] = {
    1: 1.0 / 12.0, 2: 1.0, 3: 5280.0, 4: 1.0 / 304.8, 5: 1.0 / 30.48, 6: 1.0 / 0.3048, 7: 1000.0 / 0.3048,
    8: 1e-6 / 12.0, 9: 1e-3 / 12.0, 10: 3.0, 13: 1e-6 / 0.3048, 14: 0.1 / 0.3048, 15: 10.0 / 0.3048,
    16: 100.0 / 0.3048, 17: 1e9 / 0.3048, 18: 149597870700.0 / 0.3048, 21: 1200.0 / 3937.0,
}
_PT_PER_INCH = 72.0
_PT_PER_MM = 72.0 / 25.4

#: Model-space-only drawings: sheet sizes (inches, landscape) tried in order.
_IMPERIAL_SHEETS = (("ARCH D (36x24)", 36.0, 24.0), ("ARCH E1 (42x30)", 42.0, 30.0), ("ARCH E (48x36)", 48.0, 36.0))
_METRIC_SHEETS = (("A1", 841.0 / 25.4, 594.0 / 25.4), ("A0", 1189.0 / 25.4, 841.0 / 25.4))
_SHEET_MARGIN_IN = 1.0
#: Plan scales, largest first, in paper inches per real foot (architectural, then engineering).
_ARCH_SCALES = (1.0, 0.75, 0.5, 0.375, 0.25, 0.1875, 0.125, 3 / 32, 1 / 16, 1 / 32)
_ENG_SCALES = tuple(1.0 / n for n in (10, 20, 30, 40, 50, 60, 100, 200, 500, 1000))
_METRIC_RATIOS = (20, 25, 50, 75, 100, 125, 200, 250, 500, 1000, 2000, 5000)

_RENDER_LOCK = threading.Lock()  # matplotlib / font caches are not thread-safe


# ============================================================================ public API

def cad_source_path(doc_dir: Path | str, source_format: str) -> Path:
    """Where the uploaded CAD file of a document lives (``source.dxf`` / ``source.dwg``)."""
    return Path(doc_dir) / f"source.{source_format}"


def extract_document(
    cad_path: str,
    out_dir: str,
    render_dpi: int = 150,
    thumb_width: int = 480,
    progress: Optional[ProgressFn] = None,
    *,
    keep_geometry: bool = True,
) -> list[PageData]:
    """Extract, render and cache every sheet of a DXF (or DWG) under ``out_dir``.

    Same outputs and semantics as ``pdf_extract.extract_document`` (see the module
    docstring), plus ``out_dir/source.pdf`` with one page per sheet. A ``.dwg`` is first
    converted to ``out_dir/source.dxf`` with the installed converter.

    Raises:
        FileNotFoundError: ``cad_path`` does not exist.
        ValueError: unreadable / empty drawing, or a DWG that cannot be converted
            (messages are written for the estimator).
    """
    src = Path(cad_path)
    if not src.is_file():
        raise FileNotFoundError(cad_path)
    out = Path(out_dir)
    (out / "pages").mkdir(parents=True, exist_ok=True)
    (out / "cache").mkdir(parents=True, exist_ok=True)
    if src.suffix.lower() == ".dwg":
        src = convert_dwg(src, out / "source.dxf")
    doc = read_dxf(src)

    reader = _Reader(doc)
    plans = reader.plan_sheets()
    if not plans:
        raise ValueError(EMPTY_DXF)
    n = len(plans)
    _report(progress, 0.0, f"Opened drawing ({n} sheet{'s' if n != 1 else ''})")
    pages: list[PageData] = []
    pdf_tmp = out / f".source.pdf.{os.getpid()}.{threading.get_ident()}.tmp"
    render_dpi = max(1, int(render_dpi))
    thumb_width = max(1, int(thumb_width))
    with _RENDER_LOCK:
        pdf = _open_pdf_writer(pdf_tmp)
    ok = False
    try:
        for i, plan in enumerate(plans):
            data = reader.page(plan, i)
            data.image, data.thumb = f"pages/page_{i:03d}.png", f"pages/thumb_{i:03d}.png"
            data.image_dpi = _render_sheet(doc, plan, out / data.image, out / data.thumb, render_dpi,
                                           thumb_width, pdf, data.warnings)
            _write_atomic(out / "cache" / f"page_{i:03d}.json.gz",
                          gzip.compress(page_to_json(data).encode("utf-8"), 1))
            pages.append(data if keep_geometry else _stub(data))
            del data
            _report(progress, (i + 1) / n, f"Extracted sheet {i + 1}/{n}")
        ok = True
    finally:
        with _RENDER_LOCK:
            try:
                pdf.close()
            except Exception:  # noqa: BLE001
                log.warning("Could not finish the sheet PDF", exc_info=True)
        if ok and pdf_tmp.exists():
            os.replace(pdf_tmp, out / "source.pdf")
        pdf_tmp.unlink(missing_ok=True)
    return pages


def extract_pages(doc: Any) -> list[PageData]:
    """Geometry of every sheet of an ezdxf document (no rendering, no files). For tests/tools."""
    reader = _Reader(doc)
    return [reader.page(plan, i) for i, plan in enumerate(reader.plan_sheets())]


def read_dxf(path: Path | str) -> Any:
    """Open a DXF (ASCII or binary) tolerantly; ``ValueError`` with a plain message if unreadable."""
    import ezdxf
    from ezdxf import recover

    try:
        with open(path, "rb") as fh:
            binary = fh.read(22).startswith(b"AutoCAD Binary DXF")
        if binary:  # the recover module reads ASCII DXF only
            return ezdxf.readfile(str(path))
        doc, auditor = recover.readfile(str(path))
    except (OSError, ezdxf.DXFStructureError) as exc:
        raise ValueError(UNREADABLE_DXF) from exc
    except Exception as exc:  # noqa: BLE001 - any parser failure is a damaged file for the user
        log.warning("DXF read failed", exc_info=True)
        raise ValueError(UNREADABLE_DXF) from exc
    if auditor.has_errors:
        log.info("DXF %s: %d errors fixed while reading", path, len(auditor.errors))
    return doc


def count_sheets(path: Path | str) -> int:
    """Number of sheets the drawing will give (reads the whole file)."""
    return len(_Reader(read_dxf(path)).plan_sheets())


def dwg_converter() -> Optional[tuple[str, str]]:
    """The DWG -> DXF converter available on this server: ``("oda" | "libredwg", executable)``.

    ``DWG_CONVERTER`` (path or command name) wins; else ``ODAFileConverter`` or LibreDWG's
    ``dwg2dxf`` on PATH (and the ODA app's usual install locations).
    """
    configured = os.environ.get("DWG_CONVERTER", "").strip()
    candidates: list[str] = [configured] if configured else []
    candidates += ["ODAFileConverter", "dwg2dxf",
                   "/Applications/ODAFileConverter.app/Contents/MacOS/ODAFileConverter",
                   "/usr/bin/ODAFileConverter", "/usr/local/bin/ODAFileConverter"]
    for c in candidates:
        exe = shutil.which(c) or (c if os.path.isfile(c) and os.access(c, os.X_OK) else None)
        if exe:
            return ("oda" if "oda" in Path(exe).name.lower() else "libredwg", exe)
        if c == configured:
            log.warning("DWG_CONVERTER=%r is not an executable; looking for a converter on PATH", c)
    return None


def convert_dwg(dwg: Path, dest: Path) -> Path:
    """Convert ``dwg`` to the DXF ``dest`` with the installed converter (``ValueError`` if none / failed)."""
    found = dwg_converter()
    if found is None:
        raise ValueError(NO_DWG_CONVERTER)
    kind, exe = found
    try:
        with tempfile.TemporaryDirectory(prefix="dwg-") as tmp:
            tin, tout = Path(tmp) / "in", Path(tmp) / "out"
            tin.mkdir()
            tout.mkdir()
            shutil.copyfile(dwg, tin / "drawing.dwg")
            if kind == "oda":
                cmd = [exe, str(tin), str(tout), "ACAD2018", "DXF", "0", "1", "*.DWG"]
            else:
                cmd = [exe, "-y", "-o", str(tout / "drawing.dxf"), str(tin / "drawing.dwg")]
            subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                           timeout=DWG_CONVERT_TIMEOUT, check=False)
            produced = [p for p in tout.iterdir() if p.suffix.lower() == ".dxf"]
            if not produced or produced[0].stat().st_size == 0:
                raise ValueError(DWG_CONVERT_FAILED)
            shutil.move(str(produced[0]), str(dest))
    except subprocess.TimeoutExpired as exc:
        raise ValueError(DWG_CONVERT_FAILED) from exc
    except OSError as exc:
        log.warning("DWG conversion failed", exc_info=True)
        raise ValueError(DWG_CONVERT_FAILED) from exc
    return dest


def with_cad_views(cad_views: Sequence[View], detected: Sequence[View]) -> list[View]:
    """Merge the exact CAD viewports with the views found from the sheet text.

    A text view whose centre lies in a viewport takes the viewport's exact scale (unless
    the drawing marks it NTS, e.g. an isometric riser); a single such view also takes the
    viewport's exact bbox. Viewports without a text view are views of their own (kind
    ``plan``); text views outside every viewport are kept as found.
    """
    out: list[View] = []
    used: set[int] = set()
    for c in cad_views:
        inside = [k for k, d in enumerate(detected) if _center_in(d.bbox, c.bbox)]
        used.update(inside)
        if len(inside) == 1:
            d = detected[inside[0]]
            out.append(View(id=0, bbox=c.bbox, title=d.title, number=d.number, kind=d.kind,
                            scale=replace(d.scale) if d.scale.nts else replace(c.scale)))
        elif inside:
            for k in inside:
                d = detected[k]
                out.append(replace(d, bbox=_clip_box(d.bbox, c.bbox),
                                   scale=replace(d.scale) if d.scale.nts else replace(c.scale)))
        else:
            out.append(replace(c, scale=replace(c.scale)))
    for k, d in enumerate(detected):
        if k not in used and not any(_overlap(d.bbox, c.bbox) > 0 for c in cad_views):
            out.append(d)
    return [replace(v, id=i) for i, v in enumerate(out)]


def page_to_json(data: PageData) -> str:
    """The page cache document: ``pdf_extract``'s columnar format 2 (read by ``types.page_from_json``)."""
    from dataclasses import fields

    d: dict[str, Any] = {f.name: getattr(data, f.name) for f in fields(PageData)}
    d["styles"] = {k: asdict(v) for k, v in data.styles.items()}
    for name, cls, items in (("paths", VPath, data.paths), ("segments", Segment, data.segments),
                             ("texts", TextSpan, data.texts)):
        d[name] = {f.name: [getattr(x, f.name) for x in items] for f in fields(cls)}
    d["cad_views"] = [asdict(v) for v in data.cad_views]
    d["format"] = CACHE_FORMAT
    return json.dumps(d, separators=(",", ":"))


# ============================================================================ internals

def _report(progress: Optional[ProgressFn], fraction: float, message: str) -> None:
    if progress is not None:
        progress(fraction, message)


def _stub(data: PageData) -> PageData:
    return replace(data, styles={}, paths=[], segments=[], texts=[], layers=[])


def _write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _center_in(b: BBox, box: BBox) -> bool:
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return box[0] <= cx <= box[2] and box[1] <= cy <= box[3]


def _overlap(a: BBox, b: BBox) -> float:
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def _clip_box(a: BBox, to: BBox) -> BBox:
    x0, y0, x1, y1 = max(a[0], to[0]), max(a[1], to[1]), min(a[2], to[2]), min(a[3], to[3])
    return (x0, y0, x1, y1) if x0 < x1 and y0 < y1 else tuple(to)  # type: ignore[return-value]


def _r(v: float) -> float:
    return round(float(v), 3)


def _fmt(v: float) -> str:
    s = f"{round(v, 2):.2f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def _hex(rgb: Sequence[int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(*(max(0, min(255, int(c))) for c in rgb[:3]))


# --------------------------------------------------------------------------- pens

@dataclass(frozen=True)
class _Pen:
    """Resolved plot properties of one entity (what a plot of it looks like)."""

    layer: str
    color: str  # '#rrggbb'
    lw_mm: float  # plotted lineweight; 0 = hairline
    pattern: tuple[float, ...] = ()  # dash, gap, dash, gap... in the entity's drawing units (scaled)
    const_width: float = 0.0  # polyline width in drawing units (0 = use the lineweight)


@dataclass
class _Inherit:
    """What a block's entities inherit from the INSERT (BYBLOCK / layer 0)."""

    layer: str
    aci: int
    true_color: Optional[int]
    lineweight: int
    linetype: str


@dataclass
class _Geom:
    """Flattened linework + text of one space, in that space's coordinates (model or paper)."""

    pens: list[_Pen] = field(default_factory=list)
    pen_ids: dict[_Pen, int] = field(default_factory=dict)
    # one row per segment
    x1: list[float] = field(default_factory=list)
    y1: list[float] = field(default_factory=list)
    x2: list[float] = field(default_factory=list)
    y2: list[float] = field(default_factory=list)
    curve: list[bool] = field(default_factory=list)
    seg_path: list[int] = field(default_factory=list)
    # one row per path (entity / sub-entity)
    path_pen: list[int] = field(default_factory=list)
    path_fill: list[Optional[str]] = field(default_factory=list)
    path_closed: list[bool] = field(default_factory=list)
    path_curves: list[int] = field(default_factory=list)
    # text: (string, corners BL BR TR TL (4x2), cap vector (2,), font, layer)
    texts: list[tuple[str, np.ndarray, tuple[float, float], str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    arrays: Optional[dict[str, np.ndarray]] = None

    def pen(self, p: _Pen) -> int:
        k = self.pen_ids.get(p)
        if k is None:
            k = self.pen_ids[p] = len(self.pens)
            self.pens.append(p)
        return k

    def add_path(self, pen: int, pts_list: list[tuple[np.ndarray, np.ndarray]], closed: bool,
                 fill: Optional[str], n_curves: int) -> None:
        pid = len(self.path_pen)
        added = 0
        for pts, curve in pts_list:
            if len(pts) < 2:
                continue
            a, b = pts[:-1], pts[1:]
            keep = np.isfinite(a).all(axis=1) & np.isfinite(b).all(axis=1) & (np.abs(b - a).sum(axis=1) > 1e-12)
            if not keep.any():
                continue
            a, b, c = a[keep], b[keep], curve[keep]
            self.x1.extend(a[:, 0].tolist())
            self.y1.extend(a[:, 1].tolist())
            self.x2.extend(b[:, 0].tolist())
            self.y2.extend(b[:, 1].tolist())
            self.curve.extend(c.tolist())
            self.seg_path.extend([pid] * len(a))
            added += len(a)
        if not added:
            return
        self.path_pen.append(pen)
        self.path_fill.append(fill)
        self.path_closed.append(closed)
        self.path_curves.append(n_curves)
        self.arrays = None

    def np(self) -> dict[str, np.ndarray]:
        if self.arrays is None:
            self.arrays = {
                "a": np.column_stack([np.asarray(self.x1, float), np.asarray(self.y1, float)]).reshape(-1, 2),
                "b": np.column_stack([np.asarray(self.x2, float), np.asarray(self.y2, float)]).reshape(-1, 2),
                "curve": np.asarray(self.curve, bool),
                "path": np.asarray(self.seg_path, np.int64),
            }
        return self.arrays

    def extents(self) -> Optional[tuple[float, float, float, float]]:
        """Robust content extents (ignores a few stray far-away entities)."""
        arr = self.np()
        pts = np.concatenate([arr["a"], arr["b"]] + [t[1] for t in self.texts]) if (len(arr["a"]) or self.texts) \
            else np.zeros((0, 2))
        if not len(pts):
            return None
        if len(pts) > 200:
            lo = np.quantile(pts, 0.002, axis=0)
            hi = np.quantile(pts, 0.998, axis=0)
            span = hi - lo
            lo2 = np.maximum(pts.min(axis=0), lo - 0.05 * span)
            hi2 = np.minimum(pts.max(axis=0), hi + 0.05 * span)
            return float(lo2[0]), float(lo2[1]), float(hi2[0]), float(hi2[1])
        return float(pts[:, 0].min()), float(pts[:, 1].min()), float(pts[:, 0].max()), float(pts[:, 1].max())


# --------------------------------------------------------------------------- sheets

@dataclass
class _ViewportPlan:
    to_paper: np.ndarray  # 3x3 affine model -> paper
    clip: np.ndarray  # polygon in paper units (N,2)
    rect: tuple[float, float, float, float]  # paper rect x0,y0,x1,y1
    scale: float  # paper units per model unit
    frozen: frozenset[str]
    handle: str


@dataclass
class _SheetPlan:
    name: str
    kind: str  # "layout" | "model"
    layout_name: str
    paper_to_display: np.ndarray  # 3x3 affine
    pt_per_paper_unit: float  # display points per paper (or model, for model sheets) unit
    width: float
    height: float
    viewports: list[_ViewportPlan] = field(default_factory=list)
    model_scale_pts: float = 0.0  # model sheets: display points per model unit
    warnings: list[str] = field(default_factory=list)
    render_limits: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)  # x0, y0, x1, y1 in layout units


def _affine(sx: float, sy: float, tx: float, ty: float) -> np.ndarray:
    return np.array([[sx, 0.0, tx], [0.0, sy, ty], [0.0, 0.0, 1.0]])


def _apply(m: np.ndarray, pts: np.ndarray) -> np.ndarray:
    return pts @ m[:2, :2].T + m[:2, 2]


class _Reader:
    """Plans the sheets of one document and builds their PageData."""

    def __init__(self, doc: Any) -> None:
        self.doc = doc
        h = doc.header
        self.insunits = int(h.get("$INSUNITS", 0) or 0)
        self.metric = int(h.get("$MEASUREMENT", 0) or 0) == 1
        self.ltscale = float(h.get("$LTSCALE", 1.0) or 1.0)
        self.psltscale = int(h.get("$PSLTSCALE", 1) or 0) == 1
        lwd = h.get("$LWDEFAULT", 25)
        self.lw_default = (float(lwd) / 100.0) if lwd is not None and float(lwd) >= 0 else 0.25
        self.doc_warnings: list[str] = []
        self._layers: dict[str, Any] = {}
        self._linetypes: dict[str, tuple[float, ...]] = {}
        self._fonts: dict[str, Any] = {}
        self._model: Optional[_Geom] = None
        self._model_tol = 0.0
        self._paper: dict[str, _Geom] = {}

    # ------------------------------------------------------------------ units
    def ft_per_model_unit(self) -> float:
        if self.insunits in _FT_PER_UNIT:
            return _FT_PER_UNIT[self.insunits]
        unit = "millimeters" if self.metric else "inches"
        msg = WARN_UNITLESS.format(unit=unit)
        if msg not in self.doc_warnings:
            self.doc_warnings.append(msg)
        return _FT_PER_UNIT[4] if self.metric else _FT_PER_UNIT[1]

    # ------------------------------------------------------------------ planning
    def plan_sheets(self) -> list[_SheetPlan]:
        plans: list[_SheetPlan] = []
        for name in self.doc.layouts.names_in_taborder():
            if name.lower() == "model":
                continue
            try:
                plan = self._plan_layout(self.doc.layouts.get(name))
            except Exception:  # noqa: BLE001 - one odd layout must not lose the others
                log.warning("Layout %r could not be planned", name, exc_info=True)
                plan = None
            if plan is not None:
                plans.append(plan)
        if not plans:
            model = self._plan_model()
            if model is not None:
                plans.append(model)
        return plans

    def _content_viewports(self, layout: Any) -> list[Any]:
        out = []
        for vp in layout.query("VIEWPORT"):
            if int(vp.dxf.get("id", 2) or 2) == 1 or int(vp.dxf.get("status", 1) or 0) == 0:
                continue
            if float(vp.dxf.get("width", 0) or 0) <= 0 or float(vp.dxf.get("height", 0) or 0) <= 0:
                continue
            if float(vp.dxf.get("view_height", 0) or 0) <= 0:
                continue
            out.append(vp)
        return out

    def _plan_layout(self, layout: Any) -> Optional[_SheetPlan]:
        vps = self._content_viewports(layout)
        if not vps:
            return None
        dxf_layout = layout.dxf_layout
        # Paper units: the plot settings' inches / mm, checked against the sheet's own extent.
        # Paper space is plotted 1:1 (1 unit = 1 inch or 1 mm); the layout's stored plot
        # scale is unreliable across exporters and is not used.
        units_mm = int(dxf_layout.dxf.get("plot_paper_units", 0) or 0) == 1
        plot_scale = 1.0
        paper = self._paper_geom(layout)
        ext = self._layout_extents(layout, vps, paper)
        if ext is None:
            return None
        span = max(ext[2] - ext[0], ext[3] - ext[1])
        if units_mm and span < 100:
            units_mm = False  # a 36 x 24 "mm" sheet is an inch sheet with unset plot units
        elif not units_mm and span > 200:
            units_mm = True
        k = (_PT_PER_MM if units_mm else _PT_PER_INCH) * plot_scale
        x0, y0, x1, y1 = self._sheet_bounds(layout, ext, units_mm, plot_scale)
        width, height = (x1 - x0) * k, (y1 - y0) * k
        to_display = _affine(k, -k, -x0 * k, y1 * k)
        plan = _SheetPlan(name=str(layout.name), kind="layout", layout_name=str(layout.name),
                          paper_to_display=to_display, pt_per_paper_unit=k, width=width, height=height,
                          render_limits=(x0, y0, x1, y1))
        for vp in vps:
            vplan = self._plan_viewport(vp, plan)
            if vplan is not None:
                plan.viewports.append(vplan)
        return plan

    def _sheet_bounds(self, layout: Any, ext: tuple[float, float, float, float], units_mm: bool,
                      plot_scale: float) -> tuple[float, float, float, float]:
        """The paper sheet in layout units: limits / paper size when they hold the content."""
        def holds(b: tuple[float, float, float, float]) -> bool:
            w, h = max(ext[2] - ext[0], 1e-9), max(ext[3] - ext[1], 1e-9)
            tol = 0.02 * max(w, h)
            return (b[2] - b[0] > 0 and b[3] - b[1] > 0 and b[0] <= ext[0] + tol and b[1] <= ext[1] + tol
                    and b[2] >= ext[2] - tol and b[3] >= ext[3] - tol
                    and (b[2] - b[0]) <= 6.0 * w and (b[3] - b[1]) <= 6.0 * h)

        dl = layout.dxf_layout.dxf
        try:
            lim = (float(dl.limmin[0]), float(dl.limmin[1]), float(dl.limmax[0]), float(dl.limmax[1]))
            if holds(lim):
                return lim
        except Exception:  # noqa: BLE001
            pass
        try:
            pw, ph = float(dl.get("paper_width", 0) or 0), float(dl.get("paper_height", 0) or 0)
            if int(dl.get("plot_rotation", 0) or 0) in (1, 3):
                pw, ph = ph, pw
            if pw > 0 and ph > 0:
                f = (1.0 if units_mm else 1 / 25.4) / plot_scale
                pw, ph = pw * f, ph * f
                for origin in ((0.0, 0.0), (ext[0], ext[1])):
                    cand = (origin[0], origin[1], origin[0] + pw, origin[1] + ph)
                    if holds(cand):
                        return cand
        except Exception:  # noqa: BLE001
            pass
        w, h = ext[2] - ext[0], ext[3] - ext[1]
        m = 0.02 * max(w, h)
        return ext[0] - m, ext[1] - m, ext[2] + m, ext[3] + m

    def _layout_extents(self, layout: Any, vps: list[Any], paper: _Geom) -> Optional[tuple[float, ...]]:
        boxes = []
        ext = paper.extents()
        if ext is not None:
            boxes.append(ext)
        for vp in vps:
            c = vp.dxf.center
            w2, h2 = float(vp.dxf.width) / 2, float(vp.dxf.height) / 2
            boxes.append((c[0] - w2, c[1] - h2, c[0] + w2, c[1] + h2))
        if not boxes:
            return None
        b = np.asarray(boxes, float)
        return float(b[:, 0].min()), float(b[:, 1].min()), float(b[:, 2].max()), float(b[:, 3].max())

    def _plan_viewport(self, vp: Any, plan: _SheetPlan) -> Optional[_ViewportPlan]:
        try:
            if not vp.is_top_view:
                if WARN_3D_VIEW not in plan.warnings:
                    plan.warnings.append(WARN_3D_VIEW)
                return None
            m = vp.get_transformation_matrix()
        except Exception:  # noqa: BLE001
            log.warning("Viewport %s: unsupported view", vp.dxf.handle, exc_info=True)
            return None
        rows = [m.get_row(i) for i in range(4)]
        to_paper = np.array([[rows[0][0], rows[1][0], rows[3][0]],
                             [rows[0][1], rows[1][1], rows[3][1]],
                             [0.0, 0.0, 1.0]])
        scale = float(vp.get_scale())
        if not (scale > 0 and math.isfinite(scale)):
            return None
        corners = np.array([(p.x, p.y) for p in vp.clipping_rect_corners()], float)
        rect = (float(corners[:, 0].min()), float(corners[:, 1].min()),
                float(corners[:, 0].max()), float(corners[:, 1].max()))
        clip = corners
        try:
            if vp.has_extended_clipping_path:
                from ezdxf import path as ezpath

                boundary = self.doc.entitydb.get(vp.dxf.clipping_boundary_handle)
                if boundary is not None:
                    pts = np.array([(v.x, v.y) for v in ezpath.make_path(boundary).flattening(0.01)], float)
                    if len(pts) >= 3:
                        clip = pts
        except Exception:  # noqa: BLE001
            log.warning("Viewport %s: clip boundary unreadable; using its rectangle", vp.dxf.handle,
                        exc_info=True)
        try:
            frozen = frozenset(str(n).upper() for n in vp.frozen_layers)
        except Exception:  # noqa: BLE001
            frozen = frozenset()
        return _ViewportPlan(to_paper=to_paper, clip=clip, rect=rect, scale=scale, frozen=frozen,
                             handle=str(vp.dxf.handle))

    def _plan_model(self) -> Optional[_SheetPlan]:
        model = self.model_geom(tol=None)
        ext = model.extents()
        if ext is None:
            return None
        w_units, h_units = max(ext[2] - ext[0], 1e-9), max(ext[3] - ext[1], 1e-9)
        ft = self.ft_per_model_unit()
        landscape = w_units >= h_units
        sheets = _METRIC_SHEETS if self.metric and self.insunits in (4, 5, 6, 0) else _IMPERIAL_SHEETS
        choice = None
        for label, sw, sh in sheets:
            if not landscape:
                sw, sh = sh, sw
                label = label.replace(f"({int(sh)}x{int(sw)})", f"({int(sw)}x{int(sh)})")
            avail_w, avail_h = sw - 2 * _SHEET_MARGIN_IN, sh - 2 * _SHEET_MARGIN_IN
            for in_per_ft in self._model_scales():
                ppu = in_per_ft * _PT_PER_INCH * ft  # display points per model unit
                if w_units * ppu <= avail_w * _PT_PER_INCH and h_units * ppu <= avail_h * _PT_PER_INCH:
                    choice = (label, sw, sh, ppu)
                    break
            if choice:
                break
        if choice is None:  # bigger than an ARCH E at the smallest scale: fit exactly
            label, sw, sh = sheets[-1] if landscape else (sheets[-1][0], sheets[-1][2], sheets[-1][1])
            ppu = min((sw - 2 * _SHEET_MARGIN_IN) * _PT_PER_INCH / w_units,
                      (sh - 2 * _SHEET_MARGIN_IN) * _PT_PER_INCH / h_units)
            choice = (label, sw, sh, ppu)
        label, sw, sh, ppu = choice
        width, height = sw * _PT_PER_INCH, sh * _PT_PER_INCH
        cx, cy = (ext[0] + ext[2]) / 2, (ext[1] + ext[3]) / 2
        # model point (cx, cy) at the sheet centre; y flips
        tx, ty = width / 2 - cx * ppu, height / 2 + cy * ppu
        to_display = _affine(ppu, -ppu, tx, ty)
        x0, x1 = cx - width / 2 / ppu, cx + width / 2 / ppu
        y0, y1 = cy - height / 2 / ppu, cy + height / 2 / ppu
        from .scale_views import describe_scale

        plan = _SheetPlan(name="Model", kind="model", layout_name="Model", paper_to_display=to_display,
                          pt_per_paper_unit=ppu, width=width, height=height, model_scale_pts=ppu,
                          render_limits=(x0, y0, x1, y1))
        plan.warnings.append(WARN_MODEL_FIT.format(sheet=label, scale=describe_scale(ppu / ft)))
        return plan

    def _model_scales(self) -> tuple[float, ...]:
        if self.metric and self.insunits in (4, 5, 6, 0):
            # 1:N in paper inches per real foot
            return tuple(12.0 / n for n in _METRIC_RATIOS)
        return _ARCH_SCALES + tuple(s for s in _ENG_SCALES if s < _ARCH_SCALES[-1])

    # ------------------------------------------------------------------ geometry
    def model_geom(self, tol: Optional[float]) -> _Geom:
        """Model space flattened once (tolerance in model units; None = coarse, for extents)."""
        if self._model is None or (tol is not None and tol < self._model_tol * 0.999):
            t = tol if tol is not None else self._coarse_tol()
            g = _Geom()
            _Walker(self, g, t).walk(self.doc.modelspace(), np.eye(3), None, 0, frozenset())
            self._model, self._model_tol = g, t
        return self._model

    def _coarse_tol(self) -> float:
        # 1/200 inch at 1/4" scale ~ the flattening tolerance of a typical plan, in model units
        ft = self.ft_per_model_unit()
        return FLATTEN_TOL_PT / (0.25 * _PT_PER_INCH * ft) if ft else 0.01

    def _paper_geom(self, layout: Any) -> _Geom:
        key = str(layout.name)
        if key not in self._paper:
            g = _Geom()
            # paper units are inches or mm: flatten finely enough for either
            _Walker(self, g, FLATTEN_TOL_PT / _PT_PER_MM * 0.5).walk(layout, np.eye(3), None, 0, frozenset(),
                                                                     skip_viewports=False)
            self._paper[key] = g
        return self._paper[key]

    def page(self, plan: _SheetPlan, index: int) -> PageData:
        b = _PageBuilder(plan.width, plan.height)
        warnings = list(plan.warnings)
        ft = self.ft_per_model_unit()
        cad_views: list[View] = []
        if plan.kind == "layout":
            layout = self.doc.layouts.get(plan.layout_name)
            if plan.viewports:
                max_ppu = max(vp.scale * plan.pt_per_paper_unit for vp in plan.viewports)
                model = self.model_geom(FLATTEN_TOL_PT / max_ppu)
            else:
                model = None
            for vp in plan.viewports:
                to_display = plan.paper_to_display @ vp.to_paper
                clip = _apply(plan.paper_to_display, vp.clip)
                dash_scale = plan.pt_per_paper_unit if self.psltscale else plan.pt_per_paper_unit * vp.scale
                b.add(model, to_display, clip, dash_scale, vp.frozen)
                r = vp.rect
                bb = _apply(plan.paper_to_display, np.array([(r[0], r[1]), (r[2], r[3])]))
                bbox = (_r(bb[:, 0].min()), _r(bb[:, 1].min()), _r(bb[:, 0].max()), _r(bb[:, 1].max()))
                ppf = vp.scale * plan.pt_per_paper_unit / ft
                cad_views.append(_cad_view(len(cad_views), bbox, ppf))
            paper = self._paper_geom(layout)
            b.add(paper, plan.paper_to_display, None, plan.pt_per_paper_unit, frozenset())
            found = [*(model.warnings if model is not None else []), *paper.warnings]
        else:
            model = self.model_geom(FLATTEN_TOL_PT / plan.model_scale_pts)
            b.add(model, plan.paper_to_display, b.sheet_rect(), plan.model_scale_pts, frozenset())
            ppf = plan.model_scale_pts / ft
            cad_views.append(_cad_view(0, (0.0, 0.0, _r(plan.width), _r(plan.height)), ppf))
            found = list(model.warnings)
        warnings += [w for w in [*self.doc_warnings, *found] if w not in warnings]
        page = b.build(index, warnings)
        page.cad_views = cad_views
        return page

    # ------------------------------------------------------------------ properties
    def layer(self, name: str) -> Any:
        key = name.upper()
        if key not in self._layers:
            try:
                self._layers[key] = self.doc.layers.get(name)
            except Exception:  # noqa: BLE001
                self._layers[key] = None
        return self._layers[key]

    def layer_visible(self, name: str) -> bool:
        lay = self.layer(name)
        if lay is None:
            return True
        try:
            if lay.is_off() or lay.is_frozen():
                return False
            if int(lay.dxf.get("plot", 1)) == 0:
                return False
        except Exception:  # noqa: BLE001
            return True
        return not name.upper().startswith("DEFPOINTS")

    def linetype_pattern(self, name: str) -> tuple[float, ...]:
        key = name.upper()
        if key not in self._linetypes:
            pattern: tuple[float, ...] = ()
            if key not in ("CONTINUOUS", "BYLAYER", "BYBLOCK", ""):
                try:
                    lt = self.doc.linetypes.get(name)
                    if lt is not None:
                        pattern = tuple(abs(float(v)) for v in lt.simplified_line_pattern())
                except Exception:  # noqa: BLE001
                    pattern = ()
            if len(pattern) < 2 or sum(pattern) <= 0:
                pattern = ()
            self._linetypes[key] = pattern
        return self._linetypes[key]

    def font(self, style_name: str) -> Any:
        from ezdxf.fonts import fonts

        key = (style_name or "STANDARD").upper()
        if key not in self._fonts:
            font_file = "arial.ttf"
            try:
                st = self.doc.styles.get(style_name)
                if st is not None and st.dxf.get("font"):
                    font_file = str(st.dxf.font)
            except Exception:  # noqa: BLE001
                pass
            try:
                self._fonts[key] = (fonts.make_font(font_file, 1.0), Path(font_file).stem or "CAD")
            except Exception:  # noqa: BLE001
                self._fonts[key] = (fonts.make_font("arial.ttf", 1.0), "CAD")
        return self._fonts[key]


def _cad_view(i: int, bbox: BBox, ppf: float) -> View:
    from .scale_views import describe_scale

    return View(id=i, bbox=bbox, title=None, number=None, kind="plan",
                scale=ScaleInfo(pts_per_ft=round(float(ppf), 6), text=describe_scale(ppf), source="text",
                                confidence=1.0))


# --------------------------------------------------------------------------- walker

_ALIGN_CORNERS = {  # MTEXT attachment point -> (horizontal 0/0.5/1, vertical top/middle/bottom)
    1: (0.0, "top"), 2: (0.5, "top"), 3: (1.0, "top"), 4: (0.0, "middle"), 5: (0.5, "middle"),
    6: (1.0, "middle"), 7: (0.0, "bottom"), 8: (0.5, "bottom"), 9: (1.0, "bottom"),
}
_SKIP_TYPES = frozenset({
    "POINT", "IMAGE", "WIPEOUT", "OLE2FRAME", "OLEFRAME", "PDFUNDERLAY", "DWFUNDERLAY", "DGNUNDERLAY",
    "UNDERLAY", "3DSOLID", "BODY", "REGION", "SURFACE", "EXTRUDEDSURFACE", "LOFTEDSURFACE",
    "REVOLVEDSURFACE", "SWEPTSURFACE", "PLANESURFACE", "NURBSURFACE", "MESH", "RAY", "XLINE",
    "ACAD_PROXY_ENTITY", "LIGHT", "SUN", "ATTDEF", "SECTION", "TOLERANCE", "MPOLYGON", "SHAPE",
})
_IMAGE_TYPES = frozenset({"IMAGE", "PDFUNDERLAY", "DWFUNDERLAY", "DGNUNDERLAY", "UNDERLAY"})
_PATH_TYPES = frozenset({"LINE", "LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE", "ELLIPSE", "SPLINE", "HELIX"})
_FILL_TYPES = frozenset({"SOLID", "TRACE", "3DFACE"})
_VIRTUAL_TYPES = frozenset({"DIMENSION", "ARC_DIMENSION", "LARGE_RADIAL_DIMENSION", "LEADER", "MLEADER",
                            "MULTILEADER", "MLINE", "ACAD_TABLE"})


class _Walker:
    """Flattens a layout / block (recursively) into a ``_Geom`` with resolved pens."""

    def __init__(self, reader: _Reader, geom: _Geom, tol: float) -> None:
        self.r = reader
        self.g = geom
        self.tol = max(float(tol), 1e-9)
        self.ltscale = reader.ltscale

    # m: 3x3 affine from the walked entities' coordinates into the geom's space
    def walk(self, entities: Iterable[Any], m: np.ndarray, inherit: Optional[_Inherit], depth: int,
             stack: frozenset[str], *, skip_viewports: bool = True) -> None:
        for e in entities:
            try:
                self._entity(e, m, inherit, depth, stack, skip_viewports)
            except Exception:  # noqa: BLE001 - a broken entity must not lose the sheet
                log.debug("Skipping unreadable %s", getattr(e, "dxftype", lambda: "?")(), exc_info=True)

    def _entity(self, e: Any, m: np.ndarray, inherit: Optional[_Inherit], depth: int,
                stack: frozenset[str], skip_viewports: bool) -> None:
        t = e.dxftype()
        if t in _SKIP_TYPES:
            if t in _IMAGE_TYPES:
                self._warn(WARN_IMAGES)
            return
        if int(e.dxf.get("invisible", 0) or 0):
            return
        layer = self._layer_of(e, inherit)
        if t == "VIEWPORT":
            if skip_viewports or int(e.dxf.get("id", 2) or 2) == 1:
                return
            if not self.r.layer_visible(layer):
                return
            pen = self._pen(e, layer, inherit)
            c = e.dxf.center
            w2, h2 = float(e.dxf.width) / 2, float(e.dxf.height) / 2
            pts = np.array([(c[0] - w2, c[1] - h2), (c[0] + w2, c[1] - h2), (c[0] + w2, c[1] + h2),
                            (c[0] - w2, c[1] + h2), (c[0] - w2, c[1] - h2)], float)
            self.g.add_path(self.g.pen(pen), [(_apply(m, pts), np.zeros(4, bool))], True, None, 0)
            return
        if t == "INSERT":
            self._insert(e, m, inherit, depth, stack, layer)
            return
        if not self.r.layer_visible(layer):
            return
        if t in ("TEXT", "ATTRIB"):
            self._text(e, m, layer)
        elif t == "MTEXT":
            self._mtext(e, m, layer)
        elif t in _PATH_TYPES:
            self._path(e, m, self._pen(e, layer, inherit))
        elif t in _FILL_TYPES:
            self._fill_entity(e, m, self._pen(e, layer, inherit))
        elif t == "HATCH":
            if int(e.dxf.get("solid_fill", 0) or 0):
                self._hatch(e, m, self._pen(e, layer, inherit))
        elif t in _VIRTUAL_TYPES or hasattr(e, "virtual_entities"):
            if depth >= MAX_BLOCK_DEPTH:
                return
            sub = self._inherit(e, layer, inherit)
            self.walk(list(e.virtual_entities()), m, sub, depth + 1, stack)

    # ---------------------------------------------------------------- properties
    def _layer_of(self, e: Any, inherit: Optional[_Inherit]) -> str:
        name = str(e.dxf.get("layer", "0") or "0")
        if name == "0" and inherit is not None:
            return inherit.layer
        return name

    def _inherit(self, e: Any, layer: str, parent: Optional[_Inherit]) -> _Inherit:
        aci = int(e.dxf.get("color", 256))
        tc = e.dxf.get("true_color", None)
        lw = int(e.dxf.get("lineweight", -1))
        lt = str(e.dxf.get("linetype", "BYLAYER") or "BYLAYER")
        if parent is not None:
            if aci == 0:
                aci, tc = parent.aci, parent.true_color
            if lw == -2:
                lw = parent.lineweight
            if lt.upper() == "BYBLOCK":
                lt = parent.linetype
        if aci == 256 or (aci == 0 and parent is None):
            aci, tc = self._layer_color(layer)
        if lw == -1 or (lw == -2 and parent is None):
            lw = self._layer_lw(layer)
        if lt.upper() == "BYLAYER" or (lt.upper() == "BYBLOCK" and parent is None):
            lt = self._layer_lt(layer)
        return _Inherit(layer=layer, aci=aci, true_color=tc, lineweight=lw, linetype=lt)

    def _layer_color(self, layer: str) -> tuple[int, Optional[int]]:
        lay = self.r.layer(layer)
        if lay is None:
            return 7, None
        return abs(int(lay.dxf.get("color", 7) or 7)), lay.dxf.get("true_color", None)

    def _layer_lw(self, layer: str) -> int:
        lay = self.r.layer(layer)
        return int(lay.dxf.get("lineweight", -3)) if lay is not None else -3

    def _layer_lt(self, layer: str) -> str:
        lay = self.r.layer(layer)
        return str(lay.dxf.get("linetype", "Continuous") or "Continuous") if lay is not None else "Continuous"

    def _pen(self, e: Any, layer: str, inherit: Optional[_Inherit]) -> _Pen:
        p = self._inherit(e, layer, inherit)
        if p.true_color is not None:
            from ezdxf import colors

            color = _hex(colors.int2rgb(int(p.true_color)))
        else:
            color = _aci_hex(p.aci)
        lw = p.lineweight
        lw_mm = self.r.lw_default if lw < 0 else lw / 100.0
        pattern = self.r.linetype_pattern(p.linetype)
        if pattern:
            s = self.ltscale * float(e.dxf.get("ltscale", 1.0) or 1.0)
            pattern = tuple(v * s for v in pattern)
        cw = 0.0
        if e.dxftype() == "LWPOLYLINE":
            cw = float(e.dxf.get("const_width", 0.0) or 0.0)
        return _Pen(layer=layer.replace("|", "/"), color=color, lw_mm=lw_mm, pattern=pattern, const_width=cw)

    # ---------------------------------------------------------------- inserts
    def _insert(self, e: Any, m: np.ndarray, inherit: Optional[_Inherit], depth: int,
                stack: frozenset[str], layer: str) -> None:
        if depth >= MAX_BLOCK_DEPTH:
            return
        lay = self.r.layer(layer)
        if lay is not None and lay.is_frozen():
            return
        name = str(e.dxf.name)
        block = self.r.doc.blocks.get(name)
        sub = self._inherit(e, layer, inherit)
        if block is None:
            return
        if block.block_record.is_xref:
            self._warn(WARN_XREF)
            return
        if name.upper() in stack:
            return
        inserts = list(e.multi_insert()) if int(e.dxf.get("row_count", 1) or 1) * int(
            e.dxf.get("column_count", 1) or 1) > 1 else [e]
        for ins in inserts:
            mm = m @ _m44_to_affine(ins.matrix44())
            self.walk(block, mm, sub, depth + 1, stack | {name.upper()})
        # attributes live in the parent's coordinates (only on the real insert)
        layer_visible = self.r.layer_visible
        for a in e.attribs:
            try:
                if int(a.dxf.get("invisible", 0) or 0) or a.is_invisible:
                    continue
            except Exception:  # noqa: BLE001
                pass
            a_layer = self._layer_of(a, sub)
            if layer_visible(a_layer):
                self._text(a, m, a_layer)

    # ---------------------------------------------------------------- linework
    def _path(self, e: Any, m: np.ndarray, pen: _Pen) -> None:
        if e.dxftype() == "LINE":
            s, t = e.dxf.start, e.dxf.end
            pts = _apply(m, np.array([(s[0], s[1]), (t[0], t[1])], float))
            self.g.add_path(self.g.pen(pen), [(pts, np.zeros(1, bool))], False, None, 0)
            return
        from ezdxf import path as ezpath

        p = ezpath.make_path(e)
        closed = _is_closed(e)
        self._add_ezpath(p, m, pen, closed, None)

    def _fill_entity(self, e: Any, m: np.ndarray, pen: _Pen) -> None:
        from ezdxf import path as ezpath

        self._add_ezpath(ezpath.make_path(e), m, pen, True, pen.color)

    def _hatch(self, e: Any, m: np.ndarray, pen: _Pen) -> None:
        from ezdxf import path as ezpath

        for p in ezpath.from_hatch(e):
            self._add_ezpath(p, m, pen, True, pen.color)

    def _add_ezpath(self, p: Any, m: np.ndarray, pen: _Pen, closed: bool, fill: Optional[str]) -> None:
        from ezdxf.math import Bezier3P, Bezier4P
        from ezdxf.path import Command

        parts: list[tuple[np.ndarray, np.ndarray]] = []
        n_curves = 0
        subs = p.sub_paths() if p.has_sub_paths else [p]
        for sp in subs:
            pts: list[tuple[float, float]] = [(sp.start.x, sp.start.y)]
            flags: list[bool] = []
            cur = sp.start
            for cmd in sp.commands():
                if cmd.type == Command.LINE_TO:
                    pts.append((cmd.end.x, cmd.end.y))
                    flags.append(False)
                elif cmd.type == Command.CURVE3_TO:
                    n_curves += 1
                    for v in Bezier3P((cur, cmd.ctrl, cmd.end)).flattening(self.tol, 4)[1:]:
                        pts.append((v.x, v.y))
                        flags.append(True)
                elif cmd.type == Command.CURVE4_TO:
                    n_curves += 1
                    for v in Bezier4P((cur, cmd.ctrl1, cmd.ctrl2, cmd.end)).flattening(self.tol, 4)[1:]:
                        pts.append((v.x, v.y))
                        flags.append(True)
                elif cmd.type == Command.MOVE_TO:
                    if len(pts) > 1:
                        parts.append((_apply(m, np.asarray(pts, float)), np.asarray(flags, bool)))
                    pts, flags = [(cmd.end.x, cmd.end.y)], []
                cur = cmd.end
            if len(pts) > 1:
                parts.append((_apply(m, np.asarray(pts, float)), np.asarray(flags, bool)))
        if pen.const_width > 0:
            lin = math.sqrt(abs(np.linalg.det(m[:2, :2])))
            pen = replace(pen, const_width=pen.const_width * lin)
        self.g.add_path(self.g.pen(pen), parts, closed, fill, n_curves)

    # ---------------------------------------------------------------- text
    def _text(self, e: Any, m: np.ndarray, layer: str) -> None:
        from ezdxf import disassemble

        text = e.plain_text().strip() if hasattr(e, "plain_text") else ""
        if not text:
            return
        corners = np.array([(v.x, v.y) for v in disassemble.make_primitive(e).vertices()][:4], float)
        if corners.shape != (4, 2) or not np.isfinite(corners).all():
            return
        height = float(e.dxf.get("height", 1.0) or 1.0)
        up = corners[3] - corners[0]
        n = float(np.hypot(*up))
        cap = up / n * height if n > 0 else np.array([0.0, height])
        font = self.r.font(str(e.dxf.get("style", "Standard")))[1]
        self._add_text(text, corners, cap, m, font, layer)

    def _mtext(self, e: Any, m: np.ndarray, layer: str) -> None:
        lines = [s for s in e.plain_text(split=True)]
        if not any(s.strip() for s in lines):
            return
        h = float(e.dxf.get("char_height", 1.0) or 1.0)
        font, font_name = self.r.font(str(e.dxf.get("style", "Standard")))
        wf = 1.0
        width_limit = float(e.dxf.get("width", 0.0) or 0.0)
        wrapped: list[str] = []
        for line in lines:
            wrapped.extend(_wrap(line, lambda s: font.text_width(s) * h * wf, width_limit))
        spacing = h * 5.0 / 3.0 * float(e.dxf.get("line_spacing_factor", 1.0) or 1.0)
        n = len(wrapped)
        hx, vpos = _ALIGN_CORNERS.get(int(e.dxf.get("attachment_point", 1) or 1), (0.0, "top"))
        total = h + (n - 1) * spacing
        first_base = -h if vpos == "top" else (total / 2 - h if vpos == "middle" else (n - 1) * spacing)
        d = e.get_text_direction()
        ux = np.array([d.x, d.y], float)
        ln = float(np.hypot(*ux))
        ux = ux / ln if ln > 0 else np.array([1.0, 0.0])
        uy = np.array([-ux[1], ux[0]])
        ins = e.dxf.insert
        origin = np.array([ins[0], ins[1]], float)
        desc = 0.28 * h
        for i, line in enumerate(wrapped):
            s = line.strip()
            if not s:
                continue
            w = font.text_width(line) * h * wf
            lead = len(line) - len(line.lstrip())
            x0 = -hx * w + (font.text_width(line[:lead]) * h * wf if lead else 0.0)
            w_s = font.text_width(s) * h * wf
            base = first_base - i * spacing
            bl = origin + ux * x0 + uy * (base - desc)
            corners = np.array([bl, bl + ux * w_s, bl + ux * w_s + uy * (h + desc), bl + uy * (h + desc)])
            self._add_text(s, corners, uy * h, m, font_name, layer)

    def _add_text(self, text: str, corners: np.ndarray, cap: np.ndarray, m: np.ndarray, font: str,
                  layer: str) -> None:
        c = _apply(m, corners)
        capv = m[:2, :2] @ cap
        self.g.texts.append((text, c, (float(capv[0]), float(capv[1])), font, layer.replace("|", "/")))

    def _warn(self, message: str) -> None:
        if message not in self.g.warnings:
            self.g.warnings.append(message)


def _m44_to_affine(m: Any) -> np.ndarray:
    r0, r1, r3 = m.get_row(0), m.get_row(1), m.get_row(3)
    return np.array([[r0[0], r1[0], r3[0]], [r0[1], r1[1], r3[1]], [0.0, 0.0, 1.0]])


def _is_closed(e: Any) -> bool:
    t = e.dxftype()
    if t == "CIRCLE":
        return True
    if t == "ELLIPSE":
        return abs((float(e.dxf.end_param) - float(e.dxf.start_param)) % (2 * math.pi)) < 1e-9
    try:
        return bool(e.closed) if t in ("LWPOLYLINE", "SPLINE") else bool(e.is_closed) if t == "POLYLINE" else False
    except Exception:  # noqa: BLE001
        return False


def _aci_hex(aci: int) -> str:
    from ezdxf import colors

    if aci in (7, 0, 256, 257) or not 1 <= aci <= 255:
        return "#000000"  # white-on-black in CAD, black on paper
    return _hex(colors.aci2rgb(aci))


def _wrap(line: str, width: Callable[[str], float], limit: float) -> list[str]:
    if limit <= 0 or not line.strip() or width(line) <= limit * 1.02:
        return [line]
    out: list[str] = []
    cur = ""
    for word in line.split(" "):
        cand = f"{cur} {word}" if cur else word
        if cur and width(cand) > limit:
            out.append(cur)
            cur = word
        else:
            cur = cand
    if cur:
        out.append(cur)
    return out


# --------------------------------------------------------------------------- page builder

class _PageBuilder:
    def __init__(self, width: float, height: float) -> None:
        self.width, self.height = float(width), float(height)
        self.styles: dict[str, Style] = {}
        self.paths: list[VPath] = []
        self.segments: list[Segment] = []
        self.texts: list[TextSpan] = []
        self.layers: dict[str, None] = {}
        self.linework = 0
        self.too_complex = False
        self.too_much_text = False

    def sheet_rect(self) -> np.ndarray:
        return np.array([(0, 0), (self.width, 0), (self.width, self.height), (0, self.height)], float)

    def add(self, g: Optional[_Geom], m: np.ndarray, clip: Optional[np.ndarray], dash_scale: float,
            frozen: frozenset[str]) -> None:
        if g is None:
            return
        arr = g.np()
        lin = math.sqrt(abs(float(np.linalg.det(m[:2, :2]))))
        if len(arr["a"]) and not self.too_complex:
            a, b = _apply(m, arr["a"]), _apply(m, arr["b"])
            curve, path = arr["curve"], arr["path"]
            pens = np.asarray(g.path_pen, np.int64)[path] if len(path) else np.zeros(0, np.int64)
            if frozen:
                bad = np.array([g.pens[k].layer.upper() in frozen for k in range(len(g.pens))], bool)
                keep = ~bad[pens] if len(bad) else np.ones(len(pens), bool)
                a, b, curve, path, pens = a[keep], b[keep], curve[keep], path[keep], pens[keep]
            if clip is not None and len(a):
                a, b, idx = _clip_segments(a, b, clip)
                curve, path, pens = curve[idx], path[idx], pens[idx]
            self._emit(g, a, b, curve, path, lin, dash_scale)
        for text, corners, cap, font, layer in g.texts:
            if frozen and layer.upper() in frozen:
                continue
            if len(self.texts) >= MAX_TEXTS_PER_PAGE:
                self.too_much_text = True
                break
            self._text(text, _apply(m, corners), m[:2, :2] @ np.asarray(cap), font, clip)

    def _style(self, pen: _Pen, lin: float, dash_scale: float) -> str:
        width = pen.const_width * lin if pen.const_width > 0 else pen.lw_mm * _PT_PER_MM
        width = round(round(abs(width) / WIDTH_STEP) * WIDTH_STEP, 2)
        dashes = " ".join(_fmt(v * dash_scale) for v in pen.pattern) if pen.pattern else ""
        if dashes and sum(v * dash_scale for v in pen.pattern) <= 0:
            dashes = ""
        key = f"w{width:.2f}|{pen.color}|{dashes}|{pen.layer}"
        if key not in self.styles:
            self.styles[key] = Style(key=key, width=width, color=pen.color, dashes=dashes, layer=pen.layer)
        if pen.layer:
            self.layers.setdefault(pen.layer, None)
        return key

    def _emit(self, g: _Geom, a: np.ndarray, b: np.ndarray, curve: np.ndarray, path: np.ndarray, lin: float,
              dash_scale: float) -> None:
        if not len(a):
            return
        if len(self.segments) + len(a) > MAX_SEGMENTS_PER_PAGE:
            self.too_complex = True
            self.segments, self.paths, self.styles, self.layers = [], [], {}, {}
            return
        keep = (np.abs(b - a).sum(axis=1) > 1e-9)
        a, b, curve, path = a[keep], b[keep], curve[keep], path[keep]
        # segments stay grouped by path (in drawing order)
        order = np.argsort(path, kind="stable")
        a, b, curve, path = a[order], b[order], curve[order], path[order]
        starts = np.flatnonzero(np.r_[True, path[1:] != path[:-1]]) if len(path) else np.zeros(0, int)
        ends = np.r_[starts[1:], len(path)]
        style_cache: dict[int, str] = {}
        A, B = np.round(a, 3), np.round(b, 3)
        for s0, s1 in zip(starts.tolist(), ends.tolist()):
            pid = int(path[s0])
            pen_id = g.path_pen[pid]
            key = style_cache.get(pen_id)
            if key is None:
                key = style_cache[pen_id] = self._style(g.pens[pen_id], lin, dash_scale)
            fill = g.path_fill[pid]
            seg_style = f"fill|{fill}|{g.pens[pen_id].layer}" if fill else key
            if fill and seg_style not in self.styles:
                self.styles[seg_style] = Style(key=seg_style, width=0.0, color=fill, dashes="",
                                               layer=g.pens[pen_id].layer)
            new_id = len(self.paths)
            first = len(self.segments)
            for j in range(s0, s1):
                self.segments.append(Segment(len(self.segments), float(A[j, 0]), float(A[j, 1]), float(B[j, 0]),
                                             float(B[j, 1]), seg_style, new_id, bool(curve[j])))
            ids = list(range(first, len(self.segments)))
            xs = np.r_[A[s0:s1, 0], B[s0:s1, 0]]
            ys = np.r_[A[s0:s1, 1], B[s0:s1, 1]]
            self.paths.append(VPath(new_id, (_r(xs.min()), _r(ys.min()), _r(xs.max()), _r(ys.max())),
                                    "" if fill else key, fill, bool(g.path_closed[pid]), ids,
                                    int(g.path_curves[pid]), new_id))
            if not fill:
                self.linework += s1 - s0 if not curve[s0:s1].all() else 1

    def _text(self, text: str, c: np.ndarray, cap: np.ndarray, font: str, clip: Optional[np.ndarray]) -> None:
        center = c.mean(axis=0)
        if clip is not None and not _point_in_poly(center, clip):
            return
        d = c[1] - c[0]  # reading direction (BL -> BR), display space (y down)
        up = c[3] - c[0]
        if not np.isfinite(c).all() or float(np.hypot(*d)) <= 0:
            return
        angle = math.degrees(math.atan2(-d[1], d[0]))
        mirrored = d[0] * up[1] - d[1] * up[0] > 0  # normal text: up is 90 deg CCW on screen
        if mirrored and math.cos(math.radians(angle)) < -1e-6:
            angle += 180.0  # backwards (mirrored) glyphs: report the upright reading direction
        while angle <= -180.0:
            angle += 360.0
        while angle > 180.0:
            angle -= 360.0
        cap_pt = float(np.hypot(*cap))
        size = cap_pt / CAP_PER_EM if cap_pt > 0 else 1.0
        bbox = (_r(c[:, 0].min()), _r(c[:, 1].min()), _r(c[:, 0].max()), _r(c[:, 1].max()))
        self.texts.append(TextSpan(len(self.texts), text, bbox, _r(size), round(angle, 2), font))

    def build(self, index: int, warnings: list[str]) -> PageData:
        w = list(warnings)
        if self.too_complex:
            w.append(WARN_TOO_COMPLEX)
        if self.too_much_text:
            w.append(WARN_TOO_MUCH_TEXT)
        return PageData(index=index, width=_r(self.width), height=_r(self.height), rotation=0,
                        has_vector=self.linework >= VECTOR_MIN_LINEWORK and not self.too_complex, is_raster=False,
                        image="", image_dpi=0, thumb="", styles=self.styles, paths=self.paths,
                        segments=self.segments, texts=self.texts, layers=list(self.layers), warnings=w)


def _point_in_poly(p: np.ndarray, poly: np.ndarray) -> bool:
    x, y = float(p[0]), float(p[1])
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xi = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < xi:
                inside = not inside
    return inside


def _is_axis_rect(poly: np.ndarray) -> Optional[tuple[float, float, float, float]]:
    if len(poly) == 5 and np.allclose(poly[0], poly[-1]):
        poly = poly[:4]
    if len(poly) != 4:
        return None
    xs, ys = np.unique(np.round(poly[:, 0], 6)), np.unique(np.round(poly[:, 1], 6))
    if len(xs) == 2 and len(ys) == 2:
        return float(xs[0]), float(ys[0]), float(xs[1]), float(ys[1])
    return None


def _clip_segments(a: np.ndarray, b: np.ndarray, clip: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Clip segments to a polygon; returns the kept pieces and the index of their source segment."""
    rect = _is_axis_rect(clip)
    if rect is not None:
        return _clip_rect(a, b, rect)
    import shapely

    poly = shapely.Polygon(clip)
    if not poly.is_valid:
        poly = poly.buffer(0)
    x0, y0, x1, y1 = poly.bounds
    a2, b2, idx = _clip_rect(a, b, (x0, y0, x1, y1))
    if not len(a2):
        return a2, b2, idx
    lines = shapely.linestrings(np.stack([a2, b2], axis=1))
    inside = shapely.contains_properly(poly, lines)  # fast path: wholly inside
    out_a, out_b, out_i = [a2[inside]], [b2[inside]], [idx[inside]]
    rest = np.flatnonzero(~inside)
    if len(rest):
        pieces = shapely.intersection(lines[rest], poly)
        for k, geom in zip(rest.tolist(), pieces):
            for part in getattr(geom, "geoms", [geom]):
                if part.is_empty or part.geom_type != "LineString":
                    continue
                cs = np.asarray(part.coords)
                if len(cs) >= 2:
                    out_a.append(cs[:-1])
                    out_b.append(cs[1:])
                    out_i.append(np.full(len(cs) - 1, idx[k]))
    return np.concatenate(out_a), np.concatenate(out_b), np.concatenate(out_i).astype(np.int64)


def _clip_rect(a: np.ndarray, b: np.ndarray, rect: tuple[float, float, float, float]
               ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Liang-Barsky, vectorized."""
    x0, y0, x1, y1 = rect
    d = b - a
    t0 = np.zeros(len(a))
    t1 = np.ones(len(a))
    ok = np.ones(len(a), bool)
    for p, q in ((-d[:, 0], a[:, 0] - x0), (d[:, 0], x1 - a[:, 0]), (-d[:, 1], a[:, 1] - y0), (d[:, 1], y1 - a[:, 1])):
        par = np.abs(p) < 1e-12
        ok &= ~(par & (q < 0))
        with np.errstate(divide="ignore", invalid="ignore"):
            r = np.where(par, 0.0, q / np.where(par, 1.0, p))
        neg = (p < 0) & ~par
        pos = (p > 0) & ~par
        t0 = np.where(neg, np.maximum(t0, r), t0)
        t1 = np.where(pos, np.minimum(t1, r), t1)
    ok &= t0 < t1 - 1e-12
    idx = np.flatnonzero(ok)
    na = a[idx] + d[idx] * t0[idx, None]
    nb = a[idx] + d[idx] * t1[idx, None]
    return na, nb, idx


# --------------------------------------------------------------------------- rendering

def _mpl() -> Any:
    import sys

    import matplotlib

    if "matplotlib.pyplot" not in sys.modules:
        matplotlib.use("Agg")  # headless: never pick a GUI backend in a worker thread
    return matplotlib


def _open_pdf_writer(path: Path) -> Any:
    _mpl()
    from matplotlib.backends.backend_pdf import PdfPages

    return PdfPages(str(path), metadata={"Creator": "Estimator CAD intake"})


def _render_dpi_for(width: float, height: float, dpi: int) -> int:
    px = (width / 72.0 * dpi) * (height / 72.0 * dpi)
    scale = 1.0
    if px > MAX_RENDER_PIXELS:
        scale = math.sqrt(MAX_RENDER_PIXELS / px)
    side = max(width, height) / 72.0 * dpi * scale
    if side > MAX_RENDER_SIDE:
        scale *= MAX_RENDER_SIDE / side
    return max(1, int(dpi * scale))


def _render_sheet(doc: Any, plan: _SheetPlan, png: Path, thumb: Path, dpi: int, thumb_width: int, pdf: Any,
                  warnings: list[str]) -> int:
    """Draw the sheet (PNG, thumbnail, PDF page). On failure a blank placeholder is written."""
    used = _render_dpi_for(plan.width, plan.height, dpi)
    with _RENDER_LOCK:
        _mpl()
        from matplotlib.figure import Figure

        fig = Figure(figsize=(plan.width / 72.0, plan.height / 72.0), dpi=72, facecolor="white")
        ax = fig.add_axes((0.0, 0.0, 1.0, 1.0))
        ok = True
        try:
            from ezdxf.addons.drawing import Frontend, RenderContext
            from ezdxf.addons.drawing.config import BackgroundPolicy, ColorPolicy, Configuration
            from ezdxf.addons.drawing.matplotlib import MatplotlibBackend

            layout = doc.modelspace() if plan.kind == "model" else doc.layouts.get(plan.layout_name)
            ctx = RenderContext(doc)
            backend = MatplotlibBackend(ax, adjust_figure=False)
            cfg = Configuration(background_policy=BackgroundPolicy.WHITE, color_policy=ColorPolicy.COLOR,
                                min_lineweight=0.5)
            no_plot = {str(lay.dxf.name).upper() for lay in doc.layers
                       if int(lay.dxf.get("plot", 1)) == 0 or str(lay.dxf.name).upper().startswith("DEFPOINTS")}
            Frontend(ctx, backend, config=cfg).draw_layout(
                layout, finalize=True,
                filter_func=lambda e: str(e.dxf.get("layer", "0")).upper() not in no_plot)
        except Exception:  # noqa: BLE001
            log.warning("Sheet %s could not be drawn", plan.name, exc_info=True)
            ok = False
            ax.cla()
        x0, y0, x1, y1 = plan.render_limits
        ax.set_axis_off()
        ax.set_aspect("auto")
        ax.set_position((0.0, 0.0, 1.0, 1.0))
        ax.set_xlim(x0, x1)
        ax.set_ylim(y0, y1)
        ax.set_facecolor("white")
        fig.set_size_inches(plan.width / 72.0, plan.height / 72.0)
        try:
            png.parent.mkdir(parents=True, exist_ok=True)
            fig.savefig(str(png), dpi=used, facecolor="white")
            pdf.savefig(fig)
        except Exception:  # noqa: BLE001
            log.warning("Sheet %s image could not be saved", plan.name, exc_info=True)
            ok = False
            _blank_png(png, plan, used)
        finally:
            fig.clear()
    if not ok and WARN_RENDER_FAILED not in warnings:
        warnings.append(WARN_RENDER_FAILED)
    _thumbnail(png, thumb, thumb_width)
    return used


def _blank_png(png: Path, plan: _SheetPlan, dpi: int) -> None:
    from PIL import Image

    w = max(1, int(plan.width / 72.0 * dpi))
    h = max(1, int(plan.height / 72.0 * dpi))
    Image.new("RGB", (w, h), "white").save(str(png))


def _thumbnail(png: Path, thumb: Path, thumb_width: int) -> None:
    from PIL import Image

    try:
        with Image.open(str(png)) as im:
            im = im.convert("RGB")
            h = max(1, round(im.height * thumb_width / max(1, im.width)))
            im.resize((thumb_width, h), Image.LANCZOS).save(str(thumb), optimize=True)
    except Exception:  # noqa: BLE001
        log.warning("Thumbnail of %s failed", png, exc_info=True)
        Image.new("RGB", (thumb_width, max(1, thumb_width * 2 // 3)), "white").save(str(thumb))


# --------------------------------------------------------------------------- sniffing

_DXF_ASCII_RE = re.compile(rb"^\s*(?:999\s*\r?\n[^\n]*\r?\n\s*)*0\s*\r?\n\s*SECTION\s*\r?\n", re.S)
_DWG_RE = re.compile(rb"^AC10[0-9][0-9]")


def sniff_format(head: bytes, filename: Optional[str] = None) -> Optional[str]:
    """Drawing format from the first bytes: 'pdf', 'dxf', 'dwg', 'ifc' or None."""
    head = head or b""
    if b"%PDF-" in head[:1024]:
        return "pdf"
    stripped = head.lstrip(b"\xef\xbb\xbf")
    if stripped.startswith(b"AutoCAD Binary DXF") or _DXF_ASCII_RE.match(stripped):
        return "dxf"
    if _DWG_RE.match(head):
        return "dwg"
    if stripped.lstrip().startswith(b"ISO-10303-21") or (filename or "").lower().endswith((".ifc", ".ifczip", ".ifcxml")):
        return "ifc"
    return None


__all__ = [
    "extract_document", "extract_pages", "read_dxf", "count_sheets", "dwg_converter", "convert_dwg",
    "with_cad_views", "cad_source_path", "sniff_format", "page_to_json",
]
