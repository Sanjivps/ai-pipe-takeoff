"""Inline pipe components, riser marks, keyed notes and enlarged-plan callouts.

Every helper draws through the public view / canvas API and records its own ground
truth (display space) into ``sheet.truth.extra`` lists, so what is drawn and what the
oracle says come from the same call.

Component symbols (sheet points, ``u`` = pipe direction, ``n`` = its normal):

* ``gate_valve``      bowtie (two triangles tip to tip)
* ``ball_valve``      bowtie + filled dot in the middle
* ``check_valve``     bowtie + slash through it
* ``balancing_valve`` bowtie + diagonal arrow + small open circle (circuit setter)
* ``union``           two short parallel ticks across the pipe
* ``pt_port``         short stem off the pipe ending in a crossed circle, text ``P/T``
* ``strainer``        Y-strainer: 45-degree stub off the pipe with a cap bar, end ticks
* ``cleanout``        circle with a filled centre ON the pipe (in-line cleanout tee with a
                      floor cleanout); also a ``cleanout`` fixture (tag ``CO``) in ``fixtures``

The pipe is drawn continuous through every symbol (the block sits on the line).
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, Optional, Sequence

from shapely.geometry import LineString, box

from ..canvas import text_width
from ..geom import BBox, Pt, bbox_of, bbox_union, dist, inflate, project_on_segment, r3
from ..layout import HARD
from ..model import FixtureRec, Run
from ..network import RISER_R
from ..styles import HIDDEN_DASH, Pen
from ..symbols import arrow_leader, keyed_note, place_and_draw_tag
from .common import RiserDef

if TYPE_CHECKING:
    from ..context import SheetContext, ViewContext

COMPONENT_TYPES = ("gate_valve", "ball_valve", "check_valve", "balancing_valve", "union", "pt_port", "strainer",
                   "cleanout")
_A, _H = 7.0, 4.5  # bowtie half length / half height (sheet pt)
CO_R = 4.2  # in-line cleanout circle radius (sheet pt)


def extra_list(sc: "SheetContext", key: str) -> list[dict[str, Any]]:
    return sc.truth.extra.setdefault(key, [])


def dbox(sc: "SheetContext", b: BBox) -> list[float]:
    d = sc.truth.Db(b)
    return [r3(d[0]), r3(d[1]), r3(d[2]), r3(d[3])]


def dpt(sc: "SheetContext", p: Pt) -> list[float]:
    d = sc.truth.D(p)
    return [r3(d[0]), r3(d[1])]


# ============================================================================ components
def _on_run(vc: "ViewContext", run: Run, at: Sequence[float]) -> tuple[Pt, Pt]:
    """Sheet point and sheet direction of the run segment containing model point ``at``."""
    for a, b in zip(run.pts, run.pts[1:]):
        t, d = project_on_segment(at, a, b)
        if d < 1e-6 and 0.0 < t < 1.0:
            pa, pb = vc.P(a), vc.P(b)
            L = dist(pa, pb)
            return vc.P(at), ((pb[0] - pa[0]) / L, (pb[1] - pa[1]) / L)
    raise ValueError(f"component point {at} is not inside a segment of run {run.name}")


def symbol_geometry(kind: str, c: Pt, u: Pt, side: float = 1.0) -> list[tuple[str, list[Pt]]]:
    """Primitives of a component symbol: ('poly'|'closed'|'fill'|'dot'|'circle', points).
    'dot' / 'circle' entries are [centre, (r, 0)]."""
    n = (-u[1] * side, u[0] * side)

    def p(a: float, h: float) -> Pt:
        return (c[0] + u[0] * a + n[0] * h, c[1] + u[1] * a + n[1] * h)

    bow = ("closed", [p(-_A, -_H), p(_A, _H), p(_A, -_H), p(-_A, _H)])
    if kind == "gate_valve":
        return [bow]
    if kind == "ball_valve":
        return [bow, ("dot", [c, (2.0, 0.0)])]
    if kind == "check_valve":
        return [bow, ("poly", [p(-_A - 1.5, _H + 2.5), p(_A + 1.5, -_H - 2.5)])]
    if kind == "balancing_valve":
        tip = p(_A + 3.0, -_H - 4.0)
        tail = p(-_A - 2.0, _H + 3.0)
        L = dist(tail, tip)
        w = ((tip[0] - tail[0]) / L, (tip[1] - tail[1]) / L)
        base = (tip[0] - w[0] * 3.6, tip[1] - w[1] * 3.6)
        head = [tip, (base[0] - w[1] * 1.4, base[1] + w[0] * 1.4), (base[0] + w[1] * 1.4, base[1] - w[0] * 1.4)]
        return [bow, ("poly", [tail, base]), ("fill", head), ("circle", [c, (1.8, 0.0)])]
    if kind == "union":
        return [("poly", [p(-1.4, -4.5), p(-1.4, 4.5)]), ("poly", [p(1.4, -4.5), p(1.4, 4.5)])]
    if kind == "pt_port":
        cc = p(0.0, 10.2)
        return [("poly", [c, p(0.0, 8.0)]), ("circle", [cc, (2.2, 0.0)]),
                ("poly", [p(-2.2, 10.2), p(2.2, 10.2)]), ("poly", [p(0.0, 8.0), p(0.0, 12.4)])]
    if kind == "strainer":
        s0 = p(-2.0, 0.0)
        s1 = p(5.0, 7.0)
        w = (s1[0] - s0[0], s1[1] - s0[1])
        L = math.hypot(*w)
        q = (-w[1] / L * 3.2, w[0] / L * 3.2)
        return [("poly", [s0, s1]), ("poly", [(s1[0] - q[0], s1[1] - q[1]), (s1[0] + q[0], s1[1] + q[1])]),
                ("poly", [p(-5.0, -3.5), p(-5.0, 3.5)]), ("poly", [p(5.0, -3.5), p(5.0, 3.5)])]
    if kind == "cleanout":
        return [("circle", [c, (CO_R, 0.0)]), ("dot", [c, (1.7, 0.0)])]
    raise KeyError(kind)


def _geom_bbox(prims: list[tuple[str, list[Pt]]]) -> BBox:
    boxes = []
    for kind, pts in prims:
        if kind in ("dot", "circle"):
            (cx, cy), (r, _) = pts
            boxes.append((cx - r, cy - r, cx + r, cy + r))
        else:
            boxes.append(bbox_of(pts))
    return bbox_union(boxes)


def draw_symbol(cv, kind: str, c: Pt, u: Pt, pen: Pen, side: float = 1.0) -> BBox:
    """Draw a component symbol with ``pen`` (legend and plans share this). Returns its bbox."""
    prims = symbol_geometry(kind, c, u, side)
    for k, pts in prims:
        if k == "poly":
            cv.polyline(pts, pen)
        elif k == "closed":
            cv.polyline(pts, pen, closed=True)
        elif k == "fill":
            cv.polyline(pts, pen, closed=True, fill=pen.color)
        elif k == "dot":
            cv.circle(pts[0], pts[1][0], pen, fill=pen.color)
        elif k == "circle":
            cv.circle(pts[0], pts[1][0], pen)
    return _geom_bbox(prims)


def component(vc: "ViewContext", kind: str, run: Run, at: Sequence[float], *, level: str,
              tag: Optional[str] = None, prefer: Optional[str] = None, side: float = 1.0) -> dict[str, Any]:
    """An inline component on ``run`` at model point ``at``. Call BEFORE ``vc.finish()``."""
    if kind not in COMPONENT_TYPES:
        raise KeyError(kind)
    sc = vc.sheet
    c, u = _on_run(vc, run, at)
    pen = vc.pen("fixture")
    prims = symbol_geometry(kind, c, u, side)
    bb = _geom_bbox(prims)
    vc.obs.add_box(inflate(bb, 1.5), HARD)
    vc.track(bb)
    rec: dict[str, Any] = {
        "id": f"{sc.truth.sheet_number}:{vc.view.index}:{len(extra_list(sc, 'components'))}",
        "type": kind,
        "system": run.system,
        "size_in": run.size_in,
        "pipe_id": run.name,
        "view_index": vc.view.index,
        "level": level,
        "x": dpt(sc, c)[0], "y": dpt(sc, c)[1],
        "angle": r3(math.degrees(math.atan2(-u[1], u[0])) % 180.0),
        "bbox": dbox(sc, bb),
        "tag": tag,
        "tag_bbox": None,
        "text": "P/T" if kind == "pt_port" else None,
        "text_bbox": None,
        "fixture": kind == "cleanout",
        "counted": vc.view.counted,
    }
    extra_list(sc, "components").append(rec)
    if kind == "cleanout":
        draw_symbol(vc.cv, kind, c, u, pen, side)
        fx = FixtureRec(type="cleanout", tag="CO", bbox=bb, view_index=vc.view.index)
        vc.add_fixture(fx, "CO", prefer=prefer or "SE", max_dist=26.0)
        rec["tag"] = "CO"

        def _co_tag() -> None:
            rec["tag_bbox"] = None if fx.tag_bbox is None else dbox(sc, fx.tag_bbox)

        vc.after_layout(_co_tag)
        return rec

    tp: Pt = (0.0, 0.0)
    if kind == "pt_port":
        n = (-u[1] * side, u[0] * side)
        tp = (c[0] + n[0] * 10.2 + 4.6, c[1] + n[1] * 10.2)
        tw = text_width("P/T", 5.0)
        vc.obs.add_box(inflate((tp[0], tp[1] - 2.6, tp[0] + tw, tp[1] + 2.6), 1.0), HARD)

    def _draw() -> None:
        draw_symbol(vc.cv, kind, c, u, pen, side)
        if kind == "ball_valve" and vc.cv.opts.valve_handle_flags:
            _handle_flag(vc, run, c, u, side)
        if kind == "pt_port":
            rec["text_bbox"] = dbox(sc, vc.text(tp, "P/T", 5.0, anchor="l", valign="mid", role="anno"))
        if tag:
            rec["tag_bbox"] = dbox(sc, place_and_draw_tag(vc, tag, bb, shape="oval", prefer=prefer, max_dist=40.0))

    vc.after_layout(_draw)
    return rec


def _handle_flag(vc: "ViewContext", run: Run, c: Pt, u: Pt, side: float) -> None:
    """A ball valve as some offices draw it (RenderOptions.valve_handle_flags): a tick
    across the pipe at each end of the body and an L-shaped handle flag beside the pipe, all
    in the pipe's own pen, not touching the pipe (not pipe, not fittings)."""
    p0 = vc.pen(f"pipe:{run.system}")
    pp = Pen(p0.width, p0.color, (), p0.layer)
    n = (-u[1] * side, u[0] * side)

    def p(a: float, h: float) -> Pt:
        return (c[0] + u[0] * a + n[0] * h, c[1] + u[1] * a + n[1] * h)

    for a in (-_A - 1.0, _A + 1.0):
        vc.cv.line(p(a, -2.0), p(a, 2.0), pp)
    vc.cv.polyline([p(-1.0, 1.4), p(-1.0, 2.8), p(3.6, 2.8)], pp)


# ============================================================================ risers
def riser_pen(vc: "ViewContext", system: str) -> Pen:
    p = vc.pen(f"pipe:{system}")
    return Pen(p.width * 0.7 if p.width > 1 else p.width, p.color, (), p.layer)


def riser_mark(vc: "ViewContext", r: RiserDef, level: str, *, run: Optional[Run] = None,
               reference: bool = False, prefer: float = -45.0) -> dict[str, Any]:
    """Plan riser mark: circle (drawn by the run for a 'turn', here for a 'pass') + tag and
    UP/DN note with a leader, placed after the labels. Records ``extra.riser_marks``."""
    sc = vc.sheet
    kind, note = r.marks[level]
    c = vc.P(r.at)
    if kind == "turn":
        if run is None:
            raise ValueError(f"riser {r.tag}: a turning riser needs its run")
        ends = [p for p, flag in ((run.pts[0], run.riser_start), (run.pts[-1], run.riser_end)) if flag]
        if not any(dist(p, r.at) < 1e-6 for p in ends):
            raise ValueError(f"riser {r.tag}: run {run.name} has no riser circle at {r.at}")
    else:
        rb = (c[0] - RISER_R, c[1] - RISER_R, c[0] + RISER_R, c[1] + RISER_R)
        vc.cv.circle(c, RISER_R, riser_pen(vc, r.system))
        vc.obs.add_box(rb, HARD)
        vc.track(rb)
    rec: dict[str, Any] = {
        "tag": r.tag, "level": level, "kind": kind, "system": r.system, "size_in": r.size_in,
        "view_index": vc.view.index, "x": dpt(sc, c)[0], "y": dpt(sc, c)[1], "pipe_id": run.name if run else None,
        "note": note, "tag_bbox": None, "note_bbox": None, "reference_only": reference,
    }
    extra_list(sc, "riser_marks").append(rec)

    def _place() -> None:
        tsz, nsz = 6.5, 6.0
        w = max(text_width(r.tag, tsz, True), text_width(note, nsz))
        h = tsz * 1.075 + nsz * 1.375 + 2.0
        best = None
        for k in range(16):
            ang = math.radians(prefer + 22.5 * ((k + 1) // 2) * (1 if k % 2 else -1))
            for d in (16.0, 24.0, 34.0, 46.0, 60.0):
                ax, ay = c[0] + math.cos(ang) * d, c[1] - math.sin(ang) * d
                x0 = ax if math.cos(ang) >= -0.2 else ax - w
                y0 = ay - h if math.sin(ang) >= 0 else ay
                b = (x0, y0, x0 + w, y0 + h)
                score = vc.obs.score(box(*inflate(b, 1.2))) - d * 0.04 - k * 0.12
                anchor = (min(max(c[0], b[0]), b[2]), b[3] if c[1] > b[3] else (b[1] if c[1] < b[1] else c[1]))
                hard, soft = vc.obs.hits(LineString([anchor, c]).buffer(0.2))
                score -= 1.0 * max(0, hard - 1) + 0.3 * soft
                if best is None or score > best[0]:
                    best = (score, b, anchor)
        assert best is not None
        _, b, anchor = best
        tb = vc.text((b[0], b[1] + tsz * 1.075), r.tag, tsz, anchor="l", valign="base", role="anno", bold=True)
        nb = vc.text((b[0], b[3] - nsz * 0.3), note, nsz, anchor="l", valign="base", role="anno")
        L = dist(anchor, c)
        if L > RISER_R + 2.0:
            tip = (c[0] + (anchor[0] - c[0]) / L * (RISER_R + 0.6), c[1] + (anchor[1] - c[1]) / L * (RISER_R + 0.6))
            arrow_leader(vc, anchor, tip)
            vc.obs.add_polyline([anchor, tip], HARD)
        rec["tag_bbox"] = dbox(sc, tb)
        rec["note_bbox"] = dbox(sc, nb)

    vc.after_layout(_place)
    return rec


# ============================================================================ notes
def keyed(vc: "ViewContext", number: str, text: str, target_model: Sequence[float], *,
          prefer: Pt = (26.0, -22.0), ref: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Keyed note hexagon with a leader to ``target_model``; recorded in ``extra.keyed_notes``."""
    sc = vc.sheet
    rec: dict[str, Any] = {"number": number, "text": text, "view_index": vc.view.index, "hex_bbox": None,
                           "target": dpt(sc, vc.P(target_model)), "refers_to": ref or {}}
    extra_list(sc, "keyed_notes").append(rec)

    def _place() -> None:
        rec["hex_bbox"] = dbox(sc, keyed_note(vc, number, vc.P(target_model), prefer=prefer))

    vc.after_layout(_place)
    return rec


def record_notes(sc: "SheetContext", heading: str, items: Sequence[str], x: float, y_top: float, y_end: float,
                 width: float, *, keyed_: bool) -> None:
    extra_list(sc, "notes_blocks").append({
        "heading": heading, "kind": "keyed" if keyed_ else "general",
        "bbox": dbox(sc, (x, y_top - 8.0, x + width, y_end)),
        "items": [{"number": str(i), "text": t} for i, t in enumerate(items, 1)],
    })


# ============================================================================ callouts
def callout(vc: "ViewContext", rect: tuple[float, float, float, float], title: str, ref_text: str,
            text_at: Sequence[float], refers_to: dict[str, Any]) -> dict[str, Any]:
    """Dashed box around an area detailed elsewhere + 'SEE ENLARGED PLAN n/Px.x'. Call before finish()."""
    sc = vc.sheet
    x0, y0, x1, y1 = rect
    anno = vc.pen("anno")
    pen = Pen(0.8, anno.color, HIDDEN_DASH, anno.layer)
    pts = [vc.P((x0, y0)), vc.P((x1, y0)), vc.P((x1, y1)), vc.P((x0, y1))]
    vc.cv.polyline(pts, pen, closed=True)
    vc.track_pts(pts)
    for a, b in zip(pts, pts[1:] + pts[:1]):
        vc.obs.add_polyline([a, b], HARD)
    c = vc.P(text_at)
    t1 = vc.text(c, title, 8.0, anchor="c", valign="mid", role="anno", bold=True)
    t2 = vc.text((c[0], c[1] + 12.0), ref_text, 6.5, anchor="c", valign="mid", role="anno")
    rec = {"view_index": vc.view.index, "bbox": dbox(sc, bbox_of(pts)), "rect_ft": [x0, y0, x1, y1],
           "title": title, "text": ref_text, "text_bbox": dbox(sc, bbox_union([t1, t2])), "refers_to": refers_to}
    extra_list(sc, "callouts").append(rec)
    return rec
