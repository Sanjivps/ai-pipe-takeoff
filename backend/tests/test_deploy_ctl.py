"""deploy/ctl.sh upgrade / rollback: release tags, backup first, code and image go back together.

Runs the real script against a throwaway git checkout with a stand-in ``docker`` that records
what it was asked to do (no containers are started).
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
CTL = REPO / "deploy" / "ctl.sh"

pytestmark = pytest.mark.skipif(
    not (shutil.which("git") and shutil.which("bash")), reason="needs git and bash"
)

# Logs every call; "builds" record which code they saw; FAIL_BUILD makes the build fail.
DOCKER_STUB = r"""#!/usr/bin/env bash
echo "docker $*" >> "$STUB_LOG"
case "$*" in
  *" build app"*)
    echo "built $(git -C "$STUB_ROOT" describe --tags --always)" >> "$STUB_LOG"
    [ -f "$STUB_ROOT/../FAIL_BUILD" ] && exit 1 ;;
  *" ps -q app"*) echo cid ;;
  "inspect -f"*) echo healthy ;;
esac
exit 0
"""


def _git(cwd: Path, *args: str, env: dict) -> str:
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True,
                          text=True).stdout.strip()


@pytest.fixture()
def server(tmp_path):
    """An origin with releases v1.0.0, v1.1.0 and v1.2.0-rc1 (main one commit past v1.0.0
    before them), cloned to ``server`` on main the way deploy/README.md installs it."""
    home = tmp_path / "home"
    home.mkdir()
    env = {**os.environ, "HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    env.pop("GIT_DIR", None)
    env.pop("GIT_WORK_TREE", None)
    origin = tmp_path / "origin"
    (origin / "deploy").mkdir(parents=True)
    _git(origin, "init", "-q", "-b", "main", env=env)

    def release(name: str, tag: str | None, extra_lines: int) -> None:
        # Releases differ in length, as real ones do: the running script is rewritten mid-run.
        body = CTL.read_text()
        head, rest = body.split("\n", 1)
        (origin / "deploy" / "ctl.sh").write_text(head + "\n" + "#\n" * extra_lines + rest)
        (origin / "deploy" / "ctl.sh").chmod(0o755)
        (origin / "docker-compose.prod.yml").write_text(f"# {name}\n")
        _git(origin, "add", "-A", env=env)
        _git(origin, "commit", "-q", "-m", name, env=env)
        if tag:
            _git(origin, "tag", tag, env=env)

    release("one", "v1.0.0", 0)
    release("two", None, 3)
    release("three", "v1.1.0", 40)
    release("four", "v1.2.0-rc1", 80)
    srv = tmp_path / "server"
    _git(tmp_path, "clone", "-q", str(origin), str(srv), env=env)
    _git(srv, "checkout", "-q", "main", env=env)
    _git(srv, "reset", "-q", "--hard", "v1.0.0", env=env)  # installed at the first release
    _git(origin, "commit", "-q", "--allow-empty", "-m", "five", env=env)
    (srv / "deploy" / ".env").write_text("DOMAIN=example.com\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text(DOCKER_STUB)
    (bin_dir / "docker").chmod(0o755)
    log = tmp_path / "docker.log"
    env.update(PATH=f"{bin_dir}{os.pathsep}{env['PATH']}", STUB_LOG=str(log), STUB_ROOT=str(srv))

    class Server:
        root = srv

        @staticmethod
        def ctl(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run(["bash", str(srv / "deploy" / "ctl.sh"), *args], env=env,
                                  capture_output=True, text=True, timeout=60)

        @staticmethod
        def at() -> str:
            return _git(srv, "describe", "--tags", "--always", env=env)

        @staticmethod
        def calls() -> list[str]:
            return log.read_text().splitlines() if log.exists() else []

        @staticmethod
        def fail_build() -> None:
            (tmp_path / "FAIL_BUILD").touch()

    return Server


def _index(calls: list[str], needle: str) -> int:
    return next(i for i, c in enumerate(calls) if needle in c)


def test_upgrade_checks_out_the_latest_release_after_a_backup(server):
    run = server.ctl("upgrade")
    assert run.returncode == 0, run.stdout + run.stderr
    assert server.at() == "v1.1.0"  # the pre-release is not picked by default
    calls = server.calls()
    assert _index(calls, "estimator-backup-loop once") < _index(calls, "docker tag")
    assert "built v1.1.0" in calls  # the image is built from the release, not the old code
    assert "Upgraded to v1.1.0." in run.stdout


def test_upgrade_to_a_named_tag_and_rollback_returns_code_and_image(server):
    run = server.ctl("upgrade", "v1.2.0-rc1")
    assert run.returncode == 0, run.stdout + run.stderr
    assert server.at() == "v1.2.0-rc1"
    run = server.ctl("rollback")
    assert run.returncode == 0, run.stdout + run.stderr
    assert server.at() == "v1.0.0"
    assert _git(server.root, "symbolic-ref", "--short", "HEAD", env=os.environ) == "main"
    assert any(c.startswith("docker tag estimator:previous") for c in server.calls())


def test_unknown_tag_or_local_changes_change_nothing(server):
    run = server.ctl("upgrade", "v9.9.9")
    assert run.returncode != 0 and "no release tag 'v9.9.9'" in run.stderr
    (server.root / "docker-compose.prod.yml").write_text("# edited on the server\n")
    run = server.ctl("upgrade")
    assert run.returncode != 0 and "local changes" in run.stderr
    assert server.at() == "v1.0.0"
    assert not any("backup" in c for c in server.calls())


def test_a_failed_build_puts_the_code_back(server):
    server.fail_build()
    run = server.ctl("upgrade")
    assert run.returncode != 0 and "the build failed" in run.stderr
    assert server.at() == "v1.0.0"
    assert not any(" up -d" in c for c in server.calls())


def test_no_checkout_rebuilds_the_current_code(server):
    run = server.ctl("upgrade", "--no-checkout")
    assert run.returncode == 0, run.stdout + run.stderr
    assert server.at() == "v1.0.0"
    assert "built v1.0.0" in server.calls()


def test_downgrade_warns_about_the_database(server):
    assert server.ctl("upgrade").returncode == 0
    run = server.ctl("upgrade", "v1.0.0")
    assert run.returncode == 0, run.stdout + run.stderr
    assert "older than the running code" in run.stderr
    assert server.at() == "v1.0.0"


def test_no_fetch_changes_nothing(server):
    _git(server.root, "remote", "set-url", "origin", str(server.root.parent / "gone"), env=os.environ)
    run = server.ctl("upgrade")
    assert run.returncode != 0 and "could not fetch release tags" in run.stderr
    assert server.at() == "v1.0.0"
    assert not any("backup" in c for c in server.calls())


def test_rollback_after_a_rebuild_in_place_keeps_the_code(server):
    assert server.ctl("upgrade").returncode == 0  # v1.0.0 -> v1.1.0
    assert server.ctl("upgrade", "--no-checkout").returncode == 0  # previous image = v1.1.0 now
    run = server.ctl("rollback")
    assert run.returncode == 0, run.stdout + run.stderr
    assert server.at() == "v1.1.0"  # the code the previous image was built from
