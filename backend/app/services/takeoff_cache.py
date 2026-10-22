"""Cache of each project's default-takeoff facts, kept warm off the request path.

The project list and header show figures that only a full takeoff build gives (measured
pipe, items still to review, the approval fingerprint; see :mod:`app.services.approval`).
A build costs tens of milliseconds for a small set and seconds for a large one, so:

* **Memory** (per process, LRU): facts per project, stored with the project's data-version
  key (``approval._version_keys``: newest history event, sheets, finished jobs, the project
  row and its settings). A different key is a miss.
* **Disk** (``$DATA_DIR/projects/<id>/takeoff_facts.json``): the same entry, with a digest of
  the key and of the takeoff code (:func:`code_version`), so a restarted server starts warm
  and a deploy that changes the code rebuilds instead of serving old numbers.
* **Background warmer** (started with the app): after any commit that changes a project's
  data (:mod:`app.project_activity` reports the projects), when an analysis job ends, and
  at startup, the project's takeoff is rebuilt on a worker thread, so the next list load
  finds it ready. Edits in quick succession are coalesced (:data:`DEBOUNCE_S`).
* **TTL** (:data:`TTL_S`): a backstop for a change that moves none of the key's parts. An
  entry older than that is still served (its key says nothing recorded changed) and is
  rebuilt in the background; without a running warmer (scripts, tests without the app's
  lifespan) it is rebuilt before it is served, as before. The clock runs per process: an
  entry loaded from its file starts it then (its key and code digests already say it is
  current), so a restart after any downtime reuses the saved entries instead of rebuilding
  every project at once.

One build per project at a time (:func:`build_lock`): a request that needs a project the
warmer is building waits for that build instead of making a second one.
"""
from __future__ import annotations

import dataclasses
import functools
import hashlib
import json
import logging
import os
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from app import storage
from app.config import APP_VERSION

log = logging.getLogger(__name__)

#: Seconds after which an entry is rebuilt although its key did not change.
TTL_S = 300.0
#: Entries kept in memory (projects).
MAX_ENTRIES = 1024
#: A project edited again within this many seconds is rebuilt once, after the last edit...
DEBOUNCE_S = 0.4
#: ...but no later than this after the first one (a long burst of edits).
MAX_DELAY_S = 2.0
#: The warmer waits at most this long for builds requests are waiting for.
MAX_YIELD_S = 5.0
FILE_NAME = "takeoff_facts.json"
_WARMER_THREAD = "takeoff-cache-warmer"
_FORMAT = 1


@dataclass(frozen=True)
class TakeoffFacts:
    """What the project list needs from the default takeoff."""

    digest: str  # approval.effective_hash of the default takeoff
    measured_pipe_ft: float  # summary.total_pipe_ft: plan + vertical pipe the takeoff counts
    vertical_pipe_ft: float  # the vertical (riser) part of it
    items_to_review: int = 0  # summary.items_to_review: counted items the viewer still flags


# ------------------------------------------------------------------ fingerprints

@functools.lru_cache(maxsize=1)
def code_version() -> str:
    """Digest of the app's Python sources and version: a persisted entry built by other
    code (an upgrade, a fix to the takeoff) is not reused."""
    h = hashlib.sha256(APP_VERSION.encode())
    root = Path(__file__).resolve().parents[1]  # app/
    for path in sorted(root.rglob("*.py")):
        try:
            h.update(path.relative_to(root).as_posix().encode())
            h.update(path.read_bytes())
        except OSError:
            continue
    return h.hexdigest()


def key_digest(key: tuple) -> str:
    return hashlib.sha256(json.dumps(list(key), default=str, separators=(",", ":")).encode()).hexdigest()


# ------------------------------------------------------------------ memory + disk

_entries: "OrderedDict[str, tuple[tuple, float, TakeoffFacts]]" = OrderedDict()
_lock = threading.Lock()
_build_locks: dict[str, threading.Lock] = {}


def _path(project_id: str) -> Path:
    return storage.project_dir(project_id) / FILE_NAME


def _load(project_id: str, key: tuple) -> Optional[TakeoffFacts]:
    """The facts in the project's file when it holds this key and this code, else None.

    The file's ``built_at`` is not an age for :data:`TTL_S`: the TTL guards against changes
    the key misses while this process serves the entry, and starts when it is loaded."""
    try:
        raw = json.loads(_path(project_id).read_text(encoding="utf-8"))
        if (not isinstance(raw, dict) or raw.get("format") != _FORMAT or raw.get("code") != code_version()
                or raw.get("key") != key_digest(key)):
            return None
        return TakeoffFacts(**raw["facts"])
    except (OSError, ValueError, TypeError, KeyError, storage.UnsafePathError):
        return None


def _save(project_id: str, key: tuple, facts: TakeoffFacts) -> None:
    """Write the entry next to the project's files (atomic; never creates the project's
    folder, so a project deleted meanwhile leaves nothing behind)."""
    try:
        folder = storage.project_dir(project_id)
        if not folder.is_dir():
            return
        payload = {"format": _FORMAT, "code": code_version(), "key": key_digest(key), "built_at": time.time(),
                   "facts": dataclasses.asdict(facts)}
        tmp = folder / f".{FILE_NAME}.{os.getpid()}.{threading.get_ident()}.tmp"
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp, folder / FILE_NAME)
    except (OSError, storage.UnsafePathError):
        log.debug("could not save the takeoff facts of project %s", project_id, exc_info=True)


def _remember(project_id: str, key: tuple, facts: TakeoffFacts) -> None:
    with _lock:
        _entries[project_id] = (key, time.monotonic(), facts)
        _entries.move_to_end(project_id)
        while len(_entries) > MAX_ENTRIES:
            _entries.popitem(last=False)


def get(project_id: str, key: tuple, *, refresh: bool = True) -> Optional[TakeoffFacts]:
    """The cached facts for this data version, or None (build them).

    An entry past :data:`TTL_S` is returned and rebuilt in the background when the warmer
    runs; without it, it is a miss. ``refresh=False`` only looks (the startup probe): an
    entry is returned whatever its age and nothing is scheduled."""
    with _lock:
        hit = _entries.get(project_id)
        if hit is not None and hit[0] == key:
            _entries.move_to_end(project_id)
            age, facts = time.monotonic() - hit[1], hit[2]
        else:
            hit = None
    if hit is None:
        facts = _load(project_id, key)
        if facts is None:
            return None
        age = 0.0
        _remember(project_id, key, facts)
    if refresh and age > TTL_S:
        if not schedule([project_id], force=True, delay=0.0):
            forget(project_id)
            return None
        with _lock:  # one background rebuild per TTL period, however many loads ask meanwhile
            hit = _entries.get(project_id)
            if hit is not None and hit[0] == key:
                _entries[project_id] = (key, time.monotonic(), hit[2])
    return facts


def put(project_id: str, key: tuple, facts: TakeoffFacts) -> None:
    _remember(project_id, key, facts)
    _save(project_id, key, facts)


def forget(project_id: str) -> None:
    with _lock:
        _entries.pop(project_id, None)


@contextmanager
def build_lock(project_id: str) -> Iterator[None]:
    """Held while a project's takeoff is built: one build per project at a time."""
    with _lock:
        lock = _build_locks.setdefault(project_id, threading.Lock())
    with lock:
        yield


_foreground = 0
_foreground_cv = threading.Condition()


@contextmanager
def foreground() -> Iterator[None]:
    """Marks a build a request is waiting for: the warmer starts no new build meanwhile (it
    would only share the CPU with it), up to :data:`MAX_YIELD_S`."""
    global _foreground
    if threading.current_thread().name == _WARMER_THREAD:
        yield
        return
    with _foreground_cv:
        _foreground += 1
    try:
        yield
    finally:
        with _foreground_cv:
            _foreground -= 1
            _foreground_cv.notify_all()


def _yield_to_requests() -> None:
    with _foreground_cv:
        _foreground_cv.wait_for(lambda: _foreground == 0, MAX_YIELD_S)


def clear(*, persisted: bool = True) -> None:
    """Forget every cached result (tests; never needed for correctness). ``persisted`` also
    removes the files under the current data folder."""
    with _lock:
        _entries.clear()
    if persisted:
        try:
            for path in (storage.data_dir() / "projects").glob(f"*/{FILE_NAME}"):
                path.unlink(missing_ok=True)
        except OSError:
            pass


def stats() -> dict[str, Any]:
    with _lock:
        n = len(_entries)
    w = _warmer
    return {"entries": n, "ttl_s": TTL_S, "warmer": w is not None and w.alive(),
            "pending": w.pending() if w is not None else 0}


# ------------------------------------------------------------------ background warmer

RefreshFn = Callable[[str, bool], None]


class _Warmer:
    """One daemon thread that rebuilds scheduled projects (coalesced, debounced)."""

    def __init__(self, refresh: RefreshFn) -> None:
        self._refresh = refresh
        self._cv = threading.Condition()
        self._due: dict[str, tuple[float, float, bool]] = {}  # id -> (first asked, due, force)
        self._busy = False
        self._stopping = False
        self._thread = threading.Thread(target=self._run, name=_WARMER_THREAD, daemon=True)
        self._thread.start()

    def alive(self) -> bool:
        return self._thread.is_alive() and not self._stopping

    def pending(self) -> int:
        with self._cv:
            return len(self._due)

    def schedule(self, ids: Iterable[str], force: bool, delay: float) -> None:
        now = time.monotonic()
        with self._cv:
            for pid in ids:
                first, _, was_forced = self._due.get(pid, (now, now, False))
                self._due[pid] = (first, min(now + delay, first + MAX_DELAY_S), force or was_forced)
            self._cv.notify_all()

    def wait_idle(self, timeout: Optional[float]) -> bool:
        with self._cv:
            return self._cv.wait_for(lambda: not self._due and not self._busy, timeout)

    def stop(self, timeout: float) -> None:
        with self._cv:
            self._stopping = True
            self._due.clear()
            self._cv.notify_all()
        if threading.current_thread() is not self._thread:
            self._thread.join(timeout)

    def _next_batch(self) -> Optional[dict[str, bool]]:
        with self._cv:
            while not self._stopping:
                now = time.monotonic()
                ready = [pid for pid, (_, due, _) in self._due.items() if due <= now]
                if ready:
                    self._busy = True
                    return {pid: self._due.pop(pid)[2] for pid in ready}
                timeout = min((due for _, due, _ in self._due.values()), default=now + 3600.0) - now
                self._cv.wait(max(0.0, timeout))
            return None

    def _run(self) -> None:
        while (batch := self._next_batch()) is not None:
            for pid, force in batch.items():
                if self._stopping:
                    break
                _yield_to_requests()
                try:
                    self._refresh(pid, force)
                except Exception:  # noqa: BLE001 - a failed warm-up only means a slower next load
                    log.warning("could not prepare the takeoff of project %s", pid, exc_info=True)
            with self._cv:
                self._busy = False
                self._cv.notify_all()


_warmer: Optional[_Warmer] = None
_warmer_lock = threading.Lock()


def start(refresh: RefreshFn) -> None:
    """Start the warmer (app startup); ``refresh(project_id, force)`` rebuilds one project."""
    global _warmer
    code_version()  # computed once, before the first request needs it
    with _warmer_lock:
        if _warmer is not None:
            _warmer.stop(5.0)
        _warmer = _Warmer(refresh)


def stop(timeout: float = 30.0) -> None:
    """Stop the warmer (app shutdown), letting a build in progress finish."""
    global _warmer
    with _warmer_lock:
        w, _warmer = _warmer, None
    if w is not None:
        w.stop(timeout)


def schedule(ids: Iterable[str], *, force: bool = False, delay: float = DEBOUNCE_S) -> bool:
    """Rebuild these projects in the background (``force``: even when the cache holds their
    current version). False when no warmer runs."""
    w = _warmer
    if w is None or not w.alive():
        return False
    ids = [i for i in ids if isinstance(i, str)]
    if ids:
        w.schedule(ids, force, delay)
    return True


def wait_idle(timeout: Optional[float] = 30.0) -> bool:
    """Block until nothing is scheduled or building (tests, benchmarks). True if idle."""
    w = _warmer
    return True if w is None else w.wait_idle(timeout)
