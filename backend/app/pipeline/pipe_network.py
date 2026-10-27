"""Pipe network detection: linework + labels -> pipe runs (system, size) and fittings.

Public API (contract, see docs/ARCHITECTURE.md)::

    detect_pipes(page, labels, views, legend=None, settings=None) -> PipeDetectionResult

How it works
------------
1. **Pens** (:mod:`.pipe_styles`). Every stroke style is classified as pipe / not pipe
   with a default system: estimator overrides, then legend line types, then CAD layer
   names, then label evidence plus shape priors. Each pipe label votes for the pen of
   the stroke it annotates (parallel stroke beside it, stroke broken by it, or the stroke
   its leader arrow points at).
2. **Graph** (:mod:`.pipe_graph`). Pipe strokes inside the drawing views are clustered
   into lines, merged, bridged across dash gaps / inline-label breaks / crossing breaks
   (never across a pipe that a branch ends on), snapped and split at T-junctions into a
   planar graph. Plain X-crossings stay crossings; pens of different system families
   (water, drainage/vent, gas ...) never connect. Open arcs of a pipe pen are filleted
   bends when they join straight pipe on both ends (one elbow, by their total turn);
   other curves of a pipe pen (door swings, symbol arcs) are dropped.
3. **Labels -> pipes.** Each label is attached to the graph edge it annotates (same
   evidence as above, preferring edges whose pen agrees with the label's system). A riser
   note (``4"S UP``, ``2"V VTR``) next to a riser circle labels the pipe of its system
   turning there (none when two circles are equally likely); its own leader, if drawn in a
   piping pen, is not pipe.
4. **Lines.** Edges are chained into *lines*: through every degree-2 node (elbows,
   joints) and straight through tees and crosses - exactly the extent a pipe of one size
   can have on a drawing. Labels split a line where their sizes / systems / new-vs-
   existing differ: at a drawn joint between them if there is one (where the drafter
   ended one polyline and started the next), else at the junction nearest the middle.
   The resulting *runs* are the DetectedPipes.
5. **Unlabeled lines.** System: the pen's default system, else the system of the main
   the line branches off (same pen), else UNKNOWN. Size of an unlabeled branch, in order
   of evidence: (a) a labeled branch of identical shape off the same system (repeated
   fixture branches), (b) the fixture connection schedule (legend) for the fixture tag
   at its dead end, (c) the labeled hot/cold partner connection at the same fixture,
   (d) the typical connection size of the tagged fixture, (e) never bigger than the pipe
   it tees off: the smallest main size of its look-alike branches. Inferred sizes carry
   a note and lower confidence; runs left without size are flagged.
6. **Fittings** at graph nodes per the documented conventions: elbows by deflection
   (90/45/other), riser circle at a run end -> 90 degree elbow, collinear size change ->
   reducer, three arms with a straight pair -> tee (90 degree branch) or wye (45), four ->
   cross; dead ends and crossings get nothing. Isometric riser views are read in 3-D
   (arms along the 30/150/90 degree iso axes are mutually perpendicular).

Never raises: unexpected failures are logged and returned as a warning. Raster pages
return immediately with a warning.
"""
from __future__ import annotations

import logging
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from typing import Optional, Sequence

import numpy as np
import shapely
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from app.systems import SYSTEMS, TAG_TO_FIXTURE, size_label

from .pipe_graph import Gap, PipeGraph, Tolerances, angle_deg, bend_chains, bridge_dash_runs, bridge_gaps, \
    DASH_MAX_EM, build_graph, cluster_lines, dash_curve_links, find_risers, merge_collinear, subgraph
from .pipe_styles import SegmentTable, StyleVerdict, classify_layer, classify_styles, color_lightness, \
    dash_dot_pattern, duct_segments, grid_lines, style_stats
from .types import (
    DetectedFitting,
    DetectedPipe,
    Legend,
    PageData,
    PipeDetectionResult,
    PipeLabel,
    PipelineSettings,
    View,
)

log = logging.getLogger(__name__)

__all__ = ["detect_pipes"]

#: A pen whose system comes from label votes alone names that system with this many votes.
LABEL_PEN_MIN_HITS = 3
ELBOW_TOL_DEG = 12.0  # 90 +/- 12 -> elbow_90, 45 +/- 12 -> elbow_45 (generator / client convention)
STRAIGHT_DEG = 168.0  # arms at least this far apart are a straight-through pair at a tee
COLLINEAR_DEFLECTION_DEG = 6.0  # a degree-2 joint deflecting less than this is straight
PARALLEL_SIN = math.sin(math.radians(12.0))
#: A riser note ('4"S UP', '3"V UP TO ROOF', '2"V VTR') within this many text heights of a
#: riser circle is about the pipe turning vertical there, not the pipe it happens to sit on.
RISER_NOTE_REACH_EM = 6.0
#: Two riser circles whose distances to a note differ by less than this many text heights are
#: equally plausible for it (notes stacked over a pair of stacks).
RISER_NOTE_AMBIGUOUS_EM = 1.0
#: A leader starts at its note: its free end lies within this many text heights of the text box
#: (a line of a stacked note, e.g. the riser tag 'SR-1' above '4"ST UP TO ROOF').
LEADER_START_EM = 2.0
#: A leader tip this many text heights from a line's end lands at the end (see
#: ``_Detector._without_end_leaders``).
END_LEADER_EM = 1.0
TEXT_BOX_ASCENT = 1.075  # span box above the baseline / font size (Helvetica, see pdf_engine)
TEXT_BOX_DESCENT = 0.299
#: Pen status (see ``_Detector._tally_pen_status``): a line weight is read as the existing-work
#: or the new-work pen of a view / sheet once at least this many labels sit on it ...
PEN_STATUS_MIN_LABELS = 3
#: ... and at least this share of them agree ((E) for existing, plain for new).
PEN_STATUS_SHARE = 0.9
#: A stretch of a run drawn in the other status's pen splits the run only when at least this many
#: text heights long (shorter: a symbol scrap or a joint mark).
PEN_SPLIT_MIN_EM = 1.5
EXISTING_PEN, NEW_PEN, MIXED_PEN = 1, -1, 0
#: A screened-gray pen is a leader pen only when arrowed strokes in it start at this many labels.
GRAY_LEADER_MIN_LABELS = 3

#: View titles of electrical drawings (never piping).
_ELECTRICAL_TITLE_RE = re.compile(r"\b(?:ELECTRICAL|ONE[- ]?LINE|SINGLE[- ]?LINE|POWER\s+(?:PLAN|RISER)|LIGHTING|"
                                  r"PANEL\s*SCHEDULES?|PANELBOARD)\b")
#: Words of an electrical one-line diagram / panel schedule: ratings (50A, 225AF, 30 kVA,
#: 65kAIC, 208V, 208Y/120V, 3P, 3PH, #4 AWG) and equipment (panel, breaker, switchboard...).
_ELECTRICAL_TOKEN_RE = re.compile(
    r"^(?:\d+(?:\.\d+)?(?:A|AF|AT|AMPS?|KVA|KW|KAIC|AIC|V|VAC|MCM|KCMIL|AWG)|\d+P|\d+PH|\d+(?:Y)?/\d+V?(?:AC)?|"
    r"#\d+|PANEL|PANELBOARD|PNL|BKR|BREAKER|SWITCHBOARD|SWBD|MDP|XFMR|TRANSFORMER|DISCONNECT|MCB|MLO|GFCI|"
    r"KVA|KAIC|AIC|AWG|KCMIL)$")

# Systems that can physically connect (a branch of one tees into a main of the other).
_FAMILY = {"CW": "water", "HW": "water", "HWR": "water", "NPW": "water", "SAN": "dwv", "VENT": "dwv", "STORM": "dwv",
           "CD": "dwv", "ID": "dwv", "GAS": "gas", "HHW": "hydronic", "CHW": "hydronic", "CNDW": "hydronic",
           "RL": "refrigerant", "STEAM": "steam", "STEAMC": "steam"}

# Typical domestic water connection sizes (in) per fixture, used ONLY for an unlabeled
# branch when neither the drawing nor the fixture schedule gives one (design practice,
# commercial flush valves; at least the IPC Table 604.5 minimums). Flagged on the run.
_TYPICAL_CONNECTION: dict[str, dict[str, float]] = {
    "water_closet": {"CW": 1.0},
    "urinal": {"CW": 0.75},
    "lavatory": {"CW": 0.5, "HW": 0.5},
    "sink": {"CW": 0.5, "HW": 0.5},
    "mop_sink": {"CW": 0.5, "HW": 0.5},
    "drinking_fountain": {"CW": 0.5},
    "shower": {"CW": 0.5, "HW": 0.5},
    "bathtub": {"CW": 0.5, "HW": 0.5},
    "water_heater": {"CW": 0.75, "HW": 0.75},
    "expansion_tank": {"CW": 0.75},
    "hose_bibb": {"CW": 0.75},
    "trap_primer": {"CW": 0.5},
}

# iso axes on screen (y down): model x, y, z of a true 30-degree isometric
_ISO_AXES = np.array([[math.cos(math.radians(30)), -0.5], [-math.cos(math.radians(30)), -0.5], [0.0, -1.0]])


def detect_pipes(
    page: PageData,
    labels: Sequence[PipeLabel],
    views: Sequence[View],
    legend: Optional[Legend] = None,
    settings: Optional[PipelineSettings] = None,
) -> PipeDetectionResult:
    """Detect pipe runs, fittings and per-style statistics on one sheet. Never raises."""
    res = _detect_pipes(page, labels, views, legend, settings)
    # Reference-only views (enlarged-plan areas, repeated plans) explain themselves once.
    notes = []
    for v in views or []:
        ref = getattr(v, "reference", None)
        note = ref.get("note") if isinstance(ref, dict) else None
        if note and note not in notes:
            notes.append(str(note))
    res.warnings = [*notes, *(w for w in res.warnings if w not in notes)]
    return res


def _detect_pipes(page: PageData, labels: Sequence[PipeLabel], views: Sequence[View], legend: Optional[Legend],
                  settings: Optional[PipelineSettings]) -> PipeDetectionResult:
    settings = settings or PipelineSettings()
    if page.is_raster:
        return PipeDetectionResult(warnings=[
            "This is an image-only (scanned) sheet, so pipes can’t be traced automatically. "
            "Calibrate the scale and use the manual pipe and count tools."])
    if not page.segments or not page.has_vector:
        return PipeDetectionResult(warnings=[
            "This sheet has too little drawn linework to trace pipes automatically. "
            "Take it off with the manual tools."])
    try:
        return _Detector(page, list(labels or []), list(views or []), legend, settings).run()
    except Exception:  # pragma: no cover - defensive: a detector bug must not kill the sheet
        log.exception("pipe detection failed on page %s", page.index)
        return PipeDetectionResult(warnings=[
            "Pipes could not be traced automatically on this sheet. Draw them with the manual tools "
            "or re-analyze it from More actions."])


# ============================================================================ data

@dataclass
class _Label:
    idx: int
    lab: PipeLabel
    c: np.ndarray  # centre (2,)
    u: np.ndarray  # reading direction (2,)
    half: float  # half text length along u
    size: float  # font size
    systems: tuple[str, ...]  # candidate systems ((), (CW,), (CW, HW))

    def rect_distance(self, p: np.ndarray) -> float:
        """Distance from point ``p`` to the label's oriented text box."""
        d = p - self.c
        du = abs(d[0] * self.u[0] + d[1] * self.u[1]) - self.half
        dv = abs(-d[0] * self.u[1] + d[1] * self.u[0]) - 0.69 * self.size
        return math.hypot(max(du, 0.0), max(dv, 0.0))


@dataclass
class _Attach:
    label: int  # index into labels
    edge: int
    point: np.ndarray
    system: Optional[str]
    size: Optional[float]
    existing: bool
    how: str  # parallel | leader | near
    note: str = ""  # a review note the label's run carries (an ambiguous or contradicting leader)


@dataclass
class _Line:
    id: int
    edges: list[int]
    nodes: list[int]
    cum: np.ndarray  # arc position of every node
    group: int
    closed: bool
    attach: list[tuple[float, _Attach]] = field(default_factory=list)
    runs: list["_Run"] = field(default_factory=list)

    @property
    def length(self) -> float:
        return float(self.cum[-1]) if len(self.cum) else 0.0


@dataclass
class _Run:
    line: int
    s0: float
    s1: float
    system: Optional[str] = None
    size: Optional[float] = None
    existing: Optional[bool] = None
    label_ids: list[int] = field(default_factory=list)
    sys_src: str = ""  # label | line | style | main | branch | unknown
    size_src: str = ""  # label | line | family | schedule | pair | typical | main | unknown
    notes: list[str] = field(default_factory=list)


# ============================================================================ detector

class _Detector:
    def __init__(self, page: PageData, labels: list[PipeLabel], views: list[View], legend: Optional[Legend],
                 settings: PipelineSettings) -> None:
        self.page = page
        self.labels_in = labels
        self.views = views
        self.legend = legend
        self.settings = settings
        self.warnings: list[str] = []

    # ------------------------------------------------------------------ main
    def run(self) -> PipeDetectionResult:
        self._build_table()
        self._build_labels()
        self.tol = Tolerances.build(self.text_size, self.settings.snap_tol_pt, self.settings.gap_bridge_pt,
                                    self.settings.min_pipe_len_pt)
        self._mark_inside_and_symbols()
        self._skip_electrical_views()
        # HVAC ductwork (out of scope) is never pipe: its strokes are taken out up front.
        self.duct = duct_segments(self.page, self.table, self.tol.text)
        self.table.inside &= ~self.duct
        # Column-grid lines (a grid bubble, a long straight line out of it) are never pipe,
        # and a pipe label beside one never votes for it.
        self.grid = grid_lines(self.page, self.table, self.tol.text)
        self.table.inside &= ~self.grid.rows
        votes = self._vote_labels()
        self.verdicts: list[StyleVerdict] = classify_styles(
            self.page, self.table, votes, self.tol.text, self.legend, self.settings, bool(self.views), self.duct,
            self.grid.rows)
        stats = style_stats(self.verdicts, self.tol.text)
        pipe_style = np.array([v.is_pipe for v in self.verdicts], dtype=bool)
        self.promoted = self._promote_dashed_runs(pipe_style)
        none = self.warnings or [  # (an electrical drawing says so instead)
            "No pipe linework recognized on this sheet. Set the pipe line styles in Line styles, "
            "or draw the pipes by hand."]
        if not pipe_style.any() and not self.promoted.any():
            return PipeDetectionResult(style_stats=stats, warnings=list(none))
        self.graph = self._build_graph(pipe_style)
        if self.graph.n_edges == 0:
            return PipeDetectionResult(style_stats=stats, warnings=list(none))
        t = self.table
        self._deg = self.graph.degree()
        self.risers = find_risers(self.graph, self.page, self.tol, t.xy, t.path)
        self.note_leaders: set[int] = set()  # edges of riser notes' leaders drawn in a piping pen
        attachments = self._associate()
        self._mark_noise(attachments)
        self._trace_lines()
        self._assign(attachments)
        pipes = self._emit_pipes()
        fittings = self._emit_fittings()
        self._final_warnings(pipes, attachments)
        return PipeDetectionResult(pipes=pipes, fittings=fittings, style_stats=stats, warnings=self.warnings)

    # ------------------------------------------------------------------ inputs
    def _build_table(self) -> None:
        page = self.page
        keys: list[str] = []
        key_idx: dict[str, int] = {}
        rows: list[tuple[float, float, float, float]] = []
        st, cv, pth, sid = [], [], [], []
        for s in page.segments:
            key = s.style
            if not key or key.startswith("fill|"):
                continue
            x1, y1, x2, y2 = s.x1, s.y1, s.x2, s.y2
            if not (math.isfinite(x1) and math.isfinite(y1) and math.isfinite(x2) and math.isfinite(y2)):
                continue
            if x1 == x2 and y1 == y2:
                continue
            i = key_idx.get(key)
            if i is None:
                i = key_idx[key] = len(keys)
                keys.append(key)
            rows.append((x1, y1, x2, y2))
            st.append(i)
            cv.append(bool(s.curve))
            pth.append(s.path_id)
            sid.append(s.id)
        n = len(rows)
        self.table = SegmentTable(
            xy=np.asarray(rows, dtype=float).reshape(n, 4),
            style=np.asarray(st, dtype=np.int64),
            curve=np.asarray(cv, dtype=bool),
            path=np.asarray(pth, dtype=np.int64),
            seg_id=np.asarray(sid, dtype=np.int64),
            keys=keys,
            small_closed=np.zeros(n, dtype=bool),
            inside=np.ones(n, dtype=bool),
        )

    def _build_labels(self) -> None:
        texts = {t.id: t for t in self.page.texts}
        out: list[_Label] = []
        sizes: list[float] = []
        for i, lab in enumerate(self.labels_in):
            try:
                x0, y0, x1, y1 = (float(v) for v in lab.bbox)
                if not all(map(math.isfinite, (x0, y0, x1, y1))) or x1 < x0 or y1 < y0:
                    continue
                fs = [texts[t].size for t in lab.text_ids if t in texts and texts[t].size > 0]
                ang = math.radians(float(lab.angle or 0.0))
                u = np.array([math.cos(ang), -math.sin(ang)])
                bw, bh = x1 - x0, y1 - y0
                cs, sn = abs(u[0]), abs(u[1])
                if fs:
                    size = float(np.median(fs))
                else:  # estimate from the box: height across the reading direction
                    size = max(1.0, (bh if cs >= sn else bw) / (TEXT_BOX_ASCENT + TEXT_BOX_DESCENT))
                hgt = (TEXT_BOX_ASCENT + TEXT_BOX_DESCENT) * size
                w = (bw - hgt * sn) / cs if cs >= sn else (bh - hgt * cs) / sn
                half = max(0.5 * w, 0.4 * size)
                systems: tuple[str, ...] = ()
                alt = lab.extra.get("alt_systems") if isinstance(lab.extra, dict) else None
                if alt:
                    systems = tuple(s for s in alt if s in SYSTEMS)
                elif lab.system in SYSTEMS:
                    systems = (lab.system,)
                out.append(_Label(i, lab, np.array([(x0 + x1) / 2, (y0 + y1) / 2]), u, half, size, systems))
                sizes.append(size)
            except (TypeError, ValueError, KeyError, ZeroDivisionError):
                continue
        self.labels = out
        if sizes:
            self.text_size = float(np.median(sizes))
        else:
            ts = [t.size for t in self.page.texts if 2.0 <= t.size <= 30.0]
            self.text_size = float(np.median(ts)) if ts else 7.0
        self.label_kd = cKDTree(np.array([lb.c for lb in out])) if out else None
        self.max_half = max((lb.half for lb in out), default=0.0)

    def _mark_inside_and_symbols(self) -> None:
        t = self.table
        if not len(t):
            return
        mid = (t.xy[:, :2] + t.xy[:, 2:]) / 2.0
        if self.views:
            pad = 1.5 * self.tol.text
            inside = np.zeros(len(t), dtype=bool)
            for v in self.views:
                x0, y0, x1, y1 = v.bbox
                inside |= (mid[:, 0] >= x0 - pad) & (mid[:, 0] <= x1 + pad) & (mid[:, 1] >= y0 - pad) & (
                    mid[:, 1] <= y1 + pad)
            t.inside = inside
        self._drop_legend_samples()
        small = np.zeros(len(self.page.paths) + 1, dtype=bool)
        lim = 4.5 * self.tol.text
        for p in self.page.paths:
            if p.closed and 0 <= p.id < len(small):
                x0, y0, x1, y1 = p.bbox
                if math.hypot(x1 - x0, y1 - y0) < lim:
                    small[p.id] = True
        ok = (t.path >= 0) & (t.path < len(small))
        t.small_closed = np.where(ok, small[np.clip(t.path, 0, len(small) - 1)], False)
        d = t.xy[:, 2:] - t.xy[:, :2]
        self.seg_len = np.hypot(d[:, 0], d[:, 1])
        # per row, the drawn length of its path (a polyline's segments together)
        on_path = t.path >= 0
        self.path_len = np.where(on_path, np.bincount(np.where(on_path, t.path, 0), self.seg_len * on_path)[
            np.where(on_path, t.path, 0)] if len(t) else 0.0, self.seg_len)  # per row
        self.seg_tree = shapely.STRtree(shapely.linestrings(t.xy.reshape(-1, 2, 2)))
        # arrowheads: vertices of tiny closed paths of any pen (CAD arrows are often fill-only)
        segs = self.page.segments
        verts: list[tuple[float, float]] = []
        owner: list[int] = []
        lim_arrow = 1.3 * self.tol.text
        for k, p in enumerate(self.page.paths):
            x0, y0, x1, y1 = p.bbox
            if not p.closed or math.hypot(x1 - x0, y1 - y0) > lim_arrow or len(p.seg_ids) > 8:
                continue
            for i in p.seg_ids:
                if 0 <= i < len(segs):
                    verts.append((segs[i].x1, segs[i].y1))
                    owner.append(k)
        self.arrow_kd = cKDTree(np.array(verts)) if verts else None
        self.arrow_verts = np.array(verts) if verts else np.zeros((0, 2))
        self.arrow_owner = np.array(owner, dtype=np.int64)

    def _skip_electrical_views(self) -> None:
        """A view that carries no pipe label and whose text is an electrical drawing's - an
        electrical title (ONE-LINE, ELECTRICAL, PANEL SCHEDULE ...) with a few ratings, or
        ratings and gear words (50A, 3P, 208Y/120V, PANEL, BREAKER ...) making up much of
        its text - is not traced for piping: its linework is wiring and gear."""
        t = self.table
        if not self.views or not len(t):
            return
        label_c = np.array([lb.c for lb in self.labels]) if self.labels else np.zeros((0, 2))
        mid = (t.xy[:, :2] + t.xy[:, 2:]) / 2.0
        skip = np.zeros(len(t), dtype=bool)
        keep = np.zeros(len(t), dtype=bool)
        for v in self.views:
            x0, y0, x1, y1 = v.bbox
            in_v = (mid[:, 0] >= x0) & (mid[:, 0] <= x1) & (mid[:, 1] >= y0) & (mid[:, 1] <= y1)
            if len(label_c) and np.any((label_c[:, 0] >= x0) & (label_c[:, 0] <= x1) & (label_c[:, 1] >= y0)
                                       & (label_c[:, 1] <= y1)):
                keep |= in_v
                continue
            n_elec = n_words = 0
            for tx in self.page.texts:
                cx, cy = (tx.bbox[0] + tx.bbox[2]) / 2.0, (tx.bbox[1] + tx.bbox[3]) / 2.0
                if x0 <= cx <= x1 and y0 <= cy <= y1:
                    words = (tx.text or "").upper().replace(",", " ").split()
                    n_words += len(words)
                    n_elec += sum(1 for w in words if _ELECTRICAL_TOKEN_RE.match(w))
            title = bool(v.title and _ELECTRICAL_TITLE_RE.search(v.title.upper()))
            # an electrical title and some ratings, or ratings dominating the view's words
            if (title and n_elec >= 3) or (n_elec >= 12 and n_elec >= 0.3 * n_words):
                skip |= in_v
                name = f"“{v.title}”" if v.title else f"view {v.id + 1}"
                self.warnings.append(f"{name} looks like an electrical drawing, so it was not traced for piping.")
            else:
                keep |= in_v
        t.inside &= ~(skip & ~keep)

    def _arrow_point(self, tip: np.ndarray, prev: np.ndarray, h: float) -> np.ndarray:
        """The point of the arrowhead drawn at a leader's ``tip`` (the leader stroke often
        stops at the arrowhead's base, a text height short of the pipe it points at)."""
        if self.arrow_kd is None:
            return tip
        hit = self.arrow_kd.query_ball_point(tip, 0.3 * h)
        if not hit:
            return tip
        paths = set(self.arrow_owner[hit].tolist())
        pts = self.arrow_verts[np.isin(self.arrow_owner, list(paths))]
        u = tip - prev
        n = float(np.hypot(*u))
        if n < 1e-9 or not len(pts):
            return tip
        u = u / n
        along = (pts - tip) @ u
        k = int(np.argmax(along))
        return pts[k].copy() if 0.0 < along[k] <= 1.5 * h else tip

    def _drop_legend_samples(self) -> None:
        """Strokes lying entirely inside a legend line sample on this page are not pipe
        (a plan sheet carrying its own legend). Both ends must be in the sample box, so a
        real pipe passing nearby is kept; LLM-read entries (page None) are ignored."""
        t = self.table
        lg = self.legend
        boxes = [lt.bbox for lt in (lg.line_types if lg else []) if lt.page is not None and lt.page == self.page.index]
        if not boxes:
            return
        pad = max(2.0, 0.5 * self.tol.text)
        a, b = t.xy[:, :2], t.xy[:, 2:]
        drop = np.zeros(len(t), dtype=bool)
        for x0, y0, x1, y1 in boxes:
            ina = (a[:, 0] >= x0 - pad) & (a[:, 0] <= x1 + pad) & (a[:, 1] >= y0 - pad) & (a[:, 1] <= y1 + pad)
            inb = (b[:, 0] >= x0 - pad) & (b[:, 0] <= x1 + pad) & (b[:, 1] >= y0 - pad) & (b[:, 1] <= y1 + pad)
            drop |= ina & inb
        t.inside &= ~drop

    # ------------------------------------------------------------------ label evidence
    def _parallel_best(self, lb: _Label, a: np.ndarray, b: np.ndarray, cand: np.ndarray,
                       penalty: Optional[np.ndarray] = None, max_perp: float = 2.0) -> list[tuple[float, int, float]]:
        """Candidates parallel to the label, beside it or ending at its gap, sorted by score.

        Returns [(score, index, perp)] with score = perp + 0.6 * axial gap (+ penalty)."""
        if len(cand) == 0:
            return []
        pa, pb = a[cand], b[cand]
        d = pb - pa
        L = np.hypot(d[:, 0], d[:, 1])
        ok = L > 1e-9
        u = np.zeros_like(d)
        u[ok] = d[ok] / L[ok, None]
        cross = np.abs(u[:, 0] * lb.u[1] - u[:, 1] * lb.u[0])
        rel = lb.c - pa
        t = rel[:, 0] * u[:, 0] + rel[:, 1] * u[:, 1]
        perp = np.abs(rel[:, 0] * u[:, 1] - rel[:, 1] * u[:, 0])
        axial_gap = np.maximum(0.0, np.maximum((t - lb.half) - L, -(t + lb.half)))
        h = lb.size
        # beside the pipe: must overlap it; on its centre line (inline break): may sit in a gap
        axial_lim = np.where(perp <= 0.5 * h, 2.0 * h, 0.8 * h)
        good = ok & (cross <= PARALLEL_SIN) & (perp <= max_perp * h) & (axial_gap <= axial_lim)
        score = perp + 0.6 * axial_gap
        if penalty is not None:
            score = score + penalty
        idx = np.nonzero(good)[0]
        out = sorted(((float(score[i]), int(cand[i]), float(perp[i])) for i in idx), key=lambda x: (x[0], x[1]))
        return out

    def _leader_tips(self, lb: _Label, exclude_style: Optional[np.ndarray] = None, gray_probe: bool = False
                     ) -> list[tuple[np.ndarray, int, bool]]:
        """Far ends of leader lines starting at the label: [(tip, segment index, has arrowhead)].

        A leader is not drawn in a screened gray (the background pen of walls and fixtures;
        a light *coloured* pen can be a leader pen) unless that gray is the sheet's leader pen
        (:meth:`_gray_leader_pens`), and it starts at its own note: its near end is closer to
        this label than to any other text. ``gray_probe``: only the screened-gray candidates."""
        t = self.table
        gray_ok = set() if gray_probe else self._gray_leader_pens()
        h = lb.size
        x0, y0, x1, y1 = lb.lab.bbox
        box = shapely.box(x0 - 1.2 * h, y0 - 1.2 * h, x1 + 1.2 * h, y1 + 1.2 * h)
        out = []
        for s in self.seg_tree.query(box):
            if t.curve[s] or t.small_closed[s]:
                continue
            if exclude_style is not None and exclude_style[t.style[s]]:
                continue
            L = self.seg_len[s]
            if not (0.8 * h <= L <= 10.0 * h):
                continue
            gray = self._screened_gray(int(t.style[s]))
            if (gray_probe and not gray) or (gray and not gray_probe and int(t.style[s]) not in gray_ok):
                continue
            p1, p2 = t.xy[s, :2], t.xy[s, 2:]
            d1, d2 = lb.rect_distance(p1), lb.rect_distance(p2)
            near, far, dn, df = (p1, p2, d1, d2) if d1 <= d2 else (p2, p1, d2, d1)
            if dn <= 0.8 * h and df >= 1.0 * h and not self._nearer_other_text(lb, near, dn):
                arrow = self.arrow_kd is not None and bool(self.arrow_kd.query_ball_point(far, 0.3 * h))
                out.append((far.copy(), int(s), arrow))
        return out

    def _gray_leader_pens(self) -> set[int]:
        """Screened-gray pens that are this sheet's leader pen: an arrowed stroke in that pen
        starts at ``GRAY_LEADER_MIN_LABELS`` or more labels (a convention, not a background
        stroke that happens to start beside one note)."""
        if getattr(self, "_gray_leaders", None) is None:
            per: dict[int, set[int]] = defaultdict(set)
            for lb in self.labels:
                for _tip, s, arrow in self._leader_tips(lb, gray_probe=True):
                    if arrow:
                        per[int(self.table.style[s])].add(lb.idx)
            self._gray_leaders = {st for st, labs in per.items() if len(labs) >= GRAY_LEADER_MIN_LABELS}
        return self._gray_leaders

    def _screened_gray(self, style: int) -> bool:
        """An achromatic pen lighter than dark gray (lightness > 0.35): screened background."""
        st = self.page.styles.get(self.table.keys[style])
        c = (st.color or "") if st is not None else ""
        if len(c) != 7 or not c.startswith("#"):
            return False
        try:
            r, g, b = (int(c[i:i + 2], 16) for i in (1, 3, 5))
        except ValueError:
            return False
        return max(r, g, b) - min(r, g, b) < 24 and color_lightness(c) > 0.35

    def _nearer_other_text(self, lb: _Label, p: np.ndarray, d: float) -> bool:
        """Is some other text on the page (another label, a tag, a bubble's number) closer to
        ``p`` than ``d``, this label's distance? Then a stroke ending at ``p`` starts there."""
        if not hasattr(self, "_text_tree"):
            texts = [tx for tx in self.page.texts if tx.text and tx.text.strip()]
            self._text_ids = np.array([tx.id for tx in texts], dtype=np.int64)
            self._text_tree = shapely.STRtree([shapely.box(*tx.bbox) for tx in texts]) if texts else None
        if self._text_tree is None or d <= 0.0:
            return False
        own = set(lb.lab.text_ids)
        mine = shapely.box(*lb.lab.bbox)
        for k in self._text_tree.query(shapely.Point(*p), predicate="dwithin", distance=d):
            if int(self._text_ids[k]) in own:
                continue
            geom = self._text_tree.geometries[k]
            if geom.distance(mine) <= 0.7 * lb.size:
                continue  # another line of the same note ('(50 TON)' under '1 1/4"CD')
            if geom.distance(shapely.Point(*p)) < d - 1e-6:
                return True
        return False

    def _landing_leader(self, lb: _Label, usable: np.ndarray
                        ) -> Optional[tuple[np.ndarray, int, bool, list[int]]]:
        """Multileader with a landing (AutoCAD default; Revit shoulder): a short solid stroke
        collinear with the text's middle line, ending just off the text box, joined at one
        vertex to a leg (one or two strokes of the same pen) whose free end has an arrowhead /
        dot or lies on another stroke at least as heavy. Returns (tip, target segment,
        has terminator, leader rows) or None."""
        t = self.table
        h = lb.size
        n = np.array([-lb.u[1], lb.u[0]])
        x0, y0, x1, y1 = lb.lab.bbox
        tol = max(0.05 * h, 0.15)
        found = None
        for s in self.seg_tree.query(shapely.box(x0 - 1.5 * h, y0 - 1.5 * h, x1 + 1.5 * h, y1 + 1.5 * h)):
            s = int(s)
            if t.curve[s] or t.small_closed[s]:
                continue
            st = self.page.styles.get(t.keys[t.style[s]])
            if st is None or st.dashes:
                continue  # leaders are solid
            L = float(self.seg_len[s])
            if not (0.5 * h <= L <= 5.0 * h):
                continue
            p1, p2 = t.xy[s, :2], t.xy[s, 2:]
            if abs((p2[0] - p1[0]) * lb.u[1] - (p2[1] - p1[1]) * lb.u[0]) > PARALLEL_SIN * L:
                continue  # a landing runs along the text
            a1, a2 = float((p1 - lb.c) @ lb.u), float((p2 - lb.c) @ lb.u)
            if a1 * a2 <= 0 or abs(float((0.5 * (p1 + p2) - lb.c) @ n)) > 0.6 * h:
                continue  # beside / through the text, or not on its middle line
            near, far, an = (p1, p2, a1) if abs(a1) < abs(a2) else (p2, p1, a2)
            if not (lb.half - 0.8 * h <= abs(an) <= lb.half + 1.3 * h):
                continue
            side = 1.0 if an > 0 else -1.0
            opp = lb.c - side * (lb.half + 0.8 * h) * lb.u
            if any(int(c) != s and t.style[c] == t.style[s] and not t.small_closed[c] and not t.curve[c]
                   and self._along_middle(lb, int(c), float((0.5 * (p1 + p2) - lb.c) @ n))
                   for c in self.seg_tree.query(shapely.Point(*opp), predicate="dwithin", distance=0.8 * h)):
                continue  # same pen on both sides of the text: an inline (broken) label
            rows, verts = [s], [near, far]
            for _ in range(2):
                nxt = []
                for c in self.seg_tree.query(shapely.Point(*verts[-1]), predicate="dwithin", distance=tol):
                    c = int(c)
                    if c in rows or t.curve[c] or t.small_closed[c] or t.style[c] != t.style[s]:
                        continue
                    q1, q2 = t.xy[c, :2], t.xy[c, 2:]
                    other = q2 if np.hypot(*(q1 - verts[-1])) <= tol else q1 if np.hypot(*(q2 - verts[-1])) <= tol else None
                    if other is None:
                        nxt = None  # the pen passes through the vertex: not a leader end
                        break
                    if any(np.hypot(*(other - v)) <= tol for v in verts):
                        continue  # duplicate (forward + reversed) path item
                    nxt.append((c, other))
                if nxt is None or len(nxt) > 1:
                    rows = []
                    break
                if not nxt:
                    break
                rows.append(nxt[0][0])
                verts.append(nxt[0][1])
            if len(rows) < 2:
                continue
            d0, d1 = verts[1] - verts[0], verts[2] - verts[1]
            turn = abs(math.degrees(math.atan2(d0[0] * d1[1] - d0[1] * d1[0], float(d0 @ d1))))
            tip = verts[-1]
            arrow = self.arrow_kd is not None and bool(self.arrow_kd.query_ball_point(tip, 0.3 * h))
            # a straight landing (no turn) is a leader only when it ends in an arrowhead
            if (turn < 5.0 and not arrow) or sum(float(self.seg_len[r]) for r in rows) > 30.0 * h:
                continue
            if any(int(c) not in rows and t.style[c] == t.style[s] and not t.small_closed[c]
                   for c in self.seg_tree.query(shapely.Point(*tip), predicate="dwithin", distance=0.3 * h)):
                continue  # the pen goes on: a polyline, not a leader
            if arrow:
                tip = self._arrow_point(tip, verts[-2], h)
            leg = tip - verts[-2]
            leg = leg / max(float(np.hypot(*leg)), 1e-9)
            w = st.width
            best = None
            # an arrow on a terminal symbol (a trap's or a fixture connection's circle at the end of
            # a pipe) reaches across it to the pipe ending there
            reach = 0.5 * h + (self._small_shape_size(tip, h) if arrow else 0.0)
            for c in self.seg_tree.query(shapely.Point(*tip), predicate="dwithin", distance=reach):
                c = int(c)
                if c in rows or not usable[c] or t.style[c] == t.style[s]:
                    continue
                cst = self.page.styles.get(t.keys[t.style[c]])
                d = _point_seg_dist(tip, t.xy[c, :2], t.xy[c, 2:])
                if not arrow and (d > 0.3 * h or cst is None or cst.width + 0.01 < w):
                    continue
                d += self._target_penalty(c, leg, h)
                if best is None or d < best[0]:
                    best = (d, c)
            if best is not None and (found is None or best[0] < found[0]):
                found = (best[0], tip.copy(), best[1], arrow, rows)
        return None if found is None else found[1:]

    def _along_middle(self, lb: _Label, c: int, offset: float) -> bool:
        """Stroke ``c`` continues, on the far side of the text, the line at ``offset`` across the
        text's middle (an inline label's broken pipe): parallel to the text and on that same
        line, not another note's slanted leader or a stroke beside it passing by."""
        t = self.table
        p1, p2 = t.xy[c, :2], t.xy[c, 2:]
        L = max(float(self.seg_len[c]), 1e-9)
        if abs((p2[0] - p1[0]) * lb.u[1] - (p2[1] - p1[1]) * lb.u[0]) > PARALLEL_SIN * L:
            return False
        n = np.array([-lb.u[1], lb.u[0]])
        return abs(float((0.5 * (p1 + p2) - lb.c) @ n) - offset) <= max(0.1 * lb.size, 0.3)

    def _leg_direction(self, rows: Sequence[int], tip: np.ndarray) -> Optional[np.ndarray]:
        """Unit direction of a leader's last leg (its last stroke, towards the tip)."""
        if not len(rows):
            return None
        t = self.table
        q1, q2 = t.xy[rows[-1], :2], t.xy[rows[-1], 2:]
        far = q1 if np.hypot(*(q1 - tip)) >= np.hypot(*(q2 - tip)) else q2
        d = np.asarray(tip, dtype=float) - far
        n = float(np.hypot(*d))
        return d / n if n > 1e-9 else None

    def _promote_dashed_runs(self, pipe_style: np.ndarray) -> np.ndarray:
        """Per table row: a stroke of a pen that is *not* pipe but that a pipe label sits
        right beside, as part of a dashed run of that pen (four or more collinear pieces with
        dash gaps). Real sets draw existing piping with the background pen (light gray, the
        same pen as the walls) in a dashed linetype; walls are solid, so only the labeled
        dashed run itself becomes pipe."""
        t = self.table
        out = np.zeros(len(t), dtype=bool)
        if not self.labels or not len(t):
            return out
        a, b = t.xy[:, :2], t.xy[:, 2:]
        usable = ~t.curve & ~t.small_closed & ~self.duct & t.inside & (self.seg_len >= 0.3 * self.tol.text)
        d = b - a
        L = np.maximum(self.seg_len, 1e-9)
        u = d / L[:, None]
        for lb in self.labels:
            if lb.idx in self.landing_tips:
                continue  # the label has a leader: it annotates what the leader points at
            h = lb.size
            x0, y0, x1, y1 = lb.lab.bbox
            cand = self.seg_tree.query(shapely.box(x0 - 2.2 * h, y0 - 2.2 * h, x1 + 2.2 * h, y1 + 2.2 * h))
            cand = cand[usable[cand]]
            best = self._parallel_best(lb, a, b, cand, max_perp=1.5)
            if not best or pipe_style[t.style[best[0][1]]]:
                continue  # nothing beside it, or it sits on pipe already
            s0 = best[0][1]
            if self.seg_len[s0] > 12.0 * h:
                continue  # a long solid stroke beside the label: a wall, not a dashed pipe
            # collinear pieces of the same pen, dash gaps apart, in both directions
            pen0, u0 = t.style[s0], u[s0]
            n0 = np.array([-u0[1], u0[0]])
            rho0 = float(a[s0] @ n0)
            same = np.flatnonzero((t.style == pen0) & usable & (np.abs(u[:, 0] * u0[1] - u[:, 1] * u0[0]) <= 0.02)
                                  & (np.abs(a @ n0 - rho0) <= 0.35) & (np.abs(b @ n0 - rho0) <= 0.35))
            if len(same) < 4:
                continue
            ta, tb = a[same] @ u0, b[same] @ u0
            lo, hi = np.minimum(ta, tb), np.maximum(ta, tb)
            order = np.argsort(lo)
            lo, hi, same = lo[order], hi[order], same[order]
            k0 = int(np.flatnonzero(same == s0)[0])
            gap_max = max(3.0, 1.2 * h)
            i0 = k0
            while i0 > 0 and lo[i0] - hi[i0 - 1] <= gap_max:
                i0 -= 1
            i1, reach = k0, hi[k0]
            while i1 + 1 < len(same) and lo[i1 + 1] - reach <= gap_max:
                i1 += 1
                reach = max(reach, hi[i1])
            run = same[i0:i1 + 1]
            gaps = lo[i0 + 1:i1 + 1] - np.maximum.accumulate(hi[i0:i1])
            dashed = len(gaps) and float(np.mean((gaps > 0.4) & (gaps <= gap_max))) >= 0.75
            if (len(run) >= 4 and dashed and reach - lo[i0] >= 8.0 * h
                    and float(self.seg_len[run].max()) <= 12.0 * h and not self._grid_pattern(int(pen0), run)):
                out[run] = True  # (a grid line cut at every crossing has no gaps: not a dashed run)
        return out

    def _grid_pattern(self, pen: int, run: np.ndarray) -> bool:
        """Is this broken run drawn like the page's column-grid lines: the grid pen with the
        grid's dash-dot pattern (a grid line whose bubble lies outside the views)?"""
        pat = self.grid.pens.get(pen)
        if pat is None or pat[1] <= 0.0:
            return False
        dash, dot = dash_dot_pattern(self.seg_len[run])
        return dot > 0.0 and abs(dash - pat[0]) <= 0.2 * pat[0] and abs(dot - pat[1]) <= 0.3 * pat[1] + 0.2

    def _small_shape_size(self, p: np.ndarray, h: float) -> float:
        """Diagonal of the tiny closed shape (connection circle, dot) touching ``p``, else 0."""
        if self.arrow_kd is None:
            return 0.0
        hit = self.arrow_kd.query_ball_point(p, 0.3 * h)
        if not hit:
            return 0.0
        pts = self.arrow_verts[np.isin(self.arrow_owner, list(set(self.arrow_owner[hit].tolist())))]
        span = pts.max(axis=0) - pts.min(axis=0)
        return float(min(np.hypot(*span), 1.5 * h))

    def _target_penalty(self, c: int, leg: np.ndarray, h: float) -> float:
        """A leader points *across* the pipe it labels: a stroke running along the leader's
        last leg (a wall the arrow happens to touch) or a light-gray background stroke is a
        worse target than a dark stroke the leader meets at an angle."""
        t = self.table
        d = t.xy[c, 2:] - t.xy[c, :2]
        n = float(np.hypot(*d))
        pen = 0.0
        if n > 1e-9 and abs(float(d[0] * leg[1] - d[1] * leg[0])) / n < 0.35:
            pen += 0.6 * h
        st = self.page.styles.get(t.keys[t.style[c]])
        if st is not None and color_lightness(st.color) > 0.35:
            pen += 0.4 * h
        return pen

    def _vote_labels(self) -> list[tuple[int, Optional[str], Sequence[str]]]:
        """For every label, the style of the stroke it annotates."""
        t = self.table
        self.leader_rows = np.zeros(len(t), dtype=bool)
        self.landing_tips: dict[int, tuple[np.ndarray, bool]] = {}
        self.landing_legs: dict[int, np.ndarray] = {}  # label idx -> direction of its leader's last leg
        self.label_pen: dict[int, int] = {}  # label idx -> style index it voted for
        self.label_row: dict[int, int] = {}  # label idx -> table row it named
        if not self.labels or not len(t):
            return []
        a, b = t.xy[:, :2], t.xy[:, 2:]
        usable = ~t.curve & ~t.small_closed & (self.seg_len >= 0.3 * self.tol.text) & ~self.duct & ~self.grid.rows
        # a stroke whose layer says it is not pipe (a wall, a leader, a note) is never what a
        # pipe label names: the label names the pipe beside it or where its leader points
        layer_off = np.array([classify_layer(getattr(self.page.styles.get(k), "layer", "") or "")[0] is False
                              for k in t.keys], dtype=bool)
        usable &= ~layer_off[t.style]
        votes = []
        for lb in self.labels:
            h = lb.size
            x0, y0, x1, y1 = lb.lab.bbox
            cand = self.seg_tree.query(shapely.box(x0 - 2.2 * h, y0 - 2.2 * h, x1 + 2.2 * h, y1 + 2.2 * h))
            cand = cand[usable[cand]]
            ml = self._landing_leader(lb, usable)
            if ml is not None:  # the leader's own strokes never vote and are never pipe
                self.leader_rows[ml[3]] = True
                self.landing_tips[lb.idx] = (ml[0], ml[2])
                self.landing_legs[lb.idx] = self._leg_direction(ml[3], ml[0])
                votes.append((int(t.style[ml[1]]), lb.lab.system, lb.systems))
                self.label_pen[lb.idx] = int(t.style[ml[1]])
                self.label_row[lb.idx] = int(ml[1])
                continue
            best = self._parallel_best(lb, a, b, cand)
            leader = self._tip_target_raw(lb, usable)
            chosen: Optional[int] = None
            if leader is not None and leader[1]:
                chosen = leader[0]
            elif best and best[0][2] <= 1.1 * h:
                chosen = best[0][1]
            elif leader is not None:
                chosen = leader[0]
            elif best:
                chosen = best[0][1]
            if chosen is not None:
                votes.append((int(t.style[chosen]), lb.lab.system, lb.systems))
                self.label_pen[lb.idx] = int(t.style[chosen])
                self.label_row[lb.idx] = int(chosen)
        return votes

    def _tip_target_raw(self, lb: _Label, usable: np.ndarray) -> Optional[tuple[int, bool]]:
        """(segment the label's leader points at, leader has an arrowhead)."""
        t = self.table
        best: Optional[tuple[float, int, bool]] = None
        for tip, s, arrow in self._leader_tips(lb):
            for c in self.seg_tree.query(shapely.Point(*tip), predicate="dwithin", distance=0.5 * lb.size):
                if c == s or not usable[c] or t.path[c] == t.path[s] or t.style[c] == t.style[s]:
                    continue
                if self.path_len[c] < lb.size:
                    continue  # a scrap shorter than the text (an arrowhead, a bent leader's leg)
                d = _point_seg_dist(tip, t.xy[c, :2], t.xy[c, 2:]) - (0.2 * lb.size if arrow else 0.0)
                if best is None or d < best[0]:
                    best = (d, int(c), arrow)
        return None if best is None else (best[1], best[2])

    # ------------------------------------------------------------------ graph
    def _build_graph(self, pipe_style: np.ndarray) -> PipeGraph:
        t = self.table
        tol = self.tol
        # straight pipe strokes, plus open arcs of a pipe pen (filleted bends) as one chord
        # per arc; closed curves are riser circles / symbols and never pipe
        straight = ((pipe_style[t.style] | self.promoted) & t.inside & ~t.small_closed & ~t.curve
                    & ~self.leader_rows)
        chords, chord_style, used_rows = self._arc_chords(pipe_style)
        self._flat_arcs(straight)
        self.tick_rows = self._joint_ticks(straight)
        self.tick_rows |= self._flag_marks(straight & ~self.tick_rows)
        straight &= ~self.tick_rows
        self.pipe_seg = straight.copy()
        self.pipe_seg[used_rows] = True
        # the dashes of a dashed line drawn along a curve (flexible tubing), joined gap by gap
        links, link_style, dash_rows = dash_curve_links(t.xy[straight], t.style[straight], t.path[straight], tol)
        self.dash_links = links
        xy = np.vstack([t.xy[straight], chords.reshape(-1, 4), links])
        group = np.r_[t.style[straight], chord_style, link_style].astype(np.int64)
        is_curve = np.r_[np.zeros(int(straight.sum()), bool), np.ones(len(chords), bool), np.zeros(len(links), bool)]
        lines = cluster_lines(xy, group, tol)
        k = len(lines)
        seg_w = np.hypot(*(xy[:, 2:] - xy[:, :2]).T) if len(xy) else np.zeros(0)
        curve_len = np.bincount(lines.seg_line, seg_w * is_curve, k) if k else np.zeros(0)
        line_curve = curve_len > 0.5 * np.bincount(lines.seg_line, seg_w, k) if k else np.zeros(0, bool)
        n_straight = int(straight.sum())
        per_line = np.bincount(lines.seg_line, minlength=k) if k else np.zeros(0, np.int64)
        self.arc_of_line = {int(lines.seg_line[n_straight + j]): arc for j, arc in enumerate(self.chord_arcs)
                            if per_line[lines.seg_line[n_straight + j]] == 1}
        # PDF path / segment id per clustered segment
        n_extra = len(chords) + len(links)  # arc chords and dash links: unique, never "same path"
        seg_path = np.r_[t.path[straight], -1 - np.arange(n_extra)].astype(np.int64)
        seg_id = np.r_[t.seg_id[straight], -1 - np.arange(n_extra)].astype(np.int64)
        pieces0 = bridge_dash_runs(lines, merge_collinear(lines, tol, seg_path, seg_id), tol)
        judge = _GapJudge(self, lines, pieces0)
        max_gap = max(tol.bridge, 2.0 * self.max_half + 4.5 * tol.text)
        pieces = bridge_gaps(lines, pieces0, tol, judge, max_gap)
        self.pieces_geom = pieces
        rank = np.array([-(v.label_hits + (100 if v.source in ("override", "legend", "layer") else 0))
                         for v in self.verdicts], dtype=float)
        # pens of different system families (water / drainage+vent / gas ...) never connect
        fam_names = sorted(set(_FAMILY.values()))
        fam = np.array([fam_names.index(_FAMILY[v.system]) + 1 if v.system in _FAMILY else 0
                        for v in self.verdicts], dtype=np.int64)
        compat = (fam[:, None] == fam[None, :]) | (fam[:, None] == 0) | (fam[None, :] == 0)
        self.lines_geom = lines
        # inline devices (valves, backflow preventers ...) bridged in a pipe: run-boundary candidates
        self.device_pts = [(lines.points(np.array([pieces.line[p]]), np.array([0.5 * (t0 + t1)]))[0], 0.5 * (t1 - t0))
                           for p in range(len(pieces)) for t0, t1, why in pieces.bridged[p] if why == "symbol"]
        tubing_segs = np.r_[dash_rows, np.zeros(len(chords), bool), np.ones(len(links), bool)]
        fixed = np.zeros(len(pieces), dtype=bool)
        fixed[pieces.seg_piece[tubing_segs]] = True
        graph = build_graph(lines, pieces, tol, rank, compat, fixed)
        if graph.n_edges == 0:
            self.bends: list[list[int]] = []
            self.tubing_edge = np.zeros(0, bool)
            return graph
        keep, _b = bend_chains(graph, line_curve[graph.edge_line])
        try:
            with np.errstate(invalid="ignore", divide="ignore"):  # degenerate faces in shapely's envelope
                keep &= ~self._equipment_loops(graph)
        except shapely.errors.GEOSException:  # pragma: no cover - invalid linework never kills the sheet
            log.warning("equipment outline search failed on page %s", self.page.index, exc_info=True)
        if not keep.all():
            graph = subgraph(graph, keep)
        _k, self.bends = bend_chains(graph, line_curve[graph.edge_line])
        # edges of curved dashed tubing (lines carrying a dash link)
        self.tubing_edge = self._edges_along(graph, xy[tubing_segs])
        return graph

    def _edges_along(self, graph: PipeGraph, segs: np.ndarray) -> np.ndarray:
        """Per graph edge: does it lie along one of ``segs`` (n, 4) (its middle on the
        segment, parallel to it)?"""
        out = np.zeros(graph.n_edges, dtype=bool)
        if not len(segs) or not graph.n_edges:
            return out
        a, b = graph.nodes[graph.edges[:, 0]], graph.nodes[graph.edges[:, 1]]
        mid = 0.5 * (a + b)
        tree = shapely.STRtree(shapely.linestrings(segs.reshape(-1, 2, 2)))
        qi, qj = tree.query(shapely.points(mid), predicate="dwithin", distance=0.1 * self.tol.text)
        d = b - a
        L = np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-9)
        s = segs[:, 2:] - segs[:, :2]
        Ls = np.maximum(np.hypot(s[:, 0], s[:, 1]), 1e-9)
        sin = np.abs(d[qi, 0] * s[qj, 1] - d[qi, 1] * s[qj, 0]) / (L[qi] * Ls[qj])
        out[qi[sin <= math.sin(math.radians(10.0))]] = True
        return out

    def _joint_ticks(self, straight: np.ndarray) -> np.ndarray:
        """Joint marks: a short stroke (under ``TICK_MAX_EM`` text heights) of a piping pen
        drawn across a longer pipe stroke at ``TICK_MIN_ANGLE_DEG`` or more, the pipe passing
        through its middle part. Many offices tick each fitting's legs this way; a tick is
        evidence of a joint, never pipe (bridged ticks of neighbouring fittings made phantom
        pipes, split real ones and doubled fittings). A short real pipe (an arrester stub, a
        riser offset) ends at the pipe it joins instead of crossing it."""
        t = self.table
        h = self.tol.text
        out = np.zeros(len(t), dtype=bool)
        L = t.length
        cand = np.nonzero(straight & (L < TICK_MAX_EM * h) & (L > 1e-6))[0]
        long_rows = np.nonzero(straight & (L > 1e-6))[0]
        if len(cand) == 0 or len(long_rows) == 0:
            return out
        tree = shapely.STRtree(shapely.linestrings(t.xy[long_rows].reshape(-1, 2, 2)))
        qi, qj = tree.query(shapely.linestrings(t.xy[cand].reshape(-1, 2, 2)), predicate="intersects")
        sin_min = math.sin(math.radians(TICK_MIN_ANGLE_DEG))
        for i, j in zip(qi.tolist(), qj.tolist()):
            r, p = int(cand[i]), int(long_rows[j])
            if t.style[r] != t.style[p] or out[r] or L[p] < TICK_PIPE_MIN_EM * L[r]:
                continue
            a, b = t.xy[r, :2], t.xy[r, 2:]
            u = (b - a) / L[r]
            v = (t.xy[p, 2:] - t.xy[p, :2]) / L[p]
            cross = u[0] * v[1] - u[1] * v[0]
            if abs(cross) < sin_min:
                continue
            # where along the tick the pipe passes: both parts must be real (it crosses)
            w = t.xy[p, :2] - a
            s_ = (w[0] * v[1] - w[1] * v[0]) / cross
            if TICK_MIN_SIDE * L[r] <= s_ <= (1.0 - TICK_MIN_SIDE) * L[r]:
                out[r] = True
        return out

    def _flag_marks(self, straight: np.ndarray) -> np.ndarray:
        """Small marks drawn beside a pipe: an open path of a piping pen of two or more
        strokes turning at least 45 degrees (a flag, an L), under ``TICK_MAX_EM`` text heights across, lying within that distance of a
        longer pipe stroke without touching any (no end within ``MARK_TOUCH_EM``). A valve's
        handle flag is drawn so; traced as pipe it hid the valve and made tees and elbows.
        A real pipe, however short, ends on the pipe it joins."""
        t = self.table
        h = self.tol.text
        out = np.zeros(len(t), dtype=bool)
        L = t.length
        rows = np.nonzero(straight & (L > 1e-6))[0]
        if len(rows) == 0:
            return out
        by_path: dict[int, list[int]] = defaultdict(list)
        for r in rows.tolist():
            by_path[int(t.path[r])].append(r)
        small = {pid: rs for pid, rs in by_path.items() if len(rs) >= 2
                 and max(float(np.ptp(t.xy[rs][:, [0, 2]])), float(np.ptp(t.xy[rs][:, [1, 3]]))) < TICK_MAX_EM * h}
        if not small:
            return out
        long_rows = rows[L[rows] >= TICK_PIPE_MIN_EM * TICK_MAX_EM * h]
        if len(long_rows) == 0:
            return out
        tree = shapely.STRtree(shapely.linestrings(t.xy[long_rows].reshape(-1, 2, 2)))
        for pid, rs in small.items():
            d = t.xy[rs, 2:] - t.xy[rs, :2]
            ang = np.degrees(np.arctan2(d[:, 1], d[:, 0])) % 180.0
            diff = np.abs(ang[:, None] - ang[None, :])
            if float(np.minimum(diff, 180.0 - diff).max()) < 45.0:
                continue  # one straight stroke drawn in pieces: not a flag
            pts = np.vstack([t.xy[rs, :2], t.xy[rs, 2:]])
            geom = shapely.multipoints(pts)
            near = [int(long_rows[j]) for j in tree.query(geom, predicate="dwithin", distance=TICK_MAX_EM * h)
                    if t.style[long_rows[j]] == t.style[rs[0]] and int(t.path[long_rows[j]]) != pid]
            if not near:
                continue
            lines = shapely.linestrings(t.xy[near].reshape(-1, 2, 2))
            d = shapely.distance(shapely.points(pts)[:, None], lines[None, :])
            if float(d.min()) >= MARK_TOUCH_EM * h:
                out[rs] = True
        return out

    def _flat_arcs(self, straight: np.ndarray) -> None:
        """Small curves a driver flattened into straight pieces: an open path of a piping pen
        of at least four strokes, each under ``FLAT_ARC_SEG_EM`` text heights, the whole
        under ``SYMBOL_ARC_EM`` across (a turn symbol drawn as two brackets, a pipe-break
        hook, a fan's blades). They join ``self.symbol_arcs`` for the turn-symbol rules but
        stay in the linework, where the closed-figure rules expect them."""
        t = self.table
        h = self.tol.text
        rows = np.nonzero(straight & (t.length < FLAT_ARC_SEG_EM * h))[0]
        if len(rows) == 0:
            return
        by_path: dict[int, list[int]] = defaultdict(list)
        for r in rows.tolist():
            by_path[int(t.path[r])].append(r)
        n_in_path: Counter = Counter(int(p) for p in t.path[straight])
        found: list[tuple[list[int], np.ndarray]] = []
        for pid, rs in by_path.items():
            if len(rs) < 4 or n_in_path[pid] != len(rs):
                continue
            if 0 <= pid < len(self.page.paths) and self.page.paths[pid].closed:
                continue
            rs.sort(key=lambda r: int(t.seg_id[r]))
            pts = np.vstack([t.xy[rs[0], :2], t.xy[rs, 2:]])
            if max(float(np.ptp(pts[:, 0])), float(np.ptp(pts[:, 1]))) >= SYMBOL_ARC_EM * h:
                continue
            if np.any(np.hypot(*(t.xy[rs[1:], :2] - t.xy[rs[:-1], 2:]).T) > 0.05 * h):
                continue  # not one chained stroke
            found.append((rs, pts))
        ring = _ring_parts([pts for _rs, pts in found], h)
        for (_rs, pts), closed_ring in zip(found, ring):
            if not closed_ring:
                self.symbol_arcs.append(pts)

    def _arc_chords(self, pipe_style: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """One chord per run of chained curve segments of an open pipe-pen path.

        Returns (chords (n, 4), style index per chord, table rows consumed); the arcs'
        own points are kept in ``self.chord_arcs`` for the output polylines."""
        t = self.table
        self.chord_arcs: list[np.ndarray] = []
        self.symbol_arcs: list[np.ndarray] = []  # small open arcs of a pipe pen: symbols, never pipe
        cand = np.nonzero(t.curve & pipe_style[t.style] & t.inside & ~t.small_closed)[0]
        if len(cand) == 0:
            return np.zeros((0, 4)), np.zeros(0, np.int64), np.zeros(0, np.int64)
        row_of = {int(t.seg_id[r]): int(r) for r in cand}
        closed = {p.id for p in self.page.paths if p.closed}
        chords: list[tuple[float, float, float, float]] = []
        styles: list[int] = []
        used: list[int] = []
        h = self.tol.text
        straight = np.nonzero(pipe_style[t.style] & t.inside & ~t.curve & ~t.small_closed)[0]
        end_kd = cKDTree(np.vstack([t.xy[straight, :2], t.xy[straight, 2:]])) if len(straight) else None
        runs: list[list[int]] = []
        for path_id in sorted({int(t.path[r]) for r in cand} - closed):
            if not (0 <= path_id < len(self.page.paths)):
                continue
            run: list[int] = []
            for sid in list(self.page.paths[path_id].seg_ids) + [-1]:
                r = row_of.get(sid)
                chained = r is not None and run and np.hypot(*(t.xy[r, :2] - t.xy[run[-1], 2:])) <= 0.05 * self.tol.text
                if r is not None and (not run or chained):
                    run.append(r)
                    continue
                if run:
                    runs.append(run)
                run = [r] if r is not None else []
        arcs = [np.vstack([t.xy[run[0], :2], t.xy[run, 2:]]) for run in runs]
        small = [_symbol_arc(pts, h, end_kd) for pts in arcs]
        ring = _ring_parts([pts for pts, sm in zip(arcs, small) if sm], h)
        ring_of = iter(ring)
        for run, pts, sm in zip(runs, arcs, small):
            if sm and not next(ring_of):
                self.symbol_arcs.append(pts)
                continue
            a, b = pts[0], pts[-1]
            if np.hypot(*(b - a)) > 1e-6:
                chords.append((float(a[0]), float(a[1]), float(b[0]), float(b[1])))
                styles.append(int(t.style[run[0]]))
                used.extend(run)
                self.chord_arcs.append(pts)
        return (np.asarray(chords, dtype=float).reshape(-1, 4), np.asarray(styles, dtype=np.int64),
                np.asarray(used, dtype=np.int64))

    # ------------------------------------------------------------------ association
    def _edge_arrays(self) -> tuple[np.ndarray, np.ndarray]:
        g = self.graph
        return g.nodes[g.edges[:, 0]], g.nodes[g.edges[:, 1]]

    def _associate(self) -> list[_Attach]:
        """Attach every label to the graph edge it annotates.

        First pass: riser notes, then the label's own leader (a confirmed landing, else a leader
        stroke starting at it), else the edge it lies along. An arrowed leader stroke beats an
        inline / parallel candidate only when it is drawn in the leader pen the sheet's confirmed
        landings use (any pen when the sheet has none). Then the pen statuses are tallied (see
        :meth:`_tally_pen_status`), a leader whose (E) flag contradicts its target's pen is moved
        to a target within reach that agrees (else flagged), and leaders whose tip lands on a
        junction of three or more pipes choose among them (:meth:`_junction_edge`)."""
        g = self.graph
        a, b = self._edge_arrays()
        self.edge_tree = shapely.STRtree(shapely.linestrings(np.stack([a, b], axis=1)))
        edge_sys = np.array([self.verdicts[gr].system or "" for gr in g.edge_group], dtype=object)
        pipe_style = np.array([v.is_pipe for v in self.verdicts], dtype=bool)
        t = self.table
        out: list[_Attach] = []
        self.unmatched_labels = 0
        self.unmatched_ids: list[int] = []
        self._riser_choices: dict[int, tuple[int, list[int], np.ndarray]] = {}
        leader_pens = {int(t.style[r]) for r in np.flatnonzero(self.leader_rows)}  # learned from landings
        self.leader_end_nodes: set[int] = set()  # pipe ends a leader's arrow points into
        self._node_kd = cKDTree(g.nodes) if g.n_nodes else None
        deferred: list[tuple[_Label, int, np.ndarray, Optional[np.ndarray], list[int]]] = []
        reselect: list[tuple[int, _Label, list[tuple[float, int]], np.ndarray]] = []
        for lb in self.labels:
            h = lb.size
            riser = self._riser_note_edge(lb)
            if riser is not None:
                e, c = riser
                if e < 0:  # about a pipe turning at a circle where none is traced: labels nothing
                    continue
                if lb.idx in self._riser_choices:  # several pipes meet at the circle: second pass
                    nd, edges, _c = self._riser_choices[lb.idx]
                    deferred.append((lb, nd, np.asarray(c, dtype=float), None, edges))
                    continue
                out.append(_Attach(lb.idx, e, _project(c, a[e], b[e]), self._label_system_for(lb, edge_sys[e], 0),
                                   lb.lab.size_in, bool(lb.lab.existing), "leader"))
                continue
            x0, y0, x1, y1 = lb.lab.bbox
            cand = self.edge_tree.query(shapely.box(x0 - 2.2 * h, y0 - 2.2 * h, x1 + 2.2 * h, y1 + 2.2 * h))
            pen = None
            if lb.systems and len(cand):
                es = edge_sys[cand]
                pen = np.array([(1.0 * h if (s and s not in lb.systems) else 0.0) for s in es])
            best = self._parallel_best(lb, a, b, cand, pen)
            # leader: (distance, edge, tip, arrow, confirmed, last leg, [(distance, edge)], reach)
            leader = None
            if lb.idx in self.landing_tips:
                tip, arrow = self.landing_tips[lb.idx]
                # a leader ending on a fixture-connection circle at a pipe's end reaches across it
                reach = 0.5 * h + self._small_shape_size(tip, h)
                cands = []
                leg = self.landing_legs.get(lb.idx)
                for e in self.edge_tree.query(shapely.Point(*tip), predicate="dwithin", distance=reach):
                    d = _point_seg_dist(tip, a[e], b[e])
                    p_sys = edge_sys[e]
                    d += 1.0 * h if (lb.systems and p_sys and p_sys not in lb.systems) else 0.0
                    if arrow and leg is not None and self._points_into_end(tip, leg, int(e)):
                        d -= 0.3 * h  # the arrow points into the end of this pipe (across its symbol)
                    cands.append((d, int(e)))
                if cands:
                    d, e = min(cands)
                    leader = (d, e, tip, True, True, self.landing_legs.get(lb.idx), cands, reach)
            for tip, s, arrow in ([] if leader is not None else self._leader_tips(lb, exclude_style=pipe_style)):
                cands = []
                for e in self.edge_tree.query(shapely.Point(*tip), predicate="dwithin", distance=0.5 * h):
                    d = _point_seg_dist(tip, a[e], b[e]) - (0.2 * h if arrow else 0.0)
                    p_sys = edge_sys[e]
                    d += 1.0 * h if (lb.systems and p_sys and p_sys not in lb.systems) else 0.0
                    cands.append((d, int(e)))
                if cands and (leader is None or min(cands)[0] < leader[0]):
                    near = t.xy[s, :2] if np.hypot(*(t.xy[s, 2:] - tip)) < 1e-9 else t.xy[s, 2:]
                    leg = tip - near
                    leg = leg / max(float(np.hypot(*leg)), 1e-9)
                    d, e = min(cands)
                    leader = (d, e, tip, arrow, int(t.style[s]) in leader_pens, leg, cands, 0.5 * h)
            chosen: list[tuple[int, np.ndarray, str]] = []
            strong = leader is not None and leader[3] and (leader[4] or not leader_pens)
            if leader is not None and (strong or not (best and best[0][2] <= 1.1 * h)):
                nd = self._junction_at(leader[2], leader[7])
                if nd is not None:  # the tip lands where three or more pipes meet: second pass
                    deferred.append((lb, nd, leader[2], leader[5],
                                     list(dict.fromkeys([*map(int, g.adjacency()[nd]), *(e for _d, e in leader[6])]))))
                    continue
                reselect.append((len(out), lb, leader[6], leader[2]))
                chosen = [(leader[1], _project(leader[2], a[leader[1]], b[leader[1]]), "leader")]
                if leader[3] and leader[5] is not None and self._points_into_end(leader[2], leader[5], leader[1]):
                    # the arrow points into the end of the pipe (at its fixture connection): its run ends there
                    e = leader[1]
                    ends = g.edges[e]
                    self.leader_end_nodes.add(int(min(ends, key=lambda nd: float(np.hypot(*(g.nodes[nd] - leader[2]))))))
            elif best:
                chosen = self._pick_edges(lb, best, a, b, edge_sys, "parallel")
            else:
                near_e = self._nearest_any(lb, a, b, cand)
                if near_e is not None:
                    chosen = [(near_e, _project(lb.c, a[near_e], b[near_e]), "near")]
            if not chosen:
                self.unmatched_labels += 1
                self.unmatched_ids.append(lb.idx)
                continue
            for k, (e, p, how) in enumerate(chosen):
                system = self._label_system_for(lb, edge_sys[e], k)
                out.append(_Attach(lb.idx, e, p, system, lb.lab.size_in, bool(lb.lab.existing), how))
        self._tally_pen_status(out)
        # a leader whose (E) flag contradicts the pen it lands on: another pipe within reach in
        # the right pen is meant (a new branch drawn beside the existing main); else flag it
        for i, lb, cands, tip in reselect:
            at = out[i]
            if not self._status_disagrees(lb, at.edge):
                continue
            alt = sorted((d, e) for d, e in cands if not self._status_disagrees(lb, e))
            if alt:
                e = alt[0][1]
                out[i] = replace(at, edge=e, point=_project(tip, a[e], b[e]),
                                 system=self._label_system_for(lb, edge_sys[e], 0))
            else:
                at.note = ("labelled existing but drawn in the new-work line weight" if lb.lab.existing
                           else "labelled new but drawn in the existing-work line weight") + ": check it"
        for lb, nd, tip, leg, edges in deferred:
            e, note = self._junction_edge(lb, nd, tip, leg, edges, out, edge_sys)
            if e is None:
                self.unmatched_labels += 1
                self.unmatched_ids.append(lb.idx)
                continue
            if nd in g.edges[e]:
                p0 = g.nodes[nd]
                far = g.nodes[g.other(e, nd)]
                L = float(np.hypot(*(far - p0)))
                p = p0 + (far - p0) * min(0.5, 0.5 * lb.size / max(L, 1e-9))  # just into the chosen pipe
            else:
                p = _project(tip, a[e], b[e])
            out.append(_Attach(lb.idx, e, p, self._label_system_for(lb, edge_sys[e], 0), lb.lab.size_in,
                               bool(lb.lab.existing), "leader", note))
        return out

    def _points_into_end(self, tip: np.ndarray, leg: np.ndarray, e: int) -> bool:
        """Does a leader arriving along ``leg`` at ``tip`` (short of the pipe) point into an end of
        edge ``e``: the tip lies off that end and the edge runs on in the leg's direction?"""
        g = self.graph
        for i0, i1 in ((0, 1), (1, 0)):
            p0, p1 = g.nodes[g.edges[e, i0]], g.nodes[g.edges[e, i1]]
            d = p1 - p0
            n = float(np.hypot(*d))
            if n < 1e-9:
                return False
            d = d / n
            if float((tip - p0) @ d) < 0.0 and float(d @ leg) > 0.94:  # within about 20 degrees
                return True
        return False

    def _junction_at(self, tip: np.ndarray, reach: float) -> Optional[int]:
        """The node of degree three or more a leader tip lands on (within ``reach``), if any."""
        if self._node_kd is None:
            return None
        d, nd = self._node_kd.query(tip, distance_upper_bound=reach)
        if not np.isfinite(d) or self._deg[int(nd)] < 3:
            return None
        return int(nd)

    def _status_disagrees(self, lb: _Label, e: int) -> bool:
        st = int(self.edge_status[e]) if getattr(self, "edge_status", None) is not None else MIXED_PEN
        return (st == NEW_PEN and bool(lb.lab.existing)) or (st == EXISTING_PEN and not lb.lab.existing)

    def _junction_edge(self, lb: _Label, nd: int, tip: np.ndarray, leg: Optional[np.ndarray], edges: list[int],
                       attachments: list[_Attach], edge_sys: np.ndarray) -> tuple[Optional[int], str]:
        """Which of the pipes meeting at junction ``nd`` a leader (or riser note) landing there
        names. Each candidate edge is scored, lower is better: +1 h when its pen (see
        :meth:`_pen_allows`) or a label
        already on its straight run names another system, +1 h for a stub shorter than the text
        (a joint mark), +0.6 h when the leader arrives lying along it (a leader meets the pipe it
        names at an angle, or points on along it), +0.5 h when its pen's new / existing status
        contradicts the label; ties go to the edge nearest the tip. A winner by less than 0.5 h
        is noted. When no pipe there is in a pen that can carry the label's system, the pipe it
        names is not traced: None."""
        g = self.graph
        h = lb.size
        claims: dict[int, set[str]] = defaultdict(set)
        for at in attachments:
            if at.system:
                claims[at.edge].add(at.system)
        scored = []
        compatible = False
        for e in edges:
            e = int(e)
            if e in self.note_leaders:
                continue
            sc = 0.0
            p_sys = edge_sys[e]
            if lb.systems and ((p_sys and p_sys not in lb.systems) or not self._pen_allows(e, lb.systems)):
                sc += 1.0 * h  # its pen is another system's
            else:
                compatible = True
            run = self._straight_run(e, nd) if nd in g.edges[e] else [e]
            if lb.systems and any(sy not in lb.systems for x in run for sy in claims.get(x, ())):
                sc += 1.0 * h
            at_node = nd in g.edges[e]
            if at_node and leg is not None and float(np.asarray(g.direction(e, nd), dtype=float) @ leg) < -0.94:
                sc += 0.6 * h  # the leader arrives lying along this pipe
            if self._status_disagrees(lb, e):
                sc += 0.5 * h
            if at_node and self._arm_length(e, nd, 1.0 * h) < 1.0 * h:
                sc += 1.0 * h  # a stub shorter than the text: a joint mark or a symbol's scrap
            scored.append((sc, _point_seg_dist(tip, g.nodes[g.edges[e, 0]], g.nodes[g.edges[e, 1]]), e))
        if not scored or not compatible:  # none of them can be the label's system: its pipe is not traced
            return None, ""
        scored.sort()
        note = ""
        if len(scored) > 1 and scored[1][0] - scored[0][0] < 0.5 * h:
            note = "the label's leader points at a junction of several pipes: check which one it names"
        return scored[0][2], note

    def _arm_length(self, e: int, nd: int, enough: float) -> float:
        """Length of pipe leaving node ``nd`` through ``e``: on through bends (degree-2 nodes) and
        straight through junctions, until a dead end or a junction it does not cross (stops early
        once ``enough``)."""
        g = self.graph
        adj = g.adjacency()
        total, cur_e, cur_n, seen = 0.0, e, nd, {e}
        while True:
            nxt = g.other(cur_e, cur_n)
            total += float(np.hypot(*(g.nodes[nxt] - g.nodes[cur_n])))
            if total >= enough:
                return total
            others = [int(f) for f in adj[nxt] if f != cur_e]
            if len(others) == 1:
                f = others[0]
            else:
                d_in = np.asarray(g.direction(cur_e, nxt), dtype=float)
                f = next((x for x in others if angle_deg(d_in, g.direction(x, nxt)) >= STRAIGHT_DEG), None)
            if f is None or f in seen:
                return total
            seen.add(f)
            cur_e, cur_n = f, nxt

    def _straight_run(self, e: int, nd: int, limit: int = 64) -> list[int]:
        """Edge ``e`` and the edges continuing straight on from it away from node ``nd``."""
        g = self.graph
        adj = g.adjacency()
        run, cur_e, cur_n = [e], e, nd
        while len(run) < limit:
            nxt = g.other(cur_e, cur_n)
            d_in = np.asarray(g.direction(cur_e, nxt), dtype=float)
            best = None
            for f in adj[nxt]:
                if f == cur_e:
                    continue
                if angle_deg(d_in, g.direction(f, nxt)) >= STRAIGHT_DEG:
                    best = int(f)
                    break
            if best is None or best in run:
                break
            run.append(best)
            cur_e, cur_n = best, nxt
        return run

    # ------------------------------------------------------------------ pen status (new / existing)
    def _pen_class(self) -> np.ndarray:
        """Per style index, its line-weight class: width and colour, dash pattern ignored (sets
        say new vs existing with the line weight and the system with the line type)."""
        classes: dict[object, int] = {}
        out = []
        for k in self.table.keys:
            st = self.page.styles.get(k)
            ck: object = (round(float(st.width), 2), (st.color or "").lower()) if st is not None else k
            out.append(classes.setdefault(ck, len(classes)))
        return np.asarray(out, dtype=np.int64)

    def _tally_pen_status(self, attachments: list[_Attach]) -> None:
        """Which line weight draws existing work and which draws new work, per view (sheet when
        a view has too few labels on the pen), from the labels lying along the pipe (inline or
        parallel; leaders can point anywhere). Sets ``self.edge_status`` (EXISTING_PEN /
        NEW_PEN / MIXED_PEN per graph edge).

        A weight is EXISTING when at least ``PEN_STATUS_MIN_LABELS`` labels lie on it, at least
        ``PEN_STATUS_SHARE`` of them are (E), they name two or more systems (a status pen, not
        one system's pen) and new work is drawn apart: another weight carries new labels only
        (``PEN_STATUS_SHARE``, any label), or the scope has no new label at all. NEW: as many
        labels, that share plain, and existing work drawn apart in the same way. Leader labels
        landing on the weight must agree with that share
        too (they do not make a status, but new pipe labelled by leaders unmakes 'existing').
        Anything else is MIXED (the label-by-label behaviour). A view with too few labels takes
        the sheet's reading unless its own labels on the weight mostly say the opposite."""
        g = self.graph
        self.style_class = cls = self._pen_class()
        self.edge_status = np.zeros(g.n_edges, dtype=np.int64)
        if not attachments or g.n_edges == 0:
            self.pen_status: dict[tuple[object, int], int] = {}
            return
        by_idx = {lb.idx: lb for lb in self.labels}
        # (scope, class) -> [labels along, (E) along, systems of the (E) ones, all labels, (E) of all]
        tally: dict[tuple[object, int], list] = defaultdict(lambda: [0, 0, set(), 0, 0])
        seen: set[tuple[int, int, bool]] = set()
        for at in attachments:
            c = int(cls[g.edge_group[at.edge]])
            along = at.how == "parallel"
            if (at.label, c, along) in seen:
                continue
            seen.add((at.label, c, along))
            lb = by_idx.get(at.label)
            v = self._view_of(lb.c if lb is not None else at.point)
            for scope in (("view", v.id if v is not None else None), ("sheet",)):
                rec = tally[(scope, c)]
                rec[3] += 1
                rec[4] += int(at.existing)
                if along:
                    rec[0] += 1
                    if at.existing:
                        rec[1] += 1
                        if at.system:
                            rec[2].add(at.system)

        def status(scope: object, c: int) -> int:
            n, n_e, sys_e, n_all, n_all_e = tally[(scope, c)]
            # leaders count against a status too: new pipe labelled by leaders in a pen whose
            # inline labels are all (E) is drawn in that pen, so the pen says nothing
            if (n_e >= PEN_STATUS_MIN_LABELS and n_e >= PEN_STATUS_SHARE * n and len(sys_e) >= 2
                    and n_all_e >= PEN_STATUS_SHARE * n_all):
                others = [k for (sc, k) in tally if sc == scope and k != c]
                apart = any(tally[(scope, k)][3] > 0 and tally[(scope, k)][3] - tally[(scope, k)][4]
                            >= PEN_STATUS_SHARE * tally[(scope, k)][3] for k in others)
                no_new = all(tally[(scope, k)][3] == tally[(scope, k)][4] for k in [c, *others])
                if apart or no_new:
                    return EXISTING_PEN
            if (n >= PEN_STATUS_MIN_LABELS and n - n_e >= PEN_STATUS_SHARE * n
                    and n_all - n_all_e >= PEN_STATUS_SHARE * n_all):
                # likewise existing work must be drawn apart: another weight carries (E) labels
                # only, or the scope has no (E) label at all (else a few (E) labels among many new
                # ones on one system's pen would make the existing main's branches new)
                others = [k for (sc, k) in tally if sc == scope and k != c]
                apart = any(tally[(scope, k)][4] > 0 and tally[(scope, k)][4]
                            >= PEN_STATUS_SHARE * tally[(scope, k)][3] for k in others)
                no_old = all(tally[(scope, k)][4] == 0 for k in [c, *others])
                if apart or no_old:
                    return NEW_PEN
            return MIXED_PEN

        self.pen_status = {}
        views = [v.id for v in self.views] + [None]
        for c in set(int(x) for x in cls):
            sheet = status(("sheet",), c) if tally[(("sheet",), c)][0] >= PEN_STATUS_MIN_LABELS else MIXED_PEN
            for vid in views:
                scope = ("view", vid)
                if tally[scope, c][0] >= PEN_STATUS_MIN_LABELS:
                    self.pen_status[(vid, c)] = status(scope, c)
                    continue
                # too few labels here for its own reading: the sheet's, unless the view's own
                # labels on the pen mostly say the opposite (an enlarged plan drafted in the
                # weight the overall plan uses for existing work)
                n_all, n_all_e = tally[scope, c][3], tally[scope, c][4]
                against = (2 * n_all_e < n_all) if sheet == EXISTING_PEN else (2 * n_all_e > n_all)
                self.pen_status[(vid, c)] = MIXED_PEN if sheet != MIXED_PEN and n_all and against else sheet
        mid = 0.5 * (g.nodes[g.edges[:, 0]] + g.nodes[g.edges[:, 1]])
        arcs = getattr(self, "arc_of_line", {})
        for e in range(g.n_edges):
            if int(g.edge_line[e]) in arcs:
                continue  # an arc (a riser circle, a symbol, a fillet) says nothing about the status
            v = self._view_of(mid[e])
            self.edge_status[e] = self.pen_status.get((v.id if v is not None else None, int(cls[g.edge_group[e]])),
                                                      MIXED_PEN)

    def _riser_note_edge(self, lb: _Label) -> Optional[tuple[int, np.ndarray]]:
        """(edge, riser centre) of the pipe a riser note is about: the note names a direction
        (UP / DN) or VTR and a riser circle at a pipe end lies within reach. Such a note sits
        beside the circle, often right on another pipe (a branch tee-ing into the stack next
        to the riser), which it does not label.

        Only a pipe the note can be about is a candidate: one whose pen can carry the note's
        system (see :meth:`_pen_allows`; a waste stack beside a vent stack), and not
        the note's own leader (a leader drawn in the piping pen, arrow on the circle, ends there
        like a pipe; it says which circle the note means). When two circles remain about equally
        close (notes stacked over two stacks of one pen) the note is ambiguous and labels the
        pipe it sits on, like any label. Edge -1: the note's leader points at a circle with no
        other pipe traced to it; the note labels nothing (not its own leader)."""
        ex = lb.lab.extra if isinstance(lb.lab.extra, dict) else {}
        if not (ex.get("direction") or ex.get("vtr")) or not self.risers:
            return None
        reach = RISER_NOTE_REACH_EM * lb.size
        adj = self.graph.adjacency()
        cands: list[tuple[float, int, tuple[float, float]]] = []  # (distance, edge, circle centre)
        leader_at: set[tuple[float, float]] = set()
        choices: dict[tuple[float, float], tuple[int, list[int]]] = {}
        for nd, c in self.risers.items():
            d = lb.rect_distance(np.asarray(c, dtype=float))
            if d > reach or not adj[nd]:
                continue
            edges = []
            for e in adj[nd]:  # (one pipe at a riser circle; a stack circle on a main: several)
                e = int(e)
                if self._is_own_leader(lb, nd, e):
                    leader_at.add(c)
                elif self._pen_allows(e, lb.systems):
                    edges.append(e)
            if c in leader_at and len(adj[nd]) == 1 or not edges:
                continue
            cands.append((d, edges[0], c))
            choices[c] = (nd, edges)
        if leader_at:  # the leader points at its circle: only the pipe turning there
            cands = [x for x in cands if x[2] in leader_at]
            if not cands:  # (none traced here, e.g. a stack passing through): not its leader either
                c = next(iter(leader_at))
                return -1, np.asarray(c, dtype=float)
        if not cands:
            return None
        cands.sort(key=lambda x: x[0])
        d0, e0, c0 = cands[0]
        if not leader_at and any(c != c0 and d - d0 < RISER_NOTE_AMBIGUOUS_EM * lb.size for d, _e, c in cands[1:]):
            return None
        nd0, edges0 = choices[c0]
        if len(edges0) > 1:  # which of the pipes meeting at the circle: decided with the leaders
            self._riser_choices[lb.idx] = (nd0, edges0, np.asarray(c0, dtype=float))
        return e0, np.asarray(c0, dtype=float)

    def _pen_allows(self, e: int, systems: tuple[str, ...]) -> bool:
        """Edge ``e``'s pen can be of one of ``systems``: its system is unknown, or it is stated
        (override, legend, layer) and among them, or labels on that pen name one of them. A pen
        that labels voted mostly one way may still carry other systems (one heavy pen for waste
        and storm), so for it any label of the system counts."""
        if not systems:
            return True
        v = self.verdicts[int(self.graph.edge_group[e])]
        if v.source in ("override", "legend", "layer") and v.system:
            return v.system in systems
        if v.label_systems and sum(v.label_systems.values()) > 0:
            return any(v.label_systems.get(s, 0) > 0 for s in systems)
        return not v.system or v.system in systems

    def _is_own_leader(self, lb: _Label, node: int, e: int) -> bool:
        """The chain of edges leaving riser ``node`` through ``e`` (through plain joints) dead-ends
        at the note's text box: it is the note's leader, not a pipe (its edges are remembered in
        ``note_leaders`` and dropped as noise unless a label lands on them)."""
        g = self.graph
        deg = self._deg
        cur, chain = node, [e]
        while len(chain) <= 8:
            nxt = g.other(e, cur)
            if deg[nxt] == 1:
                if lb.rect_distance(g.nodes[nxt]) <= LEADER_START_EM * lb.size:
                    self.note_leaders.update(chain)
                    return True
                return False
            if deg[nxt] != 2:
                return False
            e = next(x for x in g.adjacency()[nxt] if x != e)
            cur = nxt
            chain.append(e)
        return False

    def _pick_edges(self, lb: _Label, best: list[tuple[float, int, float]], a: np.ndarray, b: np.ndarray,
                    edge_sys: np.ndarray, how: str) -> list[tuple[int, np.ndarray, str]]:
        first = best[0][1]
        chosen = [(first, _project(lb.c, a[first], b[first]), how)]
        if len(lb.systems) > 1:  # combined label (3/4"CW/HW): also the parallel partner pipe
            used = {edge_sys[first]} if edge_sys[first] else set()
            for score, e, _perp in best[1:]:
                if score > 2.0 * lb.size or e == first:
                    continue
                es = edge_sys[e]
                if es and (es in used or es not in lb.systems):
                    continue
                if _parallel_offset(a[first], b[first], a[e], b[e]) < 0.5 * lb.size:
                    continue  # same pipe (collinear piece)
                chosen.append((e, _project(lb.c, a[e], b[e]), how))
                if es:
                    used.add(es)
                if len(chosen) >= len(lb.systems):
                    break
        return chosen

    def _label_system_for(self, lb: _Label, edge_system: str, k: int) -> Optional[str]:
        if not lb.systems:
            return lb.lab.system if lb.lab.system in SYSTEMS else None
        if edge_system and edge_system in lb.systems:
            return edge_system
        return lb.systems[min(k, len(lb.systems) - 1)]

    def _nearest_any(self, lb: _Label, a: np.ndarray, b: np.ndarray, cand: np.ndarray) -> Optional[int]:
        best = None
        for e in cand:
            d = min(lb.rect_distance(p) for p in (a[e], b[e], _project(lb.c, a[e], b[e])))
            if d <= 1.0 * lb.size and (best is None or d < best[0]):
                best = (d, int(e))
        return None if best is None else best[1]

    def _mark_noise(self, attachments: list[_Attach]) -> None:
        """Flag connected fragments that are not piping (no label reaches any of them):

        * short ones whose pen has no system of its own (one pen shared by all piping,
          which on real sets also draws fixture details and notes); a system from a few
          label votes, or from a legend whose line types collapse onto one or two pens, is
          not the pen's own (see :meth:`_strong_pens`);
        * closed figures: piping is a tree, so a fragment with two or more closed loops, or
          with most of its length on closed loops, is a symbol or an outline (north arrow,
          electrical panel, equipment, hatch) unless it ends at a riser circle or lies in a
          riser diagram (where vents tie back into stacks);
        * a view's own title annotation and what is drawn beside it (title underline,
          north arrow, scale bar): most of the fragment within the band around the
          annotation ``scale_views`` found.

        Riser notes' leaders drawn in a piping pen (see :meth:`_is_own_leader`) are not
        piping either."""
        g = self.graph
        k = g.n_nodes
        h = self.tol.text
        mat = coo_matrix((np.ones(g.n_edges), (g.edges[:, 0], g.edges[:, 1])), shape=(k, k))
        _n, comp = connected_components(mat, directed=False)
        n_comp = int(comp.max()) + 1
        edge_comp = comp[g.edges[:, 0]]
        labeled = np.zeros(n_comp, dtype=bool)
        labeled[edge_comp[[a.edge for a in attachments]]] = True
        labeled[edge_comp[self._voted_edges(g)]] = True  # a label named one of its strokes
        strong = self._strong_pens()
        elen = g.edge_length()
        comp_len = np.bincount(edge_comp, elen, n_comp)
        comp_strong = np.bincount(edge_comp, strong[g.edge_group].astype(float), n_comp) > 0
        noise = ~labeled & ~comp_strong & (comp_len < 12.0 * h)
        # closed figures
        n_nodes_c = np.bincount(comp, minlength=n_comp)
        n_edges_c = np.bincount(edge_comp, minlength=n_comp)
        loops = n_edges_c - n_nodes_c + 1
        on_loop = self._loop_edges(g)
        loop_len = np.bincount(edge_comp, elen * on_loop, n_comp)
        riser = np.zeros(n_comp, dtype=bool)
        if self.risers:
            riser[comp[list(self.risers)]] = True
        closed = (loops >= 2) | ((loops >= 1) & (loop_len >= 0.5 * comp_len))
        # riser diagrams close real loops (vents tying back into stacks): plan views only
        mid_e = (g.nodes[g.edges[:, 0]] + g.nodes[g.edges[:, 1]]) / 2.0
        in_riser = np.zeros(g.n_edges, dtype=bool)
        for v in self.views:
            if v.kind == "riser":
                x0, y0, x1, y1 = v.bbox
                in_riser |= (mid_e[:, 0] >= x0) & (mid_e[:, 0] <= x1) & (mid_e[:, 1] >= y0) & (mid_e[:, 1] <= y1)
        riser |= np.bincount(edge_comp, elen * in_riser, n_comp) >= 0.5 * comp_len
        noise |= ~labeled & ~riser & closed
        # view title annotation bands
        bands = [(x0 - 6.0 * h, y0 - 2.0 * h, x1 + 6.0 * h, y1 + 2.0 * h)
                 for x0, y0, x1, y1 in (v.annotation for v in self.views if getattr(v, "annotation", None))]
        if bands:
            a, b = g.nodes[g.edges[:, 0]], g.nodes[g.edges[:, 1]]
            mid = (a + b) / 2.0
            in_band = np.zeros(g.n_edges, dtype=bool)
            for x0, y0, x1, y1 in bands:
                in_band |= (mid[:, 0] >= x0) & (mid[:, 0] <= x1) & (mid[:, 1] >= y0) & (mid[:, 1] <= y1)
            band_len = np.bincount(edge_comp, elen * in_band, n_comp)
            noise |= ~labeled & (band_len >= 0.5 * comp_len) & (comp_len > 0)
        self.edge_noise = noise[edge_comp]
        if self.note_leaders:  # a riser note's own leader, drawn in a piping pen
            hit = {a.edge for a in attachments}
            for e in self.note_leaders - hit:
                self.edge_noise[e] = True

    def _collapsed_legend_pens(self) -> set[str]:
        """Legend pens that do not name a system: a pen whose legend samples cover 3 or
        more systems, or every pen when the line types of 4 or more systems collapse onto
        2 pens or fewer (a print where every linetype became plain segments of one or two
        widths). Such a pen is pipe, but not a system's pipe pen by the legend alone."""
        by_pen: dict[str, set[str]] = defaultdict(set)
        for lt in (self.legend.line_types if self.legend else []) or []:
            if lt.style:
                by_pen[lt.style].add(lt.system)
        systems = set().union(*by_pen.values()) if by_pen else set()
        if len(systems) >= 4 and len(by_pen) <= 2:
            return set(by_pen)
        return {k for k, v in by_pen.items() if len(v) >= 3}

    def _strong_pens(self) -> np.ndarray:
        """Per style: the pen is a piping pen on its own evidence - the estimator's
        override, a CAD layer, a legend line type that names it (not a collapsed legend
        pen), or the labels of one system on enough of its strokes. A system from only a
        few label votes is weak: a few labels must not make every stroke of a pen pipe."""
        if self.settings.traced:  # a traced scan's pens are ink classes: a pen with a system is its own evidence
            return np.array([v.system is not None or v.source in ("override", "legend", "layer")
                             for v in self.verdicts], dtype=bool)
        collapsed = self._collapsed_legend_pens()
        return np.array([v.source in ("override", "layer") or (v.source == "legend" and v.key not in collapsed)
                         or (v.source == "labels" and v.system is not None and v.label_hits >= LABEL_PEN_MIN_HITS)
                         for v in self.verdicts], dtype=bool)

    @staticmethod
    def _loop_edges(g: PipeGraph) -> np.ndarray:
        """Per edge: on a closed loop, approximated by the 2-core (what is left after
        repeatedly removing dead-end edges)."""
        alive = np.ones(g.n_edges, dtype=bool)
        deg = g.degree().copy()
        while True:
            leaf = deg == 1
            kill = alive & (leaf[g.edges[:, 0]] | leaf[g.edges[:, 1]])
            if not kill.any():
                return alive
            alive &= ~kill
            np.subtract.at(deg, g.edges[kill].ravel(), 1)

    def _equipment_loops(self, g: PipeGraph) -> np.ndarray:
        """Per edge of ``g``: part of an equipment outline drawn with the piping pen (a
        rooftop unit's box with an X and fans, a duct opening's crossed box, an electrical
        panel, a pump or heater circle) that gas / condensate piping runs into. Piping is a
        tree, so closed figures are symbols. The faces of the drawing (cells between lines
        that merely cross are skipped: a figure has drawn corners) are grown into figures,
        and a figure that is a box (a rectangle at least a text height across, at most 40 a
        side) or a circle, with no pipe label in it or on its outline, no pen of its own
        system, and fewer than two corners where drawn linework runs on in line with a side
        (pipes crossing or teeing into each other make boxes of their own), is dropped -
        outline and contents - before lines are traced. Pipes that only touch it or pass
        over it keep their length."""
        out = np.zeros(g.n_edges, dtype=bool)
        if g.n_edges < 4:
            return out
        h = self.tol.text
        strong = self._strong_pens()
        bad_pen = strong[np.clip(g.edge_group, 0, len(strong) - 1)] if len(strong) else np.zeros(g.n_edges, bool)
        a, b = g.nodes[g.edges[:, 0]], g.nodes[g.edges[:, 1]]
        edge_lines = shapely.linestrings(np.stack([a, b], axis=1))
        edge_tree = shapely.STRtree(edge_lines)
        label_pts = shapely.points(np.array([lb.c for lb in self.labels])) if self.labels else None
        # strokes the pipe labels named (their votes): an outline carrying one is labelled pipe
        labelled = np.zeros(g.n_edges, dtype=bool)
        labelled[self._voted_edges(g, edge_tree)] = True
        # drawn junctions: tees / crosses, and elbows (a straight joint is no corner)
        deg = g.degree()
        junction = deg >= 3
        if (deg == 2).any():  # (vectorized: the two half-edges leaving each node, side by side)
            node = g.edges.ravel()
            vec = g.nodes[g.edges[:, ::-1].ravel()] - g.nodes[node]
            vec /= np.maximum(np.hypot(vec[:, 0], vec[:, 1]), 1e-12)[:, None]
            order = np.argsort(node, kind="stable")
            first = np.searchsorted(node[order], np.arange(g.n_nodes))
            two = np.flatnonzero(deg == 2)
            d0, d1 = vec[order[first[two]]], vec[order[first[two] + 1]]
            junction[two] = np.einsum("ij,ij->i", d0, d1) > -math.cos(math.radians(30.0))
        if not junction.any():
            return out
        node_kd = cKDTree(g.nodes[junction])
        # faces of the drawing as seen (crossings split them too); figures are grown from them
        noded = shapely.get_parts(shapely.node(shapely.multilinestrings(edge_lines)))
        polys = [f for f in shapely.get_parts(shapely.polygonize(noded)) if not f.is_empty and f.area > 0]
        polys = [f for f in polys if max(f.bounds[2] - f.bounds[0], f.bounds[3] - f.bounds[1]) <= 40.0 * h]
        if polys:  # a face touching no drawn junction is a cell between crossing lines: never a figure
            verts = shapely.get_coordinates(shapely.get_exterior_ring(polys))
            owner = np.repeat(np.arange(len(polys)), shapely.get_num_coordinates(shapely.get_exterior_ring(polys)))
            near = node_kd.query(verts, distance_upper_bound=0.1 * h)[0] <= 0.1 * h
            touch = np.bincount(owner[near], minlength=len(polys)) > 0
            polys = [f for f, ok in zip(polys, touch) if ok]
        nbr: dict[int, set[int]] = defaultdict(set)
        if polys:
            ftree = shapely.STRtree(polys)
            fa, fb = ftree.query(polys, predicate="intersects")
            for i, j in zip(fa.tolist(), fb.tolist()):
                if i < j and shapely.intersection(polys[i].boundary, polys[j].boundary).length > 1e-6:
                    nbr[i].add(j)
                    nbr[j].add(i)
        used: set[int] = set()
        order = sorted(range(len(polys)), key=lambda i: -polys[i].area)

        def figure_edges(region) -> Optional[np.ndarray]:
            """The edges of a box-like region if it is a figure (else None)."""
            if not self._box_like(region, h):
                return None
            if label_pts is not None and shapely.dwithin(label_pts, region, 0.3 * h).any():
                return None  # a pipe label inside it: piping
            inside = edge_tree.query(region.buffer(0.05 * h), predicate="contains")
            if not len(inside) or bad_pen[inside].any() or labelled[inside].any():
                return None
            if self._through_corners(region, edge_tree, edge_lines, h) >= 2:
                return None  # a box formed where pipes cross or meet, not a drawn figure
            return inside

        for seed in order:
            if seed in used:
                continue
            best = None
            region_faces = [seed]
            region = polys[seed]
            frontier = set(nbr[seed])
            for _step in range(40):
                inside = figure_edges(region)
                if inside is not None:
                    best = (list(region_faces), inside)
                cand = None
                for f in frontier - set(region_faces):
                    if f in used:
                        continue
                    try:
                        u = shapely.union(region, polys[f])
                    except shapely.errors.GEOSException:  # (degenerate faces of sloppy linework)
                        continue
                    x0, y0, x1, y1 = u.bounds
                    if max(x1 - x0, y1 - y0) > 40.0 * h:
                        continue
                    score = u.area / max(shapely.minimum_rotated_rectangle(u).area, 1e-9)
                    if cand is None or score > cand[0]:
                        cand = (score, f, u)
                if cand is None:
                    break
                region_faces.append(cand[1])
                region = cand[2]
                frontier |= nbr[cand[1]]
            if best is not None:
                used.update(best[0])
                out[best[1]] = True
        return out

    def _voted_edges(self, g: PipeGraph, edge_tree: Optional[shapely.STRtree] = None) -> np.ndarray:
        """Edges of ``g`` on the strokes the pipe labels named (their votes)."""
        t = self.table
        voted = sorted(set(getattr(self, "label_row", {}).values()))
        if not voted or g.n_edges == 0:
            return np.zeros(0, dtype=np.int64)
        if edge_tree is None:
            edge_tree = shapely.STRtree(shapely.linestrings(np.stack([g.nodes[g.edges[:, 0]], g.nodes[g.edges[:, 1]]],
                                                                     axis=1)))
        mid = (t.xy[voted, :2] + t.xy[voted, 2:]) / 2.0
        _pi, ei = edge_tree.query(shapely.points(mid), predicate="dwithin", distance=0.5)
        return np.unique(ei)

    @staticmethod
    def _box_like(region, h: float) -> bool:
        """A rectangle at least a text height across (equipment, a panel, a crossed duct
        opening) or a circle (fan, pump, tank), at most 40 text heights a side."""
        if region is None or region.geom_type != "Polygon" or len(region.interiors):
            return False
        rect = shapely.minimum_rotated_rectangle(region)
        c = np.asarray(rect.exterior.coords)[:4]
        sides = sorted([float(np.hypot(*(c[1] - c[0]))), float(np.hypot(*(c[2] - c[1])))])
        if sides[0] < 1.0 * h or sides[1] > 40.0 * h:
            return False
        fill = region.area / max(rect.area, 1e-9)
        if fill >= 0.85:
            return True
        hull = region.area / max(region.convex_hull.area, 1e-9)
        return sides[1] <= 1.2 * sides[0] and 0.72 <= fill <= 0.85 and hull >= 0.95

    @staticmethod
    def _through_corners(region, edge_tree: shapely.STRtree, edge_lines: np.ndarray, h: float) -> int:
        """Corners of a figure's outline where drawn linework runs on past the corner, out
        of the figure, in line with one of its sides: the box is made by pipes crossing or
        teeing into each other, not drawn as a symbol (whose sides stop at its corners)."""
        ring = np.asarray(shapely.simplify(region.exterior, 0.05 * h).coords)[:-1]
        if len(ring) < 3:
            return 0
        prev, nxt = np.roll(ring, 1, axis=0), np.roll(ring, -1, axis=0)
        a, b = ring - prev, nxt - ring
        na, nb = np.hypot(a[:, 0], a[:, 1]), np.hypot(b[:, 0], b[:, 1])
        ok = (na > 1e-9) & (nb > 1e-9)
        cos = np.einsum("ij,ij->i", a, b) / np.maximum(na * nb, 1e-12)
        corner = np.flatnonzero(ok & (cos <= math.cos(math.radians(30.0))))
        if not len(corner):
            return 0
        ua, ub = a[corner] / na[corner, None], b[corner] / nb[corner, None]
        probes = np.vstack([ring[corner] + h * ua, ring[corner] - h * ub])  # each side, one text height on
        outside = ~shapely.contains(region.buffer(0.05 * h), shapely.points(probes))
        pi, _ei = edge_tree.query(shapely.points(probes), predicate="dwithin", distance=0.3 * h)
        on_line = np.zeros(len(probes), dtype=bool)
        on_line[pi] = True
        hit = outside & on_line
        return int(np.sum(hit[:len(corner)] | hit[len(corner):]))

    # ------------------------------------------------------------------ lines
    def _trace_lines(self) -> None:
        g = self.graph
        adj = g.adjacency()
        partner: dict[tuple[int, int], int] = {}  # (edge, node) -> continuing edge
        gsys = [self.verdicts[gr].system for gr in range(len(self.verdicts))]
        for nd, es in enumerate(adj):
            if len(es) < 2:
                continue
            dirs = [g.direction(e, nd) for e in es]
            if len(es) == 2:
                s0, s1 = gsys[g.edge_group[es[0]]], gsys[g.edge_group[es[1]]]
                if s0 and s1 and s0 != s1:
                    continue  # two different pens with different systems just touch
                partner[(es[0], nd)] = es[1]
                partner[(es[1], nd)] = es[0]
                continue
            limit = STRAIGHT_DEG if len(es) <= 4 else 170.0
            pairs = []
            for i in range(len(es)):
                for j in range(i + 1, len(es)):
                    ang = angle_deg(dirs[i], dirs[j])
                    if ang >= limit:
                        pairs.append((-ang, i, j))
            used: set[int] = set()
            for _neg, i, j in sorted(pairs):
                if i in used or j in used:
                    continue
                used.update((i, j))
                partner[(es[i], nd)] = es[j]
                partner[(es[j], nd)] = es[i]
        self.partner = partner

        seen = np.zeros(g.n_edges, dtype=bool)
        lines: list[_Line] = []
        self.edge_line = np.full(g.n_edges, -1, dtype=np.int64)
        self.edge_idx = np.zeros(g.n_edges, dtype=np.int64)
        length = g.edge_length()

        def walk(e0: int, n0: int) -> tuple[list[int], list[int], bool]:
            edges, nodes = [e0], [n0]
            on_line = {e0}
            cur_e, cur_n = e0, n0
            closed = False
            while True:
                nxt_n = g.other(cur_e, cur_n)
                nodes.append(nxt_n)
                nxt_e = partner.get((cur_e, nxt_n))
                if nxt_e is None:
                    break
                if nxt_e == e0:
                    closed = True
                    break
                if seen[nxt_e] or nxt_e in on_line:
                    break
                edges.append(nxt_e)
                on_line.add(nxt_e)
                cur_e, cur_n = nxt_e, nxt_n
            return edges, nodes, closed

        # open lines first (start at an edge end without a partner), then cycles
        order = sorted(range(g.n_edges))
        starts = []
        for e in order:
            a, b = (int(x) for x in g.edges[e])
            if (e, a) not in partner:
                starts.append((e, a))
            if (e, b) not in partner:
                starts.append((e, b))
        for e, n in starts + [(e, int(g.edges[e, 0])) for e in order]:
            if seen[e]:
                continue
            edges, nodes, closed = walk(e, n)
            for i, ee in enumerate(edges):
                seen[ee] = True
                self.edge_line[ee] = len(lines)
                self.edge_idx[ee] = i
            cum = np.r_[0.0, np.cumsum(length[edges])]
            grp = Counter(int(g.edge_group[ee]) for ee in edges).most_common(1)[0][0]
            lines.append(_Line(len(lines), edges, nodes, cum, grp, closed))
        self.lines = lines

    def _arc(self, e: int, p: np.ndarray) -> float:
        ln = self.lines[self.edge_line[e]]
        i = int(self.edge_idx[e])
        n0 = self.graph.nodes[ln.nodes[i]]
        return float(ln.cum[i] + min(math.hypot(*(p - n0)), ln.cum[i + 1] - ln.cum[i]))

    # ------------------------------------------------------------------ attributes
    def _assign(self, attachments: list[_Attach]) -> None:
        self.line_devices: dict[int, list[tuple[float, float]]] = defaultdict(list)
        for p, half in getattr(self, "device_pts", []):
            for e in self.edge_tree.query(shapely.Point(*p), predicate="dwithin", distance=0.5):
                self.line_devices[int(self.edge_line[e])].append((self._arc(int(e), np.asarray(p)), half))
                break
        for at in attachments:
            ln = self.lines[self.edge_line[at.edge]]
            ln.attach.append((self._arc(at.edge, at.point), at))
        self._rehome_end_leaders()
        for ln in self.lines:
            ln.attach.sort(key=lambda x: (x[0], x[1].label))
            self._split_line(ln)
        self._resolve_systems()
        self._resolve_existing()
        self._resolve_sizes()

    def _rehome_end_leaders(self) -> None:
        """Apply :meth:`_without_end_leaders` to every line. A leader taken off a line's end
        goes to another line its tip lies along (the main passing through the corner where the
        line ends), else it labels no traced pipe (a stack or riser drawn at the end)."""
        dropped: list[tuple[int, _Attach]] = []
        for ln in self.lines:
            if len(ln.attach) > 1:
                keep = self._without_end_leaders(ln)
                dropped += [(ln.id, a) for s, a in ln.attach if not any(a is b for _t, b in keep)]
                ln.attach = keep
        reach = END_LEADER_EM * self.text_size
        for line_id, a in dropped:
            for e in self.edge_tree.query(shapely.Point(*a.point), predicate="dwithin", distance=0.5):
                other = self.lines[self.edge_line[int(e)]]
                if other.id == line_id:
                    continue
                s = self._arc(int(e), np.asarray(a.point))
                if other.closed or reach < s < other.length - reach:
                    other.attach.append((s, replace(a, edge=int(e))))
                    break

    def _split_line(self, ln: _Line) -> None:
        if not ln.attach:
            ln.runs = self._split_at_pen_change(ln, _Run(ln.id, 0.0, ln.length), [])
            return
        # group consecutive agreeing labels; a new group starts at every disagreement
        groups: list[list[tuple[float, _Attach]]] = [[ln.attach[0]]]
        for item in ln.attach[1:]:
            if _conflict([a for _s, a in groups[-1]], item[1]):
                groups.append([item])
            else:
                groups[-1].append(item)
        cuts: list[tuple[float, float]] = []  # (arc, half width of an inline device there)
        for k in range(1, len(groups)):
            start = cuts[-1][0] if cuts else 0.0
            end = ln.length if k == len(groups) - 1 else None
            cuts.append(self._choose_cut(ln, groups[k - 1], groups[k], start, end))
        # a run boundary at an inline device: the device's own length is not pipe
        starts = [0.0] + [c + h for c, h in cuts]
        stops = [c - h for c, h in cuts] + [ln.length]
        runs = []
        for k, items in enumerate(groups):
            grp = [a for _s, a in items]
            r = _Run(ln.id, starts[k], stops[k])
            sizes = [a.size for a in grp if a.size is not None]
            systems = [a.system for a in grp if a.system]
            if sizes:
                r.size, r.size_src = Counter(sizes).most_common(1)[0][0], "label"
            if systems:
                r.system, r.sys_src = Counter(systems).most_common(1)[0][0], "label"
            r.existing = any(a.existing for a in grp)
            r.notes.extend(dict.fromkeys(a.note for a in grp if a.note))
            ids: list[int] = []
            for a in grp:
                for tid in self.labels_in[a.label].text_ids:
                    if tid not in ids:
                        ids.append(tid)
            r.label_ids = ids
            runs.append(r)
        # fill a run missing size/system from its neighbours on the same line
        for attr, src in (("size", "size_src"), ("system", "sys_src")):
            for k, r in enumerate(runs):
                if getattr(r, attr) is None:
                    for j in sorted(range(len(runs)), key=lambda j: abs(j - k)):
                        if getattr(runs[j], attr) is not None and getattr(runs[j], src) == "label":
                            setattr(r, attr, getattr(runs[j], attr))
                            setattr(r, src, "line")
                            break
        ln.runs = [p for k, r in enumerate(runs) for p in self._split_at_pen_change(ln, r, groups[k])]

    def _split_at_pen_change(self, ln: _Line, r: _Run, items: list[tuple[float, _Attach]]) -> list[_Run]:
        """``r`` cut where the drawing changes between the existing-work and the new-work line
        weight (the point of connection; see :meth:`_tally_pen_status`). A piece holding labels
        keeps their new / existing status, the others take their weight's; stretches shorter
        than ``PEN_SPLIT_MIN_EM`` text heights or in a mixed weight go with their neighbours."""
        if getattr(self, "edge_status", None) is None:
            return [r]
        spans = self._pen_spans(ln, r.s0, r.s1)
        if len(spans) < 2:
            return [r]
        min_len = PEN_SPLIT_MIN_EM * self.tol.text
        side: list[Optional[int]] = [st if st != MIXED_PEN and b - a >= min_len else None for a, b, st in spans]
        if not any(s is not None for s in side):
            return [r]
        for k in range(len(side)):  # absorb short / mixed stretches into the previous side
            if side[k] is None and k > 0:
                side[k] = side[k - 1]
        first = next(s for s in side if s is not None)
        side = [first if s is None else s for s in side]
        cuts = [spans[k][0] for k in range(1, len(spans)) if side[k] != side[k - 1]]
        if not cuts:
            return [r]
        bounds = [r.s0, *cuts, r.s1]
        sides = [side[0]] + [side[k] for k in range(1, len(spans)) if side[k] != side[k - 1]]
        out: list[_Run] = []
        for k in range(len(bounds) - 1):
            s0, s1 = bounds[k], bounds[k + 1]
            mine = [a for s, a in items if s0 - 1e-6 <= s <= s1 + 1e-6]
            p = replace(r, s0=s0, s1=s1, notes=list(r.notes), label_ids=list(r.label_ids) if mine else [])
            if mine:
                p.existing = any(a.existing for a in mine)
            else:
                p.existing = sides[k] == EXISTING_PEN
                p.notes.append("existing: drawn in the existing-work line weight" if p.existing
                               else "new: drawn in the new-work line weight")
                if p.size_src == "label":
                    p.size_src = "line"
                if p.sys_src == "label":
                    p.sys_src = "line"
            out.append(p)
        return out

    def _without_end_leaders(self, ln: _Line) -> list[tuple[float, _Attach]]:
        """``ln.attach`` without the leaders whose tip lands at an end of the line (within
        :data:`END_LEADER_EM` text heights) when a label along the line names another system
        and no joint (node) or inline device lies between them. A system cannot change on an
        unbroken stretch of pipe: such a leader labels what is drawn at the end (a stack, a
        riser, a receptor), and splitting the line between the two labels would cut a short
        piece of it off under the wrong system."""
        if ln.closed:
            return ln.attach
        along = [(s, a) for s, a in ln.attach if a.how == "parallel" and a.system]
        if not along:
            return ln.attach
        joints = [float(v) for v in ln.cum[1:-1]] + [float(s) for s, _h in self.line_devices.get(ln.id, [])]
        reach = END_LEADER_EM * self.text_size
        keep = []
        for s, a in ln.attach:
            if a.how == "leader" and a.system and (s <= reach or s >= ln.length - reach):
                lo_hi = [(min(s, t), max(s, t)) for t, b in along if b.system != a.system]
                if any(not any(lo < j < hi for j in joints) for lo, hi in lo_hi):
                    continue
            keep.append((s, a))
        return keep

    def _choose_cut(self, ln: _Line, left: list[tuple[float, _Attach]], right: list[tuple[float, _Attach]],
                    start: float, end: Optional[float]) -> tuple[float, float]:
        """Where between two disagreeing label groups the run changes.

        Candidates are the line's nodes and inline devices between the two labels. A
        drawn joint (where the drafter ended one polyline and began the next) or an inline
        device is preferred when it is the only one; with several, the candidate nearest
        to where "each label sits mid-run" puts the boundary (single-label runs), else
        nearest to the middle between the labels.
        """
        g = self.graph
        s_a, s_b = left[-1][0], right[0][0]
        eps = 0.5 * self.tol.snap
        deg = self._deg
        cands: list[tuple[float, float]] = []  # (class, arc)
        halves: dict[float, float] = {}
        for i in range(1, len(ln.nodes) - 1):
            s = float(ln.cum[i])
            if not (s_a + eps < s < s_b - eps):
                continue
            nd = ln.nodes[i]
            if g.node_soft[nd]:
                cls = 0.0
            elif deg[nd] == 2:
                cls = 0.5 if self._deflection(ln, i) < COLLINEAR_DEFLECTION_DEG else 1.0
            else:
                cls = 1.0
            cands.append((cls, s))
        for s, half in self.line_devices.get(ln.id, []):
            if s_a + eps < s < s_b - eps:
                cands.append((0.0, float(s)))
                halves[float(s)] = float(half)
        # a leader's arrow pointing into a pipe's end (its fixture connection) ends that run there
        for i in range(1, len(ln.nodes) - 1):
            s = float(ln.cum[i])
            if ln.nodes[i] in getattr(self, "leader_end_nodes", ()) and s_a - eps <= s <= s_b + eps and (
                    abs(s - s_a) <= eps or abs(s - s_b) <= eps):
                cands.append((-1.0, s))
        # new work meeting existing work: the point of connection is where the line weight changes
        left_ex, right_ex = any(a.existing for _s, a in left), any(a.existing for _s, a in right)
        status = getattr(self, "edge_status", None)
        if left_ex != right_ex and status is not None:
            for i in range(1, len(ln.nodes) - 1):
                s = float(ln.cum[i])
                st0, st1 = int(status[ln.edges[i - 1]]), int(status[ln.edges[i]])
                if (s_a + eps < s < s_b - eps and st0 != st1 and (st0 == EXISTING_PEN) == left_ex
                        and (st1 == EXISTING_PEN) == right_ex):
                    cands.append((-1.0, s))
        mid = 0.5 * (s_a + s_b)
        if not cands:
            return mid, 0.0
        best_cls = min(c for c, _s in cands)
        pool = [s for c, s in cands if c == best_cls]
        if len(pool) == 1:
            return pool[0], halves.get(pool[0], 0.0)
        estimates = []
        if len(left) == 1:
            estimates.append(2.0 * s_a - start)
        if end is not None and len(right) == 1:
            estimates.append(2.0 * s_b - end)
        target = float(np.clip(np.mean(estimates), s_a, s_b)) if estimates else mid
        best = min(pool, key=lambda s: (abs(s - target), s))
        return best, halves.get(best, 0.0)

    def _deflection(self, ln: _Line, i: int) -> float:
        g = self.graph
        nd = ln.nodes[i]
        d1 = g.direction(ln.edges[i - 1], nd)
        d2 = g.direction(ln.edges[i], nd)
        return 180.0 - angle_deg(d1, d2)

    # --- run lookup at a node arm
    def _arm_run(self, e: int, nd: int) -> _Run:
        ln = self.lines[self.edge_line[e]]
        i = int(self.edge_idx[e])
        if ln.nodes[i] == nd and not (ln.closed and i == 0 and ln.nodes[i + 1] == nd):
            s, right = float(ln.cum[i]), True
        else:
            s, right = float(ln.cum[i + 1]), False
        return _run_at(ln.runs, s, right)

    def _branch_ends(self, ln: _Line) -> list[tuple[int, int]]:
        """(node, edge) ends of ``ln`` that stop on another line (degree >= 3)."""
        out = []
        if ln.closed:
            return out
        for e, nd in ((ln.edges[0], ln.nodes[0]), (ln.edges[-1], ln.nodes[-1])):
            if self._deg[nd] >= 3:
                out.append((nd, e))
        return out

    def _mains_at(self, nd: int, exclude_line: int) -> list[tuple[int, int]]:
        """(edge, line) of lines passing *through* node ``nd`` (paired arms)."""
        out = []
        for e in self.graph.adjacency()[nd]:
            li = int(self.edge_line[e])
            if li == exclude_line:
                continue
            if (e, nd) in self.partner:
                out.append((e, li))
        return out

    def _resolve_systems(self) -> None:
        verdict = self.verdicts
        for ln in self.lines:
            default = verdict[ln.group].system
            for r in ln.runs:
                if r.system is None and default:
                    r.system, r.sys_src = default, "style"
        changed = True
        while changed:
            changed = False
            for ln in self.lines:
                if all(r.system for r in ln.runs):
                    continue
                found = None
                at_ends: list[str] = []
                for nd, _e in self._branch_ends(ln):  # a branch takes the system of its main
                    for me, li in self._mains_at(nd, ln.id):
                        if self.lines[li].group != ln.group:
                            continue
                        mr = self._arm_run(me, nd)
                        if mr.system:
                            at_ends.append(mr.system)
                            break
                if at_ends:
                    # in plan, a pipe joining a drain to a vent is vent (waste never runs into a
                    # vent); a riser diagram's stack below a fixture arm drains, so not there
                    vent = "VENT" in at_ends and any(s != "VENT" and _FAMILY.get(s) == _FAMILY["VENT"] for s in at_ends)
                    if vent:
                        view = self._view_of(self.graph.nodes[ln.nodes[0]])
                        vent = view is None or view.kind != "riser"
                    found = ("VENT" if vent else at_ends[0], "main")
                if found is None:  # a main takes the system of its same-pen branches
                    votes: Counter = Counter()
                    for nd in ln.nodes[1:-1]:
                        if self._deg[nd] < 3:
                            continue
                        for e in self.graph.adjacency()[nd]:
                            li = int(self.edge_line[e])
                            if li == ln.id or self.lines[li].group != ln.group:
                                continue
                            br = self._arm_run(e, nd)
                            if br.system:
                                votes[br.system] += 1
                    if votes:
                        found = (votes.most_common(1)[0][0], "branch")
                if found:
                    for r in ln.runs:
                        if r.system is None:
                            r.system, r.sys_src = found
                            changed = True
        for ln in self.lines:
            for r in ln.runs:
                if r.system is None:
                    r.system, r.sys_src = "UNKNOWN", "unknown"

    def _resolve_existing(self) -> None:
        """New or existing for runs no label reaches, from the pen they are drawn in (see
        :meth:`_tally_pen_status`): a run drawn mostly in the existing-work weight is existing,
        one in the new-work weight is new even where it ties into an existing main (the point
        of connection). In a mixed weight a branch takes the status of the main it leaves, through
        connections in the same weight, until nothing changes. A stroke nothing identifies (no
        label, no system: a symbol's scrap at the main) takes the main's status whatever its weight."""
        status = getattr(self, "edge_status", None)
        cls = getattr(self, "style_class", None)
        pending: list[_Line] = []
        for ln in self.lines:
            if any(r.existing is not None for r in ln.runs):
                for r in ln.runs:
                    if r.existing is None:
                        r.existing = False
                continue
            verdict = self._pen_verdict(ln, ln.runs[0].s0, ln.runs[-1].s1) if status is not None else MIXED_PEN
            if verdict == EXISTING_PEN:
                for r in ln.runs:
                    r.existing = True
                    r.notes.append("existing: drawn in the existing-work line weight")
            elif verdict == NEW_PEN and all(r.system and r.system != "UNKNOWN" for r in ln.runs):
                for r in ln.runs:
                    r.existing = False
            else:
                pending.append(ln)
        for ln in pending:
            for r in ln.runs:
                r.existing = False
        changed = True
        while changed:
            changed = False
            for ln in pending:
                if ln.runs[0].existing:
                    continue
                unknown = all(not r.system or r.system == "UNKNOWN" for r in ln.runs)
                for nd, _e in self._branch_ends(ln):
                    for me, li in self._mains_at(nd, ln.id):
                        if cls is not None and cls[self.lines[li].group] != cls[ln.group] and not unknown:
                            continue  # another weight: new work tying in, or existing work beyond
                        if self._arm_run(me, nd).existing:
                            for r in ln.runs:
                                r.existing = True
                            changed = True
                            break
                    if ln.runs[0].existing:
                        break

    def _pen_spans(self, ln: _Line, s0: float, s1: float) -> list[tuple[float, float, int]]:
        """[(start, end, pen status)] along ``ln`` between arcs ``s0`` and ``s1``, consecutive
        edges of one status merged."""
        out: list[tuple[float, float, int]] = []
        status = getattr(self, "edge_status", None)
        for i, e in enumerate(ln.edges):
            a, b = max(float(ln.cum[i]), s0), min(float(ln.cum[i + 1]), s1)
            if b <= a:
                continue
            st = int(status[e]) if status is not None else MIXED_PEN
            if out and out[-1][2] == st:
                out[-1] = (out[-1][0], b, st)
            else:
                out.append((a, b, st))
        return out

    def _pen_verdict(self, ln: _Line, s0: float, s1: float) -> int:
        """EXISTING_PEN / NEW_PEN when most of ``ln`` between ``s0`` and ``s1`` is drawn in that
        status's weight, else MIXED_PEN."""
        total = max(s1 - s0, 1e-9)
        by: dict[int, float] = defaultdict(float)
        for a, b, st in self._pen_spans(ln, s0, s1):
            by[st] += b - a
        for st in (EXISTING_PEN, NEW_PEN):
            if by[st] > 0.5 * total:
                return st
        return MIXED_PEN

    # --- sizes of unlabeled lines
    def _resolve_sizes(self) -> None:
        """Sizes of runs no label reaches (see module docstring, step 5)."""
        todo = [ln for ln in self.lines if any(r.size is None for r in ln.runs)]
        if not todo:
            return
        info: dict[int, dict] = {}
        for ln in self.lines:
            sig = self._branch_signature(ln)
            if sig is not None:
                info[ln.id] = sig
        families = self._families(info)
        schedule = self._schedule_index()
        tags = self._fixture_tag_index()
        unresolved = {ln.id for ln in todo if ln.id in info}

        def set_size(ln: _Line, size: float, src: str, note: str) -> None:
            for r in ln.runs:
                if r.size is None:
                    r.size, r.size_src = size, src
                    r.notes.append(note)
            unresolved.discard(ln.id)

        def labeled_size(partner: tuple[int, int]) -> Optional[float]:
            r = self._end_run(*partner)
            return r.size if r.size_src in ("label", "line", "family", "schedule") else None

        # 1. identical labeled branch of the same system; 2. fixture connection schedule
        for li in sorted(unresolved):
            ln, sig = self.lines[li], info[li]
            sysc = ln.runs[0].system
            fam = [lj for lj in families.get(li, []) if self.lines[lj].runs[0].system == sysc]
            votes = Counter(self.lines[lj].runs[0].size for lj in fam if self.lines[lj].runs[0].size_src == "label")
            if votes:
                set_size(ln, votes.most_common(1)[0][0], "family", "size from an identical labeled branch")
                continue
            if schedule is not None and sig["kind"] == "branch":
                size, tag = self._schedule_size(schedule, sig["dead"], sysc, li)
                if size is not None:
                    set_size(ln, size, "schedule", f"size from the fixture connection schedule ({tag})")
        # 3. hot/cold partner with a known size at the same fixture
        for li in sorted(unresolved):
            ln = self.lines[li]
            for partner in self._fixture_partners(li, info):
                size = labeled_size(partner)
                if size is not None:
                    set_size(ln, size, "pair", "size of the matching hot/cold connection at the same fixture")
                    break
        # 4. typical connection size of the tagged fixture (never above the main)
        for li in sorted(unresolved):
            ln, sig = self.lines[li], info[li]
            sysc = ln.runs[0].system
            if sig["kind"] != "branch":
                continue
            hit = self._fixture_at(tags, sig["dead"], li)
            if hit is None:
                continue
            ftype, tag = hit
            size = _TYPICAL_CONNECTION.get(ftype, {}).get(sysc or "")
            main = self._main_size(li)
            if size is not None and (main is None or size <= main):
                set_size(ln, size, "typical", f"typical {tag} connection size (not labeled)")
        # 5. no larger than the pipe it branches from (smallest main of look-alike branches)
        for _ in range(4):  # branches of branches resolve over a few passes
            progress = False
            for li in sorted(unresolved):
                ln = self.lines[li]
                sysc = ln.runs[0].system
                fam = [lj for lj in families.get(li, []) if self.lines[lj].runs[0].system == sysc]
                own = self._main_size(li)
                if own is None:
                    continue
                mains = [m for m in (self._main_size(lj) for lj in fam) if m is not None]
                set_size(ln, min(mains + [own]), "main",
                         "size assumed (not labeled): no larger than the pipe it branches from")
                progress = True
            if not progress:
                break
        # hot and cold connections of one fixture are the same size
        for li, sig in info.items():
            r = self.lines[li].runs[0]
            if r.size_src != "main":
                continue
            for partner in self._fixture_partners(li, info):
                other = self._end_run(*partner)
                if other.size is not None and other.size < (r.size or 0.0):
                    r.size, r.size_src = other.size, "pair"
                    r.notes = ["size of the matching hot/cold connection at the same fixture"]
        for ln in self.lines:
            for r in ln.runs:
                if r.size is None:
                    r.size_src = "unknown"

    def _families(self, info: dict[int, dict], k_near: int = 16) -> dict[int, list[int]]:
        """Look-alike dead-end branches (same shape off their main), nearest ``k_near`` each.

        Shapes are bucketed by leg count, branch angle and log length; within a bucket
        (and its length neighbours) only the spatially nearest candidates are compared, so
        a sheet with thousands of identical branches stays linear."""
        buckets: dict[tuple[int, int, int], list[int]] = defaultdict(list)
        for li, sig in info.items():
            total = max(float(sig["lens"].sum()), 1e-6)
            buckets[(sig["kind"], len(sig["lens"]), int(round(sig["branch"] / 5.0)),
                     int(math.floor(math.log(total) / 0.06)))].append(li)
        families: dict[int, set[int]] = defaultdict(set)
        for (kind, n, ang, lb), members in buckets.items():
            pool = list(members)
            for dl in (-1, 1):
                pool += buckets.get((kind, n, ang, lb + dl), [])
            pts = np.array([info[li]["dead"] for li in pool])
            kd = cKDTree(pts)
            k = min(len(pool), k_near + 1)
            _d, idx = kd.query(np.array([info[li]["dead"] for li in members]), k=k)
            idx = np.asarray(idx).reshape(len(members), -1)
            for row, li in enumerate(members):
                for j in idx[row]:
                    lj = pool[int(j)]
                    if lj != li and lj not in families[li] and _same_shape(info[li], info[lj], self.tol):
                        families[li].add(lj)
                        families[lj].add(li)
        return {li: sorted(v) for li, v in families.items()}

    def _main_size(self, li: int) -> Optional[float]:
        ln = self.lines[li]
        for nd, _e in self._branch_ends(ln):
            for me, _l in self._mains_at(nd, li):
                mr = self._arm_run(me, nd)
                if mr.size is not None and mr.size_src in ("label", "line"):
                    return mr.size
        return None

    def _feet(self, p: Sequence[float], feet: float, text_mult: float) -> float:
        """A distance of ``feet`` real feet at ``p`` in page points (text heights on NTS views)."""
        v = self._view_of(p)
        ppf = v.scale.pts_per_ft if v is not None and v.scale is not None else None
        return feet * ppf if ppf else text_mult * self.tol.text

    def _end_run(self, li: int, nd: int) -> _Run:
        """The run of line ``li`` at its end node ``nd``."""
        ln = self.lines[li]
        return ln.runs[0] if nd == ln.nodes[0] else ln.runs[-1]

    def _fixture_partners(self, li: int, info: dict[int, dict]) -> list[tuple[int, int]]:
        """(line, end node) of the other domestic water system's pipes that dead-end at the
        same fixture as branch ``li`` (closest first)."""
        ln = self.lines[li]
        sysc = ln.runs[0].system
        other = {"CW": "HW", "HW": "CW"}.get(sysc or "")
        if other is None or li not in info or info[li]["kind"] != "branch":
            return []
        if not hasattr(self, "_dead_kd"):
            ends = []
            for lj, ln2 in enumerate(self.lines):
                if ln2.closed:
                    continue
                for nd, run in ((ln2.nodes[0], ln2.runs[0]), (ln2.nodes[-1], ln2.runs[-1])):
                    if self._deg[nd] == 1:
                        ends.append((lj, nd, run.system))
            self._dead_ends = ends
            self._dead_kd = cKDTree(self.graph.nodes[[nd for _l, nd, _s in ends]]) if ends else None
        if self._dead_kd is None:
            return []
        p = info[li]["dead"]
        out = []
        for i in self._dead_kd.query_ball_point(p, self._feet(p, 1.5, 3.0)):
            lj, nd, system = self._dead_ends[i]
            if lj != li and system == other:
                out.append((float(np.hypot(*(self.graph.nodes[nd] - p))), lj, nd))
        return [(lj, nd) for _d, lj, nd in sorted(out)]

    def _branch_signature(self, ln: _Line) -> Optional[dict]:
        """Shape of an unsplit line that leaves a main: a *branch* (tee -> dead end) or a
        *link* (junction -> junction, e.g. a vent connector between two pipes)."""
        if ln.closed or len(ln.runs) != 1:
            return None
        n0, n1 = ln.nodes[0], ln.nodes[-1]
        d0, d1 = self._deg[n0], self._deg[n1]
        if d0 >= 3 and d1 == 1:
            tee, rev, kind = n0, False, "branch"
        elif d1 >= 3 and d0 == 1:
            tee, rev, kind = n1, True, "branch"
        elif d0 >= 3 and d1 >= 3:
            tee, rev, kind = n0, False, "link"
        else:
            return None
        nodes = ln.nodes[::-1] if rev else ln.nodes
        pts = self.graph.nodes[nodes]
        vec = np.diff(pts, axis=0)
        lens = np.hypot(vec[:, 0], vec[:, 1])
        turns = [180.0 - angle_deg(-vec[i], vec[i + 1]) for i in range(len(vec) - 1)]
        mains = self._mains_at(tee, ln.id)
        branch_ang = 90.0
        if mains:  # angle of the first leg against the main it leaves
            md = self.graph.direction(mains[0][0], tee)
            branch_ang = angle_deg(md, vec[0])
            branch_ang = min(branch_ang, 180.0 - branch_ang)
        return {"lens": lens, "turns": turns, "branch": branch_ang, "dead": pts[-1], "tee": tee, "kind": kind}

    def _fixture_tag_index(self) -> Optional[tuple[cKDTree, list[tuple[str, str]]]]:
        """Fixture tags written on the sheet: (fixture type, tag) at the tag's centre."""
        known = dict(TAG_TO_FIXTURE)
        if self.legend is not None:
            for k, v in (self.legend.fixture_tags or {}).items():
                if v.fixture_type:
                    known[k.upper()] = v.fixture_type
        pts, items = [], []
        for t in self.page.texts:
            key = _tag_key(t.text)
            if not key:
                continue
            ftype = known.get(key) or known.get(key.split("-")[0])
            if ftype and ftype in _TYPICAL_CONNECTION:
                x0, y0, x1, y1 = t.bbox
                pts.append(((x0 + x1) / 2, (y0 + y1) / 2))
                items.append((ftype, key))
        if not pts:
            return None
        return cKDTree(np.array(pts)), items

    def _fixture_at(self, tags, p: np.ndarray, li: int) -> Optional[tuple[str, str]]:
        if tags is None:
            return None
        kd, items = tags
        d, i = kd.query(p, distance_upper_bound=self._feet(p, 3.5, 9.0))
        if not np.isfinite(d):
            return None
        return items[int(i)]

    def _schedule_index(self) -> Optional[tuple[cKDTree, list[tuple[str, dict]]]]:
        lg = self.legend
        if lg is None or not lg.fixture_tags:
            return None
        tags = {k.upper(): v for k, v in lg.fixture_tags.items() if v.connections}
        if not tags:
            return None
        pts, items = [], []
        for t in self.page.texts:
            key = _tag_key(t.text)
            if key in tags:
                x0, y0, x1, y1 = t.bbox
                pts.append(((x0 + x1) / 2, (y0 + y1) / 2))
                items.append((key, tags[key].connections))
        if not pts:
            return None
        return cKDTree(np.array(pts)), items

    def _schedule_size(self, sched, p: np.ndarray, system: Optional[str], li: int) -> tuple[Optional[float], str]:
        kd, items = sched
        d, i = kd.query(p, distance_upper_bound=self._feet(p, 3.5, 9.0))
        if not np.isfinite(d):
            return None, ""
        tag, conn = items[int(i)]
        val = conn.get(system or "")
        try:
            size = float(val) if val else None
        except (TypeError, ValueError):
            return None, ""
        main = self._main_size(li)
        if size is None or (main is not None and size > main):
            return None, ""
        return size, tag

    # ------------------------------------------------------------------ outputs
    def _view_of(self, p: Sequence[float]) -> Optional[View]:
        """The view a point belongs to: the first whose box contains it, else the first
        within 1 pt of it (a pipe end drawn on the frame line). View boxes can overlap by a
        few points (a riser diagram's box over the plan's), so the tolerance never takes a
        point from the view whose box holds it."""
        for v in self.views:
            x0, y0, x1, y1 = v.bbox
            if x0 <= p[0] <= x1 and y0 <= p[1] <= y1:
                return v
        for v in self.views:
            x0, y0, x1, y1 = v.bbox
            if x0 - 1 <= p[0] <= x1 + 1 and y0 - 1 <= p[1] <= y1 + 1:
                return v
        return None

    def _run_points(self, ln: _Line, r: _Run) -> list[tuple[float, float]]:
        g = self.graph
        eps = 1e-6
        pts = [self._point_at(ln, r.s0)]
        for i, e in enumerate(ln.edges):
            s_a, s_b = float(ln.cum[i]), float(ln.cum[i + 1])
            if s_b <= r.s0 + eps or s_a >= r.s1 - eps:
                continue
            arc = self.arc_of_line.get(int(g.edge_line[e]))
            if arc is not None and s_a >= r.s0 - eps and s_b <= r.s1 + eps:  # follow a filleted bend
                start = g.nodes[ln.nodes[i]]
                seq = arc if np.hypot(*(arc[0] - start)) <= np.hypot(*(arc[-1] - start)) else arc[::-1]
                pts.extend((float(x), float(y)) for x, y in seq[1:-1])
            if s_b < r.s1 - eps:
                pts.append(tuple(g.nodes[ln.nodes[i + 1]]))
        pts.append(self._point_at(ln, r.s1))
        # riser circle at a line end: the pipe really ends at the circle's centre
        if r.s0 <= 1e-6 and not ln.closed and ln.nodes[0] in self.risers:
            pts[0] = self.risers[ln.nodes[0]]
        if r.s1 >= ln.length - 1e-6 and not ln.closed and ln.nodes[-1] in self.risers:
            pts[-1] = self.risers[ln.nodes[-1]]
        return _simplify([(float(x), float(y)) for x, y in pts])

    def _point_at(self, ln: _Line, s: float) -> tuple[float, float]:
        g = self.graph
        i = int(np.clip(np.searchsorted(ln.cum, s, side="right") - 1, 0, len(ln.edges) - 1))
        p0, p1 = g.nodes[ln.nodes[i]], g.nodes[ln.nodes[i + 1]]
        L = ln.cum[i + 1] - ln.cum[i]
        f = 0.0 if L <= 0 else float(np.clip((s - ln.cum[i]) / L, 0.0, 1.0))
        return (float(p0[0] + (p1[0] - p0[0]) * f), float(p0[1] + (p1[1] - p0[1]) * f))

    def _emit_pipes(self) -> list[DetectedPipe]:
        out: list[DetectedPipe] = []
        style_keys = self.table.keys
        for ln in self.lines:
            if self.edge_noise[ln.edges[0]]:
                continue
            for r in ln.runs:
                if r.s1 - r.s0 <= 1e-6:
                    continue
                pts = self._run_points(ln, r)
                if len(pts) < 2:
                    continue
                if _poly_len(pts) < self.tol.min_len and self._isolated(ln, r):
                    continue
                mid = self._point_at(ln, 0.5 * (r.s0 + r.s1))
                pieces = self._split_at_reference(
                    pts, start_free=not ln.closed and r.s0 <= 1e-6 and self._deg[ln.nodes[0]] == 1,
                    end_free=not ln.closed and r.s1 >= ln.length - 1e-6 and self._deg[ln.nodes[-1]] == 1)
                if len(pieces) == 1:
                    pieces = [(pts, self._view_of(mid))]
                sys_c ={"label": 1.0, "line": 0.9, "style": 0.8, "main": 0.6, "branch": 0.55}.get(r.sys_src, 0.0)
                size_c = {"label": 1.0, "line": 0.9, "family": 0.6, "schedule": 0.7, "pair": 0.55, "typical": 0.45,
                          "main": 0.4}.get(r.size_src, 0.0)
                notes = list(r.notes)
                if r.sys_src == "main":
                    notes.append("system from the pipe it branches from")
                elif r.sys_src == "style":
                    notes.append("system from line style")
                elif r.sys_src == "unknown":
                    notes.append("system unknown")
                if r.size is None:
                    notes.append("size unknown")
                for piece, view in pieces:
                    out.append(DetectedPipe(
                        points=[(round(x, 3), round(y, 3)) for x, y in piece],
                        system=r.system or "UNKNOWN",
                        size_in=r.size,
                        size_label=size_label(r.size),
                        existing=bool(r.existing),
                        style=style_keys[ln.group] if 0 <= ln.group < len(style_keys) else None,
                        view_id=view.id if view is not None else None,
                        confidence=round(min(0.95, 0.25 + 0.45 * sys_c + 0.3 * size_c), 3),
                        label_ids=list(r.label_ids),
                        notes="; ".join(dict.fromkeys(notes)),
                    ))
        return out

    def _split_at_reference(self, pts: list[tuple[float, float]], start_free: bool = False,
                            end_free: bool = False) -> list[tuple[list[tuple[float, float]], Optional[View]]]:
        """A run drawn across the boundary of a reference-only view (an enlarged-plan
        callout) is cut exactly on the boundary: the part outside counts on this plan, the
        part inside is reference only. ``[(points, view)]`` in drawing order; one piece
        when the run stays on one side (its view is then decided by the caller).
        ``start_free`` / ``end_free``: the run's first / last point is a dead end."""
        boxes = [tuple(v.bbox) for v in self.views if getattr(v, "reference", None)]
        if not boxes or len(pts) < 2:
            return [(pts, None)]
        eps = 1e-6
        raw: list[list[tuple[float, float]]] = []
        cur = [pts[0]]
        for a, b in zip(pts[:-1], pts[1:]):
            ts = sorted({t for box in boxes for t in _rect_crossings(a, b, box) if eps < t < 1.0 - eps})
            for t in ts:
                p = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
                cur.append(p)
                raw.append(cur)
                cur = [p]
            cur.append(b)
        raw.append(cur)
        if len(raw) == 1:
            return [(pts, None)]
        # A run whose part inside the area hugs the area's edge is the callout outline itself
        # (traced as a line on a scan) or a pipe drawn along it, not pipe crossing into it:
        # it is not cut (one view for the whole run, as before).
        hug = max(4.5, 1.0 * self.tol.text)  # 4.5 pt: how closely a callout outline is located
        for piece in raw:
            v = self._view_of(_poly_point(piece, 0.5 * _poly_len(piece)))
            if v is None or not getattr(v, "reference", None):
                continue
            x0, y0, x1, y1 = v.bbox
            probe = piece + [_poly_point(piece, f * _poly_len(piece)) for f in (0.25, 0.5, 0.75)]
            if all(min(abs(p[0] - x0), abs(p[0] - x1), abs(p[1] - y0), abs(p[1] - y1)) <= hug for p in probe):
                return [(pts, None)]
        # a sliver shorter than this (a run grazing a corner) stays with its neighbour
        tiny = max(1.0, 0.25 * self.tol.text)
        merged: list[tuple[list[tuple[float, float]], Optional[View]]] = []
        for piece in raw:
            view = self._view_of(_poly_point(piece, 0.5 * _poly_len(piece)))
            if merged and (_poly_len(piece) < tiny or _same_view(merged[-1][1], view)):
                merged[-1] = (merged[-1][0] + piece[1:], merged[-1][1])
            elif merged and _poly_len(merged[-1][0]) < tiny:
                merged[-1] = (merged[-1][0] + piece[1:], view)
            else:
                merged.append((list(piece), view))
        # A free pipe end poking just past the boundary (the drafter overshot the callout
        # outline; the pipe goes on only on the enlarged plan) belongs to the pipe outside.
        for first in (True, False):
            if len(merged) < 2:
                break
            k, nb = (0, 1) if first else (len(merged) - 1, len(merged) - 2)
            piece, view = merged[k]
            free = start_free if first else end_free
            if not free or view is None or not getattr(view, "reference", None):
                continue
            end = piece[0] if first else piece[-1]
            if _poly_len(piece) >= self._feet(end, 1.0, 3.0):
                continue
            other = merged[nb][0]
            joined = piece + other[1:] if first else other + piece[1:]
            merged[nb] = (joined, merged[nb][1])
            merged.pop(k)
        return [(_simplify(p), v) for p, v in merged]

    def _isolated(self, ln: _Line, r: _Run) -> bool:
        if ln.closed:
            return False
        return (r.s0 <= 1e-6 and self._deg[ln.nodes[0]] == 1 and r.s1 >= ln.length - 1e-6
                and self._deg[ln.nodes[-1]] == 1)

    def _arm_reach(self, nd: int, e: int, limit: float) -> tuple[float, bool]:
        """Walk from ``nd`` along edge ``e`` through plain joints (degree 2) for up to
        ``limit``: (length walked, True when the walk stopped at a dead end)."""
        g = self.graph
        adj = g.adjacency()
        elen = self._elen
        total, cur, edge = 0.0, nd, e
        seen = {nd}
        while True:
            total += float(elen[edge])
            nxt = g.other(edge, cur)
            if total >= limit or nxt in seen:
                return total, False
            if self._deg[nxt] == 1:
                return total, True
            if self._deg[nxt] != 2:
                return total, False
            seen.add(nxt)
            edge = next(x for x in adj[nxt] if x != edge)
            cur = nxt

    def _turn_symbols(self) -> tuple[dict[int, tuple[str, np.ndarray, list[int]]], list[tuple[str, int, np.ndarray]]]:
        """Elbow-down / tee-down symbols drawn as an open "C" (a small arc sweeping half a
        turn or more) with the pipe running into its centre.

        At the centre the pipe turns vertical. Arms there that stop within one text height
        (a water hammer arrester's stub beyond the symbol, symbol strokes) are not pipe runs
        of their own: with one real arm the pipe turns down (``elbow_90``); with two straight
        through it is a tee with its outlet down. Returns ({node: (type, centre, real arms)},
        [(type, edge, centre)] for a pipe passing through the centre between nodes)."""
        g = self.graph
        h = self.tol.text
        nodes: dict[int, tuple[str, np.ndarray, list[int]]] = {}
        inner: list[tuple[str, int, np.ndarray]] = []
        arcs = getattr(self, "symbol_arcs", [])
        if not arcs or g.n_edges == 0:
            return nodes, inner
        self._elen = g.edge_length()
        adj = g.adjacency()
        kd = cKDTree(g.nodes)
        a, b = self._edge_arrays()
        for pts in _symbol_groups(arcs, TURN_GROUP_EM * h):
            c, r = _fit_circle(pts)
            if c is None or not (0.1 * h <= r <= 0.5 * h) or not _surrounds(pts, c, r):
                continue
            near = [nd for nd in kd.query_ball_point(c, 0.5 * r) if adj[nd] and not self.edge_noise[adj[nd][0]]]
            if near:
                nd = min(near, key=lambda n: float(np.hypot(*(g.nodes[n] - c))))
                # curved tubing leaving the symbol starts at the device below it (a trap
                # primer under an elbow down): not an arm of the fitting
                real = [e for e in adj[nd] if not self._is_stub(nd, e) and not self._is_tubing_arm(nd, e)]
                kind = _turn_kind([g.direction(e, nd) for e in real])
                if kind is not None:
                    nodes[nd] = (kind, c, real)
                continue
            cand = self.edge_tree.query(shapely.Point(*c), predicate="dwithin", distance=0.35 * r)
            for e in cand.tolist():
                if self.edge_noise[e]:
                    continue
                t = float(np.dot(c - a[e], b[e] - a[e]) / max(float(self._elen[e]) ** 2, 1e-12))
                if not (0.0 < t < 1.0):
                    continue
                # the two halves of the edge, measured from the centre
                L = float(self._elen[e])
                stub0 = self._is_stub_beyond(int(g.edges[e, 0]), e, t * L)
                stub1 = self._is_stub_beyond(int(g.edges[e, 1]), e, (1.0 - t) * L)
                if stub0 and stub1:
                    continue
                inner.append(("elbow_90" if (stub0 or stub1) else "tee", e, c))
                break
        return nodes, inner

    def _is_tubing_arm(self, nd: int, e: int) -> bool:
        """The arm leaving ``nd`` along ``e`` is curved dashed tubing: a dash link lies on it
        within the first dash and gap (through plain joints)."""
        tubing = getattr(self, "tubing_edge", None)
        if tubing is None or not tubing.any():
            return False
        g = self.graph
        adj = g.adjacency()
        lim = (DASH_MAX_EM + 1.0) * self.tol.text
        total, cur, edge, seen = 0.0, nd, e, {nd}
        while True:
            if tubing[edge]:
                return True
            total += float(self._elen[edge])
            nxt = g.other(edge, cur)
            if total >= lim or nxt in seen or self._deg[nxt] != 2:
                return False
            seen.add(nxt)
            edge = next(x for x in adj[nxt] if x != edge)
            cur = nxt

    def _inside_tubing(self, nd: int) -> bool:
        """``nd`` joins two edges of curved dashed tubing (a vertex of its curve, or two dashes
        snapped together across a tight gap): tubing bends, it has no fitting there."""
        tubing = getattr(self, "tubing_edge", None)
        if tubing is None or not tubing.any():
            return False
        es = self.graph.adjacency()[nd]
        return len(es) == 2 and bool(tubing[es[0]]) and bool(tubing[es[1]])

    def _tubing_ends_at_symbol(self, nd: int) -> bool:
        """Curved tubing ending on a symbol's strokes (a floor drain's grate bar): one tubing
        arm, every other arm a dead end within a text height. Tubing has no fitting there."""
        es = self.graph.adjacency()[nd]
        if len(es) < 2 or len(es) > 3:
            return False
        tub = [e for e in es if self._is_tubing_arm(nd, e)]
        return len(tub) == 1 and all(self._is_stub(nd, e) for e in es if e != tub[0])

    def _is_stub(self, nd: int, e: int) -> bool:
        """The arm leaving ``nd`` along ``e`` dead-ends within ``TURN_STUB_EM`` text heights."""
        lim = TURN_STUB_EM * self.tol.text
        reach, dead = self._arm_reach(nd, e, lim)
        return dead and reach < lim

    def _is_stub_beyond(self, start: int, e: int, part: float) -> bool:
        """From a point inside edge ``e``, ``part`` before its node ``start``: the pipe beyond
        that point (through ``start``, away from the rest of ``e``) dead-ends within
        ``TURN_STUB_EM`` text heights."""
        lim = TURN_STUB_EM * self.tol.text
        if self._deg[start] == 1:
            return part < lim
        if self._deg[start] != 2 or part >= lim:
            return False
        nxt = next(x for x in self.graph.adjacency()[start] if x != e)
        reach, dead = self._arm_reach(start, nxt, lim - part)
        return dead and part + reach < lim

    def _emit_fittings(self) -> list[DetectedFitting]:
        g = self.graph
        adj = g.adjacency()
        self._elen = g.edge_length()
        out: list[DetectedFitting] = []
        in_bend: set[int] = set()
        self.turns, turn_inner = self._turn_symbols()
        for path in self.bends:  # a filleted bend is ONE elbow, by its total turn
            in_bend.update(path)
            if self.edge_noise[adj[path[0]][0]]:
                continue
            a, b = path[0], path[-1]
            ea = next(e for e in adj[a] if g.other(e, a) != path[1])
            eb = next(e for e in adj[b] if g.other(e, b) != path[-2])
            defl = 180.0 - angle_deg(g.direction(ea, a), g.direction(eb, b))
            mid = path[len(path) // 2]
            p = g.nodes[mid]
            view = self._view_of(p)
            ra, rb = self._arm_run(ea, a), self._arm_run(eb, b)
            sizes = [r.size for r in (ra, rb) if r.size is not None]
            out.append(DetectedFitting(
                x=round(float(p[0]), 3), y=round(float(p[1]), 3), type=_elbow_type(defl),
                system=(ra.system or rb.system or "UNKNOWN"), size_in=max(sizes) if sizes else None,
                size2_in=min(sizes) if len(sizes) == 2 and sizes[0] != sizes[1] else None,
                angle=round(_screen_angle(g.direction(ea, a)), 1), view_id=view.id if view is not None else None,
                confidence=0.7, existing=bool(ra.existing) and bool(rb.existing)))
        chains, gentle = self._bend_chains(in_bend)
        for chain in chains:  # joints of one bend split by ticks or symbol scraps: one elbow
            fit = self._chain_elbow(chain)
            if fit is not None:  # (a jog that comes back in line is an offset: its own elbows)
                in_bend.update(chain)
                out.append(fit)
        in_bend |= gentle  # vertices of curved tubing: one run, no elbows
        for nd, es in enumerate(adj):
            if not es or self.edge_noise[es[0]] or nd in in_bend:
                continue
            p = g.nodes[nd]
            view = self._view_of(p)
            if nd in self.turns:  # an elbow-down / tee-down symbol at this node
                kind, c, real = self.turns[nd]
                out.append(self._turn_fitting(kind, c, [(g.direction(e, nd), self._arm_run(e, nd)) for e in real],
                                              view))
                continue
            if self._tubing_ends_at_symbol(nd) or self._inside_tubing(nd):
                continue
            es = self._without_symbol_stubs(nd, es)
            if len(es) == 4 and self._two_system_crossing(nd, es):
                continue  # two pipes crossing (one drawn broken under the other): no fitting
            arms = [(g.direction(e, nd), self._arm_run(e, nd)) for e in es]
            fit = self._classify_node(nd, arms, view)
            if fit is not None:
                out.append(fit)
        for kind, e, c in turn_inner:  # a pipe passing through a turn symbol between two nodes
            n0, n1 = int(g.edges[e, 0]), int(g.edges[e, 1])
            run = self._arm_run(e, n0)
            d = g.direction(e, n0)
            out.append(self._turn_fitting(kind, c, [(d, run), ((-d[0], -d[1]), run)], self._view_of(c)))
        # size changes in the middle of an edge (no drawn node between two labels)
        for ln in self.lines:
            if self.edge_noise[ln.edges[0]]:
                continue
            for k in range(1, len(ln.runs)):
                a, b = ln.runs[k - 1], ln.runs[k]
                if abs(a.s1 - b.s0) > 1e-6:
                    continue  # boundary at an inline device
                s = a.s1
                if np.min(np.abs(ln.cum - s)) <= 1e-6:
                    continue  # at a node: handled above
                if a.size is not None and b.size is not None and a.size != b.size:
                    pt = self._point_at(ln, s)
                    view = self._view_of(pt)
                    big, small = (a, b) if a.size > b.size else (b, a)
                    out.append(DetectedFitting(
                        x=round(pt[0], 3), y=round(pt[1], 3), type="reducer", system=big.system or "UNKNOWN",
                        size_in=big.size, size2_in=small.size, angle=None,
                        view_id=view.id if view is not None else None, confidence=0.5,
                        existing=bool(a.existing) and bool(b.existing)))
        out.sort(key=lambda f: (f.y, f.x, f.type))
        return out

    def _without_symbol_stubs(self, nd: int, es: list[int]) -> list[int]:
        """The arms of a junction without symbol strokes: a dead end shorter than a text
        height drawn with a pen none of the other arms has (a cleanout's bar, a plug) is
        not a pipe outlet of the fitting."""
        if len(es) < 3:
            return es
        if not hasattr(self, "_elen"):
            self._elen = self.graph.edge_length()
        grp = self.graph.edge_group
        stubs = [e for e in es if self._is_stub(nd, e)]
        keep = list(es)
        for e in stubs:
            others = {int(grp[x]) for x in keep if x != e and x not in stubs}
            if others and int(grp[e]) not in others and len(keep) > 2:
                keep.remove(e)
        return keep

    def _two_system_crossing(self, nd: int, es: list[int]) -> bool:
        """Four arms forming two straight lines, each traced as one line with one known
        system, the two systems different, one drawn through the point and the other broken
        around it: pipes crossing, not a cross fitting. Branches meeting a stack end to end
        from both sides, or of one system with the stack's, stay a cross."""
        g = self.graph
        dirs = [g.direction(e, nd) for e in es]
        pairs = None
        for j in (1, 2, 3):
            rest = [k for k in (1, 2, 3) if k != j]
            if _angle_nd(dirs[0], dirs[j]) >= STRAIGHT_DEG and _angle_nd(dirs[rest[0]], dirs[rest[1]]) >= STRAIGHT_DEG:
                pairs = ((0, j), tuple(rest))
                break
        if pairs is None:
            return False
        systems = []
        drawn = []
        for i, j in pairs:
            if self.edge_line[es[i]] != self.edge_line[es[j]]:
                return False  # one of the pairs is two pipes ending there
            ri, rj = self._arm_run(es[i], nd), self._arm_run(es[j], nd)
            if not ri.system or ri.system == "UNKNOWN" or ri.system != rj.system:
                return False
            systems.append(ri.system)
            drawn.append(self._drawn_through(nd, dirs[i]))
        # one pipe drawn through the point, the other broken around it (two branches that
        # meet the stack end to end are a cross)
        return systems[0] != systems[1] and drawn[0] != drawn[1]

    def _drawn_through(self, nd: int, d: tuple[float, float]) -> bool:
        """The pipe along direction ``d`` is drawn through node ``nd`` (the node lies inside
        one of its pieces as joined after gap bridging, not where two pieces end)."""
        if not hasattr(self, "_piece_tree"):
            pc, ln = self.pieces_geom, self.lines_geom
            xy = pc.xy(ln) if len(pc) else np.zeros((0, 4))
            self._piece_xy = xy
            self._piece_tree = shapely.STRtree(shapely.linestrings(xy.reshape(-1, 2, 2))) if len(xy) else None
        if self._piece_tree is None:
            return False
        p = self.graph.nodes[nd]
        snap = self.tol.snap
        for k in self._piece_tree.query(shapely.Point(*p), predicate="dwithin", distance=0.5 * snap):
            a, b = self._piece_xy[k, :2], self._piece_xy[k, 2:]
            v = b - a
            L = float(np.hypot(*v))
            if L < 1e-9 or abs(v[0] * d[1] - v[1] * d[0]) / L > math.sin(math.radians(10)):
                continue
            t = float(np.dot(p - a, v)) / L
            if snap < t < L - snap:
                return True
        return False

    def _bend_chains(self, done: set[int]) -> tuple[list[list[int]], set[int]]:
        """Bends drawn as several joints: (chains, gentle).

        * chains: plain bend nodes (two arms, turning) joined by edges shorter than
          ``SCRAP_EM`` text heights - one bend split by a joint tick or a symbol scrap;
        * gentle: bend nodes turning less than ``GENTLE_BEND_DEG`` whose next bend along the
          pipe (within three text heights) turns gently the same way, or inside a dash - the
          vertices of curved tubing drawn as a polyline (an offset turning back is fittings)."""
        g = self.graph
        h = self.tol.text
        adj = g.adjacency()
        elen = g.edge_length()
        turn: dict[int, float] = {}
        tubing_nodes: set[int] = set()
        for nd, es in enumerate(adj):
            if len(es) != 2 or nd in done or nd in getattr(self, "turns", {}) or self.edge_noise[es[0]] \
                    or self._tubing_ends_at_symbol(nd):
                continue
            if self._inside_tubing(nd):
                tubing_nodes.add(nd)  # a vertex of curved dashed tubing (however it turns): no elbow
                continue
            d0, d1 = g.direction(es[0], nd), g.direction(es[1], nd)
            defl = 180.0 - angle_deg(d0, d1)
            if defl >= COLLINEAR_DEFLECTION_DEG:
                turn[nd] = math.copysign(defl, d0[0] * d1[1] - d0[1] * d1[0])
        parent = {nd: nd for nd in turn}

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        gentle: set[int] = set(tubing_nodes)
        self._elen = elen
        for nd in turn:
            for e in adj[nd]:
                o = g.other(e, nd)
                if o in turn and elen[e] < SCRAP_EM * h:
                    parent[find(nd)] = find(o)
            if abs(turn[nd]) >= GENTLE_BEND_DEG:
                continue
            if all(self._is_stub(nd, e) for e in adj[nd]):
                gentle.add(nd)  # a slight bend inside one dash of a dashed curve
                continue
            for e in adj[nd]:  # the next bend along the pipe turns gently too
                cur, edge, walked = nd, e, 0.0
                while walked < 3.0 * SCRAP_EM * h:
                    walked += float(elen[edge])
                    nxt = g.other(edge, cur)
                    if nxt in turn:
                        # turning the same way: a curve; turning back within a text
                        # height: a wobble; turning back further on: an offset made of two
                        # real fittings (two 22-1/2 degree bends)
                        first = next(x for x in adj[nd] if x != e)
                        last = next(x for x in adj[nxt] if x != edge)
                        if abs(turn[nxt]) < GENTLE_BEND_DEG and (walked < SCRAP_EM * h or
                                _walk_turn(g, nd, first, e) * _walk_turn(g, nxt, edge, last) > 0):
                            gentle.update((nd, nxt))
                        break
                    if len(adj[nxt]) != 2:
                        break
                    edge = next(x for x in adj[nxt] if x != edge)
                    cur = nxt
        groups: dict[int, list[int]] = defaultdict(list)
        for nd in turn:
            groups[find(nd)].append(nd)
        chains = []
        for members in groups.values():
            if len(members) < 2 or any(m in gentle for m in members):
                continue
            chains.append(self._order_chain(members))
        return [c for c in chains if c], gentle

    def _order_chain(self, members: list[int]) -> list[int]:
        """The nodes of a simple chain of two-arm nodes, end to end ([] if not simple)."""
        g = self.graph
        adj = g.adjacency()
        mset = set(members)
        ends = [m for m in members if sum(1 for e in adj[m] if g.other(e, m) in mset) == 1]
        if len(ends) != 2:
            return []
        path, prev, cur = [ends[0]], -1, ends[0]
        while cur != ends[1]:
            nxt = [g.other(e, cur) for e in adj[cur] if g.other(e, cur) in mset and g.other(e, cur) != prev]
            if not nxt:
                return []
            prev, cur = cur, nxt[0]
            path.append(cur)
        return path if len(path) == len(members) else []

    def _chain_elbow(self, chain: list[int]) -> Optional[DetectedFitting]:
        """One elbow for a chain of joints, by the total turn between its two outer arms,
        at the corner where those arms' lines meet (or the chain's middle)."""
        g = self.graph
        adj = g.adjacency()
        a, b = chain[0], chain[-1]
        ea = next(e for e in adj[a] if g.other(e, a) != chain[1])
        eb = next(e for e in adj[b] if g.other(e, b) != chain[-2])
        da, db = g.direction(ea, a), g.direction(eb, b)
        defl = 180.0 - angle_deg(da, db)
        if defl < COLLINEAR_DEFLECTION_DEG:
            return None  # a jog that comes back in line: an offset, not one bend
        pa, pb = g.nodes[a], g.nodes[b]
        p = g.nodes[chain[len(chain) // 2]]
        den = da[0] * db[1] - da[1] * db[0]
        if abs(den) > 1e-6:
            w = pb - pa
            s_ = (w[0] * db[1] - w[1] * db[0]) / den
            q = pa + np.array(da) * s_
            if np.hypot(*(q - p)) <= SCRAP_EM * self.tol.text:
                p = q
        view = self._view_of(p)
        ra, rb = self._arm_run(ea, a), self._arm_run(eb, b)
        sizes = [r.size for r in (ra, rb) if r.size is not None]
        named = [r for r in (ra, rb) if r.system and r.system != "UNKNOWN"]
        system = max(named, key=lambda r: r.size or 0.0).system if named else (ra.system or rb.system)
        return DetectedFitting(
            x=round(float(p[0]), 3), y=round(float(p[1]), 3), type=_elbow_type(defl), system=system or "UNKNOWN",
            size_in=max(sizes) if sizes else None,
            size2_in=min(sizes) if len(sizes) == 2 and sizes[0] != sizes[1] else None,
            angle=round(_screen_angle(da), 1), view_id=view.id if view is not None else None,
            confidence=0.7, existing=bool(ra.existing) and bool(rb.existing))

    def _turn_fitting(self, kind: str, c: np.ndarray, arms: list[tuple[tuple[float, float], _Run]],
                      view: Optional[View]) -> DetectedFitting:
        """The fitting at a turn symbol's centre: ``elbow_90`` (one real arm) or ``tee``
        (two straight through; the outlet turns down)."""
        runs = [r for _d, r in arms]
        sizes = [r.size for r in runs if r.size is not None]
        named = [r for r in runs if r.system and r.system != "UNKNOWN"]
        system = (max(named, key=lambda r: r.size or 0.0).system if named else
                  (runs[0].system if runs else None))
        size = max(sizes) if sizes else None
        return DetectedFitting(
            x=round(float(c[0]), 3), y=round(float(c[1]), 3), type=kind, system=system or "UNKNOWN",
            size_in=size, size2_in=size if kind == "tee" else None,
            angle=round(_screen_angle(arms[0][0]), 1) if arms else None,
            view_id=view.id if view is not None else None,
            confidence=0.75 if len(sizes) == len(runs) else 0.6,
            existing=bool(runs) and all(bool(r.existing) for r in runs))

    def _classify_node(self, nd: int, arms: list[tuple[tuple[float, float], _Run]],
                       view: Optional[View]) -> Optional[DetectedFitting]:
        n = len(arms)
        p = self.graph.nodes[nd]
        vid = view.id if view is not None else None
        dirs = [a[0] for a in arms]
        runs = [a[1] for a in arms]
        if view is not None and view.kind == "riser":
            dirs3 = _iso_3d(dirs)
            if dirs3 is not None:
                dirs = dirs3
        sizes = [r.size for r in runs]
        known = [s for s in sizes if s is not None]
        existing = all(bool(r.existing) for r in runs)  # a fitting is existing only if every arm is

        def make(ftype: str, system: Optional[str], s1: Optional[float], s2: Optional[float], ang: Optional[float],
                 conf: float, at: Optional[Sequence[float]] = None) -> DetectedFitting:
            if s2 is not None and s1 is not None and abs(s2 - s1) < 1e-9 and ftype not in ("tee", "wye", "cross"):
                s2 = None
            q = p if at is None else at
            return DetectedFitting(x=round(float(q[0]), 3), y=round(float(q[1]), 3), type=ftype,
                                   system=system or "UNKNOWN", size_in=s1, size2_in=s2,
                                   angle=None if ang is None else round(ang, 1), view_id=vid,
                                   confidence=round(conf * (1.0 if len(known) == n else 0.8), 3), existing=existing)

        def best_system(rs: Sequence[_Run]) -> Optional[str]:
            cands = [r for r in rs if r.system and r.system != "UNKNOWN"]
            if not cands:
                return rs[0].system if rs else None
            return max(cands, key=lambda r: (r.size or 0.0)).system

        if n == 1:
            if nd in self.risers:  # the pipe turns vertical at the riser circle's centre
                return make("elbow_90", runs[0].system, sizes[0], None, _screen_angle(arms[0][0]), 0.75,
                            at=self.risers[nd])
            return None
        if n == 2:
            defl = 180.0 - _angle_nd(dirs[0], dirs[1])
            s1 = max(known) if known else None
            s2 = min(known) if len(known) == 2 and known[0] != known[1] else None
            if defl < COLLINEAR_DEFLECTION_DEG:
                if len(known) == 2 and known[0] != known[1]:
                    return make("reducer", best_system(runs), s1, s2, _screen_angle(arms[0][0]), 0.75)
                return None
            return make(_elbow_type(defl), best_system(runs), s1, s2, _screen_angle(arms[0][0]), 0.8)
        if n == 3:
            pair = None
            best_ang = 0.0
            for i in range(3):
                for j in range(i + 1, 3):
                    ang = _angle_nd(dirs[i], dirs[j])
                    if ang > best_ang:
                        best_ang, pair = ang, (i, j)
            assert pair is not None
            k = ({0, 1, 2} - set(pair)).pop()
            main = [runs[pair[0]], runs[pair[1]]]
            msizes = [s for s in (sizes[pair[0]], sizes[pair[1]]) if s is not None]
            main_size = max(msizes) if msizes else None
            if best_ang < 180.0 - ELBOW_TOL_DEG:
                return make("tee", best_system(main), main_size, sizes[k], _screen_angle(arms[k][0]), 0.35)
            b_ang = min(_angle_nd(dirs[k], dirs[pair[0]]), _angle_nd(dirs[k], dirs[pair[1]]))
            ftype = "wye" if abs(b_ang - 45.0) <= ELBOW_TOL_DEG else "tee"
            fit = make(ftype, best_system(main), main_size, sizes[k], _screen_angle(arms[k][0]), 0.85)
            if main_size is not None and sizes[k] is not None and sizes[k] > main_size:
                # a branch larger than the run it leaves: one of the labels is on the wrong pipe
                fit.meta = {**fit.meta, "size_check": "branch larger than run"}
                fit.confidence = round(fit.confidence * 0.6, 3)
            return fit
        conf = 0.8 if n == 4 else 0.3
        return make("cross", best_system(runs), max(known) if known else None, min(known) if known else None,
                    _screen_angle(arms[0][0]), conf)

    # ------------------------------------------------------------------ warnings
    def _final_warnings(self, pipes: list[DetectedPipe], attachments: list[_Attach]) -> None:
        if not pipes:
            self.warnings.append("No pipe linework recognized on this sheet. Set the pipe line styles in Line "
                                 "styles, or draw the pipes by hand.")
            return
        if not self.labels:
            self.warnings.append("No pipe labels were found, so systems come from line styles only and sizes "
                                 "are unknown.")
        no_size = sum(1 for p in pipes if p.size_in is None)
        if no_size:
            self.warnings.append(f"{no_size} pipe{'s have' if no_size != 1 else ' has'} no size. Review "
                                 f"{'them' if no_size != 1 else 'it'} and set the size.")
        no_sys = sum(1 for p in pipes if p.system == "UNKNOWN")
        if no_sys:
            self.warnings.append(f"{no_sys} pipe{'s have' if no_sys != 1 else ' has'} no system. "
                                 f"Review {'them' if no_sys != 1 else 'it'} and set the system.")
        assumed = sum(1 for ln in self.lines for r in ln.runs
                      if r.size_src in ("family", "schedule", "pair", "typical", "main"))
        if assumed:
            self.warnings.append(f"{assumed} unlabeled branch size{'s were' if assumed != 1 else ' was'} taken "
                                 f"from similar branches or the main. Check "
                                 f"{'them' if assumed != 1 else 'it'} on the drawing.")
        if self.unmatched_labels:
            n = self.unmatched_labels
            self.warnings.append(f"{n} pipe label{'s' if n != 1 else ''} couldn’t be matched to a pipe. "
                                 f"Check {'them' if n != 1 else 'it'} on the drawing.")
            self._unclassified_pen_hints()

    def _unclassified_pen_hints(self) -> None:
        """Unmatched labels sitting on a pen that is not classified as pipe (e.g. a dash-dot
        HWR line labeled once, no legend): describe the pen in plain words so the estimator can
        set it in Line styles."""
        by_pen: dict[int, Counter] = defaultdict(Counter)
        for i in self.unmatched_ids:
            si = getattr(self, "label_pen", {}).get(i)
            if si is None or self.verdicts[si].is_pipe or self.verdicts[si].source == "override":
                continue
            by_pen[si][self.labels_in[i].system or ""] += 1
        for si, systems in sorted(by_pen.items()):
            st = self.page.styles.get(self.table.keys[si])
            if st is None:
                continue
            n = sum(systems.values())
            names = [SYSTEMS[c].name if c in SYSTEMS else c for c, _n in systems.most_common() if c]
            named = f" ({', '.join(names)})" if names else ""
            pen = f"a {describe_pen(st.width, st.dashes, st.color)}" + (
                f" on the CAD layer “{st.layer}”" if st.layer else "")
            self.warnings.append(
                f"{n} label{'s' if n != 1 else ''}{named} {'are' if n != 1 else 'is'} on a line that "
                f"wasn’t read as pipe ({pen}). If it’s pipe, set that line style in Line styles.")


# ============================================================================ gap judge

class _GapJudge:
    """Decides whether a collinear gap between two pieces of one pen is part of the pipe."""

    def __init__(self, det: _Detector, lines, pieces0) -> None:
        self.det = det
        self.tol = det.tol
        self.lines = lines
        self.pieces = pieces0
        xy = pieces0.xy(lines)
        self.pxy = xy
        self.ptree = shapely.STRtree(shapely.linestrings(xy.reshape(-1, 2, 2))) if len(xy) else None
        d = xy[:, 2:] - xy[:, :2]
        L = np.hypot(d[:, 0], d[:, 1])
        self.plen = L
        self.pu = np.divide(d, L[:, None], out=np.zeros_like(d), where=L[:, None] > 0)
        # evidence points: text centres and non-pipe stroke midpoints
        texts = [t.bbox for t in det.page.texts]
        self.text_pts = np.array([((b[0] + b[2]) / 2, (b[1] + b[3]) / 2) for b in texts]) if texts else np.zeros((0, 2))
        self.text_kd = cKDTree(self.text_pts) if len(self.text_pts) else None
        t = det.table
        other = ~det.pipe_seg
        mids = (t.xy[other, :2] + t.xy[other, 2:]) / 2.0
        self.other_kd = cKDTree(mids) if len(mids) else None
        self.other_pts = mids
        self.piece_sys = self._piece_label_systems()

    def _piece_label_systems(self) -> dict[int, set[str]]:
        det = self.det
        out: dict[int, set[str]] = {}
        if self.ptree is None:
            return out
        a, b = self.pxy[:, :2], self.pxy[:, 2:]
        for lb in det.labels:
            if not lb.systems:
                continue
            h = lb.size
            x0, y0, x1, y1 = lb.lab.bbox
            cand = self.ptree.query(shapely.box(x0 - 2 * h, y0 - 2 * h, x1 + 2 * h, y1 + 2 * h))
            best = det._parallel_best(lb, a, b, cand)
            if best and best[0][2] <= 1.1 * h:
                out.setdefault(best[0][1], set()).update(lb.systems)
        return out

    def __call__(self, gap: Gap) -> Optional[str]:
        tol = self.tol
        g = gap.length
        if g <= tol.join:
            return "touch"
        a, b, u = np.array(gap.a), np.array(gap.b), np.array(gap.u)
        mid = 0.5 * (a + b)
        # two scraps (both shorter than a text height) are joined across more than a dash
        # gap only around an inline label: ticks and symbol strokes of neighbouring fittings
        # line up (proven dash patterns are joined before this, see ``bridge_dash_runs``)
        if g > tol.dash_gap and self.plen[gap.before] < SCRAP_EM * tol.text \
                and self.plen[gap.after] < SCRAP_EM * tol.text:
            return "label" if self._label_in_gap(a, u, g) else None
        # 1. a pipe crossing the gap: junction (refuse) or crossing break
        crossing = False
        if self.ptree is not None and g > 0.1:
            seg = shapely.LineString([a + u * 0.05, b - u * 0.05])
            for j in self.ptree.query(seg, predicate="intersects"):
                if self.pieces.line[j] == gap.line:
                    continue
                if abs(self.pu[j, 0] * u[1] - self.pu[j, 1] * u[0]) < math.sin(math.radians(15)):
                    continue
                pa, pb = self.pxy[j, :2], self.pxy[j, 2:]
                on_a, on_b = _point_seg_dist(a, pa, pb) <= tol.snap, _point_seg_dist(b, pa, pb) <= tol.snap
                # (drawn pens on plan views only: a traced scan's pens are ink classes, and an
                # isometric riser diagram crosses lines in its own ways)
                view = self.det._view_of(mid)
                other_pen = self.lines.group[self.pieces.line[j]] != self.lines.group[gap.line] \
                    and not self.det.settings.traced and (view is None or view.kind != "riser")
                if on_a and on_b and other_pen and self._narrow_break(gap, j):
                    return "crossing"  # broken tight around a pipe of another pen
                if on_a != on_b and other_pen and self._label_in_gap(a, u, g):
                    return "label"  # broken for its label right beside such a crossing
                if on_a or on_b:
                    return None  # it ends ON that pipe: branches, not one pipe
                crossing = True
        # 2. two pieces annotated with different systems are different pipes
        sa, sb = self.piece_sys.get(gap.before), self.piece_sys.get(gap.after)
        if sa and sb and not (sa & sb):
            return None
        # 3. an inline pipe label written in the gap; a crossing break
        if self._label_in_gap(a, u, g):
            return "label"
        if crossing:
            return "crossing" if g <= tol.cross_gap else None
        # 4. a pipe trimmed where it passes under a wall: a short gap crossed only by a pair
        # of parallel non-pipe lines (the wall's faces, or a filled poche's outline)
        if g <= min(tol.bridge, 1.5 * tol.text) and self._wall_in_gap(a, b, u):
            return "wall"
        # 5. exploded dashes / sloppy joints; an inline device (valve symbol, text) in the gap
        if g <= tol.dash_gap:
            return "dash"
        if g <= tol.bridge and self._evidence(a, u, g, mid):
            return "symbol"
        return None

    def _narrow_break(self, gap: Gap, j: int) -> bool:
        """A line broken tight around another pipe ``j`` of another pen (both ends within a
        snap of it): a crossing, not two branches meeting it, when ``j`` passes through the
        middle of the gap with a clear space on each side (branches are drawn to the main's
        centre line). The caller checks the pens: with one pen for every system the two cannot
        be told apart from the linework alone (a symbol's stroke beside the crossing becomes a
        branch), so such breaks stay junctions, which the two-system crossing rule types."""
        pa, pb = self.pxy[j, :2], self.pxy[j, 2:]
        d = pb - pa
        L = float(np.hypot(*d))
        if L < 1e-9:
            return False
        n = np.array([-d[1], d[0]]) / L
        da, db = float((np.array(gap.a) - pa) @ n), float((np.array(gap.b) - pa) @ n)
        clear = NARROW_BREAK_CLEAR_EM * self.tol.text
        return da * db < 0 and min(abs(da), abs(db)) >= clear and abs(abs(da) - abs(db)) <= 0.35 * max(abs(da), abs(db))

    def _wall_in_gap(self, a: np.ndarray, b: np.ndarray, u: np.ndarray) -> bool:
        """At least two parallel non-pipe straight strokes (stroked or fill outlines) cross
        the gap ``a``-``b`` at a wall-like angle, at distinct positions."""
        if not hasattr(self, "_wall_tree"):
            det = self.det
            t = det.table
            rows = [t.xy[~det.pipe_seg & ~t.curve]]
            fills = [(sg.x1, sg.y1, sg.x2, sg.y2) for sg in det.page.segments
                     if sg.style.startswith("fill|") and not sg.curve]
            if fills:
                rows.append(np.asarray(fills, dtype=float).reshape(-1, 4))
            self._wall_xy = np.vstack(rows) if rows else np.zeros((0, 4))
            self._wall_tree = (shapely.STRtree(shapely.linestrings(self._wall_xy.reshape(-1, 2, 2)))
                               if len(self._wall_xy) else None)
        if self._wall_tree is None:
            return False
        gap = shapely.LineString([a, b])
        hits: list[tuple[np.ndarray, float]] = []  # (direction, position along the gap)
        for j in self._wall_tree.query(gap, predicate="intersects"):
            x1, y1, x2, y2 = self._wall_xy[j]
            d = np.array([x2 - x1, y2 - y1])
            L = float(np.hypot(*d))
            if L < 1e-6:
                continue
            d /= L
            if abs(d[0] * u[1] - d[1] * u[0]) < math.sin(math.radians(30)):
                continue  # runs along the pipe: not a wall face across it
            # where the stroke crosses the gap's line
            denom = u[0] * d[1] - u[1] * d[0]
            w = np.array([x1, y1]) - a
            s_ = (w[0] * d[1] - w[1] * d[0]) / denom
            hits.append((d, float(s_)))
        for i in range(len(hits)):
            for j in range(i + 1, len(hits)):
                (d1, s1), (d2, s2) = hits[i], hits[j]
                if abs(d1[0] * d2[1] - d1[1] * d2[0]) <= 0.1 and abs(s1 - s2) >= 0.5:
                    return True
        return False

    def _label_in_gap(self, a: np.ndarray, u: np.ndarray, g: float) -> bool:
        det = self.det
        if det.label_kd is None:
            return False
        mid = a + u * (g / 2)
        for i in det.label_kd.query_ball_point(mid, g / 2 + det.max_half + self.tol.text):
            lb = det.labels[i]
            if abs(lb.u[0] * u[1] - lb.u[1] * u[0]) > PARALLEL_SIN:
                continue
            rel = lb.c - a
            t = rel[0] * u[0] + rel[1] * u[1]
            perp = abs(rel[0] * u[1] - rel[1] * u[0])
            if perp <= 0.8 * lb.size and -0.3 * lb.size <= t <= g + 0.3 * lb.size \
                    and g <= 2.0 * lb.half + 4.5 * lb.size:
                return True
        return False

    def _evidence(self, a: np.ndarray, u: np.ndarray, g: float, mid: np.ndarray) -> bool:
        h = self.tol.text
        for kd, pts, lim in ((self.text_kd, self.text_pts, 0.9 * h), (self.other_kd, self.other_pts, 1.2 * h)):
            if kd is None:
                continue
            for i in kd.query_ball_point(mid, g / 2 + lim):
                rel = pts[i] - a
                t = rel[0] * u[0] + rel[1] * u[1]
                if 0.0 <= t <= g and abs(rel[0] * u[1] - rel[1] * u[0]) <= lim:
                    return True
        return False


# ============================================================================ helpers

def _linetype_name(dashes: str) -> str:
    """"solid" or "dashed", as the Line styles panel says (frontend lineStyles.ts)."""
    return "dashed" if (dashes or "").strip() else "solid"


def _weight_name(width: float) -> str:
    """Plain words for a pen width in points (warnings avoid "0.50 pt"); the Line styles
    panel's cut-offs (frontend lineStyles.ts ``weightName``)."""
    if not math.isfinite(width) or width <= 0:
        return "thin"
    return "fine" if width < 0.35 else "thin" if width < 0.65 else "medium" if width < 1.1 else "heavy"


def _color_name(color: str) -> str:
    """Plain color name for a pen color ("#7a7a7a" -> "gray"); "" for black or unknown. The
    Line styles panel's words and cut-offs (frontend lineStyles.ts ``colorName``)."""
    c = (color or "").strip().lstrip("#")
    if len(c) != 6:
        return ""
    try:
        r, g, b = (int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except ValueError:
        return ""
    hi, lo = max(r, g, b), min(r, g, b)
    light, d = (hi + lo) / 2, hi - lo
    if d < 0.12:
        return "" if light < 0.2 else "light gray" if light > 0.8 else "gray"
    if hi == r:
        h = (g - b) / d  # within [-1, 1], so the panel's "% 6" changes nothing
    elif hi == g:
        h = (b - r) / d + 2
    else:
        h = (r - g) / d + 4
    hue = (h * 60 + 360) % 360
    if hue < 15 or hue >= 340:
        return "red"
    if hue < 45:
        return "brown" if light < 0.35 else "orange"
    if hue < 70:
        return "olive" if light < 0.35 else "yellow"
    for limit, name in ((160, "green"), (200, "teal"), (255, "blue"), (290, "purple")):
        if hue < limit:
            return name
    return "magenta"


def describe_pen(width: float, dashes: str, color: str) -> str:
    """"thin dashed gray line": the Line styles panel's name for a pen (``describeLineStyle``
    in frontend lineStyles.ts), lower case to sit in a sentence."""
    color_word = _color_name(color)
    return f"{_weight_name(width)} {_linetype_name(dashes)}{' ' + color_word if color_word else ''} line"


def _tag_key(text: str) -> str:
    """'(WC)', 'wc-1 ' -> 'WC', 'WC-1'; '' for anything that cannot be a fixture tag."""
    t = text.strip().strip("()[]{}").strip().upper()
    if not t or len(t) > 8 or not t[0].isalpha() or any(c.isspace() for c in t):
        return ""
    return t


def _conflict(group: list[_Attach], at: _Attach) -> bool:
    for o in group:
        if o.size is not None and at.size is not None and o.size != at.size:
            return True
        if o.system and at.system and o.system != at.system:
            return True
        if o.existing != at.existing:
            return True
    return False


def _run_at(runs: list[_Run], s: float, right: bool) -> _Run:
    """The run covering arc position ``s`` on the side ``right`` (towards larger s) or left."""
    for r in runs:
        if right and r.s0 - 1e-6 <= s < r.s1 - 1e-6:
            return r
        if not right and r.s0 + 1e-6 < s <= r.s1 + 1e-6:
            return r
    return min(runs, key=lambda r: max(r.s0 - s, s - r.s1, 0.0))


def _point_seg_dist(p: np.ndarray, a: np.ndarray, b: np.ndarray) -> float:
    d = b - a
    L2 = float(d[0] * d[0] + d[1] * d[1])
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, float(((p[0] - a[0]) * d[0] + (p[1] - a[1]) * d[1]) / L2)))
    return math.hypot(p[0] - (a[0] + t * d[0]), p[1] - (a[1] + t * d[1]))


def _project(p: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    d = b - a
    L2 = float(d[0] * d[0] + d[1] * d[1])
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, float(((p[0] - a[0]) * d[0] + (p[1] - a[1]) * d[1]) / L2)))
    return a + d * t


def _parallel_offset(a1: np.ndarray, b1: np.ndarray, a2: np.ndarray, b2: np.ndarray) -> float:
    d = b1 - a1
    L = math.hypot(d[0], d[1])
    if L == 0:
        return 0.0
    m = 0.5 * (a2 + b2) - a1
    return abs(m[0] * d[1] - m[1] * d[0]) / L


#: Joint ticks (see ``_Detector._joint_ticks``): shorter than this many text heights, drawn
#: across a pipe stroke at least ``TICK_PIPE_MIN_EM`` times the tick's length at this angle
#: or more, the pipe passing through the tick with at least ``TICK_MIN_SIDE`` of the tick on
#: each side.
TICK_MAX_EM = 0.6
TICK_PIPE_MIN_EM = 1.5
TICK_MIN_ANGLE_DEG = 60.0
TICK_MIN_SIDE = 0.2
#: A mark beside a pipe whose nearest point stays this many text heights off it does not
#: touch it (see ``_Detector._flag_marks``).
MARK_TOUCH_EM = 0.1
#: Neighbouring bend vertices each turning less than this (degrees) are a curve (flexible
#: tubing drawn as a polyline): no elbows.
GENTLE_BEND_DEG = 25.0
#: Two collinear pieces both shorter than this many text heights are never bridged.
SCRAP_EM = 1.0
#: A line broken around a crossing pipe leaves at least this clear space (text heights) on
#: each side of it; branches drawn to a main's centre line stop closer (see ``_narrow_break``).
NARROW_BREAK_CLEAR_EM = 0.08
#: A turn symbol (elbow down / tee down: an open "C", or a circle drawn as two brackets)
#: surrounds its centre: no angular gap this large; its arcs lie within ``TURN_GROUP_EM``.
TURN_MAX_GAP_DEG = 180.0
TURN_GROUP_EM = 0.4
#: A flattened small curve is made of strokes shorter than this many text heights.
FLAT_ARC_SEG_EM = 0.2
#: An arm at a turn symbol that dead-ends within this many text heights (an arrester's stub
#: beyond the symbol, a symbol stroke) is not a pipe run of its own.
TURN_STUB_EM = 1.0
#: An open arc of a piping pen smaller than this many text heights is a symbol (an elbow-down
#: "C", a P-trap, a fixture's curve), never a pipe bend, unless it is a tangent fillet.
SYMBOL_ARC_EM = 1.0
#: A fillet turns at most this much; a "C" turn symbol sweeps 180 degrees or more.
FILLET_MAX_SWEEP_DEG = 100.0


def _walk_turn(g: PipeGraph, nd: int, came: int, goes: int) -> float:
    """Signed turn at ``nd`` walking in along edge ``came`` and out along ``goes`` (the sign
    says left or right, the same for every node of one walk)."""
    a = g.direction(came, nd)
    b = g.direction(goes, nd)
    return -a[0] * b[1] + a[1] * b[0]


def arc_sweep(pts: np.ndarray) -> float:
    """Total turn (degrees, unsigned) along a flattened arc."""
    v = np.diff(pts, axis=0)
    v = v[np.hypot(v[:, 0], v[:, 1]) > 1e-9]
    if len(v) < 2:
        return 0.0
    ang = np.degrees(np.arctan2(v[:, 1], v[:, 0]))
    turn = (np.diff(ang) + 180.0) % 360.0 - 180.0
    return float(abs(turn.sum()))


def _fit_circle(pts: np.ndarray) -> tuple[Optional[np.ndarray], float]:
    """Least-squares circle through the points of an arc: (centre, radius)."""
    if len(pts) < 3:
        return None, 0.0
    x, y = pts[:, 0], pts[:, 1]
    A = np.stack([x, y, np.ones_like(x)], axis=1)
    sol, *_ = np.linalg.lstsq(A, x * x + y * y, rcond=None)
    cx, cy = sol[0] / 2.0, sol[1] / 2.0
    r2 = sol[2] + cx * cx + cy * cy
    if not np.isfinite(r2) or r2 <= 0:
        return None, 0.0
    return np.array([cx, cy]), float(math.sqrt(r2))


def _ring_parts(arcs: Sequence[np.ndarray], h: float) -> list[bool]:
    """Per arc: both its ends meet ends of the other arcs (a small circle drawn in pieces,
    such as a fan's rings: a closed figure, left to the closed-figure rules)."""
    if len(arcs) < 2:
        return [False] * len(arcs)
    ends = np.vstack([np.vstack([p[0], p[-1]]) for p in arcs])
    owner = np.repeat(np.arange(len(arcs)), 2)
    kd = cKDTree(ends)
    out = []
    for i in range(len(arcs)):
        ok = True
        for k in (2 * i, 2 * i + 1):
            hits = [j for j in kd.query_ball_point(ends[k], 0.05 * h) if owner[j] != i]
            ok = ok and bool(hits)
        out.append(ok)
    return out


def _symbol_groups(arcs: Sequence[np.ndarray], reach: float) -> list[np.ndarray]:
    """Symbol arcs whose boxes lie within ``reach`` of each other, as one point set each
    (the two halves of a circle drawn as a pair of brackets)."""
    n = len(arcs)
    boxes = np.array([(p[:, 0].min(), p[:, 1].min(), p[:, 0].max(), p[:, 1].max()) for p in arcs])
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    tree = shapely.STRtree(shapely.box(*boxes.T))
    qi, qj = tree.query(shapely.box(*(boxes + np.array([-reach, -reach, reach, reach])).T), predicate="intersects")
    for i, j in zip(qi.tolist(), qj.tolist()):
        if i != j:
            parent[find(i)] = find(j)
    groups: dict[int, list[np.ndarray]] = defaultdict(list)
    for i in range(n):
        groups[find(i)].append(arcs[i])
    return [np.vstack(g) for g in groups.values()]


def _surrounds(pts: np.ndarray, c: np.ndarray, r: float) -> bool:
    """The points lie on the circle (c, r) and around it: no angular gap of half a turn or
    more (an open "C", or two brackets facing each other; not a single shallow hook)."""
    d = np.hypot(pts[:, 0] - c[0], pts[:, 1] - c[1])
    if np.any(np.abs(d - r) > 0.35 * r):
        return False
    ang = np.sort(np.arctan2(pts[:, 1] - c[1], pts[:, 0] - c[0]))
    gaps = np.diff(np.r_[ang, ang[0] + 2 * math.pi])
    return float(gaps.max()) < math.radians(TURN_MAX_GAP_DEG)


def _turn_kind(dirs: Sequence[tuple[float, float]]) -> Optional[str]:
    """One real arm at a turn symbol: the pipe turns down; two straight through: a tee."""
    if len(dirs) == 1:
        return "elbow_90"
    if len(dirs) == 2 and _angle_nd(dirs[0], dirs[1]) >= STRAIGHT_DEG:
        return "tee"
    return None


def _symbol_arc(pts: np.ndarray, h: float, end_kd: Optional[cKDTree]) -> bool:
    """A small open arc (under ``SYMBOL_ARC_EM`` text heights across) is drawn symbol work,
    not a pipe bend, unless it is a tangent fillet: a gentle turn whose two ends both meet
    the end of a straight stroke of a piping pen."""
    if max(float(np.ptp(pts[:, 0])), float(np.ptp(pts[:, 1]))) >= SYMBOL_ARC_EM * h:
        return False
    if arc_sweep(pts) <= FILLET_MAX_SWEEP_DEG and end_kd is not None:
        tol = 0.05 * h
        if end_kd.query(pts[0])[0] <= tol and end_kd.query(pts[-1])[0] <= tol:
            return False
    return True


def _elbow_type(deflection: float) -> str:
    if abs(deflection - 90.0) <= ELBOW_TOL_DEG:
        return "elbow_90"
    if abs(deflection - 45.0) <= ELBOW_TOL_DEG:
        return "elbow_45"
    return "elbow_other"


def _angle_nd(u: Sequence[float], v: Sequence[float]) -> float:
    a = np.asarray(u, dtype=float)
    b = np.asarray(v, dtype=float)
    na, nb = np.linalg.norm(a), np.linalg.norm(b)
    if na == 0 or nb == 0:
        return 0.0
    return math.degrees(math.acos(float(np.clip(a.dot(b) / (na * nb), -1.0, 1.0))))


def _iso_3d(dirs: Sequence[tuple[float, float]]) -> Optional[list[np.ndarray]]:
    """Map screen directions of an isometric view to 3-D axis vectors (None if any arm is
    not along an iso axis)."""
    out = []
    for d in dirs:
        v = np.asarray(d, dtype=float)
        dots = _ISO_AXES @ v
        k = int(np.argmax(np.abs(dots)))
        if abs(dots[k]) < math.cos(math.radians(7.0)):
            return None
        e = np.zeros(3)
        e[k] = 1.0 if dots[k] > 0 else -1.0
        out.append(e)
    return out


def _screen_angle(d: Sequence[float]) -> float:
    return math.degrees(math.atan2(-d[1], d[0]))


def _simplify(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Drop duplicate and collinear interior vertices."""
    out: list[tuple[float, float]] = []
    for p in pts:
        if out and math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) < 1e-6:
            continue
        out.append(p)
    i = 1
    while 0 < i < len(out) - 1:
        a, b, c = out[i - 1], out[i], out[i + 1]
        if 180.0 - angle_deg((a[0] - b[0], a[1] - b[1]), (c[0] - b[0], c[1] - b[1])) < 1.5:
            out.pop(i)
        else:
            i += 1
    return out


def _poly_len(pts: Sequence[tuple[float, float]]) -> float:
    return sum(math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]) for i in range(len(pts) - 1))


def _poly_point(pts: Sequence[tuple[float, float]], s: float) -> tuple[float, float]:
    """The point ``s`` along a polyline (clamped to its ends)."""
    for a, b in zip(pts[:-1], pts[1:]):
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        if s <= L and L > 0:
            f = s / L
            return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
        s -= L
    return (float(pts[-1][0]), float(pts[-1][1]))


def _rect_crossings(a: Sequence[float], b: Sequence[float], box: Sequence[float]) -> list[float]:
    """Parameters ``t`` in [0, 1] where segment a-b crosses an edge of the axis-aligned box
    (a segment running along an edge does not cross it)."""
    x0, y0, x1, y1 = box
    dx, dy = b[0] - a[0], b[1] - a[1]
    out = []
    if abs(dx) > 1e-9:
        for x in (x0, x1):
            t = (x - a[0]) / dx
            if 0.0 <= t <= 1.0 and y0 <= a[1] + dy * t <= y1:
                out.append(t)
    if abs(dy) > 1e-9:
        for y in (y0, y1):
            t = (y - a[1]) / dy
            if 0.0 <= t <= 1.0 and x0 <= a[0] + dx * t <= x1:
                out.append(t)
    return out


def _same_view(a: Optional[View], b: Optional[View]) -> bool:
    return (a.id if a is not None else None) == (b.id if b is not None else None)


def _same_shape(a: dict, b: dict, tol: Tolerances) -> bool:
    la, lb = a["lens"], b["lens"]
    if len(la) != len(lb):
        return False
    if np.any(np.abs(la - lb) > np.maximum(0.08 * np.maximum(la, lb), 0.4 * tol.text)):
        return False
    if any(abs(x - y) > 5.0 for x, y in zip(a["turns"], b["turns"])):
        return False
    return abs(a["branch"] - b["branch"]) <= 6.0
