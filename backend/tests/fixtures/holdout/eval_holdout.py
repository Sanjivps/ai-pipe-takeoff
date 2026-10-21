#!/usr/bin/env python
"""Run the REAL pipeline (in-process API, vision LLM disabled) on the hold-out sheets and
score them against their truth with the same rules as ``tests/e2e_helpers.py``.

    backend/.venv/bin/python backend/tests/fixtures/holdout/eval_holdout.py [name ...] [--json out.json]
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[2]
for p in (BACKEND, BACKEND / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

NAMES = ("holdout_h1_cad", "holdout_h2_metric", "holdout_h3_dense", "holdout_h4_riser")


def main(argv: list[str]) -> int:
    out_json = None
    if "--json" in argv:
        i = argv.index("--json")
        out_json = argv[i + 1]
        argv = argv[:i] + argv[i + 2:]
    names = argv or list(NAMES)
    tmp = tempfile.mkdtemp(prefix="holdout-eval-")
    os.environ.update({"DATA_DIR": tmp, "DATABASE_URL": f"sqlite:///{tmp}/app.db", "LLM_DISABLED": "1", "ALLOWED_HOSTS": "testserver,localhost",
                       "ANTHROPIC_API_KEY": "", "FRONTEND_DIST": str(Path(tmp) / "no-dist")})
    from fastapi.testclient import TestClient

    from app import jobs
    from app.main import create_app
    from e2e_helpers import run_document, score_document

    report = {}
    with TestClient(create_app()) as client:
        for name in names:
            truth = json.loads((HERE / f"{name}.truth.json").read_text())
            run = run_document(client, HERE / f"{name}.pdf", name)
            sc = score_document(run, truth)
            sheet = run.sheets[0]
            det = run.details[sheet["id"]]
            report[name] = {
                "job": run.job.get("message"), "seconds": round(run.seconds, 1),
                "sheet": {k: sheet.get(k) for k in ("sheet_number", "title", "sheet_type", "status", "warnings")},
                "scale": sheet.get("scale"), "views": [{k: v.get(k) for k in ("title", "kind", "bbox", "scale")}
                                                       for v in sheet.get("views", [])],
                "score": sc.sheets[0], "takeoff": sc.takeoff,
                "det_pipes": [{k: p.get(k) for k in ("system", "size_in", "length_ft", "existing", "points",
                                                     "confidence", "notes")} for p in det["pipes"]],
                "det_fittings": [{k: f.get(k) for k in ("type", "x", "y", "system")} for f in det["fittings"]],
                "det_fixtures": [{k: f.get(k) for k in ("type", "bbox", "tag")} for f in det["fixtures"]],
            }
            s = sc.sheets[0]
            print(f"== {name}: {sheet.get('sheet_number')} / {sheet.get('title')} / {sheet.get('sheet_type')}"
                  f" ({run.seconds:.1f}s) job: {run.job.get('message')}")
            print("   warnings:", sheet.get("warnings"))
            print("   views:", [(v.get("title"), v.get("kind"), v["scale"].get("pts_per_ft"), v["scale"].get("nts"))
                                for v in sheet.get("views", [])], "sheet scale:", sheet["scale"].get("pts_per_ft"))
            if s.get("counted"):
                print(f"   LF truth {s['truth_lf']:.1f} det {s['det_lf']:.1f} err {100 * s['lf_err']:+.1f}%  recall "
                      f"{100 * s['recall']:.1f}%  system {100 * s['sys_acc']:.1f}%  size {100 * s['size_acc']:.1f}%  "
                      f"FP {s['fp_lf']:.1f} LF  scale {s['scale']}")
                keys = sorted(set(s["truth_lf_by_key"]) | set(s["det_lf_by_key"]))
                for k in keys:
                    print(f"     {k:<16} truth {s['truth_lf_by_key'].get(k, 0):7.1f}  det {s['det_lf_by_key'].get(k, 0):7.1f}")
                print("   fittings truth", s["truth_fittings"], "det", s["det_fittings"])
                print("   fixtures truth", s["truth_fixtures_by_type"], "det", s["det_fixtures_by_type"],
                      f"P {s['fixture_precision']:.2f} R {s['fixture_recall']:.2f}")
            tk = sc.takeoff
            print(f"   takeoff new LF {tk['takeoff_new_lf']:.1f} vs truth {tk['truth_new_lf']:.1f};"
                  f" by system {tk['takeoff_by_system']} vs {tk['truth_by_system']}")
            print(f"   takeoff fixtures {tk['takeoff_fixtures']} vs {tk['truth_fixtures']}")
    jobs.shutdown(wait=True)
    if out_json:
        Path(out_json).write_text(json.dumps(report, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
