#!/usr/bin/env python
"""Independent hold-out drawing generator (does NOT use ``tests/fixtures/synth``).

Purpose: check that the detection pipeline generalizes beyond the conventions of the
main synthetic generator. Each sheet is drawn with PyMuPDF primitives directly, using
drafting conventions seen in real CAD / Revit exports that differ from the synth set:

* H1 ``holdout_h1_cad.pdf`` - 36x24, 1/4"=1'-0", Revit-style view title (scale under the
  title, no "SCALE:" word), monochrome pens told apart by weight / linetype with an
  on-sheet legend, vents dash-dot, HW round-cap dashes, HWR dash-dot-dot with round dots,
  gas drawn ``--G--G--``, labels written ``4" SAN`` / ``2" W`` / ``3/4"Ø HW``, labels sitting
  on the pipe with no gap, size above + system below the pipe, labels rotated along
  vertical pipes, CW labels on long multileaders (landing + arrow / dot), every pipe a
  single many-vertex polyline with filleted (arc) elbows, split-circle fixture tags.
* H2 ``holdout_h2_metric.pdf`` - 42x30 sheet, two plan views at 1:50 and 1:20, colour
  pens without a legend, inline (broken) labels, labels rotated top-to-bottom, pipe
  sleeves at wall penetrations, break symbols at pipe ends, ``P-1`` hexagon fixture tags
  with a fixture schedule on the sheet, mm dimensions.
* H3 ``holdout_h3_dense.pdf`` - 36x24 at 1/8"=1'-0" with dense architecture (poche walls,
  tile hatch, doors, furniture, grids, dimensions), pipes passing under walls (covered by
  the wall poche or trimmed at the wall), ALL text in a Type3 font.
* H4 ``holdout_h4_riser.pdf`` - 2-D "diagram style" riser (stacks + floor lines, no
  isometric), no scale note under the view titles; nothing on it may be measured.

Ground truth is written next to each PDF as ``<name>.truth.json`` in the schema used by
``tests/e2e_helpers.py`` (pages / views / pipes / fittings / fixtures). Pipe lengths are
centre-line lengths to the sharp corner (how estimators measure).

    backend/.venv/bin/python backend/tests/fixtures/holdout/gen_holdout.py
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import pymupdf

OUT = Path(__file__).resolve().parent
Pt = tuple[float, float]

BLACK = (0, 0, 0)
GRAY = (0.55, 0.55, 0.55)
LGRAY = (0.75, 0.75, 0.75)

FAMILY = {"CW": "water", "HW": "water", "HWR": "water", "SAN": "dwv", "VENT": "dwv", "STORM": "dwv",
          "GAS": "gas", "CD": "dwv"}


# ============================================================================ pens

@dataclass(frozen=True)
class Pen:
    width: float
    color: tuple = BLACK
    dashes: Optional[str] = None  # PDF dash string "[a b] 0"
    cap: int = 0  # 0 butt, 1 round
    gas_letters: bool = False  # line interrupted by 'G' letters


# ============================================================================ geometry

def dist(a: Pt, b: Pt) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def polylen(pts) -> float:
    return sum(dist(a, b) for a, b in zip(pts[:-1], pts[1:]))


def unit(a: Pt, b: Pt) -> Pt:
    L = dist(a, b)
    return ((b[0] - a[0]) / L, (b[1] - a[1]) / L)


def lerp(a: Pt, b: Pt, t: float) -> Pt:
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def on_segment(p: Pt, a: Pt, b: Pt, tol: float = 0.5) -> Optional[float]:
    """Parameter t in (0,1) when p lies on segment a-b (strictly inside), else None."""
    L = dist(a, b)
    if L < 1e-9:
        return None
    ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
    s = (p[0] - a[0]) * ux + (p[1] - a[1]) * uy
    d = abs(-(p[0] - a[0]) * uy + (p[1] - a[1]) * ux)
    if d <= tol and tol < s < L - tol:
        return s / L
    return None


def deflection(a: Pt, b: Pt, c: Pt) -> float:
    u, v = unit(a, b), unit(b, c)
    dot = max(-1.0, min(1.0, u[0] * v[0] + u[1] * v[1]))
    return math.degrees(math.acos(dot))


# ============================================================================ sheet model

@dataclass
class View:
    index: int
    title: str
    kind: str
    origin: Pt  # page point of model (0, 0)
    ppf: Optional[float]  # None = NTS
    scale_text: str
    counted: bool
    bbox: list = field(default_factory=list)

    def p(self, x: float, y: float) -> Pt:
        f = self.ppf or 1.0
        return (round(self.origin[0] + x * f, 3), round(self.origin[1] + y * f, 3))


@dataclass
class Run:
    name: str
    system: str
    size: float
    pts: list  # page points, sharp corners
    view: View
    pen: Pen
    existing: bool = False
    fillet: float = 0.0  # pt radius of filleted corners
    gaps: list = field(default_factory=list)  # [(center Pt, half length)] on straight parts
    labeled: bool = True


class Sheet:
    def __init__(self, name: str, width: float, height: float, number: str, title: str, sheet_type: str,
                 type3: bool = False) -> None:
        self.name = name
        self.doc = pymupdf.open()
        self.page = self.doc.new_page(width=width, height=height)
        self.W, self.H = width, height
        self.number, self.title, self.sheet_type = number, title, sheet_type
        self.views: list[View] = []
        self.runs: list[Run] = []
        self.fixtures: list[dict] = []
        self.labels: list[dict] = []
        self.shape = self.page.new_shape()
        self.type3 = type3
        self._t3_ops: list[str] = []
        self.extra_fittings: list[dict] = []

    # ------------------------------------------------------------------ drawing primitives
    def stroke(self, pts, pen: Pen, closed: bool = False, fill=None) -> None:
        sh = self.shape
        for a, b in zip(pts[:-1], pts[1:]):
            sh.draw_line(a, b)
        sh.finish(width=pen.width, color=pen.color, dashes=pen.dashes, lineCap=pen.cap, closePath=closed,
                  fill=fill)

    def line(self, a: Pt, b: Pt, pen: Pen) -> None:
        self.stroke([a, b], pen)

    def rect(self, r, pen: Optional[Pen], fill=None) -> None:
        self.shape.draw_rect(pymupdf.Rect(*r))
        self.shape.finish(width=pen.width if pen else 0, color=pen.color if pen else None, fill=fill)

    def circle(self, c: Pt, r: float, pen: Optional[Pen], fill=None) -> None:
        self.shape.draw_circle(c, r)
        self.shape.finish(width=pen.width if pen else 0, color=pen.color if pen else None, fill=fill)

    def oval(self, r, pen: Pen) -> None:
        self.shape.draw_oval(pymupdf.Rect(*r))
        self.shape.finish(width=pen.width, color=pen.color)

    def arc(self, center: Pt, start: Pt, deg: float, pen: Pen) -> None:
        self.shape.draw_sector(center, start, deg, fullSector=False)
        self.shape.finish(width=pen.width, color=pen.color)

    def text(self, p: Pt, s: str, size: float = 6.75, rotate: int = 0, color=BLACK) -> None:
        """Text with its baseline start at ``p`` (rotate 90: reading bottom-to-top, 270: top-to-bottom)."""
        if self.type3:
            self._t3_text(p, s, size, rotate)
            return
        self.page.insert_text(p, s, fontsize=size, fontname="helv", rotate=rotate, color=color)

    @staticmethod
    def tw(s: str, size: float = 6.75) -> float:
        return pymupdf.get_text_length(s, fontname="helv", fontsize=size)

    def ctext(self, c: Pt, s: str, size: float = 6.75) -> None:
        """Horizontally centred text, vertically centred on c (cap height)."""
        self.text((c[0] - self.tw(s, size) / 2, c[1] + 0.36 * size), s, size)

    # ------------------------------------------------------------------ Type3 text
    def _t3_text(self, p: Pt, s: str, size: float, rotate: int) -> None:
        y = self.H - p[1]
        x = p[0]
        if rotate == 0:
            m = f"1 0 0 1 {x:.3f} {y:.3f}"
        elif rotate == 90:
            m = f"0 1 -1 0 {x:.3f} {y:.3f}"
        else:
            m = f"0 -1 1 0 {x:.3f} {y:.3f}"
        esc = s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)").replace("Ø", "\\330")
        self._t3_ops.append(f"BT /T3a {size:g} Tf {m} Tm ({esc}) Tj ET")

    def _flush_type3(self) -> None:
        if not self._t3_ops:
            return
        doc, page = self.doc, self.page
        glyph_names = {32: "space", 34: "quotedbl", 35: "numbersign", 38: "ampersand", 39: "quotesingle",
                       40: "parenleft", 41: "parenright", 44: "comma", 45: "hyphen", 46: "period", 47: "slash",
                       58: "colon", 61: "equal", 216: "Oslash"}
        for c, n in zip(range(48, 58), ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight",
                                         "nine"]):
            glyph_names[c] = n
        for c in range(65, 91):
            glyph_names[c] = chr(c)
        procs = {}
        for code, n in glyph_names.items():
            w = 300 if n == "space" else (220 if n in ("quotedbl", "quotesingle", "period", "comma", "colon") else 560)
            body = f"{w} 0 d0\n" if n == "space" else f"{w} 0 0 0 {w} 700 d1\n{0.1 * w:.0f} 0 {0.8 * w:.0f} 700 re f\n"
            x = doc.get_new_xref()
            doc.update_object(x, "<<>>")
            doc.update_stream(x, body.encode())
            procs[n] = (x, w)
        cp = " ".join(f"/{n} {x} 0 R" for n, (x, _) in procs.items())
        diffs = " ".join(f"{c} /{n}" for c, n in sorted(glyph_names.items()))
        widths = " ".join(str(procs[glyph_names[c]][1]) if c in glyph_names else "0" for c in range(32, 217))
        fx = doc.get_new_xref()
        doc.update_object(fx, f"<< /Type /Font /Subtype /Type3 /FontBBox [0 0 0 0] /FontMatrix [0.001 0 0 0.001 0 0]"
                              f" /CharProcs << {cp} >> /Encoding << /Type /Encoding /Differences [{diffs}] >>"
                              f" /FirstChar 32 /LastChar 216 /Widths [{widths}] /Resources << >> >>")
        page.insert_text((1, 1), " ", fontsize=1)  # make sure the page has a font resource dict
        r = doc.xref_get_key(page.xref, "Resources")
        fd = doc.xref_get_key(page.xref, "Resources/Font")
        if fd[0] == "xref":
            doc.xref_set_key(int(fd[1].split()[0]), "T3a", f"{fx} 0 R")
        elif r[0] == "xref":
            doc.xref_set_key(int(r[1].split()[0]), "Font/T3a", f"{fx} 0 R")
        else:
            doc.xref_set_key(page.xref, "Resources/Font/T3a", f"{fx} 0 R")
        cx = doc.get_new_xref()
        doc.update_object(cx, "<<>>")
        doc.update_stream(cx, ("q 0 g\n" + "\n".join(self._t3_ops) + "\nQ\n").encode("latin-1"))
        c = doc.xref_get_key(page.xref, "Contents")
        if c[0] == "array":
            doc.xref_set_key(page.xref, "Contents", c[1][:-1] + f" {cx} 0 R]")
        else:
            doc.xref_set_key(page.xref, "Contents", f"[{c[1]} {cx} 0 R]")

    # ------------------------------------------------------------------ pipes
    def add_run(self, run: Run) -> Run:
        self.runs.append(run)
        return run

    def draw_run(self, run: Run) -> None:
        pts = run.pts
        prims: list[tuple] = []  # ('L', a, b) | ('C', a, corner, b)
        cur = pts[0]
        for i in range(1, len(pts)):
            a, b = pts[i - 1], pts[i]
            if i < len(pts) - 1 and run.fillet > 0:
                c = pts[i + 1]
                r = min(run.fillet, dist(a, b) / 2.5, dist(b, c) / 2.5)
                u1, u2 = unit(a, b), unit(b, c)
                t1 = (b[0] - u1[0] * r, b[1] - u1[1] * r)
                t2 = (b[0] + u2[0] * r, b[1] + u2[1] * r)
                prims.append(("L", cur, t1))
                prims.append(("C", t1, b, t2))
                cur = t2
            else:
                prims.append(("L", cur, b))
                cur = b
        # gaps (labels breaking the line, gas letters, trimmed walls) on straight parts
        for (gc, half) in run.gaps:
            out = []
            for pr in prims:
                if pr[0] == "L" and on_segment(gc, pr[1], pr[2], tol=0.6) is not None:
                    u = unit(pr[1], pr[2])
                    g0 = (gc[0] - u[0] * half, gc[1] - u[1] * half)
                    g1 = (gc[0] + u[0] * half, gc[1] + u[1] * half)
                    out.append(("L", pr[1], g0))
                    out.append(("L", g1, pr[2]))
                else:
                    out.append(pr)
            prims = out
        sh = self.shape
        for pr in prims:
            if pr[0] == "L":
                a, b = pr[1], pr[2]
                n = max(1, int(dist(a, b) // 36))  # many-vertex polyline (LWPOLYLINE-like)
                for k in range(n):
                    sh.draw_line(lerp(a, b, k / n), lerp(a, b, (k + 1) / n))
            else:
                sh.draw_curve(pr[1], pr[2], pr[3])
        sh.finish(width=run.pen.width, color=run.pen.color, dashes=run.pen.dashes, lineCap=run.pen.cap,
                  closePath=False)

    def gas_letters(self, run: Run, every: float = 80.0, size: float = 6.0) -> None:
        """Interrupt the gas line with 'G' letters along its straight parts."""
        for a, b in zip(run.pts[:-1], run.pts[1:]):
            L = dist(a, b)
            n = int(L // every)
            for k in range(1, n + 1):
                t = k / (n + 1)
                c = lerp(a, b, t)
                if min(dist(c, a), dist(c, b)) < 20:
                    continue
                run.gaps.append((c, 5.0))
                horiz = abs(b[1] - a[1]) < 1e-6
                if horiz:
                    self.ctext(c, "G", size)
                else:
                    self.text((c[0] + 0.36 * size, c[1] + self.tw("G", size) / 2), "G", size, rotate=90)

    # ------------------------------------------------------------------ labels
    def label_on(self, run: Run, at: Pt, text: str, mode: str, size: float = 6.75, **kw) -> None:
        """Place a pipe label at point ``at`` on ``run``.

        modes: 'above0' (baseline on the pipe edge, no gap), 'below0' (cap line on the pipe edge),
        'split' (size above, system below: text='2"|V'), 'rot90' / 'rot270' (rotated along a vertical
        pipe, left side), 'break' (inline, pipe gap), 'leader' (multileader; kw: dx, dy, term)."""
        half_w = run.pen.width / 2
        w = self.tw(text, size)
        x, y = at
        if mode == "above0":
            self.text((x - w / 2, y - half_w), text, size)
        elif mode == "below0":
            self.text((x - w / 2, y + half_w + 0.72 * size), text, size)
        elif mode == "split":
            top, bot = text.split("|")
            self.text((x - self.tw(top, size) / 2, y - half_w - 1.0), top, size)
            self.text((x - self.tw(bot, size) / 2, y + half_w + 1.0 + 0.72 * size), bot, size)
            text = f"{top} {bot}"
        elif mode == "rot90":  # reading bottom-to-top, left of the pipe, baseline 1pt off the pipe
            self.text((x - half_w - 1.0, y + w / 2), text, size, rotate=90)
        elif mode == "rot270":  # reading top-to-bottom, right of the pipe
            self.text((x + half_w + 1.0, y - w / 2), text, size, rotate=270)
        elif mode == "break":
            vertical = any(abs(a[0] - b[0]) < 1e-6 and on_segment(at, a, b, 0.6) is not None
                           for a, b in zip(run.pts[:-1], run.pts[1:]))
            run.gaps.append((at, w / 2 + 2.5))
            if vertical:
                self.text((x + 0.36 * size, y + w / 2), text, size, rotate=90)
            else:
                self.text((x - w / 2, y + 0.36 * size), text, size)
        elif mode == "leader":
            dx, dy = kw.get("dx", 40.0), kw.get("dy", -40.0)
            elbow = (x + dx, y + dy)
            land = 8.0 if dx >= 0 else -8.0
            end = (elbow[0] + land, elbow[1])
            pen = Pen(0.3)
            self.stroke([at, elbow, end], pen)
            if kw.get("term", "arrow") == "arrow":
                u = unit(elbow, at)
                base = (at[0] - u[0] * 5.0, at[1] - u[1] * 5.0)
                tri = [at, (base[0] - u[1] * 1.6, base[1] + u[0] * 1.6), (base[0] + u[1] * 1.6, base[1] - u[0] * 1.6)]
                self.stroke(tri, pen, closed=True, fill=BLACK)
            else:
                self.circle(at, 1.3, None, fill=BLACK)
            tx = end[0] + 1.5 if dx >= 0 else end[0] - 1.5 - w
            self.text((tx, end[1] + 0.36 * size), text, size)
        self.labels.append({"text": text, "mode": mode, "pipe_id": run.name, "system": run.system,
                            "size_in": run.size, "x": x, "y": y})

    # ------------------------------------------------------------------ fixtures
    def fixture(self, ftype: str, bbox, tag_bbox, view: View) -> None:
        self.fixtures.append({"bbox": [round(v, 2) for v in bbox], "type": ftype, "tag": None,
                              "tag_bbox": [round(v, 2) for v in tag_bbox] if tag_bbox else None,
                              "view_index": view.index, "counted": view.counted})

    # ------------------------------------------------------------------ truth
    def fittings(self) -> list[dict]:
        out: list[dict] = []
        for r in self.runs:
            for a, b, c in zip(r.pts[:-2], r.pts[1:-1], r.pts[2:]):
                d = deflection(a, b, c)
                t = "elbow_90" if abs(d - 90) <= 12 else "elbow_45" if abs(d - 45) <= 12 else "elbow_other"
                if d > 6:
                    out.append(self._fit(b, t, r))
        # run ends on another run's interior -> tee / wye; end-to-end joints
        ends: dict[tuple, list] = {}
        for r in self.runs:
            for k, p in ((0, r.pts[0]), (-1, r.pts[-1])):
                hit = None
                for o in self.runs:
                    if o is r or o.view is not r.view or FAMILY[o.system] != FAMILY[r.system]:
                        continue
                    for a, b in zip(o.pts[:-1], o.pts[1:]):
                        if on_segment(p, a, b, tol=0.6) is not None:
                            hit = (o, a, b)
                            break
                    if hit:
                        break
                if hit:
                    o, a, b = hit
                    nb = r.pts[1] if k == 0 else r.pts[-2]
                    ang = math.degrees(math.acos(abs(sum(x * y for x, y in zip(unit(a, b), unit(p, nb))))))
                    out.append(self._fit(p, "tee" if ang > 67 else "wye", r))
                else:
                    ends.setdefault((round(p[0], 1), round(p[1], 1)), []).append((r, k))
        for key, lst in ends.items():
            if len(lst) == 2:
                (r1, k1), (r2, k2) = lst
                if FAMILY[r1.system] != FAMILY[r2.system]:
                    continue
                n1 = r1.pts[1] if k1 == 0 else r1.pts[-2]
                n2 = r2.pts[1] if k2 == 0 else r2.pts[-2]
                d = deflection(n1, key, n2)
                if d < 6:
                    if r1.size != r2.size:
                        out.append(self._fit(key, "reducer", r1, r2.size))
                else:
                    out.append(self._fit(key, "elbow_90" if abs(d - 90) <= 12 else "elbow_45", r1))
            elif len(lst) == 3:
                out.append(self._fit(key, "tee", lst[0][0]))
        out.extend(self.extra_fittings)
        return out

    @staticmethod
    def _fit(p: Pt, t: str, r: Run, size2: Optional[float] = None) -> dict:
        return {"x": round(p[0], 3), "y": round(p[1], 3), "type": t, "system": r.system, "size_in": r.size,
                "size2_in": size2, "existing": r.existing, "view_index": r.view.index, "counted": r.view.counted,
                "pipe_ids": [r.name]}

    def finish(self, description: str, draw_runs: bool = True) -> None:
        for r in self.runs:
            if r.pen.gas_letters:
                self.gas_letters(r)
        if draw_runs:
            for r in self.runs:
                self.draw_run(r)
        self.shape.commit()
        self._flush_type3()
        pdf = OUT / f"{self.name}.pdf"
        self.doc.save(pdf, garbage=3, deflate=True)
        pipes = []
        for r in self.runs:
            L = polylen(r.pts)
            pipes.append({"id": r.name, "view_index": r.view.index, "system": r.system, "size_in": r.size,
                          "existing": r.existing, "points": [[round(x, 3), round(y, 3)] for x, y in r.pts],
                          "length_ft": round(L / r.view.ppf, 3) if r.view.ppf else None,
                          "counted": r.view.counted, "labeled": r.labeled})
        lf_sys: dict[str, float] = {}
        for p in pipes:
            if p["counted"] and p["length_ft"]:
                lf_sys[p["system"]] = round(lf_sys.get(p["system"], 0) + p["length_ft"], 3)
        page = {
            "index": 0, "sheet_number": self.number, "title": self.title, "discipline": "plumbing",
            "sheet_type": self.sheet_type, "page_width": self.W, "page_height": self.H, "rotation": 0,
            "views": [{"index": v.index, "title": v.title, "number": str(v.index + 1), "kind": v.kind,
                       "bbox": [round(c, 2) for c in v.bbox], "pts_per_ft": v.ppf, "nts": v.ppf is None,
                       "scale_text": v.scale_text, "counted": v.counted} for v in self.views],
            "pipes": pipes, "fittings": self.fittings(), "fixtures": self.fixtures, "labels": self.labels,
            "crossings": [], "aggregates": {"lf_by_system": lf_sys},
        }
        truth = {"schema_version": 1, "generator": "holdout/gen_holdout.py", "name": self.name,
                 "pdf": pdf.name, "description": description, "variant": self.name, "page_count": 1,
                 "pages": [page], "aggregates": {"lf_by_system": lf_sys}}
        (OUT / f"{self.name}.truth.json").write_text(json.dumps(truth, indent=1))


# ============================================================================ shared furniture

def border_and_titleblock(s: Sheet, firm: str = "HOLDOUT ENGINEERING GROUP", scale_note: str = "As indicated",
                          strip: float = 250.0) -> None:
    W, H = s.W, s.H
    s.rect((36, 36, W - 36, H - 36), Pen(1.4))
    x0 = W - 36 - strip
    s.line((x0, 36), (x0, H - 36), Pen(1.0))
    y = 70
    s.text((x0 + 12, y), firm, 9)
    s.text((x0 + 12, y + 14), "1200 MARKET STREET, SUITE 400", 6)
    s.line((x0, y + 30), (W - 36, y + 30), Pen(0.5))
    s.text((x0 + 12, y + 50), "PROJECT", 5.5)
    s.text((x0 + 12, y + 64), "RIVERSIDE COMMUNITY CLINIC", 8)
    s.text((x0 + 12, y + 76), "TENANT IMPROVEMENT", 8)
    s.line((x0, y + 90), (W - 36, y + 90), Pen(0.5))
    # revisions
    s.text((x0 + 12, y + 110), "REVISIONS", 5.5)
    for k in range(3):
        s.line((x0, y + 122 + 14 * k), (W - 36, y + 122 + 14 * k), Pen(0.25))
    s.text((x0 + 12, y + 132), "1    PERMIT SET    03/14/2026", 6)
    yb = H - 36 - 230
    s.line((x0, yb), (W - 36, yb), Pen(0.5))
    s.text((x0 + 12, yb + 16), "PROJECT NO.", 5.5)
    s.text((x0 + 100, yb + 16), "2026-117", 7)
    s.text((x0 + 12, yb + 34), "DATE", 5.5)
    s.text((x0 + 100, yb + 34), "03/14/2026", 7)
    s.text((x0 + 12, yb + 52), "SCALE", 5.5)
    s.text((x0 + 100, yb + 52), scale_note, 7)
    s.line((x0, yb + 64), (W - 36, yb + 64), Pen(0.5))
    s.text((x0 + 12, yb + 80), "SHEET TITLE", 5.5)
    words = s.title.split(" ")
    lines, cur = [], ""
    for wd in words:
        if s.tw(cur + " " + wd, 11) > strip - 30 and cur:
            lines.append(cur)
            cur = wd
        else:
            cur = (cur + " " + wd).strip()
    lines.append(cur)
    for k, ln in enumerate(lines):
        s.text((x0 + 12, yb + 100 + 15 * k), ln, 11)
    s.line((x0, yb + 150), (W - 36, yb + 150), Pen(0.5))
    s.text((x0 + 12, yb + 164), "SHEET NUMBER", 5.5)
    s.text((x0 + 40, yb + 205), s.number, 28)


def revit_view_title(s: Sheet, v: View, at: Pt, length: float = 330.0, scale: bool = True) -> None:
    """Revit-style title: bubble with view number, title text on top of a long rule, scale under it."""
    x, y = at
    s.circle((x + 14, y), 13, Pen(0.6))
    s.line((x + 1, y), (x + 27, y), Pen(0.4))
    s.ctext((x + 14, y - 6), str(v.index + 1), 8)
    s.ctext((x + 14, y + 6), s.number, 5.5)
    s.line((x + 27, y), (x + 27 + length, y), Pen(1.0))
    s.text((x + 34, y - 4), v.title, 11)
    if scale and v.scale_text:
        s.text((x + 34, y + 11), v.scale_text, 7)


def walls_rect(s: Sheet, v: View, x0, y0, x1, y1, t: float = 0.5, pen: Pen = Pen(0.5, GRAY)) -> None:
    """Exterior wall as two concentric rectangles (t = thickness, ft)."""
    a, b = v.p(x0, y0), v.p(x1, y1)
    c, d = v.p(x0 + t, y0 + t), v.p(x1 - t, y1 - t)
    s.rect((a[0], a[1], b[0], b[1]), pen)
    s.rect((c[0], c[1], d[0], d[1]), pen)


def wall_h(s: Sheet, v: View, x0, x1, y, t=0.4, pen=Pen(0.4, GRAY)) -> None:
    s.line(v.p(x0, y), v.p(x1, y), pen)
    s.line(v.p(x0, y + t), v.p(x1, y + t), pen)


def wall_v(s: Sheet, v: View, x, y0, y1, t=0.4, pen=Pen(0.4, GRAY)) -> None:
    s.line(v.p(x, y0), v.p(x, y1), pen)
    s.line(v.p(x + t, y0), v.p(x + t, y1), pen)


def wc_symbol(s: Sheet, c: Pt, f: float, rot_up: bool = True) -> tuple:
    """Water closet: tank rectangle + elongated bowl, back against a wall above (y-). Returns bbox."""
    pen = Pen(0.35, (0.25, 0.25, 0.25))
    tw, th = 1.7 * f, 0.7 * f
    bw, bh = 1.25 * f, 1.8 * f
    x, y = c
    s.rect((x - tw / 2, y, x + tw / 2, y + th), pen)
    s.oval((x - bw / 2, y + th, x + bw / 2, y + th + bh), pen)
    return (x - tw / 2, y, x + tw / 2, y + th + bh)


def lav_symbol(s: Sheet, c: Pt, f: float) -> tuple:
    pen = Pen(0.35, (0.25, 0.25, 0.25))
    w, h = 1.6 * f, 1.4 * f
    x, y = c
    s.rect((x - w / 2, y, x + w / 2, y + h), pen)
    s.oval((x - 0.55 * f, y + 0.25 * f, x + 0.55 * f, y + 1.15 * f), pen)
    return (x - w / 2, y, x + w / 2, y + h)


def split_tag(s: Sheet, c: Pt, top: str, bot: str, r: float = 9.0) -> tuple:
    s.circle(c, r, Pen(0.4))
    s.line((c[0] - r, c[1]), (c[0] + r, c[1]), Pen(0.4))
    s.ctext((c[0], c[1] - r * 0.42), top, 5.5)
    s.ctext((c[0], c[1] + r * 0.45), bot, 5.5)
    return (c[0] - r, c[1] - r, c[0] + r, c[1] + r)


def circle_tag(s: Sheet, c: Pt, txt: str, r: float = 8.0) -> tuple:
    s.circle(c, r, Pen(0.4))
    s.ctext(c, txt, 5.5)
    return (c[0] - r, c[1] - r, c[0] + r, c[1] + r)


def hex_tag(s: Sheet, c: Pt, txt: str, r: float = 10.0) -> tuple:
    pts = [(c[0] + r * math.cos(math.radians(60 * k)), c[1] + r * math.sin(math.radians(60 * k))) for k in range(6)]
    s.stroke(pts + [pts[0]], Pen(0.4), closed=True)
    s.ctext(c, txt, 5.5)
    return (c[0] - r, c[1] - r, c[0] + r, c[1] + r)


# ============================================================================ H1

def build_h1() -> None:
    s = Sheet("holdout_h1_cad", 2592.0, 1728.0, "P-101", "LEVEL 1 PLUMBING PLAN", "plan")
    border_and_titleblock(s)
    v = View(0, "LEVEL 1 PLUMBING PLAN", "plan", (150.0, 160.0), 18.0, '1/4" = 1\'-0"', True)
    s.views.append(v)
    f = v.ppf
    v.bbox = [v.p(-2, -2)[0], v.p(-2, -2)[1], v.p(96, 66)[0], v.p(96, 66)[1]]
    # ---- architecture (light)
    walls_rect(s, v, 0, 0, 94, 64, 0.67)
    wall_h(s, v, 0.67, 52, 16)
    wall_v(s, v, 52, 0.67, 16)
    wall_v(s, v, 44, 16, 50)
    wall_h(s, v, 44, 93.3, 50)
    for k, (x, y, nm, no) in enumerate([(20, 8, "MECH", "101"), (70, 8, "CORRIDOR", "102"), (24, 56, "MEN", "103"),
                                         (68, 58, "STAFF", "104")]):
        s.ctext(v.p(x, y), nm, 8)
        s.ctext(v.p(x, y + 1.2), no, 7)
    # door swings
    for (x, y) in [(46, 16.2), (60, 50.2)]:
        c = v.p(x, y)
        s.line(c, (c[0], c[1] + 3 * f), Pen(0.3, GRAY))
        s.arc(c, (c[0], c[1] + 3 * f), -90, Pen(0.25, GRAY))
    # ---- pens (monochrome; told apart by weight / linetype; legend on the sheet)
    SAN = Pen(1.2)
    VENT = Pen(0.6, dashes="[10 3 1.5 3] 0")
    CW = Pen(0.6)
    HW = Pen(0.6, dashes="[6 4] 0", cap=1)
    HWR = Pen(0.5, dashes="[8 3 0 3 0 3] 0", cap=1)
    GAS = Pen(0.6, gas_letters=True)
    R = 8.0
    # ---- sanitary
    san_main = s.add_run(Run("san_main", "SAN", 4.0, [v.p(10, 40), v.p(76, 40), v.p(76, 58)], v, SAN, fillet=R))
    san_wc = [s.add_run(Run(f"san_wc{k}", "SAN", 2.0, [v.p(x, 32), v.p(x, 40)], v, SAN, labeled=k < 2))
              for k, x in enumerate((20, 28, 36))]
    san_fd = s.add_run(Run("san_fd", "SAN", 3.0, [v.p(50, 34), v.p(50, 40)], v, SAN))
    san_lav = [s.add_run(Run(f"san_lav{k}", "SAN", 1.5, [v.p(x, 46), v.p(x, 40)], v, SAN)) for k, x in enumerate((58, 70))]
    # ---- vent (dash-dot)
    vent_main = s.add_run(Run("vent_main", "VENT", 2.0, [v.p(16, 26), v.p(60, 26), v.p(60, 8)], v, VENT, fillet=R))
    vent_br = [s.add_run(Run(f"vent_wc{k}", "VENT", 1.5, [v.p(x, 30), v.p(x, 26)], v, VENT, labeled=k < 2))
               for k, x in enumerate((18.5, 26.5, 34.5))]
    # ---- cold water
    cw_a = s.add_run(Run("cw_main_a", "CW", 1.5, [v.p(85, 52), v.p(85, 20), v.p(44, 20)], v, CW, fillet=R))
    cw_b = s.add_run(Run("cw_main_b", "CW", 1.25, [v.p(44, 20), v.p(16, 20)], v, CW))
    cw_br = [s.add_run(Run(f"cw_wc{k}", "CW", 1.0, [v.p(x, 20), v.p(x, 29)], v, CW, labeled=k < 2))
             for k, x in enumerate((21.5, 29.5, 37.5))]
    # ---- hot water (round-cap dashes), return (dash-dot-dot with round dots)
    hw = s.add_run(Run("hw_main", "HW", 0.75, [v.p(88, 24), v.p(64, 24), v.p(64, 44)], v, HW, fillet=R))
    hw_hdr = s.add_run(Run("hw_hdr", "HW", 0.5, [v.p(59, 44), v.p(71, 44)], v, HW))
    hwr = s.add_run(Run("hwr", "HWR", 0.5, [v.p(62.5, 42.5), v.p(62.5, 25.5), v.p(88, 25.5)], v, HWR, fillet=R))
    # ---- gas (--G--G--)
    gas = s.add_run(Run("gas", "GAS", 1.0, [v.p(89, 57), v.p(75, 57), v.p(75, 51)], v, GAS, fillet=R))

    # ---- labels
    s.label_on(san_main, v.p(16, 40), '4" SAN', "above0")
    s.label_on(san_main, v.p(46, 40), '4" W', "above0")
    s.label_on(san_main, v.p(76, 50), '4" SAN', "rot90")
    for r in san_wc[:2]:
        s.label_on(r, v.p((r.pts[0][0] - v.origin[0]) / f, 36), '2" W', "rot90")
    s.label_on(san_fd, v.p(50, 37), '3" SAN', "rot90")
    for r in san_lav:
        s.label_on(r, v.p((r.pts[0][0] - v.origin[0]) / f, 43), '1-1/2" W', "rot90")
    s.label_on(vent_main, v.p(44, 26), '2"|V', "split")
    s.label_on(vent_main, v.p(60, 17), '2" V', "rot90")
    for r in vent_br[:2]:
        s.label_on(r, v.p((r.pts[0][0] - v.origin[0]) / f, 28), '1-1/2" V', "rot90")
    s.label_on(cw_a, v.p(85, 36), '1-1/2" CW', "leader", dx=50, dy=-30)
    s.label_on(cw_b, v.p(24, 20), '1-1/4" CW', "leader", dx=-30, dy=-55)
    s.label_on(cw_br[0], v.p(21.5, 23), '1" CW', "leader", dx=-55, dy=10, term="arrow")
    s.label_on(cw_br[1], v.p(29.5, 23), '1" CW', "leader", dx=45, dy=-12, term="dot")
    s.label_on(hw, v.p(76, 24), '3/4"Ø HW', "above0")
    s.label_on(hw_hdr, v.p(68, 44), '1/2"Ø HW', "below0")
    s.label_on(hwr, v.p(74, 25.5), '1/2" HWR', "below0")
    s.label_on(gas, v.p(84, 57), '1" GAS', "above0")

    # ---- fixtures
    for k, x in enumerate((20, 28, 36)):
        bb = wc_symbol(s, v.p(x - 0.1, 30.2), f)  # tank at y=30.2..30.9, bowl to 32.7
        tb = split_tag(s, v.p(x + 2.6, 34.2), "WC", "1")
        s.fixture("water_closet", bb, tb, v)
    for x in (58, 70):
        bb = lav_symbol(s, v.p(x, 46.2), f)
        tb = split_tag(s, v.p(x + 2.4, 49.0), "L", "1")
        s.fixture("lavatory", bb, tb, v)
    c = v.p(50, 33.3)
    s.circle(c, 0.5 * f, Pen(0.35, (0.25, 0.25, 0.25)))
    s.line((c[0] - 0.35 * f, c[1] - 0.35 * f), (c[0] + 0.35 * f, c[1] + 0.35 * f), Pen(0.25))
    s.line((c[0] - 0.35 * f, c[1] + 0.35 * f), (c[0] + 0.35 * f, c[1] - 0.35 * f), Pen(0.25))
    tb = circle_tag(s, v.p(52.2, 31.8), "FD")
    s.fixture("floor_drain", (c[0] - 0.5 * f, c[1] - 0.5 * f, c[0] + 0.5 * f, c[1] + 0.5 * f), tb, v)
    wh = v.p(90, 22)
    s.circle(wh, 1.4 * f, Pen(0.5))
    tb = hex_tag(s, v.p(90, 17.6), "WH")
    s.fixture("water_heater", (wh[0] - 1.4 * f, wh[1] - 1.4 * f, wh[0] + 1.4 * f, wh[1] + 1.4 * f), tb, v)

    # ---- legend (outside the plan, inside the drawing area)
    lx, ly = 1960.0, 140.0
    s.text((lx, ly), "PLUMBING LEGEND", 9)
    s.line((lx, ly + 3), (lx + 110, ly + 3), Pen(0.5))
    rows = [(SAN, "SANITARY WASTE BELOW FLOOR"), (VENT, "VENT"), (CW, "DOMESTIC COLD WATER"),
            (HW, "DOMESTIC HOT WATER"), (HWR, "DOMESTIC HOT WATER RETURN"), (GAS, "NATURAL GAS")]
    for k, (pen, desc) in enumerate(rows):
        y = ly + 26 + 20 * k
        if pen.gas_letters:
            s.line((lx, y), (lx + 25, y), Pen(pen.width))
            s.ctext((lx + 30, y), "G", 6)
            s.line((lx + 35, y), (lx + 60, y), Pen(pen.width))
        else:
            s.line((lx, y), (lx + 60, y), pen)
        s.text((lx + 72, y + 2.4), desc, 6.75)
    # general notes
    ny = 420.0
    s.text((lx, ny), "GENERAL NOTES", 9)
    for k, ln in enumerate(["1. ALL SANITARY PIPING BELOW SLAB SHALL BE PVC DWV.",
                            "2. DOMESTIC WATER PIPING SHALL BE TYPE L COPPER.",
                            "3. COORDINATE ALL PENETRATIONS WITH STRUCTURAL."]):
        s.text((lx, ny + 16 + 11 * k), ln, 6)
    revit_view_title(s, v, (v.p(0, 68)[0], v.p(0, 68)[1] + 10))
    s.finish("H1: CAD conventions (labels above w/o gap, leaders, rotated, split, fillets, linetypes + legend)")


# ============================================================================ H2

def build_h2() -> None:
    s = Sheet("holdout_h2_metric", 3024.0, 2160.0, "P-201", "LEVEL 2 PLUMBING PLANS", "plan")
    border_and_titleblock(s, scale_note="As indicated", strip=270.0)
    SAN = Pen(0.9, (0.0, 0.5, 0.0))
    VENT = Pen(0.5, (0.8, 0.0, 0.8), dashes="[9 4.5] 0")
    CW = Pen(0.5, (0.0, 0.55, 0.95))
    HW = Pen(0.5, (0.9, 0.0, 0.0))
    SD = Pen(0.9, (0.45, 0.2, 0.0))
    sleeve = Pen(0.3)

    # ---- view 1: 1:50 (17.28 pt/ft); model in feet
    v1 = View(0, "LEVEL 2 PLUMBING PLAN", "plan", (150.0, 200.0), 72 * 12 / 50, "1 : 50", True)
    s.views.append(v1)
    f = v1.ppf
    v1.bbox = [v1.p(-3, -3)[0], v1.p(-3, -3)[1], v1.p(95, 75)[0], v1.p(95, 75)[1]]
    walls_rect(s, v1, 0, 0, 92, 72, 0.82)
    wall_v(s, v1, 40, 0.82, 71.2, 0.5)
    wall_h(s, v1, 40.5, 91.2, 36, 0.5)
    # mm dimensions
    dp = Pen(0.25, GRAY)
    y = v1.p(0, -1.8)[1]
    s.line((v1.p(0, 0)[0], y), (v1.p(40, 0)[0], y), dp)
    s.line((v1.p(40, 0)[0], y), (v1.p(92, 0)[0], y), dp)
    for xx in (0, 40, 92):
        s.line((v1.p(xx, 0)[0] - 3, y + 3), (v1.p(xx, 0)[0] + 3, y - 3), dp)
    s.ctext(((v1.p(0, 0)[0] + v1.p(40, 0)[0]) / 2, y - 6), "12192", 6.5)
    s.ctext(((v1.p(40, 0)[0] + v1.p(92, 0)[0]) / 2, y - 6), "15850", 6.5)
    s.ctext(v1.p(20, 30), "OPEN OFFICE", 8)
    s.ctext(v1.p(66, 18), "BREAK ROOM", 8)
    s.ctext(v1.p(66, 54), "STORAGE", 8)
    # storm (6" SD) along the north, through the wall at x=40 (sleeve), down to a break at the south
    sd = s.add_run(Run("sd_main", "STORM", 6.0, [v1.p(8, 6), v1.p(84, 6), v1.p(84, 66)], v1, SD))
    s.label_on(sd, v1.p(24, 6), '6" SD', "break")
    s.label_on(sd, v1.p(84, 50), '6" SD', "break")
    # SAN main with branches; crosses wall x=40 (sleeve)
    san = s.add_run(Run("san2_main", "SAN", 4.0, [v1.p(12, 40), v1.p(74, 40), v1.p(74, 64)], v1, SAN))
    s.label_on(san, v1.p(26, 40), '4" SAN', "break")
    san_b = s.add_run(Run("san2_sink", "SAN", 2.0, [v1.p(60, 28), v1.p(60, 40)], v1, SAN))
    s.label_on(san_b, v1.p(60, 33), '2" SAN', "break")
    vent = s.add_run(Run("vent2", "VENT", 2.0, [v1.p(62, 28), v1.p(62, 14), v1.p(30, 14)], v1, VENT))
    s.label_on(vent, v1.p(46, 14), '2" V', "break")
    cw = s.add_run(Run("cw2", "CW", 1.0, [v1.p(88, 24), v1.p(58, 24), v1.p(58, 28)], v1, CW))
    hw = s.add_run(Run("hw2", "HW", 0.75, [v1.p(88, 26), v1.p(64, 26), v1.p(64, 28)], v1, HW))
    s.label_on(cw, v1.p(74, 24), '1" CW', "break")
    s.label_on(hw, v1.p(76, 26), '3/4" HW', "break")
    # sleeves where pipes cross the wall at x=40.25 (pipe-centred rectangles, thin pen)
    for yy in (6, 40):
        a = v1.p(39.8, yy - 0.5)
        b = v1.p(41.2, yy + 0.5)
        s.rect((a[0], a[1], b[0], b[1]), sleeve)
    for xx in (84,):
        yy = 36.25
        a = v1.p(xx - 0.5, yy - 0.45)
        b = v1.p(xx + 0.5, yy + 0.95)
        s.rect((a[0], a[1], b[0], b[1]), sleeve)
    # break symbols (S-break) at the free ends of SD (south) and SAN (south): pipe continues off-plan
    for xx, yy, pen in ((84, 66, SD), (74, 64, SAN)):
        c = v1.p(xx, yy)
        s.shape.draw_bezier((c[0] - 4, c[1]), (c[0] - 4, c[1] + 4), (c[0], c[1] - 4), (c[0], c[1]))
        s.shape.draw_bezier((c[0], c[1]), (c[0], c[1] + 4), (c[0] + 4, c[1] - 4), (c[0] + 4, c[1]))
        s.shape.finish(width=pen.width, color=pen.color)
    # sink fixture with hexagon P-2 tag
    sk = v1.p(61, 27)
    s.rect((sk[0] - 1.2 * f, sk[1] - 1.0 * f, sk[0] + 1.2 * f, sk[1] + 1.0 * f), Pen(0.35, (0.25, 0.25, 0.25)))
    tb = hex_tag(s, v1.p(66.5, 30.5), "P-2")
    s.fixture("sink", (sk[0] - 1.2 * f, sk[1] - 1.0 * f, sk[0] + 1.2 * f, sk[1] + 1.0 * f), tb, v1)
    revit_view_title(s, v1, (v1.p(0, 76)[0], v1.p(0, 76)[1] + 18))

    # ---- view 2: enlarged toilet room 1:20 (43.2 pt/ft)
    v2 = View(1, "ENLARGED TOILET ROOM PLAN", "plan", (1950.0, 260.0), 72 * 12 / 20, "1 : 20", True)
    s.views.append(v2)
    g = v2.ppf
    v2.bbox = [v2.p(-1.5, -1.5)[0], v2.p(-1.5, -1.5)[1], v2.p(16.5, 22.5)[0], v2.p(16.5, 22.5)[1]]
    walls_rect(s, v2, 0, 0, 15, 21, 0.4)
    san_m = s.add_run(Run("san_t_main", "SAN", 4.0, [v2.p(2, 6), v2.p(12, 6), v2.p(12, 20)], v2, SAN))
    s.label_on(san_m, v2.p(12, 13), '4" SAN', "rot270")
    wcs = []
    for k, x in enumerate((3.5, 8.5)):
        r = s.add_run(Run(f"san_t_wc{k}", "SAN", 3.0, [v2.p(x, 2.6), v2.p(x, 6)], v2, SAN))
        wcs.append(r)
        bb = wc_symbol(s, v2.p(x, 0.42), g)
        tb = hex_tag(s, v2.p(x + 2.0, 1.6), "P-1")
        s.fixture("water_closet", bb, tb, v2)
    s.label_on(wcs[0], v2.p(3.5, 4.4), '3" SAN', "rot270")
    s.label_on(wcs[1], v2.p(8.5, 4.4), '3" SAN', "rot270")
    cwt = s.add_run(Run("cw_t", "CW", 1.0, [v2.p(14.5, 1.2), v2.p(2.5, 1.2)], v2, CW))
    s.label_on(cwt, v2.p(11.5, 1.2), '1" CW', "break")
    for k, x in enumerate((4.3, 9.3)):
        s.add_run(Run(f"cw_t_wc{k}", "CW", 1.0, [v2.p(x, 1.2), v2.p(x, 0.9)], v2, CW, labeled=False))
    vt = s.add_run(Run("vent_t", "VENT", 2.0, [v2.p(1.0, 9), v2.p(13.5, 9)], v2, VENT))
    s.label_on(vt, v2.p(6, 9), '2" V', "break")
    for k, x in enumerate((3.5, 8.5)):
        s.add_run(Run(f"vent_t_wc{k}", "VENT", 2.0, [v2.p(x - 0.7, 6.8), v2.p(x - 0.7, 9)], v2, VENT,
                      labeled=False))
    revit_view_title(s, v2, (v2.p(0, 23.5)[0], v2.p(0, 23.5)[1] + 18), length=300)

    # ---- fixture schedule (on the sheet)
    tx, ty = 1950.0, 1450.0
    s.text((tx, ty), "PLUMBING FIXTURE SCHEDULE", 9)
    cols = [("MARK", 0), ("DESCRIPTION", 60), ("CW", 330), ("HW", 380), ("W", 430), ("V", 480)]
    rows = [("P-1", "WATER CLOSET, FLOOR MOUNTED, FLUSH VALVE", '1"', "-", '3"', '2"'),
            ("P-2", "SINK, STAINLESS STEEL, SINGLE BOWL", '1/2"', '1/2"', '2"', '1-1/2"')]
    s.rect((tx - 4, ty + 8, tx + 520, ty + 8 + 18 * (len(rows) + 1)), Pen(0.45))
    for k in range(1, len(rows) + 1):
        s.line((tx - 4, ty + 8 + 18 * k), (tx + 520, ty + 8 + 18 * k), Pen(0.3))
    for name, dx in cols:
        s.text((tx + dx, ty + 21), name, 6.5)
        if dx:
            s.line((tx + dx - 6, ty + 8), (tx + dx - 6, ty + 8 + 18 * (len(rows) + 1)), Pen(0.3))
    for k, row in enumerate(rows):
        for (name, dx), cell in zip(cols, row):
            s.text((tx + dx, ty + 21 + 18 * (k + 1)), cell, 6.5)
    s.finish("H2: 42x30 sheet, 1:50 + 1:20 views, colour pens without legend, sleeves, break symbols, P-n tags")


# ============================================================================ H3

def build_h3() -> None:
    s = Sheet("holdout_h3_dense", 2592.0, 1728.0, "P-102", "LEVEL 1 PLUMBING PLAN - OVERALL", "plan", type3=True)
    border_and_titleblock(s)
    v = View(0, "OVERALL PLUMBING PLAN", "plan", (130.0, 150.0), 9.0, '1/8" = 1\'-0"', True)
    s.views.append(v)
    f = v.ppf
    W_FT, H_FT = 230, 150
    v.bbox = [v.p(-6, -6)[0], v.p(-6, -6)[1], v.p(W_FT + 4, H_FT + 4)[0], v.p(W_FT + 4, H_FT + 4)[1]]
    apen = Pen(0.25, GRAY)
    poche = (0.6, 0.6, 0.6)
    # column grid
    for k, gx in enumerate(range(0, W_FT + 1, 24)):
        s.line(v.p(gx, -4), v.p(gx, H_FT + 2), Pen(0.2, LGRAY, dashes="[12 3 2 3] 0"))
        s.circle(v.p(gx, -5.5), 7, Pen(0.3, GRAY))
        s.ctext(v.p(gx, -5.5), chr(65 + k), 6)
    for k, gy in enumerate(range(0, H_FT + 1, 30)):
        s.line(v.p(-4, gy), v.p(W_FT + 2, gy), Pen(0.2, LGRAY, dashes="[12 3 2 3] 0"))
    # dimensions (true ft-in) along the top
    dy = v.p(0, -2.5)[1]
    for gx in range(0, W_FT - 23, 24):
        a, b = v.p(gx, 0)[0], v.p(gx + 24, 0)[0]
        s.line((a, dy), (b, dy), Pen(0.2, GRAY))
        s.line((a - 2, dy + 2), (a + 2, dy - 2), Pen(0.2, GRAY))
        s.ctext(((a + b) / 2, dy - 4), "24'-0\"", 5.5)
    # rooms: a grid of offices with poche walls (filled), doors, furniture, tile hatch in wet rooms
    walls: list[tuple] = []  # (x0, y0, x1, y1) in ft (rectangles of wall poche)
    t = 0.5
    walls += [(0, 0, W_FT, t), (0, H_FT - t, W_FT, H_FT), (0, 0, t, H_FT), (W_FT - t, 0, W_FT, H_FT)]
    for gx in range(20, W_FT, 20):
        walls.append((gx, 0, gx + t, 60))
        walls.append((gx, 90, gx + t, H_FT))
    walls.append((0, 60, W_FT, 60 + t))
    walls.append((0, 90, W_FT, 90 + t))
    # pipes (drawn BEFORE the poche, so walls paint over them, as in real exports)
    SAN = Pen(0.9)
    CW = Pen(0.5)
    VENT = Pen(0.5, dashes="[6 3] 0")
    # SAN main down the corridor (y=75), branches into the wet rooms (pass under walls at y=60/90)
    san = s.add_run(Run("san3_main", "SAN", 6.0, [v.p(10, 75), v.p(220, 75)], v, SAN))
    s.label_on(san, v.p(32, 75), '6" SAN', "above0")
    s.label_on(san, v.p(150, 75), '6" SAN', "above0")
    brs = []
    for k, x in enumerate((50, 90, 130, 170)):
        y_end = 40 if k % 2 == 0 else 110
        r = s.add_run(Run(f"san3_b{k}", "SAN", 4.0, [v.p(x, y_end), v.p(x, 75)], v, SAN))
        brs.append(r)
        s.label_on(r, v.p(x, (y_end + 75) / 2 + (8 if k % 2 == 0 else -8)), '4" SAN', "rot90")
    cw = s.add_run(Run("cw3_main", "CW", 2.0, [v.p(225, 80), v.p(14, 80)], v, CW))
    s.label_on(cw, v.p(120, 80), '2" CW', "below0")
    s.label_on(cw, v.p(40, 80), '2" CW', "below0")
    cbr = []
    for k, x in enumerate((54, 94, 134, 174)):
        y_end = 44 if k % 2 == 0 else 106
        r = s.add_run(Run(f"cw3_b{k}", "CW", 1.0, [v.p(x, 80), v.p(x, y_end)], v, CW))
        cbr.append(r)
        s.label_on(r, v.p(x, (y_end + 80) / 2 + (6 if k % 2 == 0 else -6)), '1" CW', "rot90")
    vent = s.add_run(Run("vent3", "VENT", 3.0, [v.p(30, 70), v.p(200, 70)], v, VENT))
    s.label_on(vent, v.p(66, 70), '3" V', "above0")
    s.label_on(vent, v.p(146, 70), '3" V', "above0")
    # trimmed-at-wall convention for the CW branches: physical gaps where they pass the walls (y=60 / y=90)
    for r in cbr:
        x = r.pts[0][0]
        wy = v.p(0, 60.25)[1] if r.pts[-1][1] < r.pts[0][1] else v.p(0, 90.25)[1]
        r.gaps.append(((x, wy), 0.5 * t * f + 1.5))
    # draw pipes first (finish() draws runs last, so draw the wall poche through extra shapes after commit)
    # architecture linework (dense)
    for k in range(0, W_FT, 20):
        for (y0, y1) in ((0, 60), (90, H_FT)):
            # furniture: desks + chairs
            for j in range(2):
                dx0 = k + 3 + 9 * j
                s.rect((v.p(dx0, y0 + 6)[0], v.p(dx0, y0 + 6)[1], v.p(dx0 + 6, y0 + 9)[0], v.p(dx0 + 6, y0 + 9)[1]),
                       apen)
                s.circle(v.p(dx0 + 3, y0 + 11), 1.0 * f, apen)
            # door
            c = v.p(k + 15, 60 if y0 == 0 else 90.5)
            s.line(c, (c[0], c[1] + (-3 * f if y0 == 0 else 3 * f)), apen)
            s.arc(c, (c[0], c[1] + (-3 * f if y0 == 0 else 3 * f)), 90 if y0 == 0 else -90, apen)
            s.ctext(v.p(k + 10, (y0 + y1) / 2), "OFFICE", 6)
            s.ctext(v.p(k + 10, (y0 + y1) / 2 + 2.2), f"{100 + k // 20 + (0 if y0 == 0 else 50)}", 5.5)
    # tile hatch (45 deg, 1 ft spacing) in wet rooms x 40..60 and 160..180, y 0..60 / 90..150
    hp = Pen(0.15, LGRAY)
    for (x0, y0) in ((40, 0), (160, 0), (80, 90), (120, 90)):
        for d in range(-60, 20, 1):
            a = (x0 + max(0, d), y0 + max(0, -d))
            L = min(20 - max(0, d), 60 - max(0, -d))
            if L > 0:
                s.line(v.p(*a), v.p(a[0] + L, a[1] + L), hp)
    s.views[0].title = v.title
    revit_view_title(s, v, (v.p(0, H_FT + 8)[0], v.p(0, H_FT + 8)[1] + 6))
    # draw pipes now, then the wall poche over them
    for r in s.runs:
        s.draw_run(r)
    for (x0, y0, x1, y1) in walls:
        a, b = v.p(x0, y0), v.p(x1, y1)
        s.rect((a[0], a[1], b[0], b[1]), Pen(0.3, GRAY), fill=poche)
    s.finish("H3: 1/8\" dense architecture, poche walls over pipes, trimmed pipes at walls, Type3 text",
             draw_runs=False)


# ============================================================================ H4

def build_h4() -> None:
    s = Sheet("holdout_h4_riser", 2592.0, 1728.0, "P-501", "PLUMBING RISER DIAGRAMS", "riser")
    border_and_titleblock(s, scale_note="NONE")
    v = View(0, "SANITARY & VENT RISER DIAGRAM", "riser", (300.0, 300.0), None, "", False)
    s.views.append(v)
    v.bbox = [200.0, 200.0, 1100.0, 1300.0]
    SAN = Pen(1.0)
    VENT = Pen(0.5, dashes="[6 3] 0")
    CW = Pen(0.5)
    # floor lines
    for k, (y, nm) in enumerate(((300, "ROOF"), (650, "LEVEL 2"), (1000, "LEVEL 1"))):
        s.line((220, y), (1080, y), Pen(0.3, GRAY, dashes="[20 4 4 4] 0"))
        s.text((230, y - 4), nm, 7)
    stack = s.add_run(Run("r_stack", "SAN", 4.0, [(600.0, 640.0), (600.0, 1150.0), (950.0, 1150.0)], v, SAN))
    s.label_on(stack, (600.0, 900.0), '4" SAN', "rot90")
    vs = s.add_run(Run("r_vent", "VENT", 3.0, [(640.0, 260.0), (640.0, 1100.0)], v, VENT))
    s.label_on(vs, (640.0, 480.0), '3" V', "rot90")
    for k, y in enumerate((620.0, 970.0)):
        b = s.add_run(Run(f"r_br{k}", "SAN", 2.0, [(400.0, y), (600.0, y + 20)], v, SAN))
        s.ctext((390.0, y - 12), "WC", 6)
        s.label_on(b, (500.0, y + 10), '2" W', "above0")
        s.add_run(Run(f"r_vb{k}", "VENT", 1.5, [(420.0, y - 60), (640.0, y - 60)], v, VENT))
    s.ctext((640.0, 250.0), "VTR", 7)
    v2 = View(1, "DOMESTIC WATER RISER DIAGRAM", "riser", (1300.0, 300.0), None, "", False)
    s.views.append(v2)
    v2.bbox = [1250.0, 200.0, 2250.0, 1300.0]
    cwr = s.add_run(Run("r_cw", "CW", 1.5, [(1700.0, 1150.0), (1700.0, 640.0), (1450.0, 640.0)], v2, CW))
    s.label_on(cwr, (1700.0, 900.0), '1-1/2" CW', "rot90")
    for k, y in enumerate((990.0, 640.0)):
        s.line((1300, y + 10), (2200, y + 10), Pen(0.3, GRAY, dashes="[20 4 4 4] 0"))
    br = s.add_run(Run("r_cw_b", "CW", 1.0, [(1700.0, 990.0), (1950.0, 990.0)], v2, CW))
    s.label_on(br, (1830.0, 990.0), '1" CW', "above0")
    s.text((700.0, 1260.0), "SANITARY & VENT RISER DIAGRAM", 11)
    s.line((700.0, 1264.0), (1000.0, 1264.0), Pen(1.0))
    s.text((1600.0, 1260.0), "DOMESTIC WATER RISER DIAGRAM", 11)
    s.line((1600.0, 1264.0), (1900.0, 1264.0), Pen(1.0))
    s.finish("H4: 2-D diagram-style risers without a scale note (nothing may be measured)")


if __name__ == "__main__":
    build_h1()
    build_h2()
    build_h3()
    build_h4()
    print("wrote", sorted(p.name for p in OUT.glob("holdout_*")))
