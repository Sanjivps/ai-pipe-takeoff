"""General notes and keyed notes on a drawing sheet.

``extract_notes(page)`` finds note blocks by their heading (``PLUMBING GENERAL NOTES:``,
``KEYED NOTES``, ``SHEET NOTES``, ``PLUMBING PLAN NOTES:``, ``RISER NOTES``, ``NOTES:``),
reads the numbered items under each heading (a line starting at the block's left edge
with ``1.`` / ``1`` / ``(1)`` / ``A.`` starts an item; indented lines continue it), and
finds the keyed-note markers on the drawing: a short number (``3``, ``12``, ``4A``)
enclosed by a hexagon, circle, diamond or square, outside every notes block. Each marker
maps to the keyed block's item with the same number on the same sheet.

Keys may carry a combined set's discipline letters (``P1 LANDLORD SHALL ...`` with ``P-1``
in a circle on the plan; stored as ``P1``); the hexagon-over-circle preference below is decided
per key series. An unheaded column right of a block whose first item continues the block's
numbering (``13.`` after ``12.``) belongs to that block.

Block kind: the heading decides (KEY / KEYED / PLAN / SHEET / CONSTRUCTION / DRAWING NOTES
-> keyed, GENERAL -> general). A plain ``NOTES`` block is keyed when markers on the sheet
carry its numbers, else general.

Markers that are something else are left out: revision triangles, grid bubbles (a long
grid line runs out of the circle), view-title and detail bubbles (a second text such as a
sheet number inside, or a title underline leaving the circle), tags that are words. When
the sheet has hexagon markers that match the keyed notes, circles are ignored (on most
sets the hexagon is the keyed-note symbol and circles are grid / detail bubbles).

Pure function over ``PageData`` (vector or OCR text, same contract); geometry from closed
paths, else the segments around the number are polygonized (shapely).
"""
from __future__ import annotations

import math
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any, Optional

import numpy as np
from shapely import polygonize
from shapely.geometry import LineString, Point

from app.pipeline.specs import Line, page_lines
from app.pipeline.types import BBox, PageData, TextSpan

__all__ = ["extract_notes", "find_markers", "find_note_blocks", "heading_kind", "is_prefixed", "norm_key"]

_HEADING_RE = re.compile(
    r"^(?:[A-Z0-9&/.,' -]{0,40}\s)?(?:KEY(?:ED)?\s*)?NOTES\s*:?$|^KEYNOTES\s*:?$|^NOTE\s*:$|^(?:SHEET|PLAN)\s+KEY\s*NOTES\s*:?$"
)
_STRAY_PREFIX_RE = re.compile(r"^[OQ0o]\s+(?=[A-Z]{3,})")
#: A note key: ``3``, ``12``, ``4A``, or prefixed with the discipline letters of a combined set
#: (``P1``, ``P-1``, ``M-12``, ``PL3``); a prefixed key is stored without its hyphen (``P1``).
_KEY = r"(?:[A-Z]{1,2}-?)?\d{1,2}[A-Z]?"
_ITEM_RE = re.compile(r"^(?:\((?P<a>" + _KEY + r")\)|(?P<b>" + _KEY + r")[.)]?|(?P<c>[A-Z])[.)])\s+(?P<rest>\S.*)$")
_MARKER_RE = re.compile(r"^" + _KEY + r"$")
_PREFIXED_RE = re.compile(r"^[A-Z]{1,2}-?\d")


def norm_key(key: str) -> str:
    """A note key as stored: upper case, no spaces, no hyphen after a prefix (``p-1`` -> ``P1``)."""
    return re.sub(r"^([A-Z]{1,2})-(?=\d)", r"\1", re.sub(r"\s+", "", (key or "").upper()))


def is_prefixed(key: str) -> bool:
    """``P1`` / ``P-1`` (a prefixed note key), not a bare number."""
    return bool(_PREFIXED_RE.match((key or "").upper()))
_KEYED_WORDS = re.compile(r"\b(KEY|KEYED|KEYNOTES|PLAN|SHEET|CONSTRUCTION|DRAWING|SPECIFIC|FLAG)\b")


def heading_kind(heading: str) -> Optional[str]:
    h = heading.upper()
    if "GENERAL" in h:
        return "general"
    if _KEYED_WORDS.search(h):
        return "keyed"
    return None


@dataclass
class _Block:
    heading: str
    heading_bbox: BBox
    kind: Optional[str]
    items: list[dict[str, Any]]
    bbox: BBox


def _union(boxes: Sequence[BBox]) -> BBox:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def find_note_blocks(lines: Sequence[Line]) -> list[_Block]:
    """Notes blocks: heading line + the item lines stacked under it."""
    headings = [ln for ln in lines if _HEADING_RE.match(ln.text.upper().strip()) and len(ln.text.split()) <= 8]
    used: set[int] = {id(h) for h in headings}
    blocks: list[_Block] = []
    for hd in headings:
        h = hd.h
        below = sorted((ln for ln in lines if id(ln) not in used and ln.bbox[1] >= hd.bbox[3] - 0.3 * h
                        and hd.bbox[0] - 3 * h <= ln.bbox[0] <= hd.bbox[0] + 12 * h),
                       key=lambda ln: ln.bbox[1])
        body: list[Line] = []
        bottom = hd.bbox[3]
        for ln in below:
            if ln.bbox[1] - bottom > 2.6 * max(ln.h, 0.6 * h):
                break
            if any(o is not hd and o.bbox[1] >= hd.bbox[3] and o.bbox[1] <= ln.bbox[1] and
                   abs(o.bbox[0] - hd.bbox[0]) < 12 * h for o in headings):
                break  # the next heading in this column
            if ln.h > 1.6 * h:
                break
            body.append(ln)
            bottom = max(bottom, ln.bbox[3])
        if not body:
            continue
        for ln in body:
            used.add(id(ln))
        items = _items(body)
        if not items:
            continue
        # The list runs on in a second column with no heading of its own ('13.' at the top of
        # the next column after '12.'): it belongs to this block.
        column = _continuation_column(lines, used, headings, _union([hd.bbox, *(ln.bbox for ln in body)]), items, h)
        if column:
            for ln in column:
                used.add(id(ln))
            items += _items(column)
            body += column
        heading = _STRAY_PREFIX_RE.sub("", hd.text.strip())  # 'O PLUMBING PLAN NOTES:' (a symbol read as O)
        blocks.append(_Block(heading.rstrip(":").strip() + (":" if heading.endswith(":") else ""),
                             hd.bbox, heading_kind(hd.text), items, _union([hd.bbox, *(ln.bbox for ln in body)])))
    return blocks


def _continuation_column(lines: Sequence[Line], used: set[int], headings: Sequence[Line], box: BBox,
                         items: Sequence[dict[str, Any]], h: float) -> list[Line]:
    """Lines of an unheaded column right of a notes block whose first item continues the
    block's numbering (the block ends at item n, the column starts with item n + 1)."""
    nums = [it["number"] for it in items if it["number"] and it["number"].isdigit()]
    if not nums:
        return []
    want = str(int(nums[-1]) + 1)
    x0, y0, x1, y1 = box

    def key(ln: Line) -> Optional[str]:
        m = _ITEM_RE.match(ln.text)
        return norm_key(m.group("a") or m.group("b") or "") if m else None

    firsts = [ln for ln in lines if id(ln) not in used and x1 - 2 * h <= ln.bbox[0] <= x1 + 25 * h
              and y0 - 1.5 * h <= ln.bbox[1] <= y0 + 6 * h and ln.h <= 1.6 * h and key(ln) == want]
    if not firsts:
        return []
    first = min(firsts, key=lambda ln: (ln.bbox[0], ln.bbox[1]))
    fx = first.bbox[0]
    below = sorted((ln for ln in lines if id(ln) not in used and ln.bbox[1] >= first.bbox[1] - 0.3 * first.h
                    and fx - 1.5 * h <= ln.bbox[0] <= fx + 12 * h), key=lambda ln: ln.bbox[1])
    col: list[Line] = []
    bottom = first.bbox[1]
    for ln in below:
        if col and ln.bbox[1] - bottom > 2.6 * max(ln.h, 0.6 * h):
            break
        if any(o is ln for o in headings) or ln.h > 1.6 * h:
            break
        col.append(ln)
        bottom = max(bottom, ln.bbox[3])
    return col if col and col[0] is first else []


def _items(body: Sequence[Line]) -> list[dict[str, Any]]:
    left = min(ln.bbox[0] for ln in body)
    h = float(np.median([ln.h for ln in body]))
    starts = [bool(_ITEM_RE.match(ln.text)) and ln.bbox[0] - left < 1.2 * h for ln in body]
    numbered = any(starts)
    items: list[dict[str, Any]] = []
    for ln, start in zip(body, starts):
        m = _ITEM_RE.match(ln.text) if start else None
        if m is not None:
            num = norm_key(m.group("a") or m.group("b") or m.group("c"))
            items.append({"number": num, "text": m.group("rest").strip(), "bbox": list(ln.bbox)})
        elif items and (numbered or not items[-1]["text"].rstrip().endswith((".", ":"))):
            it = items[-1]  # continuation line
            it["text"] = f"{it['text']} {ln.text}".strip()
            it["bbox"] = list(_union([tuple(it["bbox"]), ln.bbox]))
        else:
            items.append({"number": None, "text": ln.text, "bbox": list(ln.bbox)})
    # OCR can lose a number ('1' read as 'l' or merged into its hexagon): an unnumbered item
    # right before item n is item n-1 when that number is free
    used = {it["number"] for it in items if it["number"]}
    for k in range(len(items) - 1):
        nxt = items[k + 1]["number"]
        if items[k]["number"] is None and nxt and nxt.isdigit() and int(nxt) > 1 and str(int(nxt) - 1) not in used:
            items[k]["number"] = str(int(nxt) - 1)
            used.add(items[k]["number"])
    for it in items:
        it["text"] = re.sub(r"(\w)- (\w)", r"\1\2", re.sub(r"\s+", " ", it["text"])).strip()
    return items


# ------------------------------------------------------------------ markers

@dataclass
class _Enclosure:
    bbox: BBox
    shape: str  # hexagon | circle | diamond | square | triangle | other
    attached_long: bool  # a long line leaves the shape (grid bubble / title underline)


class _Geometry:
    def __init__(self, page: PageData) -> None:
        segs = page.segments or []
        self.paths = [p for p in (page.paths or []) if p.closed]
        if segs:
            self.xy = np.array([(s.x1, s.y1, s.x2, s.y2) for s in segs], dtype=float)
            self.curve = np.array([bool(s.curve) for s in segs])
            self.path_of = np.array([s.path_id for s in segs])
        else:
            self.xy = np.zeros((0, 4))
            self.curve = np.zeros(0, dtype=bool)
            self.path_of = np.zeros(0, dtype=int)
        self.by_path: dict[int, list[int]] = {}
        for i, pid in enumerate(self.path_of.tolist()):
            self.by_path.setdefault(int(pid), []).append(i)

    def near(self, box: BBox) -> np.ndarray:
        x0, y0, x1, y1 = box
        xy = self.xy
        if not len(xy):
            return np.zeros(0, dtype=int)
        inside = ((np.minimum(xy[:, 0], xy[:, 2]) <= x1) & (np.maximum(xy[:, 0], xy[:, 2]) >= x0)
                  & (np.minimum(xy[:, 1], xy[:, 3]) <= y1) & (np.maximum(xy[:, 1], xy[:, 3]) >= y0))
        return np.nonzero(inside)[0]


def _shape(n_vertices: int, n_curves: int, w: float, h: float) -> str:
    if n_curves >= 3 or n_vertices >= 12:
        return "circle"
    if n_vertices == 3:
        return "triangle"
    if n_vertices == 4:
        return "diamond" if 0.6 < w / max(h, 1e-6) < 1.7 else "other"
    if 5 <= n_vertices <= 8:
        return "hexagon"
    return "other"


def _vertices(coords: Sequence[tuple[float, float]], tol: float) -> int:
    pts = [np.array(c) for c in coords]
    if len(pts) > 1 and np.allclose(pts[0], pts[-1]):
        pts = pts[:-1]
    n = len(pts)
    if n < 3:
        return n
    keep = 0
    for i in range(n):
        a, b, c = pts[i - 1], pts[i], pts[(i + 1) % n]
        v1, v2 = b - a, c - b
        cross = abs(v1[0] * v2[1] - v1[1] * v2[0])
        if cross / max(np.linalg.norm(v1) * np.linalg.norm(v2), 1e-9) > math.sin(math.radians(12)) and \
                min(np.linalg.norm(v1), np.linalg.norm(v2)) > tol:
            keep += 1
    return keep


def _enclosure(geo: _Geometry, span: TextSpan) -> Optional[_Enclosure]:
    x0, y0, x1, y1 = span.bbox
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    th = max(1.0, y1 - y0)
    tw = max(1.0, x1 - x0)
    lo, hi = max(1.15 * th, 1.1 * tw), 6.0 * th
    # 1. a closed path around the number
    best = None
    for p in geo.paths:
        bx0, by0, bx1, by1 = p.bbox
        w, h = bx1 - bx0, by1 - by0
        if not (bx0 <= cx <= bx1 and by0 <= cy <= by1) or not (lo <= max(w, h) <= hi) or not 0.5 < w / max(h, 1e-6) < 2:
            continue
        if best is None or w * h < (best.bbox[2] - best.bbox[0]) * (best.bbox[3] - best.bbox[1]):
            ids = geo.by_path.get(p.id, [])
            pts = [(geo.xy[i, 0], geo.xy[i, 1]) for i in ids] + ([(geo.xy[ids[-1], 2], geo.xy[ids[-1], 3])] if ids else [])
            n_curves = int(geo.curve[ids].sum()) if ids else int(p.n_curves)
            shape = _shape(_vertices(pts, 0.08 * max(w, h)), max(n_curves, p.n_curves), w, h)
            best = _Enclosure((bx0, by0, bx1, by1), shape, False)
    if best is None:
        # 2. polygonize the strokes around the number
        win = (cx - hi, cy - hi, cx + hi, cy + hi)
        idx = geo.near(win)
        if len(idx) == 0 or len(idx) > 400:
            return None
        lines = [LineString([(a, b), (c, d)]) for a, b, c, d in geo.xy[idx] if (a, b) != (c, d)]
        pt = Point(cx, cy)
        polys = [g for g in polygonize(lines).geoms if g.contains(pt)]
        if not polys:
            return None
        poly = min(polys, key=lambda g: g.area)
        bx0, by0, bx1, by1 = poly.bounds
        w, h = bx1 - bx0, by1 - by0
        if not (lo <= max(w, h) <= hi) or not 0.5 < w / max(h, 1e-6) < 2:
            return None
        ring = list(poly.exterior.coords)
        n_curves = int(geo.curve[idx].sum())
        best = _Enclosure((bx0, by0, bx1, by1), _shape(_vertices(ring, 0.08 * max(w, h)), n_curves if n_curves >= 6 else 0,
                                                       w, h), False)
    best.attached_long = _long_line_attached(geo, best.bbox)
    return best


def _on_grid_line(geo: _Geometry, bbox: BBox) -> bool:
    """A grid bubble: a straight (often dashed) line runs on from the bubble along its
    vertical or horizontal axis for many diameters (a keyed note beside a pipe sees a
    few diameters of it at most)."""
    x0, y0, x1, y1 = bbox
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    d = max(x1 - x0, y1 - y0, 1.0)
    reach = 30 * d
    xy = geo.xy
    if not len(xy):
        return False
    tol = max(0.6, 0.12 * d)
    for vertical in (True, False):
        if vertical:
            on = (np.abs(xy[:, 0] - cx) <= tol) & (np.abs(xy[:, 2] - cx) <= tol)
            lo = np.minimum(xy[:, 1], xy[:, 3])
            hi = np.maximum(xy[:, 1], xy[:, 3])
            a, b = y0, y1
        else:
            on = (np.abs(xy[:, 1] - cy) <= tol) & (np.abs(xy[:, 3] - cy) <= tol)
            lo = np.minimum(xy[:, 0], xy[:, 2])
            hi = np.maximum(xy[:, 0], xy[:, 2])
            a, b = x0, x1
        for side_lo, side_hi in ((b, b + reach), (a - reach, a)):
            sel = on & (hi > side_lo) & (lo < side_hi)
            length = float(np.sum(np.minimum(hi[sel], side_hi) - np.maximum(lo[sel], side_lo)))
            if length >= 16 * d:
                return True
    return False


def _long_line_attached(geo: _Geometry, bbox: BBox) -> bool:
    x0, y0, x1, y1 = bbox
    d = max(x1 - x0, y1 - y0)
    pad = 0.2 * d
    idx = geo.near((x0 - pad, y0 - pad, x1 + pad, y1 + pad))
    for i in idx:
        a, b, c, e = geo.xy[i]
        length = math.hypot(c - a, e - b)
        if length < 2.5 * d:
            continue
        for px, py, qx, qy in ((a, b, c, e), (c, e, a, b)):
            on_edge = (x0 - pad <= px <= x1 + pad and y0 - pad <= py <= y1 + pad)
            outward = not (x0 <= qx <= x1 and y0 <= qy <= y1)
            if on_edge and outward:
                return True
    return False


def find_markers(page: PageData, exclude: Sequence[BBox] = (),
                 prefixed_keys: Optional[Collection[str]] = None) -> list[dict[str, Any]]:
    """Numbers in a hexagon / circle / diamond / square on the drawing (not in ``exclude``).

    Prefixed keys (``P1``, ``P-1``) look like equipment tags ('HU-1', 'WC-1'): they are only
    looked at when ``prefixed_keys`` (normalized, see :func:`norm_key`) lists them."""
    geo = _Geometry(page)
    texts = list(page.texts or [])
    out: list[dict[str, Any]] = []
    for t in texts:
        s = norm_key(t.text or "")
        if not _MARKER_RE.match(s):
            continue
        if is_prefixed(s) and (prefixed_keys is None or s not in prefixed_keys):
            continue
        cx, cy = (t.bbox[0] + t.bbox[2]) / 2, (t.bbox[1] + t.bbox[3]) / 2
        if any(b[0] <= cx <= b[2] and b[1] <= cy <= b[3] for b in exclude):
            continue
        enc = _enclosure(geo, t)
        if enc is None or enc.shape == "triangle":
            continue
        if enc.shape == "other":  # a traced (scanned) round shape: its corners are lost in the pixels
            w, h = enc.bbox[2] - enc.bbox[0], enc.bbox[3] - enc.bbox[1]
            if not 0.7 < w / max(h, 1e-6) < 1.45:
                continue
            enc.shape = "circle"
        if enc.shape == "circle" and not is_prefixed(s) and _on_grid_line(geo, enc.bbox):
            continue
        ex0, ey0, ex1, ey1 = enc.bbox
        others = [o for o in texts if o is not t and (o.text or "").strip()
                  and ex0 <= (o.bbox[0] + o.bbox[2]) / 2 <= ex1 and ey0 <= (o.bbox[1] + o.bbox[3]) / 2 <= ey1]
        if others:
            continue  # detail / section bubble ('1' over 'P1.1') or a tag with words
        out.append({"number": s, "bbox": [round(v, 2) for v in enc.bbox], "shape": enc.shape,
                    "text_bbox": [round(v, 2) for v in t.bbox], "attached_line": enc.attached_long})
    return out


# ------------------------------------------------------------------ entry point

def _series(key: str) -> str:
    """The letters in front of a note key ('' for a bare number): 'P1' and 'P12' are one series."""
    m = re.match(r"^[A-Z]{1,2}(?=\d)", key or "")
    return m.group(0) if m else ""


def extract_notes(page: PageData) -> dict[str, Any]:
    """``{"blocks": [...], "markers": [...]}`` for one page (see module docstring).

    block: ``{heading, kind, bbox, items[{number, text, bbox, markers: [marker index]}]}``;
    marker: ``{number, bbox, shape, text_bbox, block, item}`` (``block`` / ``item`` index the
    keyed note it refers to, or ``None``)."""
    lines = page_lines(page.texts or [])
    blocks = find_note_blocks(lines)
    if not blocks:
        return {"blocks": [], "markers": []}
    # a circle with a long line leaving it is a grid bubble or a view title (hexagons keep
    # their leader lines)
    # (a prefixed key such as 'P3' is never a grid or view number: its leader may run on)
    prefixed = {it["number"] for b in blocks for it in b.items if it["number"] and is_prefixed(it["number"])}
    markers = [m for m in find_markers(page, [b.bbox for b in blocks], prefixed)
               if not (m["attached_line"] and m["shape"] == "circle" and not is_prefixed(m["number"]))]
    # keyed-note symbols are drawn one size on a sheet: a much bigger "number in a circle" is a
    # view-title or grid bubble
    if len(markers) >= 3:
        sizes = sorted(max(m["bbox"][2] - m["bbox"][0], m["bbox"][3] - m["bbox"][1]) for m in markers)
        typical = sizes[len(sizes) // 2]
        markers = [m for m in markers
                   if max(m["bbox"][2] - m["bbox"][0], m["bbox"][3] - m["bbox"][1]) <= 2.2 * typical]
    # the keyed-note symbol of the sheet: hexagons when any hexagon matches a keyed number
    # (decided per key series: 'M1' hexagons and 'P1' circles are two disciplines' notes)
    numbers_any = {it["number"] for b in blocks for it in b.items if it["number"]}
    hex_series = {_series(m["number"]) for m in markers if m["shape"] == "hexagon" and m["number"] in numbers_any}
    markers = [m for m in markers if _series(m["number"]) not in hex_series or m["shape"] in ("hexagon", "diamond")]
    marker_numbers = {m["number"] for m in markers}
    for b in blocks:
        if b.kind is None:
            nums = [it["number"] for it in b.items if it["number"]]
            hit = sum(1 for n in nums if n in marker_numbers)
            series = {_series(n) for n in nums}
            b.kind = "keyed" if nums and hit >= max(1, len(nums) // 2) and not any(
                o.kind == "keyed" and series & {_series(it["number"]) for it in o.items if it["number"]}
                for o in blocks if o is not b) else "general"
    keyed = [i for i, b in enumerate(blocks) if b.kind == "keyed"]
    out_blocks = []
    for b in blocks:
        out_blocks.append({"heading": b.heading, "kind": b.kind, "bbox": [round(v, 2) for v in b.bbox],
                           "items": [{**it, "bbox": [round(v, 2) for v in it["bbox"]], "markers": []}
                                     for it in b.items]})
    out_markers = []
    for m in markers:
        target = None
        cands = [(bi, ii) for bi in keyed for ii, it in enumerate(out_blocks[bi]["items"]) if it["number"] == m["number"]]
        if cands:
            mx, my = (m["bbox"][0] + m["bbox"][2]) / 2, (m["bbox"][1] + m["bbox"][3]) / 2
            target = min(cands, key=lambda c: math.hypot(mx - out_blocks[c[0]]["bbox"][0], my - out_blocks[c[0]]["bbox"][1]))
        if target is None:
            continue  # a number in a shape that is not a keyed note on this sheet
        k = len(out_markers)
        out_markers.append({"number": m["number"], "bbox": m["bbox"], "shape": m["shape"], "text_bbox": m["text_bbox"],
                            "block": target[0], "item": target[1]})
        out_blocks[target[0]]["items"][target[1]]["markers"].append(k)
    return {"blocks": out_blocks, "markers": out_markers}


def read_sheet_text(page: PageData, sheet_number: Optional[str] = None, sheet_type: Optional[str] = None,
                    *, use_llm: bool = False) -> dict[str, Any]:
    """Notes and specification sections of one page, for ``sheets.meta`` (the orchestrator
    calls this once per page while the page's geometry is loaded). The AI assist for
    specification sections the parser cannot structure runs only on specification sheets."""
    from app.pipeline import specs

    parsed = specs.parse_specs(page, sheet_number, use_llm=use_llm and sheet_type == "specs")
    if sheet_type != "specs" and not specs.is_spec_page(parsed["sections"]):
        parsed = {"sections": [], "rules": [], "unstructured": []}
    return {"notes": extract_notes(page), "specs": parsed}
