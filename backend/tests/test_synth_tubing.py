"""Dashed curved tubing (docs/realset/PLAN.md section 6, P5) reproduced in the synthetic generator.

``RenderOptions.curved_tubing`` adds two trap primers to P1.1's enlarged restroom plan: a 1/2"
CW branch turning down at each primer and 1/2"T tubing curving from the primer to a floor drain,
drawn in the trap-primer linetype. "dashes" draws every dash as its own little polyline along the
arc (the client's print), "path" one polyline with a dash pattern. ``RenderOptions.tubing_dash``
sets the linetype: the client's 7/3.2 by default, and tight ones whose gaps are within the snap
tolerance (4/2, 7/1.6, 3/1.5), where the graph itself joins the dashes. The rules were developed on the
client's set; every variant here is scored through the whole pipeline and was not tuned on.
"""
from __future__ import annotations

import math
from collections import Counter

import pytest

from tests.fixtures.synth import VARIANTS
from tests.fixtures.synth.build import Variant, render_variant
from tests.fixtures.synth.styles import RenderOptions


def _variant(name: str, size: str = "ARCH_D", **opts) -> Variant:
    return Variant(name, name, ("P1.1",), RenderOptions(**opts), sheet_size=size)


def test_option_is_off_by_default_and_adds_tubing_without_fittings():
    assert RenderOptions().curved_tubing == ""
    assert not any(v.opts.curved_tubing for v in VARIANTS.values())  # never part of the committed fixtures
    _pdf, plain = render_variant(_variant("plain"))
    _pdf, tub = render_variant(_variant("tubing", curved_tubing="dashes"))
    pipes = {p["id"]: p for p in tub["pages"][0]["pipes"]}
    tubes = [p for k, p in pipes.items() if k.startswith("tp_tubing")]
    assert len(tubes) == 2 and all(p["system"] == "CW" and p["size_in"] == 0.5 and len(p["points"]) > 10
                                   for p in tubes)
    # two branches (a tee on the main and an elbow down each), nothing along the tubing
    before = Counter(f["type"] for f in plain["pages"][0]["fittings"])
    after = Counter(f["type"] for f in tub["pages"][0]["fittings"])
    assert after - before == Counter({"tee": 2, "elbow_90": 2})
    for t in tubes:
        for f in tub["pages"][0]["fittings"]:
            assert all(math.dist((f["x"], f["y"]), q) > 1.0 for q in t["points"][1:-1])


@pytest.mark.parametrize("name, size, opts", [
    ("tub_dashes", "ARCH_D", {"curved_tubing": "dashes"}),
    ("tub_path", "ARCH_D", {"curved_tubing": "path"}),
    ("tub_c", "ARCH_D", {"curved_tubing": "dashes", "elbow_down_style": "c_center"}),
    ("tub_half", "ANSI_D", {"curved_tubing": "dashes", "scale": 0.5}),
    ("tub_exploded", "ARCH_D", {"curved_tubing": "path", "exploded": True}),
    # tight linetypes: gaps within the snap tolerance (the graph joins the dashes by itself)
    ("tub_tight_4_2", "ARCH_D", {"curved_tubing": "dashes", "tubing_dash": (4.0, 2.0)}),
    ("tub_tight_7_16", "ARCH_D", {"curved_tubing": "dashes", "tubing_dash": (7.0, 1.6)}),
    ("tub_tight_3_15", "ARCH_D", {"curved_tubing": "dashes", "tubing_dash": (3.0, 1.5)}),
    ("tub_tight_path", "ARCH_D", {"curved_tubing": "path", "tubing_dash": (4.0, 2.0)}),
    ("tub_tight_exploded", "ARCH_D", {"curved_tubing": "path", "exploded": True, "tubing_dash": (7.0, 1.6)}),
    ("tub_tight_c", "ARCH_D", {"curved_tubing": "dashes", "elbow_down_style": "c_center", "tubing_dash": (4.0, 2.0)}),
])
def test_tubing_is_traced_whole_with_no_fittings(tmp_path, name, size, opts):
    from fastapi.testclient import TestClient

    from app import jobs
    from app.main import create_app
    from tests.e2e_helpers import run_document, score_document

    v = _variant(name, size, **opts)
    pdf, truth = render_variant(v)
    path = tmp_path / f"{name}.pdf"
    path.write_bytes(pdf)
    data = tmp_path / "data"
    env = {"DATA_DIR": str(data), "DATABASE_URL": f"sqlite:///{data}/app.db", "LLM_DISABLED": "1",
           "ANTHROPIC_API_KEY": "", "FRONTEND_DIST": str(data / "no-dist")}
    with pytest.MonkeyPatch.context() as mp:
        for k, val in env.items():
            mp.setenv(k, val)
        with TestClient(create_app()) as client:
            run = run_document(client, path, name, timeout=1800)
        jobs.wait_all(30)
        jobs.shutdown(wait=True)
    assert run.job["status"] == "done", run.job
    (s,) = [m for m in score_document(run, truth).sheets if m.get("counted")]
    assert abs(s["lf_err"]) < 0.002, s["lf_err"]
    assert s["recall"] > 0.995 and s["sys_acc"] > 0.995
    assert s["det_fittings"] == s["truth_fittings"]
