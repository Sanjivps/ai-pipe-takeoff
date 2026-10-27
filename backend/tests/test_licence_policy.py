"""The licence policy check (scripts/generate_licenses.py): what it allows, what it refuses, and
that THIRD_PARTY_LICENSES.md matches the policy. No network, no Docker (the package lists are
made up here; the real lists are checked by `make ci` / the CI licences and docker jobs)."""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def gl():
    spec = importlib.util.spec_from_file_location("generate_licenses", REPO / "scripts" / "generate_licenses.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["generate_licenses"] = mod
    spec.loader.exec_module(mod)
    return mod


def _row(name, lic, **kw):
    return {"name": name, "version": "1.0", "license": lic, "url": "https://example.com", **kw}


@pytest.mark.parametrize("expr,cls", [
    ("MIT", "permissive"), ("BSD-3-Clause OR Apache-2.0", "permissive"), ("Apache-2.0 WITH LLVM-exception", "permissive"),
    ("MPL-2.0", "weak-copyleft"), ("LGPL-2.1-or-later", "weak-copyleft"), ("GPL-3.0-with-GCC-exception", "weak-copyleft"),
    ("MPL-2.0 AND MIT", "weak-copyleft"), ("GPL-3.0-only", "strong-copyleft"), ("AGPL-3.0", "strong-copyleft"),
    ("GPL-2.0 OR MIT", "permissive"), ("SSPL-1.0", "strong-copyleft"), ("Proprietary", "unknown"),
])
def test_classify(gl, expr, cls):
    assert gl.classify(expr) == cls


def test_check_refuses_gpl_unknown_and_unreviewed_weak_copyleft(gl):
    ok = [_row("certifi", "MPL-2.0"), _row("numpy", "BSD-3-Clause")]
    assert gl.check(ok, [], []) == []
    bad = gl.check([_row("somegpl", "GPL-3.0-only"), _row("mystery", "Proprietary")], [_row("newmpl", "MPL-2.0")], [])
    assert any(b.startswith("somegpl") for b in bad) and any(b.startswith("mystery") for b in bad)
    assert any("newmpl" in b and "not reviewed" in b for b in bad)


def test_build_only_nuget_packages_are_not_shipped(gl):
    assert gl.check([], [], [_row("Microsoft.NET.ILLink.Tasks", "MIT", build_only=True)]) == []
    assert gl.check([], [], [_row("SomeNet", "GPL-3.0-only")]) != []


def test_every_reviewed_and_curated_component_is_allowed(gl):
    assert gl.check([], [], []) == []  # the curated table itself passes
    for name, lic in gl.LINKED_DEBIAN.items():
        assert gl.classify(lic) in ("permissive", "weak-copyleft"), name


def test_image_audit_flags_an_unreviewed_linked_debian_library_and_gpl_modules(gl):
    audit = {"failed_imports": [], "packages": [{"name": "libc6", "version": "2.41", "licenses": ["LGPL-2.1+"]}],
             "linked": {"libc6": {"server": ["/usr/lib/x/libc.so.6"]}},
             "never_imported": {m: False for m in gl.NEVER_IMPORTED}}
    assert gl.image_problems(audit) == []
    audit["linked"]["libreadline8t64"] = {"server": ["/usr/lib/x/libreadline.so.8"]}
    audit["never_imported"]["readline"] = True
    problems = gl.image_problems(audit)
    assert any("libreadline8t64" in p and "not been reviewed" in p for p in problems)
    assert any("imported readline" in p for p in problems)
    section = gl.render_image(audit, "estimator:test")
    assert "| libc6 | 2.41 | LGPL-2.1+ | yes (server): LGPL-2.1-or-later |" in section


def test_missing_dependency_is_reported(gl, tmp_path, monkeypatch):
    out = tmp_path / "THIRD_PARTY_LICENSES.md"
    out.write_text("| numpy | 2.0 | BSD-3-Clause | ok | x |\n")
    monkeypatch.setattr(gl, "OUT", out)
    assert gl.missing_from_file([_row("numpy", "BSD-3-Clause")], [], []) == []
    assert gl.missing_from_file([_row("newpkg", "MIT")], [], [])[0].startswith("newpkg is not listed")


def test_the_committed_licence_file_follows_the_policy(gl):
    text = (REPO / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8")
    assert "**No strong-copyleft (GPL/AGPL) or unrecognised licences in the product" in text
    assert "## What the weak-copyleft licences ask of us (plain English)" in text
    assert "NOT ALLOWED" not in text and "REVIEW:" not in text and "NOT REVIEWED" not in text
    assert "| ACadSharp |" in text and "<!-- debian-packages:start -->" in text
    # the DWG converter's lock file and the listed .NET packages agree
    lock = json.loads((REPO / "tools" / "dwg2dxf" / "packages.lock.json").read_text())
    names = {n for deps in lock["dependencies"].values() for n in deps}
    for n in names:
        assert re.search(rf"^\| {re.escape(n)} \| ", text, re.M), n
