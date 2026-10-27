"""scripts/backup.py: consistent SQLite snapshot + DATA_DIR files, verify, restore."""
from __future__ import annotations

import importlib.util
import io
import json
import sqlite3
import tarfile
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db, jobs
from app.auth import service
from app.config import reset_settings
from app.main import create_app

BACKEND = Path(__file__).resolve().parents[1]


def _load_script():
    spec = importlib.util.spec_from_file_location("backup_script", BACKEND / "scripts" / "backup.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


backup = _load_script()


@pytest.fixture(autouse=True)
def _env(data_dir, monkeypatch, tmp_path):
    monkeypatch.setenv("FRONTEND_DIST", str(tmp_path / "no-dist"))
    for name in ("AUTH_REQUIRED", "ADMIN_EMAIL", "ADMIN_PASSWORD"):
        monkeypatch.setenv(name, "")
    for name in ("BACKUP_AGE_RECIPIENTS", "BACKUP_AGE_IDENTITY_FILE", "AGE_BIN"):
        monkeypatch.delenv(name, raising=False)
    reset_settings()
    db.reset_engine()
    service.reset_cache()
    yield
    jobs.shutdown(wait=True)
    db.reset_engine()


def _populate(data_dir: Path) -> None:
    with TestClient(create_app()) as c:
        assert c.post("/api/auth/setup", json={"email": "a@example.com", "name": "A", "password": "admin password"}).status_code == 201
        for name in ("Clinic", "School"):
            assert c.post("/api/projects", json={"name": name}).status_code == 201
    (data_dir / "projects" / "p1" / "documents").mkdir(parents=True)
    (data_dir / "projects" / "p1" / "documents" / "set.pdf").write_bytes(b"%PDF-1.7 fake" * 100)
    (data_dir / "llm_cache").mkdir()
    (data_dir / "llm_cache" / "answer.json").write_text('{"ok": true}')
    db.reset_engine()


def _project_names(db_file: Path) -> list[str]:
    con = sqlite3.connect(db_file)
    try:
        return sorted(r[0] for r in con.execute("SELECT name FROM projects"))
    finally:
        con.close()


def test_backup_verify_restore_round_trip(data_dir, tmp_path):
    _populate(data_dir)
    out = tmp_path / "backups"
    archive = backup.backup(out, quiet=True)
    assert archive.name.startswith("estimator-backup-") and archive.suffixes[-2:] == [".tar", ".gz"]

    with tarfile.open(archive) as tar:
        names = set(tar.getnames())
        manifest = json.loads(tar.extractfile("manifest.json").read())
    assert {"manifest.json", "database/app.db", "data/projects/p1/documents/set.pdf", "data/llm_cache/answer.json"} <= names
    assert not any(n.startswith("data/app.db") for n in names)  # the live DB files aren't copied raw
    assert manifest["database"] == "sqlite" and manifest["files"] == 2

    summary = backup.verify(archive, quiet=True)
    assert summary["projects"] == 2 and summary["users"] == 1 and summary["files"] == 2

    # Disaster: everything is gone.
    for child in data_dir.iterdir():
        if child.is_dir():
            import shutil

            shutil.rmtree(child)
        else:
            child.unlink()
    backup.restore(archive, quiet=True)
    assert _project_names(data_dir / "app.db") == ["Clinic", "School"]
    assert (data_dir / "projects" / "p1" / "documents" / "set.pdf").read_bytes() == b"%PDF-1.7 fake" * 100

    # The restored install works, including sign-in.
    with TestClient(create_app()) as c:
        assert c.get("/api/projects").status_code == 401
        assert c.post("/api/auth/login", json={"email": "a@example.com", "password": "admin password"}).status_code == 200
        assert len(c.get("/api/projects").json()) == 2


def test_restore_refuses_to_overwrite_without_force(data_dir, tmp_path):
    _populate(data_dir)
    archive = backup.backup(tmp_path / "b", quiet=True)
    with pytest.raises(backup.BackupError, match="not empty"):
        backup.restore(archive, quiet=True)

    # Changes made after the backup are discarded by a forced restore.
    con = sqlite3.connect(data_dir / "app.db")
    con.execute("UPDATE projects SET name = 'Changed'")
    con.commit()
    con.close()
    (data_dir / "stray.txt").write_text("new since backup")
    backup.restore(archive, force=True, quiet=True)
    assert _project_names(data_dir / "app.db") == ["Clinic", "School"]
    assert not (data_dir / "stray.txt").exists()
    assert not (data_dir / "app.db-wal").exists() or (data_dir / "app.db-wal").stat().st_size == 0


def test_backup_is_consistent_while_the_database_is_written(data_dir, tmp_path):
    _populate(data_dir)
    stop = threading.Event()

    def writer() -> None:
        con = sqlite3.connect(data_dir / "app.db", timeout=30)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("CREATE TABLE IF NOT EXISTS probe (i INTEGER, payload TEXT)")
        i = 0
        while not stop.is_set():
            con.execute("INSERT INTO probe VALUES (?, ?)", (i, "x" * 2000))
            con.commit()
            i += 1
        con.close()

    t = threading.Thread(target=writer)
    t.start()
    try:
        archive = backup.backup(tmp_path / "b", quiet=True)
    finally:
        stop.set()
        t.join()
    assert backup.verify(archive, quiet=True)["projects"] == 2  # integrity_check passed too


def test_keep_prunes_old_archives(data_dir, tmp_path):
    _populate(data_dir)
    out = tmp_path / "b"
    made = [backup.backup(out, keep=2, quiet=True) for _ in range(3)]
    left = sorted(out.glob("estimator-backup-*.tar.gz"))
    assert len(left) == 2 and made[-1] in left


def test_backups_inside_data_dir_are_not_backed_up_again(data_dir):
    _populate(data_dir)
    out = data_dir / "backups"
    first = backup.backup(out, quiet=True)
    second = backup.backup(out, quiet=True)
    with tarfile.open(second) as tar:
        assert not any("backups" in n for n in tar.getnames())
    assert first != second


def test_verify_rejects_bad_archives(tmp_path):
    bogus = tmp_path / "bogus.tar.gz"
    with tarfile.open(bogus, "w:gz") as tar:
        info = tarfile.TarInfo("../../etc/evil")
        info.size = 4
        tar.addfile(info, io.BytesIO(b"evil"))
    with pytest.raises(backup.BackupError, match="unsafe"):
        backup.verify(bogus, quiet=True)

    empty = tmp_path / "empty.tar.gz"
    with tarfile.open(empty, "w:gz"):
        pass
    with pytest.raises(backup.BackupError, match="no manifest"):
        backup.verify(empty, quiet=True)


def test_cli(data_dir, tmp_path, capsys):
    _populate(data_dir)
    out = tmp_path / "b"
    assert backup.main(["backup", "--out", str(out)]) == 0
    archive = next(out.glob("*.tar.gz"))
    assert "Backup written" in capsys.readouterr().out
    assert backup.main(["verify", str(archive)]) == 0
    assert "Backup OK" in capsys.readouterr().out
    assert backup.main(["restore", str(archive)]) == 1
    assert "not empty" in capsys.readouterr().err


def test_restore_stages_inside_data_dir_and_cleans_up(data_dir, tmp_path, monkeypatch):
    """Unpacking next to the data (in the same volume) makes the final moves renames; the
    staging folder is never backed up and is gone afterwards."""
    _populate(data_dir)
    archive = backup.backup(tmp_path / "b", quiet=True)
    (data_dir / (backup.STAGING_PREFIX + "stale")).mkdir()  # an interrupted restore's leftovers
    (data_dir / (backup.STAGING_PREFIX + "stale") / "junk.bin").write_bytes(b"x")
    used: list[str] = []
    real = backup.tempfile.TemporaryDirectory

    def spy(*args, **kwargs):
        used.append(str(kwargs.get("dir")))
        return real(*args, **kwargs)

    monkeypatch.setattr(backup.tempfile, "TemporaryDirectory", spy)
    backup.restore(archive, force=True, quiet=True)
    assert str(data_dir) in used
    assert not list(data_dir.glob(backup.STAGING_PREFIX + "*"))
    assert _project_names(data_dir / "app.db") == ["Clinic", "School"]

    (data_dir / (backup.STAGING_PREFIX + "x")).mkdir()
    (data_dir / (backup.STAGING_PREFIX + "x") / "half.pdf").write_bytes(b"y")
    monkeypatch.setattr(backup.tempfile, "TemporaryDirectory", real)
    with tarfile.open(backup.backup(tmp_path / "c", quiet=True)) as tar:
        assert not any(backup.STAGING_PREFIX in n for n in tar.getnames())


def test_restore_checks_free_space_before_deleting_anything(data_dir, tmp_path, monkeypatch):
    _populate(data_dir)
    archive = backup.backup(tmp_path / "b", quiet=True)
    (data_dir / "stray.txt").write_text("current data")
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda _p: type("U", (), {"free": 1024, "total": 10**9})())
    with pytest.raises(backup.BackupError, match="Not enough free disk space"):
        backup.restore(archive, force=True, quiet=True)
    assert (data_dir / "stray.txt").read_text() == "current data"
    assert (data_dir / "projects" / "p1" / "documents" / "set.pdf").exists()


@pytest.mark.skipif(not Path("/bin/sh").exists(), reason="needs a POSIX shell")
def test_backup_loop_keep_zero_prunes_nothing(data_dir, tmp_path):
    """ctl.sh restore's safety backup runs with BACKUP_KEEP=0: the archive being restored
    (often the oldest) must survive it."""
    import os
    import subprocess
    import sys

    _populate(data_dir)
    out = tmp_path / "backups"
    old = [backup.backup(out, quiet=True) for _ in range(2)]
    for i, a in enumerate(old):
        os.utime(a, (1_600_000_000 + i, 1_600_000_000 + i))
    script = BACKEND.parent / "deploy" / "backup" / "backup-loop.sh"
    env = {**os.environ, "BACKUP_DIR": str(out), "BACKEND_DIR": str(BACKEND), "BACKUP_KEEP": "0",
           "BACKUP_VERIFY": "false", "RCLONE_REMOTE": "", "BACKUP_HEARTBEAT_URL": "",
           "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}"}
    run = subprocess.run(["/bin/sh", str(script), "once"], env=env, capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stdout + run.stderr
    assert all(a.exists() for a in old)
    assert len(list(out.glob("estimator-backup-*.tar.gz"))) == 3
    env["BACKUP_KEEP"] = "2"  # the next normal run prunes back
    run = subprocess.run(["/bin/sh", str(script), "once"], env=env, capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stdout + run.stderr
    assert len(list(out.glob("estimator-backup-*.tar.gz"))) == 2 and not old[0].exists()


def test_labels_and_empty_installs_are_named(data_dir, tmp_path):
    with TestClient(create_app()) as c:  # a fresh install: its first admin, no projects
        assert c.post("/api/auth/setup", json={"email": "a@example.com", "name": "A",
                                                "password": "admin password"}).status_code == 201
    db.reset_engine()
    out = tmp_path / "b"
    empty = backup.backup(out, quiet=True)
    assert empty.name.endswith("-empty.tar.gz")
    safety = backup.backup(out, quiet=True, label="pre-restore")
    assert safety.name.endswith("-pre-restore-empty.tar.gz") and safety != empty
    assert backup.read_manifest(safety)["projects"] == 0
    with pytest.raises(backup.BackupError, match="Bad label"):
        backup.backup(out, quiet=True, label="../x")

    _populate_more(data_dir)
    real = backup.backup(out, quiet=True, label="pre-upgrade")
    assert real.name.endswith("-pre-upgrade.tar.gz") and "-empty" not in real.name
    assert backup.read_manifest(real)["projects"] == 1


def _populate_more(data_dir: Path) -> None:
    with TestClient(create_app()) as c:
        assert c.post("/api/auth/login", json={"email": "a@example.com", "password": "admin password"}).status_code == 200
        assert c.post("/api/projects", json={"name": "Clinic"}).status_code == 201
    db.reset_engine()


def _run_loop(out: Path, rclone_log: Path, tmp_path: Path, *args: str, **extra: str):
    import os
    import subprocess
    import sys

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    rclone = bin_dir / "rclone"  # records copies; lists two archives
    rclone.write_text(
        "#!/bin/sh\n"
        "echo \"rclone $*\" >> \"$RCLONE_LOG\"\n"
        "[ -z \"$RCLONE_FAIL\" ] || exit 3\n"
        "case \"$*\" in *lsjson*) cat <<'J'\n"
        '[{"Name":"estimator-backup-20261020-023000.tar.gz","Size":73400320,"ModTime":"2026-10-20T02:30:05Z"},'
        '{"Name":"estimator-backup-20261027-023000.tar.gz.age","Size":73400999,"ModTime":"2026-10-27T02:30:05Z"},'
        '{"Name":"estimator-backup-20261026-101500-pre-restore.tar.gz","Size":5120,"ModTime":"2026-10-26T10:15:01Z"}]\n'
        "J\n;; esac\n")
    rclone.chmod(0o755)
    script = BACKEND.parent / "deploy" / "backup" / "backup-loop.sh"
    env = {**os.environ, "BACKUP_DIR": str(out), "BACKEND_DIR": str(BACKEND), "BACKUP_KEEP": "0",
           "RCLONE_REMOTE": "offsite:bucket/estimator", "BACKUP_HEARTBEAT_URL": "",
           "RCLONE_LOG": str(rclone_log),
           "PATH": f"{bin_dir}{os.pathsep}{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}",
           **extra}
    return subprocess.run(["/bin/sh", str(script), *args], env=env, capture_output=True, text=True, timeout=120)


@pytest.mark.skipif(not Path("/bin/sh").exists(), reason="needs a POSIX shell")
def test_backup_loop_keeps_empty_installs_off_site_and_labels_safety_backups(data_dir, tmp_path):
    with TestClient(create_app()) as c:
        assert c.post("/api/auth/setup", json={"email": "a@example.com", "name": "A",
                                                "password": "admin password"}).status_code == 201
    db.reset_engine()
    out, log = tmp_path / "backups", tmp_path / "rclone.log"
    run = _run_loop(out, log, tmp_path, "once", BACKUP_LABEL="pre-restore")
    assert run.returncode == 0, run.stdout + run.stderr
    assert "not copied off-site" in run.stdout and not log.exists()
    status = json.loads((out / "last-run.json").read_text())
    assert status["ok"] and status["offsite"] == "empty" and status["archive"].endswith("-pre-restore-empty.tar.gz")

    run = _run_loop(out, log, tmp_path, "once", BACKUP_COPY_EMPTY="true")  # ctl.sh backup
    assert run.returncode == 0, run.stdout + run.stderr
    assert "-empty.tar.gz offsite:bucket/estimator" in log.read_text()

    _populate_more(data_dir)
    log.unlink()
    run = _run_loop(out, log, tmp_path, "once")
    assert run.returncode == 0, run.stdout + run.stderr
    copied = [line for line in log.read_text().splitlines() if line.startswith("rclone -q copy")]
    assert len(copied) == 1 and "-empty" not in copied[0]
    assert json.loads((out / "last-run.json").read_text())["offsite"] == "ok"


@pytest.mark.skipif(not Path("/bin/sh").exists(), reason="needs a POSIX shell")
def test_backup_loop_lists_off_site_archives_newest_first(tmp_path):
    run = _run_loop(tmp_path / "backups", tmp_path / "rclone.log", tmp_path, "offsite")
    assert run.returncode == 0, run.stdout + run.stderr
    lines = run.stdout.splitlines()
    assert lines[0] == "Off-site archives in offsite:bucket/estimator, newest first:"
    assert "20261027-023000.tar.gz.age" in lines[1] and "encrypted" not in lines[1].split("UTC")[1]
    assert "-pre-restore.tar.gz" in lines[2] and "safety backup taken by a restore (the data it replaced); NOT encrypted" in lines[2]
    assert "estimator-backup-20261020-023000.tar.gz" in lines[3] and "70.0 MB" in lines[3]
    assert "2026-10-20 02:30 UTC" in lines[3] and "NOT encrypted" in lines[3]


@pytest.mark.skipif(not Path("/bin/sh").exists(), reason="needs a POSIX shell")
def test_backup_loop_says_why_the_off_site_listing_failed(tmp_path):
    run = _run_loop(tmp_path / "backups", tmp_path / "rclone.log", tmp_path, "offsite", RCLONE_FAIL="1")
    assert run.returncode != 0
    assert "could not list offsite:bucket/estimator" in run.stderr and "nothing has been copied there yet" in run.stderr


# ------------------------------------------------------------------------ encryption (age)

PUB_A = "age1" + "q" * 58
PUB_B = "age1" + "p" * 58

#: Stands in for ``age`` (not installed everywhere tests run): the same command line and header
#: format, a reversible scramble instead of real encryption. A key file "AGE-SECRET-KEY-FAKE <pub>"
#: opens files made for <pub>. The real program is exercised by test_real_age_round_trip (when
#: installed) and by the Docker image smoke test in CI.
FAKE_AGE = r"""#!PYTHON
import sys
args = sys.argv[1:]
out = args[args.index("-o") + 1]
src = args[-1]
data = open(src, "rb").read()
if "-d" in args:
    key = open(args[args.index("-i") + 1]).read().split()[-1].encode()
    end = data.index(b"\n---")
    stop = data.index(b"\n", end + 1)
    recipients = [line.split()[2] for line in data[:end].split(b"\n") if line.startswith(b"-> X25519 ")]
    if key not in recipients:
        sys.stderr.write("age: error: no identity matched any of the recipients\n")
        sys.exit(1)
    open(out, "wb").write(bytes(b ^ 0x5A for b in data[stop + 1:]))
else:
    recipients = [args[i + 1] for i, a in enumerate(args) if a == "-r"]
    head = b"age-encryption.org/v1\n" + b"".join(b"-> X25519 " + r.encode() + b"\nstanza-body\n" for r in recipients)
    open(out, "wb").write(head + b"--- fakemac\n" + bytes(b ^ 0x5A for b in data))
"""


@pytest.fixture()
def fake_age(tmp_path, monkeypatch):
    import sys

    tool = tmp_path / "fake-age"
    tool.write_text(FAKE_AGE.replace("#!PYTHON", "#!" + sys.executable, 1))
    tool.chmod(0o755)
    monkeypatch.setenv("AGE_BIN", str(tool))
    return tool


def _key(tmp_path: Path, pub: str, name: str = "key.txt") -> Path:
    key = tmp_path / name
    key.write_text(f"# public key: {pub}\nAGE-SECRET-KEY-FAKE {pub}\n")
    return key


def _wipe(data_dir: Path) -> None:
    import shutil

    for child in data_dir.iterdir():
        shutil.rmtree(child) if child.is_dir() else child.unlink()


def test_encrypted_backup_round_trip(data_dir, tmp_path, fake_age):
    _populate(data_dir)
    out = tmp_path / "backups"
    archive = backup.backup(out, quiet=True, recipients=[PUB_A, PUB_B], verify_first=True)
    assert archive.name.endswith(".tar.gz.age") and backup.is_encrypted(archive)
    assert sorted(p.name for p in out.iterdir()) == [archive.name]  # no plain copy left behind
    assert backup.header_recipients(archive) == 2
    assert not archive.read_bytes()[100:].startswith(b"\x1f\x8b")

    with pytest.raises(backup.BackupError, match="--identity"):
        backup.verify(archive, quiet=True)
    summary = backup.verify(archive, quiet=True, identity=_key(tmp_path, PUB_A))
    assert summary["encrypted"] is True and summary["projects"] == 2 and summary["files"] == 2
    assert sorted(p.name for p in out.iterdir()) == [archive.name]  # the decrypted copy is gone

    _wipe(data_dir)
    backup.restore(archive, quiet=True, identity=_key(tmp_path, PUB_B, "second.txt"))  # either key opens it
    assert _project_names(data_dir / "app.db") == ["Clinic", "School"]
    assert (data_dir / "projects" / "p1" / "documents" / "set.pdf").read_bytes() == b"%PDF-1.7 fake" * 100
    assert not list(data_dir.glob(backup.STAGING_PREFIX + "*"))


def test_a_wrong_key_changes_nothing(data_dir, tmp_path, fake_age):
    _populate(data_dir)
    archive = backup.backup(tmp_path / "b", quiet=True, recipients=[PUB_A])
    (data_dir / "stray.txt").write_text("current data")
    other = _key(tmp_path, "age1" + "z" * 58)
    with pytest.raises(backup.BackupError, match="cannot open"):
        backup.restore(archive, force=True, quiet=True, identity=other)
    with pytest.raises(backup.BackupError, match="not found"):
        backup.restore(archive, force=True, quiet=True, identity=tmp_path / "missing.txt")
    with pytest.raises(backup.BackupError, match="--identity"):
        backup.restore(archive, force=True, quiet=True)
    assert (data_dir / "stray.txt").read_text() == "current data"
    assert _project_names(data_dir / "app.db") == ["Clinic", "School"]
    assert not list(data_dir.glob(backup.STAGING_PREFIX + "*"))


def test_recipients_come_from_the_environment_and_are_checked(data_dir, tmp_path, fake_age, monkeypatch):
    _populate(data_dir)
    monkeypatch.setenv("BACKUP_AGE_RECIPIENTS", f" {PUB_A},\n{PUB_B} ")
    archive = backup.backup(tmp_path / "b", quiet=True)
    assert backup.is_encrypted(archive) and backup.header_recipients(archive) == 2
    monkeypatch.setenv("BACKUP_AGE_RECIPIENTS", "AGE-SECRET-KEY-1ABC")  # a private key pasted by mistake
    with pytest.raises(backup.BackupError, match="not an age public key"):
        backup.backup(tmp_path / "c", quiet=True)
    monkeypatch.setenv("BACKUP_AGE_RECIPIENTS", f"{PUB_A} {PUB_A}")
    with pytest.raises(backup.BackupError, match="twice"):
        backup.backup(tmp_path / "c", quiet=True)
    assert not (tmp_path / "c").exists() or not list((tmp_path / "c").iterdir())


def test_missing_age_fails_without_leaving_a_plain_archive(data_dir, tmp_path, monkeypatch):
    _populate(data_dir)
    monkeypatch.setenv("AGE_BIN", "")
    monkeypatch.setattr(backup.shutil, "which", lambda name: None)
    with pytest.raises(backup.BackupError, match="age not found"):
        backup.backup(tmp_path / "b", quiet=True, recipients=[PUB_A])
    assert list((tmp_path / "b").iterdir()) == []


def test_verification_failure_leaves_nothing(data_dir, tmp_path, fake_age, monkeypatch):
    _populate(data_dir)

    def broken(*_a, **_k):
        raise backup.BackupError("checksum mismatch")

    monkeypatch.setattr(backup, "verify", broken)
    with pytest.raises(backup.BackupError, match="verification failed: checksum mismatch"):
        backup.backup(tmp_path / "b", quiet=True, recipients=[PUB_A], verify_first=True)
    assert list((tmp_path / "b").iterdir()) == []


def test_keep_counts_plain_and_encrypted_archives(data_dir, tmp_path, fake_age):
    import os

    _populate(data_dir)
    out = tmp_path / "b"
    plain = [backup.backup(out, quiet=True) for _ in range(2)]
    for i, a in enumerate(plain):
        os.utime(a, (1_600_000_000 + i, 1_600_000_000 + i))
    sealed = backup.backup(out, keep=2, quiet=True, recipients=[PUB_A])
    assert sorted(out.iterdir()) == sorted([plain[1], sealed])
    assert backup.archives_in(out)[0] == sealed


def test_cli_with_a_key(data_dir, tmp_path, fake_age, monkeypatch, capsys):
    _populate(data_dir)
    monkeypatch.setenv("BACKUP_AGE_RECIPIENTS", PUB_A)
    out = tmp_path / "b"
    assert backup.main(["backup", "--out", str(out), "--verify"]) == 0
    assert "encrypted for 1 key" in capsys.readouterr().out
    archive = next(out.glob("*.tar.gz.age"))
    assert backup.main(["verify", str(archive)]) == 1
    assert "--identity" in capsys.readouterr().err
    assert backup.main(["verify", str(archive), "--identity", str(_key(tmp_path, PUB_A))]) == 0
    assert "encrypted=True" in capsys.readouterr().out
    monkeypatch.setenv("BACKUP_AGE_IDENTITY_FILE", str(_key(tmp_path, PUB_A)))
    _wipe(data_dir)
    assert backup.main(["restore", str(archive)]) == 0
    assert f"Restored {archive.name}" in capsys.readouterr().out


@pytest.mark.skipif(not __import__("shutil").which("age") or not __import__("shutil").which("age-keygen"),
                    reason="needs age and age-keygen (the Docker image has them; CI's image smoke test runs this path)")
def test_real_age_round_trip(data_dir, tmp_path, monkeypatch):
    import subprocess

    monkeypatch.delenv("AGE_BIN", raising=False)
    _populate(data_dir)
    key = tmp_path / "key.txt"
    subprocess.run(["age-keygen", "-o", str(key)], check=True, capture_output=True)
    pub = subprocess.run(["age-keygen", "-y", str(key)], check=True, capture_output=True, text=True).stdout.strip()
    archive = backup.backup(tmp_path / "b", quiet=True, recipients=[pub], verify_first=True)
    assert backup.header_recipients(archive) == 1
    assert backup.verify(archive, quiet=True, identity=key)["projects"] == 2
    _wipe(data_dir)
    backup.restore(archive, quiet=True, identity=key)
    assert _project_names(data_dir / "app.db") == ["Clinic", "School"]


@pytest.mark.skipif(not Path("/bin/sh").exists(), reason="needs a POSIX shell")
def test_backup_loop_encrypts_before_copying_off_site(data_dir, tmp_path, fake_age):
    _populate(data_dir)
    out, log = tmp_path / "backups", tmp_path / "rclone.log"
    run = _run_loop(out, log, tmp_path, "once", BACKUP_AGE_RECIPIENTS=PUB_A, AGE_BIN=str(fake_age))
    assert run.returncode == 0, run.stdout + run.stderr
    assert "encrypted)" in run.stdout and "NOT encrypted" not in run.stdout
    (archive,) = list(out.glob("estimator-backup-*"))
    assert archive.name.endswith(".tar.gz.age")
    status = json.loads((out / "last-run.json").read_text())
    assert status["ok"] and status["encrypted"] is True and status["offsite"] == "ok"
    copied = [line for line in log.read_text().splitlines() if line.startswith("rclone -q copy")]
    assert len(copied) == 1 and copied[0].split()[-2].endswith(".tar.gz.age")
    pruned = [line for line in log.read_text().splitlines() if " delete " in line]
    assert pruned and "estimator-backup-*.tar.gz.age" in pruned[0]

    run = _run_loop(out, log, tmp_path, "once")  # no key configured: says so
    assert run.returncode == 0 and "NOT encrypted: BACKUP_AGE_RECIPIENTS is empty" in run.stdout
    assert json.loads((out / "last-run.json").read_text())["encrypted"] is False


@pytest.mark.skipif(not Path("/bin/sh").exists(), reason="needs a POSIX shell")
@pytest.mark.parametrize("now, every, at, expected", [
    ("2026-10-27 01:00", "24", "02:30", (5400 + 1, "02:30")),        # nightly, later today
    ("2026-10-27 03:00", "24", "02:30", (84600 + 1, "02:30")),       # nightly, tomorrow
    ("2026-10-27 03:00", "1", "02:30", (1800 + 1, "03:30")),         # hourly at half past
    ("2026-10-27 23:45", "4", "02:30", (9900 + 1, "02:30")),         # every 4 h: 02:30, 06:30 ... 22:30
    ("2026-10-27 20:00", "4", "02:30", (9000 + 1, "22:30")),
    ("2026-10-27 10:00", "6", "00:00", (7200 + 1, "12:00")),
    ("2026-10-27 10:00", "5", "02:30", (59400 + 1, "02:30")),        # not a divisor of 24: nightly
])
def test_backup_loop_schedule(tmp_path, now, every, at, expected):
    import os
    import subprocess
    import sys
    from datetime import datetime, timezone

    stamp = datetime.strptime(now, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp()
    script = BACKEND.parent / "deploy" / "backup" / "backup-loop.sh"
    env = {**os.environ, "TZ": "UTC", "BACKUP_DIR": str(tmp_path / "b"), "BACKUP_NOW": str(stamp),
           "BACKUP_TIME": at, "BACKUP_INTERVAL_HOURS": every,
           "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}"}
    run = subprocess.run(["/bin/sh", str(script), "next"], env=env, capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    seconds, when = run.stdout.split()
    assert (int(seconds), when) == expected
    if every == "5":
        assert "bad BACKUP_INTERVAL_HOURS" in run.stderr


def test_leftovers_of_a_killed_run_are_removed(data_dir, tmp_path):
    import os

    _populate(data_dir)
    out = tmp_path / "b"
    out.mkdir()
    old_partial = out / "estimator-backup-20261020-023000.partial"  # a plain archive, killed mid-write
    old_partial.write_bytes(b"plain")
    old_check = out / (backup.DECRYPT_PREFIX + "abc")
    old_check.mkdir()
    (old_check / "x.tar.gz").write_bytes(b"plain")
    fresh = out / "estimator-backup-20261027-023000.partial"  # another run, still going
    fresh.write_bytes(b"busy")
    for path in (old_partial, old_check):
        os.utime(path, (1_600_000_000, 1_600_000_000))
    archive = backup.backup(out, quiet=True)
    assert not old_partial.exists() and not old_check.exists()
    assert fresh.exists() and archive.exists()
