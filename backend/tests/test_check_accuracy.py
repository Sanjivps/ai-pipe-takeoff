"""The CI accuracy gate (scripts/check_accuracy.py) compares evaluate.py rows with the baseline."""
from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import check_accuracy as ca  # noqa: E402

ROW = {"truth_lf": "601.2", "lf_err": "+0.0%", "recall": "100.0%", "system": "100.0%", "size": "99.6%",
       "fp": "0.0%", "scale": "1/1", "fittings": "68/68", "fixtures": "100.0% / 100.0%"}
MANUAL = {"truth_lf": "1655.5", "lf_err": "manual", "recall": "–", "system": "–", "size": "–", "fp": "–",
          "scale": "–", "fittings": "–", "fixtures": "manual"}


def test_the_committed_baseline_covers_every_evaluate_variant():
    import evaluate

    baseline = json.loads(ca.BASELINE.read_text(encoding="utf-8"))
    original = {"set_basic", "plan_rotated", "plan_layers", "plan_exploded", "plan_samestyle", "plan_halfsize",
                "plan_shx", "plan_outlined", "set_raster"}
    assert original <= set(baseline)
    assert set(baseline) <= set(evaluate.ALL_VARIANTS)
    for row in baseline.values():
        assert set(ca.METRICS) <= set(row)


def test_identical_rows_pass():
    assert ca.compare({"a": ROW}, {"a": dict(ROW)}, 0.5) == ([], [])


def test_small_noise_within_tolerance_passes_but_is_noted():
    problems, notes = ca.compare({"a": ROW}, {"a": {**ROW, "size": "99.3%", "lf_err": "-0.4%"}}, 0.5)
    assert problems == [] and len(notes) == 2


def test_regressions_fail():
    worse = {**ROW, "lf_err": "+1.2%", "recall": "98.0%", "fp": "1.0%", "scale": "0/1",
             "fittings": "66/68", "fixtures": "100.0% / 97.0%"}
    problems, _ = ca.compare({"a": ROW}, {"a": worse}, 0.5)
    assert {p.split(": ")[1].split()[0] for p in problems} == {"lf_err", "recall", "fp", "scale", "fittings",
                                                              "fixtures"}


def test_improvements_and_new_numbers_pass():
    better = {"a": {**ROW, "size": "100.0%"}, "raster": {**ROW, "recall": "80.0%"}, "new": ROW}
    problems, notes = ca.compare({"a": ROW, "raster": MANUAL}, better, 0.5)
    assert problems == []
    assert any("new variant" in n for n in notes)


def test_losing_a_number_or_a_variant_fails():
    problems, _ = ca.compare({"a": ROW, "b": ROW}, {"a": {**ROW, "lf_err": "no scale"}}, 0.5)
    assert "b: missing from the report" in problems
    assert any(p.startswith("a: lf_err was") for p in problems)


def test_fitting_count_closer_to_truth_is_fine_either_side():
    base = {**ROW, "fittings": "134/135"}
    assert ca.compare({"a": base}, {"a": {**ROW, "fittings": "135/135"}}, 0.5)[0] == []
    assert ca.compare({"a": base}, {"a": {**ROW, "fittings": "136/135"}}, 0.5)[0] == []
    assert ca.compare({"a": base}, {"a": {**ROW, "fittings": "137/135"}}, 0.5)[0]


def test_cli_with_saved_rows(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    base = tmp_path / "base.json"
    base.write_text(json.dumps({"a": ROW}))
    rows = tmp_path / "rows.json"
    rows.write_text(json.dumps({"a": {**ROW, "recall": "90.0%"}}))
    assert ca.main(["--baseline", str(base), "--rows", str(rows)]) == 1
    assert "REGRESSION: a: recall 100.0% -> 90.0%" in capsys.readouterr().out
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert ca.main(["--baseline", str(base), "--rows", str(rows), "--update"]) == 0
    assert ca.main(["--baseline", str(base), "--rows", str(rows)]) == 0
    assert "Accuracy vs baseline" in summary.read_text()
