#!/usr/bin/env python
"""Pick the cheapest Claude model + effort that is good enough for each vision assist.

Runs the real ``app.pipeline.llm`` code paths (prompts, tiling, schemas, client-side
validation, merging) against a drawing set with hand-verified ground truth, once per
(task, model, effort), with the on-disk response cache and escalation turned off, and
records accuracy, latency, tokens and dollar cost (from ``response.usage``) per call, per
run and per typical project. Results are appended to a JSON file as they arrive, so an
interrupted run resumes where it stopped; a spend cap stops it before it gets expensive.

Nothing client-specific lives in this file. The drawing set, the renders and the truth
file stay out of git (``backend/data/`` is gitignored) because they are client data.

Usage (from ``backend/``)::

    .venv/bin/python scripts/eval_llm_models.py --pdf ../samples/scan_set.pdf \\
        --truth data/llm_eval/truth.json --work data/llm_eval/work --out data/llm_eval/results.json \\
        --tasks classify,schedule,legend,review,symbols --models haiku,sonnet,opus --efforts low,medium \\
        --cap 8
    .venv/bin/python scripts/eval_llm_models.py --out data/llm_eval/results.json --report   # tables only
    .venv/bin/python scripts/eval_llm_models.py ... --routed   # one run of the shipped routing (escalation on)

Truth file (JSON; page indexes are 0-based, boxes are page points ``[x0, y0, x1, y1]``)::

    {"page_size_pt": [w, h],
     "classify": [{"page": 0, "sheet_number": "...", "title": "...", "discipline": ["mep"],
                   "sheet_type": ["plan"], "analyze": true}, ...],
     "schedule": {"page": 15, "rows": {"TAG": {"CW": 0.5, "HW": null, "SAN": 2.0, "VENT": 2.0}, ...}},
     "legend": {"page": 10,
                "line_types": [{"label": "...", "code": "SCW" | null, "systems": ["CW"] | []}, ...],
                "abbreviations": {"CODE": ["MEANING", "KEYWORDS"], ...},
                "aliases": {"TOKEN": ["SYSTEM", ...], ...},
                "no_system_tokens": ["MA", ...]},
     "review": [{"id": "...", "page": 14, "bbox_pt": [...], "text": "...", "is_label": true,
                 "size": 0.5, "system": "CW", "existing": false,
                 "parse": {"raw": "...", "size": 0.5, "system": "HW", "existing": false}}, ...],
     "symbols": {"crops": [{"id": "...", "page": 14, "bbox_pt": [...], "accept": ["water_closet"]}, ...]}}

``line_types[].systems == []`` marks a legend row no system code fits (steam, medical gas...);
assigning it a system counts as a hallucinated system, as does a wrong system for a known row,
a line type that matches no row on the sheet, and a pipe-label alias that maps a token to a
system it does not have on this sheet.
"""
from __future__ import annotations

import argparse
import contextlib
import difflib
import json
import logging
import math
import os
import re
import statistics
import sys
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.pipeline import llm  # noqa: E402
from app.pipeline.types import PipeLabel  # noqa: E402
from app.systems import FIXTURE_TYPES, size_label  # noqa: E402

MODELS = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-5", "opus": "claude-opus-5-5"}
#: $ per million tokens (input, output); prompts here stay far below Haiku's 100K-token rate break.
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2.0, 10.0), "claude-opus-5-5": (4.0, 20.0)}
CACHE_WRITE, CACHE_READ = 1.25, 0.10  # multipliers of the input price (5-minute prompt cache)

TASKS = {  # eval name -> llm task
    "classify": "classify_sheet",
    "schedule": "read_schedule",
    "legend": "read_legend",
    "review": "review_labels",
    "symbols": "classify_symbols",
    "raster": "describe_sheet",
    "project": "classify_sheet",  # replays the orchestrator's calls for a whole set (use with --routed)
}
#: Calls a typical 18-sheet raster set makes per task with the current orchestrator:
#: every sheet's title block; legend reading on the legend + 2 schedule sheets (2 tiles each);
#: schedule reading on 2 schedule sheets (2 tiles each). review / symbols are per 100 items.
PROJECT_CALLS = {"classify": 18, "legend": 6, "schedule": 4}
#: Rough $ per run before anything is measured (Opus prices; scaled by model) — only for the cap.
PRIOR_RUN_COST = {"classify": 0.45, "schedule": 0.30, "legend": 1.00, "review": 0.50, "symbols": 0.15, "raster": 0.60, "project": 2.50}

log = logging.getLogger("eval_llm_models")


# ----------------------------------------------------------------------------- usage capture


class CallLog(logging.Handler):
    """Collects the structured ``llm.call`` / ``llm.escalate`` events emitted by app.pipeline.llm."""

    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self._lock = threading.Lock()
        self.events: list[tuple[str, dict[str, Any]]] = []

    def emit(self, record: logging.LogRecord) -> None:
        event = getattr(record, "llm_event", None)
        if event in ("call", "escalate", "escalate_failed", "refusal", "bad_json", "error", "retry"):
            with self._lock:
                self.events.append((event, dict(getattr(record, "llm", {}))))

    @contextlib.contextmanager
    def capture(self) -> Iterator[list[tuple[str, dict[str, Any]]]]:
        with self._lock:
            start = len(self.events)
        out: list[tuple[str, dict[str, Any]]] = []
        try:
            yield out
        finally:
            with self._lock:
                out.extend(self.events[start:])


def call_cost(fields: dict[str, Any]) -> float:
    price_in, price_out = PRICES.get(str(fields.get("model")), PRICES["claude-opus-5-5"])
    fresh = int(fields.get("input_tokens") or 0)
    written = int(fields.get("cache_creation_input_tokens") or 0)
    read = int(fields.get("cache_read_input_tokens") or 0)
    out = int(fields.get("output_tokens") or 0)
    return (fresh * price_in + written * price_in * CACHE_WRITE + read * price_in * CACHE_READ + out * price_out) / 1e6


def usage_summary(events: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    calls = [f for e, f in events if e == "call"]
    ms = [int(f.get("ms") or 0) for f in calls]
    return {
        "calls": len(calls),
        "input_tokens": sum(int(f.get("input_tokens") or 0) for f in calls),
        "cache_write_tokens": sum(int(f.get("cache_creation_input_tokens") or 0) for f in calls),
        "cache_read_tokens": sum(int(f.get("cache_read_input_tokens") or 0) for f in calls),
        "output_tokens": sum(int(f.get("output_tokens") or 0) for f in calls),
        "cost": round(sum(call_cost(f) for f in calls), 5),
        "ms_mean": round(statistics.mean(ms)) if ms else None,
        "ms_max": max(ms) if ms else None,
        "escalations": sum(1 for e, _ in events if e == "escalate"),
        "failures": sum(1 for e, _ in events if e in ("refusal", "bad_json", "error")),
        "served_by": sorted({str(f.get("model")) for f in calls}),
    }


# ----------------------------------------------------------------------------- environment


@contextlib.contextmanager
def routed(task: str, model: str | None, effort: str | None, *, escalate: bool, raw_dir: Path) -> Iterator[None]:
    """Route one llm task to ``model`` / ``effort`` (None = shipped default).

    The response cache points at a fresh, emptied directory: nothing is ever served from a
    cache, but each run's raw JSON answers stay on disk for inspection.
    """
    import shutil

    shutil.rmtree(raw_dir, ignore_errors=True)
    suffix = llm.TASKS[task]
    values = {
        "LLM_CACHE": "1",
        "LLM_CACHE_DIR": str(raw_dir),
        "LLM_ESCALATE": "1" if escalate else "0",
        "LLM_MAX_CALLS_PER_DOC": "-1",
        "LLM_MODEL": "",  # a global override in backend/.env must not leak into the eval
        f"LLM_MODEL_{suffix}": model or "",
        f"LLM_EFFORT_{suffix}": effort or "",
    }
    saved = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def render_pages(pdf: Path, work: Path, pages: set[int], dpi: int) -> dict[int, Path]:
    """Render the pages the truth needs exactly as the pipeline does (pdf_extract.render_page)."""
    from app.pipeline.pdf_extract import render_page

    out: dict[int, Path] = {}
    for index in sorted(pages):
        path = work / "pages" / f"page_{index:03d}.png"
        if not path.exists():
            render_page(str(pdf), index, str(path), dpi)
        out[index] = path
    return out


# ----------------------------------------------------------------------------- scoring helpers


def norm_text(value: Any) -> str:
    text = re.sub(r"\([^)]*\)", " ", str(value or "").upper())  # drop "(SCW)", "(140°)"...
    return " ".join(re.sub(r"[^A-Z0-9]+", " ", text).split())


def norm_number(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "").upper())


def pct(hits: int, total: int) -> float | None:
    return round(100.0 * hits / total, 1) if total else None


# ----------------------------------------------------------------------------- tasks


def run_classify(truth: dict[str, Any], images: dict[int, Path]) -> dict[str, Any]:
    pages = truth["classify"]

    def one(item: dict[str, Any]) -> Any:
        return llm.classify_sheet(images[item["page"]])

    with ThreadPoolExecutor(max_workers=4) as pool:
        metas = list(pool.map(one, pages))
    rows, sums = [], {"number": 0, "title": 0, "discipline": 0, "sheet_type": 0, "analyze": 0, "all": 0}
    for item, meta in zip(pages, metas):
        got = meta or llm.SheetMeta()
        ok = {
            "number": norm_number(got.sheet_number) == norm_number(item["sheet_number"]),
            "title": norm_text(got.title) == norm_text(item["title"]),
            "discipline": got.discipline in item["discipline"],
            "sheet_type": got.sheet_type in item["sheet_type"],
            "analyze": bool(got.analyze) == bool(item["analyze"]) if meta is not None else False,
        }
        ok["all"] = all(ok.values())
        for k, v in ok.items():
            sums[k] += int(v)
        rows.append({"page": item["page"], "ok": ok, "confidence": got.confidence if meta else None,
                     "got": [got.sheet_number, got.title, got.discipline, got.sheet_type, got.analyze]})
    n = len(pages)
    score = {f"{k}_pct": pct(v, n) for k, v in sums.items()}
    score["headline"] = score["number_pct"]
    return {"score": score, "items": rows}


def run_schedule(truth: dict[str, Any], images: dict[int, Path]) -> dict[str, Any]:
    spec = truth["schedule"]
    rows = llm.read_schedule(images[spec["page"]])
    cells, hits, wrong = 0, 0, []
    for tag, systems in spec["rows"].items():
        info = rows.get(tag)
        for system, size in systems.items():
            got = info.connections.get(system) if info is not None else None
            cells += 1
            if (got is None and size is None) or (got is not None and size is not None and abs(got - size) < 1e-6):
                hits += 1
            else:
                wrong.append({"tag": tag, "system": system, "want": size, "got": got})
    score = {"cell_pct": pct(hits, cells), "cells": cells, "tags_found": sum(1 for t in spec["rows"] if t in rows),
             "tags_total": len(spec["rows"]), "rows_returned": len(rows)}
    score["headline"] = score["cell_pct"]
    return {"score": score, "items": wrong}


def _match_line_type(label: str, rows: list[dict[str, Any]]) -> int | None:
    target = norm_text(label)
    best, best_ratio = None, 0.0
    for i, row in enumerate(rows):
        ratio = difflib.SequenceMatcher(None, target, norm_text(row["label"])).ratio()
        if ratio > best_ratio:
            best, best_ratio = i, ratio
    return best if best_ratio >= 0.85 else None


def run_legend(truth: dict[str, Any], images: dict[int, Path]) -> dict[str, Any]:
    spec = truth["legend"]
    size = tuple(truth.get("page_size_pt") or (1224, 792))
    legend = llm.read_legend(images[spec["page"]], page_size=size)  # type: ignore[arg-type]
    rows = spec["line_types"]
    if legend is None:
        return {"score": {"headline": 0.0, "lt_recall_pct": 0.0, "abbr_recall_pct": 0.0, "hallucinated": 0,
                          "failed": True}, "items": []}
    found: set[int] = set()
    matched = correct = 0
    halluc: list[dict[str, Any]] = []
    for lt in legend.line_types:
        i = _match_line_type(lt.label, rows)
        if i is None:
            halluc.append({"kind": "unmatched_line_type", "label": lt.label, "system": lt.system})
            continue
        matched += 1
        if lt.system in rows[i]["systems"]:
            correct += 1
            found.add(i)
        else:
            halluc.append({"kind": "wrong_line_system", "label": lt.label, "system": lt.system,
                           "want": rows[i]["systems"]})
    with_system = [i for i, r in enumerate(rows) if r["systems"]]
    lt_recall = pct(sum(1 for i in with_system if i in found), len(with_system))
    abbr_hits, abbr_present, abbr_correct, missing = 0, 0, 0, []
    # A code is known to the pipeline if it is in `abbreviations` or is the code drawn in a
    # line sample (line_types[].abbreviation + label) — that is where line tokens live.
    by_code: dict[str, list[str]] = {}
    for lt in legend.line_types:
        if lt.abbreviation:
            by_code.setdefault(lt.abbreviation.upper(), []).append(lt.label)
    for code, keywords in spec["abbreviations"].items():
        meanings = [norm_text(m) for m in [legend.abbreviations.get(code), *by_code.get(code, [])] if m]
        meaning = next((m for m in meanings if all(k in m for k in keywords)), meanings[0] if meanings else "")
        ok = bool(meaning) and all(k in meaning for k in keywords)
        abbr_hits += int(ok)
        if meaning:
            abbr_present += 1
            abbr_correct += int(ok)
        if not ok:
            missing.append({"abbr": code, "got": legend.abbreviations.get(code)})
    aliases, no_system = spec["aliases"], set(spec["no_system_tokens"])
    unverified = []
    for token, system in legend.system_aliases.items():
        if token in aliases:
            if system not in aliases[token]:
                halluc.append({"kind": "wrong_alias", "token": token, "system": system, "want": aliases[token]})
        elif token in no_system:
            halluc.append({"kind": "alias_without_system", "token": token, "system": system})
        else:
            unverified.append(f"{token}->{system}")
    score = {
        "lt_recall_pct": lt_recall,
        "lt_precision_pct": pct(correct, matched),
        "abbr_recall_pct": pct(abbr_hits, len(spec["abbreviations"])),
        "abbr_precision_pct": pct(abbr_correct, abbr_present),
        "hallucinated": len(halluc),
        "line_types_returned": len(legend.line_types),
        "aliases_returned": len(legend.system_aliases),
        "unverified_aliases": len(unverified),
    }
    score["headline"] = round(((lt_recall or 0) + (score["abbr_recall_pct"] or 0)) / 2, 1)
    return {"score": score, "items": {"hallucinated": halluc, "abbr_missing": missing, "unverified": unverified}}


def _label_of(item: dict[str, Any], index: int) -> PipeLabel:
    p = item["parse"]
    return PipeLabel(raw=p["raw"], text_ids=[index], bbox=tuple(item["bbox_pt"]), angle=0.0, size_in=p["size"],
                     size_label=size_label(p["size"]), system=p["system"], existing=bool(p["existing"]))


def run_review(truth: dict[str, Any], images: dict[int, Path]) -> dict[str, Any]:
    items = truth["review"]
    size = tuple(truth.get("page_size_pt") or (1224, 792))
    by_page: dict[int, list[int]] = {}
    for i, item in enumerate(items):
        by_page.setdefault(item["page"], []).append(i)
    results: dict[int, PipeLabel] = {}
    for page, idxs in by_page.items():
        labels = [_label_of(items[i], i) for i in idxs]
        region = (min(lab.bbox[0] for lab in labels), min(lab.bbox[1] for lab in labels),
                  max(lab.bbox[2] for lab in labels), max(lab.bbox[3] for lab in labels))
        out = llm.review_labels(images[page], region, labels, page_size=size)  # type: ignore[arg-type]
        results.update(zip(idxs, out))
    verdict_hits = final_hits = 0
    rows = []
    for i, item in enumerate(items):
        lab = results.get(i)
        review = (lab.extra.get("llm_review") if lab is not None else None) or {}
        verdict = review.get("verdict")
        p = item["parse"]
        same = (p["size"], p["system"], bool(p["existing"])) == (item["size"], item["system"], bool(item["existing"]))
        want = "not_a_label" if not item["is_label"] else ("confirmed" if same else "corrected")
        values_ok = lab is not None and (lab.size_in, lab.system, bool(lab.existing)) == (
            item["size"], item["system"], bool(item["existing"]))
        if want == "not_a_label":
            final_ok = verdict_ok = verdict == "not_a_label"
        else:
            verdict_ok = verdict == want and (want == "confirmed" or values_ok)
            final_ok = values_ok
        verdict_hits += int(verdict_ok)
        final_hits += int(final_ok)
        rows.append({"id": item["id"], "want": want, "verdict": verdict, "verdict_ok": verdict_ok,
                     "final_ok": final_ok, "read": review.get("text"), "confidence": review.get("confidence")})
    score = {"verdict_pct": pct(verdict_hits, len(items)), "final_pct": pct(final_hits, len(items)),
             "reviewed": sum(1 for r in rows if r["verdict"] is not None), "items": len(items)}
    score["headline"] = score["verdict_pct"]
    return {"score": score, "items": rows}


def run_symbols(truth: dict[str, Any], images: dict[int, Path], dpi: int) -> dict[str, Any]:
    import cv2

    crops_spec = truth["symbols"]["crops"]
    k = dpi / 72.0
    crops: list[bytes] = []
    for item in crops_spec:
        img = cv2.imread(str(images[item["page"]]), cv2.IMREAD_GRAYSCALE)
        x0, y0, x1, y1 = (v * k for v in item["bbox_pt"])
        pad = max(4.0, 0.2 * max(x1 - x0, y1 - y0))
        crop = img[max(0, int(y0 - pad)): int(y1 + pad) + 1, max(0, int(x0 - pad)): int(x1 + pad) + 1]
        ok, buf = cv2.imencode(".png", crop)
        crops.append(buf.tobytes() if ok else b"")
    candidates = [c for c in FIXTURE_TYPES]
    answers = llm.classify_symbols(crops, candidates)
    rows = [{"id": item["id"], "got": got, "ok": got in item["accept"]} for item, got in zip(crops_spec, answers)]
    score = {"accuracy_pct": pct(sum(r["ok"] for r in rows), len(rows)), "crops": len(rows),
             "answered": sum(1 for r in rows if r["got"] is not None)}
    score["headline"] = score["accuracy_pct"]
    return {"score": score, "items": rows}


def run_raster(truth: dict[str, Any], images: dict[int, Path]) -> dict[str, Any]:
    """Recall of the verified pipe labels (the review set's real labels) in describe_sheet_for_raster.

    The truth is a subset of each sheet's labels, so only recall is measured: a label counts
    when an item with the same size, system and (E) flag lies within 30/1000 of the sheet of
    its true centre.
    """
    page_w, page_h = truth.get("page_size_pt") or (1224, 792)
    wanted = [r for r in truth["review"] if r["is_label"]]
    hits, rows, returned = 0, [], 0
    for page in sorted({r["page"] for r in wanted}):
        out = llm.describe_sheet_for_raster(images[page]) or {}
        found = out.get("pipe_labels") or []
        returned += len(found)
        for item in (r for r in wanted if r["page"] == page):
            x0, y0, x1, y1 = item["bbox_pt"]
            cx, cy = (x0 + x1) / 2 / page_w * 1000, (y0 + y1) / 2 / page_h * 1000
            key = (item["size"], item["system"], bool(item["existing"]))
            ok = any((f.get("size_in"), f.get("system"), bool(f.get("existing"))) == key
                     and math.hypot(f["x"] - cx, f["y"] - cy) <= 30 for f in found)
            hits += int(ok)
            rows.append({"id": item["id"], "ok": ok})
    score = {"recall_pct": pct(hits, len(wanted)), "labels": len(wanted), "labels_returned": returned}
    score["headline"] = score["recall_pct"]
    return {"score": score, "items": rows}


#: Sheet types the orchestrator reads with read_legend (and read_schedule for "schedule").
LEGEND_SHEET_TYPES = ("legend", "schedule", "cover")


def run_project(truth: dict[str, Any], images: dict[int, Path], collector: CallLog) -> dict[str, Any]:
    """The LLM calls ``orchestrator.analyze_document`` makes for a raster set, with costs.

    Every raster sheet's title block is classified; sheets typed legend / schedule / cover get
    ``read_legend`` and schedule sheets also ``read_schedule`` (orchestrator._build_legend).
    """
    size = tuple(truth.get("page_size_pt") or (1224, 792))
    pages = sorted(images)
    sheets: list[dict[str, Any]] = []
    metas = {}
    for page in pages:
        with collector.capture() as events:
            metas[page] = llm.classify_sheet(images[page])
        sheets.append({"page": page, "call": "classify_sheet", **usage_summary(events)})
    for page in pages:
        meta = metas[page]
        if meta is None or meta.sheet_type not in LEGEND_SHEET_TYPES:
            continue
        with collector.capture() as events:
            llm.read_legend(images[page], page_size=size)  # type: ignore[arg-type]
        sheets.append({"page": page, "call": "read_legend", "sheet_type": meta.sheet_type, **usage_summary(events)})
        if meta.sheet_type == "schedule":
            with collector.capture() as events:
                llm.read_schedule(images[page])
            sheets.append({"page": page, "call": "read_schedule", **usage_summary(events)})
    by_call: dict[str, dict[str, float]] = {}
    for row in sheets:
        agg = by_call.setdefault(row["call"], {"calls": 0, "cost": 0.0, "sheets": 0})
        agg["calls"] += row["calls"]
        agg["cost"] = round(agg["cost"] + row["cost"], 4)
        agg["sheets"] += 1
    truth_by_page = {c["page"]: c for c in truth["classify"]}
    ok = sum(1 for p, m in metas.items() if m is not None and p in truth_by_page
             and norm_number(m.sheet_number) == norm_number(truth_by_page[p]["sheet_number"]))
    legend_only = sum(r["cost"] for r in sheets if r["call"] != "read_legend" or r.get("sheet_type") != "schedule")
    score = {"sheets": len(pages), "sheet_numbers_pct": pct(ok, len(pages)), "by_call": by_call,
             "cost_total": round(sum(r["cost"] for r in sheets), 4),
             "cost_without_legend_pass_on_schedule_sheets": round(legend_only, 4)}
    score["headline"] = score["sheet_numbers_pct"]
    return {"score": score, "items": sheets}


def pages_needed(truth: dict[str, Any], tasks: list[str]) -> set[int]:
    pages: set[int] = set()
    if "classify" in tasks or "project" in tasks:
        pages |= {p["page"] for p in truth["classify"]}
    if "schedule" in tasks:
        pages.add(truth["schedule"]["page"])
    if "legend" in tasks:
        pages.add(truth["legend"]["page"])
    if "review" in tasks or "raster" in tasks:
        pages |= {r["page"] for r in truth["review"]}
    if "symbols" in tasks:
        pages |= {s["page"] for s in truth["symbols"]["crops"]}
    return pages


# ----------------------------------------------------------------------------- results file


def load_results(path: Path) -> list[dict[str, Any]]:
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return []


def save_results(path: Path, results: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(results, indent=1, default=str))
    tmp.replace(path)


def run_key(task: str, model: str, effort: str, rep: int) -> str:
    return f"{task}|{model}|{effort}|{rep}"


def estimate(task: str, model: str, results: list[dict[str, Any]]) -> float:
    same = [r["usage"]["cost"] for r in results if r["task"] == task and r["model"] == model]
    if same:
        return max(same) * 1.3
    measured = [(r["usage"]["cost"], r["model"]) for r in results if r["task"] == task and r["usage"]["cost"] > 0]
    if measured:
        cost, other = max(measured)
        return cost * PRICES[model][1] / PRICES[other][1] * 1.5
    return PRIOR_RUN_COST[task] * PRICES[model][1] / PRICES["claude-opus-5-5"][1]


# ----------------------------------------------------------------------------- report


def report(results: list[dict[str, Any]]) -> str:
    lines = []
    for task in TASKS:
        runs = [r for r in results if r["task"] == task]
        if not runs:
            continue
        lines.append(f"\n### {task} ({TASKS[task]})\n")
        metric_keys = [k for k in runs[0]["score"] if k not in ("headline",) and not isinstance(runs[0]["score"][k], (list, dict))]
        head = ["model", "effort", "rep", *metric_keys, "calls", "ms/call", "in tok/call", "out tok/call", "$/call", "$/run"]
        if task in PROJECT_CALLS:
            head.append(f"$/project ({PROJECT_CALLS[task]} calls)")
        lines.append("| " + " | ".join(head) + " |")
        lines.append("|" + "---|" * len(head))
        for r in sorted(runs, key=lambda r: (list(MODELS.values()).index(r["model"]) if r["model"] in MODELS.values() else 9,
                                             r["effort"], r["rep"])):
            u = r["usage"]
            n = max(1, u["calls"])
            per_call = u["cost"] / n
            cells = [r["model"].replace("claude-", ""), r["effort"], str(r["rep"]),
                     *[str(r["score"].get(k)) for k in metric_keys], str(u["calls"]), str(u["ms_mean"]),
                     str(round((u["input_tokens"] + u["cache_write_tokens"] + u["cache_read_tokens"]) / n)),
                     str(round(u["output_tokens"] / n)), f"{per_call:.4f}", f"{u['cost']:.4f}"]
            if task in PROJECT_CALLS:
                cells.append(f"{per_call * PROJECT_CALLS[task]:.3f}")
            lines.append("| " + " | ".join(cells) + " |")
    total = sum(r["usage"]["cost"] for r in results)
    lines.append(f"\nTotal measured spend: ${total:.3f} over {sum(r['usage']['calls'] for r in results)} calls")
    return "\n".join(lines)


# ----------------------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--pdf", type=Path, default=BACKEND.parent / "samples" / "scan_set.pdf")
    ap.add_argument("--truth", type=Path, default=BACKEND / "data" / "llm_eval" / "truth.json")
    ap.add_argument("--work", type=Path, default=BACKEND / "data" / "llm_eval" / "work")
    ap.add_argument("--out", type=Path, default=BACKEND / "data" / "llm_eval" / "results.json")
    ap.add_argument("--tasks", default=",".join(TASKS))
    ap.add_argument("--models", default="haiku,sonnet,opus")
    ap.add_argument("--efforts", default="low,medium")
    ap.add_argument("--rep", type=int, default=1, help="repetition number to run (2 = second sample of a close call)")
    ap.add_argument("--dpi", type=int, default=150, help="render dpi (the pipeline's RENDER_DPI)")
    ap.add_argument("--cap", type=float, default=8.0, help="stop before total measured spend would exceed this ($)")
    ap.add_argument("--force", action="store_true", help="re-run combos already in the results file")
    ap.add_argument("--routed", action="store_true", help="run the shipped routing once (escalation on)")
    ap.add_argument("--dry-run", action="store_true", help="print the plan and cost estimate only")
    ap.add_argument("--report", action="store_true", help="print the tables from the results file and exit")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    for noisy in ("httpx", "httpx2", "anthropic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    results = load_results(args.out)
    if args.report:
        print(report(results))
        return 0
    if not llm.is_available():
        print("ANTHROPIC_API_KEY is not configured (backend/.env or environment)", file=sys.stderr)
        return 2
    truth = json.loads(args.truth.read_text())
    tasks = [t.strip() for t in args.tasks.split(",") if t.strip()]
    unknown = [t for t in tasks if t not in TASKS]
    if unknown:
        ap.error(f"unknown task(s): {unknown}")
    if args.routed:
        plan = [(task, "routed", "routed") for task in tasks]
    else:
        models = [MODELS.get(m.strip(), m.strip()) for m in args.models.split(",") if m.strip()]
        efforts = [e.strip() for e in args.efforts.split(",") if e.strip()]
        plan = [(task, model, effort) for task in tasks for model in models for effort in efforts]
    done = {run_key(r["task"], r["model"], r["effort"], r["rep"]) for r in results}
    plan = [p for p in plan if args.force or run_key(*p, args.rep) not in done]
    spent = sum(r["usage"]["cost"] for r in results)
    est = sum(estimate(t, m if m in PRICES else llm.DEFAULT_ROUTES[TASKS[t]].model, results) for t, m, _ in plan)
    print(f"{len(plan)} runs planned; spent so far ${spent:.3f}; estimated ${est:.2f}; cap ${args.cap:.2f}")
    if args.dry_run:
        for p in plan:
            print("  ", *p)
        return 0

    images = render_pages(args.pdf, args.work, pages_needed(truth, tasks), args.dpi)
    collector = CallLog()
    llm_logger = logging.getLogger("app.pipeline.llm")
    llm_logger.addHandler(collector)
    llm_logger.setLevel(logging.DEBUG)
    llm_logger.propagate = False
    runners: dict[str, Callable[[], dict[str, Any]]] = {
        "classify": lambda: run_classify(truth, images),
        "schedule": lambda: run_schedule(truth, images),
        "legend": lambda: run_legend(truth, images),
        "review": lambda: run_review(truth, images),
        "symbols": lambda: run_symbols(truth, images, args.dpi),
        "raster": lambda: run_raster(truth, images),
        "project": lambda: run_project(truth, {p: images[p] for p in sorted({c["page"] for c in truth["classify"]})},
                                       collector),
    }
    for task, model, effort in plan:
        route_model = None if model == "routed" else model
        priced = route_model or llm.DEFAULT_ROUTES[TASKS[task]].model
        guess = estimate(task, priced, results)
        if spent + guess > args.cap:
            print(f"SKIP {task} {model} {effort}: ${spent:.3f} spent + ~${guess:.3f} would pass the ${args.cap:.2f} cap")
            continue
        llm.reset_state()
        started = time.monotonic()
        raw_dir = args.work / "raw" / f"{task}_{model}_{effort}_{args.rep}".replace("claude-", "")
        with routed(TASKS[task], route_model, None if effort == "routed" else effort, escalate=model == "routed",
                    raw_dir=raw_dir), collector.capture() as events:
            outcome = runners[task]()
        wall = time.monotonic() - started
        usage = usage_summary(events)
        spent += usage["cost"]
        record = {"task": task, "model": model, "effort": effort, "rep": args.rep, "score": outcome["score"],
                  "usage": usage, "wall_s": round(wall, 1), "items": outcome["items"], "at": time.strftime("%Y-%m-%d %H:%M")}
        results = [r for r in results if run_key(r["task"], r["model"], r["effort"], r["rep"]) != run_key(task, model, effort, args.rep)]
        results.append(record)
        save_results(args.out, results)
        print(f"{task:9s} {model:18s} {effort:7s} headline={outcome['score'].get('headline')} "
              f"calls={usage['calls']} ${usage['cost']:.4f} wall={wall:.0f}s total=${spent:.3f}")
    print(report(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
