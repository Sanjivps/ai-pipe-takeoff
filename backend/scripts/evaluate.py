#!/usr/bin/env python
"""Full-stack accuracy report: the real pipeline behind the HTTP API vs. ground truth.

Every generated variant (``backend/tests/fixtures/generated/<name>.pdf``) is uploaded to
an in-process API instance (isolated temporary DATA_DIR, vision LLM disabled), analyzed by
the real pipeline, read back through the API and scored against ``<name>.truth.json``
with the rules in ``tests/e2e_helpers.py``.

    backend/.venv/bin/python backend/scripts/evaluate.py                # all variants, print
    backend/.venv/bin/python backend/scripts/evaluate.py set_basic -v   # per-sheet rows
    backend/.venv/bin/python backend/scripts/evaluate.py --write        # also write docs/ACCURACY.md

Columns (LF-weighted over the truth's counted plan views):
  LF err   (detected LF - truth LF) / truth LF, lengths measured with the DETECTED scale
  recall   share of truth LF covered by a detected pipe
  system   share of truth LF covered by a pipe of the right system;  size: ... right size
  FP       detected LF on no truth pipe / truth LF
  scale    counted views whose detected scale is within 1.5 % of the truth
  fittings detected / truth fitting count;  fixtures: precision / recall

Items the API puts in a reference-only view (``ViewOut.reference``: an enlarged-plan callout
while its enlarged sheet is in the takeoff, a repeated plan) are not counted detections - the
takeoff leaves them out - so they neither cover truth pipe nor count as false positives.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
for p in (BACKEND, BACKEND / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

ALL_VARIANTS = ("set_basic", "plan_rotated", "plan_layers", "plan_exploded", "plan_samestyle", "plan_halfsize",
                "plan_shx", "plan_outlined", "set_raster", "set_extended", "set_extended_outlined",
                "set_extended_raster", "set_landlord", "plan_nonpipe", "plan_nonpipe_same", "plan_nonpipe_outlined",
                "set_nonpipe")
DESCRIPTIONS = {
    "set_basic": "7-sheet set (cover, legend, plans, enlarged plan + risers, schedules, mechanical)",
    "plan_rotated": "plan page with /Rotate 90",
    "plan_layers": "one pen for all pipe, systems only on CAD layers",
    "plan_exploded": "sloppy CAD: pipes exploded into short pieces",
    "plan_samestyle": "every system drawn with the same pen",
    "plan_halfsize": "half-size print: note says 1/4\" but drawn at 1/8\"",
    "plan_shx": "all text except pipe labels is stroked SHX linework, no text layer for it (read with OCR)",
    "plan_outlined": "half-size print with every glyph drawn as a filled outline, no text layer (read with OCR)",
    "set_raster": "the 7-sheet set as ~170 dpi scanned images (raster only), traced from the image",
    "set_extended": "two-level 7-sheet set: risers, valves / in-line components, materials, keyed notes, "
                    "enlarged-plan callouts (reference-only piping on the level plans)",
    "set_extended_outlined": "set_extended printed half size on 11x17, every glyph a filled outline, no text layer "
                             "(read with OCR)",
    "set_extended_raster": "set_extended printed half size on 11x17 and flattened to ~200 dpi grayscale scans "
                           "(raster only), traced from the image",
    "set_landlord": "set_basic plus a landlord coordination sheet (MEP1.0) stamped FOR REFERENCE ONLY, all M/E/P "
                    "work by the landlord: it must stay out of the takeoff",
    "plan_nonpipe": "plan with non-pipe linework in piping pens: grid lines (one beside a labelled main), north arrow, "
                    "title underline, electrical panels, rooftop unit; a labelled looped header must stay",
    "plan_nonpipe_same": "plan_nonpipe with one pen for all piping and every line printed as loose segments",
    "plan_nonpipe_outlined": "plan_nonpipe printed half size, every glyph a filled outline (grid names read with OCR)",
    "set_nonpipe": "legend, plan and mechanical plan with the legend's pens collapsed onto two plain pens, loose "
                   "segments, the plan_nonpipe graphics and an electrical one-line diagram in a piping pen",
}

NOTE_EXTRA = {
    "set_landlord": ". MEP1.0's view is reference-only in the truth: the takeoff must equal set_basic's.",
    "set_extended": ". Pipe drawn across a callout boundary is split on it (the part outside counts); items inside "
                    "the callouts are reference-only and are not scored as detections.",
}


def _pct(v: float) -> str:
    return f"{100 * v:.1f}%"


def _row(name: str, t: dict, seconds: float | None) -> dict[str, str]:
    if "truth_lf" not in t:
        return {"name": name}
    if t["recall"] == 0 and t["det_lf"] == 0 and t.get("manual"):  # scan left for manual takeoff
        return {"name": name, "truth_lf": f"{t['truth_lf']:.1f}", "lf_err": "manual", "recall": "–", "system": "–",
                "size": "–", "fp": "–", "scale": "–", "fittings": "–", "fixtures": "manual",
                "time": "" if seconds is None else f"{seconds:.1f}s"}
    n_scale = t.get("scale_views", 1)
    n_scale_ok = t["scale_ok"] if isinstance(t["scale_ok"], int) and not isinstance(t["scale_ok"], bool) \
        else int(bool(t["scale_ok"]))
    no_fixtures = t.get("fixtures_det", t.get("det_fixtures", 0)) == 0
    return {
        "name": name,
        "truth_lf": f"{t['truth_lf']:.1f}",
        "lf_err": "no scale" if t["det_lf"] == 0 else f"{100 * t['lf_err']:+.1f}%",
        "recall": _pct(t["recall"]),
        "system": _pct(t["sys_acc"]),
        "size": _pct(t["size_acc"]),
        "fp": _pct(t.get("fp_ratio", t.get("fp_lf", 0.0) / t["truth_lf"] if t["truth_lf"] else 0.0)),
        "scale": f"{n_scale_ok}/{n_scale}",
        "fittings": f"{t.get('fittings_det_total', sum(t['det_fittings'].values()))}/"
                    f"{t.get('fittings_truth_total', sum(t['truth_fittings'].values()))}",
        "fixtures": "– / 0.0%" if no_fixtures and t["fixture_recall"] < 1 else
                    f"{_pct(t['fixture_precision'])} / {_pct(t['fixture_recall'])}",
        "time": "" if seconds is None else f"{seconds:.1f}s",
    }


COLS = [("name", "Variant / sheet", 26), ("truth_lf", "Truth LF", 9), ("lf_err", "LF err", 8), ("recall", "Recall", 7),
        ("system", "System", 7), ("size", "Size", 7), ("fp", "FP", 6), ("scale", "Scale", 6),
        ("fittings", "Fittings", 9), ("fixtures", "Fixtures P / R", 16), ("time", "Time", 6)]


def _text_line(r: dict[str, str]) -> str:
    return " ".join(f"{r.get(k, '-'):>{w}}" if k != "name" else f"{r.get(k, ''):<{w}}" for k, _, w in COLS)


def _md_line(r: dict[str, str]) -> str:
    return "| " + " | ".join(r.get(k, "–") or "–" for k, _, _ in COLS) + " |"


def evaluate(names: list[str], verbose: bool) -> tuple[list[dict[str, str]], list[str]]:
    from fastapi.testclient import TestClient

    from app import jobs
    from app.main import create_app
    from e2e_helpers import GENERATED, run_document, score_document

    rows: list[dict[str, str]] = []
    notes: list[str] = []
    with tempfile.TemporaryDirectory(prefix="takeoff-eval-") as data:
        os.environ.update({
            "DATA_DIR": data, "DATABASE_URL": f"sqlite:///{data}/app.db", "LLM_DISABLED": "1",
            "ANTHROPIC_API_KEY": "", "ALLOWED_HOSTS": "localhost,127.0.0.1,testserver", "APP_PASSWORD": "", "FRONTEND_DIST": str(Path(data) / "no-dist"),
        })
        with TestClient(create_app()) as client:
            for name in names:
                run = run_document(client, GENERATED / f"{name}.pdf", name, timeout=3600)  # scans: OCR
                score = score_document(run)
                t = score.totals
                # scans that could not be traced are left for manual takeoff (nothing scored)
                t["manual"] = all(s["is_raster"] and not s.get("has_vector") for s in run.sheets)
                row = _row(name, t, run.seconds)
                if "truth_lf" not in row:
                    row.update({"truth_lf": "–", "time": f"{run.seconds:.1f}s"})
                rows.append(row)
                if verbose and not t["manual"]:
                    for m in score.sheets:
                        if m.get("counted"):
                            sm = {**m, "scale_ok": all(r["ok"] for r in m["scale"]),
                                  "fittings_det_total": sum(m["det_fittings"].values()),
                                  "fittings_truth_total": sum(m["truth_fittings"].values()),
                                  "fp_ratio": m["fp_lf"] / m["truth_lf"] if m["truth_lf"] else 0.0}
                            rows.append(_row(f"  {m['sheet']}", sm, None))
                meta_ok = f"{t['number_ok']}/{t['sheets']} numbers, {t['title_ok']}/{t['sheets']} titles, " \
                          f"{t['type_ok']}/{t['sheets']} types"
                tk = score.takeoff
                notes.append(
                    f"**{name}** — {DESCRIPTIONS.get(name, '')}. Sheet info: {meta_ok}; "
                    f"takeoff new pipe {tk['takeoff_new_lf']:.1f} LF vs truth {tk['truth_new_lf']:.1f} LF; "
                    f"job: “{run.job['message']}”" + NOTE_EXTRA.get(name, "")
                )
                if (extra := _extended_note(name, run)) is not None:
                    notes.append(extra)
        jobs.shutdown(wait=True)
    return rows, notes


def _extended_note(name: str, run) -> "str | None":
    """Risers, valves and couplings for a set whose truth has them (scripts/eval_risers.py)."""
    import json

    from e2e_helpers import GENERATED

    truth = json.loads((GENERATED / f"{name}.truth.json").read_text(encoding="utf-8"))
    if "extended" not in truth:
        return None
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    from eval_risers import score as score_extended

    r = score_extended(truth, run)
    c, m, v, k = r["components"], r["risers"], r["vertical"], r["couplings"]
    return (f"**{name}** risers, valves, couplings — valves / in-line components "
            f"{c.get('found', 0)}/{c.get('truth', 0)} found ({c.get('type_ok', 0)} right type, "
            f"{c.get('system_ok', 0)} right system, {c.get('size_ok', 0)} right size, "
            f"{c.get('false_positive', 0)} false); riser marks {m.get('found', 0)}/{m.get('truth', 0)}; "
            f"vertical pipe {v['takeoff_total']:.1f} LF vs truth {v['truth_total']:.1f} LF "
            f"({'exact by system and size' if v['exact'] else 'differs'}); couplings {k['takeoff_total']} vs truth "
            f"{k['truth_total']} ({k['rows_matching']}/{k['rows']} material / system / size rows equal)")


METHODOLOGY = """## Methodology

* **Inputs.** Synthetic drawing sets from `backend/tests/fixtures/synth` (committed under
  `backend/tests/fixtures/generated/`), drawn like the client's real set: inline pipe labels
  (`2"V`, `(E)4"S`, `1 1/4"CD`, `(E)1"G (84.5 CFH)`), dashed vents, tagged fixtures, keyed
  notes, isometric risers marked `SCALE: NONE`, schedules and a legend sheet. The generator
  writes exact ground truth for every pipe run, fitting, fixture, view and scale.
* **Full stack.** Each PDF is uploaded through the HTTP API to a fresh, isolated instance;
  the real pipeline runs as a background job (vision LLM disabled, so the numbers are what
  geometry alone achieves); results are read back through the API exactly as the web app
  sees them.
* **Pipe.** Only the truth's counted plan views (not risers / details). Truth centrelines
  are sampled every quarter foot; a sample is covered when a detected pipe runs within
  0.3 text heights at a similar direction. *System* / *Size* = share of truth LF covered by
  a pipe with the right system / size. *LF err* uses the lengths the API reports, i.e.
  measured with the **detected** scale, so scale mistakes show up here.
* **Scale.** Detected points-per-foot at the centre of each counted view vs. truth (±1.5 %).
* **Fittings.** Detected vs. truth counts inside counted views (per type in the tests).
* **Fixtures.** One-to-one matching (same type, detection centred on the truth symbol or its
  tag) inside counted plan views; tags repeated on riser diagrams are not counted.
* **Reference-only views.** Detected pipe, fittings and fixtures in a view the API marks
  reference-only (an enlarged-plan callout on a level plan while the enlarged sheet is in the
  takeoff, a repeated plan) are left out of every column, exactly as the takeoff leaves them
  out; pipe drawn across a callout boundary is split on it, so the part outside counts.
* **Takeoff.** The project takeoff endpoint (new work; existing `(E)` reported separately)
  is compared with the truth totals by system.

The same scoring backs `backend/tests/test_e2e.py`, which fails the build below: total LF
within 3 %, ≥ 95 % of LF on the right system, ≥ 90 % on the right size, fitting counts within
10 % per type, fixtures ≥ 95 % precision and recall.

Synthetic sets are clean by construction; real CAD exports are messier. The client's scanned
set (`samples/scan_set.pdf`, ~170 dpi) is traced the same way as `set_raster`; its results are
reported against the vector copy of the same sheets in `docs/SCANNED.md` — see *Limitations*
in the README.
"""


def write_markdown(rows: list[dict[str, str]], notes: list[str], path: Path) -> None:
    header = "| " + " | ".join(t for _, t, _ in COLS) + " |"
    sep = "|" + "|".join("---" if k == "name" else "---:" for k, _, _ in COLS) + "|"
    body = "\n".join(_md_line(r) for r in rows)
    text = f"""# Accuracy

Full-stack results of the automatic takeoff on the synthetic test sets, generated by
`backend/scripts/evaluate.py` on {date.today().isoformat()} (`make eval`).

{header}
{sep}
{body}

LF err = measured length vs. truth with the detected scale · Recall / System / Size = share
of truth pipe length found / on the right system / of the right size · FP = detected length
that matches no truth pipe · Scale = views with the right scale · Fittings = detected / truth ·
Fixtures = precision / recall. Times are wall-clock upload-to-done on a laptop.

## Notes per set

{chr(10).join(f"* {n}" for n in notes)}

* **plan_shx**: the title block, scale notes, dimensions and fixture tags are stroked
  single-line (SHX) linework with no text layer. ``stroke_text`` groups the letter-sized strokes
  into text lines, draws them (thickened) into a compact image and reads it with the local OCR;
  the strokes read leave the linework. The sheet is then analyzed like its text-layer twin
  plan_layers (same sheet number, title, scale from the scale note, counts); the sheet says the
  text was read from the image.
* **set_raster**: scanned sheets are traced from the image (``raster_extract``: lines, dashes and
  line weights, tag circles, local OCR of labels, tags and title blocks at 2x the scan resolution)
  and analyzed like vector sheets; every item is flagged for review (“Detected from a scanned
  image — check sizes and runs”). Sheets that cannot be traced stay flagged for manual takeoff.
  Building and sheet linework (walls, grid lines, ductwork, fixture / equipment outlines, title
  bars) is set aside as background before the pipe pens are classified; without that step the
  same set measured +93.8 % LF, 95.9 % recall, 98.5 % FP and 386/135 fittings (docs/SCANNED.md).
* **set_extended_raster**: the extended set printed half size and scanned at ~200 dpi (thinner
  pens, tags and riser circles a few pixels across, pipes within a wall's thickness of walls and
  of each other). Wall faces pair by pen, labels protect only their own stroke, leaders, revision
  clouds and symbol fragments are set aside, and enlarged-plan callouts close; before that work
  the same scan measured +110 % LF and 133.7 % FP (docs/SCANNED.md). Every item is flagged for
  review.
* **set_extended / set_extended_outlined**: every size change on the restroom plans is labelled
  on the drawing (the truth used to state sizes the drawing did not show, which capped size at
  90.6 % / 85.9 %).

{METHODOLOGY}"""
    path.write_text(text, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("names", nargs="*", help=f"variants (default: {' '.join(ALL_VARIANTS)})")
    ap.add_argument("-v", "--verbose", action="store_true", help="per-sheet rows")
    ap.add_argument("--write", action="store_true", help="write docs/ACCURACY.md (with per-sheet rows)")
    args = ap.parse_args(argv)
    import logging

    logging.disable(logging.WARNING)
    t0 = time.perf_counter()
    rows, notes = evaluate(args.names or list(ALL_VARIANTS), args.verbose or args.write)
    print(" ".join(f"{t:>{w}}" if k != "name" else f"{t:<{w}}" for k, t, w in COLS))
    for r in rows:
        print(_text_line(r))
    print(f"\n{len(rows)} rows in {time.perf_counter() - t0:.1f}s")
    if args.write:
        out = REPO / "docs" / "ACCURACY.md"
        write_markdown(rows, notes, out)
        print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
