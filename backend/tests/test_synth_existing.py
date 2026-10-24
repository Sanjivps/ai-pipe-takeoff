"""Track E conventions (docs/realset/PLAN.md) reproduced in the synthetic generator
(``tests/fixtures/synth/existing.py``) and run through view detection, label reading and pipe
detection.

``ex_thin`` (existing work in one thin pen, every leader convention, an enlarged plan drafted
in the thin pen for new work) is the drawing the rules were developed on; ``ex_thin_mono``
(monochrome system pens), ``ex_thin_half`` (printed half size) and ``ex_thin_outlined`` (text
as glyph outlines, read back with OCR; slow) were not tuned on. ``ex_all_existing`` is an
overall plan of existing work only (0 new LF), ``ex_same`` the control with existing work in its
system's pen (labels decide; three (E) gas lines in the gas pen do not make it a status pen)
and ``ex_none`` the plan with every option off. Added in review, not tuned on: ``ex_heavy``,
``ex_screened`` and ``ex_colour_mono`` (existing work heavier, halftone gray, one coloured pen) and
the control ``ex_mono_leaders`` (one pen for water, gas and vents; new work in it labelled by
leaders stays new).
"""
from __future__ import annotations

import json

import pytest

from tests.fixtures.synth import VARIANTS
from tests.fixtures.synth.existing import EXISTING_VARIANTS, ExistingOptions, render_existing
from tests.fixtures.synth.styles import RenderOptions
from tests.pipe_helpers import _PolyIndex, _sample, analyze_variant, score_page


def test_options_are_off_by_default():
    assert ExistingOptions() == EXISTING_VARIANTS["ex_none"].conv
    assert RenderOptions().existing_pen == "same"
    assert not set(EXISTING_VARIANTS) & set(VARIANTS)  # never part of the committed fixtures
    a, ta = render_existing(EXISTING_VARIANTS["ex_thin"])
    b, tb = render_existing(EXISTING_VARIANTS["ex_thin"])
    assert a == b and ta == tb  # deterministic


def _status_share(run, system: bool = True) -> float:
    """Share of the truth LF covered by a detected pipe of the same new / existing status (and
    the same system)."""
    tp = run.truth
    views = {v["index"]: v for v in tp["views"] if v.get("pts_per_ft")}
    det = run.result.pipes
    idx = _PolyIndex([p.points for p in det])
    tol = max(1.0, 0.3 * 7.0 * (tp["page_width"] / 2592.0 if tp["page_width"] < 2000 else 1.0))
    tot = ok = 0.0
    for t in tp["pipes"]:
        ppf = views[t["view_index"]]["pts_per_ft"]
        for x, y, ux, uy, w in _sample(t["points"], 0.25 * ppf):
            tot += w
            hits = idx.covering(x, y, ux, uy, tol)
            if any((det[h].system == t["system"] or not system) and det[h].existing == t["existing"] for h in hits):
                ok += w
    return ok / tot if tot else 1.0


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    out = tmp_path_factory.mktemp("existing")
    done = {}
    for name, v in EXISTING_VARIANTS.items():
        if v.opts.outlined:
            continue
        pdf, truth = v.render()
        (out / f"{name}.pdf").write_bytes(pdf)
        (out / f"{name}.truth.json").write_text(json.dumps(truth), encoding="utf-8")
        [run] = analyze_variant(name, out)
        done[name] = run
    return done


@pytest.mark.parametrize("name", ["ex_thin", "ex_thin_mono", "ex_thin_half", "ex_heavy", "ex_screened",
                                  "ex_colour_mono", "ex_mono_leaders", "ex_all_existing", "ex_same", "ex_none"])
def test_new_and_existing_follow_the_drawing(runs, name):
    run = runs[name]
    m = score_page(run)
    # (unlabelled existing linework at the units, and the unlabelled new gas of ex_mono_leaders,
    # have no system to read: only their status counts)
    share = _status_share(run, system=name not in ("ex_all_existing", "ex_mono_leaders"))
    new_t = sum(v for k, v in m["truth_lf_by_key"].items() if k.endswith("|N"))
    new_d = sum(v for k, v in m["det_lf_by_key"].items() if k.endswith("|N"))
    if name in ("ex_same", "ex_none"):
        # controls: the CW pen draws new and existing work, so the unlabelled new tie-in between
        # the new and the existing CW main is read as existing (4 ft): labels alone cannot tell
        assert share >= 0.98, (name, share, m["det_lf_by_key"])
        assert new_d == pytest.approx(new_t - 4.0, abs=0.5)
        if name == "ex_same":  # one pen per system: unlabelled gas stays new
            gas_new = sum(v for k, v in m["det_lf_by_key"].items() if k.startswith("GAS|") and k.endswith("|N"))
            assert gas_new == pytest.approx(22.0, abs=0.5)
        return
    assert share >= 0.995, (name, share, m["det_lf_by_key"])
    assert new_d == pytest.approx(new_t, abs=0.5), (name, m["det_lf_by_key"], m["truth_lf_by_key"])
    if name == "ex_all_existing":
        assert new_d == 0.0


@pytest.mark.parametrize("name", ["ex_thin", "ex_thin_mono", "ex_thin_half"])
def test_leader_conventions_label_the_right_pipe(runs, name):
    det = score_page(runs[name])["det_lf_by_key"]
    assert det.get("VENT|2|N") == pytest.approx(24.0, abs=0.3)  # leader landing on the waste/vent tee
    assert det.get("SAN|2|N") == pytest.approx(5.0, abs=0.3)  # arrow on the trap circle past the arm
    assert det.get("CW|0.75|N") == pytest.approx(7.0, abs=0.3)  # a gray stroke from its text is no leader
    assert det.get("SAN|3|N") == pytest.approx(62.0, abs=0.3)
    assert det.get("HW|1|N") == pytest.approx(24.0, abs=0.3)  # the enlarged plan's thin pen is new work there
    # straight landing: the 1/2" branch keeps its size (the unlabelled tie-in's size is a guess)
    assert det.get("CW|0.5|N", 0.0) >= 7.0 - 0.3


@pytest.mark.slow
def test_outlined_print_reads_the_same(tmp_path):
    """Half-size print with every glyph an outline: the text comes back through OCR."""
    from fastapi.testclient import TestClient

    from app import jobs
    from app.main import create_app
    from tests.e2e_helpers import run_document

    v = EXISTING_VARIANTS["ex_thin_outlined"]
    pdf, truth = v.render()
    path = tmp_path / f"{v.name}.pdf"
    path.write_bytes(pdf)
    data = tmp_path / "data"
    env = {"DATA_DIR": str(data), "DATABASE_URL": f"sqlite:///{data}/app.db", "LLM_DISABLED": "1",
           "ANTHROPIC_API_KEY": "", "FRONTEND_DIST": str(data / "no-dist")}
    with pytest.MonkeyPatch.context() as mp:
        for k, val in env.items():
            mp.setenv(k, val)
        with TestClient(create_app()) as client:
            run = run_document(client, path, v.name, timeout=1800)
        jobs.wait_all(30)
        jobs.shutdown(wait=True)
    assert run.job["status"] == "done", run.job
    pipes = [p for d in run.details.values() for p in d["pipes"]]
    new_ft = sum(p["length_ft"] for p in pipes if not p["existing"])
    old_ft = sum(p["length_ft"] for p in pipes if p["existing"])
    want_new = sum(p["length_ft"] for p in truth["pages"][0]["pipes"] if not p["existing"])
    want_old = sum(p["length_ft"] for p in truth["pages"][0]["pipes"] if p["existing"])
    assert new_ft == pytest.approx(want_new, rel=0.03)
    assert old_ft == pytest.approx(want_old, rel=0.03)
