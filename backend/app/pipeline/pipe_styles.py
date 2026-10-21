"""Which pens draw pipes, and which piping system each pipe pen defaults to.

Every stroke style (``Style.key``) of a page is classified with this precedence:

1. ``settings.style_overrides`` - the estimator's choice in the Layers panel;
2. the legend's line types (``LegendLineType.style``) - the pen of each system's
   legend sample (several systems sharing one pen -> pipe, system from labels);
3. the CAD layer name (AIA/NCS conventions: ``P-SANR-PIPE`` -> SAN, ``A-WALL`` -> not
   pipe ...);
4. evidence: pipe labels vote for the pen of the pipe they annotate (the nearest
   roughly parallel stroke within ~2 text heights, a stroke that ends at the label's
   gap, or the stroke a leader arrow points at), combined with shape priors - pipes are
   long straight orthogonal/45 degree chains, not curves, tiny glyph strokes, small
   closed symbols, light-gray background, dash-dot centre lines or paired parallel
   double lines (walls, ductwork), and they live inside the drawing views.

Real sets often draw *all* piping with one pen; that pen then collects labels of many
systems: it is classified as pipe with no default system (``classification`` =
``"UNKNOWN"``) and every run takes its system from its own labels.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Optional, Sequence

import numpy as np

from app.systems import SYSTEMS

from .types import BBox, Legend, PageData, PipelineSettings, StyleStat

__all__ = ["StyleVerdict", "SegmentTable", "classify_layer", "classify_styles", "style_stats", "color_lightness"]

# ----------------------------------------------------------------------------- layers

# Tokens of layers that never hold piping (checked first, anywhere in the name).
_NON_PIPE_SUBSTRINGS = (
    "ANNO", "DIMS", "GRID", "TEXT", "DUCT", "EQPM", "TTLB", "TITL", "BORD", "SYMB", "FIXT", "NOTE", "REVS",
    "SCHD", "LGND", "HATCH", "PATT", "DEFPOINTS", "VPORT", "VIEWPORT", "IDEN", "TAGS", "FURN", "DOOR", "WALL",
    "CLNG", "LITE", "POWR",
)
_NON_PIPE_DISCIPLINES = {"A", "E", "S", "I", "L", "T"}  # architectural, electrical, structural, interiors...

# (system, regex on the upper-cased layer name); first match wins, so specific before generic.
_PIPE_LAYER_RULES: tuple[tuple[Optional[str], re.Pattern[str]], ...] = tuple(
    (sysc, re.compile(rx)) for sysc, rx in (
        ("HWR", r"^P-DOMW-R|HWR|RECIRC|DHWR"),
        ("CW", r"^P-DOMW-C|-CW\b|-CW-|DCW"),
        ("HW", r"^P-DOMW-H|-HW\b|-HW-|DHW"),
        ("SAN", r"^P-SANR|SAN|WAST|SOIL"),
        ("VENT", r"VENT"),
        ("GAS", r"GAS"),
        ("STORM", r"STRM|STORM"),
        ("CD", r"COND"),
        ("HHW", r"^M-HOTW|HHW"),
        ("CHW", r"^M-CHIL|CHW"),
        ("CNDW", r"CNDW"),
        ("RL", r"^M-REFG|REFG|REFR"),
        (None, r"PIPE|PIPING|^P-DOMW|-PIP\b"),
    )
)


def classify_layer(layer: str) -> tuple[Optional[bool], Optional[str]]:
    """``(is_pipe, system)`` from a CAD layer name; ``(None, None)`` when the name says nothing."""
    name = (layer or "").strip().upper()
    if not name:
        return None, None
    tokens = [t for t in re.split(r"[-_ .|$]+", name) if t]
    if any(s in name for s in _NON_PIPE_SUBSTRINGS):
        return False, None
    if tokens and tokens[0] in _NON_PIPE_DISCIPLINES and len(tokens) > 1:
        return False, None
    for system, rx in _PIPE_LAYER_RULES:
        if rx.search(name):
            return True, system
    return None, None


# ----------------------------------------------------------------------------- inputs

@dataclass
class SegmentTable:
    """Straight + curved stroked segments of a page as arrays (fill-only styles excluded)."""

    xy: np.ndarray  # (n, 4)
    style: np.ndarray  # (n,) index into ``keys``
    curve: np.ndarray  # (n,) bool
    path: np.ndarray  # (n,) VPath id
    seg_id: np.ndarray  # (n,) Segment.id
    keys: list[str]  # style keys
    small_closed: np.ndarray  # (n,) bool: belongs to a small closed path (symbol)
    inside: np.ndarray  # (n,) bool: midpoint inside a drawing view (all True without views)

    @property
    def length(self) -> np.ndarray:
        d = self.xy[:, 2:] - self.xy[:, :2]
        return np.hypot(d[:, 0], d[:, 1])

    def __len__(self) -> int:
        return len(self.style)


@dataclass
class StyleVerdict:
    key: str
    is_pipe: bool
    system: Optional[str]  # default system of the pen (None: pipe of mixed / unknown system)
    source: str  # override | legend | layer | labels | none
    score: float
    label_hits: int = 0
    label_systems: Counter = field(default_factory=Counter)
    stat: Optional[StyleStat] = None


# ----------------------------------------------------------------------------- features

def color_lightness(color: str) -> float:
    """Relative luminance 0 (black) .. 1 (white) of '#rrggbb'; 0 for unknown."""
    if not color or not color.startswith("#") or len(color) != 7:
        return 0.0
    try:
        r, g, b = (int(color[i:i + 2], 16) / 255.0 for i in (1, 3, 5))
    except ValueError:
        return 0.0
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _is_gray(color: str) -> bool:
    if not color or not color.startswith("#") or len(color) != 7:
        return False
    try:
        r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    except ValueError:
        return False
    return max(r, g, b) - min(r, g, b) < 24 and max(r, g, b) >= 90


def _dash_numbers(dashes: str) -> int:
    return len([t for t in (dashes or "").split() if t.strip()])


def _paired_fraction(xy: np.ndarray, style: np.ndarray, n_styles: int, text: float) -> np.ndarray:
    """Per style: fraction of long-segment length running parallel to another stroke of
    the same style at a wall / duct-like spacing (double lines)."""
    out = np.zeros(n_styles)
    if len(xy) == 0:
        return out
    d = xy[:, 2:] - xy[:, :2]
    length = np.hypot(d[:, 0], d[:, 1])
    long_ = length >= 3.0 * text
    if not long_.any():
        return out
    idx = np.nonzero(long_)[0]
    th = np.round((np.arctan2(d[idx, 1], d[idx, 0]) % np.pi) / math.radians(1.0)).astype(np.int64) % 180
    ux, uy = np.cos(np.radians(th)), np.sin(np.radians(th))
    mid = (xy[idx, :2] + xy[idx, 2:]) / 2.0
    rho = ux * mid[:, 1] - uy * mid[:, 0]
    t_mid = ux * mid[:, 0] + uy * mid[:, 1]
    half = length[idx] / 2.0
    order = np.lexsort((rho, th, style[idx]))
    st, ths, rs, tm, hf = style[idx][order], th[order], rho[order], t_mid[order], half[order]
    paired = np.zeros(len(order), dtype=bool)
    lo, hi = 0.25 * text, 6.0 * text
    for k in range(1, 16):
        if k >= len(order):
            break
        same = (st[k:] == st[:-k]) & (ths[k:] == ths[:-k])
        dr = rs[k:] - rs[:-k]
        ok = same & (dr >= lo) & (dr <= hi)
        if not ok.any():
            continue
        ov = np.minimum(tm[k:] + hf[k:], tm[:-k] + hf[:-k]) - np.maximum(tm[k:] - hf[k:], tm[:-k] - hf[:-k])
        ok &= ov >= 0.5 * np.minimum(2 * hf[k:], 2 * hf[:-k])
        paired[k:] |= ok
        paired[:-k] |= ok
    w = length[idx][order]
    tot = np.bincount(st, w, n_styles)
    pw = np.bincount(st, w * paired, n_styles)
    np.divide(pw, tot, out=out, where=tot > 0)
    return out


# ----------------------------------------------------------------------------- classify

def classify_styles(
    page: PageData,
    table: SegmentTable,
    label_votes: Sequence[tuple[int, Optional[str], Sequence[str]]],
    text: float,
    legend: Optional[Legend],
    settings: PipelineSettings,
    has_views: bool,
) -> list[StyleVerdict]:
    """Classify every style of ``table.keys``.

    ``label_votes``: one ``(style index, system, alt systems)`` per pipe label whose
    annotated stroke was found.
    """
    k = len(table.keys)
    length = table.length
    straight = ~table.curve
    tot = np.bincount(table.style, length, k)
    nseg = np.bincount(table.style, minlength=k)
    d = table.xy[:, 2:] - table.xy[:, :2]
    ang = np.degrees(np.arctan2(d[:, 1], d[:, 0])) % 180.0
    ortho = (np.abs(((ang + 22.5) % 45.0) - 22.5) <= 2.0) & straight
    iso = (np.abs(((ang + 15.0) % 30.0) - 15.0) <= 2.0) & straight
    f_ortho = _frac(np.bincount(table.style, length * ortho, k), tot)
    f_axial = _frac(np.bincount(table.style, length * (ortho | iso), k), tot)
    f_curve = _frac(np.bincount(table.style, length * table.curve, k), tot)
    f_short = _frac(np.bincount(table.style, length * (length < 0.45 * text), k), tot)
    f_closed = _frac(np.bincount(table.style, length * table.small_closed, k), tot)
    f_out = _frac(np.bincount(table.style, length * ~table.inside, k), tot) if has_views else np.zeros(k)
    f_paired = _paired_fraction(table.xy[straight], table.style[straight], k, text)

    hits = np.zeros(k, dtype=np.int64)
    sys_votes: list[Counter] = [Counter() for _ in range(k)]
    for si, system, alts in label_votes:
        hits[si] += 1
        syss = [s for s in (alts or ([system] if system else [])) if s]
        for s in syss:
            sys_votes[si][s] += 1.0 / len(syss)

    # Label evidence must be proportionate to the pen's extent: a background pen (ceiling
    # grid, floor tile, casework) collects a few stray votes over a huge length. Compare
    # each pen's hits per pt with the best-labelled pen's (floor: tiny pens can't set the bar).
    dens = hits / np.maximum(tot, 100.0 * text)
    ref_dens = float(dens[hits >= 2].max()) if (hits >= 2).any() else 0.0

    legend_map: dict[str, set[str]] = {}
    if legend is not None:
        for lt in legend.line_types or []:
            if lt.style:
                legend_map.setdefault(lt.style, set()).add(lt.system)

    overrides = settings.style_overrides or {}
    verdicts: list[StyleVerdict] = []
    for i, key in enumerate(table.keys):
        st = page.styles.get(key)
        color = st.color if st else ""
        dashes = st.dashes if st else ""
        layer = st.layer if st else ""
        prior = 0.6
        prior -= 0.5 * f_curve[i] + 0.4 * f_short[i] + 0.45 * f_closed[i] + 0.45 * f_out[i]
        prior -= 0.25 * max(0.0, 0.85 - f_axial[i]) / 0.85
        if _is_gray(color) and color_lightness(color) > 0.35:
            prior -= 0.3
        dash_dot = 0.35 if _dash_numbers(dashes) >= 4 else 0.0
        prior -= dash_dot  # dash-dot: centre / grid / property lines
        prior -= 0.3 * max(0.0, f_paired[i] - 0.35) / 0.65
        h = int(hits[i])
        score = prior + (min(0.4, 0.15 + 0.1 * h) if h else -0.15)
        score = float(np.clip(score, 0.0, 1.0))
        votes = sys_votes[i]
        label_sys = _pure_system(votes)

        source, is_pipe, system = "none", False, None
        if key in overrides:
            val = overrides[key]
            source = "override"
            is_pipe = val is not None
            system = val if val in SYSTEMS and val != "UNKNOWN" else None
        elif key in legend_map and prior + dash_dot >= 0.3:
            # An explicit legend linetype outranks the dash-dot 'centre line' prior (legend
            # line types exist only for rows naming a pipe system); the geometry guards stay.
            source, is_pipe = "legend", True
            sy = legend_map[key]
            system = next(iter(sy)) if len(sy) == 1 else label_sys
        else:
            lp, lsys = classify_layer(layer)
            if lp is not None:
                source, is_pipe, system = "layer", lp, lsys if lp else None
                if lp and system is None:
                    system = label_sys
            elif h >= 1 and score >= 0.5 and not (prior < 0.45 and dens[i] < 0.1 * ref_dens):
                # (a weak-shape pen - gray, dash-dot, curvy - whose few votes are spread over
                # a huge length is background linework: tile / ceiling grid, casework)
                source, is_pipe, system = "labels", True, label_sys
        if is_pipe and source != "override":
            score = max(score, 0.55)
        verdicts.append(StyleVerdict(key, is_pipe, system, source, round(score, 3), h, votes))

    _attach_stats(verdicts, page, table, tot, nseg, f_ortho, length, text)
    return verdicts


def _frac(num: np.ndarray, den: np.ndarray) -> np.ndarray:
    out = np.zeros_like(num, dtype=float)
    np.divide(num, den, out=out, where=den > 0)
    return out


def _pure_system(votes: Counter, purity: float = 0.8) -> Optional[str]:
    total = sum(votes.values())
    if total <= 0:
        return None
    system, n = votes.most_common(1)[0]
    return system if n / total >= purity else None


def _attach_stats(verdicts: list[StyleVerdict], page: PageData, table: SegmentTable, tot: np.ndarray,
                  nseg: np.ndarray, f_ortho: np.ndarray, length: np.ndarray, text: float) -> None:
    k = len(verdicts)
    # sample bbox: around the longest straight segment of each style
    best = np.full(k, -1, dtype=np.int64)
    if len(table):
        straight_len = np.where(table.curve, 0.0, length)
        order = np.lexsort((straight_len, table.style))
        last = np.r_[np.nonzero(np.diff(table.style[order]))[0], len(order) - 1]
        best[table.style[order][last]] = order[last]
    for i, v in enumerate(verdicts):
        st = page.styles.get(v.key)
        sample: Optional[BBox] = None
        if best[i] >= 0:
            x1, y1, x2, y2 = table.xy[best[i]]
            pad = 2.0 * text
            sample = (round(float(min(x1, x2) - pad), 2), round(float(min(y1, y2) - pad), 2),
                      round(float(max(x1, x2) + pad), 2), round(float(max(y1, y2) + pad), 2))
        v.stat = StyleStat(
            style=v.key,
            width=float(st.width) if st else 0.0,
            color=st.color if st else "none",
            dashes=st.dashes if st else "",
            layer=st.layer if st else "",
            n_segments=int(nseg[i]),
            total_length=round(float(tot[i]), 2),
            ortho_ratio=round(float(f_ortho[i]), 3),
            label_hits=int(v.label_hits),
            classification=(v.system or "UNKNOWN") if v.is_pipe else None,
            score=v.score,
            sample=sample,
        )


def style_stats(verdicts: Sequence[StyleVerdict], text: float) -> list[StyleStat]:
    """StyleStats of the non-trivial styles, pipes first, then by total length."""
    out = []
    for v in verdicts:
        s = v.stat
        if s is None:
            continue
        if s.n_segments < 2 and s.total_length < 3.0 * text and not v.is_pipe:
            continue
        out.append(s)
    out.sort(key=lambda s: (s.classification is None, -s.total_length, s.style))
    return out
