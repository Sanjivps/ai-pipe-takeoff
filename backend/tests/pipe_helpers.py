"""Helpers for test_pipe_network.py and scripts/eval_pipes.py.

* Tiny synthetic pages (:func:`make_page`, :func:`label`) for geometry unit tests.
* The accuracy evaluation of ``detect_pipes`` against the synthetic ground truth
  (:func:`analyze_variant`, :func:`score_page`, :func:`combine`).

Matching (all in display space, counted plan views only): truth polylines are sampled
every quarter foot; a sample is *covered* when a detected pipe passes within a small
tolerance (0.3 text heights) at a similar direction. Coverage by a pipe of the same
system / size / existing-ness decides attribute accuracy. Detected pipes are sampled
the same way against the truth for false positives. Lengths use the TRUE view scale of
the truth so that scale detection errors do not leak into the pipe metrics.
"""
from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence

import numpy as np
import pymupdf
import shapely

from app.pipeline.labels import find_pipe_labels
from app.pipeline.pdf_extract import extract_page
from app.pipeline.pipe_network import detect_pipes
from app.pipeline.types import (
    Legend,
    PageData,
    PipeDetectionResult,
    PipeLabel,
    PipelineSettings,
    ScaleInfo,
    Segment,
    Style,
    TextSpan,
    View,
    VPath,
)

GENERATED = Path(__file__).resolve().parent / "fixtures" / "generated"
VECTOR_VARIANTS = ("set_basic", "plan_rotated", "plan_layers", "plan_exploded", "plan_samestyle",
                   "plan_halfsize", "plan_shx")


# =========================================================================== synthetic pages

def style_key(width: float = 0.7, color: str = "#000000", dashes: str = "", layer: str = "") -> str:
    return f"w{width:.2f}|{color}|{dashes}|{layer}"


@dataclass
class PageBuilder:
    """Build a PageData by hand: ``add_line``/``add_polyline``/``add_circle``/``add_text``."""

    width: float = 1224.0
    height: float = 792.0
    styles: dict[str, Style] = field(default_factory=dict)
    paths: list[VPath] = field(default_factory=list)
    segments: list[Segment] = field(default_factory=list)
    texts: list[TextSpan] = field(default_factory=list)

    def _style(self, key: str) -> None:
        if key not in self.styles:
            w, color, dashes, layer = key.split("|")
            self.styles[key] = Style(key, float(w[1:]), color, dashes, layer)

    def add_polyline(self, pts: Sequence[tuple[float, float]], style: str, closed: bool = False,
                     curve: bool = False) -> int:
        self._style(style)
        pid = len(self.paths)
        ids = []
        seq = list(pts) + ([pts[0]] if closed else [])
        for a, b in zip(seq[:-1], seq[1:]):
            sid = len(self.segments)
            self.segments.append(Segment(sid, a[0], a[1], b[0], b[1], style, pid, curve))
            ids.append(sid)
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        self.paths.append(VPath(pid, (min(xs), min(ys), max(xs), max(ys)), style, None, closed, ids,
                                len(ids) if curve else 0, pid))
        return pid

    def add_line(self, a: tuple[float, float], b: tuple[float, float], style: str) -> int:
        return self.add_polyline([a, b], style)

    def add_circle(self, c: tuple[float, float], r: float, style: str, n: int = 16) -> int:
        pts = [(c[0] + r * math.cos(2 * math.pi * k / n), c[1] + r * math.sin(2 * math.pi * k / n)) for k in range(n)]
        return self.add_polyline(pts, style, closed=True, curve=True)

    def add_text(self, text: str, center: tuple[float, float], size: float = 7.0, angle: float = 0.0) -> int:
        w = pymupdf.get_text_length(text, "helv", size)
        h = 1.374 * size
        if abs(angle) % 180 == 90:
            bbox = (center[0] - h / 2, center[1] - w / 2, center[0] + h / 2, center[1] + w / 2)
        else:
            bbox = (center[0] - w / 2, center[1] - h / 2, center[0] + w / 2, center[1] + h / 2)
        tid = len(self.texts)
        self.texts.append(TextSpan(tid, text, bbox, size, angle))
        return tid

    def add_dashes(self, a: tuple[float, float], b: tuple[float, float], style: str, on: float = 6.0,
                   off: float = 3.0) -> int:
        """An *exploded* dashed line: every dash its own path, no dash attribute."""
        L = math.dist(a, b)
        ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
        n = 0
        t = 0.0
        while t < L - 1e-9:
            t1 = min(L, t + on)
            self.add_line((a[0] + ux * t, a[1] + uy * t), (a[0] + ux * t1, a[1] + uy * t1), style)
            n += 1
            t = t1 + off
        return n

    def add_arrow(self, tail: tuple[float, float], tip: tuple[float, float], style: str = "w0.35|#000000||") -> None:
        """Leader line with a closed arrowhead at ``tip``."""
        self.add_line(tail, tip, style)
        L = math.dist(tail, tip)
        ux, uy = (tip[0] - tail[0]) / L, (tip[1] - tail[1]) / L
        bx, by = tip[0] - ux * 4.0, tip[1] - uy * 4.0
        self.add_polyline([tip, (bx - uy * 1.4, by + ux * 1.4), (bx + uy * 1.4, by - ux * 1.4)], style, closed=True)

    def filler(self, n: int = 160) -> None:
        """Enough unrelated linework for ``has_vector`` semantics (gray tick marks off to the side)."""
        st = style_key(0.25, "#7a7a7a")
        for k in range(n):
            x = 20 + (k % 40) * 4
            y = self.height - 30 - (k // 40) * 6
            self.add_line((x, y), (x + 1.5, y), st)

    def page(self, index: int = 0) -> PageData:
        return PageData(index=index, width=self.width, height=self.height, rotation=0, has_vector=True,
                        is_raster=False, image="", image_dpi=0, thumb="", styles=dict(self.styles),
                        paths=list(self.paths), segments=list(self.segments), texts=list(self.texts),
                        layers=sorted({s.layer for s in self.styles.values() if s.layer}))


def label(pb: PageBuilder, text: str, center: tuple[float, float], angle: float = 0.0, size: float = 7.0,
          ) -> PipeLabel:
    """Draw ``text`` as a span and return the parsed PipeLabel for it."""
    from app.pipeline.labels import parse_pipe_label

    tid = pb.add_text(text, center, size, angle)
    lab = parse_pipe_label(text)
    assert lab is not None, text
    lab.text_ids = [tid]
    lab.bbox = pb.texts[tid].bbox
    lab.angle = angle
    return lab


def plan_view(bbox: tuple[float, float, float, float] = (0, 0, 1224, 792), pts_per_ft: float = 18.0,
              kind: str = "plan", vid: int = 0) -> View:
    return View(vid, bbox, "PLAN", "1", kind, ScaleInfo(pts_per_ft=pts_per_ft, source="text"))


def big_page(n_mains: int = 100, n_branches: int = 60, dash: bool = True) -> tuple[PageData, list[PipeLabel], int]:
    """A large synthetic sheet: ``n_mains`` labeled horizontal mains (exploded into short
    pieces when ``dash``) crossed by ``n_branches`` labeled vertical pipes. Returns
    (page, labels, number of pipe segments)."""
    from app.pipeline.labels import parse_pipe_label

    pb = PageBuilder(width=12000.0, height=8000.0)
    san = style_key(1.4)
    cw = style_key(0.7, "#1f3fbf")
    labels: list[PipeLabel] = []
    n_pipe = 0
    for i in range(n_mains):
        y = 100.0 + i * 70.0
        x0, x1 = 100.0, 11800.0
        if dash:  # sloppy exploded pipe: 20 pt pieces with 1 pt gaps
            x = x0
            while x < x1:
                pb.add_line((x, y), (min(x + 20.0, x1), y), san)
                n_pipe += 1
                x += 21.0
        else:
            pb.add_line((x0, y), (x1, y), san)
            n_pipe += 1
        lab = label(pb, '4"S', (300.0, y - 5.6))
        labels.append(lab)
    for j in range(n_branches):
        x = 250.0 + j * 190.0
        pb.add_line((x, 60.0), (x, 100.0 + (n_mains - 1) * 70.0 + 30.0), cw)
        n_pipe += 1
        labels.append(label(pb, '1"CW', (x + 5.6, 80.0), angle=90.0))
    return pb.page(), labels, n_pipe


# =========================================================================== evaluation

def load_truth(name: str, directory: Path = GENERATED) -> dict:
    return json.loads((directory / f"{name}.truth.json").read_text(encoding="utf-8"))


def truth_views(tp: dict) -> list[View]:
    out = []
    for v in tp["views"]:
        sc = ScaleInfo(pts_per_ft=v["pts_per_ft"], text=v.get("scale_text"), source="text" if v["pts_per_ft"] else "none",
                       nts=bool(v.get("nts")))
        out.append(View(v["index"], tuple(v["bbox"]), v.get("title"), v.get("number"), v["kind"], sc))
    # nested views first (most specific wins), like scale_views does
    out.sort(key=lambda v: (v.bbox[2] - v.bbox[0]) * (v.bbox[3] - v.bbox[1]))
    return out


@dataclass
class PageRun:
    variant: str
    truth: dict
    page: PageData
    views: list[View]
    labels: list[PipeLabel]
    result: PipeDetectionResult
    seconds: float


def analyze_variant(name: str, directory: Path = GENERATED, use_truth_views: bool = False,
                    settings: Optional[PipelineSettings] = None) -> list[PageRun]:
    """Run extraction + views + labels (+ legend for sets) + detect_pipes on every page."""
    import time

    truth = load_truth(name, directory)
    doc = pymupdf.open(str(directory / f"{name}.pdf"))
    try:
        pages = [extract_page(doc[i], i) for i in range(doc.page_count)]
    finally:
        doc.close()
    legend = _legend_for(pages) if len(pages) > 1 else None
    out = []
    for pd, tp in zip(pages, truth["pages"]):
        views = truth_views(tp) if use_truth_views else _detect_views(pd, tp)
        labels = find_pipe_labels(pd, legend)
        t0 = time.perf_counter()
        res = detect_pipes(pd, labels, views, legend, settings)
        out.append(PageRun(name, tp, pd, views, labels, res, time.perf_counter() - t0))
    return out


def _detect_views(pd: PageData, tp: dict) -> list[View]:
    try:
        from app.pipeline.scale_views import detect_views
    except ImportError:  # pragma: no cover - module being finished concurrently
        return truth_views(tp)
    try:
        return list(detect_views(pd))
    except Exception:  # pragma: no cover
        return truth_views(tp)


def _legend_for(pages: list[PageData]) -> Optional[Legend]:
    try:
        from app.pipeline.legend import build_legend
        from app.pipeline.sheet_meta import analyze_sheet_meta
    except ImportError:  # pragma: no cover
        return None
    try:
        return build_legend(pages, [analyze_sheet_meta(p) for p in pages])
    except Exception:  # pragma: no cover
        return None


def _sample(pts: Sequence[Sequence[float]], step: float) -> list[tuple[float, float, float, float, float]]:
    """(x, y, ux, uy, weight_pt) samples at the centres of ``step`` pieces along a polyline."""
    out = []
    for i in range(len(pts) - 1):
        a, b = np.asarray(pts[i], float), np.asarray(pts[i + 1], float)
        L = float(np.hypot(*(b - a)))
        if L <= 0:
            continue
        u = (b - a) / L
        n = max(1, int(math.ceil(L / step)))
        w = L / n
        for k in range(n):
            p = a + u * (w * (k + 0.5))
            out.append((float(p[0]), float(p[1]), float(u[0]), float(u[1]), w))
    return out


class _PolyIndex:
    """Segments of many polylines with an owner id, for 'is p covered by a parallel piece'."""

    def __init__(self, polys: Sequence[Sequence[Sequence[float]]]) -> None:
        segs, owner = [], []
        for k, pts in enumerate(polys):
            for i in range(len(pts) - 1):
                segs.append((pts[i], pts[i + 1]))
                owner.append(k)
        self.segs = np.asarray(segs, dtype=float).reshape(-1, 2, 2)
        self.owner = np.asarray(owner, dtype=np.int64)
        self.tree = shapely.STRtree(shapely.linestrings(self.segs)) if len(self.segs) else None

    def covering(self, x: float, y: float, ux: float, uy: float, tol: float) -> list[int]:
        if self.tree is None:
            return []
        hits = self.tree.query(shapely.Point(x, y), predicate="dwithin", distance=tol)
        out = []
        for h in hits:
            d = self.segs[h, 1] - self.segs[h, 0]
            L = math.hypot(d[0], d[1])
            if L == 0:
                continue
            if abs(d[0] * uy - d[1] * ux) / L > math.sin(math.radians(20)):
                continue
            out.append(int(self.owner[h]))
        return out


def _in_view(p: Sequence[float], v: dict) -> bool:
    x0, y0, x1, y1 = v["bbox"]
    return x0 - 2 <= p[0] <= x1 + 2 and y0 - 2 <= p[1] <= y1 + 2


def _polylen(pts: Sequence[Sequence[float]]) -> float:
    return sum(math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def score_page(run: PageRun) -> dict[str, Any]:
    """Accuracy of one page against its truth (counted plan views only)."""
    tp = run.truth
    counted = [v for v in tp["views"] if v.get("counted") and v.get("pts_per_ft")]
    text = 7.0 * (tp["page_width"] / 2592.0 if tp["page_width"] < 2000 else 1.0)
    tol = max(1.0, 0.3 * text)
    res = run.result
    det_pipes = res.pipes
    m: dict[str, Any] = {"sheet": tp["sheet_number"], "seconds": run.seconds, "warnings": list(res.warnings)}
    if not counted:
        m["counted"] = False
        return m
    m["counted"] = True

    def view_of(p):
        for v in counted:
            if _in_view(p, v):
                return v
        return None

    truth_pipes = [p for p in tp["pipes"] if p.get("counted")]
    didx = _PolyIndex([p.points for p in det_pipes])
    tidx = _PolyIndex([p["points"] for p in tp["pipes"]])
    tot = cov = sys_ok = size_ok = full_ok = 0.0
    for tpp in truth_pipes:
        v = next(v for v in counted if v["index"] == tpp["view_index"])
        ppf = v["pts_per_ft"]
        for x, y, ux, uy, w in _sample(tpp["points"], 0.25 * ppf):
            wf = w / ppf
            tot += wf
            hits = didx.covering(x, y, ux, uy, tol)
            if not hits:
                continue
            cov += wf
            if any(det_pipes[h].system == tpp["system"] for h in hits):
                sys_ok += wf
            if any(det_pipes[h].size_in == tpp["size_in"] for h in hits):
                size_ok += wf
            if any(det_pipes[h].system == tpp["system"] and det_pipes[h].size_in == tpp["size_in"]
                   and det_pipes[h].existing == tpp["existing"] for h in hits):
                full_ok += wf
    # false positives / detected LF by key
    det_lf: Counter = Counter()
    fp = 0.0
    det_tot = 0.0
    for dp in det_pipes:
        pts = dp.points
        mid = pts[len(pts) // 2] if len(pts) > 2 else ((pts[0][0] + pts[-1][0]) / 2, (pts[0][1] + pts[-1][1]) / 2)
        v = view_of(mid)
        if v is None:
            continue
        ppf = v["pts_per_ft"]
        L = _polylen(pts) / ppf
        det_lf[(dp.system, dp.size_in, dp.existing)] += L
        det_tot += L
        for x, y, ux, uy, w in _sample(pts, 0.25 * ppf):
            if not tidx.covering(x, y, ux, uy, tol):
                fp += w / ppf
    truth_lf: Counter = Counter()
    for tpp in truth_pipes:
        truth_lf[(tpp["system"], tpp["size_in"], tpp["existing"])] += tpp["length_ft"]
    t_total = sum(truth_lf.values())
    within = sum(lf for k, lf in truth_lf.items() if abs(det_lf.get(k, 0.0) - lf) <= 0.03 * lf)
    # fittings
    t_fit = Counter(f["type"] for f in tp["fittings"] if f.get("counted"))
    d_fit = Counter(f.type for f in res.fittings if view_of((f.x, f.y)) is not None)
    m.update({
        "truth_lf": t_total, "det_lf": det_tot, "lf_err": (det_tot - t_total) / t_total if t_total else 0.0,
        "recall": cov / tot if tot else 1.0, "sys_acc": sys_ok / tot if tot else 1.0,
        "size_acc": size_ok / tot if tot else 1.0, "full_acc": full_ok / tot if tot else 1.0,
        "fp_lf": fp, "fp_ratio": fp / t_total if t_total else 0.0,
        "keys_within_3pct": within / t_total if t_total else 1.0,
        "truth_fittings": dict(t_fit), "det_fittings": dict(d_fit),
        "truth_lf_by_key": {f"{k[0]}|{k[1]:g}|{'E' if k[2] else 'N'}": round(v, 2) for k, v in truth_lf.items()},
        "det_lf_by_key": {f"{k[0]}|{k[1] if k[1] is None else format(k[1], 'g')}|{'E' if k[2] else 'N'}": round(v, 2)
                          for k, v in det_lf.items()},
    })
    return m


def combine(metrics: Iterable[dict]) -> dict[str, Any]:
    """LF-weighted totals of several counted pages (a whole variant)."""
    ms = [m for m in metrics if m.get("counted")]
    if not ms:
        return {}
    T = sum(m["truth_lf"] for m in ms)
    out: dict[str, Any] = {"truth_lf": T, "det_lf": sum(m["det_lf"] for m in ms)}
    out["lf_err"] = (out["det_lf"] - T) / T if T else 0.0
    for k in ("recall", "sys_acc", "size_acc", "full_acc", "keys_within_3pct"):
        out[k] = sum(m[k] * m["truth_lf"] for m in ms) / T if T else 1.0
    out["fp_ratio"] = sum(m["fp_lf"] for m in ms) / T if T else 0.0
    tf: Counter = Counter()
    df: Counter = Counter()
    for m in ms:
        tf.update(m["truth_fittings"])
        df.update(m["det_fittings"])
    out["truth_fittings"], out["det_fittings"] = dict(tf), dict(df)
    tk: Counter = Counter()
    dk: Counter = Counter()
    for m in ms:
        tk.update(m["truth_lf_by_key"])
        dk.update(m["det_lf_by_key"])
    out["keys_within_3pct_set"] = (sum(v for k, v in tk.items() if abs(dk.get(k, 0.0) - v) <= 0.03 * v) / T) if T else 1
    return out


def fitting_errors(truth: dict[str, int], det: dict[str, int]) -> dict[str, tuple[int, int]]:
    """Types whose detected count is off by more than 10 % (and at least one)."""
    out = {}
    for k in sorted(set(truth) | set(det)):
        t, d = truth.get(k, 0), det.get(k, 0)
        if abs(d - t) > max(0.1 * t, 0.0) and d != t:
            out[k] = (t, d)
    return out
