#!/usr/bin/env python
"""Back up and restore an Estimator install: the database plus every file in DATA_DIR
(uploaded PDFs, sheet renders, analysis caches).

    cd backend
    .venv/bin/python scripts/backup.py backup                    # -> ./backups/estimator-backup-<UTC time>.tar.gz
    .venv/bin/python scripts/backup.py backup --out /mnt/backups --keep 14
    .venv/bin/python scripts/backup.py backup --label pre-restore  # -> ...-<UTC time>-pre-restore.tar.gz
    .venv/bin/python scripts/backup.py verify backups/estimator-backup-20261021-120000.tar.gz
    .venv/bin/python scripts/backup.py restore backups/estimator-backup-20261021-120000.tar.gz

Backups are safe to take while the server runs: SQLite is copied with its online backup API
(a consistent snapshot even mid-write), and PostgreSQL with ``pg_dump`` (must be on PATH).
Uploaded files are only ever added or deleted whole, so a file copied mid-backup is complete.

A SQLite install with no projects and at most one account (a fresh install's first admin)
is backed up as ``...-empty.tar.gz``, so it is never mistaken for the latest real backup (the
nightly loop does not copy those off-site).

Restore: stop the server first. ``restore`` refuses to overwrite a non-empty DATA_DIR or an
existing database unless ``--force`` is given (the current data is then replaced). A
PostgreSQL dump is restored with ``psql`` into the (empty) database named by DATABASE_URL.
The archive is verified and unpacked inside DATA_DIR (``.restore-staging-*``, after a free
space check) before anything is deleted, so a bad archive or a full disk leaves the current
data as it was.
Settings (DATA_DIR, DATABASE_URL) come from the environment / backend/.env as for the server.
See docs/DEPLOYMENT.md > Backups.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from sqlalchemy.engine import make_url  # noqa: E402

from app.config import APP_VERSION, get_settings  # noqa: E402

FORMAT = 1
PREFIX = "estimator-backup-"
SQLITE_MEMBER = "database/app.db"
POSTGRES_MEMBER = "database/postgres.sql"
#: SQLite's own side files: the backup API copy replaces them.
_SQLITE_SIDE = ("", "-wal", "-shm", "-journal")
#: ``restore`` unpacks into a folder of this name prefix inside DATA_DIR (same file system as
#: the data, so moving the files in place is a rename); never backed up or deleted as data.
STAGING_PREFIX = ".restore-staging-"
#: Free space kept on top of the archive's unpacked size when restoring.
_RESTORE_MARGIN_BYTES = 64 * 1024 * 1024


class BackupError(Exception):
    pass


LABEL_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
EMPTY_LABEL = "empty"


def _sqlite_counts(db_file: Path) -> dict[str, int]:
    """Projects and users in a SQLite database (only the tables that exist)."""
    con = sqlite3.connect(db_file)
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        return {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("projects", "users") if t in tables}
    finally:
        con.close()


def _is_empty_install(counts: dict[str, int] | None) -> bool:
    """No projects and no account beyond the first admin. Unknown counts (PostgreSQL) are
    never called empty."""
    if counts is None:
        return False
    return counts.get("projects", 0) == 0 and counts.get("users", 0) <= 1


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _database() -> tuple[str, str]:
    """(kind, location): ("sqlite", file path) or ("postgresql", SQLAlchemy URL)."""
    url = make_url(get_settings().database_url)
    backend = url.get_backend_name()
    if backend == "sqlite":
        if not url.database or url.database == ":memory:":
            raise BackupError("An in-memory SQLite database can't be backed up.")
        return "sqlite", str(Path(url.database).expanduser().resolve())
    if backend == "postgresql":
        return "postgresql", url.render_as_string(hide_password=False)
    raise BackupError(f"Unsupported database: {backend}")


def _pg_env_and_args(url_str: str) -> tuple[dict[str, str], list[str]]:
    url = make_url(url_str)
    env = dict(os.environ)
    if url.password:
        env["PGPASSWORD"] = str(url.password)
    args = []
    if url.host:
        args += ["-h", url.host]
    if url.port:
        args += ["-p", str(url.port)]
    if url.username:
        args += ["-U", url.username]
    args += ["-d", url.database or ""]
    return env, args


def sqlite_snapshot(src: Path, dest: Path) -> None:
    """Consistent copy of a live SQLite database (online backup API)."""
    source = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=30)
    try:
        target = sqlite3.connect(dest)
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()


def _data_files(data_dir: Path, skip: set[Path]) -> list[Path]:
    files = []
    for root, dirs, names in os.walk(data_dir):
        root_path = Path(root)
        dirs[:] = sorted(d for d in dirs if (root_path / d).resolve() not in skip
                         and not (root_path == data_dir and d.startswith(STAGING_PREFIX)))
        for name in sorted(names):
            path = root_path / name
            if path.resolve() in skip or path.is_symlink() or not path.is_file():
                continue
            files.append(path)
    return files


def backup(out_dir: Path, keep: int | None = None, *, quiet: bool = False, label: str = "") -> Path:
    """Write ``estimator-backup-<UTC time>[-<label>][-empty].tar.gz`` into ``out_dir``."""
    if label and not LABEL_RE.match(label):
        raise BackupError(f"Bad label {label!r}: use lower-case letters, digits and dashes.")
    settings = get_settings()
    data_dir = settings.DATA_DIR
    kind, location = _database()
    out_dir = out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    counts: dict[str, int] | None = None

    skip = {out_dir}
    if kind == "sqlite":
        skip |= {Path(location + side).resolve() for side in _SQLITE_SIDE}

    with tempfile.TemporaryDirectory(prefix="estimator-backup-") as tmp:
        tmp_path = Path(tmp)
        manifest: dict = {
            "format": FORMAT,
            "app_version": APP_VERSION,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "database": kind,
            "files": 0,
            "bytes": 0,
        }
        if kind == "sqlite":
            db_copy = tmp_path / "app.db"
            if Path(location).exists():
                sqlite_snapshot(Path(location), db_copy)
                check = sqlite3.connect(db_copy).execute("PRAGMA integrity_check").fetchone()[0]
                if check != "ok":
                    raise BackupError(f"The database copy failed its integrity check: {check}")
                manifest["database_sha256"] = _sha256(db_copy)
                counts = _sqlite_counts(db_copy)
            else:
                db_copy = None
                counts = {}  # no database yet: nothing in it
        else:
            if shutil.which("pg_dump") is None:
                raise BackupError("pg_dump not found: install the PostgreSQL client tools (same major version as the server).")
            db_copy = tmp_path / "postgres.sql"
            env, args = _pg_env_and_args(location)
            result = subprocess.run(
                ["pg_dump", "--no-owner", "--no-privileges", "--clean", "--if-exists", "-f", str(db_copy), *args],
                env=env, capture_output=True, text=True,
            )
            if result.returncode != 0:
                raise BackupError(f"pg_dump failed: {result.stderr.strip()}")
            manifest["database_sha256"] = _sha256(db_copy)

        if counts is not None:
            manifest.update(counts)
        suffix = "".join(f"-{part}" for part in (label, EMPTY_LABEL if _is_empty_install(counts) else "") if part)
        archive = out_dir / f"{PREFIX}{stamp}{suffix}.tar.gz"
        n = 1
        while archive.exists() or archive.with_suffix(".partial").exists():
            n += 1
            archive = out_dir / f"{PREFIX}{stamp}-{n}{suffix}.tar.gz"
        files = _data_files(data_dir, skip) if data_dir.exists() else []
        partial = archive.with_suffix(".partial")
        try:
            with tarfile.open(partial, "w:gz", compresslevel=6) as tar:
                if db_copy is not None:
                    tar.add(db_copy, arcname=SQLITE_MEMBER if kind == "sqlite" else POSTGRES_MEMBER)
                for path in files:
                    rel = path.relative_to(data_dir).as_posix()
                    try:
                        tar.add(path, arcname=f"data/{rel}", recursive=False)
                    except FileNotFoundError:
                        continue  # deleted while we were copying
                    manifest["files"] += 1
                    manifest["bytes"] += path.stat().st_size if path.exists() else 0
                body = json.dumps(manifest, indent=2).encode()
                info = tarfile.TarInfo("manifest.json")
                info.size = len(body)
                info.mtime = int(time.time())
                tar.addfile(info, io.BytesIO(body))
            partial.replace(archive)
        finally:
            partial.unlink(missing_ok=True)

    if keep:
        old = sorted(out_dir.glob(f"{PREFIX}*.tar.gz"), key=lambda p: p.stat().st_mtime, reverse=True)
        for stale in old[keep:]:
            stale.unlink()
    if not quiet:
        size_mb = archive.stat().st_size / (1024 * 1024)
        print(f"Backup written: {archive} ({size_mb:.1f} MB, database: {kind}, {manifest['files']} data files)")
    return archive


def _safe_members(tar: tarfile.TarFile) -> list[tarfile.TarInfo]:
    members = []
    for m in tar.getmembers():
        p = PurePosixPath(m.name)
        if p.is_absolute() or ".." in p.parts or not (m.isfile() or m.isdir()):
            raise BackupError(f"Refusing unsafe archive entry: {m.name}")
        members.append(m)
    return members


def read_manifest(archive: Path) -> dict:
    with tarfile.open(archive, "r:gz") as tar:
        _safe_members(tar)
        try:
            f = tar.extractfile("manifest.json")
        except KeyError:
            raise BackupError("Not an Estimator backup (no manifest.json).") from None
        manifest = json.loads(f.read()) if f else {}
    if manifest.get("format") != FORMAT:
        raise BackupError(f"Unsupported backup format: {manifest.get('format')}")
    return manifest


def verify(archive: Path, *, quiet: bool = False) -> dict:
    manifest = read_manifest(archive)
    with tempfile.TemporaryDirectory(prefix="estimator-verify-") as tmp:
        with tarfile.open(archive, "r:gz") as tar:
            members = {m.name: m for m in _safe_members(tar)}
            files = [n for n in members if n.startswith("data/") and members[n].isfile()]
            if len(files) != manifest["files"]:
                raise BackupError(f"Expected {manifest['files']} data files, found {len(files)}.")
            name = SQLITE_MEMBER if manifest["database"] == "sqlite" else POSTGRES_MEMBER
            summary: dict = {"database": manifest["database"], "files": len(files), "created_at": manifest["created_at"]}
            if name in members:
                tar.extract(members[name], tmp, filter="data")
                db_file = Path(tmp) / name
                if manifest.get("database_sha256") and _sha256(db_file) != manifest["database_sha256"]:
                    raise BackupError("The database in the backup is corrupt (checksum mismatch).")
                if manifest["database"] == "sqlite":
                    con = sqlite3.connect(db_file)
                    try:
                        if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                            raise BackupError("The database in the backup failed its integrity check.")
                        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                        for table in ("projects", "documents", "sheets", "users"):
                            if table in tables:
                                summary[table] = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    finally:
                        con.close()
    if not quiet:
        print("Backup OK: " + ", ".join(f"{k}={v}" for k, v in summary.items()))
    return summary


def restore(archive: Path, *, force: bool = False, quiet: bool = False) -> None:
    manifest = read_manifest(archive)
    verify(archive, quiet=True)
    settings = get_settings()
    data_dir = settings.DATA_DIR
    kind, location = _database()
    if kind != manifest["database"]:
        raise BackupError(
            f"This backup holds a {manifest['database']} database but DATABASE_URL points to {kind}. "
            "Point DATABASE_URL at the matching kind of database."
        )
    db_path = Path(location) if kind == "sqlite" else None
    occupied = data_dir.exists() and any(
        p for p in data_dir.iterdir()
        if not p.name.startswith(STAGING_PREFIX)
        and (db_path is None or p.resolve() not in {Path(location + s).resolve() for s in _SQLITE_SIDE})
    )
    if not force:
        if occupied:
            raise BackupError(f"{data_dir} is not empty. Stop the server and pass --force to replace its contents.")
        if db_path is not None and db_path.exists():
            raise BackupError(f"{db_path} exists. Stop the server and pass --force to replace it.")

    data_dir.mkdir(parents=True, exist_ok=True)
    for stale in data_dir.glob(STAGING_PREFIX + "*"):  # left over from an interrupted restore
        shutil.rmtree(stale, ignore_errors=True)
    with tarfile.open(archive, "r:gz") as tar:
        unpacked = sum(m.size for m in _safe_members(tar) if m.isfile())
        db_bytes = sum(m.size for m in tar.getmembers() if m.name in (SQLITE_MEMBER, POSTGRES_MEMBER))
    # Unpacked next to the current data (which is only deleted once everything is out), plus
    # the SQLite file's copy: refuse up front rather than run out of disk half-way.
    need = unpacked + (db_bytes if kind == "sqlite" else 0) + _RESTORE_MARGIN_BYTES
    free = shutil.disk_usage(data_dir).free
    if free < need:
        raise BackupError(
            f"Not enough free disk space to restore: {need / 1024**3:.2f} GB needed next to the current data, "
            f"{free / 1024**3:.2f} GB free on {data_dir}. Nothing was changed."
        )
    # Staged inside DATA_DIR (a volume mount point in Docker): moving the files in is a rename.
    with tempfile.TemporaryDirectory(prefix=STAGING_PREFIX, dir=data_dir) as tmp:
        tmp_path = Path(tmp)
        with tarfile.open(archive, "r:gz") as tar:
            tar.extractall(tmp_path, members=_safe_members(tar), filter="data")
        staged = tmp_path / "data"
        if force and occupied:
            for child in data_dir.iterdir():
                if child.name.startswith(STAGING_PREFIX):
                    continue
                if db_path is not None and child.resolve() in {Path(location + s).resolve() for s in _SQLITE_SIDE}:
                    continue
                shutil.rmtree(child) if child.is_dir() and not child.is_symlink() else child.unlink()
        if staged.exists():
            for child in staged.iterdir():
                shutil.move(str(child), str(data_dir / child.name))

        if kind == "sqlite":
            src = tmp_path / SQLITE_MEMBER
            if src.exists():
                db_path.parent.mkdir(parents=True, exist_ok=True)
                for side in _SQLITE_SIDE[1:]:
                    Path(location + side).unlink(missing_ok=True)
                tmp_db = db_path.with_name(db_path.name + ".restoring")
                shutil.copyfile(src, tmp_db)
                tmp_db.replace(db_path)
        else:
            src = tmp_path / POSTGRES_MEMBER
            if src.exists():
                if shutil.which("psql") is None:
                    raise BackupError("psql not found: install the PostgreSQL client tools to restore the database.")
                env, args = _pg_env_and_args(location)
                result = subprocess.run(
                    ["psql", "-v", "ON_ERROR_STOP=1", "-q", "-f", str(src), *args],
                    env=env, capture_output=True, text=True,
                )
                if result.returncode != 0:
                    raise BackupError(f"psql failed: {result.stderr.strip()}")
    if not quiet:
        print(f"Restored {archive.name} ({manifest['files']} data files, {kind} database) into {data_dir}. Start the server.")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    b = sub.add_parser("backup", help="write a backup archive")
    b.add_argument("--out", type=Path, default=BACKEND / "backups", help="directory for the archive (default: backend/backups)")
    b.add_argument("--keep", type=int, default=None, help="keep only the newest N archives in --out")
    b.add_argument("--label", default="", help="added to the archive name, e.g. pre-restore or pre-upgrade")
    v = sub.add_parser("verify", help="check an archive (checksums, SQLite integrity, counts)")
    v.add_argument("archive", type=Path)
    r = sub.add_parser("restore", help="restore an archive into DATA_DIR / DATABASE_URL (stop the server first)")
    r.add_argument("archive", type=Path)
    r.add_argument("--force", action="store_true", help="replace existing data")
    args = ap.parse_args(argv)
    try:
        if args.command == "backup":
            if args.keep is not None and args.keep < 1:
                ap.error("--keep must be at least 1")
            backup(args.out, args.keep, label=args.label)
        elif args.command == "verify":
            verify(args.archive)
        else:
            restore(args.archive, force=args.force)
    except (BackupError, tarfile.TarError, sqlite3.Error, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
