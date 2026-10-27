"""The version the app reports comes from the release the image was built from (APP_RELEASE,
set by deploy/ctl.sh from ``git describe --tags``), and the code's own version must match a
release tag on its commit (scripts/check_release.py, part of ``make ci``)."""
from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

from app import config

REPO = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("described, version", [
    ("v1.0.1", "1.0.1"),
    ("v1.0.1-3-gabc1234", "1.0.1+3.gabc1234"),
    ("v1.2.0-rc1", "1.2.0-rc1"),
    ("v1.2.0-rc1-12-g0123456789", "1.2.0-rc1+12.g0123456789"),
])
def test_the_running_version_is_the_release_the_image_was_built_from(described, version):
    assert config.app_version(described) == version


@pytest.mark.parametrize("described", ["", "abc1234", "unknown", "main"])
def test_without_a_release_tag_the_code_version_is_used(described):
    assert config.app_version(described) == config.RELEASE_VERSION


def _check_release():
    spec = importlib.util.spec_from_file_location("check_release", REPO / "scripts" / "check_release.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_code_and_web_app_versions_agree():
    package = json.loads((REPO / "frontend" / "package.json").read_text())
    assert package["version"] == config.RELEASE_VERSION


def test_release_check_fails_when_the_tag_on_the_commit_does_not_match(monkeypatch, capsys):
    check = _check_release()
    monkeypatch.setattr(check, "head_tags", lambda: [f"v{config.RELEASE_VERSION}"])
    assert check.main() == 0
    monkeypatch.setattr(check, "head_tags", lambda: ["v9.9.9"])
    assert check.main() == 1
    assert "tagged v9.9.9 but RELEASE_VERSION is" in capsys.readouterr().err
    monkeypatch.setattr(check, "head_tags", lambda: [])
    monkeypatch.setattr(check, "web_version", lambda: "0.0.1")
    assert check.main() == 1


def test_release_check_runs_on_this_checkout():
    if subprocess.run(["git", "-C", str(REPO), "rev-parse"], capture_output=True).returncode != 0:
        pytest.skip("not a git checkout")
    assert _check_release().main() == 0
