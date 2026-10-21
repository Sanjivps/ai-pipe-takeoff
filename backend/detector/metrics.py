"""Detection accuracy: average precision at IoU 0.5 (numpy only).

AP is the area under the precision/recall curve (all-point interpolation, as in PASCAL
VOC 2010+), per class, over every image of an evaluation set; mAP@0.5 is its mean over
the classes that have ground truth. A detection that matches no ground truth box but
lies in an *ignore* region (a symbol nobody labeled, a riser-view tag) is neither a true
nor a false positive. :func:`evaluate` also reports precision / recall at the operating
threshold the app uses, which is what an estimator experiences.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Optional, Sequence

import numpy as np

from app.pipeline.symbol_detector import iou_matrix


@dataclass
class ImageResult:
    gt_boxes: np.ndarray
    gt_labels: Sequence[str]
    det_boxes: np.ndarray
    det_labels: Sequence[str]
    det_scores: np.ndarray
    ignore: np.ndarray = field(default_factory=lambda: np.zeros((0, 4)))


def _ioa(det: np.ndarray, region: np.ndarray) -> np.ndarray:
    """Share of each detection box inside each region box."""
    if not len(det) or not len(region):
        return np.zeros((len(det), len(region)))
    ix0 = np.maximum(det[:, None, 0], region[None, :, 0])
    iy0 = np.maximum(det[:, None, 1], region[None, :, 1])
    ix1 = np.minimum(det[:, None, 2], region[None, :, 2])
    iy1 = np.minimum(det[:, None, 3], region[None, :, 3])
    inter = np.clip(ix1 - ix0, 0, None) * np.clip(iy1 - iy0, 0, None)
    area = np.clip(det[:, 2] - det[:, 0], 1e-9, None) * np.clip(det[:, 3] - det[:, 1], 1e-9, None)
    return inter / area[:, None]


def _ap(tp: np.ndarray, npos: int) -> float:
    if npos == 0:
        return float("nan")
    if not len(tp):
        return 0.0
    ctp = np.cumsum(tp)
    cfp = np.cumsum(1 - tp)
    rec = ctp / npos
    prec = ctp / np.maximum(ctp + cfp, 1e-9)
    mrec = np.concatenate([[0.0], rec, [1.0]])
    mpre = np.concatenate([[0.0], prec, [0.0]])
    for i in range(len(mpre) - 2, -1, -1):
        mpre[i] = max(mpre[i], mpre[i + 1])
    idx = np.nonzero(mrec[1:] != mrec[:-1])[0]
    return float(np.sum((mrec[idx + 1] - mrec[idx]) * mpre[idx + 1]))


def evaluate(results: Iterable[ImageResult], iou: float = 0.5, threshold: Optional[float] = None,
             classes: Optional[Sequence[str]] = None) -> dict[str, Any]:
    """{"map50", "per_class": {cls: {"ap", "gt", "tp", "fp", "fn", "precision", "recall"}},
    "precision", "recall", "tp", "fp", "fn", "images"} (counts at ``threshold``)."""
    results = list(results)
    names = set(classes or [])
    for r in results:
        names.update(r.gt_labels)
        names.update(r.det_labels)
    per: dict[str, Any] = {}
    thr = -1.0 if threshold is None else threshold
    tot_tp = tot_fp = tot_fn = 0
    for cls in sorted(names):
        scores, tps = [], []
        npos = 0
        tp_t = fp_t = 0
        for r in results:
            g = np.asarray(r.gt_boxes, dtype=np.float64).reshape(-1, 4)[np.asarray(r.gt_labels, dtype=object) == cls] \
                if len(r.gt_labels) else np.zeros((0, 4))
            dl = np.asarray(r.det_labels, dtype=object)
            sel = np.nonzero(dl == cls)[0] if len(dl) else np.zeros(0, dtype=int)
            d = np.asarray(r.det_boxes, dtype=np.float64).reshape(-1, 4)[sel]
            s = np.asarray(r.det_scores, dtype=np.float64)[sel]
            npos += len(g)
            order = np.argsort(-s, kind="stable")
            d, s = d[order], s[order]
            used = np.zeros(len(g), bool)
            ious = iou_matrix(d, g)
            ign = _ioa(d, np.asarray(r.ignore, dtype=np.float64).reshape(-1, 4))
            for i in range(len(d)):
                j = -1
                if len(g):
                    cand = np.where(used, -1.0, ious[i])
                    j = int(np.argmax(cand))
                    if cand[j] < iou:
                        j = -1
                if j >= 0:
                    used[j] = True
                    scores.append(s[i]), tps.append(1)
                    if s[i] >= thr:
                        tp_t += 1
                elif ign.shape[1] and ign[i].max() >= 0.5:
                    continue  # inside an ignore region: does not count
                else:
                    scores.append(s[i]), tps.append(0)
                    if s[i] >= thr:
                        fp_t += 1
        order = np.argsort(-np.asarray(scores), kind="stable") if scores else np.zeros(0, int)
        ap = _ap(np.asarray(tps, dtype=np.float64)[order], npos)
        fn_t = npos - tp_t
        per[cls] = {"ap": None if np.isnan(ap) else round(ap, 4), "gt": npos, "tp": tp_t, "fp": fp_t, "fn": fn_t,
                    "precision": round(tp_t / (tp_t + fp_t), 4) if tp_t + fp_t else None,
                    "recall": round(tp_t / npos, 4) if npos else None}
        tot_tp, tot_fp, tot_fn = tot_tp + tp_t, tot_fp + fp_t, tot_fn + fn_t
    aps = [v["ap"] for v in per.values() if v["ap"] is not None]
    return {"map50": round(float(np.mean(aps)), 4) if aps else None, "per_class": per,
            "tp": tot_tp, "fp": tot_fp, "fn": tot_fn,
            "precision": round(tot_tp / (tot_tp + tot_fp), 4) if tot_tp + tot_fp else None,
            "recall": round(tot_tp / (tot_tp + tot_fn), 4) if tot_tp + tot_fn else None,
            "images": len(results), "threshold": threshold}
