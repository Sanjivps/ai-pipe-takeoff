"""Learned symbol detector for drawing images (scanned sheets above all).

The vector pipeline finds fixtures from tags, legend symbols and count-by-example on the
PDF linework. A scanned sheet has no linework, so this module looks for the symbols in
the *image*: water closets, lavatories, floor drains, cleanouts, valves, unions, P/T
ports ... and returns their boxes in display-space points like every other detector.

The model is trained offline (``backend/detector``, ``scripts/train_detector.py``; see
docs/DETECTOR.md) from the symbol library plus every symbol estimators verified on
reviewed projects, and shipped as an ONNX file. Production only needs ``onnxruntime``
(already used by the OCR) and numpy / OpenCV; PyTorch is a training-only dependency.

Model file
----------
``settings.DETECTOR_MODEL`` (empty = ``$DATA_DIR/models/symbol_detector.onnx``, then
``backend/models/symbol_detector.onnx``). Its metadata (classes, working resolution,
tile size, version, training data, measured mAP) sits next to it as
``symbol_detector.json`` and is also embedded in the ONNX file. No model installed ->
:func:`detect_symbols` returns ``[]`` and :func:`available` is False; nothing fails.

Model contract (format 1, written by ``detector/train.py``)
-------------------------------------------------------------
* input ``image``: float32 ``[N, 1, H, W]``, ink = ``1 - gray / 255`` (paper 0, black 1),
  ``H`` and ``W`` multiples of 32, at ``px_per_pt`` (150 dpi by default).
* outputs on a grid of ``stride`` (4) pixels — CenterNet style, anchor free:
  ``heatmap`` ``[N, C, H/4, W/4]`` (sigmoid, one channel per class, peak = symbol centre),
  ``size`` ``[N, 2, H/4, W/4]`` (log of box width / height in input pixels),
  ``offset`` ``[N, 2, H/4, W/4]`` (sub-cell position of the centre, 0..1).

Inference (:func:`detect_symbols`)
----------------------------------
1. The sheet image is read in gray and resampled to the model's ``px_per_pt`` using the
   page size in points (the stored renders are 150 dpi; any dpi works).
2. It is cut into ``tile`` x ``tile`` tiles overlapping by ``overlap`` px (larger than
   the largest symbol). Each tile owns the *core* of the image around it (the axis is
   split at the middle of every overlap), and keeps only detections whose centre is in
   its core, so every symbol is seen whole by exactly one tile.
3. Peaks of the heatmap above ``threshold`` (3x3 local maxima) become boxes; per-class
   non-maximum suppression (IoU 0.5) and a class-agnostic pass (IoU 0.8, keeps the most
   confident class for one symbol) clean up the rest.

Output: ``[{"bbox_pt": [x0, y0, x1, y1], "type": "water_closet", "score": 0.93}, ...]``
sorted by score. ``type`` is a ``app.systems.FIXTURE_TYPES`` code or an inline component
code (:data:`COMPONENT_TYPES`). :func:`to_detected_fixtures` turns the fixture classes
into ``DetectedFixture`` objects for the orchestrator.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence

import numpy as np

log = logging.getLogger(__name__)

MODEL_FORMAT = "estimator-symbol-detector"
MODEL_FORMAT_VERSION = 1
MODEL_FILENAME = "symbol_detector.onnx"

#: Inline pipe components the detector may know besides the fixture types. They are
#: placed ON a pipe and take the pipe's system and size (the valves/components step).
try:  # the app's own vocabulary (app.pipeline.components); "valve" = unknown kind, not a class
    from app.systems import COMPONENT_TYPES as _APP_COMPONENTS

    COMPONENT_TYPES: tuple[str, ...] = tuple(t for t in _APP_COMPONENTS if t != "valve")
except ImportError:  # pragma: no cover - older checkouts
    COMPONENT_TYPES = ("gate_valve", "ball_valve", "check_valve", "balancing_valve", "butterfly_valve", "union",
                       "strainer", "pt_port")

DEFAULT_THRESHOLD = 0.35
NMS_IOU = 0.5
AGNOSTIC_IOU = 0.8
MAX_PER_TILE = 300
BATCH = 4
#: Default working resolution of a model (150 dpi = the stored sheet renders).
DEFAULT_PX_PER_PT = 150.0 / 72.0


# ============================================================================ geometry
def iou_matrix(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """IoU of every box in ``a`` [n, 4] with every box in ``b`` [m, 4] (x0, y0, x1, y1)."""
    a = np.asarray(a, dtype=np.float64).reshape(-1, 4)
    b = np.asarray(b, dtype=np.float64).reshape(-1, 4)
    if not len(a) or not len(b):
        return np.zeros((len(a), len(b)))
    ix0 = np.maximum(a[:, None, 0], b[None, :, 0])
    iy0 = np.maximum(a[:, None, 1], b[None, :, 1])
    ix1 = np.minimum(a[:, None, 2], b[None, :, 2])
    iy1 = np.minimum(a[:, None, 3], b[None, :, 3])
    inter = np.clip(ix1 - ix0, 0, None) * np.clip(iy1 - iy0, 0, None)
    area_a = np.clip(a[:, 2] - a[:, 0], 0, None) * np.clip(a[:, 3] - a[:, 1], 0, None)
    area_b = np.clip(b[:, 2] - b[:, 0], 0, None) * np.clip(b[:, 3] - b[:, 1], 0, None)
    union = area_a[:, None] + area_b[None, :] - inter
    return np.where(union > 0, inter / np.maximum(union, 1e-12), 0.0)


def nms(boxes: np.ndarray, scores: np.ndarray, iou: float = NMS_IOU) -> list[int]:
    """Greedy non-maximum suppression; returns the kept indices, best score first."""
    boxes = np.asarray(boxes, dtype=np.float64).reshape(-1, 4)
    scores = np.asarray(scores, dtype=np.float64).reshape(-1)
    order = np.argsort(-scores, kind="stable")
    b = boxes[order]
    area = np.clip(b[:, 2] - b[:, 0], 0, None) * np.clip(b[:, 3] - b[:, 1], 0, None)
    alive = np.ones(len(b), bool)
    keep: list[int] = []
    for i in range(len(b)):
        if not alive[i]:
            continue
        keep.append(int(order[i]))
        rest = np.nonzero(alive[i + 1:])[0] + i + 1
        if not len(rest):
            break
        ix0 = np.maximum(b[i, 0], b[rest, 0])
        iy0 = np.maximum(b[i, 1], b[rest, 1])
        ix1 = np.minimum(b[i, 2], b[rest, 2])
        iy1 = np.minimum(b[i, 3], b[rest, 3])
        inter = np.clip(ix1 - ix0, 0, None) * np.clip(iy1 - iy0, 0, None)
        union = area[i] + area[rest] - inter
        ov = np.where(union > 0, inter / np.maximum(union, 1e-12), 0.0)
        alive[rest[ov > iou]] = False
    return keep


def tile_starts(length: int, tile: int, overlap: int) -> list[int]:
    """Tile origins along one axis: step ``tile - overlap``, the last tile flush with the end."""
    if length <= tile:
        return [0]
    step = max(1, tile - overlap)
    starts = list(range(0, length - tile, step))
    starts.append(length - tile)
    return sorted(set(starts))


def tile_cores(starts: Sequence[int], tile: int, length: int) -> list[tuple[float, float]]:
    """Core interval of each tile: the axis split at the middle of every overlap."""
    cores = []
    for k, s in enumerate(starts):
        lo = 0.0 if k == 0 else (s + starts[k - 1] + tile) / 2.0
        hi = float(max(length, tile)) if k == len(starts) - 1 else (starts[k + 1] + s + tile) / 2.0
        cores.append((lo, hi))
    return cores


@dataclass
class Tile:
    x0: int
    y0: int
    core: tuple[float, float, float, float]  # x0, y0, x1, y1 in image px


def tile_grid(width: int, height: int, tile: int, overlap: int) -> list[Tile]:
    """Overlapping tiles covering a ``width`` x ``height`` image (smaller images = one padded tile)."""
    xs, ys = tile_starts(width, tile, overlap), tile_starts(height, tile, overlap)
    cx, cy = tile_cores(xs, tile, width), tile_cores(ys, tile, height)
    return [Tile(x, y, (cx[i][0], cy[j][0], cx[i][1], cy[j][1]))
            for j, y in enumerate(ys) for i, x in enumerate(xs)]


def crop_tile(ink: np.ndarray, t: Tile, tile: int) -> np.ndarray:
    """``tile`` x ``tile`` crop at ``t`` (zero = paper padding past the image edge)."""
    out = np.zeros((tile, tile), dtype=np.float32)
    patch = ink[t.y0:t.y0 + tile, t.x0:t.x0 + tile]
    out[:patch.shape[0], :patch.shape[1]] = patch
    return out


# ============================================================================ decoding
def _local_max(hm: np.ndarray) -> np.ndarray:
    """3x3 max filter over the last two axes (same shape)."""
    p = np.pad(hm, [(0, 0)] * (hm.ndim - 2) + [(1, 1), (1, 1)], mode="constant", constant_values=-np.inf)
    h, w = hm.shape[-2:]
    out = np.full_like(hm, -np.inf)
    for dy in range(3):
        for dx in range(3):
            np.maximum(out, p[..., dy:dy + h, dx:dx + w], out=out)
    return out


def decode(heatmap: np.ndarray, size: np.ndarray, offset: np.ndarray, *, stride: int,
           threshold: float, max_det: int = MAX_PER_TILE) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """One image's outputs (``[C, h, w]``, ``[2, h, w]``, ``[2, h, w]``) -> boxes in input px,
    scores and class indices."""
    peaks = (heatmap >= threshold) & (heatmap >= _local_max(heatmap))
    c, y, x = np.nonzero(peaks)
    if not len(c):
        return np.zeros((0, 4)), np.zeros(0), np.zeros(0, dtype=int)
    s = heatmap[c, y, x]
    if len(s) > max_det:
        top = np.argsort(-s)[:max_det]
        c, y, x, s = c[top], y[top], x[top], s[top]
    cx = (x + np.clip(offset[0, y, x], 0.0, 1.0)) * stride
    cy = (y + np.clip(offset[1, y, x], 0.0, 1.0)) * stride
    w = np.exp(np.clip(size[0, y, x], -2.0, 8.0))
    h = np.exp(np.clip(size[1, y, x], -2.0, 8.0))
    boxes = np.stack([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], axis=1)
    return boxes, s.astype(np.float64), c.astype(int)


def postprocess(boxes: np.ndarray, scores: np.ndarray, classes: np.ndarray, *, iou: float = NMS_IOU,
                agnostic_iou: float = AGNOSTIC_IOU) -> list[int]:
    """Per-class NMS, then a class-agnostic pass for one symbol read as two classes."""
    keep: list[int] = []
    for k in np.unique(classes):
        idx = np.nonzero(classes == k)[0]
        keep.extend(int(idx[i]) for i in nms(boxes[idx], scores[idx], iou))
    if not keep:
        return []
    keep_arr = np.asarray(keep)
    final = nms(boxes[keep_arr], scores[keep_arr], agnostic_iou)
    return [int(keep_arr[i]) for i in final]


# ============================================================================ model
@dataclass
class ModelInfo:
    path: Path
    classes: list[str]
    px_per_pt: float = DEFAULT_PX_PER_PT
    stride: int = 4
    tile: int = 640
    overlap: int = 160
    threshold: float = DEFAULT_THRESHOLD
    version: str = ""
    meta: dict[str, Any] = field(default_factory=dict)


_LOCK = threading.Lock()
_CACHE: dict[tuple[str, float], tuple[Any, ModelInfo]] = {}


def default_model_path() -> Optional[Path]:
    """The installed model file, or None (``DETECTOR_MODEL``, then the default places)."""
    from app.config import BACKEND_DIR, get_settings

    s = get_settings()
    configured = str(getattr(s, "DETECTOR_MODEL", "") or "").strip()
    if configured:
        p = Path(configured).expanduser()
        if not p.is_absolute():
            p = (BACKEND_DIR / p).resolve()
        return p if p.is_file() else None
    for p in (Path(s.DATA_DIR) / "models" / MODEL_FILENAME, BACKEND_DIR / "models" / MODEL_FILENAME):
        if p.is_file():
            return p
    return None


def read_metadata(model_path: Path, session: Any = None) -> dict[str, Any]:
    """Sidecar ``.json`` next to the model, else the metadata embedded in the ONNX file."""
    side = model_path.with_suffix(".json")
    if side.is_file():
        try:
            return json.loads(side.read_text())
        except (OSError, ValueError):
            log.warning("unreadable detector metadata %s", side)
    if session is not None:
        try:
            props = session.get_modelmeta().custom_metadata_map or {}
            if "detector" in props:
                return json.loads(props["detector"])
        except Exception:  # pragma: no cover - defensive
            log.warning("no detector metadata embedded in %s", model_path)
    return {}


def _info_from_meta(path: Path, meta: dict[str, Any]) -> ModelInfo:
    if meta.get("format") not in (None, MODEL_FORMAT):
        raise ValueError(f"{path.name} is not a symbol detector model")
    classes = [str(c) for c in meta.get("classes") or []]
    if not classes:
        raise ValueError(f"{path.name} has no class list")
    return ModelInfo(
        path=path, classes=classes,
        px_per_pt=float(meta.get("px_per_pt") or DEFAULT_PX_PER_PT),
        stride=int(meta.get("stride") or 4),
        tile=int(meta.get("tile") or 640),
        overlap=int(meta.get("overlap") or 160),
        threshold=float(meta.get("threshold") or DEFAULT_THRESHOLD),
        version=str(meta.get("version") or ""),
        meta=meta,
    )


def _new_session(path: Path) -> Any:
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = max(1, min(4, os.cpu_count() or 1))
    opts.inter_op_num_threads = 1
    return ort.InferenceSession(str(path), sess_options=opts, providers=["CPUExecutionProvider"])


def load_model(model_path: str | Path | None = None) -> Optional[tuple[Any, ModelInfo]]:
    """(onnxruntime session, :class:`ModelInfo`) for ``model_path`` (default: the installed
    model), cached per file and modification time. None when no usable model exists."""
    path = Path(model_path) if model_path else default_model_path()
    if path is None or not path.is_file():
        return None
    key = (str(path.resolve()), path.stat().st_mtime)
    with _LOCK:
        hit = _CACHE.get(key)
        if hit is not None:
            return hit
        try:
            session = _new_session(path)
            info = _info_from_meta(path, read_metadata(path, session))
        except Exception:
            log.exception("symbol detector model %s could not be loaded", path)
            return None
        _CACHE.clear()
        _CACHE[key] = (session, info)
        return session, info


def available(model_path: str | Path | None = None) -> bool:
    return load_model(model_path) is not None


def model_info(model_path: str | Path | None = None) -> Optional[dict[str, Any]]:
    """Public summary of the installed model (classes, version, measured accuracy)."""
    loaded = load_model(model_path)
    if loaded is None:
        return None
    info = loaded[1]
    keep = ("version", "trained_at", "data_sources", "metrics", "class_counts", "architecture",
            "validated_on_reviewed_data", "real_scan_check")
    return {"path": str(info.path), "classes": list(info.classes), "px_per_pt": info.px_per_pt,
            "threshold": info.threshold, **{k: info.meta[k] for k in keep if k in info.meta}}


# ============================================================================ inference
def _page_size(page: Any) -> tuple[float, float]:
    if page is None:
        raise ValueError("page size is required")
    if isinstance(page, (tuple, list)):
        return float(page[0]), float(page[1])
    return float(page.width), float(page.height)


def _read_gray(image: str | Path | np.ndarray) -> np.ndarray:
    if isinstance(image, np.ndarray):
        img = image
        if img.ndim == 3:
            import cv2

            img = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY if img.shape[2] == 3 else cv2.COLOR_RGBA2GRAY)
        return img.astype(np.uint8)
    import cv2

    img = cv2.imread(str(image), cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise FileNotFoundError(f"cannot read image {image}")
    return img


def run_tiles(session: Any, info: ModelInfo, ink: np.ndarray, threshold: float
              ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Tiled inference on an ink image at the model resolution -> boxes (px), scores, classes."""
    grid = tile_grid(ink.shape[1], ink.shape[0], info.tile, info.overlap)
    all_b, all_s, all_c = [], [], []
    in_name = session.get_inputs()[0].name
    out_names = [o.name for o in session.get_outputs()]
    for k in range(0, len(grid), BATCH):
        batch = grid[k:k + BATCH]
        x = np.stack([crop_tile(ink, t, info.tile) for t in batch])[:, None]
        res = session.run(None, {in_name: x})
        named = dict(zip(out_names, res))
        if all(k in named for k in ("heatmap", "size", "offset")):
            hm, sz, off = named["heatmap"], named["size"], named["offset"]
        else:  # unnamed outputs: positional contract
            hm, sz, off = res[:3]
        for i, t in enumerate(batch):
            b, s, c = decode(hm[i], sz[i], off[i], stride=info.stride, threshold=threshold)
            if not len(s):
                continue
            b = b + np.array([t.x0, t.y0, t.x0, t.y0], dtype=np.float64)
            cx, cy = (b[:, 0] + b[:, 2]) / 2, (b[:, 1] + b[:, 3]) / 2
            own = (cx >= t.core[0]) & (cx < t.core[2]) & (cy >= t.core[1]) & (cy < t.core[3])
            all_b.append(b[own]), all_s.append(s[own]), all_c.append(c[own])
    if not all_b:
        return np.zeros((0, 4)), np.zeros(0), np.zeros(0, dtype=int)
    boxes, scores, classes = np.concatenate(all_b), np.concatenate(all_s), np.concatenate(all_c)
    keep = postprocess(boxes, scores, classes)
    return boxes[keep], scores[keep], classes[keep]


def detect_symbols(image_path: str | Path | np.ndarray, page: Any, threshold: Optional[float] = None, *,
                   model_path: str | Path | None = None, classes: Optional[Iterable[str]] = None,
                   region: Optional[Sequence[float]] = None) -> list[dict[str, Any]]:
    """Symbols on a sheet image.

    ``image_path``: the sheet render or scan (path or gray/RGB array) covering the whole page;
    ``page``: the ``PageData`` (or ``(width_pt, height_pt)``) the image shows;
    ``threshold``: minimum score (default: the model's own, ~0.35);
    ``classes``: only these types; ``region``: only symbols centred in this pt box.
    Returns ``[{"bbox_pt": [x0, y0, x1, y1], "type": str, "score": float}]`` best first, or
    ``[]`` when no model is installed.
    """
    loaded = load_model(model_path)
    if loaded is None:
        return []
    session, info = loaded
    import cv2

    w_pt, h_pt = _page_size(page)
    gray = _read_gray(image_path)
    src_px_per_pt = gray.shape[1] / max(w_pt, 1e-6)
    f = info.px_per_pt / src_px_per_pt
    if abs(f - 1.0) > 1e-3:
        size = (max(1, round(gray.shape[1] * f)), max(1, round(gray.shape[0] * f)))
        gray = cv2.resize(gray, size, interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_LINEAR)
    ink = 1.0 - gray.astype(np.float32) / 255.0
    thr = info.threshold if threshold is None else float(threshold)
    boxes, scores, cls = run_tiles(session, info, ink, thr)
    want = set(classes) if classes is not None else None
    out: list[dict[str, Any]] = []
    k = 1.0 / info.px_per_pt
    for b, s, c in zip(boxes, scores, cls):
        name = info.classes[int(c)] if 0 <= int(c) < len(info.classes) else "other"
        if want is not None and name not in want:
            continue
        x0, y0, x1, y1 = (float(v) * k for v in b)
        x0, y0, x1, y1 = max(0.0, x0), max(0.0, y0), min(w_pt, x1), min(h_pt, y1)
        if x1 <= x0 or y1 <= y0:
            continue
        if region is not None:
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            if not (region[0] <= cx <= region[2] and region[1] <= cy <= region[3]):
                continue
        out.append({"bbox_pt": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)], "type": name,
                    "score": round(float(s), 4)})
    out.sort(key=lambda d: -d["score"])
    return out


def to_detected_fixtures(detections: Sequence[dict[str, Any]], views: Sequence[Any] = ()) -> list[Any]:
    """Fixture-class detections as pipeline ``DetectedFixture`` objects (source "symbol",
    confidence = score). Inline components (:data:`COMPONENT_TYPES`) are left out: they
    belong on a pipe run. Symbols inside riser / detail views are dropped, like tags
    (isometric diagrams repeat the plan's fixtures)."""
    from app.pipeline.types import DetectedFixture
    from app.systems import FIXTURE_TYPES

    out = []
    for d in detections:
        t = d.get("type")
        if t not in FIXTURE_TYPES:
            continue
        x0, y0, x1, y1 = d["bbox_pt"]
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        view_id = None
        skip = False
        for v in views:
            bb = getattr(v, "bbox", None)
            if bb and bb[0] <= cx <= bb[2] and bb[1] <= cy <= bb[3]:
                if getattr(v, "kind", "plan") in ("riser", "detail"):
                    skip = True
                view_id = getattr(v, "id", None)
                break
        if skip:
            continue
        systems = FIXTURE_TYPES[t].systems
        out.append(DetectedFixture(bbox=(x0, y0, x1, y1), type=t, tag=None,
                                   system=systems[0] if len(systems) == 1 else None, view_id=view_id,
                                   confidence=float(d.get("score", 0.5)), source="symbol"))
    return out
