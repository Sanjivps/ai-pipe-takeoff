"""Train the scanned-sheet symbol detector and export it to ONNX (docs/DETECTOR.md).

    backend/.venv/bin/pip install -r backend/requirements-train.txt     # once (PyTorch, training only)
    OMP_NUM_THREADS=4 backend/.venv/bin/python backend/scripts/train_detector.py \\
        [--config backend/detector/configs/baseline.json] [--dataset backend/datasets/reviewed ...] \\
        [--out backend/runs/<name>] [--install] [--minutes 38] [--device auto|cpu|mps|cuda]

Writes ``<out>/symbol_detector.onnx`` + ``symbol_detector.json`` (classes, version, data
sources, measured mAP) and ``best.pt`` (PyTorch weights, to resume or fine-tune).
``--install`` copies the model and its metadata to ``backend/models/`` (the default
``DETECTOR_MODEL`` location; a server reads ``$DATA_DIR/models/`` first). An installed model
is used automatically on scanned sheets, so a model trained without reviewed client sheets
is only installed with ``--force``.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

try:
    import torch  # noqa: F401
except ImportError:  # pragma: no cover
    sys.exit("PyTorch is not installed: backend/.venv/bin/pip install -r backend/requirements-train.txt")

from detector.train import load_config, train  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(BACKEND / "detector" / "configs" / "baseline.json"))
    ap.add_argument("--dataset", action="append", default=[], help="reviewed-project tile dataset dir (repeatable)")
    ap.add_argument("--out", default=None, help="output dir (default backend/runs/<name>-<timestamp>)")
    ap.add_argument("--minutes", type=float, default=None, help="wall-clock training budget")
    ap.add_argument("--epochs", type=int, default=None)
    ap.add_argument("--iters", type=int, default=None, help="iterations per epoch")
    ap.add_argument("--device", default=None)
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--no-synthetic", action="store_true", help="train on the given datasets only")
    ap.add_argument("--install", action="store_true", help="copy the model to backend/models/ (used automatically "
                    "by the scanned-sheet pipeline)")
    ap.add_argument("--force", action="store_true", help="--install a model never validated on reviewed sheets")
    a = ap.parse_args()
    cfg = load_config(a.config, time_budget_min=a.minutes, max_epochs=a.epochs, iters_per_epoch=a.iters,
                      device=a.device, workers=a.workers, seed=a.seed)
    if a.dataset:
        cfg["sources"]["datasets"]["paths"] = list(cfg["sources"]["datasets"].get("paths", [])) + a.dataset
    if a.no_synthetic:
        cfg["sources"]["synthetic"]["weight"] = 0.0
    out = Path(a.out) if a.out else BACKEND / "runs" / f"{cfg['name']}-{datetime.now():%Y%m%d-%H%M%S}"
    meta = train(cfg, out, progress=lambda m: print(m, flush=True))
    print(json.dumps(meta.get("metrics", {}), indent=1))
    if a.install and not meta.get("validated_on_reviewed_data") and not a.force:
        print("not installed: this model saw no reviewed client sheets (synthetic only), and an installed model "
              "is used automatically on scanned sheets. Re-run with --dataset, or pass --force.")
    elif a.install:
        dest = BACKEND / "models"
        dest.mkdir(exist_ok=True)
        for name in ("symbol_detector.onnx", "symbol_detector.json"):
            shutil.copy2(out / name, dest / name)
        print(f"installed in {dest}")


if __name__ == "__main__":
    main()
