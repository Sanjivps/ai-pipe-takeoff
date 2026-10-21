"""On-disk file layout (see docs/ARCHITECTURE.md "Storage layout").

::

    $DATA_DIR/app.db
    $DATA_DIR/llm_cache/{key[:2]}/{key}.json, usage/calls_YYYY-MM-DD.txt   (AI answers, daily count)
    $DATA_DIR/projects/{project_id}/documents/{document_id}/source.pdf
                                                         /pages/page_000.png, thumb_000.png
                                                         /cache/page_000.json.gz, legend.json

``cache/page_NNN.json.gz`` is one extracted page (``PageData``: linework, text, styles),
gzip-compressed, column-by-column JSON (``format`` 2); legacy row-by-row
``page_NNN.json`` files from older installs are still read. Analysis loads one page at a
time from this cache (``pdf_extract.extract_document(..., keep_geometry=False)`` returns
geometry-free stubs), so memory does not grow with the size of the set.

Every path handed out by this module is checked to live inside ``DATA_DIR``; ids must be
32-char hex (uuid4().hex) and relative paths coming from the DB are resolved with
``resolve_inside`` so a corrupt/malicious value can never escape the document directory.
"""
from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path

from app.config import get_settings

log = logging.getLogger(__name__)

_ID_RE = re.compile(r"^[0-9a-f]{32}$")

SOURCE_PDF = "source.pdf"
PAGES_DIR = "pages"
CACHE_DIR = "cache"
LEGEND_JSON = "legend.json"


class UnsafePathError(ValueError):
    """A path component or relative path would escape its base directory."""


def _check_id(value: str) -> str:
    if not isinstance(value, str) or not _ID_RE.match(value):
        raise UnsafePathError(f"Invalid id: {value!r}")
    return value


def data_dir() -> Path:
    return get_settings().DATA_DIR


def project_dir(project_id: str) -> Path:
    return data_dir() / "projects" / _check_id(project_id)


def document_dir(project_id: str, document_id: str) -> Path:
    return project_dir(project_id) / "documents" / _check_id(document_id)


def source_pdf_path(project_id: str, document_id: str) -> Path:
    return document_dir(project_id, document_id) / SOURCE_PDF


def cache_dir(project_id: str, document_id: str) -> Path:
    return document_dir(project_id, document_id) / CACHE_DIR


def legend_path(project_id: str, document_id: str) -> Path:
    return cache_dir(project_id, document_id) / LEGEND_JSON


def resolve_inside(base: Path, relative: str) -> Path:
    """Join ``relative`` onto ``base`` and guarantee the result stays inside ``base``."""
    if not relative or "\x00" in relative:
        raise UnsafePathError("Empty or invalid relative path")
    rel = Path(relative)
    if rel.is_absolute():
        raise UnsafePathError(f"Absolute path not allowed: {relative!r}")
    base_resolved = base.resolve()
    target = (base_resolved / rel).resolve()
    if target != base_resolved and base_resolved not in target.parents:
        raise UnsafePathError(f"Path escapes base directory: {relative!r}")
    return target


def ensure_document_dir(project_id: str, document_id: str) -> Path:
    d = document_dir(project_id, document_id)
    (d / PAGES_DIR).mkdir(parents=True, exist_ok=True)
    (d / CACHE_DIR).mkdir(parents=True, exist_ok=True)
    return d


def _rmtree(path: Path) -> None:
    root = data_dir().resolve()
    target = path.resolve()
    if root not in target.parents:
        raise UnsafePathError(f"Refusing to delete outside DATA_DIR: {path}")
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
        if target.exists():  # pragma: no cover - e.g. a file still open on Windows
            log.warning("Could not fully remove %s", target)


def delete_project_dir(project_id: str) -> None:
    _rmtree(project_dir(project_id))


def delete_document_dir(project_id: str, document_id: str) -> None:
    _rmtree(document_dir(project_id, document_id))


_FILENAME_BAD = re.compile(r"[\x00-\x1f\x7f/\\]+")


def safe_filename(name: str | None, default: str = "drawings.pdf") -> str:
    """Display filename for an upload: basename only, no control chars, bounded length."""
    if not name:
        return default
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    base = _FILENAME_BAD.sub("_", base).strip().strip(".") or default
    if len(base) > 200:
        stem, dot, ext = base.rpartition(".")
        base = (stem[: 200 - len(ext) - 1] + "." + ext) if dot and len(ext) <= 10 else base[:200]
    return base
