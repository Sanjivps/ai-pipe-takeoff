"""General / keyed notes and keyed-note markers on a sheet."""
from __future__ import annotations

import math

import pytest

from app.pipeline import notes
from app.pipeline.types import PageData, Segment, Style, TextSpan, VPath
from pipe_helpers import GENERATED

STYLE = "w0.50|#000000||"


class _Sheet:
    def __init__(self) -> None:
        self.texts: list[TextSpan] = []
        self.paths: list[VPath] = []
        self.segs: list[Segment] = []

    def text(self, s: str, x: float, y: float, size: float = 6.0) -> None:
        self.texts.append(TextSpan(len(self.texts), s, (x, y, x + 0.55 * size * len(s), y + size), size, 0.0))

    def poly(self, pts: list[tuple[float, float]], closed: bool = True, curve: bool = False,
             as_path: bool = True) -> None:
        pid = len(self.paths)
        ring = pts + ([pts[0]] if closed else [])
        ids = []
        for a, b in zip(ring, ring[1:]):
            ids.append(len(self.segs))
            self.segs.append(Segment(len(self.segs), a[0], a[1], b[0], b[1], STYLE, pid if as_path else 10_000 + pid,
                                     curve))
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        if as_path:
            self.paths.append(VPath(pid, (min(xs), min(ys), max(xs), max(ys)), STYLE, None, closed, ids,
                                    len(ids) if curve else 0, pid))

    def hexagon(self, cx: float, cy: float, r: float = 7.5, as_path: bool = True) -> None:
        self.poly([(cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))) for a in range(0, 360, 60)],
                  as_path=as_path)

    def circle(self, cx: float, cy: float, r: float = 7.5) -> None:
        self.poly([(cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))) for a in range(0, 360, 15)],
                  curve=True)

    def numbered(self, n: str, cx: float, cy: float, size: float = 6.0) -> None:
        w = 0.55 * size * len(n)
        self.text(n, cx - w / 2, cy - size / 2, size)

    def page(self) -> PageData:
        return PageData(0, 2592, 1728, 0, True, False, "", 150, "", styles={STYLE: Style(STYLE, 0.5, "#000000", "")},
                        paths=self.paths, segments=self.segs, texts=self.texts)


def _plan_with_notes() -> _Sheet:
    s = _Sheet()
    s.text("PLUMBING GENERAL NOTES:", 1800, 80, 7.5)
    s.text("1.", 1800, 96)
    s.text("ALL WORK PER CODE.", 1814, 96)
    s.text("2.", 1800, 108)
    s.text("VERIFY EXISTING CONDITIONS BEFORE BID. COORDINATE WITH THE", 1814, 108)
    s.text("ARCHITECTURAL DRAWINGS.", 1814, 116)
    s.text("KEYED NOTES:", 1800, 150, 7.5)
    for k, line in enumerate(["CONNECT TO EXISTING 4\" SANITARY.", "2\" CW UP TO MEZZANINE.",
                              "ROUTE VENT THROUGH ROOF."]):
        y = 166 + 12 * k
        s.hexagon(1803, y + 3, 5)  # the legend's own hexagons (inside the block: not markers)
        s.numbered(str(k + 1), 1803, y + 3, 5)
        s.text(line, 1814, y)
    # markers on the plan: hexagons 1 and 3 (3 twice), one with a leader line
    for n, (x, y) in (("1", (400, 300)), ("3", (900, 500)), ("3", (1200, 700))):
        s.hexagon(x, y)
        s.numbered(n, x, y)
    s.poly([(907.5, 500), (980, 560)], closed=False)  # leader from hexagon 3
    # a grid bubble '2' with its grid line, a revision triangle '1', a detail bubble 1 / P5.1
    s.circle(300, 60)
    s.numbered("2", 300, 60)
    s.poly([(300, 67.5), (300, 1500)], closed=False)
    s.poly([(2000, 1500), (2012, 1480), (2024, 1500)])
    s.numbered("1", 2012, 1494, 5)
    s.circle(600, 1000, 10)
    s.numbered("1", 600, 995)
    s.text("P5.1", 592, 1001, 5)
    # a hexagon '7' that no keyed note uses
    s.hexagon(700, 700)
    s.numbered("7", 700, 700)
    return s


def test_blocks_items_and_kinds():
    out = notes.extract_notes(_plan_with_notes().page())
    blocks = out["blocks"]
    assert [(b["heading"], b["kind"]) for b in blocks] == [("PLUMBING GENERAL NOTES:", "general"),
                                                         ("KEYED NOTES:", "keyed")]
    assert [(i["number"], i["text"]) for i in blocks[0]["items"]] == [
        ("1", "ALL WORK PER CODE."),
        ("2", "VERIFY EXISTING CONDITIONS BEFORE BID. COORDINATE WITH THE ARCHITECTURAL DRAWINGS.")]
    assert [i["number"] for i in blocks[1]["items"]] == ["1", "2", "3"]


def test_keyed_markers_map_to_their_note():
    out = notes.extract_notes(_plan_with_notes().page())
    marks = out["markers"]
    assert sorted((m["number"], m["shape"]) for m in marks) == [("1", "hexagon"), ("3", "hexagon"), ("3", "hexagon")]
    keyed = out["blocks"][1]
    assert [len(i["markers"]) for i in keyed["items"]] == [1, 0, 2]
    for m in marks:
        assert out["blocks"][m["block"]]["items"][m["item"]]["number"] == m["number"]
    # no grid bubble, revision triangle, detail bubble, legend hexagon or unused number
    centers = {((m["bbox"][0] + m["bbox"][2]) / 2, (m["bbox"][1] + m["bbox"][3]) / 2) for m in marks}
    assert all(cx < 1700 for cx, _ in centers)


def test_markers_from_loose_strokes_and_circles():
    s = _Sheet()
    s.text("SHEET NOTES", 100, 100, 7.5)
    s.text("1 PROVIDE CLEANOUT.", 100, 116)
    s.text("2 ROUTE 3\" VENT UP.", 100, 128)
    s.hexagon(500, 500, as_path=False)  # strokes, not a closed path (exploded CAD / traced scans)
    s.numbered("2", 500, 500)
    s.circle(700, 500)
    s.numbered("1", 700, 500)
    out = notes.extract_notes(s.page())
    assert out["blocks"][0]["kind"] == "keyed"
    # hexagons exist and match: circles are taken as grid / detail bubbles
    assert [(m["number"], m["shape"]) for m in out["markers"]] == [("2", "hexagon")]
    s2 = _Sheet()
    s2.text("NOTES:", 100, 100, 7.5)
    s2.text("1. PROVIDE CLEANOUT.", 100, 116)
    s2.circle(700, 500)
    s2.numbered("1", 700, 500)
    out2 = notes.extract_notes(s2.page())
    # a plain NOTES block becomes keyed when markers carry its numbers
    assert out2["blocks"][0]["kind"] == "keyed" and [m["shape"] for m in out2["markers"]] == ["circle"]


def test_page_without_notes():
    s = _Sheet()
    s.text("PLUMBING PLAN", 100, 100, 9)
    s.hexagon(300, 300)
    s.numbered("1", 300, 300)
    assert notes.extract_notes(s.page()) == {"blocks": [], "markers": []}


@pytest.mark.parametrize("heading, kind", [
    ("PLUMBING GENERAL NOTES:", "general"), ("KEYED NOTES", "keyed"), ("KEY NOTES:", "keyed"),
    ("PLUMBING PLAN NOTES:", "keyed"), ("SHEET NOTES", "keyed"), ("RISER NOTES:", None), ("NOTES:", None),
])
def test_heading_kinds(heading, kind):
    assert notes.heading_kind(heading) == kind


@pytest.mark.skipif(not (GENERATED / "set_extended.pdf").is_file(), reason="set_extended not generated")
def test_extended_set_notes_match_the_truth():
    from app.pipeline import pdf_extract
    from pipe_helpers import load_truth

    truth = load_truth("set_extended")
    with pdf_extract.PDF_LOCK, pdf_extract.open_pdf(str(GENERATED / "set_extended.pdf")) as doc:
        for tp in truth["pages"]:
            if not tp["extra"].get("notes_blocks"):
                continue
            pg = doc.load_page(tp["index"])
            try:
                page = pdf_extract.extract_page(pg, tp["index"])
            finally:
                pg.close()
            out = notes.extract_notes(page)
            got = {(b["heading"].rstrip(":"), b["kind"]): [(i["number"], i["text"]) for i in b["items"]]
                   for b in out["blocks"]}
            for tb in tp["extra"]["notes_blocks"]:
                assert got[(tb["heading"].rstrip(":"), tb["kind"])] == [(i["number"], i["text"]) for i in tb["items"]]
            want = sorted((k["number"], k["text"]) for k in tp["extra"].get("keyed_notes") or [])
            have = sorted((m["number"], out["blocks"][m["block"]]["items"][m["item"]]["text"]) for m in out["markers"])
            assert have == want, tp["sheet_number"]


def test_prefixed_keys_and_markers():
    """A combined M/E/P set keys its notes per discipline ('P1 ...', 'M2 ...') and draws the
    markers as 'P-1' in circles and 'M2' in hexagons; one plumbing bubble's note is missing."""
    s = _Sheet()
    s.text("PLUMBING NOTES:", 1800, 80, 7.5)
    s.text("P1 LANDLORD SHALL PROVIDE MINIMUM 4\" SANITARY STUB.", 1800, 96)
    s.text("TERMINATE WITH FLOOR CLEANOUT.", 1818, 104)
    s.text("P2 CONNECT NEW 2\" CW TO EXISTING 2\" CW.", 1800, 116)
    s.text("MECHANICAL NOTES:", 1800, 300, 7.5)
    s.text("M1 ROUTE CONDENSATE TO NEAREST DRAIN.", 1800, 316)
    s.text("M2 PROVIDE NEW THERMOSTAT.", 1800, 328)
    for key, (x, y) in (("P-1", (400, 300)), ("P2", (600, 300)), ("P-3", (800, 300))):
        s.circle(x, y)
        s.numbered(key, x, y, 5)
    s.hexagon(1000, 500)
    s.numbered("M2", 1000, 500, 5)
    s.circle(1200, 500)  # a circled 'WC-1' (an equipment tag) is never a note marker
    s.numbered("WC-1", 1200, 500, 4)
    out = notes.extract_notes(s.page())
    blocks = {b["heading"]: b for b in out["blocks"]}
    assert [(i["number"], i["text"]) for i in blocks["PLUMBING NOTES:"]["items"]] == [
        ("P1", "LANDLORD SHALL PROVIDE MINIMUM 4\" SANITARY STUB. TERMINATE WITH FLOOR CLEANOUT."),
        ("P2", "CONNECT NEW 2\" CW TO EXISTING 2\" CW.")]
    assert blocks["PLUMBING NOTES:"]["kind"] == "keyed" and blocks["MECHANICAL NOTES:"]["kind"] == "keyed"
    assert sorted((m["number"], m["shape"]) for m in out["markers"]) == [("M2", "hexagon"), ("P1", "circle"),
                                                                          ("P2", "circle")]
    assert notes.norm_key("p-12") == "P12" and notes.is_prefixed("P-1") and not notes.is_prefixed("12")


def test_unheaded_continuation_column_joins_its_block():
    s = _Sheet()
    s.text("PLUMBING GENERAL NOTES:", 100, 100, 7.5)
    for k in range(1, 4):
        s.text(f"{k}. GENERAL NOTE NUMBER {k}.", 100, 100 + 14 * k)
    s.text("4. A NOTE AT THE TOP OF THE NEXT COLUMN.", 260, 101)
    s.text("5. AND ONE MORE.", 260, 115)
    s.text("SHEET NOTES:", 800, 100, 7.5)  # another block further right keeps its own items
    s.text("1. KEYED NOTE.", 800, 114)
    out = notes.extract_notes(s.page())
    blocks = {b["heading"]: b for b in out["blocks"]}
    assert [i["number"] for i in blocks["PLUMBING GENERAL NOTES:"]["items"]] == ["1", "2", "3", "4", "5"]
    assert [i["number"] for i in blocks["SHEET NOTES:"]["items"]] == ["1"]
