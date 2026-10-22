"""docs/TRAINING.md describes the synthetic demo set the way the app shows it."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TRAINING = ROOT / "docs" / "TRAINING.md"
TRUTH = ROOT / "backend" / "tests" / "fixtures" / "generated" / "set_basic.truth.json"


def _pages() -> dict[str, dict]:
    return {p["sheet_number"]: p for p in json.loads(TRUTH.read_text(encoding="utf-8"))["pages"]}


def _as_shown(title: str) -> str:
    """The app shows titles display-cased with an en dash ('PLUMBING PLAN - AREA B' reads
    'Plumbing Plan – Area B'); compare them without the case and dash style."""
    return title.replace("\u2013", "-").casefold()


def test_sheet_titles_quoted_in_exercises_match_the_demo_set():
    text = TRAINING.read_text(encoding="utf-8")
    quoted = re.findall(r"\*\*([A-Z]+\d[\w.]*)\*\* \(titled \*([^*]+)\*\)", text)
    assert quoted, "exercises name their sheets by title"
    pages = _pages()
    for number, title in quoted:
        assert _as_shown(pages[number]["title"]) == _as_shown(title), number


def test_count_by_example_exercise_matches_the_roof_drains_on_its_sheet():
    text = TRAINING.read_text(encoding="utf-8")
    m = re.search(r"Open \*\*([\w.]+)\*\* \(titled [^)]*\)\. It has (\d+) roof drains", text)
    assert m
    fixtures = _pages()[m.group(1)]["fixtures"]
    assert sum(f["type"] == "roof_drain" for f in fixtures) == int(m.group(2))


def test_material_handed_to_trainees_is_in_the_repository():
    text = TRAINING.read_text(encoding="utf-8")
    paths = set(re.findall(r"`((?:backend|demo|docs)/[^`\s]+\.\w+)`", text))
    assert paths
    try:
        tracked = set(subprocess.run(["git", "ls-files", *sorted(paths)], cwd=ROOT, capture_output=True,
                                     text=True, check=True).stdout.split())
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git not available")
    # demo/out/ is gitignored: the guide may name it only as where a recording is written.
    for p in paths - tracked:
        assert p.startswith("demo/out/"), f"{p} is not in the repository"
        line = next(ln for ln in text.splitlines() if p in ln)
        assert "writes" in line, f"{p} is presented as shipped material"
