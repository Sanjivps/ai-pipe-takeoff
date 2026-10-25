"""Cross-sheet label reconciliation (app.pipeline.reconcile; docs/realset/PLAN.md, Track A2).

Unit tests: the label key and its normalisation, floor levels, the same-area test, the matcher
(whole-sheet and per-run rules) and the demolition exclusion. Then the generator's cases
(tests/fixtures/synth/crosscheck.py) through the whole job: a landlord sheet with no stamp or
note whose loads repeat the tenant plans' existing ones starts out of the takeoff; one that
repeats only some sends those runs to review; a demolition plan of the same runs and loads
beside the new-work plan leaves the new work alone.
"""
from __future__ import annotations

from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

from app import jobs
from app.main import create_app
from app.pipeline import labels, pdf_extract, reconcile
from app.pipeline.types import PageData, PipeLabel, TextSpan, View
from e2e_helpers import GENERATED, run_document, wait_job
from tests.fixtures.synth import render_variant
from tests.fixtures.synth.crosscheck import CROSSCHECK_CASES, DEMO_NUMBER

pytestmark = pytest.mark.filterwarnings("ignore::ResourceWarning")


def _key(text: str):
    lb = labels.parse_pipe_label(text)
    assert lb is not None, text
    return reconcile.label_key(lb.system, lb.size_in, lb.extra)


# ------------------------------------------------------------------ label keys

@pytest.mark.parametrize("a, b", [
    ('(E)1"CD. (37.5 TON)', '1"CD (37.5 TONS)'),
    ('1-1/4"G (214.5 CFH)', '(E)1 1/4"G (214.50 CFH)'),
    ('2"G (572CFH)', '2"G (572 CFH)'),
    ('(E)3/4CD', '3/4"CD'),
    ('4"S', '(E)4"S'),
])
def test_label_key_reads_ocr_and_drafting_variants_alike(a, b):
    assert _key(a) == _key(b)


def test_label_key_keeps_size_system_and_load_apart():
    assert _key('1"G (84.5 CFH)') == ("GAS", '1"', "84.5 CFH")
    assert _key('1"G (84.5 CFH)') != _key('1"G (85 CFH)')
    assert _key('1"G (84.5 CFH)') != _key('1"G')
    assert _key('1"G (84.5 CFH)') != _key('3/4"G (84.5 CFH)')
    assert _key('3/4"CD (7.5 TON)')[2] == "7.5 TON"
    assert reconcile.label_key(None, 1.0) is None
    assert reconcile.label_key("UNKNOWN", 1.0) is None
    assert reconcile.label_key("GAS", None) is None
    assert reconcile.key_text(("GAS", '1"', "84.5 CFH")) == '1" GAS (84.5 CFH)'


@pytest.mark.parametrize("title, level", [
    ("FIRST FLOOR PLUMBING PLAN", "1"), ("2ND FLOOR PLAN", "2"), ("PLUMBING PLAN - LEVEL 3", "3"),
    ("ROOF PLAN", "R"), ("BASEMENT PLUMBING PLAN", "B"), ("PLUMBING PLAN", None), (None, None),
    ("TYPICAL FLOOR PLUMBING PLAN", "TYP"),
])
def test_level_of_titles(title, level):
    assert reconcile.level_of(title) == level


# ------------------------------------------------------------------ same area

def _digest(number, labels_=(), grids=("1", "2", "A", "B"), matchlines=(), level=None, text_h=6.0, **flags):
    return {"v": reconcile.DIGEST_VERSION, "number": number, "level": level, "grids": list(grids),
            "matchlines": list(matchlines), "text_h": text_h, "labels": [dict(lb) for lb in labels_], **flags}


def test_same_area_needs_a_grid_intersection_or_a_matchline():
    a = _digest("P1", grids=("1", "2", "A"))
    assert reconcile.same_area(a, _digest("P2", grids=("2", "A", "C")))
    assert not reconcile.same_area(a, _digest("P2", grids=("A", "C")))  # letters only: no intersection
    assert not reconcile.same_area(a, _digest("P2", grids=()))
    assert reconcile.same_area(_digest("P1", grids=()), _digest("P2", grids=(), matchlines=("P1",)))
    # the same grid on another floor is another area
    assert not reconcile.same_area(_digest("P1", level="1"), _digest("P2", level="2"))
    assert reconcile.same_area(_digest("P1", level="1"), _digest("P2", level=None))


# ------------------------------------------------------------------ the matcher

def _lab(key, existing=False, demo=False, ids=(), view=0, record=False):
    return {"key": list(key), "existing": existing, "demo": demo, "record": record, "view": view, "ids": list(ids),
            "at": [0, 0]}


LOADS = [("GAS", '2"', "572 CFH"), ("GAS", '1"', "84.5 CFH"), ("CD", '3/4"', "7.5 TON"),
         ("CD", '1"', "37.5 TON"), ("GAS", '3/4"', "52.5 CFH")]


def test_whole_sheet_rule():
    landlord = _digest("L", [_lab(k) for k in LOADS])
    tenant = _digest("T", [_lab(k, existing=True) for k in LOADS[:4]])
    res = reconcile.reconcile({"l": landlord, "t": tenant})
    r = res["l"]
    assert (r.loaded, r.matched_loaded, r.whole_sheet, r.others) == (5, 4, True, ["T"])
    assert not res["t"].whole_sheet and res["t"].own_existing == 4
    assert "4 of the 5 labels with a load" in reconcile.whole_sheet_warning(r)
    # 3 of 5 (60 %) is not enough
    tenant3 = _digest("T", [_lab(k, existing=True) for k in LOADS[:3]])
    assert not reconcile.reconcile({"l": landlord, "t": tenant3})["l"].whole_sheet
    # fewer than 5 loaded labels never decide a sheet
    small = _digest("L", [_lab(k) for k in LOADS[:4]])
    assert not reconcile.reconcile({"l": small, "t": tenant})["l"].whole_sheet
    # one loaded label drawn as NEW work on another sheet: not a copy of existing work
    other_new = _digest("N", [_lab(LOADS[4])])
    r = reconcile.reconcile({"l": landlord, "t": tenant, "n": other_new})["l"]
    assert r.new_hits == 1 and not r.whole_sheet
    # another area (no shared grid intersection) is never compared
    far = _digest("T", [_lab(k, existing=True) for k in LOADS], grids=("7", "8", "J"))
    assert reconcile.reconcile({"l": landlord, "t": far})["l"].matched == 0


def test_whole_sheet_rule_never_takes_out_a_sheet_that_may_be_in_scope():
    """The same repeats, but the existing side or the sheet itself says the new work is ours:
    the sheet stays in (its runs go to review instead, below)."""
    landlord = _digest("L", [_lab(k) for k in LOADS])
    tenant = [_lab(k, existing=True) for k in LOADS[:4]] + [_lab(("CW", '1"', ""))]

    def held(new, *others):
        r = reconcile.reconcile({"l": new, **{f"t{i}": d for i, d in enumerate(others)}})["l"]
        assert r.matched_loaded == 4 and not r.whole_sheet
        return r.held

    # replacement in kind: an existing-conditions plan (title EXISTING), or a plan whose notes
    # say the work is removed / replaced in kind, beside the new-work plan of the same runs
    assert held(landlord, _digest("T", [{**lb, "record": True} for lb in tenant])) == "replacement"
    assert held(landlord, _digest("T", tenant, removal=True)) == "replacement"
    # ... unless another plan of the area draws them as existing without saying so
    r = reconcile.reconcile({"l": landlord, "t": _digest("T", tenant, removal=True), "u": _digest("U", tenant)})["l"]
    assert r.whole_sheet and r.others == ["U"] and r.confirmed == 4
    # the sheet letters existing pipe itself: it told new from existing on purpose
    own = _digest("L", landlord["labels"] + [_lab(("GAS", '2"', ""), existing=True),
                                             _lab(("CW", '2"', ""), existing=True)])
    assert held(own, _digest("T", tenant)) == "own_existing"
    # phased work or a bid alternate, named on the sheet or on another sheet of its area
    assert held(_digest("L", landlord["labels"], phased=True), _digest("T", tenant)) == "phased"
    assert held(landlord, _digest("T", tenant, phased=True)) == "phased"
    # an enlarged plan re-lettering the overall plan's existing mains without "(E)"
    assert held(_digest("L", landlord["labels"], enlarged=True), _digest("T", tenant)) == "enlarged"
    # the landlord case itself still holds
    r = reconcile.reconcile({"l": landlord, "t": _digest("T", tenant)})["l"]
    assert r.whole_sheet and r.held is None and r.confirmed == 4


@pytest.mark.parametrize("title, existing, phased", [
    ("EXISTING MECHANICAL PLAN", True, False), ("MECHANICAL PLAN - EXISTING CONDITIONS", True, False),
    ("EXISTING AND NEW WORK PLAN", False, False), ("MECHANICAL PLAN", False, False),
    ("PHASE 1 PLUMBING PLAN", False, True), ("PLUMBING PLAN - ADD ALTERNATE 2", False, True),
    ("PLUMBING PLAN - ALT. #1", False, True), ("PLUMBING PLAN", False, False), (None, False, False),
])
def test_existing_and_phased_titles(title, existing, phased):
    assert reconcile.is_existing_title(title) is existing
    assert reconcile.is_phased_title(title) is phased


def test_an_existing_label_without_its_load_does_not_confirm_a_loaded_one():
    landlord = _digest("L", [_lab(k) for k in LOADS])
    tenant = _digest("T", [_lab((k[0], k[1], ""), existing=True) for k in LOADS])
    r = reconcile.reconcile({"l": landlord, "t": tenant})["l"]
    assert r.matched == 5 and r.matched_loaded == 0 and not r.whole_sheet


def test_demolition_labels_are_left_out_of_the_existing_side():
    landlord = _digest("L", [_lab(k) for k in LOADS])
    demo = _digest("D", [_lab(k, existing=True, demo=True) for k in LOADS])
    r = reconcile.reconcile({"l": landlord, "d": demo})["l"]
    assert r.matched == 0 and not r.whole_sheet


# ------------------------------------------------------------------ the digest (demolition cues)

def _label(text, box, tid):
    lb = labels.parse_pipe_label(text)
    assert lb is not None
    return PipeLabel(raw=text, text_ids=[tid], bbox=box, angle=0.0, size_in=lb.size_in, size_label=lb.size_label,
                     system=lb.system, existing=lb.existing, extra=dict(lb.extra))


def _page(texts):
    return PageData(index=0, width=1000.0, height=800.0, rotation=0, has_vector=True, is_raster=False, image="",
                    image_dpi=150, thumb="", texts=texts)


def test_digest_marks_demolition_by_title_phrase_and_prefix():
    near = (100.0, 100.0, 160.0, 106.0)
    far = (400.0, 300.0, 460.0, 306.0)
    texts = [TextSpan(1, '(E)1"G (84.5 CFH)', near, 6.0, 0.0), TextSpan(2, "TO BE REMOVED", (100.0, 108.0, 150.0, 114.0), 6.0, 0.0),
             TextSpan(3, '(E)1"G (84.5 CFH)', far, 6.0, 0.0), TextSpan(4, '(D)2"G', (400.0, 500.0, 430.0, 506.0), 6.0, 0.0),
             TextSpan(5, '1"G (84.5 CFH)', (700.0, 100.0, 760.0, 106.0), 6.0, 0.0)]
    labs = [_label(texts[0].text, near, 1), _label(texts[2].text, far, 3),
            _label(texts[3].text, texts[3].bbox, 4), _label(texts[4].text, texts[4].bbox, 5)]
    views = [View(0, (0.0, 0.0, 600.0, 800.0), title="MECHANICAL PLAN", kind="plan"),
             View(1, (600.0, 0.0, 1000.0, 400.0), title="DEMOLITION PLAN", kind="plan")]
    d = reconcile.sheet_digest(_page(texts), views, labs, NS(sheet_number="M1.0", title="MECHANICAL PLAN"))
    demo = {tuple(lb["ids"]): lb["demo"] for lb in d["labels"]}
    assert demo == {(1,): True, (3,): False, (4,): True, (5,): True}
    assert d["number"] == "M1.0" and d["grids"] == []
    assert d["removal"] is True and d["phased"] is False and not any(lb["record"] for lb in d["labels"])
    d = reconcile.sheet_digest(_page(texts[2:3]), views, labs[1:2], NS(sheet_number="M1.0", title="EXISTING PLAN"))
    assert d["removal"] is False and [lb["record"] for lb in d["labels"]] == [True]
    # a sheet titled as a demolition plan: everything on it
    d = reconcile.sheet_digest(_page(texts), views, labs, NS(sheet_number="M1.0D", title="MECHANICAL DEMOLITION PLAN"))
    assert all(lb["demo"] for lb in d["labels"])
    # riser diagrams and details repeat plan labels: plan views only
    riser = [View(0, (0.0, 0.0, 1000.0, 800.0), title="GAS RISER DIAGRAM", kind="riser")]
    assert reconcile.sheet_digest(_page(texts), riser, labs, NS(sheet_number="M1.0", title="X"))["labels"] == []


def test_grid_bubbles_on_a_generated_plan():
    with pdf_extract.PDF_LOCK, pdf_extract.open_pdf(str(GENERATED / "set_basic.pdf")) as doc:
        p = doc.load_page(2)  # P1.0A
        try:
            page = pdf_extract.extract_page(p, 2)
        finally:
            p.close()
    assert reconcile.grid_bubbles(page) == ["1", "2", "3", "4", "A", "B", "C"]


# ------------------------------------------------------------------ runs

def _pipe(points, system="GAS", ids=(), existing=False, view_id=0):
    return NS(points=[list(p) for p in points], system=system, existing=existing, view_id=view_id,
              meta={"label_ids": list(ids)})


def test_runs_to_review():
    landlord = _digest("L", [_lab(("GAS", '1-1/4"', "306 CFH"), ids=[1]), _lab(("CD", '3/4"', ""), ids=[2]),
                             _lab(("CD", '3/4"', ""), ids=[3]), _lab(("SAN", '4"', ""), ids=[4]),
                             _lab(("SAN", '3"', ""), ids=[5])])
    tenant = _digest("T", [_lab(("GAS", '1-1/4"', "306 CFH"), existing=True), _lab(("CD", '3/4"', ""), existing=True),
                           _lab(("SAN", '4"', ""), existing=True), _lab(("SAN", '3"', ""), existing=True)])
    pipes = [
        _pipe([(0, 0), (100, 0)], ids=[1]),  # gas main, its load repeats (E)
        _pipe([(50, 0), (50, 40)]),  # a branch teed off it, no label: the same run
        _pipe([(300, 0), (400, 0)]),  # another gas run, not connected
        _pipe([(0, 200), (100, 200)], "CD", ids=[2]),  # 3/4"CD lettered twice on one run: one fact
        _pipe([(100, 200), (150, 200)], "CD", ids=[3]),
        _pipe([(0, 300), (100, 300)], "SAN", ids=[4]),  # 4"S and 3"S on one run: two facts
        _pipe([(100, 300), (100, 350)], "SAN", ids=[5]),
        _pipe([(0, 0), (0, 50)], "GAS", existing=True),  # existing pipe never goes to review
    ]
    res = reconcile.reconcile({"l": landlord, "t": tenant})
    found = reconcile.runs_to_review(pipes, landlord, res["l"])
    assert sorted(run for run, _ in found) == [[0, 1], [5, 6]]
    assert all(where == ["T"] for _, where in found)
    # a sheet that marks existing pipe itself told new from existing on purpose
    marked = _digest("L", landlord["labels"] + [_lab(("CW", '2"', ""), existing=True)] * 2)
    res = reconcile.reconcile({"l": marked, "t": tenant})
    assert reconcile.runs_to_review(pipes, marked, res["l"]) == []


# ------------------------------------------------------------------ the generator's cases, whole job

@pytest.fixture(scope="module")
def client(tmp_path_factory):
    data = tmp_path_factory.mktemp("xcheck-data")
    env = {"DATA_DIR": str(data), "DATABASE_URL": f"sqlite:///{data}/app.db", "LLM_DISABLED": "1",
           "ANTHROPIC_API_KEY": "", "FRONTEND_DIST": str(data / "no-dist")}
    with pytest.MonkeyPatch.context() as mp:
        for k, v in env.items():
            mp.setenv(k, v)
        with TestClient(create_app()) as c:
            yield c
        jobs.wait_all(30)
        jobs.shutdown(wait=True)


def _flagged(pipe: dict) -> bool:
    return bool(pipe.get("notes")) and "Drawn as existing on" in pipe["notes"] and pipe["confidence"] < 0.6


def _check_case(client, name: str, tmp_path) -> None:
    from app import db
    from app.models import Sheet

    variant = CROSSCHECK_CASES[name]
    pdf, truth = render_variant(variant)
    path = tmp_path / f"{name}.pdf"
    path.write_bytes(pdf)
    run = run_document(client, path, name, timeout=3600)
    assert run.job["status"] == "done", run.job
    expect = variant.expect
    by_number = {s["sheet_number"]: s for s in run.sheets}
    mep = by_number["MEP1.0"]
    page = next(p for p in truth["pages"] if p["sheet_number"] == "MEP1.0")
    assert page["extra"]["crosscheck"] == expect
    assert mep["reference_note"] is None, "no stamp or note on the sheet: only the label check decides"
    pipes = run.details[mep["id"]]["pipes"]
    assert pipes, "the sheet is still analysed, for display"
    if expect["reference"] and mep["included"] is False:
        assert any("are drawn as existing (E) on M1.0" in w for w in mep["warnings"]), mep["warnings"]
        assert not any(_flagged(p) for p in pipes)
    elif expect["reference"]:
        # a label lost in reading can leave fewer loaded labels than the whole-sheet rule
        # needs: then the runs carrying the repeated loads must still go to review
        assert not any("are drawn as existing (E)" in w for w in mep["warnings"])
        fallback = [p for p in pipes if p["system"] in expect["fallback_review"]]
        assert fallback and all(_flagged(p) for p in fallback), [(p["system"], p["notes"]) for p in fallback]
        assert name.endswith("_outlined"), "the plain drawing reads every label: the whole-sheet rule must hold"
    else:
        assert mep["included"] is True
        assert not any("are drawn as existing (E)" in w for w in mep["warnings"])
        for p in pipes:
            if p["system"] in expect.get("review", []):
                assert _flagged(p), p
            elif p["system"] in expect.get("not_review", []):
                assert not _flagged(p), p
    # the tenant sheets: in the takeoff, nothing of theirs sent to review by this check
    for number, sheet in by_number.items():
        if number in ("MEP1.0", DEMO_NUMBER) or sheet["status"] != "ready":
            continue
        assert sheet["included"] is True, number
        assert not any(_flagged(p) for p in run.details[sheet["id"]]["pipes"]), number
    if expect["reference"] and mep["included"] is False:
        # re-analysing the sheet keeps the decision (the other sheets' digests are stored)
        job = client.post(f"/api/sheets/{mep['id']}/reanalyze", json={}).json()
        assert wait_job(client, job["id"], timeout=600)["status"] == "done"
        again = client.get(f"/api/sheets/{mep['id']}").json()["sheet"]
        assert again["included"] is False
        assert sum("are drawn as existing (E) on M1.0" in w for w in again["warnings"]) == 1
    if DEMO_NUMBER in by_number:
        with db.session_scope() as s:
            digest = (s.get(Sheet, by_number[DEMO_NUMBER]["id"]).meta or {})[reconcile.DIGEST_KEY]
        demo = [lb for lb in digest["labels"] if lb["existing"]]
        assert len(demo) >= 3 and all(lb["demo"] for lb in demo), "the demolition plan's labels were read"


PLAIN = sorted(n for n in CROSSCHECK_CASES if not n.endswith("_outlined"))
OUTLINED = sorted(n for n in CROSSCHECK_CASES if n.endswith("_outlined"))


@pytest.mark.parametrize("name", PLAIN)
def test_crosscheck_cases(client, name, tmp_path):
    _check_case(client, name, tmp_path)


@pytest.mark.slow
@pytest.mark.parametrize("name", OUTLINED)
def test_crosscheck_cases_read_with_ocr(client, name, tmp_path):
    _check_case(client, name, tmp_path)
