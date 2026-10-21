"""The detector network, its training targets and loss (PyTorch, training only).

A small anchor-free CenterNet-style detector (Zhou et al., "Objects as Points", 2019;
this is our own implementation, plain PyTorch, BSD-licensed dependencies only):

* backbone: a stem and four stages of depthwise-separable residual blocks down to 1/32,
  from scratch (no pretrained weights: drawings are 1-channel line art, nothing like
  ImageNet photos, and no third-party weight licence is involved);
* neck: a top-down feature pyramid back to 1/4 resolution;
* heads at stride 4: a per-class centre heatmap (sigmoid), the log box size, and the
  sub-cell centre offset.

The ONNX export (:class:`ExportWrapper`) applies the sigmoids, so the graph's outputs
are exactly the contract in ``app/pipeline/symbol_detector.py``. ~0.6 M parameters; a
640 x 640 tile costs ~1.3 GFLOP (about 30-60 ms on one laptop CPU core set).
"""
from __future__ import annotations

import math
from typing import Sequence

import numpy as np
import torch
import torch.nn.functional as F
from torch import nn

STRIDE = 4
MAX_OBJECTS = 128


def cbr(cin: int, cout: int, stride: int = 1, k: int = 3, groups: int = 1, dilation: int = 1) -> nn.Sequential:
    pad = (k // 2) * dilation
    return nn.Sequential(nn.Conv2d(cin, cout, k, stride, pad, dilation=dilation, groups=groups, bias=False),
                         nn.BatchNorm2d(cout), nn.ReLU(inplace=True))


class Block(nn.Module):
    """Depthwise-separable residual block."""

    def __init__(self, ch: int, dilation: int = 1) -> None:
        super().__init__()
        self.dw = cbr(ch, ch, groups=ch, dilation=dilation)
        self.pw = nn.Sequential(nn.Conv2d(ch, ch, 1, bias=False), nn.BatchNorm2d(ch))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return F.relu(x + self.pw(self.dw(x)))


class Down(nn.Module):
    def __init__(self, cin: int, cout: int, blocks: int, dilation: int = 1) -> None:
        super().__init__()
        self.down = nn.Sequential(cbr(cin, cin, 2, groups=cin), cbr(cin, cout, k=1))
        self.blocks = nn.Sequential(*[Block(cout, dilation if i % 2 else 1) for i in range(blocks)])

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.blocks(self.down(x))


class SymbolNet(nn.Module):
    def __init__(self, num_classes: int, width: int = 1) -> None:
        super().__init__()
        c = [16, 32, 64, 96, 128]
        c = [v * width for v in c]
        neck = 64 * width
        self.num_classes = num_classes
        self.stem = nn.Sequential(cbr(1, c[0], 2), cbr(c[0], c[0]))  # 1/2
        self.s4 = Down(c[0], c[1], 2)  # 1/4
        self.s8 = Down(c[1], c[2], 2)  # 1/8
        self.s16 = Down(c[2], c[3], 3, dilation=2)  # 1/16
        self.s32 = Down(c[3], c[4], 2, dilation=2)  # 1/32
        self.lat = nn.ModuleList([nn.Conv2d(ch, neck, 1) for ch in (c[1], c[2], c[3], c[4])])
        self.smooth = nn.ModuleList([cbr(neck, neck) for _ in range(3)])

        def head(out: int) -> nn.Sequential:
            return nn.Sequential(cbr(neck, neck), nn.Conv2d(neck, out, 1))

        self.hm = head(num_classes)
        self.size = head(2)
        self.off = head(2)
        nn.init.constant_(self.hm[-1].bias, -2.19)  # prior 0.1
        nn.init.constant_(self.size[-1].bias, math.log(24.0))

    def forward(self, x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        x = self.stem(x)
        f4 = self.s4(x)
        f8 = self.s8(f4)
        f16 = self.s16(f8)
        f32 = self.s32(f16)
        p = self.lat[3](f32)
        p = self.smooth[0](self.lat[2](f16) + F.interpolate(p, scale_factor=2.0, mode="nearest"))
        p = self.smooth[1](self.lat[1](f8) + F.interpolate(p, scale_factor=2.0, mode="nearest"))
        p = self.smooth[2](self.lat[0](f4) + F.interpolate(p, scale_factor=2.0, mode="nearest"))
        return self.hm(p), self.size(p), self.off(p)  # logits, log size, offset logits


class ExportWrapper(nn.Module):
    """Inference graph: sigmoid heatmap, log size, sigmoid offset."""

    def __init__(self, net: SymbolNet) -> None:
        super().__init__()
        self.net = net

    def forward(self, image: torch.Tensor):
        hm, size, off = self.net(image)
        return torch.sigmoid(hm), size, torch.sigmoid(off)


# ============================================================================ targets (numpy)
def gaussian_radius(h: float, w: float, min_overlap: float = 0.7) -> float:
    a1, b1, c1 = 1.0, h + w, w * h * (1 - min_overlap) / (1 + min_overlap)
    r1 = (b1 + math.sqrt(max(0.0, b1 ** 2 - 4 * a1 * c1))) / 2
    a2, b2, c2 = 4.0, 2 * (h + w), (1 - min_overlap) * w * h
    r2 = (b2 + math.sqrt(max(0.0, b2 ** 2 - 4 * a2 * c2))) / 2
    a3, b3, c3 = 4 * min_overlap, -2 * min_overlap * (h + w), (min_overlap - 1) * w * h
    r3 = (b3 + math.sqrt(max(0.0, b3 ** 2 - 4 * a3 * c3))) / 2
    return min(r1, r2, r3)


def _draw_gaussian(hm: np.ndarray, cx: int, cy: int, radius: int) -> None:
    d = 2 * radius + 1
    sigma = d / 6.0
    ys, xs = np.ogrid[-radius:radius + 1, -radius:radius + 1]
    g = np.exp(-(xs * xs + ys * ys) / (2 * sigma * sigma))
    H, W = hm.shape
    l, r = min(cx, radius), min(W - cx, radius + 1)
    t, b = min(cy, radius), min(H - cy, radius + 1)
    if r <= 0 or b <= 0 or l < 0 or t < 0:
        return
    np.maximum(hm[cy - t:cy + b, cx - l:cx + r], g[radius - t:radius + b, radius - l:radius + r],
               out=hm[cy - t:cy + b, cx - l:cx + r])


def build_targets(size: int, boxes: np.ndarray, classes: Sequence[int], ignore: np.ndarray, num_classes: int,
                  stride: int = STRIDE) -> dict[str, np.ndarray]:
    """Heatmap / mask / regression targets for one ``size`` x ``size`` tile."""
    o = size // stride
    hm = np.zeros((num_classes, o, o), np.float32)
    mask = np.ones((o, o), np.float32)
    ind = np.zeros(MAX_OBJECTS, np.int64)
    reg_mask = np.zeros(MAX_OBJECTS, np.float32)
    wh = np.zeros((MAX_OBJECTS, 2), np.float32)
    off = np.zeros((MAX_OBJECTS, 2), np.float32)
    for b in np.asarray(ignore).reshape(-1, 4):
        x0, y0 = int(max(0, math.floor(b[0] / stride))), int(max(0, math.floor(b[1] / stride)))
        x1, y1 = int(min(o, math.ceil(b[2] / stride))), int(min(o, math.ceil(b[3] / stride)))
        mask[y0:y1, x0:x1] = 0.0
    n = 0
    for b, c in zip(np.asarray(boxes).reshape(-1, 4), classes):
        w, h = float(b[2] - b[0]), float(b[3] - b[1])
        if w <= 0.5 or h <= 0.5 or n >= MAX_OBJECTS or c < 0:
            continue
        cx, cy = (b[0] + b[2]) / 2 / stride, (b[1] + b[3]) / 2 / stride
        ix, iy = int(min(o - 1, max(0, math.floor(cx)))), int(min(o - 1, max(0, math.floor(cy))))
        r = max(0, int(gaussian_radius(h / stride, w / stride)))
        _draw_gaussian(hm[c], ix, iy, r)
        hm[c, iy, ix] = 1.0
        mask[iy, ix] = 1.0
        ind[n] = iy * o + ix
        reg_mask[n] = 1.0
        wh[n] = (math.log(w), math.log(h))
        off[n] = (cx - ix, cy - iy)
        n += 1
    return {"hm": hm, "mask": mask, "ind": ind, "reg_mask": reg_mask, "wh": wh, "off": off}


# ============================================================================ loss
def focal_loss(logits: torch.Tensor, gt: torch.Tensor, mask: torch.Tensor) -> torch.Tensor:
    pred = torch.sigmoid(logits).clamp(1e-4, 1 - 1e-4)
    pos = gt.eq(1).float()
    neg = (1 - pos) * mask.unsqueeze(1)
    pos_loss = torch.log(pred) * (1 - pred) ** 2 * pos
    neg_loss = torch.log(1 - pred) * pred ** 2 * (1 - gt) ** 4 * neg
    num_pos = pos.sum().clamp(min=1.0)
    return -(pos_loss.sum() + neg_loss.sum()) / num_pos


def _gather(feat: torch.Tensor, ind: torch.Tensor) -> torch.Tensor:
    n, c, h, w = feat.shape
    f = feat.view(n, c, h * w).permute(0, 2, 1)
    return f.gather(1, ind.unsqueeze(2).expand(-1, -1, c))


def detection_loss(out: tuple[torch.Tensor, torch.Tensor, torch.Tensor], t: dict[str, torch.Tensor],
                   w_size: float = 1.0, w_off: float = 1.0) -> tuple[torch.Tensor, dict[str, float]]:
    hm, size, off = out
    l_hm = focal_loss(hm, t["hm"], t["mask"])
    m = t["reg_mask"].unsqueeze(2)
    denom = m.sum().clamp(min=1.0) * 2
    l_size = (torch.abs(_gather(size, t["ind"]) - t["wh"]) * m).sum() / denom
    l_off = (torch.abs(torch.sigmoid(_gather(off, t["ind"])) - t["off"]) * m).sum() / denom
    loss = l_hm + w_size * l_size + w_off * l_off
    return loss, {"hm": float(l_hm.detach()), "size": float(l_size.detach()), "off": float(l_off.detach())}
