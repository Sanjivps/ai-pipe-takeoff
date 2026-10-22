"""Full-stack evaluation helpers: upload a generated PDF through the HTTP API, run the REAL
pipeline, and score what the API returns against the generator's ``*.truth.json``.

Used by ``tests/test_e2e.py`` (thresholds) and ``scripts/evaluate.py`` (report).

Everything is scored the way an estimator would see it:

* **Sheets**: sheet number / title / type per page.
* **Pipe** (counted plan views of the truth only): truth polylines are sampled every
  quarter foot; a sample is *covered* when a detected pipe passes within a small
  tolerance at a similar direction (see ``pipe_helpers``). Coverage by a pipe of the
  right system / size decides attribute accuracy. Lengths are the API's ``length_ft``,
  i.e. measured with the **detected** scale — a wrong scale shows up as LF error.
* **Scale**: detected points-per-foot at the centre of each counted truth view (view
  scale, else sheet scale) vs. truth, within 1.5 %; ``flagged`` when the sheet carries a
  scale warning the estimator would see.
* **Fittings**: counts by type inside counted views.
* **Fixtures**: one-to-one matching of detected fixtures to truth fixtures (same type,
  detected box centre on the truth symbol or its tag) in counted views -> precision /
  recall.
* **Reference-only views** (``ViewOut.reference``: an enlarged-plan callout while its
  enlarged sheet is in the takeoff, a repeated plan): their auto items are not counted
  detections, exactly as the takeoff leaves them out (``app.schemas_views``), so they
  neither cover truth pipe nor count as false positives.
* **Takeoff**: the project takeoff endpoint vs. truth totals (new pipe LF, LF by system,
  fixture counts by type, fittings).
"""
from __future__ import annotations

import io
import math
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from pipe_helpers import GENERATED, _in_view, _polylen, _PolyIndex, _sample, load_truth  # noqa: F401

from app.schemas_views import fixture_repeats, reference_view_ids
from app.systems import COMPONENT_TYPES, RISER_TYPE

_NOT_FITTINGS = frozenset({*COMPONENT_TYPES, RISER_TYPE})

VECTOR_VARIANTS = ("set_basic", "plan_rotated", "plan_layers", "plan_exploded", "plan_samestyle",
                   "plan_halfsize", "plan_shx", "plan_outlined")
RASTER_VARIANTS = ("set_raster",)
SCALE_TOL = 0.015


# ============================================================================ running

@dataclass
class DocRun:
    name: str
    project_id: str
    document_id: str
    job: dict
    seconds: float
    messages: list[str]
    sheets: list[dict]
    details: dict[str, dict]  # sheet id -> SheetDetail
    takeoff: dict
    takeoff_with_existing: dict
    project: Optional[dict] = None  # GET /api/projects/{id} after the analysis (stats)


def wait_job(client, job_id: str, timeout: float = 300.0, messages: Optional[list[str]] = None) -> dict:
    deadline = time.monotonic() + timeout
    while True:
        job = client.get(f"/api/jobs/{job_id}").json()
        if messages is not None and job.get("message") and (not messages or messages[-1] != job["message"]):
            messages.append(job["message"])
        if job["status"] in ("done", "error"):
            return job
        if time.monotonic() > deadline:
            raise AssertionError(f"job did not finish in {timeout:.0f}s: {job}")
        time.sleep(0.05)


def run_document(client, pdf: Path, name: Optional[str] = None, timeout: float = 300.0) -> DocRun:
    """Create a project, upload ``pdf``, wait for the analysis job, fetch everything."""
    name = name or pdf.stem
    pid = client.post("/api/projects", json={"name": f"E2E {name}"}).json()["id"]
    t0 = time.perf_counter()
    r = client.post(f"/api/projects/{pid}/documents",
                    files={"file": (pdf.name, io.BytesIO(pdf.read_bytes()), "application/pdf")})
    assert r.status_code == 201, r.text
    body = r.json()
    messages: list[str] = []
    job = wait_job(client, body["job"]["id"], timeout, messages)
    seconds = time.perf_counter() - t0
    sheets = client.get(f"/api/projects/{pid}/sheets").json()
    details = {s["id"]: client.get(f"/api/sheets/{s['id']}").json() for s in sheets}
    takeoff = client.get(f"/api/projects/{pid}/takeoff").json()
    takeoff_all = client.get(f"/api/projects/{pid}/takeoff?include_existing=true").json()
    project = client.get(f"/api/projects/{pid}").json()
    return DocRun(name, pid, body["document"]["id"], job, seconds, messages, sheets, details, takeoff, takeoff_all,
                  project)


# ============================================================================ scoring

def _counted_views(tp: dict) -> list[dict]:
    return [v for v in tp["views"] if v.get("counted") and v.get("pts_per_ft")]


def _view_at(views: list[dict], p) -> Optional[dict]:
    for v in views:
        if _in_view(p, v):
            return v
    return None


def _mid(pts) -> tuple[float, float]:
    """Point halfway along a polyline."""
    half = _polylen(pts) / 2.0
    for a, b in zip(pts[:-1], pts[1:]):
        L = math.dist(a, b)
        if L >= half and L > 0:
            t = half / L
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        half -= L
    return (float(pts[-1][0]), float(pts[-1][1]))


def detected_ppf(sheet: dict, x: float, y: float) -> Optional[float]:
    """Scale the API applies at a point: first view containing it with a numeric scale, else the sheet's."""
    for v in sheet.get("views", []):
        x0, y0, x1, y1 = v["bbox"]
        if x0 <= x <= x1 and y0 <= y <= y1:
            if v["scale"].get("nts"):
                return None
            if v["scale"].get("pts_per_ft"):
                return float(v["scale"]["pts_per_ft"])
            break
    ppf = sheet["scale"].get("pts_per_ft")
    return float(ppf) if ppf else None


def _fixture_match(det: dict, tf: dict, margin: float) -> bool:
    cx = (det["bbox"][0] + det["bbox"][2]) / 2
    cy = (det["bbox"][1] + det["bbox"][3]) / 2
    for box in (tf["bbox"], tf.get("tag_bbox")):
        if box and box[0] - margin <= cx <= box[2] + margin and box[1] - margin <= cy <= box[3] + margin:
            return True
    return False


class _Reference:
    """Which auto items of one sheet sit in reference-only views (the takeoff's rule)."""

    def __init__(self, sheet: dict, included_numbers: Optional[list[str]]) -> None:
        numbers = included_numbers if included_numbers is not None else [sheet.get("sheet_number") or ""]
        self.all, self.fixtures = reference_view_ids(sheet.get("views", []), sheet.get("sheet_number"), numbers)

    def skip(self, item: dict, fixture: bool = False) -> bool:
        vid = item.get("view_id")
        if item.get("source", "auto") == "manual" or vid is None:
            return False
        if vid in self.all:
            return True
        return fixture and vid in self.fixtures and fixture_repeats(self.fixtures[vid], item.get("tag"))


def score_sheet(tp: dict, sheet: dict, detail: dict, included_numbers: Optional[list[str]] = None) -> dict[str, Any]:
    """Score one sheet. ``included_numbers``: sheet numbers in the takeoff (decides whether
    an enlarged-plan callout is reference-only); None = only this sheet, so callouts to
    other sheets count as on a lone uploaded plan."""
    ref = _Reference(sheet, included_numbers)
    m: dict[str, Any] = {
        "sheet": tp["sheet_number"],
        "number_ok": (sheet.get("sheet_number") or "") == tp["sheet_number"],
        "title_ok": (sheet.get("title") or "").upper() == tp["title"].upper(),
        "type_ok": sheet.get("sheet_type") == tp["sheet_type"],
        "detected": {k: sheet.get(k) for k in ("sheet_number", "title", "sheet_type", "status")},
        "warnings": list(sheet.get("warnings", [])),
    }
    counted = _counted_views(tp)
    m["counted"] = bool(counted)
    if not counted:
        return m

    # ---- scale
    scale_rows = []
    for v in counted:
        cx, cy = (v["bbox"][0] + v["bbox"][2]) / 2, (v["bbox"][1] + v["bbox"][3]) / 2
        det = detected_ppf(sheet, cx, cy)
        ok = det is not None and abs(det / v["pts_per_ft"] - 1.0) <= SCALE_TOL
        scale_rows.append({"truth": v["pts_per_ft"], "detected": det, "ok": ok})
    m["scale"] = scale_rows
    m["scale_ok"] = all(r["ok"] for r in scale_rows)
    m["scale_flagged"] = (
        bool(sheet["scale"].get("warning"))
        or any(v["scale"].get("warning") for v in sheet["views"])
        or any("scale" in w.lower() for w in sheet.get("warnings", []))
    )
    m["scale_source"] = sheet["scale"].get("source")

    # ---- pipe
    text = 7.0 * (tp["page_width"] / 2592.0 if tp["page_width"] < 2000 else 1.0)
    tol = max(1.0, 0.3 * text)
    det_pipes = [p for p in detail["pipes"] if not ref.skip(p)]
    m["reference_items"] = {
        "pipes": len(detail["pipes"]) - len(det_pipes),
        "fittings": sum(1 for f in detail["fittings"] if ref.skip(f)),
        "fixtures": sum(1 for f in detail["fixtures"] if ref.skip(f, fixture=True)),
    }
    didx = _PolyIndex([p["points"] for p in det_pipes])
    tidx = _PolyIndex([p["points"] for p in tp["pipes"]])
    truth_pipes = [p for p in tp["pipes"] if p.get("counted")]
    tot = cov = sys_ok = size_ok = full_ok = 0.0
    for t in truth_pipes:
        ppf = next(v for v in counted if v["index"] == t["view_index"])["pts_per_ft"]
        for x, y, ux, uy, w in _sample(t["points"], 0.25 * ppf):
            wf = w / ppf
            tot += wf
            hits = didx.covering(x, y, ux, uy, tol)
            if not hits:
                continue
            cov += wf
            sys_ok += wf * any(det_pipes[h]["system"] == t["system"] for h in hits)
            size_ok += wf * any(det_pipes[h]["size_in"] == t["size_in"] for h in hits)
            full_ok += wf * any(det_pipes[h]["system"] == t["system"] and det_pipes[h]["size_in"] == t["size_in"]
                                and det_pipes[h]["existing"] == t["existing"] for h in hits)
    truth_lf: Counter = Counter()
    for t in truth_pipes:
        truth_lf[_key(t["system"], t["size_in"], t["existing"])] += t["length_ft"]
    det_lf: Counter = Counter()
    fp = unmeasured = 0.0
    for p in det_pipes:
        v = _view_at(counted, _mid(p["points"]))
        if v is None:
            continue
        L = p["length_ft"]
        if L is None:
            unmeasured += _polylen(p["points"]) / v["pts_per_ft"]
            continue
        det_lf[_key(p["system"], p["size_in"], p["existing"])] += L
        ppf_det = _polylen(p["points"]) / L if L > 0 else v["pts_per_ft"]
        for x, y, ux, uy, w in _sample(p["points"], 0.25 * v["pts_per_ft"]):
            if not tidx.covering(x, y, ux, uy, tol):
                fp += w / ppf_det
    T = sum(truth_lf.values())
    D = sum(det_lf.values())
    within = sum(lf for k, lf in truth_lf.items() if abs(det_lf.get(k, 0.0) - lf) <= 0.03 * lf)
    m.update({
        "truth_lf": T, "det_lf": D, "lf_err": (D - T) / T if T else 0.0, "unmeasured_lf": unmeasured,
        "recall": cov / tot if tot else 1.0, "sys_acc": sys_ok / tot if tot else 1.0,
        "size_acc": size_ok / tot if tot else 1.0, "full_acc": full_ok / tot if tot else 1.0,
        "fp_lf": fp, "keys_within_3pct": within / T if T else 1.0,
        "truth_lf_by_key": dict(truth_lf), "det_lf_by_key": dict(det_lf),
    })

    # ---- fittings (counted views, new + existing)
    m["truth_fittings"] = dict(Counter(f["type"] for f in tp["fittings"] if f.get("counted")))
    # pipe fittings only: in-line components and riser marks are scored on their own (score_components)
    fits = [f for f in detail["fittings"] if f["type"] not in _NOT_FITTINGS and not ref.skip(f)]
    m["det_fittings"] = dict(Counter(f["type"] for f in fits if _view_at(counted, (f["x"], f["y"]))))
    m["truth_fittings_existing"] = sum(1 for f in tp["fittings"] if f.get("counted") and f.get("existing"))
    m["det_fittings_existing"] = sum(1 for f in fits if f.get("existing") and _view_at(counted, (f["x"], f["y"])))

    # ---- fixtures (counted views)
    truth_fx = [f for f in tp["fixtures"] if f.get("counted")]
    det_fx = [f for f in detail["fixtures"] if not ref.skip(f, fixture=True)
              and _view_at(counted, ((f["bbox"][0] + f["bbox"][2]) / 2, (f["bbox"][1] + f["bbox"][3]) / 2))]
    margin = 0.5 * text
    used: set[int] = set()
    matched = 0
    for tf in truth_fx:
        for j, d in enumerate(det_fx):
            if j not in used and d["type"] == tf["type"] and _fixture_match(d, tf, margin):
                used.add(j)
                matched += 1
                break
    m.update({
        "truth_fixtures": len(truth_fx), "det_fixtures": len(det_fx), "fixtures_matched": matched,
        "fixture_precision": matched / len(det_fx) if det_fx else 1.0,
        "fixture_recall": matched / len(truth_fx) if truth_fx else 1.0,
        "truth_fixtures_by_type": dict(Counter(f["type"] for f in truth_fx)),
        "det_fixtures_by_type": dict(Counter(f["type"] for f in det_fx)),
    })
    return m


def _key(system: str, size: Optional[float], existing: bool) -> str:
    return f"{system}|{'none' if size is None else format(float(size), 'g')}|{'E' if existing else 'N'}"


@dataclass
class DocScore:
    name: str
    sheets: list[dict] = field(default_factory=list)
    totals: dict[str, Any] = field(default_factory=dict)
    takeoff: dict[str, Any] = field(default_factory=dict)


def score_document(run: DocRun, truth: Optional[dict] = None) -> DocScore:
    truth = truth or load_truth(run.name)
    by_page = {s["page_index"]: s for s in run.sheets}
    included = [s["sheet_number"] for s in run.sheets if s.get("included") and s.get("sheet_number")]
    out = DocScore(run.name)
    for tp in truth["pages"]:
        sheet = by_page.get(tp["index"])
        assert sheet is not None, f"{run.name}: no sheet for page {tp['index']}"
        out.sheets.append(score_sheet(tp, sheet, run.details[sheet["id"]], included))
    out.totals = combine(out.sheets)
    out.takeoff = score_takeoff(truth, run)
    return out


def combine(sheets: list[dict]) -> dict[str, Any]:
    ms = [m for m in sheets if m.get("counted")]
    out: dict[str, Any] = {
        "sheets": len(sheets),
        "number_ok": sum(m["number_ok"] for m in sheets),
        "title_ok": sum(m["title_ok"] for m in sheets),
        "type_ok": sum(m["type_ok"] for m in sheets),
    }
    if not ms:
        return out
    T = sum(m["truth_lf"] for m in ms)
    out.update({"truth_lf": T, "det_lf": sum(m["det_lf"] for m in ms)})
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
    out["fittings_truth_total"], out["fittings_det_total"] = sum(tf.values()), sum(df.values())
    nt = sum(m["truth_fixtures"] for m in ms)
    nd = sum(m["det_fixtures"] for m in ms)
    nm = sum(m["fixtures_matched"] for m in ms)
    out.update({"fixture_precision": nm / nd if nd else 1.0, "fixture_recall": nm / nt if nt else 1.0,
                "fixtures_truth": nt, "fixtures_det": nd})
    out["scale_ok"] = sum(m["scale_ok"] for m in ms)
    out["scale_views"] = len(ms)
    out["scale_unresolved"] = [m["sheet"] for m in ms if not m["scale_ok"] and not m["scale_flagged"]]
    return out


def score_takeoff(truth: dict, run: DocRun) -> dict[str, Any]:
    """Takeoff endpoint vs. truth (new pipe only by default; riser/detail items excluded)."""
    new_lf: Counter = Counter()
    fixtures: Counter = Counter()
    fittings_new = 0
    for tp in truth["pages"]:
        counted = _counted_views(tp)
        for p in tp["pipes"]:
            if p.get("counted") and p.get("length_ft") and not p["existing"]:
                new_lf[p["system"]] += p["length_ft"]
        fixtures.update(f["type"] for f in tp["fixtures"] if f.get("counted"))
        fittings_new += sum(1 for f in tp["fittings"] if f.get("counted") and not f.get("existing")
                            and _view_at(counted, (f["x"], f["y"])))
    t = run.takeoff
    det_fixtures: Counter = Counter()
    for line in t["lines"]:
        if line["category"] == "fixture":
            det_fixtures[line["item_type"]] += int(round(line["quantity"]))
    truth_total = sum(new_lf.values())
    # plan pipe only (vertical riser lines are scored on their own) and pipe fittings only
    vertical: Counter = Counter()
    for line in t["lines"]:
        if line["category"] == "pipe" and line.get("item_type") == RISER_TYPE and not line["existing"]:
            vertical[line["system"]] += line["quantity"]
    plan_total = round(t["summary"]["total_pipe_ft"] - sum(vertical.values()), 2)
    components = sum(int(round(line["quantity"])) for line in t["lines"]
                     if line["category"] == "fitting" and line.get("item_type") in COMPONENT_TYPES)
    return {
        "truth_new_lf": truth_total,
        "takeoff_new_lf": plan_total,
        "takeoff_vertical_lf": round(sum(vertical.values()), 2),
        "lf_err": (plan_total - truth_total) / truth_total if truth_total else 0.0,
        "truth_by_system": {k: round(v, 2) for k, v in new_lf.items()},
        "takeoff_by_system": {k: round(v - vertical.get(k, 0.0), 2) for k, v in t["summary"]["by_system_ft"].items()},
        "truth_fixtures": dict(fixtures), "takeoff_fixtures": dict(det_fixtures),
        "truth_fittings_new": fittings_new, "takeoff_fittings": t["summary"]["fittings"] - components,
        "warnings": t["warnings"],
    }


# ============================================================================ overlay

def overlay_hits(pdf_bytes: bytes, page_number: int, truth_page: dict, system_colors: dict[str, str],
                 dpi: int = 72) -> tuple[int, int]:
    """Sample truth pipe centrelines (counted, new) on a marked-up PDF page and count how many
    land on overlay ink of the pipe's system color. Returns (hits, samples)."""
    import numpy as np

    from app.pipeline import pdf_engine

    with pdf_engine.PDF_LOCK, pdf_engine.PdfFile(pdf_bytes) as doc:
        img = doc.load_page(page_number).render(dpi).astype(int)
    zoom = dpi / 72.0
    hits = n = 0
    for p in truth_page["pipes"]:
        if not p.get("counted") or p["existing"]:
            continue
        color = system_colors[p["system"]].lstrip("#")
        want = np.array([int(color[i:i + 2], 16) for i in (0, 2, 4)])
        dom = int(np.argmax(want))
        for x, y, *_ in _sample(p["points"], 12.0)[1:-1:3]:
            n += 1
            px, py = int(round(x * zoom)), int(round(y * zoom))
            win = img[max(0, py - 2): py + 3, max(0, px - 2): px + 3].reshape(-1, 3)
            sat = win.max(axis=1) - win.min(axis=1)
            ok = (sat > 30) & (np.argmax(win, axis=1) == dom)
            hits += bool(ok.any())
    return hits, n
