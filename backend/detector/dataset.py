"""Labeled images and COCO-style tile datasets on disk.

A :class:`LabeledImage` is a gray image (255 = paper) with symbol boxes in its pixels,
their class names and *ignore* boxes: regions that may hold a symbol nobody labeled
(an unreviewed detection, a symbol cut by the tile edge). Training neither rewards nor
punishes anything inside an ignore box.

On disk a dataset is a directory::

    <dir>/annotations.json      COCO: images, annotations (bbox = [x, y, w, h] px;
                                 iscrowd = 1 marks an ignore box), categories
    <dir>/images/<name>.png      8-bit gray tiles

Every image entry also records where it came from (``source``, ``project_id``,
``sheet_id``, ``tile`` origin, ``px_per_pt``) so a dataset can be traced back to the
reviewed sheet and rebuilt.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence

import cv2
import numpy as np

from app.pipeline.symbol_detector import Tile, tile_grid

ANNOTATIONS = "annotations.json"
IMAGES = "images"
MIN_VISIBLE = 0.6  # a box cut by a tile edge stays a label if this share of it is inside


@dataclass
class LabeledImage:
    image: np.ndarray  # uint8 gray, 255 = paper
    boxes: np.ndarray = field(default_factory=lambda: np.zeros((0, 4)))  # [n, 4] px x0 y0 x1 y1
    labels: list[str] = field(default_factory=list)
    ignore: np.ndarray = field(default_factory=lambda: np.zeros((0, 4)))  # [m, 4] px
    source: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.boxes = np.asarray(self.boxes, dtype=np.float64).reshape(-1, 4)
        self.ignore = np.asarray(self.ignore, dtype=np.float64).reshape(-1, 4)


# ============================================================================ geometry
def clip_boxes(boxes: np.ndarray, w: float, h: float) -> np.ndarray:
    b = np.asarray(boxes, dtype=np.float64).reshape(-1, 4).copy()
    b[:, [0, 2]] = b[:, [0, 2]].clip(0, w)
    b[:, [1, 3]] = b[:, [1, 3]].clip(0, h)
    return b


def _area(b: np.ndarray) -> np.ndarray:
    return np.clip(b[:, 2] - b[:, 0], 0, None) * np.clip(b[:, 3] - b[:, 1], 0, None)


def crop(img: LabeledImage, x0: int, y0: int, w: int, h: int, *, min_visible: float = MIN_VISIBLE,
         pad: bool = True) -> LabeledImage:
    """Crop ``img`` at (x0, y0) to w x h (paper padding past the edges when ``pad``).
    Boxes mostly outside become ignore boxes; boxes outside vanish."""
    H, W = img.image.shape[:2]
    out = np.full((h, w), 255, dtype=np.uint8) if pad else None
    sx0, sy0, sx1, sy1 = max(0, x0), max(0, y0), min(W, x0 + w), min(H, y0 + h)
    if out is not None and sx1 > sx0 and sy1 > sy0:
        out[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = img.image[sy0:sy1, sx0:sx1]
    off = np.array([x0, y0, x0, y0], dtype=np.float64)
    boxes, labels, ignore = [], [], [clip_boxes(img.ignore - off, w, h)]
    if len(img.boxes):
        rel = img.boxes - off
        cl = clip_boxes(rel, w, h)
        vis = _area(cl) / np.maximum(_area(rel), 1e-9)
        for k in range(len(rel)):
            if vis[k] >= min_visible:
                boxes.append(cl[k])
                labels.append(img.labels[k])
            elif vis[k] > 0:
                ignore.append(cl[k:k + 1])
    ig = np.concatenate(ignore) if ignore else np.zeros((0, 4))
    ig = ig[_area(ig) > 0] if len(ig) else ig
    return LabeledImage(out if out is not None else img.image[sy0:sy1, sx0:sx1].copy(),
                        np.asarray(boxes).reshape(-1, 4), labels, ig, img.source, dict(img.meta))


def tiles(img: LabeledImage, tile: int, overlap: int, *, min_visible: float = MIN_VISIBLE
          ) -> list[tuple[Tile, LabeledImage]]:
    """Cut a sheet into the same overlapping tiles inference uses."""
    H, W = img.image.shape[:2]
    return [(t, crop(img, t.x0, t.y0, tile, tile, min_visible=min_visible))
            for t in tile_grid(W, H, tile, overlap)]


def random_crop(img: LabeledImage, size: int, rng: np.random.Generator, *, focus: float = 0.7) -> LabeledImage:
    """A ``size`` crop; with probability ``focus`` it contains a random labeled box."""
    H, W = img.image.shape[:2]
    if len(img.boxes) and rng.random() < focus:
        b = img.boxes[rng.integers(len(img.boxes))]
        bw, bh = b[2] - b[0], b[3] - b[1]
        lo_x, hi_x = int(math.floor(b[2] - size)), int(math.ceil(b[0]))
        lo_y, hi_y = int(math.floor(b[3] - size)), int(math.ceil(b[1]))
        x0 = int(rng.integers(lo_x, hi_x + 1)) if bw < size and hi_x >= lo_x else int(b[0])
        y0 = int(rng.integers(lo_y, hi_y + 1)) if bh < size and hi_y >= lo_y else int(b[1])
    else:
        x0 = int(rng.integers(0, max(1, W - size + 1)))
        y0 = int(rng.integers(0, max(1, H - size + 1)))
    return crop(img, x0, y0, size, size)


def rescale(img: LabeledImage, f: float) -> LabeledImage:
    if abs(f - 1.0) < 1e-6:
        return img
    H, W = img.image.shape[:2]
    size = (max(1, round(W * f)), max(1, round(H * f)))
    im = cv2.resize(img.image, size, interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_LINEAR)
    return LabeledImage(im, img.boxes * f, list(img.labels), img.ignore * f, img.source, dict(img.meta))


def rot_flip(img: LabeledImage, k: int, flip: bool) -> LabeledImage:
    """Rotate by k x 90 degrees (counter-clockwise, like np.rot90) and optionally mirror."""
    im, boxes, ignore = img.image, img.boxes.copy(), img.ignore.copy()
    for _ in range(k % 4):
        h, w = im.shape[:2]
        im = np.rot90(im)

        def r(b: np.ndarray) -> np.ndarray:  # (x, y) -> (y, w - x)
            return np.stack([b[:, 1], w - b[:, 2], b[:, 3], w - b[:, 0]], axis=1) if len(b) else b

        boxes, ignore = r(boxes), r(ignore)
    if flip:
        w = im.shape[1]
        im = im[:, ::-1]

        def f(b: np.ndarray) -> np.ndarray:
            return np.stack([w - b[:, 2], b[:, 1], w - b[:, 0], b[:, 3]], axis=1) if len(b) else b

        boxes, ignore = f(boxes), f(ignore)
    return LabeledImage(np.ascontiguousarray(im), boxes, list(img.labels), ignore, img.source, dict(img.meta))


# ============================================================================ COCO on disk
class CocoWriter:
    """Writes tiles + ``annotations.json`` (call :meth:`close`; usable as a context manager)."""

    def __init__(self, out_dir: str | Path, classes: Sequence[str], info: Optional[dict[str, Any]] = None) -> None:
        self.dir = Path(out_dir)
        (self.dir / IMAGES).mkdir(parents=True, exist_ok=True)
        self.classes = list(classes)
        self.cat = {c: i + 1 for i, c in enumerate(self.classes)}
        self.images: list[dict[str, Any]] = []
        self.annotations: list[dict[str, Any]] = []
        self.info = dict(info or {})

    def add(self, name: str, img: LabeledImage, **extra: Any) -> None:
        image_id = len(self.images) + 1
        fname = f"{IMAGES}/{name}.png"
        cv2.imwrite(str(self.dir / fname), img.image)
        h, w = img.image.shape[:2]
        self.images.append({"id": image_id, "file_name": fname, "width": int(w), "height": int(h),
                            "source": img.source, **img.meta, **extra})

        def ann(b: np.ndarray, cat: int, crowd: int) -> None:
            x0, y0, x1, y1 = (float(v) for v in b)
            self.annotations.append({"id": len(self.annotations) + 1, "image_id": image_id, "category_id": cat,
                                     "bbox": [round(x0, 2), round(y0, 2), round(x1 - x0, 2), round(y1 - y0, 2)],
                                     "area": round((x1 - x0) * (y1 - y0), 2), "iscrowd": crowd})

        for b, lab in zip(img.boxes, img.labels):
            if lab in self.cat:
                ann(b, self.cat[lab], 0)
            else:
                ann(b, 0, 1)  # class not in the vocabulary: do not train on it either way
        for b in img.ignore:
            ann(b, 0, 1)

    def close(self) -> Path:
        path = self.dir / ANNOTATIONS
        doc = {"info": {"format": "estimator-detector-tiles", "version": 1, **self.info},
               "images": self.images, "annotations": self.annotations,
               "categories": [{"id": i, "name": c} for c, i in self.cat.items()]}
        path.write_text(json.dumps(doc, indent=1))
        return path

    def __enter__(self) -> "CocoWriter":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


class CocoDataset:
    """A tile dataset written by :class:`CocoWriter` (images read lazily)."""

    def __init__(self, path: str | Path) -> None:
        self.dir = Path(path)
        doc = json.loads((self.dir / ANNOTATIONS).read_text())
        self.info = doc.get("info", {})
        cats = {c["id"]: c["name"] for c in doc.get("categories", [])}
        self.entries: list[dict[str, Any]] = []
        by_img: dict[int, dict[str, Any]] = {}
        for im in doc.get("images", []):
            e = {"image": im, "boxes": [], "labels": [], "ignore": []}
            by_img[im["id"]] = e
            self.entries.append(e)
        for a in doc.get("annotations", []):
            e = by_img.get(a["image_id"])
            if e is None:
                continue
            x, y, w, h = a["bbox"]
            b = [x, y, x + w, y + h]
            if a.get("iscrowd") or a.get("category_id") not in cats:
                e["ignore"].append(b)
            else:
                e["boxes"].append(b)
                e["labels"].append(cats[a["category_id"]])

    def __len__(self) -> int:
        return len(self.entries)

    def class_counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for e in self.entries:
            for lab in e["labels"]:
                out[lab] = out.get(lab, 0) + 1
        return out

    def load(self, i: int) -> LabeledImage:
        e = self.entries[i]
        im = cv2.imread(str(self.dir / e["image"]["file_name"]), cv2.IMREAD_GRAYSCALE)
        if im is None:
            raise FileNotFoundError(self.dir / e["image"]["file_name"])
        return LabeledImage(im, np.asarray(e["boxes"]).reshape(-1, 4), list(e["labels"]),
                            np.asarray(e["ignore"]).reshape(-1, 4), e["image"].get("source", str(self.dir)),
                            {k: v for k, v in e["image"].items() if k not in ("id", "file_name")})

    def __iter__(self) -> Iterable[LabeledImage]:
        for i in range(len(self)):
            yield self.load(i)
