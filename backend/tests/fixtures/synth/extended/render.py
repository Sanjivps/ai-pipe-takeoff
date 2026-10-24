"""Rendering of the extended variants and the extended part of their ground truth.

The page loop mirrors ``build.render_variant`` (same Canvas / PageTruth / SheetContext,
same deterministic save, glyph outlining and rasterising); after each page is
serialized, the extended fields are added (levels, materials) and the set-level
``extended`` block is computed from the page truths (risers, components, couplings,
materials, schedule mismatches, reference-only summary).
"""
from __future__ import annotations

import random
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Callable, Optional

import pikepdf

from app import pdfdraw

from ..build import _save, _seed, outline_text, rasterize
from ..canvas import Canvas
from ..context import SheetContext
from ..frame import SHEET_SIZES
from ..geom import r3
from ..truth import PageTruth, set_truth, size_key
from .common import (COUPLING_RULES, ELEVATION, HANGER_SPACING, LABEL_MATERIAL, LEVELS, MATERIAL_NAMES, MATERIAL_RULES,
                     RISERS, fitting_ends, hanger_spacing, location_for, stick_count)

SCHEMA = "synth-extended/1"


@dataclass(frozen=True)
class ExtSheet:
    number: str
    title: str
    discipline: str
    sheet_type: str
    builder: Callable[[SheetContext], None]
    #: view index -> level name (views whose pipes are on a floor level)
    levels: tuple[Optional[str], ...] = ()


def sheets() -> list[ExtSheet]:
    from . import plans, sheets as other

    return [
        ExtSheet("P0.1", "PLUMBING SYMBOLS LEGEND", "plumbing", "legend", other.build_legend),
        ExtSheet("P1.0", "PLUMBING PLAN - LEVEL 1", "plumbing", "plan", plans.build_level1, ("LEVEL 1",)),
        ExtSheet("P1.1", "PLUMBING ENLARGED RESTROOM PLANS", "plumbing", "enlarged_plan", plans.build_enlarged,
                 ("LEVEL 1", "LEVEL 2")),
        ExtSheet("P1.2", "PLUMBING PLAN - LEVEL 2", "plumbing", "plan", plans.build_level2, ("LEVEL 2",)),
        ExtSheet("P2.0", "PLUMBING SCHEDULES", "plumbing", "schedule", other.build_schedules),
        ExtSheet("P2.1", "PLUMBING RISER DIAGRAMS", "plumbing", "riser", other.build_risers, (None,)),
        ExtSheet("P3.0", "PLUMBING SPECIFICATIONS", "plumbing", "specs", other.build_specs),
    ]


ALL_EXT_SHEETS = ("P0.1", "P1.0", "P1.1", "P1.2", "P2.0", "P2.1", "P3.0")


def render_extended(variant) -> tuple[bytes, dict[str, Any]]:
    """Build one extended variant in memory: (pdf bytes, truth dict)."""
    defs = {s.number: s for s in sheets()}
    w_sheet, h_sheet = SHEET_SIZES[variant.sheet_size]
    opts = variant.opts
    doc = pikepdf.new()
    ocgs: dict[str, tuple[str, Any]] = {}
    pages: list[dict[str, Any]] = []
    for idx, number in enumerate(variant.sheets):
        sd = defs[number]
        wd, hd = w_sheet * opts.scale, h_sheet * opts.scale
        page = pdfdraw.new_page(doc, wd, hd, opts.rotation)
        rng = random.Random(_seed("canvas", str(opts.seed), number, "set_extended"))
        cv = Canvas(doc, page, opts, ocgs, rng)
        truth = PageTruth(index=idx, sheet_number=sd.number, title=sd.title, discipline=sd.discipline,
                          sheet_type=sd.sheet_type, width=wd, height=hd, rotation=opts.rotation, scale=opts.scale)
        sc = SheetContext(cv, truth, w_sheet, h_sheet, seed=_seed("layout", "ext", number))
        sd.builder(sc)
        cv.commit()
        pg = truth.to_dict()
        _extend_page(pg, sd, truth)
        pages.append(pg)
    pdf = _save(doc, variant.name)
    if opts.outlined:
        pdf = outline_text(pdf, variant.name)
    if variant.raster_dpi:
        pdf = rasterize(pdf, variant.raster_dpi, variant.name)
        for pg in pages:
            pg["raster"] = True
    truth_doc = set_truth(variant.name, f"{variant.name}.pdf", variant.description, variant.variant_info(), pages)
    truth_doc["extended"] = extended_block(pages)
    return pdf, truth_doc


# ============================================================================ page fields
_MAT_RE = re.compile(r"\b(CI|PVC|CU|STL)\b")


def label_material(text: Optional[str]) -> Optional[str]:
    m = _MAT_RE.search(text or "")
    return LABEL_MATERIAL[m.group(1)] if m else None


def _extend_page(pg: dict[str, Any], sd: ExtSheet, truth: PageTruth) -> None:
    levels = dict(enumerate(sd.levels))
    for v, view in zip(pg["views"], truth.views):
        v["level"] = levels.get(v["index"])
        # display position of building (0, 0) ft: maps plan points of every sheet to one model space
        v["building_origin"] = ([r3(view.origin[0] * truth.scale), r3(view.origin[1] * truth.scale)]
                                if view.kind == "plan" else None)
    for p in pg["pipes"]:
        level = levels.get(p["view_index"])
        loc = location_for(level, p["system"]) if level else "above_grade"
        mat, section = MATERIAL_RULES[(p["system"], loc)]
        p.update({"level": level, "location": loc, "material": mat, "spec_section": section})
    for lab in pg["labels"]:
        lab["material"] = label_material(lab["text"])
    for f in pg["fittings"]:
        f["level"] = levels.get(f["view_index"])
        # the material of the pipe it joins (riser views: the risers are above grade)
        f["material"] = MATERIAL_RULES[(f["system"], location_for(f["level"], f["system"]) if f["level"]
                                        else "above_grade")][0]
    for fx in pg["fixtures"]:
        fx["level"] = levels.get(fx["view_index"])
    ref = pg.get("extra", {}).get("reference_only")
    if ref:
        for lab in ref["labels"]:
            lab["material"] = label_material(lab["text"])


# ============================================================================ set block
def _riser_rows() -> list[dict[str, Any]]:
    rows = []
    for r in RISERS:
        mat, section = MATERIAL_RULES[(r.system, "above_grade")]
        rows.append({
            "tag": r.tag, "system": r.system, "size_in": r.size_in, "bottom_level": r.bottom, "top_level": r.top,
            "bottom_elevation_ft": ELEVATION[r.bottom], "top_elevation_ft": ELEVATION[r.top],
            "vertical_lf": r.vertical_lf, "vtr": r.vtr, "location": "above_grade", "material": mat,
            "spec_section": section, "plan_location_ft": [r.at[0], r.at[1]],
            "marks": {lv: {"kind": k, "note": n} for lv, (k, n) in r.marks.items()},
        })
    return rows


def extended_block(pages: list[dict[str, Any]]) -> dict[str, Any]:
    risers = _riser_rows()
    vert: dict[str, float] = defaultdict(float)
    for r in risers:
        vert[f"{r['system']}|{size_key(r['size_in'])}"] += r["vertical_lf"]

    # ---- components (counted = measurable plan view)
    comps = [c for pg in pages for c in pg.get("extra", {}).get("components", [])]
    by_type: dict[str, int] = defaultdict(int)
    by_tss: dict[str, int] = defaultdict(int)
    for c in comps:
        if c["counted"]:
            by_type[c["type"]] += 1
            by_tss[f"{c['type']}|{c['system']}|{size_key(c['size_in'])}"] += 1

    # ---- materials and couplings (new work only; counted plan pipes + vertical risers)
    plan_lf: dict[tuple[str, str, float], float] = defaultdict(float)
    for pg in pages:
        for p in pg["pipes"]:
            if p["counted"] and not p["existing"]:
                plan_lf[(p["material"], p["system"], p["size_in"])] += p["length_ft"]
    vert_lf: dict[tuple[str, str, float], float] = defaultdict(float)
    for r in risers:
        vert_lf[(r["material"], r["system"], r["size_in"])] += r["vertical_lf"]
    ends: dict[tuple[str, str, float], int] = defaultdict(int)
    for pg in pages:
        for f in pg["fittings"]:
            if not f["counted"] or f["existing"]:
                continue
            mat = MATERIAL_RULES[(f["system"], location_for(f["level"], f["system"]))][0]
            if not COUPLING_RULES[mat][1]:
                continue  # only no-hub joints take a coupling per fitting end
            for s in fitting_ends(f["type"], f["size_in"], f["size2_in"]):
                ends[(mat, f["system"], s)] += 1
    rows = []
    for key in sorted(set(plan_lf) | set(vert_lf) | set(ends)):
        mat, system, size = key
        stick, per_end = COUPLING_RULES[mat]
        lf = round(plan_lf.get(key, 0.0) + vert_lf.get(key, 0.0), 2)
        sticks = stick_count(lf, stick)
        n_ends = ends.get(key, 0) if per_end else 0
        rows.append({
            "material": mat, "system": system, "size_in": size, "plan_lf": r3(plan_lf.get(key, 0.0)),
            "vertical_lf": r3(vert_lf.get(key, 0.0)), "total_lf": r3(lf), "stick_ft": stick, "sticks": sticks,
            "fitting_ends": n_ends, "couplings": sticks + n_ends,
            "basis": (f"ceil({lf:.2f} LF / {stick:g} ft) = {sticks} stick(s)"
                      + (f" + {n_ends} fitting end(s)" if per_end else "")),
        })
    # ---- hangers: counted new plan pipe above grade, per material, system and size
    hung: dict[tuple[str, str, float], float] = defaultdict(float)
    for pg in pages:
        for p in pg["pipes"]:
            if p["counted"] and not p["existing"] and p["location"] == "above_grade":
                hung[(p["material"], p["system"], p["size_in"])] += p["length_ft"]
    hanger_rows = []
    for (mat, system, size), lf in sorted(hung.items()):
        spacing = hanger_spacing(mat, size)
        n = stick_count(lf, spacing)
        hanger_rows.append({"material": mat, "system": system, "size_in": size, "lf": r3(lf), "spacing_ft": spacing,
                            "hangers": n, "basis": f"ceil({round(lf, 2):.2f} LF / {spacing:g} ft) = {n}"})
    below_lf = sum(p["length_ft"] for pg in pages for p in pg["pipes"]
                   if p["counted"] and not p["existing"] and p["location"] == "below_grade")
    # ---- fittings by material (counted new fittings)
    fit_mat: dict[str, int] = defaultdict(int)
    for pg in pages:
        for f in pg["fittings"]:
            if f["counted"] and not f["existing"]:
                fit_mat[f"{f['material']}|{f['type']}|{f['system']}|{size_key(f['size_in'])}"] += 1
    lf_mss = {f"{m}|{s}|{size_key(z)}": r3(v) for (m, s, z), v in sorted(plan_lf.items())}
    lf_mat: dict[str, float] = defaultdict(float)
    for (m, _, _), v in plan_lf.items():
        lf_mat[m] += v

    # ---- schedule cross-check, reference-only summary
    conns = [c for pg in pages for c in pg.get("extra", {}).get("fixture_connections", [])]
    mismatches = [dict(c, sheet=pg["sheet_number"]) for pg in pages
                  for c in pg.get("extra", {}).get("fixture_connections", []) if c["mismatch"]]
    ref_summary = {}
    for pg in pages:
        ref = pg.get("extra", {}).get("reference_only")
        if ref:
            ref_summary[pg["sheet_number"]] = {
                "pipe_count": len(ref["pipes"]), "pipe_lf": r3(sum(p["length_ft"] for p in ref["pipes"])),
                "fixture_count": len(ref["fixtures"]), "fitting_count": len(ref["fittings"]),
                "callout": pg["extra"]["callouts"][0]["text"],
            }
    return {
        "schema": SCHEMA,
        "levels": [{"name": n, "elevation_ft": el, "text": t} for n, el, t in LEVELS],
        "risers": risers,
        "vertical_lf_by_system_size": {k: r3(v) for k, v in sorted(vert.items())},
        "components_by_type": dict(sorted(by_type.items())),
        "components_by_type_system_size": dict(sorted(by_tss.items())),
        "component_count": sum(by_type.values()),
        "materials": {
            "names": dict(MATERIAL_NAMES),
            "plan_lf_by_material": {k: r3(v) for k, v in sorted(lf_mat.items())},
            "plan_lf_by_material_system_size": lf_mss,
        },
        "couplings": {
            "rule": {m: {"stick_ft": s, "per_fitting_end": e} for m, (s, e) in sorted(COUPLING_RULES.items())},
            "rows": rows,
            "by_material_system_size": {f"{r['material']}|{r['system']}|{size_key(r['size_in'])}": r["couplings"]
                                        for r in rows},
            "total": sum(r["couplings"] for r in rows),
        },
        "fittings_by_material_type_system_size": dict(sorted(fit_mat.items())),
        "hangers": {
            "rule": {m: [{"max_size_in": top, "spacing_ft": sp} for top, sp in bands]
                     for m, bands in sorted(HANGER_SPACING.items())},
            "below_grade_lf_not_hung": r3(below_lf),
            "rows": hanger_rows,
            "by_material_system_size": {f"{r['material']}|{r['system']}|{size_key(r['size_in'])}": r["hangers"]
                                        for r in hanger_rows},
            "total": sum(r["hangers"] for r in hanger_rows),
        },
        "fixture_connection_count": len(conns),
        "schedule_mismatches": mismatches,
        "reference_only": ref_summary,
    }
