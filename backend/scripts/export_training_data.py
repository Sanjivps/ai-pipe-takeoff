"""Export reviewed projects as detector training tiles (docs/DETECTOR.md).

    backend/.venv/bin/python backend/scripts/export_training_data.py \\
        [--out backend/datasets/reviewed] [--project <id> ...] [--tile 640] [--overlap 160]

Reads the app database (``DATABASE_URL`` / ``DATA_DIR`` from ``backend/.env``, as the
server does). Every fixture and inline component an estimator verified, edited or drew —
and every item left on a sheet marked reviewed or in an approved takeoff — becomes a
labeled box on the sheet image, cut into overlapping tiles (COCO ``annotations.json`` +
PNG tiles). Then train with ``scripts/train_detector.py --dataset <out>``.

The tiles are client drawings: keep them out of git (``backend/datasets/`` is ignored).
No PyTorch needed.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.pipeline.symbol_detector import DEFAULT_PX_PER_PT  # noqa: E402
from detector.export import COMPONENT_BOX_PT, export_reviewed  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(BACKEND / "datasets" / "reviewed"))
    ap.add_argument("--project", action="append", default=None, help="project id (repeatable; default all)")
    ap.add_argument("--tile", type=int, default=640)
    ap.add_argument("--overlap", type=int, default=160)
    ap.add_argument("--dpi", type=float, default=DEFAULT_PX_PER_PT * 72.0, help="tile resolution (model dpi)")
    ap.add_argument("--component-box-pt", type=float, default=COMPONENT_BOX_PT)
    ap.add_argument("--negatives-per-sheet", type=int, default=6)
    a = ap.parse_args()
    # read-only: register the tables the export queries (no schema changes)
    from app import models, models_audit  # noqa: F401

    summary = export_reviewed(a.out, a.project, px_per_pt=a.dpi / 72.0, tile=a.tile, overlap=a.overlap,
                              component_box_pt=a.component_box_pt, negatives_per_sheet=a.negatives_per_sheet)
    print(json.dumps(summary, indent=1))
    print(f"dataset written to {a.out}")


if __name__ == "__main__":
    main()
