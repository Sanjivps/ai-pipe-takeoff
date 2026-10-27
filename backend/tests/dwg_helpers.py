"""DWG twins of the synthetic DXF plans and the checks that a converted DWG reads like its DXF.

Used by tests/test_dwg_convert.py and scripts/eval_dwg.py. A DWG twin is written from a
synthetic DXF (tests/fixtures/cad/plumbing_dxf.py) by estimator-dwg2dxf ``--to-dwg``; the
DWG is converted back by the server's path (:func:`app.pipeline.dwg_convert.convert`), and
both DXFs are read by :mod:`app.pipeline.dxf_extract`. "Reads like" means: the same sheets
(size, exact viewport scales), per layer the same number of segments and the same length,
and the same text.
"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.pipeline import dwg_convert, dxf_extract

#: DWG versions written for the twins: 2000, 2004, 2010, 2013, 2018. R14 (AC1014) and 2007 (AC1021)
#: cannot be written correctly by ACadSharp; reading them is checked on AutoCAD's own samples
#: (scripts/eval_dwg.py --acad).
VERSIONS = dwg_convert.WRITABLE_VERSIONS
VERSION_NAMES = {"AC1014": "R14", "AC1015": "2000", "AC1018": "2004", "AC1021": "2007", "AC1024": "2010",
                 "AC1027": "2013", "AC1032": "2018"}
#: Relative length difference allowed per layer: the DXF's decimal coordinates can move the end of a
#: linetype dash by a rounding error (0.001 pt in 400 pt of dashed vent on Linux).
LENGTH_RTOL = 1e-5


@dataclass
class SheetSummary:
    width: float
    height: float
    scales: list[float]
    segments: Counter = field(default_factory=Counter)  # layer -> count
    length: Counter = field(default_factory=Counter)  # layer -> display points
    texts: Counter = field(default_factory=Counter)  # "text @ x,y" (first corner, 0.01) -> count
    warnings: list[str] = field(default_factory=list)


def summarize_pages(pages: list[Any]) -> list[SheetSummary]:
    out = []
    for p in pages:
        s = SheetSummary(round(p.width, 3), round(p.height, 3),
                         sorted(round(v.scale.pts_per_ft, 6) for v in (p.cad_views or [])))
        for seg in p.segments:
            layer = p.styles[seg.style].layer
            s.segments[layer] += 1
            s.length[layer] += math.dist((seg.x1, seg.y1), (seg.x2, seg.y2))
        s.texts.update(f"{t.text} @ {t.bbox[0]:.2f},{t.bbox[1]:.2f}" for t in p.texts)
        s.warnings = list(p.warnings)
        out.append(s)
    return out


def summarize(dxf: Path | str) -> list[SheetSummary]:
    return summarize_pages(dxf_extract.extract_pages(dxf_extract.read_dxf(dxf)))


#: Drawn differently when AutoCAD wrote the DXF (not a conversion loss): a MULTILEADER from
#: AutoCAD's proxy graphics there, from its own data here; a LEADER's hook stroke, which AutoCAD
#: adds as a vertex when it writes DXF.
ANNOTATION_TYPES = ("LEADER", "MULTILEADER", "MLEADER")


def summarize_model(dxf: Path | str, *, skip_types: tuple[str, ...] = (), fold_case: bool = False) -> SheetSummary:
    """Model space only, entity by entity (segments, length and text in model units, per layer).

    For AutoCAD's own DWG/DXF pairs, whose layouts show little of model space. ``skip_types``
    leaves entity types out; ``fold_case`` compares layer names case-blind (R14 upper-cases them).
    """
    import numpy as np

    doc = dxf_extract.read_dxf(dxf)
    reader = dxf_extract._Reader(doc)
    tol = reader._coarse_tol()
    s = SheetSummary(0.0, 0.0, [])
    for e in doc.modelspace():
        if e.dxftype() in skip_types:
            continue
        g = dxf_extract._Geom()
        dxf_extract._Walker(reader, g, tol).walk([e], np.eye(3), None, 0, frozenset())
        for i in range(len(g.x1)):
            layer = g.pens[g.path_pen[g.seg_path[i]]].layer
            layer = layer.upper() if fold_case else layer
            s.segments[layer] += 1
            s.length[layer] += math.dist((g.x1[i], g.y1[i]), (g.x2[i], g.y2[i]))
        s.texts.update(t[0] if fold_case else f"{t[0]} @ {t[1][0][0]:.2f},{t[1][0][1]:.2f}" for t in g.texts)
    return s


def differences(got: list[SheetSummary] | SheetSummary, want: list[SheetSummary] | SheetSummary,
                rtol: float = LENGTH_RTOL, *, exact: bool = True) -> list[str]:
    """What differs between two summaries (empty: they read the same).

    ``exact=False`` compares lengths (within ``rtol``) and the number of texts only, not the
    segment counts and strings: two saves of one drawing in different versions (curves flattened
    with another tolerance when the units differ, dimension text formatted per version).
    """
    if isinstance(got, SheetSummary):
        got, want = [got], [want]  # type: ignore[list-item]
    assert isinstance(got, list) and isinstance(want, list)
    diffs: list[str] = []
    if len(got) != len(want):
        return [f"{len(got)} sheets instead of {len(want)}"]
    for i, (a, b) in enumerate(zip(got, want)):
        tag = f"sheet {i + 1}"
        if (a.width, a.height) != (b.width, b.height):
            diffs.append(f"{tag}: size {a.width}x{a.height} instead of {b.width}x{b.height}")
        if a.scales != b.scales:
            diffs.append(f"{tag}: viewport scales {a.scales} instead of {b.scales}")
        for layer in sorted(set(a.segments) | set(b.segments)):
            if exact and a.segments[layer] != b.segments[layer]:
                diffs.append(f"{tag}: layer {layer}: {a.segments[layer]} segments instead of {b.segments[layer]}")
            la, lb = a.length[layer], b.length[layer]
            if abs(la - lb) > rtol * max(1.0, abs(lb)):
                diffs.append(f"{tag}: layer {layer}: length {la:.4f} instead of {lb:.4f}")
        if not exact and sum(a.texts.values()) != sum(b.texts.values()):
            diffs.append(f"{tag}: {sum(a.texts.values())} texts instead of {sum(b.texts.values())}")
        if exact and a.texts != b.texts:
            extra, missing = a.texts - b.texts, b.texts - a.texts
            diffs.append(f"{tag}: text differs (extra {dict(list(extra.items())[:5])}, "
                         f"missing {dict(list(missing.items())[:5])})")
    return diffs


def _as_autocad_writes_it(dxf: Path, out_dir: Path) -> Path:
    """A copy of an ezdxf DXF that ACadSharp's DXF reader takes in fully: each ATTRIB (and its
    SEQEND) owned by its INSERT, as AutoCAD writes it (ezdxf names the layout as the owner, and the
    reader then loses them), saved as DXF 2013 (see below). Only the twins' input: the DWG intake
    never reads DXF with ACadSharp."""
    import ezdxf

    doc = ezdxf.readfile(dxf)
    for space in [*doc.layouts, *doc.blocks]:
        for insert in space.query("INSERT"):
            for attrib in insert.attribs:
                attrib.dxf.owner = insert.dxf.handle
            if insert.attribs and getattr(insert, "seqend", None) is not None:
                insert.seqend.dxf.owner = insert.dxf.handle
    # ezdxf writes R2018 ATTRIBs with an extra group 72 (0) in the AcDbAttribute subclass, which
    # ACadSharp's DXF reader takes for the horizontal alignment: R2013 has no such group.
    if doc.dxfversion > "AC1027":
        doc.dxfversion = "AC1027"
    out = out_dir / f"{dxf.stem}.acad.dxf"
    doc.saveas(out)
    return out


def make_twin(dxf: Path, version: str, out_dir: Path) -> Path:
    """``<stem>.<version>.dwg`` written from ``dxf``."""
    dwg = out_dir / f"{dxf.stem}.{version}.dwg"
    dwg_convert.to_dwg(_as_autocad_writes_it(dxf, out_dir), dwg, version)
    assert dwg.read_bytes()[:6].decode("ascii") == version, dwg.read_bytes()[:6]
    return dwg


def round_trip(dxf: Path, version: str, out_dir: Path) -> tuple[Path, Path]:
    """(DWG twin, the DXF the server converts it back to)."""
    dwg = make_twin(dxf, version, out_dir)
    back = out_dir / f"{dxf.stem}.{version}.back.dxf"
    dwg_convert.convert(dwg, back, timeout=120)
    return dwg, back


def converter_available() -> bool:
    return any(c.kind == "estimator" for c in dwg_convert.available())
