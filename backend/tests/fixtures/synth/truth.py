"""Ground-truth collection and serialization.

Truth is assembled from the very objects that were drawn (views, runs, fixtures,
placed labels) and converted to DISPLAY space (sheet * scale; the page /Rotate is
already transparent because the canvas draws in display space). JSON output is
byte-stable: fixed key order, 3-decimal rounding, sorted aggregates.
"""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from app.systems import FITTING_TYPES, FIXTURE_TYPES, SYSTEMS, size_label

from .geom import BBox, Pt, polyline_length, r3
from .model import FixtureRec, View
from .network import Network

SCHEMA_VERSION = 1


def _pt(p: Pt) -> list[float]:
    return [r3(p[0]), r3(p[1])]


def _bbox(b: BBox) -> list[float]:
    return [r3(b[0]), r3(b[1]), r3(b[2]), r3(b[3])]


def size_key(size_in: Optional[float]) -> str:
    return "none" if size_in is None else f"{size_in:g}"


@dataclass
class PageTruth:
    index: int
    sheet_number: str
    title: str
    discipline: str
    sheet_type: str
    width: float  # display space
    height: float
    rotation: int
    scale: float  # sheet -> display
    views: list[View] = field(default_factory=list)
    networks: list[Network] = field(default_factory=list)
    fixtures: list[FixtureRec] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)
    free_labels: list[dict[str, Any]] = field(default_factory=list)  # labels not tied to one pipe
    warnings: list[str] = field(default_factory=list)
    offset: tuple[float, float] = (0.0, 0.0)  # sheet -> display offset (fitted prints)

    def D(self, p: Pt) -> Pt:
        if any(self.offset):
            return (p[0] * self.scale + self.offset[0], p[1] * self.scale + self.offset[1])
        return (p[0] * self.scale, p[1] * self.scale)

    def Db(self, b: BBox) -> BBox:
        if any(self.offset):
            return (*self.D((b[0], b[1])), *self.D((b[2], b[3])))
        return (b[0] * self.scale, b[1] * self.scale, b[2] * self.scale, b[3] * self.scale)

    # ------------------------------------------------------------------ export
    def to_dict(self) -> dict[str, Any]:
        views_out = []
        for v in self.views:
            assert v.extent is not None, f"view {v.title} has no extent"
            views_out.append({
                "index": v.index,
                "title": v.title,
                "number": v.number,
                "kind": v.kind,
                "bbox": _bbox(self.Db(v.extent)),
                "pts_per_ft": None if v.pts_per_ft is None else r3(v.pts_per_ft * self.scale),
                "nts": v.nts,
                "scale_text": v.scale_text,
                "counted": v.counted,
                **({"reference_only": True} if v.reference_only else {}),
            })
        pipes, fittings, labels, crossings = [], [], [], []
        for net in self.networks:
            view = net.view
            for run in net.runs:
                _check_system(run.system)
                pts = [self.D(p) for p in net.sheet_pts(run)]
                length_pt = polyline_length(pts)
                ppf = None if view.pts_per_ft is None else view.pts_per_ft * self.scale
                pipes.append({
                    "id": run.name,
                    "view_index": view.index,
                    "system": run.system,
                    "size_in": run.size_in,
                    "size_label": size_label(run.size_in),
                    "existing": run.existing,
                    "points": [_pt(p) for p in pts],
                    "length_ft": None if ppf is None else r3(length_pt / ppf),
                    "counted": view.counted,
                    "labeled": bool(run.labels),
                    "riser_start": run.riser_start,
                    "riser_end": run.riser_end,
                })
                for lab in run.labels:
                    assert lab.bbox is not None
                    labels.append({
                        "text": lab.text,
                        "bbox": _bbox(self.Db(lab.bbox)),
                        "angle": r3(lab.angle),
                        "mode": lab.mode,
                        "system": run.system,
                        "systems": [run.system],
                        "size_in": run.size_in,
                        "existing": run.existing,
                        "pipe_id": run.name,
                        "view_index": view.index,
                        "extra": lab.extra,
                        "extra_bbox": None if lab.extra_bbox is None else _bbox(self.Db(lab.extra_bbox)),
                    })
            for f in net.fittings():
                if f.type not in FITTING_TYPES:
                    raise ValueError(f"unknown fitting type {f.type}")
                x, y = self.D(view.P(f.pos))
                fittings.append({
                    "x": r3(x), "y": r3(y),
                    "type": f.type,
                    "system": f.system,
                    "size_in": f.size_in,
                    "size2_in": f.size2_in,
                    "existing": f.existing,
                    "view_index": view.index,
                    "counted": view.counted,
                    "pipe_ids": list(f.runs),
                })
            for c in net.crossings():
                x, y = self.D(c.pos)
                crossings.append({
                    "x": r3(x), "y": r3(y),
                    "over": net.runs[c.over].name,
                    "under": net.runs[c.under].name,
                    "systems": [net.runs[c.over].system, net.runs[c.under].system],
                    "broken": c.broken,
                    "view_index": view.index,
                })
        for fl in self.free_labels:
            labels.append({**fl, "bbox": _bbox(self.Db(fl["bbox"]))})
        fixtures = []
        for fx in self.fixtures:
            if fx.type not in FIXTURE_TYPES:
                raise ValueError(f"unknown fixture type {fx.type}")
            view = self.views[fx.view_index]
            fixtures.append({
                "bbox": _bbox(self.Db(fx.bbox)),
                "type": fx.type,
                "tag": fx.tag,
                "tag_bbox": None if fx.tag_bbox is None else _bbox(self.Db(fx.tag_bbox)),
                "view_index": fx.view_index,
                "counted": view.kind == "plan" and not view.reference_only,
            })
        return {
            "index": self.index,
            "sheet_number": self.sheet_number,
            "title": self.title,
            "discipline": self.discipline,
            "sheet_type": self.sheet_type,
            "page_width": r3(self.width),
            "page_height": r3(self.height),
            "rotation": self.rotation,
            "views": views_out,
            "pipes": pipes,
            "fittings": fittings,
            "fixtures": fixtures,
            "labels": labels,
            "crossings": crossings,
            **({"extra": self.extra} if self.extra else {}),
            "aggregates": aggregate(pipes, fittings, fixtures),
        }


def _check_system(code: str) -> None:
    if code not in SYSTEMS:
        raise ValueError(f"unknown system code {code}")


def _sorted(d: dict[str, float], ndigits: int | None = 3) -> dict[str, float]:
    return {k: (r3(v) if ndigits else v) for k, v in sorted(d.items())}


def aggregate(pipes: Iterable[dict], fittings: Iterable[dict], fixtures: Iterable[dict]) -> dict[str, Any]:
    """Takeoff-style totals over COUNTED items only (measurable plan views)."""
    lf_sys: dict[str, float] = defaultdict(float)
    lf_size: dict[str, float] = defaultdict(float)
    lf_ex: dict[str, float] = defaultdict(float)
    lf_sys_size: dict[str, float] = defaultdict(float)
    n_pipes = 0
    for p in pipes:
        if not p["counted"] or p["length_ft"] is None:
            continue
        n_pipes += 1
        L = p["length_ft"]
        lf_sys[p["system"]] += L
        lf_size[size_key(p["size_in"])] += L
        lf_ex["existing" if p["existing"] else "new"] += L
        lf_sys_size[f"{p['system']}|{size_key(p['size_in'])}"] += L
    f_type: dict[str, int] = defaultdict(int)
    f_sys: dict[str, int] = defaultdict(int)
    f_size: dict[str, int] = defaultdict(int)
    f_type_size: dict[str, int] = defaultdict(int)
    n_fit = 0
    for f in fittings:
        if not f["counted"]:
            continue
        n_fit += 1
        f_type[f["type"]] += 1
        f_sys[f["system"]] += 1
        f_size[size_key(f["size_in"])] += 1
        f_type_size[f"{f['type']}|{size_key(f['size_in'])}"] += 1
    fx_type: dict[str, int] = defaultdict(int)
    n_fx = 0
    for fx in fixtures:
        if not fx["counted"]:
            continue
        n_fx += 1
        fx_type[fx["type"]] += 1
    return {
        "pipe_count": n_pipes,
        "total_lf": r3(sum(lf_sys.values())),
        "lf_by_system": _sorted(lf_sys),
        "lf_by_size": _sorted(lf_size),
        "lf_by_existing": _sorted(lf_ex),
        "lf_by_system_size": _sorted(lf_sys_size),
        "fitting_count": n_fit,
        "fittings_by_type": dict(sorted(f_type.items())),
        "fittings_by_system": dict(sorted(f_sys.items())),
        "fittings_by_size": dict(sorted(f_size.items())),
        "fittings_by_type_size": dict(sorted(f_type_size.items())),
        "fixture_count": n_fx,
        "fixtures_by_type": dict(sorted(fx_type.items())),
    }


def set_truth(name: str, pdf_name: str, description: str, variant: dict[str, Any],
              pages: list[dict[str, Any]]) -> dict[str, Any]:
    all_pipes = [p for pg in pages for p in pg["pipes"]]
    all_fit = [f for pg in pages for f in pg["fittings"]]
    all_fx = [x for pg in pages for x in pg["fixtures"]]
    return {
        "schema_version": SCHEMA_VERSION,
        "generator": "tests.fixtures.synth",
        "name": name,
        "pdf": pdf_name,
        "description": description,
        "variant": variant,
        "page_count": len(pages),
        "pages": pages,
        "aggregates": aggregate(all_pipes, all_fit, all_fx),
    }


def dumps(truth: dict[str, Any]) -> str:
    """Byte-stable JSON (one pipe/fitting per line keeps diffs readable)."""
    return json.dumps(truth, indent=1, ensure_ascii=False, allow_nan=False) + "\n"
