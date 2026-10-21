"""Train the symbol detector and export it to ONNX (``scripts/train_detector.py``).

Data sources (mixed per batch by weight, see ``configs/baseline.json``):

* ``synthetic``: endless tiles from :func:`detector.synth.make_tile`;
* ``truth_sets``: sheets of the synthetic raster sets with ground truth (``set_raster``,
  ``set_extended_raster`` when generated), split by sheet into training and held-out
  evaluation sheets;
* ``datasets``: tile datasets exported from reviewed projects
  (``scripts/export_training_data.py``), split by sheet: ``val_fraction`` of the sheets
  are held out for validation and the reported accuracy.

Training: AdamW with warm-up and cosine decay, fixed seeds (data streams are
deterministic per worker; GPU kernels may still differ in the last bits), validation
mAP@0.5 every epoch, early stopping after ``patience`` epochs without improvement, a
wall-clock budget, best weights kept. Then: ONNX export (opset 17, dynamic batch and
tile size), a check that onnxruntime reproduces PyTorch, the held-out evaluation through
the production inference code, and ``symbol_detector.json`` metadata (version, classes,
data sources, example counts, measured mAP) next to the model and inside it.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import math
import os
import platform
import random
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Sequence

import cv2
import numpy as np
import torch
from torch.utils.data import DataLoader, IterableDataset, get_worker_info

from app.pipeline import symbol_detector as sd

from . import synth
from .classes import ALL_CLASSES
from .dataset import CocoDataset, LabeledImage, random_crop, rescale, rot_flip
from .metrics import ImageResult, evaluate
from .model import STRIDE, ExportWrapper, SymbolNet, build_targets, detection_loss
from . import symbols as symlib

log = logging.getLogger("detector.train")

DEFAULTS: dict[str, Any] = {
    "name": "baseline",
    "seed": 17,
    "train_tile": 384,
    "infer_tile": 640,
    "overlap": 160,
    "px_per_pt": sd.DEFAULT_PX_PER_PT,
    "batch": 32,
    "lr": 0.002,
    "weight_decay": 0.0001,
    "warmup_iters": 300,
    "iters_per_epoch": 400,
    "max_epochs": 40,
    "patience": 6,
    "time_budget_min": 38.0,
    "workers": 5,
    "width": 1,
    "val_tiles": 400,
    "val_fraction": 0.15,
    "threshold": 0.35,
    "classes": "auto",
    "sources": {
        "synthetic": {"weight": 1.0},
        "truth_sets": {"weight": 0.15, "sets": []},
        "datasets": {"weight": 0.5, "paths": []},
    },
    "device": "auto",
}


def load_config(path: Optional[str | Path] = None, **overrides: Any) -> dict[str, Any]:
    cfg = copy.deepcopy(DEFAULTS)
    if path:
        user = json.loads(Path(path).read_text())
        for k, v in user.items():
            if k == "sources" and isinstance(v, dict):
                for sk, sv in v.items():
                    cfg["sources"].setdefault(sk, {}).update(sv)
            else:
                cfg[k] = v
    for k, v in overrides.items():
        if v is not None:
            cfg[k] = v
    return cfg


def seed_all(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)


def pick_device(name: str = "auto") -> torch.device:
    if name != "auto":
        return torch.device(name)
    if torch.cuda.is_available():
        return torch.device("cuda")
    if torch.backends.mps.is_available():
        return torch.device("mps")
    return torch.device("cpu")


# ============================================================================ data
def _held_out(key: str, fraction: float) -> bool:
    return int(hashlib.sha1(key.encode()).hexdigest()[:8], 16) % 1000 < fraction * 1000


class Sources:
    """Everything the training stream samples from, plus the held-out evaluation data."""

    def __init__(self, cfg: dict[str, Any]) -> None:
        self.cfg = cfg
        src = cfg["sources"]
        self.weights: dict[str, float] = {}
        self.synth_cfg = synth.SynthConfig(size=cfg["train_tile"], px_per_pt=cfg["px_per_pt"],
                                           max_obj_px=min(150.0, cfg["overlap"] - 8.0))
        if src.get("synthetic", {}).get("weight", 0) > 0:
            self.weights["synthetic"] = float(src["synthetic"]["weight"])
        # synthetic raster sets with ground truth
        self.truth_train: list[LabeledImage] = []
        self.truth_eval: list[LabeledImage] = []
        self.truth_used: list[dict[str, Any]] = []
        for s in src.get("truth_sets", {}).get("sets", []):
            train = synth.truth_set_images(s["name"], s.get("train_sheets"), px_per_pt=cfg["px_per_pt"])
            ev = synth.truth_set_images(s["name"], s.get("eval_sheets"), px_per_pt=cfg["px_per_pt"])
            if train or ev:
                self.truth_used.append({"name": s["name"], "train_sheets": [i.meta["sheet"] for i in train],
                                        "eval_sheets": [i.meta["sheet"] for i in ev]})
            self.truth_train += [i for i in train if len(i.boxes)]
            self.truth_eval += ev
        if self.truth_train and src.get("truth_sets", {}).get("weight", 0) > 0:
            self.weights["truth"] = float(src["truth_sets"]["weight"])
        # reviewed-project tile datasets
        self.datasets: list[CocoDataset] = []
        self.ds_train: list[tuple[int, int]] = []
        self.ds_val: list[tuple[int, int]] = []
        for p in src.get("datasets", {}).get("paths", []):
            path = Path(p)
            if not (path / "annotations.json").is_file():
                log.warning("dataset %s not found; skipped", path)
                continue
            ds = CocoDataset(path)
            k = len(self.datasets)
            self.datasets.append(ds)
            for i, e in enumerate(ds.entries):
                key = str(e["image"].get("sheet_id") or e["image"]["file_name"])
                (self.ds_val if _held_out(key, cfg["val_fraction"]) else self.ds_train).append((k, i))
        if self.ds_train and src.get("datasets", {}).get("weight", 0) > 0:
            self.weights["datasets"] = float(src["datasets"]["weight"])
        if not self.weights:
            raise ValueError("no training data: enable the synthetic source or give a dataset")
        self.classes = self._classes()

    def _classes(self) -> list[str]:
        if self.cfg.get("classes") not in (None, "auto"):
            return list(self.cfg["classes"])
        seen: set[str] = set()
        if "synthetic" in self.weights:
            seen.update(symlib.classes_with_symbols())
        for im in self.truth_train:
            seen.update(im.labels)
        for k, i in self.ds_train:
            seen.update(self.datasets[k].entries[i]["labels"])
        return [c for c in ALL_CLASSES if c in seen]

    def class_counts(self) -> dict[str, dict[str, int]]:
        out: dict[str, dict[str, int]] = {}

        def add(src: str, labels: Sequence[str]) -> None:
            for lab in labels:
                out.setdefault(lab, {}).setdefault(src, 0)
                out[lab][src] += 1

        for im in self.truth_train:
            add("synthetic_sets", im.labels)
        for k, i in self.ds_train:
            add("reviewed_projects", self.datasets[k].entries[i]["labels"])
        return out

    def describe(self) -> list[dict[str, Any]]:
        d: list[dict[str, Any]] = []
        if "synthetic" in self.weights:
            d.append({"source": "synthetic_symbol_library", "weight": self.weights["synthetic"],
                      "symbols": len(symlib.library()), "classes": symlib.classes_with_symbols()})
        for t in self.truth_used:
            d.append({"source": "synthetic_raster_set", **t, "weight": self.weights.get("truth", 0.0)})
        for ds in self.datasets:
            d.append({"source": "reviewed_projects", "path": str(ds.dir), "tiles": len(ds),
                      "info": {k: v for k, v in ds.info.items() if k in ("created_at", "projects", "sheets")},
                      "weight": self.weights.get("datasets", 0.0)})
        if self.ds_train or self.ds_val:
            d.append({"reviewed_tiles_train": len(self.ds_train), "reviewed_tiles_val": len(self.ds_val)})
        return d

    # ------------------------------------------------------------------ sampling
    def sample(self, rng: np.random.Generator) -> LabeledImage:
        names = list(self.weights)
        w = np.asarray([self.weights[n] for n in names])
        src = names[int(rng.choice(len(names), p=w / w.sum()))]
        size = self.cfg["train_tile"]
        if src == "synthetic":
            return synth.make_tile(rng, self.synth_cfg)
        if src == "truth":
            im = self.truth_train[int(rng.integers(len(self.truth_train)))]
        else:
            k, i = self.ds_train[int(rng.integers(len(self.ds_train)))]
            im = self.datasets[k].load(i)
        f = float(rng.uniform(0.85, 1.2))
        if f * max(1.0, float((im.boxes[:, 2:] - im.boxes[:, :2]).max()) if len(im.boxes) else 1.0) > 150:
            f = 1.0
        im = random_crop(rescale(im, f) if abs(f - 1) > 0.02 else im, size, rng)
        im = rot_flip(im, int(rng.integers(4)), bool(rng.random() < 0.5))
        if rng.random() < 0.5:  # re-scan: more noise on top
            im = LabeledImage(synth.scan(1.0 - im.image.astype(np.float32) / 255.0, rng, 1.0), im.boxes, im.labels,
                              im.ignore, im.source)
        return im


class TileStream(IterableDataset):
    def __init__(self, sources: Sources, seed: int) -> None:
        self.sources = sources
        self.seed = seed
        self.index = {c: i for i, c in enumerate(sources.classes)}

    def encode(self, im: LabeledImage) -> dict[str, Any]:
        size = self.sources.cfg["train_tile"]
        cls = [self.index.get(lab, -1) for lab in im.labels]
        ignore = list(im.ignore) + [b for b, c in zip(im.boxes, cls) if c < 0]
        t = build_targets(size, im.boxes, cls, np.asarray(ignore).reshape(-1, 4), len(self.index))
        x = (1.0 - im.image.astype(np.float32) / 255.0)[None]
        return {"image": torch.from_numpy(x), **{k: torch.from_numpy(v) for k, v in t.items()}}

    def __iter__(self):
        info = get_worker_info()
        wid = info.id if info else 0
        cv2.setNumThreads(1)
        torch.set_num_threads(1)
        rng = np.random.default_rng([self.seed, 1000 + wid])
        while True:
            yield self.encode(self.sources.sample(rng))


# ============================================================================ evaluation
def _decode_batch(outs, classes: Sequence[str], threshold: float) -> list[tuple[np.ndarray, np.ndarray, list[str]]]:
    hm, size, off = (o.detach().float().cpu().numpy() for o in outs)
    res = []
    for i in range(hm.shape[0]):
        b, s, c = sd.decode(hm[i], size[i], off[i], stride=STRIDE, threshold=threshold)
        keep = sd.postprocess(b, s, c)
        res.append((b[keep], s[keep], [classes[int(k)] for k in c[keep]]))
    return res


@torch.no_grad()
def evaluate_torch(net: SymbolNet, tiles: Sequence[LabeledImage], classes: Sequence[str], device: torch.device,
                   threshold: float, batch: int = 32) -> dict[str, Any]:
    net.eval()
    wrapper = ExportWrapper(net)
    results = []
    for k in range(0, len(tiles), batch):
        chunk = tiles[k:k + batch]
        x = torch.from_numpy(np.stack([1.0 - t.image.astype(np.float32) / 255.0 for t in chunk])[:, None]).to(device)
        for t, (b, s, lab) in zip(chunk, _decode_batch(wrapper(x), classes, 0.05)):
            results.append(ImageResult(t.boxes, t.labels, b, lab, s, t.ignore))
    net.train()
    return evaluate(results, threshold=threshold, classes=classes)


def evaluate_onnx_tiles(model_path: Path, tiles: Sequence[LabeledImage], threshold: float) -> dict[str, Any]:
    session, info = sd.load_model(model_path)
    results = []
    for t in tiles:
        ink = 1.0 - t.image.astype(np.float32) / 255.0
        b, s, c = sd.run_tiles(session, info, ink, 0.05)
        results.append(ImageResult(t.boxes, t.labels, b, [info.classes[int(k)] for k in c], s, t.ignore))
    return evaluate(results, threshold=threshold, classes=info.classes)


def evaluate_sheets(model_path: Path, sheets: Sequence[LabeledImage], threshold: float) -> dict[str, Any]:
    """Whole sheets through the production entry point (:func:`sd.detect_symbols`).

    Legend sheets draw every symbol without being part of the ground truth: what is found
    there is reported per sheet (``legend``) and left out of the overall numbers."""
    _, info = sd.load_model(model_path)
    k = info.px_per_pt
    per_sheet, allres = {}, []
    for im in sheets:
        h, w = im.image.shape
        dets = sd.detect_symbols(im.image, (w / k, h / k), threshold=0.05, model_path=model_path)
        b = np.asarray([d["bbox_pt"] for d in dets], dtype=np.float64).reshape(-1, 4) * k
        r = ImageResult(im.boxes, im.labels, b, [d["type"] for d in dets],
                        np.asarray([d["score"] for d in dets]), im.ignore)
        ev = evaluate([r], threshold=threshold, classes=info.classes)
        legend = im.meta.get("sheet_type") == "legend"
        per_sheet[im.source] = {"map50": ev["map50"], "gt": int(len(im.boxes)), "tp": ev["tp"], "fp": ev["fp"],
                                "fn": ev["fn"], "precision": ev["precision"], "recall": ev["recall"],
                                "detections": int(sum(1 for d in dets if d["score"] >= threshold)),
                                "legend": legend}
        if not legend:
            allres.append(r)
    total = evaluate(allres, threshold=threshold, classes=info.classes) if allres else {}
    return {"sheets": per_sheet, "overall": total}


# ============================================================================ export
def export_onnx(net: SymbolNet, path: Path, tile: int) -> None:
    net = copy.deepcopy(net).cpu().eval()
    wrapper = ExportWrapper(net)
    x = torch.zeros(1, 1, tile, tile)
    kw = dict(input_names=["image"], output_names=["heatmap", "size", "offset"], opset_version=17,
              dynamic_axes={"image": {0: "n", 2: "h", 3: "w"}, "heatmap": {0: "n", 2: "gh", 3: "gw"},
                            "size": {0: "n", 2: "gh", 3: "gw"}, "offset": {0: "n", 2: "gh", 3: "gw"}})
    try:
        torch.onnx.export(wrapper, (x,), str(path), dynamo=False, **kw)
    except TypeError:  # older torch without the ``dynamo`` switch
        torch.onnx.export(wrapper, (x,), str(path), **kw)


def embed_metadata(path: Path, meta: dict[str, Any]) -> None:
    import onnx

    m = onnx.load(str(path))
    del m.metadata_props[:]
    p = m.metadata_props.add()
    p.key, p.value = "detector", json.dumps(meta)
    m.producer_name = "estimator-detector"
    onnx.save(m, str(path))


def check_onnx(net: SymbolNet, path: Path, tile: LabeledImage) -> float:
    """Max abs difference between PyTorch and onnxruntime heatmaps on one tile."""
    import onnxruntime as ort

    x = (1.0 - tile.image.astype(np.float32) / 255.0)[None, None]
    with torch.no_grad():
        ref = ExportWrapper(copy.deepcopy(net).cpu().eval())(torch.from_numpy(x))[0].numpy()
    sess = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    got = sess.run(["heatmap"], {"image": x})[0]
    return float(np.abs(ref - got).max())


# ============================================================================ main loop
def train(cfg: dict[str, Any], out_dir: str | Path, *, progress=print) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    seed_all(int(cfg["seed"]))
    device = pick_device(cfg.get("device", "auto"))
    torch.set_num_threads(max(1, min(4, os.cpu_count() or 1)))
    t_start = time.time()
    sources = Sources(cfg)
    classes = sources.classes
    progress(f"classes ({len(classes)}): {', '.join(classes)}")
    progress(f"sources: {json.dumps(sources.describe())}")

    # fixed validation set: held-out synthetic tiles + held-out reviewed tiles
    vrng = np.random.default_rng([int(cfg["seed"]), 7])
    vcfg = copy.deepcopy(sources.synth_cfg)
    val_synth = [synth.make_tile(vrng, vcfg) for _ in range(int(cfg["val_tiles"]))] if "synthetic" in sources.weights \
        else []
    val_reviewed = []
    for k, i in sources.ds_val:
        im = sources.datasets[k].load(i)
        h, w = im.image.shape
        if h % 32 or w % 32:
            from .dataset import crop
            im = crop(im, 0, 0, int(math.ceil(w / 32) * 32), int(math.ceil(h / 32) * 32))
        val_reviewed.append(im)
    progress(f"validation: {len(val_synth)} synthetic tiles, {len(val_reviewed)} reviewed tiles; "
             f"held-out sheets: {[i.source for i in sources.truth_eval]}")

    net = SymbolNet(len(classes), width=int(cfg.get("width", 1))).to(device)
    nparams = sum(p.numel() for p in net.parameters())
    opt = torch.optim.AdamW(net.parameters(), lr=float(cfg["lr"]), weight_decay=float(cfg["weight_decay"]))
    total_iters = int(cfg["iters_per_epoch"]) * int(cfg["max_epochs"])
    warm = int(cfg["warmup_iters"])

    def lr_at(it: int) -> float:
        if it < warm:
            return float(cfg["lr"]) * (it + 1) / warm
        q = min(1.0, (it - warm) / max(1, total_iters - warm))
        return float(cfg["lr"]) * (0.05 + 0.95 * 0.5 * (1 + math.cos(math.pi * q)))

    stream = TileStream(sources, int(cfg["seed"]))
    loader = DataLoader(stream, batch_size=int(cfg["batch"]), num_workers=int(cfg["workers"]),
                        persistent_workers=int(cfg["workers"]) > 0, prefetch_factor=4 if int(cfg["workers"]) else None)
    budget = float(cfg["time_budget_min"]) * 60.0
    best = {"score": -1.0, "epoch": -1, "state": None, "val": None}
    history = []
    it = 0
    stale = 0
    stop_reason = "max_epochs"
    data_iter = iter(loader)
    for epoch in range(int(cfg["max_epochs"])):
        net.train()
        t0 = time.time()
        agg = {"loss": 0.0, "hm": 0.0, "size": 0.0, "off": 0.0}
        for _ in range(int(cfg["iters_per_epoch"])):
            batch = next(data_iter)
            for g in opt.param_groups:
                g["lr"] = lr_at(it)
            x = batch["image"].to(device, non_blocking=True)
            tgt = {k: v.to(device, non_blocking=True) for k, v in batch.items() if k != "image"}
            loss, parts = detection_loss(net(x), tgt)
            opt.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(net.parameters(), 10.0)
            opt.step()
            agg["loss"] += float(loss.detach())
            for k, v in parts.items():
                agg[k] += v
            it += 1
        n = int(cfg["iters_per_epoch"])
        ev_s = evaluate_torch(net, val_synth, classes, device, float(cfg["threshold"])) if val_synth else None
        ev_r = evaluate_torch(net, val_reviewed, classes, device, float(cfg["threshold"])) if val_reviewed else None
        # model selection: reviewed (real) tiles count most once there are enough of them
        score = (ev_r["map50"] or 0.0) if ev_r and len(val_reviewed) >= 50 else (ev_s["map50"] or 0.0) if ev_s else 0.0
        rec = {"epoch": epoch, "iters": it, "lr": round(lr_at(it), 6), "sec": round(time.time() - t0, 1),
               **{k: round(v / n, 4) for k, v in agg.items()},
               "val_synth_map50": ev_s["map50"] if ev_s else None, "val_reviewed_map50": ev_r["map50"] if ev_r else None}
        history.append(rec)
        progress(json.dumps(rec))
        if score > best["score"] + 1e-4:
            best = {"score": score, "epoch": epoch, "state": copy.deepcopy(net.state_dict()), "val": (ev_s, ev_r)}
            torch.save({"state": best["state"], "classes": classes, "cfg": cfg}, out / "best.pt")
            stale = 0
        else:
            stale += 1
        if stale >= int(cfg["patience"]):
            stop_reason = f"early stop (no improvement for {stale} epochs)"
            break
        elapsed = time.time() - t_start
        if elapsed + (time.time() - t0) > budget:
            stop_reason = f"time budget ({cfg['time_budget_min']} min)"
            break
    train_minutes = (time.time() - t_start) / 60.0
    progress(f"stopped: {stop_reason}; best epoch {best['epoch']} (score {best['score']:.4f}); "
             f"{train_minutes:.1f} min")
    del loader, data_iter

    # ------------------------------------------------------------------ export + held-out evaluation
    net.load_state_dict(best["state"])
    net = net.cpu().eval()
    onnx_path = out / sd.MODEL_FILENAME
    export_onnx(net, onnx_path, int(cfg["infer_tile"]))
    meta: dict[str, Any] = {
        "format": sd.MODEL_FORMAT, "format_version": sd.MODEL_FORMAT_VERSION,
        "version": f"{cfg['name']}-{datetime.now(timezone.utc):%Y%m%d-%H%M}",
        "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "architecture": f"centernet-lite (depthwise-separable FPN, stride {STRIDE}), {nparams} parameters",
        "classes": classes, "px_per_pt": float(cfg["px_per_pt"]), "stride": STRIDE,
        "tile": int(cfg["infer_tile"]), "overlap": int(cfg["overlap"]), "threshold": float(cfg["threshold"]),
        "input": "ink = 1 - gray/255, float32 [N,1,H,W], H and W multiples of 32",
        "data_sources": sources.describe(), "class_counts": sources.class_counts(),
        # False = synthetic data only: detections are suggestions for the estimator, not counts
        "validated_on_reviewed_data": bool(val_reviewed),
        "training": {"seed": cfg["seed"], "device": str(device), "epochs_run": len(history),
                     "best_epoch": best["epoch"], "iterations": it, "batch": cfg["batch"],
                     "train_tile": cfg["train_tile"], "minutes": round(train_minutes, 1), "stop": stop_reason,
                     "torch": torch.__version__, "host": platform.machine()},
        "config": cfg,
    }
    (out / "symbol_detector.json").write_text(json.dumps(meta, indent=1))
    sd._CACHE.clear()
    diff = check_onnx(net, onnx_path, val_synth[0] if val_synth else (val_reviewed or sources.truth_eval)[0])
    progress(f"onnx export check: max |torch - onnxruntime| = {diff:.2e}")
    metrics: dict[str, Any] = {"onnx_max_abs_diff": diff, "threshold": float(cfg["threshold"])}
    if val_synth:
        ev = evaluate_onnx_tiles(onnx_path, val_synth, float(cfg["threshold"]))
        metrics["synthetic_heldout_tiles"] = _short(ev)
        progress(f"held-out synthetic tiles: mAP@0.5 {ev['map50']}  P {ev['precision']} R {ev['recall']}")
    if val_reviewed:
        ev = evaluate_onnx_tiles(onnx_path, val_reviewed, float(cfg["threshold"]))
        metrics["reviewed_heldout_tiles"] = _short(ev)
        progress(f"held-out reviewed tiles: mAP@0.5 {ev['map50']}  P {ev['precision']} R {ev['recall']}")
    if sources.truth_eval:
        ev = evaluate_sheets(onnx_path, sources.truth_eval, float(cfg["threshold"]))
        metrics["synthetic_raster_heldout_sheets"] = {"sheets": ev["sheets"], "overall": _short(ev["overall"])}
        progress(f"held-out raster sheets: mAP@0.5 {ev['overall'].get('map50')}  "
                 f"P {ev['overall'].get('precision')} R {ev['overall'].get('recall')}")
    meta["metrics"] = metrics
    meta["history"] = history
    (out / "symbol_detector.json").write_text(json.dumps(meta, indent=1))
    embed_metadata(onnx_path, {k: v for k, v in meta.items() if k != "history"})
    sd._CACHE.clear()
    return meta


def _short(ev: dict[str, Any]) -> dict[str, Any]:
    return {k: ev.get(k) for k in ("map50", "precision", "recall", "tp", "fp", "fn", "images")} | {
        "per_class": {c: {k: v[k] for k in ("ap", "gt", "tp", "fp", "fn")} for c, v in ev.get("per_class", {}).items()}}
