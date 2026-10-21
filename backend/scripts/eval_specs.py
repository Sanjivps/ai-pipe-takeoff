#!/usr/bin/env python
"""Materials, specification rules, notes and schedule cross-checks vs the extended synthetic
truth, through the real pipeline behind the HTTP API (isolated DATA_DIR, AI off).

    backend/.venv/bin/python backend/scripts/eval_specs.py                         # set_extended
    backend/.venv/bin/python backend/scripts/eval_specs.py set_extended_outlined   # OCR'd half-size print
    backend/.venv/bin/python backend/scripts/eval_specs.py set_extended_raster     # ~200 dpi scan

Scoring rules: ``tests/specs_truth.py``.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
for p in (BACKEND, BACKEND / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


def evaluate(name: str) -> dict:
    from fastapi.testclient import TestClient

    from app import jobs
    from app.main import create_app
    from e2e_helpers import GENERATED, run_document
    from pipe_helpers import load_truth
    from specs_truth import score_materials, score_notes, score_rules, score_schedule, score_sections

    with tempfile.TemporaryDirectory(prefix="specs-eval-") as data:
        os.environ.update({
            "DATA_DIR": data, "DATABASE_URL": f"sqlite:///{data}/app.db", "LLM_DISABLED": "1",
            "ANTHROPIC_API_KEY": "", "ALLOWED_HOSTS": "localhost,127.0.0.1,testserver", "APP_PASSWORD": "",
            "FRONTEND_DIST": str(Path(data) / "no-dist"),
        })
        with TestClient(create_app()) as client:
            t0 = time.perf_counter()
            run = run_document(client, GENERATED / f"{name}.pdf", name, timeout=3600)
            truth = load_truth(name)
            notes = {s["id"]: client.get(f"/api/sheets/{s['id']}/notes").json() for s in run.sheets}
            rules = client.get(f"/api/projects/{run.project_id}/material-rules").json()
            out = {
                "variant": name, "seconds": round(time.perf_counter() - t0, 1),
                "rules": score_rules(truth, rules["rules"]),
                "sections": score_sections(truth, rules["sections"]),
                "materials": score_materials(truth, run),
                "notes": score_notes(truth, run, notes),
                "schedule": score_schedule(truth, run, notes),
            }
        jobs.wait_all(30)
        jobs.shutdown(wait=True)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("variants", nargs="*", default=["set_extended"])
    args = ap.parse_args(argv)
    for name in args.variants:
        print(json.dumps(evaluate(name), indent=1, default=lambda v: round(v, 4) if isinstance(v, float) else str(v)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
