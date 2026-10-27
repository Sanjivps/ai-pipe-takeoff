#!/usr/bin/env python3
"""Release check (part of `make ci`, the licences job): the version in the code agrees with
the web app's and with a release tag on the checked-out commit.

* ``RELEASE_VERSION`` in backend/app/config.py == ``version`` in frontend/package.json;
* when HEAD carries a release tag ``vX.Y.Z`` (or ``vX.Y.Z-rc1``), both equal ``X.Y.Z``
  (``X.Y.Z-rc1``): tag a release only after setting them (HANDOVER.md > Releasing).

Exit 1 with what to change; 0 otherwise.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def code_version() -> str:
    text = (ROOT / "backend" / "app" / "config.py").read_text(encoding="utf-8")
    m = re.search(r'^RELEASE_VERSION = "([^"]+)"', text, re.MULTILINE)
    if not m:
        raise SystemExit("backend/app/config.py has no RELEASE_VERSION")
    return m.group(1)


def web_version() -> str:
    return str(json.loads((ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))["version"])


def head_tags() -> list[str]:
    try:
        out = subprocess.run(["git", "-C", str(ROOT), "tag", "--points-at", "HEAD", "--list", "v[0-9]*"],
                             capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return []  # not a git checkout (a copied release): nothing to compare with
    return [t.strip() for t in out.splitlines() if t.strip()]


def main() -> int:
    code, web = code_version(), web_version()
    problems = []
    if code != web:
        problems.append(f"RELEASE_VERSION {code} (backend/app/config.py) differs from version {web} "
                        "(frontend/package.json): set both to the release")
    for tag in head_tags():
        if tag[1:] != code:
            problems.append(f"this commit is tagged {tag} but RELEASE_VERSION is {code}: set RELEASE_VERSION and "
                            f"the frontend version to {tag[1:]}, commit, and tag that commit")
    for p in problems:
        print(f"release check: {p}", file=sys.stderr)
    if not problems:
        print(f"release check: version {code}" + (f" (tag {', '.join(head_tags())})" if head_tags() else ""))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
