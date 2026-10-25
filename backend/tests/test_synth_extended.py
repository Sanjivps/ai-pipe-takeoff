"""Tests for the extended synthetic set (tests/fixtures/synth/extended) and its committed files.

Determinism, schema and byte-identity of the committed PDFs / truth are covered for every
variant by ``test_synth.py`` (the extended variants are registered in ``VARIANTS``). Here:
the extended truth is internally consistent (risers, components, couplings, materials,
notes, reference-only items, schedule cross-check) and faithful to the drawn PDF.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict

import pikepdf
import pytest

from tests import pdf_testkit as kit
from tests.fixtures.synth import VARIANTS
from tests.fixtures.synth.extended import EXTENDED_VARIANTS
from tests.fixtures.synth.extended.common import (CALLOUT, COUPLING_RULES, MATERIAL_RULES, RISERS, SCHEDULE_BY_TAG,
                                                  location_for)
from tests.fixtures.synth.truth import size_key
from tests.fixtures.synth.extended.piping import level_model
from tests.fixtures.synth.geom import polyline_length as model_length
from tests.synth_helpers import (GENERATED, dark_hits, distance_to_polyline, load_truth, polyline_length,
                                 render_gray, sample_along, text_spans)

NAME = "set_extended"


@pytest.fixture(scope="module")
def truth() -> dict:
    return load_truth(NAME)


@pytest.fixture(scope="module")
def doc() -> kit.Document:
    return kit.Document(GENERATED / f"{NAME}.pdf")


@pytest.fixture(scope="module")
def spans(doc) -> dict[int, list]:
    return {i: text_spans(doc[i]) for i in range(len(doc))}


def _page(truth: dict, sheet: str) -> dict:
    return next(p for p in truth["pages"] if p["sheet_number"] == sheet)


def _text_at(spans: list, text: str, bbox, frac: float = 0.6) -> bool:
    b = kit.Rect(bbox)
    return any(s.strip() == text and (r & b).get_area() > frac * b.get_area() for s, r in spans)


def _text_in(spans: list, text: str, box) -> bool:
    """A span reading ``text`` centred inside ``box`` (tags: the box is the oval / hexagon)."""
    return any(s.strip() == text and _inside(box, ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)) for s, r in spans)


def _ft(view: dict, p) -> tuple[float, float]:
    """Display point of a plan view -> building feet."""
    ox, oy = view["building_origin"]
    return ((p[0] - ox) / view["pts_per_ft"], (p[1] - oy) / view["pts_per_ft"])


def _inside(b, p, pad: float = 0.0) -> bool:
    return b[0] - pad <= p[0] <= b[2] + pad and b[1] - pad <= p[1] <= b[3] + pad


# ============================================================================ registration / files

def test_variants_registered_and_committed():
    assert set(EXTENDED_VARIANTS) == {"set_extended", "set_extended_outlined", "set_extended_raster"}
    for name in EXTENDED_VARIANTS:
        assert VARIANTS[name] is EXTENDED_VARIANTS[name]
        assert (GENERATED / f"{name}.pdf").exists() and (GENERATED / f"{name}.truth.json").exists()


def test_sheet_list(truth):
    got = [(p["sheet_number"], p["title"], p["discipline"], p["sheet_type"]) for p in truth["pages"]]
    assert got == [
        ("P0.1", "PLUMBING SYMBOLS LEGEND", "plumbing", "legend"),
        ("P1.0", "PLUMBING PLAN - LEVEL 1", "plumbing", "plan"),
        ("P1.1", "PLUMBING ENLARGED RESTROOM PLANS", "plumbing", "enlarged_plan"),
        ("P1.2", "PLUMBING PLAN - LEVEL 2", "plumbing", "plan"),
        ("P2.0", "PLUMBING SCHEDULES", "plumbing", "schedule"),
        ("P2.1", "PLUMBING RISER DIAGRAMS", "plumbing", "riser"),
        ("P3.0", "PLUMBING SPECIFICATIONS", "plumbing", "specs"),
    ]
    levels = {(p["sheet_number"], v["index"]): v["level"] for p in truth["pages"] for v in p["views"]}
    assert levels == {("P1.0", 0): "LEVEL 1", ("P1.1", 0): "LEVEL 1", ("P1.1", 1): "LEVEL 2",
                      ("P1.2", 0): "LEVEL 2", ("P2.1", 0): None}
    scales = {(p["sheet_number"], v["index"]): (v["scale_text"], v["pts_per_ft"]) for p in truth["pages"]
              for v in p["views"]}
    assert scales[("P1.0", 0)] == ("1/4\" = 1'-0\"", 18.0) and scales[("P1.1", 1)] == ("1/2\" = 1'-0\"", 36.0)
    assert scales[("P2.1", 0)] == ("NONE", None)


def test_title_blocks_and_view_titles_are_text(truth, spans):
    for pg in truth["pages"]:
        words = {s.strip() for s, _ in spans[pg["index"]]}
        assert pg["sheet_number"] in words
        for v in pg["views"]:
            assert v["title"] in words, (pg["sheet_number"], v["title"])


def test_outlined_and_raster_variants_share_the_truth(truth):
    base = truth["aggregates"]
    for name in ("set_extended_outlined", "set_extended_raster"):
        t = load_truth(name)
        assert t["page_count"] == 7
        for key in ("lf_by_system_size", "fittings_by_type_size", "fixtures_by_type"):
            assert t["aggregates"][key].keys() == base[key].keys()
            for k, v in base[key].items():
                assert t["aggregates"][key][k] == pytest.approx(v, abs=0.02), (name, key, k)
        e, b = t["extended"], truth["extended"]
        assert e["risers"] == b["risers"] and e["components_by_type_system_size"] == b["components_by_type_system_size"]
        assert e["couplings"]["by_material_system_size"] == b["couplings"]["by_material_system_size"]
        assert e["schedule_mismatches"][0]["drawn_size_in"] == 0.75
        assert t["pages"][1]["page_width"] == 1224.0 and t["pages"][1]["page_height"] == 792.0  # 11x17


def test_outlined_variant_has_no_text_layer():
    d = kit.Document(GENERATED / "set_extended_outlined.pdf")
    assert len(d) == 7
    for page in d:
        assert page.get_text().strip() == ""
        assert (page.rect.width, page.rect.height) == (1224.0, 792.0)


def test_raster_variant_is_a_200dpi_grayscale_scan():
    d = kit.Document(GENERATED / "set_extended_raster.pdf")
    t = load_truth("set_extended_raster")
    for page in d:
        assert page.get_text().strip() == "" and not page.get_drawings()
        (img,) = page.pike.images.values()
        image = pikepdf.PdfImage(img)
        assert (image.width, image.height) == (3400, 2200) and image.colorspace == "/DeviceGray"
    # pipes really are in the image where the truth says (outside label gaps / crossing breaks)
    for pg in t["pages"]:
        pipes = [p for p in pg["pipes"] if polyline_length(p["points"]) > 20]
        if not pipes:
            continue
        holes = [lab["bbox"] for lab in pg["labels"]] + [[c["x"] - 3, c["y"] - 3, c["x"] + 3, c["y"] + 3]
                                                          for c in pg["crossings"]]
        img = render_gray(d[pg["index"]], 200)
        hits = total = 0
        for p in pipes:
            pts = [q for q in sample_along(p["points"], 3.0, margin=2.0)
                   if not any(_inside(h, q, 2.0) for h in holes)]
            h_, t_ = dark_hits(img, 200, pts, threshold=200)
            hits, total = hits + h_, total + t_
        assert hits / total > 0.97, (pg["sheet_number"], hits / total)


# ============================================================================ risers

def test_riser_vertical_lengths(truth):
    ext = truth["extended"]
    assert [lv["text"] for lv in ext["levels"]] == ["LEVEL 1 FF EL 0'-0\"", "LEVEL 2 FF EL 14'-0\"",
                                                    "ROOF EL 28'-0\""]
    rows = {r["tag"]: r for r in ext["risers"]}
    assert set(rows) == {"WS-1", "VS-1", "VS-2", "SR-1", "WR-1", "WR-2"}
    for r in rows.values():
        assert r["vertical_lf"] == r["top_elevation_ft"] - r["bottom_elevation_ft"] > 0
        assert r["material"] == MATERIAL_RULES[(r["system"], "above_grade")][0]
    assert ext["vertical_lf_by_system_size"] == {"CW|1.25": 14.0, "HW|0.75": 14.0, "SAN|4": 14.0, "STORM|4": 28.0,
                                                 "VENT|2": 14.0, "VENT|3": 28.0}
    assert rows["SR-1"]["marks"]["LEVEL 2"] == {"kind": "pass", "note": '4"ST UP TO ROOF'}
    assert rows["WS-1"]["marks"]["LEVEL 2"]["note"] == '4"S DN' and rows["VS-1"]["vtr"]


def test_riser_marks_on_plans(truth, spans):
    """Every level shows every riser that touches it at the same building location; a
    'turn' is a riser elbow at a pipe end, a 'pass' a lone circle with no pipe."""
    seen: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for pg in truth["pages"]:
        for m in pg.get("extra", {}).get("riser_marks", []):
            view = pg["views"][m["view_index"]]
            assert view["level"] == m["level"]
            at = _ft(view, (m["x"], m["y"]))
            r = next(r for r in RISERS if r.tag == m["tag"])
            assert math.dist(at, r.at) < 0.01, (m["tag"], at)
            assert _text_at(spans[pg["index"]], m["tag"], m["tag_bbox"])
            assert _text_at(spans[pg["index"]], m["note"], m["note_bbox"])
            if m["reference_only"]:
                pipes = pg["extra"]["reference_only"]["pipes"]
                fits = pg["extra"]["reference_only"]["fittings"]
            else:
                pipes = [p for p in pg["pipes"] if p["view_index"] == m["view_index"]]
                fits = [f for f in pg["fittings"] if f["view_index"] == m["view_index"]]
            ends = [p for p in pipes if (p["riser_start"] and math.dist(p["points"][0], (m["x"], m["y"])) < 0.01)
                    or (p["riser_end"] and math.dist(p["points"][-1], (m["x"], m["y"])) < 0.01)]
            near = [f for f in fits if math.dist((f["x"], f["y"]), (m["x"], m["y"])) < 0.01]
            if m["kind"] == "turn":
                assert len(ends) == 1 and ends[0]["id"] == m["pipe_id"] and ends[0]["system"] == m["system"]
                assert [f["type"] for f in near] == ["elbow_90"]
            else:
                assert not ends and not near
                assert all(distance_to_polyline((m["x"], m["y"]), p["points"]) > 3.0 for p in pipes)
            seen[(m["tag"], m["level"])].append(m)
    expected = {(r.tag, lv) for r in RISERS for lv in r.marks}
    assert set(seen) == expected
    for (tag, level), marks in seen.items():
        r = next(r for r in RISERS if r.tag == tag)
        assert {m["kind"] for m in marks} == {r.marks[level][0]}
        # restroom risers: reference-only on the level plan + counted on the enlarged plan
        assert len(marks) == (2 if CALLOUT[0] <= r.at[0] <= CALLOUT[2] and CALLOUT[1] <= r.at[1] <= CALLOUT[3]
                              else 1)


def test_riser_diagram_is_not_to_scale(truth, spans):
    pg = _page(truth, "P2.1")
    rd = pg["extra"]["riser_diagram"]
    (view,) = pg["views"]
    assert view["kind"] == "riser" and view["nts"] and not view["counted"] and rd["view_index"] == 0
    assert all(not p["counted"] and p["length_ft"] is None for p in pg["pipes"])
    assert pg["aggregates"]["total_lf"] == 0 and pg["aggregates"]["fitting_count"] == 0
    ys = [lv["line_y"] for lv in rd["levels"]]
    assert ys == sorted(ys, reverse=True)  # higher elevation = higher on the sheet
    for lv in rd["levels"]:
        assert _text_at(spans[pg["index"]], lv["text"], lv["text_bbox"])
    ids = {p["id"] for p in pg["pipes"]}
    for r in rd["risers"]:
        assert set(r["pipe_ids"]) <= ids
        stack = next(p for p in pg["pipes"] if p["id"] == r["pipe_ids"][0])
        assert (stack["system"], stack["size_in"]) == (r["system"], r["size_in"])
        assert abs(stack["points"][0][0] - stack["points"][1][0]) < 0.01  # vertical
    labels = {lab["text"]: lab for lab in pg["labels"]}
    assert labels['4"S CI']["material"] == "CI_NOHUB" and labels['1 1/4"CW CU']["material"] == "CU_L"
    comps = pg["extra"]["components"]
    assert len(comps) == 2 and all(c["type"] == "ball_valve" and not c["counted"] for c in comps)


# ============================================================================ components

def _components(truth):
    for pg in truth["pages"]:
        for c in pg.get("extra", {}).get("components", []):
            yield pg, c


def test_components_sit_on_their_pipes(truth, doc, spans):
    imgs = {}
    for pg, c in _components(truth):
        pipe = next(p for p in pg["pipes"] if p["id"] == c["pipe_id"] and p["view_index"] == c["view_index"])
        assert (pipe["system"], pipe["size_in"]) == (c["system"], c["size_in"])
        assert distance_to_polyline((c["x"], c["y"]), pipe["points"]) < 0.01
        assert _inside(c["bbox"], (c["x"], c["y"]))
        assert c["counted"] == pg["views"][c["view_index"]]["counted"]
        # not on top of a crossing break or a label gap: the pipe is drawn through the symbol
        assert all(math.dist((c["x"], c["y"]), (x["x"], x["y"])) > 12 for x in pg["crossings"])
        assert all(not _inside(lab["bbox"], (c["x"], c["y"]), 3.0) for lab in pg["labels"])
        if pg["index"] not in imgs:
            imgs[pg["index"]] = render_gray(doc[pg["index"]], 144)
        hits, total = dark_hits(imgs[pg["index"]], 144, [(c["x"], c["y"])], radius_px=1)
        assert hits == total == 1, c
        if c["tag"] and c["type"] != "cleanout":
            assert _text_in(spans[pg["index"]], c["tag"], c["tag_bbox"]), c
        if c["type"] == "pt_port":
            assert _text_at(spans[pg["index"]], "P/T", c["text_bbox"])


def test_component_counts(truth):
    ext = truth["extended"]
    assert ext["components_by_type"] == {"balancing_valve": 1, "ball_valve": 9, "check_valve": 1, "cleanout": 4,
                                         "gate_valve": 1, "pt_port": 1, "strainer": 1, "union": 3}
    recount = Counter(f"{c['type']}|{c['system']}|{c['size_in']:g}" for _, c in _components(truth) if c["counted"])
    assert dict(recount) == ext["components_by_type_system_size"]
    tags = {c["tag"]: c["type"] for _, c in _components(truth) if c["tag"]}
    assert tags == {"BV-1": "balancing_valve", "CV": "check_valve", "CO": "cleanout"}
    # every in-line cleanout is also a CO cleanout fixture (flagged so it is counted once)
    for pg, c in _components(truth):
        if c["type"] == "cleanout":
            assert c["fixture"]
            assert any(f["type"] == "cleanout" and f["tag"] == "CO" and f["bbox"] == c["bbox"]
                       for f in pg["fixtures"])


def test_legend_and_valve_schedule_cover_every_component(truth, spans):
    types = {c["type"] for _, c in _components(truth)}
    legend = _page(truth, "P0.1")["extra"]["legend"]
    assert types <= {s["kind"] for s in legend["symbols"]}
    assert {lt["system"] for lt in legend["line_types"]} >= {p["system"] for pg in truth["pages"] for p in pg["pipes"]}
    sched = _page(truth, "P2.0")
    assert types == {v["type"] for v in sched["extra"]["valve_schedule"]}
    words = {s.strip() for s, _ in spans[sched["index"]]}
    assert {"BALANCING VALVE (BV-1)", "CHECK VALVE (CV)", "Y-STRAINER", "P/T PORT"} <= words


# ============================================================================ materials, couplings

def test_pipe_materials_follow_the_specs(truth, spans):
    specs = _page(truth, "P3.0")["extra"]["specifications"]
    rules = {(r["system"], r["location"]): r for r in specs["material_rules"]}
    assert set(rules) == set(MATERIAL_RULES)
    words = " ".join(s for s, _ in spans[_page(truth, "P3.0")["index"]])
    for sec in specs["sections"]:
        assert f"SECTION {sec['number']} - {sec['title']}" in words
    for pg in truth["pages"]:
        for p in pg["pipes"]:
            loc = "below_grade" if p["level"] == "LEVEL 1" and p["system"] in ("SAN", "STORM") else "above_grade"
            assert p["location"] == loc and p["material"] == rules[(p["system"], loc)]["material"], p["id"]
            assert p["spec_section"] == rules[(p["system"], loc)]["section"]
    by_id = {(pg["index"], p["view_index"], p["id"]): p for pg in truth["pages"] for p in pg["pipes"]}
    mat_labels = [(pg, lab) for pg in truth["pages"] for lab in pg["labels"] if lab["material"]]
    assert {lab["text"] for _, lab in mat_labels} >= {'4"S PVC', '4" PVC', '3/4" CU', '4" CI', '2"V CI',
                                                     '1 1/4"CW CU', '1 1/4" CU', '3" PVC'}
    for pg, lab in mat_labels:
        pipe = by_id[(pg["index"], lab["view_index"], lab["pipe_id"])]
        assert lab["material"] == pipe["material"], lab["text"]
    assert any(lab["material"] == "PVC_SCH40" and pipe_sys == "SAN" for pipe_sys, lab in
               ((by_id[(pg["index"], lab["view_index"], lab["pipe_id"])]["system"], lab) for pg, lab in mat_labels))


def test_couplings_follow_the_documented_rule(truth):
    """Independent re-derivation of ``extended.couplings`` from pipes, fittings and risers."""
    lf: dict[tuple, float] = defaultdict(float)
    for pg in truth["pages"]:
        for p in pg["pipes"]:
            if p["counted"] and not p["existing"]:
                lf[(p["material"], p["system"], float(p["size_in"]))] += p["length_ft"]
    for r in truth["extended"]["risers"]:
        lf[(r["material"], r["system"], float(r["size_in"]))] += r["vertical_lf"]
    ends: dict[tuple, int] = defaultdict(int)
    for pg in truth["pages"]:
        for f in pg["fittings"]:
            if not f["counted"] or f["existing"]:
                continue
            loc = "below_grade" if f["level"] == "LEVEL 1" and f["system"] in ("SAN", "STORM") else "above_grade"
            mat = MATERIAL_RULES[(f["system"], loc)][0]
            if mat != "CI_NOHUB":
                continue
            s1, s2 = f["size_in"], f["size2_in"] if f["size2_in"] is not None else f["size_in"]
            sizes = {"tee": [s1, s1, s2], "wye": [s1, s1, s2], "cross": [s1, s1, s2, s2]}.get(f["type"], [s1, s2])
            for s in sizes:
                ends[(mat, f["system"], float(s))] += 1
    expected = {}
    for key in set(lf) | set(ends):
        stick = COUPLING_RULES[key[0]][0]
        sticks = math.ceil(round(lf.get(key, 0.0), 2) / stick - 1e-9)
        expected[f"{key[0]}|{key[1]}|{key[2]:g}"] = sticks + ends.get(key, 0)
    got = truth["extended"]["couplings"]["by_material_system_size"]
    assert got == expected
    rows = {(r["material"], r["system"], r["size_in"]): r for r in truth["extended"]["couplings"]["rows"]}
    ci4 = rows[("CI_NOHUB", "SAN", 4)]
    assert ci4["vertical_lf"] == 14.0 and ci4["fitting_ends"] > 0 and "fitting end" in ci4["basis"]
    assert rows[("CU_L", "CW", 1.25)]["fitting_ends"] == 0  # copper: one per stick only
    assert truth["extended"]["couplings"]["total"] == sum(expected.values())


def test_every_size_change_along_a_pipe_is_labelled(truth):
    """Pipe LF per size and the couplings that follow it can only be counted from what is drawn:
    where a pipe changes size end to end (a reducer or a reducing elbow, nothing branching off)
    the pipes on both sides carry a size label, as on a real drawing. Unlabelled, the smaller
    side reads as the size it continues (the truth would state a size nobody can see)."""
    labeled = {(pg["sheet_number"], p["id"]): p["labeled"] for pg in truth["pages"] for p in pg["pipes"]}
    changes = 0
    for pg in truth["pages"]:
        for f in pg["fittings"]:
            if not f["counted"] or f["size2_in"] is None or f["size2_in"] == f["size_in"]:
                continue
            if f["type"] == "reducer" or f["type"].startswith("elbow"):
                changes += 1
                for pid in f["pipe_ids"]:
                    assert labeled[(pg["sheet_number"], pid)], (pg["sheet_number"], pid, f)
    assert changes >= 4  # the restroom headers on both levels and the L1 vent header


# ============================================================================ notes

def test_keyed_and_general_notes(truth, spans):
    n_keyed = 0
    for pg in truth["pages"]:
        extra = pg.get("extra", {})
        blocks = extra.get("notes_blocks", [])
        keyed_items = {it["number"]: it["text"] for b in blocks if b["kind"] == "keyed" for it in b["items"]}
        for k in extra.get("keyed_notes", []):
            n_keyed += 1
            assert keyed_items[k["number"]] == k["text"], (pg["sheet_number"], k["number"])
            assert _text_in(spans[pg["index"]], k["number"], k["hex_bbox"])
            assert _inside(pg["views"][k["view_index"]]["bbox"], k["target"], 1.0)
        if keyed_items:
            assert set(keyed_items) == {k["number"] for k in extra["keyed_notes"]}
        for b in blocks:
            assert _text_at(spans[pg["index"]], b["heading"], b["bbox"], frac=0.0) or any(
                s.strip() == b["heading"] for s, _ in spans[pg["index"]])
    assert n_keyed == 11
    general = next(b for b in _page(truth, "P1.0")["extra"]["notes_blocks"] if b["kind"] == "general")
    assert any("BELOW GRADE" in it["text"] for it in general["items"])


# ============================================================================ enlarged plan reconciliation

def test_level_plans_count_nothing_inside_the_callout(truth, spans):
    for sheet, enl in (("P1.0", "1"), ("P1.2", "2")):
        pg = _page(truth, sheet)
        (view,) = pg["views"]
        (co,) = pg["extra"]["callouts"]
        assert co["text"] == f"SEE ENLARGED PLAN {enl}/P1.1" and co["refers_to"]["view_number"] == enl
        assert _text_at(spans[pg["index"]], co["text"], co["text_bbox"], frac=0.0) or co["text"] in {
            s.strip() for s, _ in spans[pg["index"]]}
        b = co["bbox"]
        inner = (b[0] + 0.5, b[1] + 0.5, b[2] - 0.5, b[3] - 0.5)
        for p in pg["pipes"]:
            for a, c in zip(p["points"], p["points"][1:]):
                mid = ((a[0] + c[0]) / 2, (a[1] + c[1]) / 2)
                assert not _inside(inner, mid), (sheet, p["id"])
        for f in pg["fittings"]:
            assert not _inside(inner, (f["x"], f["y"])), (sheet, f)
        for fx in pg["fixtures"]:
            assert not _inside(inner, ((fx["bbox"][0] + fx["bbox"][2]) / 2, (fx["bbox"][1] + fx["bbox"][3]) / 2))
        ref = pg["extra"]["reference_only"]
        assert ref["pipes"] and ref["fixtures"]
        for item in ref["pipes"]:
            assert not item["counted"] and item["reference_only"]
            assert all(_inside(b, q, 0.5) for q in item["points"])
        for fx in ref["fixtures"]:
            assert _inside(b, ((fx["bbox"][0] + fx["bbox"][2]) / 2, (fx["bbox"][1] + fx["bbox"][3]) / 2))
            assert fx["tag_bbox"] and _text_in(spans[pg["index"]], fx["tag"], fx["tag_bbox"])


def test_reference_items_have_counted_counterparts_on_the_enlarged_plan(truth):
    enl = _page(truth, "P1.1")
    for sheet, vi in (("P1.0", 0), ("P1.2", 1)):
        pg = _page(truth, sheet)
        (view,) = pg["views"]
        enl_view = enl["views"][vi]
        counted = {p["id"]: p for p in enl["pipes"] if p["view_index"] == vi}
        for ref in pg["extra"]["reference_only"]["pipes"]:
            twin = counted[ref["same_as"]["pipe_id"]]
            assert (twin["system"], twin["size_in"]) == (ref["system"], ref["size_in"])
            assert twin["length_ft"] == pytest.approx(ref["length_ft"], abs=0.02)
            for a, b in zip(ref["points"], twin["points"]):
                assert math.dist(_ft(view, a), _ft(enl_view, b)) < 0.01
        fx_types = Counter(f["type"] for f in pg["extra"]["reference_only"]["fixtures"])
        enl_types = Counter(f["type"] for f in enl["fixtures"] if f["view_index"] == vi and f["tag"] != "CO")
        assert fx_types == enl_types


def test_pipes_split_exactly_on_the_callout_edge(truth):
    """A pipe leaving the restroom core ends on the level plan exactly where its enlarged-plan
    continuation starts (building feet), so LF is neither lost nor double counted."""
    enl = _page(truth, "P1.1")
    for sheet, vi in (("P1.0", 0), ("P1.2", 1)):
        pg = _page(truth, sheet)
        (view,) = pg["views"]
        edge_ends = [(_ft(view, q), p["system"], p["size_in"]) for p in pg["pipes"] for q in (p["points"][0],
                     p["points"][-1]) if abs(_ft(view, q)[0] - CALLOUT[2]) < 0.01]
        enl_ends = [(_ft(enl["views"][vi], q), p["system"], p["size_in"]) for p in enl["pipes"]
                    if p["view_index"] == vi for q in (p["points"][0], p["points"][-1])
                    if abs(_ft(enl["views"][vi], q)[0] - CALLOUT[2]) < 0.01]
        assert edge_ends and len(edge_ends) == len(enl_ends)
        for at, system, size in edge_ends:
            assert any(math.dist(at, a2) < 0.01 and s2 == system and z2 == size for a2, s2, z2 in enl_ends)


def test_counted_lf_equals_the_piping_model(truth):
    """Counted plan LF over the whole set == the model's LF (each run counted exactly once)."""
    want: dict[str, float] = defaultdict(float)
    for level in ("LEVEL 1", "LEVEL 2"):
        for r in level_model(level).runs:
            want[f"{r.system}|{r.size:g}"] += model_length(r.pts)
    got = truth["aggregates"]["lf_by_system_size"]
    assert got.keys() == want.keys()
    for k, v in want.items():
        assert got[k] == pytest.approx(v, abs=0.05), k


# ============================================================================ schedule cross-check

def test_exactly_one_schedule_mismatch(truth):
    conns = [c for pg in truth["pages"] for c in pg.get("extra", {}).get("fixture_connections", [])]
    assert len(conns) == truth["extended"]["fixture_connection_count"] > 40
    for c in conns:
        assert c["schedule_size_in"] == SCHEDULE_BY_TAG[c["fixture_tag"]].get(c["system"])
        assert c["mismatch"] == (c["drawn_size_in"] != c["schedule_size_in"])
    (m,) = truth["extended"]["schedule_mismatches"]
    assert (m["sheet"], m["level"], m["fixture_key"], m["fixture_tag"], m["system"], m["drawn_size_in"],
            m["schedule_size_in"]) == ("P1.1", "LEVEL 2", "WCW2", "WC", "CW", 0.75, 1.0)
    enl = _page(truth, "P1.1")
    pipe = next(p for p in enl["pipes"] if p["id"] == m["pipe_id"])
    assert pipe["size_in"] == 0.75  # the truth keeps what is drawn; the mismatch is a review flag
    assert any(lab["pipe_id"] == m["pipe_id"] and lab["text"] == '3/4"CW' for lab in enl["labels"])
    assert _page(truth, "P2.0")["extra"]["schedule"][0]["connections"]["CW"] == 1.0


def test_labels_are_real_text_at_truth_bbox(truth, spans):
    for pg in truth["pages"]:
        for lab in pg["labels"]:
            assert _text_at(spans[pg["index"]], lab["text"], lab["bbox"]), (pg["sheet_number"], lab["text"])


def test_fittings_and_hangers_carry_their_material(truth):
    """Track I truth: every fitting has its pipe's material; hangers are counted per material
    and size at the documented spacing on above-grade pipe only (none under the slab)."""
    from tests.fixtures.synth.extended.common import hanger_spacing

    for pg in truth["pages"]:
        for f in pg["fittings"]:
            loc = location_for(f["level"], f["system"]) if f["level"] else "above_grade"
            assert f["material"] == MATERIAL_RULES[(f["system"], loc)][0], f
    lf: dict = defaultdict(float)
    for pg in truth["pages"]:
        for p in pg["pipes"]:
            if p["counted"] and not p["existing"] and p["location"] == "above_grade":
                lf[(p["material"], p["system"], float(p["size_in"]))] += p["length_ft"]
    want = {f"{m}|{s}|{size_key(z)}": math.ceil(round(v, 2) / hanger_spacing(m, z) - 1e-9) for (m, s, z), v in lf.items()}
    got = truth["extended"]["hangers"]["by_material_system_size"]
    assert got == want and not any(k.startswith("PVC_SCH40|") for k in got)  # PVC is all below grade here
    assert truth["extended"]["hangers"]["below_grade_lf_not_hung"] > 0
