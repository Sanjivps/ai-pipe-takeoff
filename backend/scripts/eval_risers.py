#!/usr/bin/env python
"""Risers, valves / in-line components and couplings vs. the extended synthetic truth.

Uploads each variant to an in-process API instance (isolated temporary DATA_DIR, vision
LLM disabled), lets the real pipeline analyze it, reads the results back through the API
(sheet details, ``GET /projects/{pid}/risers``, the takeoff) and scores them against
``<name>.truth.json`` (``extra.components``, ``extra.riser_marks``, ``extended.*``):

* components: counted truth valves / unions / strainers / P/T ports found ON their pipe
  (within 4 pt of the truth point, scaled with the print), with the right type, system and
  size; detected components on no truth component are false positives; in-line cleanouts
  (fixtures) with the pipe's system;
* riser marks: every plan riser mark (reference-only ones included) found with its tag,
  level, kind (turn / pass) and direction;
* vertical LF per system / size (takeoff lines of item type ``riser``) vs.
  ``extended.vertical_lf_by_system_size``;
* couplings per system / size and material family (takeoff lines of item type
  ``coupling``) vs. ``extended.couplings`` (the materials come from the drawings through
  the material rules, so a family mismatch there shows here too);
* fittings per material family, type, system and size vs.
  ``extended.fittings_by_material_type_system_size`` (each fitting has its pipe's material);
* hangers per material family, system and size vs. ``extended.hangers`` (the default
  per-material spacing, no hangers below grade).

    backend/.venv/bin/python backend/scripts/eval_risers.py                       # set_extended
    backend/.venv/bin/python backend/scripts/eval_risers.py set_extended_outlined --json out.json
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
for p in (BACKEND, BACKEND / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

FAMILY = {"CI_NOHUB": "CI", "PVC_SCH40": "PVC", "CU_L": "CU", "STEEL_SCH40": "STEEL"}


def _family(material: str | None) -> str:
    m = (material or "").upper()
    for key, fam in (("CAST IRON", "CI"), ("NO-HUB", "CI"), ("PVC", "PVC"), ("COPPER", "CU"), ("STEEL", "STEEL")):
        if key in m:
            return fam
    return "?"


def _key(*parts) -> str:
    return "|".join(f"{p:g}" if isinstance(p, float) else str(p) for p in parts)


def score(truth: dict, run) -> dict:
    from app.systems import COMPONENT_TYPES

    ratio = 1.0  # truth and detections share the page space
    out: dict = {"components": {}, "risers": {}, "vertical": {}, "couplings": {}}
    by_number = {s["sheet_number"]: s for s in run.sheets}
    comp = Counter()
    want_tss, got_tss = Counter(), Counter()
    marks = Counter()
    for tp in truth["pages"]:
        sheet = by_number.get(tp["sheet_number"])
        detail = run.details.get(sheet["id"]) if sheet else None
        fittings = detail["fittings"] if detail else []
        # truth is in this variant's own page space; the tolerance follows the print size
        tol = 4.0 * (tp.get("page_width") or 2448.0) / 2448.0
        found = [f for f in fittings if f["type"] in COMPONENT_TYPES]
        truth_comps = [c for c in tp.get("extra", {}).get("components", []) if not c["fixture"] and c["counted"]]
        used: set[str] = set()
        for c in truth_comps:
            comp["truth"] += 1
            want_tss[_key(c["type"], c["system"], float(c["size_in"]))] += 1
            hit = next((f for f in found if f["id"] not in used and abs(f["x"] - c["x"] * ratio) <= tol
                        and abs(f["y"] - c["y"] * ratio) <= tol), None)
            if hit is None:
                continue
            used.add(hit["id"])
            comp["found"] += 1
            comp["type_ok"] += hit["type"] == c["type"]
            comp["system_ok"] += hit["system"] == c["system"]
            comp["size_ok"] += (hit["size_in"] or 0) == c["size_in"]
            comp["tag_ok"] += (c["tag"] or None) == (hit.get("tag") or None)
        all_truth = tp.get("extra", {}).get("components", [])
        for f in found:
            if f["id"] in used:
                got_tss[_key(f["type"], f["system"], float(f["size_in"] or 0))] += 1
                continue
            if any(abs(f["x"] - c["x"] * ratio) <= tol and abs(f["y"] - c["y"] * ratio) <= tol for c in all_truth):
                continue  # a component the truth has but does not count (riser diagram)
            comp["false_positive"] += 1
        # in-line cleanouts: fixtures with the pipe's system
        for c in tp.get("extra", {}).get("components", []):
            if not c["fixture"] or not c["counted"]:
                continue
            comp["cleanouts"] += 1
            fx = next((x for x in (detail["fixtures"] if detail else []) if x["type"] == "cleanout"
                       and x["bbox"][0] - tol <= c["x"] * ratio <= x["bbox"][2] + tol
                       and x["bbox"][1] - tol <= c["y"] * ratio <= x["bbox"][3] + tol), None)
            comp["cleanouts_found"] += fx is not None
            comp["cleanouts_system_ok"] += fx is not None and fx.get("system") == c["system"]
        # riser marks
        risers = [f for f in fittings if f["type"] == "riser"]
        used_r: set[str] = set()
        for m in tp.get("extra", {}).get("riser_marks", []):
            marks["truth"] += 1
            hit = next((f for f in risers if f["id"] not in used_r and abs(f["x"] - m["x"] * ratio) <= tol
                        and abs(f["y"] - m["y"] * ratio) <= tol), None)
            if hit is None:
                continue
            used_r.add(hit["id"])
            r = hit.get("riser") or {}
            marks["found"] += 1
            marks["tag_ok"] += hit.get("tag") == m["tag"]
            marks["level_ok"] += r.get("level") == m["level"]
            marks["kind_ok"] += r.get("kind") == m["kind"]
            marks["system_size_ok"] += hit["system"] == m["system"] and (hit["size_in"] or 0) == m["size_in"]
        marks["false_positive"] += len(risers) - len(used_r)
    out["components"] = dict(comp) | {
        "by_type_system_size_exact": dict(want_tss) == dict(got_tss),
        "missing": dict(want_tss - got_tss), "extra": dict(got_tss - want_tss),
    }
    out["risers"] = dict(marks)

    t = run.takeoff
    vert = defaultdict(float)
    for line in t["lines"]:
        if line["category"] == "pipe" and line.get("item_type") == "riser":
            vert[_key(line["system"], float(line["size_in"] or 0))] += line["quantity"]
    want_v = {k: float(v) for k, v in truth["extended"]["vertical_lf_by_system_size"].items()}
    out["vertical"] = {"truth": want_v, "takeoff": dict(vert), "exact": dict(vert) == want_v,
                       "truth_total": sum(want_v.values()), "takeoff_total": round(sum(vert.values()), 2)}

    got_c, got_cf = Counter(), Counter()
    for line in t["lines"]:
        if line["category"] == "fitting" and line.get("item_type") == "coupling" and line.get("basis"):
            got_c[_key(line["system"], float(line["size_in"] or 0))] += int(line["quantity"])
            got_cf[_key(_family(line["material"]), line["system"], float(line["size_in"] or 0))] += int(line["quantity"])
    want_c, want_cf = Counter(), Counter()
    for row in truth["extended"]["couplings"]["rows"]:
        want_c[_key(row["system"], float(row["size_in"]))] += row["couplings"]
        want_cf[_key(FAMILY[row["material"]], row["system"], float(row["size_in"]))] += row["couplings"]
    out["couplings"] = {
        "truth_total": sum(want_c.values()), "takeoff_total": sum(got_c.values()),
        "by_system_size_exact": dict(got_c) == dict(want_c),
        "by_family_system_size_exact": dict(got_cf) == dict(want_cf),
        "rows_matching": sum(1 for k, v in want_cf.items() if got_cf.get(k) == v), "rows": len(want_cf),
        "differences": {k: (want_cf.get(k, 0), got_cf.get(k, 0)) for k in set(want_cf) | set(got_cf)
                        if want_cf.get(k, 0) != got_cf.get(k, 0)},
    }
    # Track I: fittings carry their pipe's material; hangers per material at its spacing, none below grade
    ext = truth["extended"]
    if "fittings_by_material_type_system_size" in ext:
        want_f, got_f = Counter(), Counter()
        for k, n in ext["fittings_by_material_type_system_size"].items():
            mat, ftype, system, size = k.split("|")
            want_f[_key(FAMILY[mat], ftype, system, float(size))] += n
        for line in t["lines"]:
            if line["category"] == "fitting" and line.get("item_type") not in COMPONENT_TYPES and not line.get("basis"):
                got_f[_key(_family(line.get("material")), line["item_type"], line["system"],
                           float(line["size_in"] or 0))] += int(line["quantity"])
        matched = sum(min(n, got_f.get(k, 0)) for k, n in want_f.items())
        out["fitting_materials"] = {"truth": sum(want_f.values()), "matching": matched,
                                    "differences": {k: (want_f.get(k, 0), got_f.get(k, 0)) for k in set(want_f) | set(got_f)
                                                    if want_f.get(k, 0) != got_f.get(k, 0)}}
    if "hangers" in ext:
        want_h, got_h = Counter(), Counter()
        for row in ext["hangers"]["rows"]:
            want_h[_key(FAMILY[row["material"]], row["system"], float(row["size_in"]))] += row["hangers"]
        for line in t["lines"]:
            if line["category"] == "hanger" and not line.get("existing"):
                got_h[_key(_family(line.get("material")), line["system"], float(line["size_in"] or 0))] += int(
                    line["quantity"])
        out["hangers"] = {"truth_total": sum(want_h.values()), "takeoff_total": sum(got_h.values()),
                          "rows_matching": sum(1 for k, v in want_h.items() if got_h.get(k) == v), "rows": len(want_h),
                          "differences": {k: (want_h.get(k, 0), got_h.get(k, 0)) for k in set(want_h) | set(got_h)
                                          if want_h.get(k, 0) != got_h.get(k, 0)}}
    out["seconds"] = round(run.seconds, 1)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("names", nargs="*", default=["set_extended"])
    ap.add_argument("--json", help="also write the scores to this file")
    args = ap.parse_args(argv)
    from fastapi.testclient import TestClient

    from app import jobs
    from app.main import create_app
    from e2e_helpers import GENERATED, run_document

    results = {}
    with tempfile.TemporaryDirectory(prefix="takeoff-eval-risers-") as data:
        os.environ.update({
            "DATA_DIR": data, "DATABASE_URL": f"sqlite:///{data}/app.db", "LLM_DISABLED": "1",
            "ANTHROPIC_API_KEY": "", "ALLOWED_HOSTS": "localhost,127.0.0.1,testserver", "APP_PASSWORD": "",
            "FRONTEND_DIST": str(Path(data) / "no-dist"),
        })
        with TestClient(create_app()) as client:
            for name in args.names:
                truth = json.loads((GENERATED / f"{name}.truth.json").read_text(encoding="utf-8"))
                run = run_document(client, GENERATED / f"{name}.pdf", name, timeout=1800.0)
                results[name] = score(truth, run)
                print(f"== {name}")
                print(json.dumps(results[name], indent=1, default=str))
        jobs.shutdown(wait=True)
    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
