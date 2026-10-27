"""deploy/ctl.sh upgrade / rollback: release tags, backup first, code and image go back together.

Runs the real script against a throwaway git checkout with a stand-in ``docker`` that records
what it was asked to do (no containers are started).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
CTL = REPO / "deploy" / "ctl.sh"

pytestmark = pytest.mark.skipif(
    not (shutil.which("git") and shutil.which("bash")), reason="needs git and bash"
)

# A stand-in for ``docker`` with just enough state for ctl.sh: images (tag -> id, revision
# label), the app container (image id, config hash: "config_hash" stands for deploy/.env's
# contents), and running analyses. Logs every
# call; "builds" record which code they saw; FAIL_BUILD makes the build fail. ``compose run``
# reads its stdin to the end, as the real one does unless told not to.
DOCKER_STUB = r"""#!PYTHON
import json, os, subprocess, sys
from pathlib import Path

args = sys.argv[1:]
state_file = Path(os.environ["STUB_STATE"])
state = json.loads(state_file.read_text())
with open(os.environ["STUB_LOG"], "a") as log:
    log.write("docker " + " ".join(args) + "\n")
root = os.environ["STUB_ROOT"]

def save():
    state_file.write_text(json.dumps(state))

def note(line):
    with open(os.environ["STUB_LOG"], "a") as log:
        log.write(line + "\n")

def image_tag():
    tag = "estimator:latest"
    for line in Path(root, "deploy", ".env").read_text().splitlines():
        if line.startswith("ESTIMATOR_IMAGE=") and line.split("=", 1)[1]:
            tag = line.split("=", 1)[1]
    return tag

if args[:1] == ["compose"]:
    rest = args[1:]
    while rest and rest[0] in ("--project-directory", "--env-file", "-f"):
        rest = rest[2:]
    if rest[:1] == ["--dry-run"]:
        img = state["images"].get(image_tag()) or {}
        c = state["container"] or {}
        same = c.get("hash") == state["config_hash"] and c.get("image") == img.get("id")
        print(" DRY-RUN MODE -  Container estimator-app-1  " + ("Running" if same else "Recreate"))
        sys.exit(0)
    sub = rest[0] if rest else ""
    if sub == "build":
        desc = subprocess.run(["git", "-C", root, "describe", "--tags", "--always"],
                              capture_output=True, text=True).stdout.strip()
        note("built " + desc)
        if Path(root, "..", "FAIL_BUILD").exists():
            sys.exit(1)
        state["n"] += 1
        state["images"][image_tag()] = {"id": "sha256:%d" % state["n"],
                                        "rev": os.environ.get("APP_REVISION", "")}
    elif sub == "ps":
        if state["container"]:
            print("cid")
    elif sub == "up":
        img = state["images"].get(image_tag())
        if img is None:
            sys.exit(1)
        # The app migrates the database on start, and cannot start on a database newer than
        # it knows: then 'up' fails, as the real one does when caddy / backup wait for it.
        head, db_rev = img.get("head", ""), state.get("db_rev", "")
        healthy = not (head and db_rev and db_rev > head) and not Path(root, "..", "FAIL_START").exists()
        state["container"] = {"image": img["id"], "hash": state["config_hash"], "healthy": healthy}
        if healthy and head and head > db_rev:
            state["db_rev"] = head
        if not healthy:
            save()
            print("dependency failed to start: container estimator-app-1 is unhealthy", file=sys.stderr)
            sys.exit(1)
    elif sub == "exec":
        script = sys.stdin.read()
        if "jobs" in script:
            print(state["jobs"])
    elif sub == "run":
        sys.stdin.read()
        if "once" in rest and Path(root, "..", "FAIL_BACKUP").exists():
            sys.exit(1)
        script = " ".join(rest)
        if "current_revision" in script:
            print(state.get("db_rev", ""))
        if "app.db downgrade" in script:
            if Path(root, "..", "FAIL_DOWNGRADE").exists():
                print("alembic: downgrade failed", file=sys.stderr)
                sys.exit(1)
            state["db_rev"] = rest[rest.index("--to") + 1]
        if "pre-upgrade" in script and "ls -t" in script:
            print("/backups/estimator-backup-20261027-120000-pre-upgrade.tar.gz")
        if "age-keygen" in rest:
            pub = "age1" + "q" * 58
            if "-y" in rest:
                print(pub)
            else:
                print("# created: 2026-10-27T00:00:00Z\n# public key: " + pub + "\nAGE-SECRET-KEY-1" + "X" * 58)
        if any("backup.py verify" in a for a in rest) and Path(root, "..", "FAIL_VERIFY").exists():
            print("error: This key cannot open the backup", file=sys.stderr)
            sys.exit(1)
    save()
    sys.exit(0)
if args[:1] == ["inspect"]:
    print("healthy" if (state["container"] or {}).get("healthy", True) else "unhealthy")
    sys.exit(0)
if args[:1] == ["run"] and "head_revision" in " ".join(args):
    img = next((state["images"][a] for a in args if a in state["images"]), {})
    print(img.get("head", ""))
    sys.exit(0)
if args[:2] == ["image", "inspect"]:
    img = state["images"].get(args[-1])
    if img is None:
        sys.exit(1)
    if "-f" in args:
        fmt = args[args.index("-f") + 1]
        print(img["rev"] if "revision" in fmt else img["id"])
    sys.exit(0)
if args[:1] == ["tag"]:
    state["images"][args[2]] = dict(state["images"][args[1]])
    save()
sys.exit(0)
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
    (bin_dir / "docker").write_text(DOCKER_STUB.replace("#!PYTHON", "#!" + sys.executable, 1))
    (bin_dir / "docker").chmod(0o755)
    log = tmp_path / "docker.log"
    state = tmp_path / "docker-state.json"
    # Running v1.0.0: its image (labelled with its revision, as ctl.sh builds it) and the app.
    rev = _git(srv, "rev-parse", "--short", "HEAD", env=env)
    state.write_text(json.dumps({"n": 1, "images": {"estimator:latest": {"id": "sha256:1", "rev": rev}},
                                 "container": {"image": "sha256:1", "hash": "h1"},
                                 "config_hash": "h1", "jobs": 0}))
    env.update(PATH=f"{bin_dir}{os.pathsep}{env['PATH']}", STUB_LOG=str(log), STUB_ROOT=str(srv),
               STUB_STATE=str(state), ESTIMATOR_HEALTH_WAIT_S="5")

    class Server:
        root = srv

        @staticmethod
        def ctl(*args: str, input: str = "") -> subprocess.CompletedProcess:
            return subprocess.run(["bash", str(srv / "deploy" / "ctl.sh"), *args], env=env,
                                  input=input, capture_output=True, text=True, timeout=60)

        @staticmethod
        def state() -> dict:
            return json.loads(state.read_text())

        @staticmethod
        def set_state(**changes) -> None:
            state.write_text(json.dumps({**json.loads(state.read_text()), **changes}))

        @staticmethod
        def at() -> str:
            return _git(srv, "describe", "--tags", "--always", env=env)

        @staticmethod
        def calls() -> list[str]:
            return log.read_text().splitlines() if log.exists() else []

        @staticmethod
        def fail_build() -> None:
            (tmp_path / "FAIL_BUILD").touch()

        @staticmethod
        def fail_backup() -> None:
            (tmp_path / "FAIL_BACKUP").touch()

        @staticmethod
        def fail_verify() -> None:
            (tmp_path / "FAIL_VERIFY").touch()

        @staticmethod
        def fail_downgrade() -> None:
            (tmp_path / "FAIL_DOWNGRADE").touch()

        @staticmethod
        def fail_start() -> None:
            (tmp_path / "FAIL_START").touch()

        @staticmethod
        def key_file() -> Path:
            key = tmp_path / "backup key.txt"  # a space in the path, on purpose
            key.write_text("AGE-SECRET-KEY-1" + "X" * 58 + "\n")
            key.chmod(0o600)
            return key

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


def test_restore_reads_the_answer_from_a_pipe(server):
    run = server.ctl("restore", "estimator-backup-20261021-023000.tar.gz", input="RESTORE\n")
    assert run.returncode == 0, run.stdout + run.stderr
    calls = server.calls()
    assert _index(calls, "estimator-backup-loop once") < _index(calls, "scripts/backup.py restore")
    assert "Restored estimator-backup-20261021-023000.tar.gz" in run.stdout


def test_restore_without_an_answer_says_cancelled(server):
    run = server.ctl("restore", "estimator-backup-20261021-023000.tar.gz", input="")
    assert run.returncode != 0 and "cancelled" in run.stderr
    assert not any("backup-loop" in c or "backup.py" in c for c in server.calls())


def test_previous_image_name_comes_from_deploy_env_and_pruning_is_limited_to_this_app(server):
    with (server.root / "deploy" / ".env").open("a") as f:
        f.write("ESTIMATOR_PREVIOUS_IMAGE=registry.example.com/estimator:before\n")
    assert server.ctl("upgrade").returncode == 0
    calls = server.calls()
    assert any(c.startswith("docker tag estimator:latest registry.example.com/estimator:before") for c in calls)
    prunes = [c for c in calls if "image prune" in c]
    assert prunes and all("label=org.opencontainers.image.title=Estimator" in c for c in prunes)
    run = server.ctl("rollback")
    assert run.returncode == 0, run.stdout + run.stderr
    assert any(c.startswith("docker tag registry.example.com/estimator:before estimator:latest")
               for c in server.calls())


def test_help_prints_the_whole_command_list(server):
    run = server.ctl("help")
    assert run.returncode == 0
    assert run.stdout.startswith("Day-to-day control") and "docs/OPERATIONS.md (runbook)" in run.stdout
    assert "set -euo" not in run.stdout


def _rev(server, ref: str = "HEAD") -> str:
    return _git(server.root, "rev-parse", ref, env=os.environ)


def test_up_starts_the_built_image_without_rebuilding(server):
    run = server.ctl("up")
    assert run.returncode == 0, run.stdout + run.stderr
    calls = server.calls()
    assert not any(c.startswith("built") for c in calls)
    assert any(" up -d --no-build --remove-orphans" in c for c in calls)


def test_up_builds_when_asked_or_when_there_is_no_image_yet(server):
    assert server.ctl("up", "--build").returncode == 0
    assert "built v1.0.0" in server.calls()
    server.set_state(images={}, container=None)  # a fresh server
    run = server.ctl("up")
    assert run.returncode == 0, run.stdout + run.stderr
    assert server.calls().count("built v1.0.0") == 2


def test_up_refuses_code_the_image_was_not_built_from(server):
    _git(server.root, "pull", "-q", "--ff-only", "origin", "main", env=os.environ)  # a manual pull
    for args in (["up"], ["up", "--build"]):
        run = server.ctl(*args)
        assert run.returncode != 0 and "upgrade --no-checkout" in run.stderr, run.stderr
    assert not any(c.startswith("built") or " up -d" in c for c in server.calls())
    run = server.ctl("up", "--force")
    assert run.returncode == 0 and "warning" in run.stderr


def test_up_upgrade_installs_pulled_code_the_way_upgrade_does(server):
    """bootstrap.sh runs 'up --upgrade': after a manual pull the checked-out code is installed
    with 'upgrade --no-checkout' (backup first, the old image kept), not refused."""
    assert server.ctl("up", "--upgrade").returncode == 0  # nothing new: a plain 'up'
    assert not any(c.startswith("built") or "backup-loop" in c for c in server.calls())
    _git(server.root, "pull", "-q", "--ff-only", "origin", "main", env=os.environ)  # a manual pull
    head = _rev(server)
    run = server.ctl("up", "--upgrade")
    assert run.returncode == 0, run.stdout + run.stderr
    assert "upgrade --no-checkout" in run.stdout
    calls = server.calls()
    assert _index(calls, "backup-loop") < _index(calls, "built ")
    state = server.state()
    assert head.startswith(state["images"]["estimator:latest"]["rev"])
    assert state["images"]["estimator:previous"]["rev"] == _rev(server, "v1.0.0")[:7]
    assert server.at() != "v1.0.0" and _rev(server) == head  # the pulled code stays checked out


def test_bootstrap_starts_with_up_upgrade():
    body = (REPO / "deploy" / "bootstrap.sh").read_text()
    assert '"$ROOT/deploy/ctl.sh" up --upgrade' in body


def test_up_asks_before_restarting_the_app_while_analyses_run(server):
    server.set_state(jobs=2)
    assert server.ctl("up").returncode == 0  # nothing changed: the app is not restarted
    server.set_state(config_hash="h2")  # deploy/.env edited
    run = server.ctl("up")
    assert run.returncode != 0 and "2 analyses are running" in run.stderr
    assert server.state()["container"]["hash"] == "h1"
    run = server.ctl("up", "backup")  # backup settings only: the app is left alone
    assert run.returncode == 0, run.stderr
    assert any(" up -d --no-build --no-deps backup" in c for c in server.calls())
    run = server.ctl("up", "--force")
    assert run.returncode == 0 and server.state()["container"]["hash"] == "h2"
    server.set_state(jobs=0, config_hash="h3")
    assert server.ctl("up").returncode == 0


def test_upgrade_waits_for_running_analyses_unless_forced(server):
    server.set_state(jobs=1)
    run = server.ctl("upgrade")
    assert run.returncode != 0 and "1 analysis is running" in run.stderr
    assert server.at() == "v1.0.0" and not any("backup-loop" in c for c in server.calls())
    assert server.ctl("upgrade", "--force").returncode == 0
    assert server.at() == "v1.1.0"


def test_after_a_rollback_up_keeps_it_and_upgrade_needs_force_to_reinstall(server):
    assert server.ctl("upgrade").returncode == 0  # v1.0.0 -> v1.1.0
    run = server.ctl("rollback")
    assert run.returncode == 0, run.stdout + run.stderr
    assert server.at() == "v1.0.0"
    assert server.state()["images"]["estimator:latest"]["rev"] == _rev(server, "v1.0.0")[:7]
    run = server.ctl("up")  # keeps the rolled-back version, no rebuild
    assert run.returncode == 0, run.stdout + run.stderr
    assert server.state()["images"]["estimator:latest"]["rev"] == _rev(server, "v1.0.0")[:7]
    run = server.ctl("upgrade")  # the latest release is the one rolled back from
    assert run.returncode != 0 and "rollback" in run.stderr
    assert server.at() == "v1.0.0"
    assert server.ctl("upgrade", "--force").returncode == 0
    assert server.at() == "v1.1.0"
    assert server.ctl("upgrade", "v1.2.0-rc1").returncode == 0  # the record is cleared


def test_after_a_rollback_without_code_up_refuses_the_newer_checkout(server):
    assert server.ctl("upgrade").returncode == 0  # v1.1.0 running
    assert server.ctl("upgrade", "--no-checkout").returncode == 0  # previous = v1.1.0 as well
    _git(server.root, "checkout", "-q", "v1.2.0-rc1", env=os.environ)
    assert server.ctl("upgrade", "--no-checkout").returncode == 0  # rc1 built in place
    assert server.ctl("rollback").returncode == 0  # image back to v1.1.0, code stays at rc1
    run = server.ctl("up")
    assert run.returncode != 0 and "built from" in run.stderr
    run = server.ctl("upgrade", "--no-checkout")  # rc1 is what was rolled back from
    assert run.returncode != 0 and "rollback" in run.stderr


def test_offsite_lists_through_the_backup_container_and_backups_are_labelled(server):
    run = server.ctl("offsite")
    assert run.returncode != 0 and "RCLONE_REMOTE is not set" in run.stderr
    with (server.root / "deploy" / ".env").open("a") as f:
        f.write("RCLONE_REMOTE=offsite:bucket/estimator\n")
    run = server.ctl("offsite")
    assert run.returncode == 0, run.stderr
    assert any("run --rm --no-deps -T backup estimator-backup-loop offsite" in c for c in server.calls())
    assert server.ctl("backup").returncode == 0
    assert any("-e BACKUP_COPY_EMPTY=true backup estimator-backup-loop once" in c for c in server.calls())
    assert server.ctl("restore", "x.tar.gz", input="RESTORE\n").returncode == 0
    assert any("BACKUP_LABEL=pre-restore" in c for c in server.calls())
    assert server.ctl("upgrade").returncode == 0
    assert any("BACKUP_LABEL=pre-upgrade" in c for c in server.calls())


def test_a_second_rollback_keeps_the_record_of_the_rolled_back_version(server):
    assert server.ctl("upgrade").returncode == 0  # v1.0.0 -> v1.1.0
    assert server.ctl("rollback").returncode == 0
    run = server.ctl("rollback")  # run again (e.g. the first one seemed to hang)
    assert run.returncode == 0, run.stdout + run.stderr
    assert "nothing to roll back" in run.stdout
    assert server.state()["images"]["estimator:latest"]["rev"] == _rev(server, "v1.0.0")[:7]
    run = server.ctl("upgrade")  # v1.1.0 is still the version rolled back from
    assert run.returncode != 0 and "rollback" in run.stderr
    assert server.at() == "v1.0.0"


def test_restore_stops_when_the_safety_backup_fails_unless_confirmed_again(server):
    server.fail_backup()
    name = "estimator-backup-20261021-023000.tar.gz"
    run = server.ctl("restore", name, input="RESTORE\n")
    assert run.returncode != 0 and "safety backup FAILED" in run.stderr and "cancelled" in run.stderr
    assert not any("scripts/backup.py restore" in c or " stop " in c for c in server.calls())
    run = server.ctl("restore", name, input="RESTORE\nRESTORE\n")
    assert run.returncode == 0, run.stdout + run.stderr
    assert any("scripts/backup.py restore" in c for c in server.calls())


def test_restore_warns_about_an_empty_install_backup(server):
    run = server.ctl("restore", "estimator-backup-20261026-132809-empty.tar.gz", input="")
    assert "EMPTY install" in run.stderr and "cancelled" in run.stderr


def test_rollback_after_an_upgrade_stopped_mid_build_puts_the_code_back(server):
    # The upgrade tagged the running image as previous and checked out the release, then
    # stopped (Ctrl-C, lost SSH session) before its build finished: same image, new code.
    assert server.ctl("upgrade").returncode == 0  # v1.0.0 -> v1.1.0, previous = v1.0.0
    images = server.state()["images"]
    server.set_state(images={**images, "estimator:previous": dict(images["estimator:latest"])})
    (server.root / ".git" / "estimator-previous-ref").write_text(_rev(server, "v1.1.0") + "\n")
    _git(server.root, "-c", "advice.detachedHead=false", "checkout", "-q", "v1.2.0-rc1", env=os.environ)
    run = server.ctl("rollback")
    assert run.returncode == 0, run.stdout + run.stderr
    assert "nothing to roll back" in run.stdout
    assert server.at() == "v1.1.0"  # the code the running image was built from


# ------------------------------------------------------------------------ database migrations

def _upgrade_to_a_release_with_a_migration(server) -> None:
    """v1.0.0 (database revision 0002) upgraded to v1.1.0, whose image adds migration 0003."""
    images = server.state()["images"]
    server.set_state(images={**images, "estimator:latest": {**images["estimator:latest"], "head": "0002"}},
                     db_rev="0002")
    run = server.ctl("upgrade")
    assert run.returncode == 0, run.stdout + run.stderr
    images = server.state()["images"]
    server.set_state(images={**images, "estimator:latest": {**images["estimator:latest"], "head": "0003"}},
                     db_rev="0003")  # the new version migrated the database on start


def test_rollback_across_a_migration_migrates_the_database_back_first(server):
    _upgrade_to_a_release_with_a_migration(server)
    run = server.ctl("rollback")
    assert run.returncode == 0, run.stdout + run.stderr
    assert "migrating it back" in run.stdout and "Rolled back." in run.stdout
    calls = server.calls()
    # with the newer image (still installed), before the older one is tagged and started
    assert _index(calls, "app.db downgrade --to 0002") < _index(calls, "docker tag estimator:previous")
    assert _index(calls, " stop app") < _index(calls, "app.db downgrade")
    assert server.state()["db_rev"] == "0002" and server.state()["container"]["healthy"]
    assert server.at() == "v1.0.0"


def test_a_failed_migration_back_prints_the_restore_command_after_the_logs(server):
    _upgrade_to_a_release_with_a_migration(server)
    server.fail_downgrade()
    run = server.ctl("rollback")
    assert run.returncode == 1
    assert "could not be migrated back to 0002" in run.stderr
    assert "recent logs" in run.stderr  # wait_healthy ran although 'compose up' failed
    assert "echo RESTORE | deploy/ctl.sh restore estimator-backup-20261027-120000-pre-upgrade.tar.gz" in run.stderr
    assert server.at() == "v1.0.0"  # code and image are back; the data is the operator's call


def test_an_unhealthy_new_version_still_prints_the_rollback_hint(server):
    server.fail_start()  # the new version never turns healthy
    run = server.ctl("upgrade")
    assert run.returncode != 0
    assert "recent logs" in run.stderr and "deploy/ctl.sh rollback" in run.stderr


# ------------------------------------------------------------------------ encrypted backups

ENCRYPTED = "estimator-backup-20261027-023000.tar.gz.age"
PUB = "age1" + "q" * 58


def test_restore_of_an_encrypted_backup_needs_the_key(server):
    run = server.ctl("restore", ENCRYPTED, input="RESTORE\n")
    assert run.returncode != 0 and "--identity <key file>" in run.stderr
    assert not any("backup-loop" in c or "backup.py" in c or " stop " in c for c in server.calls())
    run = server.ctl("restore", ENCRYPTED, "--identity", str(server.root / "nope.txt"), input="RESTORE\n")
    assert run.returncode != 0 and "key file" in run.stderr and "not found" in run.stderr
    assert not any("backup.py" in c for c in server.calls())


def test_restore_checks_the_key_first_then_mounts_it_read_only(server):
    key = server.key_file()
    run = server.ctl("restore", ENCRYPTED, "--identity", str(key), input="RESTORE\n")
    assert run.returncode == 0, run.stdout + run.stderr
    calls = server.calls()
    mount = f"-v {key}:/run/estimator-backup-key:ro"
    check = _index(calls, "scripts/backup.py verify")
    assert mount in calls[check] and "--user root" in calls[check]
    assert "--identity /run/estimator-backup-key" in calls[check]
    assert check < _index(calls, "estimator-backup-loop once") < _index(calls, "scripts/backup.py restore")
    restore = calls[_index(calls, "scripts/backup.py restore")]
    assert mount in restore and "--identity /run/estimator-backup-key" in restore
    assert f"Restored {ENCRYPTED}" in run.stdout


def test_a_key_that_does_not_open_the_backup_changes_nothing(server):
    server.fail_verify()
    run = server.ctl("restore", ENCRYPTED, "--identity", str(server.key_file()), input="RESTORE\n")
    assert run.returncode != 0 and "nothing was changed" in run.stderr
    calls = server.calls()
    assert not any("backup-loop once" in c or "backup.py restore" in c or " stop " in c for c in calls)


def test_verify_checks_a_backup_without_restoring(server):
    run = server.ctl("verify", "estimator-backup-20261021-023000.tar.gz")
    assert run.returncode == 0, run.stdout + run.stderr
    (call,) = [c for c in server.calls() if "backup.py verify" in c]
    assert "--identity" not in call and "--user root" not in call
    assert server.ctl("verify", ENCRYPTED).returncode != 0
    run = server.ctl("verify", ENCRYPTED, f"--identity={server.key_file()}")
    assert run.returncode == 0, run.stdout + run.stderr
    assert "--identity /run/estimator-backup-key" in [c for c in server.calls() if "backup.py verify" in c][-1]
    assert not any("backup.py restore" in c or " stop " in c for c in server.calls())


def test_backup_key_new_writes_a_private_file_and_prints_the_public_key(server, tmp_path):
    out = tmp_path / "client-key.txt"
    run = server.ctl("backup-key", "new", str(out))
    assert run.returncode == 0, run.stdout + run.stderr
    assert out.read_text().splitlines()[-1].startswith("AGE-SECRET-KEY-1")
    assert (out.stat().st_mode & 0o777) == 0o600
    assert f"Public key: {PUB}" in run.stdout and "BACKUP_AGE_RECIPIENTS" in run.stdout
    assert PUB not in run.stderr and "AGE-SECRET-KEY" not in run.stdout  # the secret stays in the file
    again = server.ctl("backup-key", "new", str(out))
    assert again.returncode != 0 and "exists" in again.stderr


def test_backup_key_check_compares_with_deploy_env(server):
    key = server.key_file()
    run = server.ctl("backup-key", "check", str(key))
    assert run.returncode != 0 and "NOT in BACKUP_AGE_RECIPIENTS" in run.stderr
    with (server.root / "deploy" / ".env").open("a") as f:
        f.write(f"BACKUP_AGE_RECIPIENTS=age1{'p' * 58},{PUB}\n")
    run = server.ctl("backup-key", "check", str(key))
    assert run.returncode == 0, run.stdout + run.stderr
    assert f"OK: {PUB}" in run.stdout
    assert any("-v " + str(key) + ":/run/estimator-backup-key:ro" in c and "age-keygen" in c for c in server.calls())
