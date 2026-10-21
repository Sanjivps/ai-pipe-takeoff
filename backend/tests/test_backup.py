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
