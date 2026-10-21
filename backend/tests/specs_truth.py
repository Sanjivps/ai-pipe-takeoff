"""Scoring of materials, specification rules, notes and schedule flags against the
extended synthetic truth (``set_extended*.truth.json``), through the HTTP API.

Used by ``tests/test_specs_e2e.py`` (thresholds) and ``scripts/eval_specs.py`` (report).

* **Materials**: counted truth pipes (plan views, not reference-only) sampled every quarter
  foot; a sample covered by a detected pipe the takeoff counts scores when that pipe's
  takeoff material (``TakeoffLine.material`` of the line its id is in) has the truth
  material code (``material_acc_counted``; ``material_acc`` is over all truth LF).
* **Spec rules**: truth ``material_rules`` (system, location, material, section) vs the
  project's ``/material-rules``: precision / recall.
* **Notes**: blocks matched by heading and kind; items by number and text (whitespace /
  case normalized); keyed-note markers: a detected marker on the truth hexagon whose item
  text is the truth note.
* **Schedule flags**: flagged pipes on the truth mismatch's sheet whose fixture tag /
  system / sizes match ``extended.schedule_mismatches``; every other flag is a false flag.
"""
from __future__ import annotations

import re
from typing import Any

from e2e_helpers import DocRun
from pipe_helpers import _PolyIndex, _sample

from app.pipeline import materials as mat


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").upper()).strip().rstrip(":").strip()


def pipe_materials(run: DocRun) -> dict[str, str]:
    """pipe id -> takeoff material name (from the lines' item refs)."""
    out: dict[str, str] = {}
    for takeoff in (run.takeoff, run.takeoff_with_existing):
        for line in takeoff["lines"]:
            if line["category"] != "pipe":
                continue
            for ref in line.get("item_refs") or []:
                if ref["kind"] == "pipe" and line.get("material"):
                    out.setdefault(ref["id"], line["material"])
    return out


def score_materials(truth: dict, run: DocRun) -> dict[str, Any]:
    by_pipe = pipe_materials(run)
    sheets = {s["sheet_number"]: s for s in run.sheets}
    tot = cov = ok = in_takeoff = 0.0
    per_code: dict[str, list[float]] = {}
    for tp in truth["pages"]:
        counted = [v for v in tp["views"] if v.get("counted") and v.get("pts_per_ft")]
        sheet = sheets.get(tp["sheet_number"])
        if not counted or sheet is None:
            continue
        det = run.details[sheet["id"]]["pipes"]
        idx = _PolyIndex([p["points"] for p in det])
        text = 7.0 * (tp["page_width"] / 2592.0 if tp["page_width"] < 2000 else 1.0)
        tol = max(1.0, 0.3 * text)
        for t in tp["pipes"]:
            if not t.get("counted") or not t.get("material"):
                continue
            ppf = next(v for v in counted if v["index"] == t["view_index"])["pts_per_ft"]
            row = per_code.setdefault(t["material"], [0.0, 0.0])
            for x, y, ux, uy, w in _sample(t["points"], 0.25 * ppf):
                wf = w / ppf
                tot += wf
                row[0] += wf
                hits = idx.covering(x, y, ux, uy, tol)
                if not hits:
                    continue
                cov += wf
                codes = {mat.material_code(by_pipe.get(det[h]["id"])) for h in hits} - {None}
                if not codes:
                    continue  # covered only by pipe the takeoff does not count (e.g. a reference-only area)
                in_takeoff += wf
                if t["material"] in codes:
                    ok += wf
                    row[1] += wf
    return {"truth_lf": tot, "covered_lf": cov, "in_takeoff_lf": in_takeoff, "material_ok_lf": ok,
            "material_acc_counted": ok / in_takeoff if in_takeoff else 0.0, "material_acc": ok / tot if tot else 0.0,
            "by_material": {k: {"truth_lf": round(v[0], 1), "ok_lf": round(v[1], 1)} for k, v in per_code.items()}}


def score_rules(truth: dict, rules: list[dict]) -> dict[str, Any]:
    spec = next(p for p in truth["pages"] if p["extra"].get("specifications"))
    want = {(r["system"], r["location"], r["material"], r["section"]) for r in spec["extra"]["specifications"]["material_rules"]}
    got = {(r["system"], r["location"], r["material_code"], r["source"]["section"]) for r in rules}
    hit = want & got
    return {"truth_rules": len(want), "rules": len(got), "matched": len(hit),
            "precision": len(hit) / len(got) if got else 0.0, "recall": len(hit) / len(want) if want else 1.0,
            "missing": sorted(map(str, want - got)), "extra": sorted(map(str, got - want))}


def score_sections(truth: dict, sections: list[dict]) -> dict[str, Any]:
    spec = next(p for p in truth["pages"] if p["extra"].get("specifications"))
    want = {(s["number"], _norm(s["title"])) for s in spec["extra"]["specifications"]["sections"]}
    got = {(s["number"], _norm(s["title"])) for s in sections}
    want_p = sum(len(s["paragraphs"]) for s in spec["extra"]["specifications"]["sections"])
    got_p = {(s["number"], _norm(p["text"])) for s in sections for p in s["paragraphs"]}
    para_hit = sum(1 for s in spec["extra"]["specifications"]["sections"] for p in s["paragraphs"]
                   if (s["number"], _norm(re.sub(r"^\d+\.\d+\s+", "", p["text"]))) in got_p)
    return {"sections": len(want), "sections_found": len(want & got), "paragraphs": want_p,
            "paragraphs_exact": para_hit}


def score_notes(truth: dict, run: DocRun, notes_by_sheet: dict[str, dict]) -> dict[str, Any]:
    sheets = {s["sheet_number"]: s for s in run.sheets}
    m = {"blocks": 0, "blocks_found": 0, "kind_ok": 0, "items": 0, "items_exact": 0, "keyed": 0, "keyed_located": 0,
         "markers_detected": 0, "markers_wrong": 0, "blocks_detected": 0}
    for tp in truth["pages"]:
        sheet = sheets.get(tp["sheet_number"])
        if sheet is None:
            continue
        got = notes_by_sheet.get(sheet["id"]) or {"blocks": [], "markers": []}
        m["blocks_detected"] += len(got["blocks"])
        m["markers_detected"] += len(got["markers"])
        for tb in tp["extra"].get("notes_blocks") or []:
            m["blocks"] += 1
            m["items"] += len(tb["items"])
            db = next((b for b in got["blocks"] if _norm(b["heading"]) == _norm(tb["heading"])), None)
            if db is None:
                continue
            m["blocks_found"] += 1
            m["kind_ok"] += db["kind"] == tb["kind"]
            items = {(i["number"], _norm(i["text"])) for i in db["items"]}
            m["items_exact"] += sum(1 for i in tb["items"] if (i["number"], _norm(i["text"])) in items)
        for kn in tp["extra"].get("keyed_notes") or []:
            m["keyed"] += 1
            hx = kn["hex_bbox"]
            cx, cy = (hx[0] + hx[2]) / 2, (hx[1] + hx[3]) / 2
            for mk in got["markers"]:
                b = mk["bbox"]
                if b[0] - 1 <= cx <= b[2] + 1 and b[1] - 1 <= cy <= b[3] + 1:
                    item = got["blocks"][mk["block"]]["items"][mk["item"]]
                    if mk["number"] == kn["number"] and _norm(item["text"]) == _norm(kn["text"]):
                        m["keyed_located"] += 1
                    break
        truth_hex = [(k["hex_bbox"]) for k in tp["extra"].get("keyed_notes") or []]
        for mk in got["markers"]:
            cx, cy = (mk["bbox"][0] + mk["bbox"][2]) / 2, (mk["bbox"][1] + mk["bbox"][3]) / 2
            if not any(h[0] - 2 <= cx <= h[2] + 2 and h[1] - 2 <= cy <= h[3] + 2 for h in truth_hex):
                m["markers_wrong"] += 1
    return m


def score_schedule(truth: dict, run: DocRun, notes_by_sheet: dict[str, dict]) -> dict[str, Any]:
    want = truth["extended"]["schedule_mismatches"]
    sheets = {s["id"]: s for s in run.sheets}
    flags = [(sheets[sid]["sheet_number"], f) for sid, n in notes_by_sheet.items() for f in n.get("schedule_flags") or []]
    hit = 0
    for w in want:
        if any(sn == w.get("sheet") and f["fixture_tag"] == w["fixture_tag"] and f["system"] == w["system"]
               and f["schedule_size_in"] == w["schedule_size_in"] and f["drawn_size_in"] == w["drawn_size_in"]
               for sn, f in flags):
            hit += 1
    return {"mismatches": len(want), "found": hit, "flags": len(flags), "false_flags": len(flags) - hit}
