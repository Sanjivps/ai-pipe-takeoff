"""Claude vision assists for the takeoff pipeline — optional, cached, budgeted.

Why this module exists
----------------------
Vector PDFs are analysed geometrically. Claude is a *helper* for what geometry cannot
see: the title block of a scanned sheet (for raster pages it is the only source of the
sheet number), legend / abbreviation sheets, fixture connection schedules, ambiguous
symbols, and pipe labels that parsed oddly. Every public function degrades to
``None`` / ``{}`` / its input when the API is unavailable, over budget, refused, or
answered with something unusable. Nothing in the pipeline depends on it, and nothing
here ever raises into the pipeline.

Public API (contract: docs/ARCHITECTURE.md)
-------------------------------------------
``is_available()``                         key configured and ``LLM_DISABLED != "1"``
``unavailable_reason()``                   ``None`` or why not: ``no_key`` / ``disabled_by_server`` / ``key_rejected``
``classify_sheet(image_path)``             -> ``SheetMeta | None`` (title-block reading)
``read_legend(image_path)``                -> ``Legend | None`` (abbreviations, line types, symbols)
``read_schedule(image_path)``              -> ``dict[str, FixtureTagInfo]`` (tag -> row)
``classify_symbols(crops, candidates)``    -> ``list[str | None]`` (one answer per crop)
``review_labels(image_path, region, labels)`` -> ``list[PipeLabel]`` (same length/order)
``describe_sheet_for_raster(image_path)``  -> ``dict`` (labels / tags on a 0-1000 grid)
``document_budget(document_id)``           context manager scoping the per-document call budget

Functions that take an ``image_path`` expect a rendered sheet image (PNG/JPEG), e.g.
``pages/page_003.png`` from ``pdf_extract``. Where page-point geometry is involved
(``read_legend`` bboxes, ``review_labels`` regions) the pixel <-> point scale comes from the
optional ``page_size`` (points) or ``dpi`` keyword, defaulting to ``RENDER_DPI``.

Configuration
-------------
Resolved per call, first match wins: process environment -> ``backend/.env`` (read with
python-dotenv, never written into ``os.environ``) -> ``app.config`` settings -> default.

=========================  ================================================================
``ANTHROPIC_API_KEY``      required; never logged
``LLM_MODEL_<TASK>``       model for one task (``<TASK>`` below); default: ``DEFAULT_ROUTES``
``LLM_EFFORT_<TASK>``      effort for one task (``low`` .. ``max``); default: ``DEFAULT_ROUTES``
``LLM_MODEL``              unset; if set, the model of every task without ``LLM_MODEL_<TASK>``
``LLM_EFFORT``             unset; if set, the effort of every task without ``LLM_EFFORT_<TASK>``
``LLM_ESCALATE``           ``1``: retry once on the next tier (haiku -> sonnet -> opus) when an
                           answer fails validation, reports low confidence, or fails outright
``LLM_ESCALATE_BELOW``     ``0.6`` confidence below which an answer is escalated
``LLM_DISABLED``           ``1`` turns every assist off
``LLM_MAX_CALLS_PER_DOC``  ``40`` API calls per document (cache hits are free; ``<0`` = no limit)
``LLM_MAX_CALLS_PER_DAY``  ``300`` API calls per UTC day for the whole install, counted on disk
                           in ``{LLM_CACHE_DIR}/usage/`` (``<0`` = no limit, ``0`` = cache only)
``LLM_CACHE_DIR``          ``$DATA_DIR/llm_cache`` or ``backend/data/llm_cache``
``LLM_CACHE``              ``1``; ``0`` disables the on-disk response cache
``LLM_TIMEOUT_S``          ``240`` seconds per HTTP request
``LLM_MAX_RETRIES``        ``4`` retries on 429 / 5xx / overloaded / connection errors
``LLM_FALLBACKS``          ``1``: server-side refusal fallbacks (Opus / Sonnet only; Haiku has none)
``LLM_TILE_MAX_PX``        ``1568`` long edge of each image tile
``LLM_MAX_TILES``          ``6`` tiles per sheet
``LLM_LEGEND_DPI``         ``220`` effective dpi legend sheets are upsampled towards (max 1.6x)
``LLM_CONCURRENCY``        ``4`` parallel requests per sheet (tiles / symbol batches)
``RENDER_DPI``             ``150`` assumed dpi of page images when no geometry is given
=========================  ================================================================

``<TASK>``: ``CLASSIFY`` (classify_sheet), ``LEGEND`` (read_legend), ``SCHEDULE``
(read_schedule), ``SYMBOLS`` (classify_symbols), ``REVIEW`` (review_labels), ``RASTER``
(describe_sheet_for_raster). The defaults are the cheapest model + effort that met the
accuracy floor on the client's drawings; method and numbers are in ``docs/LLM.md``
(re-run ``scripts/eval_llm_models.py`` before changing them).

Design notes
------------
* Structured outputs (``output_config.format`` JSON schema) constrain every answer, and
  every answer is *also* validated client-side against ``app.systems`` (unknown system /
  fixture codes are normalised through the alias tables or dropped, sizes are snapped to
  nominal sizes). Raw model JSON is what gets cached, so validation fixes apply to old
  cache entries too.
* Large sheets are tiled (overlapping tiles, long edge <= ``LLM_TILE_MAX_PX``, kept above
  ~130 dpi so 3/32" drawing text stays legible; legend sheets are upsampled towards 220 dpi)
  and per-tile results are merged with de-duplication. Tiles cover the drawn content only:
  the drawing frame, margin notes and the title-block strip (located with a long-line
  morphology pass) are trimmed, so a legend filling half a sheet is not sent half blank.
* Routing: each task has its own model + effort (``DEFAULT_ROUTES``). An answer that
  fails (bad JSON, truncation, refusal, API error) or that its task's check rejects (no
  sheet number, low confidence, unreadable schedule sizes, missing answers) is retried
  once on the next tier up; whichever answer is kept is logged (``llm.escalate``).
* Cache: ``sha256(model + effort + system prompt + task prompt + schema + image bytes)``,
  one JSON file per key, atomic writes, per-key in-process locks so concurrent identical
  requests make one API call. Keyed by model, so an escalated answer never shadows the
  cheaper tier's entry (and a re-run replays both from disk for free).
* Retries: exponential backoff with jitter (honouring ``retry-after``) on 429 / 5xx /
  529-overloaded / connection errors; SDK-level retries are disabled so attempts are
  explicit and logged. 400s that name an optional feature (fallbacks, effort, output
  format) are retried once without it so an older ``LLM_MODEL`` still works.
* Budget: each API request (not cache hits, not retries) consumes one unit of the
  current document's budget. The document is the ``document_budget()`` scope if one is
  active, else it is derived from the image path (``.../{document}/pages/page_000.png``).
  Each request also counts against the install-wide daily cap (``LLM_MAX_CALLS_PER_DAY``),
  a one-number text file per UTC day (``{cache_dir}/usage/calls_YYYY-MM-DD.txt``) updated under a thread lock
  and an advisory file lock, so restarts and several worker processes share it. Over either
  limit the assist returns its empty result (logged once per document / per day).
"""
from __future__ import annotations

import base64
import contextlib
import contextvars
import dataclasses
import functools
import hashlib
import importlib
import json
import logging
import math
import os
import random
import re
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar, get_args

import cv2
import numpy as np

from ..systems import ALIAS_TO_SYSTEM, FIXTURE_TYPES, NOMINAL_SIZES, SYSTEMS, TAG_TO_FIXTURE, size_label
from .types import (
    BBox,
    Discipline,
    FixtureTagInfo,
    Legend,
    LegendLineType,
    LegendSymbol,
    PipeLabel,
    SheetMeta,
    SheetType,
)

__all__ = [
    "LLMConfig",
    "Route",
    "TASKS",
    "DEFAULT_ROUTES",
    "MODEL_TIERS",
    "next_tier",
    "CallBudget",
    "Tile",
    "TitleBlockRegions",
    "get_config",
    "is_available",
    "unavailable_reason",
    "document_budget",
    "daily_calls_used",
    "reset_state",
    "classify_sheet",
    "read_legend",
    "read_schedule",
    "classify_symbols",
    "review_labels",
    "describe_sheet_for_raster",
    "load_image",
    "render_pdf_page",
    "find_title_block",
    "content_bbox",
    "plan_tiles",
    "parse_size_in",
    "normalize_system",
    "infer_fixture_type",
]

logger = logging.getLogger(__name__)

T = TypeVar("T")
PathLike = str | os.PathLike[str]

BACKEND_DIR = Path(__file__).resolve().parents[2]
CACHE_VERSION = "1"

HAIKU, SONNET, OPUS = "claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"
#: Escalation ladder, cheapest first ($/MTok in/out: 0.10/0.50, 2/10, 4/20).
MODEL_TIERS: tuple[str, ...] = (HAIKU, SONNET, OPUS)
DEFAULT_MODEL = OPUS  # only for models / tasks the routing table does not know

# Models that accept server-side refusal fallbacks (`fallbacks: "default"`). Haiku has none:
# a Haiku refusal is handled by escalating to Sonnet instead.
FALLBACK_MODELS = frozenset({"claude-opus-5-5", "claude-opus-5", "claude-fable-5-1", "claude-sonnet-5-5"})
FALLBACK_BETA = "server-side-fallback-2026-07-01"

EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")


@dataclass(frozen=True)
class Route:
    """Model + effort for one task (``effort=None``: the model's API default)."""

    model: str
    effort: str | None


#: Task name (as used in requests, logs and cache entries) -> env-variable suffix.
TASKS: dict[str, str] = {
    "classify_sheet": "CLASSIFY",
    "read_legend": "LEGEND",
    "read_schedule": "SCHEDULE",
    "classify_symbols": "SYMBOLS",
    "review_labels": "REVIEW",
    "describe_sheet": "RASTER",
}

#: The cheapest model + effort per task whose accuracy on the client's real 18-sheet set was
#: within ~1 point of the best model and met the task's floor (docs/LLM.md has the eval,
#: the numbers and the rationale; scripts/eval_llm_models.py re-runs it). Override per task
#: with LLM_MODEL_<TASK> / LLM_EFFORT_<TASK>.
DEFAULT_ROUTES: dict[str, Route] = {
    # 100% sheet numbers / titles / types on 18 sheets, same as Sonnet and Opus, at 1/45 of Opus.
    "classify_sheet": Route(HAIKU, "low"),
    # The only model with >= 90% recall and no invented systems (98% line types, 97% codes).
    "read_legend": Route(OPUS, "low"),
    # 100% of schedule cells, same as Sonnet and Opus.
    "read_schedule": Route(HAIKU, "low"),
    # 100% vs Sonnet 91% / Haiku 82% (Haiku and Sonnet miss drawn symbols, not tags).
    "classify_symbols": Route(OPUS, "low"),
    # 100% verdicts (twice), like Opus at half the price; Haiku 96% (misreads a neighbour).
    "review_labels": Route(SONNET, "low"),
    # Unscored for precision; best label recall of all models (64%, Opus 48%). Raster
    # detection is out of MVP scope: re-run the eval before relying on it.
    "describe_sheet": Route(HAIKU, "medium"),
}


def next_tier(model: str) -> str | None:
    """The next model up the escalation ladder, or None at the top (or for Opus / Fable)."""
    if model in MODEL_TIERS:
        i = MODEL_TIERS.index(model)
        return MODEL_TIERS[i + 1] if i + 1 < len(MODEL_TIERS) else None
    name = model.lower()
    if "haiku" in name:
        return SONNET
    if "sonnet" in name:
        return OPUS
    return None
MAX_IMAGE_BYTES = 3_500_000  # stay well under the API's per-image limit after base64
OVERVIEW_PX = 1200  # long edge of whole-sheet overview images
MIN_READABLE_DPI = 130.0  # effective dpi below which 3/32" drawing text gets unreliable
# Legend sheets are the densest text on a set (and on half-size prints, 11x17 of a 22x34
# original, their text is ~5 px tall at 150 dpi): upsample them to this effective dpi, up to
# LEGEND_MAX_UPSCALE, within the tile budget. Measured on the client's raster legend: 1.5x
# lifted Haiku's line-type recall from 65% to 90% at ~$0.01 more (docs/LLM.md).
LEGEND_MIN_DPI = 220.0
LEGEND_MAX_UPSCALE = 1.6
LEGEND_MAX_TILES = 4  # a full-width sheet (e.g. a schedule sheet read for its legend) upsamples less
TILE_OVERLAP = 0.12  # fraction of the tile edge shared by neighbouring tiles (small annotations)
TABLE_OVERLAP = 0.35  # legends / schedules: wide enough that a legend entry or a schedule fits whole
GRID = 1000.0  # normalized coordinate grid used in prompts and in describe_sheet_for_raster

SYSTEM_CODES: tuple[str, ...] = tuple(c for c in SYSTEMS if c != "UNKNOWN")
FIXTURE_CODES: tuple[str, ...] = tuple(FIXTURE_TYPES)
DISCIPLINES: tuple[str, ...] = tuple(get_args(Discipline))
SHEET_TYPES: tuple[str, ...] = tuple(get_args(SheetType))
PIPING_DISCIPLINES = frozenset({"plumbing", "mechanical", "mep"})
ANALYZABLE_SHEET_TYPES = frozenset({"plan", "enlarged_plan", "riser"})


# =============================================================================
# Configuration
# =============================================================================


@dataclass(frozen=True)
class LLMConfig:
    """Effective configuration for one call. ``api_key`` is excluded from ``repr``."""

    api_key: str = field(repr=False)
    #: Resolved model + effort per task (env overrides applied); see ``route()``.
    routes: Mapping[str, Route] = field(default_factory=lambda: dict(DEFAULT_ROUTES), compare=False, hash=False)
    #: Global LLM_MODEL, if explicitly set (it then applies to tasks without LLM_MODEL_<TASK>).
    model_override: str | None = None
    escalate: bool = True
    escalate_below: float = 0.6
    disabled: bool = False
    cache_dir: Path = BACKEND_DIR / "data" / "llm_cache"
    cache_enabled: bool = True
    max_calls_per_doc: int = 40
    max_calls_per_day: int = 300
    timeout_s: float = 240.0
    max_retries: int = 4
    backoff_base_s: float = 2.0
    backoff_max_s: float = 60.0
    effort_override: str | None = None
    fallbacks: bool = True
    render_dpi: float = 150.0
    tile_max_px: int = 1568
    max_tiles: int = 6
    legend_dpi: float = 220.0
    concurrency: int = 4
    symbol_batch: int = 16

    @property
    def key_fingerprint(self) -> str:
        """Short non-reversible id of the API key (for state bookkeeping, never the key)."""
        return hashlib.sha256(self.api_key.encode()).hexdigest()[:12] if self.api_key else ""

    def route(self, task: str) -> Route:
        """Model + effort for ``task`` (unknown tasks: global overrides, else Opus at medium)."""
        found = self.routes.get(task)
        if found is not None:
            return found
        return Route(self.model_override or DEFAULT_MODEL, self.effort_override or "medium")


_STATE_LOCK = threading.RLock()
_DOTENV_CACHE: dict[str, tuple[float, dict[str, str]]] = {}


def _dotenv_values() -> dict[str, str]:
    """Values from ``backend/.env`` (or ``LLM_DOTENV_PATH``), cached by mtime; never raises."""
    path = Path(os.environ.get("LLM_DOTENV_PATH") or BACKEND_DIR / ".env")
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    key = str(path)
    with _STATE_LOCK:
        hit = _DOTENV_CACHE.get(key)
        if hit is not None and hit[0] == mtime:
            return hit[1]
    try:
        from dotenv import dotenv_values

        values = {k: v for k, v in dotenv_values(path).items() if v is not None}
    except Exception:  # missing python-dotenv, unreadable file, bad encoding...
        logger.warning("llm: could not read %s; ignoring it", path)
        values = {}
    with _STATE_LOCK:
        _DOTENV_CACHE[key] = (mtime, values)
    return values


@functools.lru_cache(maxsize=1)
def _app_config_module() -> Any | None:
    try:
        return importlib.import_module("..config", __package__)
    except Exception:
        return None


def _app_settings() -> Any | None:
    """The service's ``app.config`` settings, if that module is importable (never required).

    ``get_settings()`` is called each time (it is cached on its side and may be reset by
    the service), so this never holds on to stale settings.
    """
    mod = _app_config_module()
    if mod is None:
        return None
    getter = getattr(mod, "get_settings", None)
    if callable(getter):
        try:
            return getter()
        except Exception:  # invalid settings must not break the assists
            return None
    return getattr(mod, "settings", None)


def _setting(name: str, default: str | None = None, *, explicit_only: bool = False) -> str | None:
    """``explicit_only``: ignore an ``app.config`` value that is only that model's default
    (e.g. its ``LLM_MODEL`` field default must not override the per-task routing)."""
    if name in os.environ:
        return os.environ[name]
    dotenv = _dotenv_values()
    if name in dotenv:
        return dotenv[name]
    settings = _app_settings()
    if settings is not None:
        if explicit_only:
            fields_set = getattr(settings, "model_fields_set", None)
            if fields_set is not None and name not in fields_set and name.lower() not in fields_set:
                return default
        for attr in (name, name.lower()):
            value = getattr(settings, attr, None)
            if value is None:
                continue
            if hasattr(value, "get_secret_value"):  # pydantic SecretStr
                value = value.get_secret_value()
            if value != "":
                return str(value)
    return default


def _int_setting(name: str, default: int) -> int:
    raw = _setting(name)
    try:
        return int(str(raw).strip()) if raw not in (None, "") else default
    except ValueError:
        logger.warning("llm: invalid %s=%r, using %s", name, raw, default)
        return default


def _float_setting(name: str, default: float) -> float:
    raw = _setting(name)
    try:
        value = float(str(raw).strip()) if raw not in (None, "") else default
    except ValueError:
        logger.warning("llm: invalid %s=%r, using %s", name, raw, default)
        return default
    return value if math.isfinite(value) and value > 0 else default


def _bool_setting(name: str, default: bool) -> bool:
    raw = _setting(name)
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def _resolve_dir(raw: str) -> Path:
    path = Path(raw).expanduser()
    return path if path.is_absolute() else (BACKEND_DIR / path).resolve()


def _effort_setting(name: str) -> str | None:
    effort = (_setting(name) or "").strip().lower() or None
    if effort is not None and effort not in EFFORT_LEVELS:
        _warn_once(f"effort:{name}:{effort}", "llm: ignoring invalid %s=%r", name, effort)
        return None
    return effort


def _resolve_routes(model_override: str | None, effort_override: str | None) -> dict[str, Route]:
    """Per task: LLM_MODEL_<TASK> > LLM_MODEL > default, LLM_EFFORT_<TASK> > LLM_EFFORT > default."""
    routes: dict[str, Route] = {}
    globally_routed: list[str] = []
    for task, suffix in TASKS.items():
        default = DEFAULT_ROUTES[task]
        model = (_setting(f"LLM_MODEL_{suffix}") or "").strip()
        if not model and model_override:
            model = model_override
            if model != default.model:
                globally_routed.append(task)
        effort = _effort_setting(f"LLM_EFFORT_{suffix}") or effort_override or default.effort
        routes[task] = Route(model or default.model, effort)
    if globally_routed:
        _warn_once(
            f"model_override:{model_override}",
            "llm: LLM_MODEL=%s overrides the measured per-task routing for %s; unset LLM_MODEL "
            "(backend/.env) to use the defaults, or set LLM_MODEL_<TASK> per task (docs/LLM.md)",
            model_override, ", ".join(globally_routed),
        )
    return routes


def get_config() -> LLMConfig:
    """Resolve the effective configuration (cheap; re-evaluated on every call)."""
    cache_raw = _setting("LLM_CACHE_DIR")
    if cache_raw:
        cache_dir = _resolve_dir(cache_raw)
    else:
        data_dir = _setting("DATA_DIR")
        cache_dir = (_resolve_dir(data_dir) if data_dir else BACKEND_DIR / "data") / "llm_cache"
    effort = _effort_setting("LLM_EFFORT")
    model_override = (_setting("LLM_MODEL", explicit_only=True) or "").strip() or None
    raw_below = (_setting("LLM_ESCALATE_BELOW") or "").strip()
    try:
        escalate_below = float(raw_below) if raw_below else 0.6
    except ValueError:
        escalate_below = 0.6
    if not math.isfinite(escalate_below):
        escalate_below = 0.6
    return LLMConfig(
        api_key=(_setting("ANTHROPIC_API_KEY") or "").strip(),
        routes=_resolve_routes(model_override, effort),
        model_override=model_override,
        escalate=_bool_setting("LLM_ESCALATE", True),
        escalate_below=min(1.0, max(0.0, escalate_below)),
        disabled=(_setting("LLM_DISABLED") or "").strip() == "1",
        cache_dir=cache_dir,
        cache_enabled=_bool_setting("LLM_CACHE", True),
        max_calls_per_doc=_int_setting("LLM_MAX_CALLS_PER_DOC", 40),
        max_calls_per_day=_int_setting("LLM_MAX_CALLS_PER_DAY", 300),
        timeout_s=_float_setting("LLM_TIMEOUT_S", 240.0),
        max_retries=max(0, _int_setting("LLM_MAX_RETRIES", 4)),
        backoff_base_s=_float_setting("LLM_BACKOFF_BASE_S", 2.0),
        backoff_max_s=_float_setting("LLM_BACKOFF_MAX_S", 60.0),
        effort_override=effort,
        fallbacks=_bool_setting("LLM_FALLBACKS", True),
        render_dpi=_float_setting("RENDER_DPI", 150.0),
        tile_max_px=max(256, _int_setting("LLM_TILE_MAX_PX", 1568)),
        max_tiles=max(1, _int_setting("LLM_MAX_TILES", 6)),
        legend_dpi=_float_setting("LLM_LEGEND_DPI", LEGEND_MIN_DPI),
        concurrency=max(1, _int_setting("LLM_CONCURRENCY", 4)),
        symbol_batch=max(1, _int_setting("LLM_SYMBOL_BATCH", 16)),
    )


# =============================================================================
# Availability and process state
# =============================================================================

_AUTH_FAILED: set[str] = set()  # key fingerprints rejected with 401/403 in this process
_REJECTED: dict[str, set[str]] = {"fallbacks": set(), "effort": set(), "format": set()}  # feature -> models


@functools.lru_cache(maxsize=1)
def _sdk_importable() -> bool:
    try:
        importlib.import_module("anthropic")
        return True
    except Exception:
        return False


def _usable(cfg: LLMConfig) -> bool:
    if not cfg.api_key or cfg.disabled or not _sdk_importable():
        return False
    with _STATE_LOCK:
        return cfg.key_fingerprint not in _AUTH_FAILED


def is_available() -> bool:
    """True when an API key is configured, ``LLM_DISABLED != "1"`` and the key has not
    been rejected (401/403) earlier in this process."""
    try:
        return _usable(get_config())
    except Exception:  # pragma: no cover - configuration must never break /health
        logger.exception("llm: configuration error")
        return False


def unavailable_reason() -> str | None:
    """Why the assists are off, for the UI (``GET /api/meta``); ``None`` when available.

    ``no_key`` (no ``ANTHROPIC_API_KEY``), ``disabled_by_server`` (``LLM_DISABLED=1`` or
    the SDK is missing) or ``key_rejected`` (the API answered 401/403 earlier in this
    process). Pure bookkeeping: never calls the API.
    """
    try:
        cfg = get_config()
    except Exception:  # pragma: no cover - configuration must never break /meta
        logger.exception("llm: configuration error")
        return "disabled_by_server"
    if cfg.disabled:
        return "disabled_by_server"
    if not cfg.api_key:
        return "no_key"
    if not _sdk_importable():
        return "disabled_by_server"
    with _STATE_LOCK:
        if cfg.key_fingerprint in _AUTH_FAILED:
            return "key_rejected"
    return None


def reset_state() -> None:
    """Forget clients, budgets, auth failures and feature rejections (tests / key rotation)."""
    with _STATE_LOCK:
        _CLIENTS.clear()
        _BUDGETS.clear()
        _AUTH_FAILED.clear()
        for models in _REJECTED.values():
            models.clear()
        _DOTENV_CACHE.clear()
        _WARNED.clear()
    _app_config_module.cache_clear()
    _sdk_importable.cache_clear()


_WARNED: set[str] = set()


def _warn_once(key: str, msg: str, *args: Any) -> None:
    with _STATE_LOCK:
        if key in _WARNED:
            return
        _WARNED.add(key)
    logger.warning(msg, *args)


def _log_event(event: str, level: int = logging.INFO, **fields: Any) -> None:
    """One structured log line: ``llm.<event> k=v ...`` plus the same fields in ``extra``."""
    text = " ".join(f"{k}={v}" for k, v in fields.items() if v is not None)
    logger.log(level, "llm.%s %s", event, text, extra={"llm_event": event, "llm": fields})


# =============================================================================
# Per-document call budget
# =============================================================================


class CallBudget:
    """Thread-safe counter of API requests allowed for one document.

    ``limit < 0`` means unlimited; ``limit == 0`` allows cache hits only.
    """

    def __init__(self, key: str, limit: int) -> None:
        self.key = key
        self.limit = limit
        self._used = 0
        self._lock = threading.Lock()

    @property
    def used(self) -> int:
        return self._used

    @property
    def remaining(self) -> int | None:
        return None if self.limit < 0 else max(0, self.limit - self._used)

    def try_consume(self) -> bool:
        with self._lock:
            if 0 <= self.limit <= self._used:
                return False
            self._used += 1
            return True

    def refund(self) -> None:
        """Give back one unit (the request it was taken for was not sent)."""
        with self._lock:
            self._used = max(0, self._used - 1)

    def __repr__(self) -> str:
        return f"CallBudget(key={self.key!r}, used={self._used}, limit={self.limit})"


_BUDGETS: dict[str, CallBudget] = {}
_SCOPE: contextvars.ContextVar[CallBudget | None] = contextvars.ContextVar("llm_budget_scope", default=None)


@contextlib.contextmanager
def document_budget(document_id: str, max_calls: int | None = None) -> Iterator[CallBudget]:
    """Scope a fresh call budget around one document's analysis.

    ``with llm.document_budget(document_id): ...`` — every assist called in this context
    (same thread / asyncio task; use ``contextvars.copy_context()`` for worker threads)
    draws from it. Without a scope, budgets are keyed by the image's document directory.
    """
    limit = get_config().max_calls_per_doc if max_calls is None else max_calls
    budget = CallBudget(str(document_id), limit)
    token = _SCOPE.set(budget)
    try:
        yield budget
    finally:
        _SCOPE.reset(token)
        _log_event("budget", document=document_id, used=budget.used, limit=limit)


def _budget_for_key(key: str) -> CallBudget:
    with _STATE_LOCK:
        budget = _BUDGETS.get(key)
        if budget is None:
            budget = _BUDGETS[key] = CallBudget(key, get_config().max_calls_per_doc)
        return budget


def _document_key(image_path: PathLike) -> str:
    """``.../{document}/pages/page_000.png`` -> ``.../{document}``; else the image's folder."""
    path = Path(image_path).expanduser()
    try:
        path = path.resolve()
    except OSError:
        pass
    parent = path.parent
    if parent.name in ("pages", "cache", "crops", "llm") and parent.parent != parent:
        parent = parent.parent
    return str(parent)


def _current_budget(image_path: PathLike | None = None) -> CallBudget:
    scoped = _SCOPE.get()
    if scoped is not None:
        return scoped
    return _budget_for_key(_document_key(image_path) if image_path is not None else "_unscoped")


# =============================================================================
# Install-wide daily call cap (on disk, per UTC day)
# =============================================================================

_DAILY_LOCK = threading.Lock()


def _utc_day() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def _daily_path(cfg: LLMConfig, day: str) -> Path:
    return cfg.cache_dir / "usage" / f"calls_{day}.txt"


@contextlib.contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    """Advisory lock on ``path`` (shared by processes on POSIX; a no-op elsewhere)."""
    try:
        import fcntl  # noqa: PLC0415 - POSIX only
    except ImportError:  # pragma: no cover - Windows
        yield
        return
    with path.open("a+") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _read_daily(path: Path) -> int:
    try:
        return max(0, int(path.read_text(encoding="utf-8").strip() or 0))
    except FileNotFoundError:
        return 0
    except (OSError, ValueError, TypeError):
        logger.warning("llm: unreadable daily usage file %s; counting from 0", path.name)
        return 0


def daily_calls_used(cfg: LLMConfig | None = None) -> int:
    """API requests made today (UTC) by this install, as counted on disk."""
    cfg = cfg or get_config()
    with _DAILY_LOCK:
        return _read_daily(_daily_path(cfg, _utc_day()))


def _daily_try_consume(cfg: LLMConfig) -> bool:
    """Count one API request against ``LLM_MAX_CALLS_PER_DAY``; False when the cap is reached.

    A counter that cannot be written does not block the call (the per-document budget still
    applies); the failure is logged once.
    """
    limit = cfg.max_calls_per_day
    if limit < 0:
        return True
    day = _utc_day()
    path = _daily_path(cfg, day)
    with _DAILY_LOCK:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with _file_lock(path.parent / ".lock"):
                used = _read_daily(path)
                if used >= limit:
                    allowed = False
                else:
                    allowed = True
                    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".txt", dir=path.parent)
                    try:
                        with os.fdopen(fd, "w", encoding="utf-8") as fh:
                            fh.write(f"{used + 1}\n")
                        os.replace(tmp, path)
                    except BaseException:
                        with contextlib.suppress(OSError):
                            os.unlink(tmp)
                        raise
        except OSError:
            _warn_once(f"daily-io:{day}", "llm: could not update the daily call counter under %s", path.parent)
            return True
    if not allowed:
        _warn_once(f"daily:{day}", "llm: daily AI call cap reached (%d calls on %s UTC); assists are off until "
                   "tomorrow (LLM_MAX_CALLS_PER_DAY)", limit, day)
        _log_event("daily_cap", logging.WARNING, day=day, limit=limit)
    return allowed


# =============================================================================
# On-disk response cache
# =============================================================================


class _KeyedLocks:
    """One lock per active key (refcounted), so concurrent identical requests make one call."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, list[Any]] = {}

    @contextlib.contextmanager
    def hold(self, key: str) -> Iterator[None]:
        with self._guard:
            entry = self._locks.setdefault(key, [threading.Lock(), 0])
            entry[1] += 1
        entry[0].acquire()
        try:
            yield
        finally:
            entry[0].release()
            with self._guard:
                entry[1] -= 1
                if entry[1] == 0:
                    del self._locks[key]


_KEY_LOCKS = _KeyedLocks()


class _DiskCache:
    """``{root}/{key[:2]}/{key}.json`` files written atomically; corrupt entries are ignored."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, key: str) -> Path:
        return self.root / key[:2] / f"{key}.json"

    def get(self, key: str) -> dict[str, Any] | None:
        path = self._path(key)
        try:
            with path.open("r", encoding="utf-8") as fh:
                entry = json.load(fh)
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            logger.warning("llm: unreadable cache entry %s; ignoring", path.name)
            return None
        payload = entry.get("payload") if isinstance(entry, dict) else None
        return payload if isinstance(payload, dict) else None

    def put(self, key: str, payload: dict[str, Any], meta: Mapping[str, Any]) -> None:
        path = self._path(key)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=path.parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump({"version": CACHE_VERSION, "created": time.time(), **meta, "payload": payload}, fh)
                os.replace(tmp, path)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
                raise
        except OSError:
            logger.warning("llm: could not write cache entry under %s", self.root, exc_info=True)


# =============================================================================
# Image utilities
# =============================================================================


class LLMInputError(ValueError):
    """An input image could not be read or decoded."""


def _normalize_image(img: np.ndarray) -> np.ndarray:
    """uint8 gray or BGR; alpha composited onto white; near-gray colour collapsed to gray."""
    if img.dtype != np.uint8:
        if img.dtype == np.uint16:
            img = (img >> 8).astype(np.uint8)
        else:
            img = cv2.normalize(img.astype(np.float32), None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    if img.ndim == 3 and img.shape[2] == 4:
        alpha = img[:, :, 3:4].astype(np.float32) / 255.0
        img = (img[:, :, :3].astype(np.float32) * alpha + 255.0 * (1.0 - alpha)).astype(np.uint8)
    if img.ndim == 3 and img.shape[2] == 1:
        img = img[:, :, 0]
    if img.ndim == 3:
        sample = img[:: max(1, img.shape[0] // 256), :: max(1, img.shape[1] // 256)].astype(np.int16)
        if int(np.abs(sample - sample.mean(axis=2, keepdims=True)).max()) <= 6:
            img = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    if img.ndim not in (2, 3) or img.shape[0] < 2 or img.shape[1] < 2:
        raise LLMInputError(f"unsupported image shape {img.shape}")
    return np.ascontiguousarray(img)


def load_image(image_path: PathLike) -> np.ndarray:
    """Read a sheet image as uint8 gray (or BGR when it carries real colour)."""
    try:
        data = np.fromfile(str(image_path), dtype=np.uint8)
    except OSError as exc:
        raise LLMInputError(f"cannot read image {image_path}: {exc}") from exc
    return decode_image(data.tobytes())


def decode_image(data: bytes) -> np.ndarray:
    if not data:
        raise LLMInputError("empty image data")
    img = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    if img is None:
        raise LLMInputError("image data could not be decoded")
    return _normalize_image(img)


def render_pdf_page(pdf_path: PathLike, page_index: int, dpi: float = 150.0) -> np.ndarray:
    """Render one PDF page (display orientation) to a uint8 gray array."""
    from app.pipeline import pdf_engine

    with pdf_engine.PDF_LOCK, pdf_engine.PdfFile(str(pdf_path)) as doc:
        page = doc.load_page(page_index)
        try:
            return page.render(int(dpi), gray=True)
        finally:
            page.close()


def _fit(img: np.ndarray, max_px: int) -> np.ndarray:
    h, w = img.shape[:2]
    long_edge = max(h, w)
    if long_edge <= max_px:
        return img
    scale = max_px / long_edge
    size = (max(1, round(w * scale)), max(1, round(h * scale)))
    return cv2.resize(img, size, interpolation=cv2.INTER_AREA)


def _scale(img: np.ndarray, factor: float) -> np.ndarray:
    if abs(factor - 1.0) < 1e-3:
        return img
    h, w = img.shape[:2]
    size = (max(1, round(w * factor)), max(1, round(h * factor)))
    return cv2.resize(img, size, interpolation=cv2.INTER_AREA if factor < 1 else cv2.INTER_CUBIC)


def _encode(img: np.ndarray) -> tuple[bytes, str]:
    """PNG (lossless, best for linework); JPEG fallback if the PNG is too large."""
    ok, buf = cv2.imencode(".png", img, [cv2.IMWRITE_PNG_COMPRESSION, 6])
    if ok and len(buf) <= MAX_IMAGE_BYTES:
        return buf.tobytes(), "image/png"
    for quality in (90, 80, 65):
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
        if ok and len(buf) <= MAX_IMAGE_BYTES:
            return buf.tobytes(), "image/jpeg"
    raise LLMInputError("image too large to encode within the API limit")


@dataclass(frozen=True)
class _Image:
    """One encoded image plus the caption sent immediately before it."""

    data: bytes
    media_type: str
    caption: str = ""

    @classmethod
    def from_array(cls, img: np.ndarray, caption: str = "", max_px: int | None = None) -> _Image:
        if max_px is not None:
            img = _fit(img, max_px)
        data, media_type = _encode(img)
        return cls(data, media_type, caption)

    @functools.cached_property
    def b64(self) -> str:
        return base64.standard_b64encode(self.data).decode("ascii")


@dataclass(frozen=True)
class TitleBlockRegions:
    """Pixel boxes (x0, y0, x1, y1) of a detected right-hand / bottom title-block strip."""

    right: tuple[int, int, int, int] | None = None
    bottom: tuple[int, int, int, int] | None = None


def _ink_mask(img: np.ndarray, max_px: int = 1600) -> tuple[np.ndarray, float]:
    """Binary ink mask of a downscaled gray copy, plus the downscale factor used."""
    gray = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    small = _fit(gray, max_px)
    factor = small.shape[1] / gray.shape[1]
    return (small < 160).astype(np.uint8), factor


def find_title_block(img: np.ndarray) -> TitleBlockRegions:
    """Locate a vertical title-block strip (right edge) and/or a bottom strip.

    Title blocks are bounded by a drawing-frame line spanning most of the sheet. We keep
    only near-full-length straight lines (morphological opening with a 70%-long kernel)
    and take the one closest to the edge inside the outer 30% band, so long table rules of
    a legend or a wall on a plan are not mistaken for the frame.
    """
    mask, factor = _ink_mask(img)
    h, w = mask.shape
    H, W = img.shape[:2]
    right = bottom = None
    vertical = cv2.morphologyEx(mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(3, int(0.7 * h)))))
    cols = np.nonzero(vertical.sum(axis=0) >= 0.7 * h)[0]
    cols = cols[(cols >= 0.70 * w) & (cols <= 0.97 * w)]
    if cols.size:
        x = int(cols.max() / factor) - int(0.01 * W)
        right = (max(0, x), 0, W, H)
    horizontal = cv2.morphologyEx(mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(3, int(0.7 * w)), 1)))
    rows = np.nonzero(horizontal.sum(axis=1) >= 0.7 * w)[0]
    rows = rows[(rows >= 0.72 * h) & (rows <= 0.96 * h)]
    if rows.size:
        y = int(rows.max() / factor) - int(0.01 * H)
        bottom = (0, max(0, y), W, H)
    return TitleBlockRegions(right=right, bottom=bottom)


def _frame_free_ink(mask: np.ndarray) -> np.ndarray:
    """Ink inside the drawing frame, without the frame itself.

    The drawing frame and the title-block border are straight lines spanning most of the
    sheet: they bound the content but are not content, and keeping them makes every tile of a
    legend sheet whose legend fills only the right half half blank. Lines longer than 60% of
    the sheet are removed, and ink outside the outermost such lines near the edges (margin
    notes, plot stamps) is dropped. Returns ``mask`` unchanged when nothing would remain.
    """
    h, w = mask.shape
    vert = cv2.morphologyEx(mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(3, int(0.6 * h)))))
    horiz = cv2.morphologyEx(mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(3, int(0.6 * w)), 1)))
    lines = cv2.dilate(np.maximum(vert, horiz), np.ones((3, 3), np.uint8))
    ink = np.where(lines > 0, 0, mask).astype(np.uint8)
    vcols = np.nonzero(vert.any(axis=0))[0]
    hrows = np.nonzero(horiz.any(axis=1))[0]
    # Outermost long lines only: a legend box or schedule border can also span 60% of the
    # sheet near an edge, and the text inside it is content.
    left = int(vcols[vcols < 0.2 * w].min()) + 2 if (vcols < 0.2 * w).any() else 0
    right = int(vcols[vcols > 0.8 * w].max()) - 1 if (vcols > 0.8 * w).any() else w
    top = int(hrows[hrows < 0.2 * h].min()) + 2 if (hrows < 0.2 * h).any() else 0
    bottom = int(hrows[hrows > 0.8 * h].max()) - 1 if (hrows > 0.8 * h).any() else h
    ink[:, :left] = 0
    ink[:, max(left, right):] = 0
    ink[:top, :] = 0
    ink[max(top, bottom):, :] = 0
    return ink if int(ink.sum()) >= 50 else mask


def content_bbox(img: np.ndarray, exclude: TitleBlockRegions | None = None) -> tuple[int, int, int, int]:
    """Pixel bbox of the drawn content: white margins, the drawing frame, ink outside the
    frame and title-block strips (``exclude``) are trimmed."""
    H, W = img.shape[:2]
    x0, y0, x1, y1 = 0, 0, W, H
    if exclude is not None:
        if exclude.right is not None and exclude.right[0] > 0.5 * W:
            x1 = exclude.right[0]
        if exclude.bottom is not None and exclude.bottom[1] > 0.5 * H:
            y1 = exclude.bottom[1]
    mask, factor = _ink_mask(img[y0:y1, x0:x1])
    if mask.size == 0:
        return x0, y0, x1, y1
    mask = _frame_free_ink(mask)
    cols = np.nonzero(mask.sum(axis=0) >= 2)[0]
    rows = np.nonzero(mask.sum(axis=1) >= 2)[0]
    if cols.size == 0 or rows.size == 0:
        return x0, y0, x1, y1
    margin = int(0.01 * max(W, H))
    return (
        max(x0, x0 + int(cols[0] / factor) - margin),
        max(y0, y0 + int(rows[0] / factor) - margin),
        min(x1, x0 + int(math.ceil((cols[-1] + 1) / factor)) + margin),
        min(y1, y0 + int(math.ceil((rows[-1] + 1) / factor)) + margin),
    )


@dataclass(frozen=True)
class Tile:
    """A crop of the source image (pixel box) and the resize factor applied before sending."""

    index: int
    row: int
    col: int
    n_rows: int
    n_cols: int
    x0: int
    y0: int
    x1: int
    y1: int
    scale: float

    @property
    def count(self) -> int:
        return self.n_rows * self.n_cols

    def to_source(self, nx: float, ny: float) -> tuple[float, float]:
        """Tile-normalized (0..GRID) coordinates -> source-image pixels."""
        return self.x0 + nx / GRID * (self.x1 - self.x0), self.y0 + ny / GRID * (self.y1 - self.y0)


def _axis_count(length: float, tile: float, overlap: float) -> int:
    return 1 if length <= tile else math.ceil((length - overlap) / (tile - overlap))


def plan_tiles(
    region: tuple[int, int, int, int],
    tile_px: int = 1568,
    *,
    max_tiles: int = 6,
    min_scale: float = 1.0,
    overlap: float = TILE_OVERLAP,
) -> list[Tile]:
    """Cover ``region`` with the fewest overlapping tiles whose long edge is <= ``tile_px``.

    The image may be shrunk by a factor down to ``min_scale`` (readability floor) when that
    saves tiles; ``min_scale > 1`` upsamples it to that factor instead (small text). If
    ``max_tiles`` still cannot be met, it is shrunk further (legibility is then traded for
    coverage, and the caller's logs say so). The region is split evenly:
    tiles are only as large as needed and neighbours share exactly ``overlap * tile_px``
    (sent) pixels, so any entry narrower than the overlap is whole in at least one tile.
    """
    x0, y0, x1, y1 = region
    rw, rh = max(1, x1 - x0), max(1, y1 - y0)
    ov = overlap * tile_px
    min_scale = min(4.0, max(0.05, min_scale))
    if min_scale > 1.0:
        candidates = [min_scale]
    else:
        candidates = [1.0 - 0.05 * i for i in range(20) if 1.0 - 0.05 * i >= min_scale - 1e-9] + [min_scale]
    best: tuple[int, float] | None = None
    for s in candidates:
        n = _axis_count(rw * s, tile_px, ov) * _axis_count(rh * s, tile_px, ov)
        if best is None or n < best[0]:
            best = (n, s)
    assert best is not None
    n, s = best
    while n > max_tiles and s > 0.05:
        s *= 0.9
        n = _axis_count(rw * s, tile_px, ov) * _axis_count(rh * s, tile_px, ov)
    n_cols, n_rows = _axis_count(rw * s, tile_px, ov), _axis_count(rh * s, tile_px, ov)
    side, ov_src = tile_px / s, ov / s  # tile edge / overlap in source pixels
    tw = min(rw, side, (rw + (n_cols - 1) * ov_src) / n_cols)
    th = min(rh, side, (rh + (n_rows - 1) * ov_src) / n_rows)
    xs = np.linspace(x0, x1 - tw, n_cols) if n_cols > 1 else np.array([x0])
    ys = np.linspace(y0, y1 - th, n_rows) if n_rows > 1 else np.array([y0])
    tiles = []
    for r, ty in enumerate(ys):
        for c, tx in enumerate(xs):
            tx0, ty0 = int(round(tx)), int(round(ty))
            tiles.append(
                Tile(len(tiles), r, c, n_rows, n_cols, tx0, ty0, min(x1, int(round(tx0 + tw))), min(y1, int(round(ty0 + th))), s)
            )
    return tiles


def _tile_image(img: np.ndarray, tile: Tile, tile_px: int) -> np.ndarray:
    crop = img[tile.y0 : tile.y1, tile.x0 : tile.x1]
    return _fit(_scale(crop, tile.scale), tile_px)


def _tile_caption(tile: Tile, region: tuple[int, int, int, int], what: str) -> str:
    rx0, ry0, rx1, ry1 = region
    rw, rh = max(1, rx1 - rx0), max(1, ry1 - ry0)
    if tile.count == 1:
        return f"The image shows the whole {what}."
    return (
        f"The image is tile {tile.index + 1} of {tile.count} (row {tile.row + 1} of {tile.n_rows}, column "
        f"{tile.col + 1} of {tile.n_cols}) of the {what}, covering x {100 * (tile.x0 - rx0) / rw:.0f}-"
        f"{100 * (tile.x1 - rx0) / rw:.0f}% and y {100 * (tile.y0 - ry0) / rh:.0f}-{100 * (tile.y1 - ry0) / rh:.0f}%. "
        "Neighbouring tiles overlap this one, so skip any entry that is cut off by the image edge."
    )


def _px_per_pt(img: np.ndarray, page_size: tuple[float, float] | None, dpi: float | None, cfg: LLMConfig) -> float:
    if page_size and page_size[0] > 0:
        return img.shape[1] / float(page_size[0])
    return (dpi if dpi and dpi > 0 else cfg.render_dpi) / 72.0


def _analysis_tiles(
    img: np.ndarray,
    cfg: LLMConfig,
    px_per_pt: float,
    *,
    min_dpi: float,
    max_tiles: int | None = None,
    overlap: float = TILE_OVERLAP,
    max_upscale: float = 1.0,
) -> tuple[tuple[int, int, int, int], list[Tile]]:
    """Content region of a sheet (title block excluded) and its tile plan.

    ``min_dpi`` is the effective resolution to keep (shrink no further than that); with
    ``max_upscale > 1`` a lower-resolution image is upsampled towards it.
    """
    region = content_bbox(img, find_title_block(img))
    image_dpi = px_per_pt * 72.0
    min_scale = min(max(1.0, max_upscale), min_dpi / image_dpi) if image_dpi > 0 else 1.0
    tiles = plan_tiles(region, cfg.tile_max_px, max_tiles=max_tiles or cfg.max_tiles, min_scale=min_scale, overlap=overlap)
    floor = min(min_dpi, MIN_READABLE_DPI)
    if tiles and tiles[0].scale * image_dpi < floor * 0.95 and tiles[0].scale < min_scale * 0.95:
        # max_tiles forced a shrink below the readability floor
        _log_event("tiling", logging.WARNING, note="sheet too large for tile budget; small text may be unreadable",
                   effective_dpi=round(tiles[0].scale * image_dpi), tiles=len(tiles))
    return region, tiles


def _page_index_from_path(image_path: PathLike) -> int | None:
    m = re.search(r"page[_-]?(\d+)", Path(image_path).stem, re.IGNORECASE)
    return int(m.group(1)) if m else None


# =============================================================================
# Normalization helpers (everything the model says is validated here)
# =============================================================================

_UNICODE_FRACTIONS = {"½": " 1/2", "¼": " 1/4", "¾": " 3/4", "⅛": " 1/8", "⅜": " 3/8", "⅝": " 5/8", "⅞": " 7/8"}
_FRACTION_RE = re.compile(r"(?:(\d+)(?:\s*-\s*|\s+))?(\d+)\s*/\s*(\d+)")
_DECIMAL_RE = re.compile(r"\d+(?:\.\d+)?|\.\d+")


def parse_size_in(value: Any) -> float | None:
    """'1-1/2"', '1 1/2', '1½', '3/4', '0.75', 2 -> nominal inches snapped to NOMINAL_SIZES."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        raw = float(value)
    else:
        text = str(value).strip().upper()
        for k, v in _UNICODE_FRACTIONS.items():
            text = text.replace(k, v)
        text = re.sub(r"(\"|''|”|″|INCHES|INCH|IN\.?|Ø|DIA\.?|NPS|NOMINAL)", " ", text).strip()
        text = re.sub(r"\s+", " ", text)
        if not text:
            return None
        if m := _FRACTION_RE.fullmatch(text):
            whole, num, den = m.groups()
            if int(den) == 0:
                return None
            raw = (int(whole) if whole else 0) + int(num) / int(den)
        elif _DECIMAL_RE.fullmatch(text):
            raw = float(text)
        else:
            return None
    if not math.isfinite(raw) or raw <= 0:
        return None
    nearest = min(NOMINAL_SIZES, key=lambda s: abs(s - raw))
    return nearest if abs(nearest - raw) <= 0.01 + 0.02 * nearest else None


def normalize_system(value: Any, aliases: Mapping[str, str] | None = None) -> str | None:
    """Canonical system code for a code / abbreviation / name, or None (never 'UNKNOWN')."""
    if value is None:
        return None
    token = re.sub(r"\s+", " ", str(value).upper().replace(".", " ")).strip()
    if not token:
        return None
    for candidate in (token, token.replace(" ", "")):
        if candidate in SYSTEMS and candidate != "UNKNOWN":
            return candidate
        if aliases and candidate in aliases and aliases[candidate] in SYSTEMS and aliases[candidate] != "UNKNOWN":
            return aliases[candidate]
        if candidate in ALIAS_TO_SYSTEM:
            return ALIAS_TO_SYSTEM[candidate]
    return None


# Ordered: more specific phrases first ("FLOOR SINK" before "SINK", "MIXING VALVE" before "VALVE").
_FIXTURE_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("WATER CLOSET", "water_closet"), ("TOILET", "water_closet"), ("URINAL", "urinal"),
    ("LAVATORY", "lavatory"), ("MOP", "mop_sink"), ("JANITOR", "mop_sink"), ("SERVICE SINK", "mop_sink"),
    ("FLOOR SINK", "floor_sink"), ("FLOOR DRAIN", "floor_drain"), ("CLEANOUT", "cleanout"),
    ("CLEAN OUT", "cleanout"), ("WATER COOLER", "drinking_fountain"), ("DRINKING FOUNTAIN", "drinking_fountain"),
    ("BOTTLE FILL", "drinking_fountain"), ("SHOWER", "shower"), ("BATHTUB", "bathtub"), ("BATH TUB", "bathtub"),
    ("WATER HEATER", "water_heater"), ("EXPANSION TANK", "expansion_tank"), ("HOSE BIBB", "hose_bibb"),
    ("WALL HYDRANT", "hose_bibb"), ("ROOF DRAIN", "roof_drain"), ("OVERFLOW DRAIN", "roof_drain"),
    ("TRAP PRIMER", "trap_primer"), ("HAMMER ARREST", "arrester"), ("SHOCK ARREST", "arrester"),
    ("BACKFLOW", "backflow_preventer"), ("DOUBLE CHECK", "backflow_preventer"),
    ("REDUCED PRESSURE", "backflow_preventer"), ("MIXING VALVE", "mixing_valve"), ("RECIRC", "pump"),
    ("PUMP", "pump"), ("CIRCULATOR", "pump"), ("HUMIDIFIER", "humidifier"), ("SINK", "sink"),
)
_AMBIGUOUS_TAGS = frozenset({"P", "S", "V", "L", "U", "SS"})  # 'P-1' is usually "plumbing fixture 1"


def infer_fixture_type(tag: str | None, description: str | None = None, proposed: str | None = None) -> str:
    """Best FIXTURE_TYPES code from (validated model proposal, description keywords, tag).

    The schedule or legend description outranks the model: when its keywords name fixture types and
    the proposal is none of them, the first keyword's type wins (a model may type WHA as an arrester
    from the tag alone while the schedule calls it a WALL HYDRANT). A proposal that one of the
    keywords agrees with stands ("FLOOR SINK WITH TRAP PRIMER" proposed as floor_sink).
    """
    desc = (description or "").upper()
    named = [code for phrase, code in _FIXTURE_KEYWORDS if phrase in desc]
    if proposed in FIXTURE_TYPES and proposed != "other" and (not named or proposed in named):
        return str(proposed)
    if named:
        return named[0]
    base = re.split(r"[-\s(]", (tag or "").upper().strip(), maxsplit=1)[0].rstrip(".0123456789")
    if base and base not in _AMBIGUOUS_TAGS and base in TAG_TO_FIXTURE:
        return TAG_TO_FIXTURE[base]
    return "other"


def _discipline_from_sheet_number(number: str) -> str | None:
    m = re.match(r"([A-Z]{1,4})\s*[-.]?\s*\d", number.upper())
    if not m:
        return None
    prefix = m.group(1)
    table = {
        "P": "plumbing", "PL": "plumbing", "M": "mechanical", "H": "mechanical", "HVAC": "mechanical",
        "MP": "mep", "MEP": "mep", "PM": "mep", "E": "electrical", "FP": "fire", "F": "fire", "FA": "fire",
        "A": "architectural", "AD": "architectural", "ID": "architectural", "C": "civil", "L": "civil",
        "S": "structural", "T": "other", "G": "other", "CS": "other",
    }
    return table.get(prefix)


def _clean_text(value: Any, max_len: int = 200, upper: bool = False) -> str | None:
    if value is None or isinstance(value, (dict, list)):
        return None
    text = re.sub(r"\s+", " ", "".join(ch for ch in str(value) if ch.isprintable())).strip()
    if not text or text.lower() in ("null", "none", "n/a", "-", "--", "—"):
        return None
    text = text[:max_len].rstrip()
    return text.upper() if upper else text


def _clamp01(value: Any, default: float = 0.5) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    return min(1.0, max(0.0, v)) if math.isfinite(v) else default


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _grid_box(value: Any) -> tuple[float, float, float, float] | None:
    """Validate a {x0,y0,x1,y1} box on the 0..GRID grid (order fixed, clipped)."""
    if not isinstance(value, dict):
        return None
    try:
        x0, y0, x1, y1 = (float(value[k]) for k in ("x0", "y0", "x1", "y1"))
    except (KeyError, TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
        return None
    x0, x1 = sorted((min(GRID, max(0.0, x0)), min(GRID, max(0.0, x1))))
    y0, y1 = sorted((min(GRID, max(0.0, y0)), min(GRID, max(0.0, y1))))
    return x0, y0, x1, y1


def _grid_point(x: Any, y: Any) -> tuple[float, float] | None:
    try:
        fx, fy = float(x), float(y)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(fx) and math.isfinite(fy)):
        return None
    return min(GRID, max(0.0, fx)), min(GRID, max(0.0, fy))


_ABBR_RE = re.compile(r"^[A-Z0-9][A-Z0-9/&.\-]{0,11}$")


# =============================================================================
# Prompts and response schemas
# =============================================================================


def _system_prompt() -> str:
    systems = "\n".join(
        f"  {s.code:<5} {s.name}: {', '.join(s.aliases)}" for s in SYSTEMS.values() if s.code != "UNKNOWN"
    )
    fixtures = "\n".join(
        f"  {f.code:<19} {f.name}" + (f" (tags {', '.join(f.tags)})" if f.tags else "") for f in FIXTURE_TYPES.values()
    )
    return f"""You are a senior plumbing and mechanical estimator reading US construction drawings for a material quantity takeoff of piping. You read drawing images precisely and report only what is printed on the sheet.

Drawing conventions you know:
- Pipe labels are written inline beside or breaking a pipe: nominal size in inches, then a system abbreviation, e.g. 2"V, 3"W, 4"S, 1 1/4"CD, 1/2"CW, 3/4"HW, 1/2"HWR, 1/2"T (trap primer), 3/4"CW/HW (two pipes), 2" V, 4" SAN, 1-1/2", 1½". The inch mark may be missing or drawn as two apostrophes.
- (E) or EXIST before a label means existing pipe (not purchased); (N) means new. Gas labels may carry a load, e.g. (E)1"G (84.5 CFH); condensate may carry tonnage, e.g. 3/4"CD (7.5 TON).
- Piping system codes and the label abbreviations that map to them:
{systems}
  W and S both mean sanitary waste; T / TP (trap primer) is cold water; CWS/CWR are condenser water, never domestic CW.
- Fixture and equipment tags appear in ovals, circles or hexagons (WC, LV, FD, WCO, EWC, JS, SINK, WH, ET, HU, RP, TS, TMV, DCV); numbered variants such as WC-1 or P-1 refer to schedule rows. WHA usually means a water hammer arrester (fixture type "arrester") but is a wall hydrant on some sets: type it from the schedule or legend description ("arrester" for a water hammer or shock arrester, "hose_bibb" for a wall hydrant) and use "other" when there is no description. TS (time switch) and RTU / AHU / EF (HVAC equipment) tags are not plumbing fixtures: use fixture type "other" for them. RP may be a reduced-pressure backflow preventer or a recirculation pump; let the fixture schedule decide. Fixture type codes:
{fixtures}
- Vent piping is usually dashed; water and waste piping solid and heavier; architectural background thin and light. Keyed-note numbers in circles or hexagons, revision clouds, delta triangles, grid bubbles and room tags are not pipes or fixtures.
- Sheets carry plan views with a scale such as 1/4" = 1'-0" and isometric riser diagrams marked SCALE: NONE or NTS.
- Sheet numbers: P = plumbing, M = mechanical/HVAC, MP or MEP = combined mechanical + plumbing, E = electrical, A = architectural, FP = fire protection, C = civil, S = structural, T / G / CS = title, cover or general.

Rules:
- Report only what you can actually read. Never guess a size, tag, sheet number or value you cannot read; use null or leave the entry out.
- Copy tags, sheet numbers and abbreviations exactly as printed, in upper case.
- Use only the codes allowed by the response schema.
- Coordinates, when asked for, are on a 0-1000 grid over the image you are given: x to the right, y down, (0,0) top-left."""


SYSTEM_PROMPT = _system_prompt()

CLASSIFY_SHEET_PROMPT = """Identify this drawing sheet from its title block.

1. sheet_number: the sheet number exactly as printed in the title block's SHEET NO. / SHEET field (e.g. P1.0A, P-101, M2.01, MP1.0). Not the project or job number, not a detail or view number, not a revision number.
2. title: the sheet title from the title block (e.g. "PLUMBING PLAN", "PLUMBING SCHEDULES AND DETAILS"), upper case, without the project name or address.
3. discipline: from the sheet-number prefix and title (plumbing, mechanical, mep for combined mechanical/plumbing sheets, architectural, electrical, fire, civil, structural, other, unknown).
4. sheet_type: the dominant content of the drawing area:
   plan = floor/roof/site plan at a measured scale; enlarged_plan = enlarged or partial plans (may also include small risers); riser = isometric riser / piping diagrams; detail = installation details; schedule = equipment or fixture schedules (schedules mixed with details count as schedule when the schedules dominate); legend = symbol / abbreviation / line-type legends; specs = specifications, notes or compliance forms; cover = cover or title sheet; other = anything else.
5. confidence: 0-1, how sure you are of the sheet number and type together.
6. evidence: a few words on where you read the number and what the drawing area contains."""

READ_LEGEND_PROMPT = """This sheet contains symbol / line-type / abbreviation legends for mechanical and plumbing drawings. Extract every entry a piping estimator needs, working section by section; a missing entry is worse than a long answer.

- line_types: EVERY row of the piping line-type legend visible in the image (a drawn line sample with its meaning, e.g. a dashed line "VENT", a line broken by "CW" = "DOMESTIC COLD WATER"), including hydronic, gas, refrigerant and condensate lines. system = the piping system code, or null when none of the codes fits the service (e.g. steam, medical gases, fuel oil, compressed air, fire protection, demolition / existing-piping line styles); abbreviation = the letters drawn inside the line sample, if any; dashed = whether the sample is dashed; bbox = the sample line's box on the 0-1000 grid of this image. Skip ductwork and electrical line types.
- abbreviations: only abbreviations relevant to piping takeoff: piping system / service tokens (also those drawn inside line samples), plumbing fixture and equipment tags (WC, LV, FD, WCO, WH, ...), pipe materials, and status words such as (E), EXIST, ETR. Give abbr exactly as printed and meaning as printed. system = the piping system code when the abbreviation is used as a pipe-label system token (e.g. CW -> CW, V -> VENT, W -> SAN, G -> GAS, CD -> CD), else null. Skip general, electrical, HVAC air-side and architectural abbreviations (AMPERES, AHU, CFM, GFCI, GYP, ...).
- symbols: each plumbing / piping symbol entry (fixtures, drains, cleanouts, valves, devices, specialties, fittings). label = its description as printed; fixture_type = the fixture type code when it is a plumbing fixture or plumbing equipment, else null; abbreviation = the tag or letters shown with it, if any; bbox = the symbol graphic's box on the 0-1000 grid. Skip HVAC air-side symbols (diffusers, dampers, thermostats, duct fittings).
Return empty lists for sections with nothing visible."""

READ_SCHEDULE_PROMPT = """Extract plumbing fixture and equipment schedule rows visible in this image.

Read: fixture connection / branch connection schedules, plumbing fixture schedules, fixture specification lists keyed by a tag (e.g. "WC  FLOOR-MOUNTED WATER CLOSET ..."), and plumbing equipment schedules (water heater WH, expansion tank ET, recirculation pump RP, mixing valve, backflow preventer, humidifier, ...). Ignore HVAC air-side equipment (rooftop units, fans, grilles, diffusers), responsibility matrices and general notes.

For each row:
- tag: the mark / designation exactly as printed (WC, WC-1, P-1, EWC, WH-1, RP...). When the schedule's first column is a description such as "EWC - ELECTRIC WATER COOLER", the tag is the code before the dash.
- fixture_type: the fixture type code.
- description: short description as printed (max ~12 words).
- schedule: the title of the schedule the row came from.
- connections: one entry per pipe connection column that holds a size: system code for the column (WASTE / SOIL / SAN -> SAN, VENT -> VENT, CW / COLD WATER -> CW, HW / HOT WATER -> HW, HWR / RECIRC -> HWR, GAS -> GAS, CONDENSATE -> CD, TRAP PRIMER -> CW, INDIRECT DRAIN -> ID) and the size exactly as written (e.g. 1-1/4", 1/2"). Skip blank, "-" or "N/A" cells. For equipment with a single "connection size" column, use the system the equipment serves (e.g. recirculation pump -> HWR).
If the same tag appears in several schedules, return one row per schedule; they are merged later."""

CLASSIFY_SYMBOLS_PROMPT = """Each numbered image above is a crop of one symbol from a plumbing / mechanical drawing. For each crop classify the symbol at its centre (ignore neighbouring symbols, tags and text cut off at the edges) and pick the single best matching candidate, or null if none fits or the crop is unreadable.

Candidates:
{candidates}

Return one answer per symbol number (1 to {n}) with your confidence 0-1."""

REVIEW_LABELS_PROMPT = """The image is a crop of a plumbing drawing. Red numbered boxes mark text that an automatic parser read as pipe labels. Check each numbered box against what is actually printed there.

{labels}

For each box return: text = the label exactly as printed; size = the nominal size as written (e.g. 1-1/2") or null if there is none; system = the system code of its abbreviation or null if there is none; existing = true if marked (E)/EXIST; verdict = confirmed (parser reading is right), corrected (size, system or existing differ from the parser reading), not_a_label (it is not a pipe label: keyed note, dimension, room number, equipment tag...), or unreadable; confidence 0-1."""

DESCRIBE_SHEET_PROMPT = """List the pipe labels and fixture / equipment tags printed in this image of a plumbing drawing.

- pipe_labels: every pipe size/system annotation (e.g. 2"V, (E)4"S, 1/2"HWR, 3/4"CW/HW). text exactly as printed; size as written or null; system code or null; existing true for (E)/EXIST; x, y = the label's centre on the 0-1000 grid of this image.
- fixture_tags: every fixture / equipment tag in an oval, circle or hexagon (WC, LV, FD, WCO, EWC, JS, WH, ET...). tag exactly as printed; fixture_type code or null; x, y = centre on the 0-1000 grid.
Skip the title block, general notes, keyed-note text, schedules and legends."""


def _nullable(schema: dict[str, Any]) -> dict[str, Any]:
    return {"anyOf": [schema, {"type": "null"}]}


def _obj(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


_STR = {"type": "string"}
_NUM = {"type": "number"}
_SYSTEM_ENUM = {"type": "string", "enum": list(SYSTEM_CODES)}
_FIXTURE_ENUM = {"type": "string", "enum": list(FIXTURE_CODES)}
_GRID_BOX = _obj({"x0": _NUM, "y0": _NUM, "x1": _NUM, "y1": _NUM})

SHEET_SCHEMA = _obj(
    {
        "sheet_number": _nullable(_STR),
        "title": _nullable(_STR),
        "discipline": {"type": "string", "enum": list(DISCIPLINES)},
        "sheet_type": {"type": "string", "enum": list(SHEET_TYPES)},
        "confidence": _NUM,
        "evidence": _STR,
    }
)

LEGEND_SCHEMA = _obj(  # line types first: generation follows schema order, most important first
    {
        "line_types": {
            "type": "array",
            "items": _obj(
                {
                    "label": _STR,
                    "system": _nullable(_SYSTEM_ENUM),  # null: no code fits (steam, med gas...); dropped
                    "abbreviation": _nullable(_STR),
                    "dashed": {"type": "boolean"},
                    "bbox": _nullable(_GRID_BOX),
                }
            ),
        },
        "abbreviations": {"type": "array", "items": _obj({"abbr": _STR, "meaning": _STR, "system": _nullable(_SYSTEM_ENUM)})},
        "symbols": {
            "type": "array",
            "items": _obj(
                {
                    "label": _STR,
                    "fixture_type": _nullable(_FIXTURE_ENUM),
                    "abbreviation": _nullable(_STR),
                    "bbox": _nullable(_GRID_BOX),
                }
            ),
        },
    }
)

SCHEDULE_SCHEMA = _obj(
    {
        "rows": {
            "type": "array",
            "items": _obj(
                {
                    "tag": _STR,
                    "fixture_type": _FIXTURE_ENUM,
                    "description": _STR,
                    "schedule": _STR,
                    "connections": {"type": "array", "items": _obj({"system": _SYSTEM_ENUM, "size": _STR})},
                }
            ),
        }
    }
)

REVIEW_SCHEMA = _obj(
    {
        "results": {
            "type": "array",
            "items": _obj(
                {
                    "index": {"type": "integer"},
                    "text": _STR,
                    "size": _nullable(_STR),
                    "system": _nullable(_SYSTEM_ENUM),
                    "existing": {"type": "boolean"},
                    "verdict": {"type": "string", "enum": ["confirmed", "corrected", "not_a_label", "unreadable"]},
                    "confidence": _NUM,
                }
            ),
        }
    }
)

DESCRIBE_SCHEMA = _obj(
    {
        "pipe_labels": {
            "type": "array",
            "items": _obj(
                {
                    "text": _STR,
                    "size": _nullable(_STR),
                    "system": _nullable(_SYSTEM_ENUM),
                    "existing": {"type": "boolean"},
                    "x": _NUM,
                    "y": _NUM,
                }
            ),
        },
        "fixture_tags": {
            "type": "array",
            "items": _obj({"tag": _STR, "fixture_type": _nullable(_FIXTURE_ENUM), "x": _NUM, "y": _NUM}),
        },
    }
)


def _symbols_schema(candidates: Sequence[str]) -> dict[str, Any]:
    return _obj(
        {
            "answers": {
                "type": "array",
                "items": _obj(
                    {
                        "index": {"type": "integer"},
                        "choice": _nullable({"type": "string", "enum": list(candidates)}),
                        "confidence": _NUM,
                    }
                ),
            }
        }
    )


# =============================================================================
# Request engine: cache -> budget -> API (retries, degradation) -> JSON
# =============================================================================


@dataclass(frozen=True)
class _Request:
    task: str
    prompt: str
    images: Sequence[_Image]
    schema: dict[str, Any]
    max_tokens: int
    tag: str = ""  # free-form context for logs, e.g. "tile 2/4"


_CLIENTS: dict[tuple[str, float], Any] = {}


def _create_client(cfg: LLMConfig) -> Any:
    """Build the SDK client. SDK retries are off: ``_execute`` retries explicitly."""
    import anthropic

    return anthropic.Anthropic(api_key=cfg.api_key, timeout=cfg.timeout_s, max_retries=0)


def _client(cfg: LLMConfig) -> Any:
    key = (cfg.key_fingerprint, cfg.timeout_s)
    with _STATE_LOCK:
        client = _CLIENTS.get(key)
        if client is None:
            client = _CLIENTS[key] = _create_client(cfg)
        return client


def _sleep(seconds: float) -> None:  # indirection so tests can skip real waiting
    time.sleep(seconds)


def _cache_key(model: str, effort: str | None, req: _Request) -> str:
    h = hashlib.sha256()
    for part in (CACHE_VERSION, model, effort or "", req.task, SYSTEM_PROMPT, req.prompt, json.dumps(req.schema, sort_keys=True)):
        h.update(part.encode("utf-8"))
        h.update(b"\x00")
    for image in req.images:
        h.update(image.caption.encode("utf-8"))
        h.update(image.media_type.encode("ascii"))
        h.update(len(image.data).to_bytes(8, "big"))
        h.update(image.data)
    return h.hexdigest()


def _build_params(model: str, req: _Request, *, effort: str | None, use_format: bool, max_tokens: int) -> dict[str, Any]:
    content: list[dict[str, Any]] = []
    for image in req.images:
        if image.caption:
            content.append({"type": "text", "text": image.caption})
        content.append({"type": "image", "source": {"type": "base64", "media_type": image.media_type, "data": image.b64}})
    prompt = req.prompt
    if not use_format:
        prompt += (
            "\n\nRespond with one JSON object only (no prose, no code fences) that matches this JSON schema:\n"
            + json.dumps(req.schema)
        )
    content.append({"type": "text", "text": prompt})
    params: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "system": [{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": content}],
    }
    output_config: dict[str, Any] = {}
    if effort:
        output_config["effort"] = effort
    if use_format:
        output_config["format"] = {"type": "json_schema", "schema": req.schema}
    if output_config:
        params["output_config"] = output_config
    return params


def _create_message(client: Any, params: dict[str, Any], use_fallbacks: bool) -> Any:
    if use_fallbacks:
        return client.beta.messages.create(**params, betas=[FALLBACK_BETA], fallbacks="default")
    return client.messages.create(**params)


def _retry_after_seconds(exc: BaseException) -> float | None:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    try:
        if (ms := headers.get("retry-after-ms")) is not None:
            return float(ms) / 1000.0
        if (s := headers.get("retry-after")) is not None:
            return float(s)
    except (TypeError, ValueError):
        return None
    return None


def _classify_error(exc: BaseException) -> str:
    """'retry' | 'auth' | 'bad_request' | 'fatal'."""
    try:
        import anthropic
    except Exception:  # pragma: no cover
        return "fatal"

    def classes(*names: str) -> tuple[type[BaseException], ...]:
        return tuple(c for n in names if isinstance(c := getattr(anthropic, n, None), type))

    if isinstance(exc, classes("AuthenticationError", "PermissionDeniedError")):
        return "auth"
    if isinstance(exc, classes("BadRequestError")):
        return "bad_request"
    if isinstance(exc, classes("RateLimitError", "OverloadedError", "InternalServerError", "ServiceUnavailableError", "DeadlineExceededError")):
        return "retry"
    if isinstance(exc, classes("APIStatusError")):
        status = int(getattr(exc, "status_code", 0) or 0)
        return "retry" if status in (408, 409, 429) or status >= 500 else "fatal"
    if isinstance(exc, classes("APIConnectionError")):  # includes APITimeoutError
        return "retry"
    return "fatal"


def _error_text(exc: BaseException) -> str:
    parts = [str(getattr(exc, "message", "") or exc)]
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict) and err.get("message"):
            parts.append(str(err["message"]))
    return " ".join(parts)[:400]


def _backoff_delay(attempt: int, retry_after: float | None, cfg: LLMConfig) -> float:
    if retry_after is not None and retry_after >= 0:
        return min(cfg.backoff_max_s, retry_after) + random.uniform(0, 0.25)
    return min(cfg.backoff_max_s, cfg.backoff_base_s * (2**attempt)) * random.uniform(0.75, 1.25)


def _response_text(resp: Any) -> tuple[str, str | None]:
    """Text of the final answer (blocks after the last fallback switch) and stop_reason."""
    parts: list[str] = []
    for block in getattr(resp, "content", None) or []:
        btype = getattr(block, "type", None)
        if btype == "fallback":
            parts = []
        elif btype == "text":
            parts.append(str(getattr(block, "text", "") or ""))
    return "".join(parts), getattr(resp, "stop_reason", None)


def _parse_json_object(text: str) -> dict[str, Any] | None:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text)
    try:
        value = json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            value = json.loads(text[start : end + 1])
        except ValueError:
            return None
    return value if isinstance(value, dict) else None


def _usage_fields(resp: Any) -> dict[str, Any]:
    usage = getattr(resp, "usage", None)
    fields = {
        k: getattr(usage, k, None)
        for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    }
    fields["request_id"] = getattr(resp, "_request_id", None)
    fields["served_by"] = getattr(resp, "model", None)
    return {k: v for k, v in fields.items() if isinstance(v, (int, str))}


def _execute(cfg: LLMConfig, req: _Request, model: str, effort: str | None) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """One logical request to ``model`` with retries and feature degradation. Never raises.

    Returns ``(payload, meta)``; on failure ``payload`` is None and ``meta["failure"]`` is
    one of ``auth`` / ``error`` / ``refusal`` / ``bad_json``.
    """
    client = _client(cfg)
    with _STATE_LOCK:
        use_fallbacks = cfg.fallbacks and model in FALLBACK_MODELS and model not in _REJECTED["fallbacks"]
        use_effort = effort is not None and model not in _REJECTED["effort"]
        use_format = model not in _REJECTED["format"]
    max_tokens, bumped, attempt, degraded = req.max_tokens, False, 0, 0
    started = time.monotonic()
    while True:
        params = _build_params(model, req, effort=effort if use_effort else None, use_format=use_format, max_tokens=max_tokens)
        try:
            resp = _create_message(client, params, use_fallbacks)
        except Exception as exc:  # noqa: BLE001 - classified below, never propagated
            kind = _classify_error(exc)
            status = getattr(exc, "status_code", None)
            if kind == "retry" and attempt < cfg.max_retries:
                delay = _backoff_delay(attempt, _retry_after_seconds(exc), cfg)
                attempt += 1
                _log_event("retry", logging.WARNING, task=req.task, tag=req.tag or None, model=model, attempt=attempt,
                           error=type(exc).__name__, status=status, delay_s=round(delay, 2))
                _sleep(delay)
                continue
            msg = _error_text(exc).lower()
            if kind == "bad_request" and degraded < 3:
                feature = None
                if use_fallbacks and "fallback" in msg:
                    use_fallbacks, feature = False, "fallbacks"
                elif use_effort and "effort" in msg:
                    use_effort, feature = False, "effort"
                elif use_format and any(t in msg for t in ("output_config", "json_schema", "schema", "structured output")):
                    use_format, feature = False, "format"
                if feature is not None:
                    degraded += 1
                    with _STATE_LOCK:
                        _REJECTED[feature].add(model)
                    _log_event("degrade", logging.WARNING, task=req.task, model=model, dropped=feature)
                    continue
            if kind == "auth":
                with _STATE_LOCK:
                    _AUTH_FAILED.add(cfg.key_fingerprint)
                _log_event("auth_failed", logging.ERROR, task=req.task, status=status,
                           note="API key rejected; LLM assists disabled for this process")
                return None, {"failure": "auth"}
            _log_event("error", logging.ERROR, task=req.task, tag=req.tag or None, model=model, error=type(exc).__name__,
                       status=status, attempts=attempt + 1, detail=_error_text(exc)[:200])
            return None, {"failure": "error"}
        text, stop = _response_text(resp)
        usage = _usage_fields(resp)
        _log_event("call", task=req.task, tag=req.tag or None, model=model, effort=effort if use_effort else None,
                   stop=stop, ms=round(1000 * (time.monotonic() - started)), attempts=attempt + 1, **usage)
        if stop == "refusal":
            details = getattr(resp, "stop_details", None)
            _log_event("refusal", logging.WARNING, task=req.task, model=model, category=getattr(details, "category", None))
            return None, {"failure": "refusal"}
        payload = _parse_json_object(text)
        if payload is None:
            if stop == "max_tokens" and not bumped:
                max_tokens, bumped = min(max_tokens * 2, 32_000), True
                continue
            _log_event("bad_json", logging.WARNING, task=req.task, tag=req.tag or None, model=model, stop=stop, chars=len(text))
            return None, {"failure": "bad_json"}
        return payload, {"model": model, "task": req.task, "effort": effort if use_effort else None, "usage": usage}


@dataclass(frozen=True)
class _Answer:
    """A validated-enough JSON answer and the model / effort that produced it."""

    payload: dict[str, Any]
    model: str
    effort: str | None
    escalated: bool = False


#: Task check: payload -> None when acceptable, else a short reason to escalate.
Check = Callable[[Mapping[str, Any], LLMConfig], "str | None"]


def _attempt(cfg: LLMConfig, req: _Request, model: str, effort: str | None, budget: CallBudget) -> tuple[dict[str, Any] | None, str | None]:
    """Cache -> budget -> API for one model. Returns ``(payload, failure)``."""
    key = _cache_key(model, effort, req)
    cache = _DiskCache(cfg.cache_dir) if cfg.cache_enabled else None
    with _KEY_LOCKS.hold(key):
        if cache is not None and (hit := cache.get(key)) is not None:
            _log_event("cache_hit", logging.DEBUG, task=req.task, tag=req.tag or None, model=model, key=key[:12])
            return hit, None
        if not budget.try_consume():
            _warn_once(f"budget:{budget.key}", "llm: call budget exhausted for %s (%d calls); skipping further assists",
                       budget.key, budget.limit)
            return None, "budget"
        if not _daily_try_consume(cfg):
            budget.refund()  # nothing was sent for this document
            return None, "budget"
        payload, meta = _execute(cfg, req, model, effort)
        if payload is None:
            return None, str(meta.get("failure") or "error")
        if cache is not None:
            cache.put(key, payload, meta)
        return payload, None


def _run(req: _Request, budget: CallBudget, check: Check | None = None) -> _Answer | None:
    """Cached, budgeted, routed structured request with one-step escalation.

    The task's route picks the model and effort. If the answer fails (bad JSON, refusal,
    API error after retries) or ``check`` rejects it, the request is repeated once on the
    next tier up (``LLM_ESCALATE``); the stronger model's answer is kept when it has one,
    else the original answer (if any). Never raises.
    """
    cfg = get_config()
    if not _usable(cfg):
        return None
    route = cfg.route(req.task)
    payload, failure = _attempt(cfg, req, route.model, route.effort, budget)
    reason = failure
    if payload is not None and check is not None:
        try:
            reason = check(payload, cfg)
        except Exception:  # a check must never break the assist
            logger.exception("llm: %s check failed", req.task)
            reason = None
    if reason is None:
        return _Answer(payload, route.model, route.effort) if payload is not None else None
    upper = next_tier(route.model) if cfg.escalate and failure not in ("auth", "budget") else None
    if upper is None or not _usable(cfg):
        return _Answer(payload, route.model, route.effort) if payload is not None else None
    _log_event("escalate", task=req.task, tag=req.tag or None, from_model=route.model, to_model=upper,
               effort=route.effort, reason=reason)
    better, failure2 = _attempt(cfg, req, upper, route.effort, budget)
    if better is None:
        _log_event("escalate_failed", logging.WARNING, task=req.task, tag=req.tag or None, model=upper,
                   failure=failure2, kept=route.model if payload is not None else None)
        return _Answer(payload, route.model, route.effort) if payload is not None else None
    return _Answer(better, upper, route.effort, escalated=True)


def _parallel(fn: Callable[[T], Any], items: Sequence[T], workers: int) -> list[Any]:
    """Map ``fn`` over ``items`` (order kept); a failing item yields None."""

    def safe(item: T) -> Any:
        try:
            return fn(item)
        except Exception:
            logger.exception("llm: work item failed")
            return None

    if len(items) <= 1 or workers <= 1:
        return [safe(item) for item in items]
    with ThreadPoolExecutor(max_workers=min(workers, len(items)), thread_name_prefix="llm") as pool:
        return list(pool.map(safe, items))


# =============================================================================
# Public API
# =============================================================================


def _title_block_images(img: np.ndarray, cfg: LLMConfig) -> list[_Image]:
    H, W = img.shape[:2]
    regions = find_title_block(img)
    images = [
        _Image.from_array(img, "Image 1 - the whole sheet at reduced resolution (for the sheet type).", OVERVIEW_PX)
    ]
    rx0, ry0, rx1, ry1 = regions.right or (int(0.80 * W), 0, W, H)
    images.append(
        _Image.from_array(
            img[ry0:ry1, rx0:rx1],
            "Image 2 - the right-hand edge strip of the sheet (vertical title block, if the sheet has one).",
            cfg.tile_max_px,
        )
    )
    if regions.right is None or regions.bottom is not None:
        bx0, by0, bx1, by1 = regions.bottom or (0, int(0.80 * H), W, H)
        images.append(
            _Image.from_array(
                img[by0:by1, bx0:bx1],
                f"Image {len(images) + 1} - the bottom edge strip of the sheet (horizontal title block, if any).",
                cfg.tile_max_px,
            )
        )
    return images


def _sheet_meta_from_payload(payload: Mapping[str, Any]) -> SheetMeta:
    number = _clean_text(payload.get("sheet_number"), max_len=24, upper=True)
    if number is not None:
        number = re.sub(r"^(SHEET\s*(NO\.?|NUMBER)?\s*:?\s*)", "", number).replace(" ", "") or None
    title = _clean_text(payload.get("title"), max_len=120, upper=True)
    discipline = payload.get("discipline") if payload.get("discipline") in DISCIPLINES else "unknown"
    if discipline == "unknown" and number:
        discipline = _discipline_from_sheet_number(number) or "unknown"
    sheet_type = payload.get("sheet_type") if payload.get("sheet_type") in SHEET_TYPES else "other"
    return SheetMeta(
        sheet_number=number,
        title=title,
        discipline=discipline,  # type: ignore[arg-type]
        sheet_type=sheet_type,  # type: ignore[arg-type]
        confidence=_clamp01(payload.get("confidence"), 0.5),
        analyze=discipline in PIPING_DISCIPLINES and sheet_type in ANALYZABLE_SHEET_TYPES,
    )


_SHEET_NUMBER_RE = re.compile(r"[A-Z]{1,4}[-.]?\d")


def _check_sheet(payload: Mapping[str, Any], cfg: LLMConfig) -> str | None:
    meta = _sheet_meta_from_payload(payload)
    if not meta.sheet_number or not _SHEET_NUMBER_RE.match(meta.sheet_number):
        return "no sheet number"
    if meta.confidence < cfg.escalate_below:
        return f"confidence {meta.confidence:.2f}"
    return None


def classify_sheet(image_path: PathLike) -> SheetMeta | None:
    """Read the title block of a sheet image: sheet number, title, discipline, sheet type.

    For raster sheets this is the only source of sheet metadata. Sends a reduced overview
    plus full-resolution crops of the detected title-block strip(s). ``analyze`` is True
    for plumbing / mechanical / MEP plans, enlarged plans and risers.
    """
    if not is_available():
        return None
    try:
        cfg = get_config()
        img = load_image(image_path)
        req = _Request("classify_sheet", CLASSIFY_SHEET_PROMPT, _title_block_images(img, cfg), SHEET_SCHEMA, 8_000)
        answer = _run(req, _current_budget(image_path), _check_sheet)
        return _sheet_meta_from_payload(answer.payload) if answer is not None else None
    except Exception:
        logger.exception("llm: classify_sheet failed for %s", Path(image_path).name)
        return None


def _tiled_requests(
    image_path: PathLike,
    task: str,
    prompt: str,
    schema: dict[str, Any],
    what: str,
    *,
    check: Check | None = None,
    page_size: tuple[float, float] | None = None,
    dpi: float | None = None,
    min_dpi: float = MIN_READABLE_DPI,
    max_tiles: int | None = None,
    overlap: float = TABLE_OVERLAP,
    max_upscale: float = 1.0,
) -> tuple[list[tuple[Tile, _Answer]], float, np.ndarray] | None:
    """Tile a sheet, run one request per tile (parallel), return successful (tile, answer)."""
    cfg = get_config()
    img = load_image(image_path)
    px_per_pt = _px_per_pt(img, page_size, dpi, cfg)
    region, tiles = _analysis_tiles(img, cfg, px_per_pt, min_dpi=min_dpi, max_tiles=max_tiles, overlap=overlap,
                                    max_upscale=max_upscale)
    budget = _current_budget(image_path)

    def one(tile: Tile) -> tuple[Tile, _Answer] | None:
        image = _Image.from_array(_tile_image(img, tile, cfg.tile_max_px), _tile_caption(tile, region, what))
        req = _Request(task, prompt, [image], schema, 16_000, tag=f"tile {tile.index + 1}/{tile.count}")
        answer = _run(req, budget, check)
        return (tile, answer) if answer is not None else None

    results = [r for r in _parallel(one, tiles, cfg.concurrency) if r is not None]
    _log_event("tiles", task=task, image=Path(image_path).name, tiles=len(tiles), ok=len(results))
    if not results:
        return None
    return results, px_per_pt, img


def read_legend(
    image_path: PathLike, *, page_size: tuple[float, float] | None = None, dpi: float | None = None
) -> Legend | None:
    """Read a legend / abbreviation sheet: abbreviations, piping line types, symbols.

    Bboxes are returned in page points (display space) using ``page_size`` (pt) or ``dpi``
    (default ``RENDER_DPI``); they are approximate. ``system_aliases`` holds label tokens
    the legend assigns to a piping system (e.g. ``"W" -> "SAN"``). Returns None when no
    tile could be read.
    """
    if not is_available():
        return None
    try:
        out = _tiled_requests(image_path, "read_legend", READ_LEGEND_PROMPT, LEGEND_SCHEMA, "legend sheet",
                              page_size=page_size, dpi=dpi, min_dpi=get_config().legend_dpi,
                              max_upscale=LEGEND_MAX_UPSCALE, max_tiles=min(LEGEND_MAX_TILES, get_config().max_tiles))
        if out is None:
            return None
        results, px_per_pt, _ = out
        legend = _merge_legend([(tile, answer.payload) for tile, answer in results], px_per_pt)
        if (page := _page_index_from_path(image_path)) is not None:
            legend.source_pages = [page]
        return legend
    except Exception:
        logger.exception("llm: read_legend failed for %s", Path(image_path).name)
        return None


def _tile_bbox_to_points(tile: Tile, box: tuple[float, float, float, float] | None, px_per_pt: float) -> BBox:
    if box is None:
        return (0.0, 0.0, 0.0, 0.0)
    ax, ay = tile.to_source(box[0], box[1])
    bx, by = tile.to_source(box[2], box[3])
    return (round(ax / px_per_pt, 2), round(ay / px_per_pt, 2), round(bx / px_per_pt, 2), round(by / px_per_pt, 2))


def _merge_legend(results: Sequence[tuple[Tile, Mapping[str, Any]]], px_per_pt: float) -> Legend:
    legend = Legend()
    seen_lines: set[tuple[str, str]] = set()
    seen_symbols: set[str] = set()

    def add_alias(token: str | None, system: str | None) -> None:
        if not token or not system or not _ABBR_RE.match(token) or len(token) > 6:
            return
        if (prev := legend.system_aliases.get(token)) is not None and prev != system:
            logger.debug("llm: legend alias %s maps to both %s and %s; keeping %s", token, prev, system, prev)
            return
        # Combined M/P master legends reuse tokens across disciplines (HWR = heating hot water
        # return on the HVAC side, domestic recirculation on plumbing sheets; RD = refrigerant
        # discharge vs roof drain). Never let such a legend move a known token to another
        # *category* of system — the plumbing default stays; the meaning is kept in
        # `abbreviations` for the estimator.
        default = ALIAS_TO_SYSTEM.get(token)
        if default is not None and default != system and SYSTEMS[default].category != SYSTEMS[system].category:
            logger.debug("llm: legend maps %s to %s; keeping default %s (different category)", token, system, default)
            return
        legend.system_aliases[token] = system

    for tile, payload in results:
        for item in _as_list(payload.get("abbreviations")):
            if not isinstance(item, dict):
                continue
            abbr = _clean_text(item.get("abbr"), max_len=16, upper=True)
            meaning = _clean_text(item.get("meaning"), max_len=120, upper=True)
            if not abbr or not meaning or not _ABBR_RE.match(abbr.replace(" ", "")):
                continue
            abbr = abbr.replace(" ", "")
            if len(meaning) > len(legend.abbreviations.get(abbr, "")):  # a tile edge may have truncated it
                legend.abbreviations[abbr] = meaning
            add_alias(abbr, normalize_system(item.get("system")))
        for item in _as_list(payload.get("line_types")):
            if not isinstance(item, dict):
                continue
            label = _clean_text(item.get("label"), max_len=120, upper=True)
            system = normalize_system(item.get("system"))
            if not label or not system or (system, label) in seen_lines:
                continue
            seen_lines.add((system, label))
            abbr = _clean_text(item.get("abbreviation"), max_len=12, upper=True)
            abbr = abbr.replace(" ", "") if abbr else None
            legend.line_types.append(
                LegendLineType(system=system, label=label, bbox=_tile_bbox_to_points(tile, _grid_box(item.get("bbox")), px_per_pt),
                               style=None, abbreviation=abbr)
            )
            add_alias(abbr, system)
        for item in _as_list(payload.get("symbols")):
            if not isinstance(item, dict):
                continue
            label = _clean_text(item.get("label"), max_len=120, upper=True)
            if not label or label in seen_symbols:
                continue
            seen_symbols.add(label)
            proposed = item.get("fixture_type")
            abbr = _clean_text(item.get("abbreviation"), max_len=12, upper=True)
            legend.symbols.append(
                LegendSymbol(
                    label=label,
                    bbox=_tile_bbox_to_points(tile, _grid_box(item.get("bbox")), px_per_pt),
                    fixture_type=proposed if proposed in FIXTURE_TYPES else None,
                    abbreviation=abbr.replace(" ", "") if abbr else None,
                )
            )
    return legend


def read_schedule(image_path: PathLike) -> dict[str, FixtureTagInfo]:
    """Read fixture / equipment schedules: tag -> type, description, branch sizes per system.

    Rows for the same tag from different schedules (e.g. a fixture spec list and a branch
    connection schedule) are merged. Returns {} when unavailable or unreadable.
    """
    if not is_available():
        return {}
    try:
        out = _tiled_requests(image_path, "read_schedule", READ_SCHEDULE_PROMPT, SCHEDULE_SCHEMA, "schedule sheet",
                              check=_check_schedule)
        return _merge_schedule([answer.payload for _, answer in out[0]]) if out is not None else {}
    except Exception:
        logger.exception("llm: read_schedule failed for %s", Path(image_path).name)
        return {}


def _check_schedule(payload: Mapping[str, Any], cfg: LLMConfig) -> str | None:
    """Escalate when more than a fifth of the connection sizes do not parse."""
    sizes = [conn.get("size") for row in _as_list(payload.get("rows")) if isinstance(row, dict)
             for conn in _as_list(row.get("connections")) if isinstance(conn, dict)]
    bad = sum(1 for size in sizes if parse_size_in(size) is None)
    return f"{bad} of {len(sizes)} sizes unreadable" if sizes and bad > 0.2 * len(sizes) else None


def _check_indexed(key: str, n: int, *, unreadable: str | None = None) -> Check:
    """Check for batched answers: every index 1..n answered, each confident enough."""

    def check(payload: Mapping[str, Any], cfg: LLMConfig) -> str | None:
        seen: dict[int, Mapping[str, Any]] = {}
        for item in _as_list(payload.get(key)):
            idx = item.get("index") if isinstance(item, dict) else None
            if isinstance(idx, int) and not isinstance(idx, bool) and 1 <= idx <= n:
                seen[idx] = item
        if len(seen) < n:
            return f"{n - len(seen)} of {n} answers missing"
        low = sum(1 for item in seen.values() if _clamp01(item.get("confidence"), 0.0) < cfg.escalate_below)
        if unreadable is not None:
            low += sum(1 for item in seen.values() if item.get("verdict") == unreadable)
        return f"{low} of {n} answers unsure" if low else None

    return check


def _merge_schedule(payloads: Sequence[Mapping[str, Any]]) -> dict[str, FixtureTagInfo]:
    rows: dict[str, FixtureTagInfo] = {}
    for payload in payloads:
        for item in _as_list(payload.get("rows")):
            if not isinstance(item, dict):
                continue
            tag = _clean_text(item.get("tag"), max_len=16, upper=True)
            if not tag:
                continue
            tag = re.sub(r"\s*-\s*", "-", tag)
            if not re.fullmatch(r"[A-Z0-9][A-Z0-9.\-/]*", tag):
                continue
            description = _clean_text(item.get("description"), max_len=120, upper=True) or ""
            connections: dict[str, float] = {}
            for conn in _as_list(item.get("connections")):
                if not isinstance(conn, dict):
                    continue
                system, size = normalize_system(conn.get("system")), parse_size_in(conn.get("size"))
                if system and size:
                    connections[system] = max(size, connections.get(system, 0.0))
            proposed = item.get("fixture_type") if item.get("fixture_type") in FIXTURE_TYPES else None
            existing = rows.get(tag)
            if existing is None:
                rows[tag] = FixtureTagInfo(tag=tag, fixture_type=infer_fixture_type(tag, description, proposed),
                                           description=description, connections=connections)
                continue
            if len(description) > len(existing.description):
                existing.description = description
            for system, size in connections.items():
                existing.connections.setdefault(system, size)
            if existing.fixture_type == "other":
                existing.fixture_type = infer_fixture_type(tag, description, proposed)
    return rows


def _prepare_symbol_crop(data: bytes) -> np.ndarray:
    img = decode_image(data)
    long_edge = max(img.shape[:2])
    if long_edge < 192:  # upscale tiny crops so linework is visible
        img = _scale(img, min(6.0, 192 / long_edge))
    img = _fit(img, 768)
    pad = max(8, int(0.08 * max(img.shape[:2])))
    value = 255 if img.ndim == 2 else (255, 255, 255)
    return cv2.copyMakeBorder(img, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=value)


def classify_symbols(crops: Sequence[bytes], candidates: Sequence[str]) -> list[str | None]:
    """Pick the best candidate (or None) for each symbol crop (PNG/JPEG bytes).

    Returns a list aligned with ``crops``. Answers are always one of ``candidates``
    (original spelling) or None. Crops are sent in batches of ``LLM_SYMBOL_BATCH``.
    """
    result: list[str | None] = [None] * len(crops)
    try:
        by_upper: dict[str, str] = {}  # cleaned upper-case spelling -> caller's original candidate
        cands: list[str] = []
        for c in candidates:
            text = _clean_text(c, max_len=80)
            if text and text.upper() not in by_upper and len(cands) < 200:
                by_upper[text.upper()] = c
                cands.append(text)
        if not crops or not cands or not is_available():
            return result
        cfg = get_config()
        prepared: list[tuple[int, np.ndarray]] = []
        for i, data in enumerate(crops):
            try:
                prepared.append((i, _prepare_symbol_crop(bytes(data))))
            except Exception as exc:  # bad crop -> stays None
                logger.warning("llm: symbol crop %d unusable: %s", i, exc)
        listing = "\n".join(
            f"- {c}" + (f" ({FIXTURE_TYPES[c].name})" if c in FIXTURE_TYPES else "") for c in cands
        )
        schema = _symbols_schema(cands)
        budget = _current_budget()
        batches = [prepared[k : k + cfg.symbol_batch] for k in range(0, len(prepared), cfg.symbol_batch)]

        def one(batch: list[tuple[int, np.ndarray]]) -> None:
            images = [_Image.from_array(crop, f"Symbol {n}:") for n, (_, crop) in enumerate(batch, start=1)]
            prompt = CLASSIFY_SYMBOLS_PROMPT.format(candidates=listing, n=len(batch))
            req = _Request("classify_symbols", prompt, images, schema, 8_000, tag=f"{len(batch)} crops")
            reply = _run(req, budget, _check_indexed("answers", len(batch)))
            if reply is None:
                return
            for answer in _as_list(reply.payload.get("answers")):
                if not isinstance(answer, dict):
                    continue
                idx, choice = answer.get("index"), answer.get("choice")
                if isinstance(idx, bool) or not isinstance(idx, int) or not 1 <= idx <= len(batch):
                    continue
                if isinstance(choice, str) and choice.strip().upper() in by_upper:
                    result[batch[idx - 1][0]] = by_upper[choice.strip().upper()]

        _parallel(one, batches, cfg.concurrency)
        return result
    except Exception:
        logger.exception("llm: classify_symbols failed")
        return result


def _label_groups(boxes_px: Sequence[tuple[float, float, float, float]], pad: float, max_side: float, max_n: int = 30) -> list[list[int]]:
    """Greedy spatial grouping so each group's padded union fits in ``max_side`` pixels."""
    order = sorted(range(len(boxes_px)), key=lambda i: (boxes_px[i][1], boxes_px[i][0]))
    groups: list[list[int]] = []
    union: list[list[float]] = []
    for i in order:
        x0, y0, x1, y1 = boxes_px[i]
        placed = False
        for g, u in zip(groups, union):
            nu = [min(u[0], x0), min(u[1], y0), max(u[2], x1), max(u[3], y1)]
            if len(g) < max_n and max(nu[2] - nu[0], nu[3] - nu[1]) + 2 * pad <= max_side:
                g.append(i)
                u[:] = nu
                placed = True
                break
        if not placed:
            groups.append([i])
            union.append([x0, y0, x1, y1])
    return groups


def _describe_label(n: int, label: PipeLabel) -> str:
    size = size_label(label.size_in) or "none"
    system = f"{label.system} ({SYSTEMS[label.system].name})" if label.system in SYSTEMS else "none"
    return f'#{n}: parser read "{label.raw}" -> size {size}, system {system}, {"existing" if label.existing else "new"}'


def review_labels(
    image_path: PathLike,
    region: BBox,
    labels: Sequence[PipeLabel],
    *,
    page_size: tuple[float, float] | None = None,
    dpi: float | None = None,
) -> list[PipeLabel]:
    """Verify / correct size, system and (E) flag of parsed pipe labels against the image.

    ``region`` and label bboxes are page points; the image scale comes from ``page_size``
    or ``dpi`` (default ``RENDER_DPI``). Returns a list aligned with ``labels``: unchanged
    objects when not reviewed, else copies with ``extra["llm_review"]`` (verdict, text read,
    confidence) and corrected fields when the verdict is ``corrected`` (previous values in
    ``extra["llm_before"]``). ``not_a_label`` verdicts are flagged, not dropped.
    """
    out = list(labels)
    if not labels or not is_available():
        return out
    try:
        cfg = get_config()
        img = load_image(image_path)
        H, W = img.shape[:2]
        k = _px_per_pt(img, page_size, dpi, cfg)
        boxes = [tuple(float(v) * k for v in lab.bbox) for lab in labels]
        heights = sorted(max(2.0, b[3] - b[1]) for b in boxes)
        text_h = heights[len(heights) // 2]
        up = min(3.0, max(1.0, 22.0 / text_h))  # magnify so label text is >= ~22 px tall
        pad = max(40.0, 4.0 * text_h)
        rx0, ry0, rx1, ry1 = (float(v) * k for v in region)
        groups = _label_groups(boxes, pad, cfg.tile_max_px / up)
        budget = _current_budget(image_path)

        def one(group: list[int]) -> None:
            lx0 = min(boxes[i][0] for i in group)
            ly0 = min(boxes[i][1] for i in group)
            lx1 = max(boxes[i][2] for i in group)
            ly1 = max(boxes[i][3] for i in group)
            # Crop = labels + `pad` of context, trimmed to the requested region (+pad) but
            # never cutting into the labels themselves.
            cx0 = int(max(0.0, lx0 - pad, min(rx0 - pad, lx0 - 8)))
            cy0 = int(max(0.0, ly0 - pad, min(ry0 - pad, ly0 - 8)))
            cx1 = int(min(float(W), lx1 + pad, max(rx1 + pad, lx1 + 8)))
            cy1 = int(min(float(H), ly1 + pad, max(ry1 + pad, ly1 + 8)))
            if cx1 - cx0 < 4 or cy1 - cy0 < 4:
                return
            crop = img[cy0:cy1, cx0:cx1]
            crop = cv2.cvtColor(crop, cv2.COLOR_GRAY2BGR) if crop.ndim == 2 else crop.copy()
            crop = _scale(crop, up)
            lines = []
            for n, i in enumerate(group, start=1):
                bx0, by0, bx1, by1 = ((boxes[i][j] - (cx0, cy0)[j % 2]) * up for j in range(4))
                p1, p2 = (int(bx0) - 4, int(by0) - 4), (int(bx1) + 4, int(by1) + 4)
                cv2.rectangle(crop, p1, p2, (0, 0, 230), 2)
                (tw, th), _ = cv2.getTextSize(str(n), cv2.FONT_HERSHEY_SIMPLEX, 0.6, 2)
                tx, ty = max(0, p1[0]), max(th + 4, p1[1] - 2)
                cv2.rectangle(crop, (tx, ty - th - 4), (tx + tw + 4, ty), (0, 0, 230), -1)
                cv2.putText(crop, str(n), (tx + 2, ty - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
                lines.append(_describe_label(n, labels[i]))
            image = _Image.from_array(crop, "", cfg.tile_max_px)
            prompt = REVIEW_LABELS_PROMPT.format(labels="\n".join(lines))
            req = _Request("review_labels", prompt, [image], REVIEW_SCHEMA, 8_000, tag=f"{len(group)} labels")
            reply = _run(req, budget, _check_indexed("results", len(group), unreadable="unreadable"))
            if reply is None:
                return
            for res in _as_list(reply.payload.get("results")):
                if not isinstance(res, dict):
                    continue
                n = res.get("index")
                if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= len(group):
                    continue
                i = group[n - 1]
                out[i] = _apply_review(labels[i], res, reply.model)

        _parallel(one, groups, cfg.concurrency)
        return out
    except Exception:
        logger.exception("llm: review_labels failed for %s", Path(image_path).name)
        return list(labels)


def _apply_review(label: PipeLabel, res: Mapping[str, Any], model: str) -> PipeLabel:
    verdict = res.get("verdict") if res.get("verdict") in ("confirmed", "corrected", "not_a_label", "unreadable") else "unreadable"
    confidence = _clamp01(res.get("confidence"), 0.5)
    review = {"verdict": verdict, "text": _clean_text(res.get("text"), max_len=60), "confidence": confidence, "model": model}
    extra = {**label.extra, "llm_review": review}
    if verdict != "corrected" or confidence < 0.5:
        return dataclasses.replace(label, extra=extra)
    size = parse_size_in(res.get("size"))
    system = normalize_system(res.get("system"))
    existing = bool(res.get("existing", label.existing))
    if res.get("size") not in (None, "") and size is None:
        size = label.size_in  # unparseable size text: keep the parser's value
    extra["llm_before"] = {"size_in": label.size_in, "system": label.system, "existing": label.existing}
    return dataclasses.replace(label, size_in=size, size_label=size_label(size), system=system, existing=existing, extra=extra)


def describe_sheet_for_raster(image_path: PathLike, *, max_tiles: int | None = None) -> dict[str, Any]:
    """List pipe labels and fixture tags of a (raster) sheet with approximate positions.

    Positions are centres on a 0-1000 grid over the whole image (x right, y down).
    Returns ``{"pipe_labels": [...], "fixture_tags": [...], "grid": 1000, "tiles": n,
    "model": str}`` or ``{}`` when unavailable / unreadable. Intended as the seed of a
    future raster front-end; the estimator must still verify positions.
    """
    if not is_available():
        return {}
    try:
        cfg = get_config()
        out = _tiled_requests(image_path, "describe_sheet", DESCRIBE_SHEET_PROMPT, DESCRIBE_SCHEMA, "drawing sheet",
                              min_dpi=10_000.0, max_tiles=max_tiles or max(cfg.max_tiles, 9), overlap=TILE_OVERLAP)
        if out is None:
            return {}
        results, _, img = out
        H, W = img.shape[:2]
        labels: dict[str, list[dict[str, Any]]] = {}  # text -> occurrences
        tags: dict[str, list[dict[str, Any]]] = {}
        for tile, answer in results:
            payload = answer.payload

            def to_sheet(x: Any, y: Any) -> tuple[float, float] | None:
                pt = _grid_point(x, y)
                if pt is None:
                    return None
                sx, sy = tile.to_source(*pt)
                return round(sx / W * GRID, 1), round(sy / H * GRID, 1)

            for item in _as_list(payload.get("pipe_labels")):
                if not isinstance(item, dict) or not (text := _clean_text(item.get("text"), max_len=40, upper=True)):
                    continue
                if (pos := to_sheet(item.get("x"), item.get("y"))) is None:
                    continue
                size = parse_size_in(item.get("size"))
                _add_point(labels, text, {"text": text, "size_in": size, "size_label": size_label(size),
                                          "system": normalize_system(item.get("system")),
                                          "existing": bool(item.get("existing")), "x": pos[0], "y": pos[1]})
            for item in _as_list(payload.get("fixture_tags")):
                if not isinstance(item, dict) or not (tag := _clean_text(item.get("tag"), max_len=16, upper=True)):
                    continue
                if (pos := to_sheet(item.get("x"), item.get("y"))) is None:
                    continue
                proposed = item.get("fixture_type") if item.get("fixture_type") in FIXTURE_TYPES else None
                _add_point(tags, tag, {"tag": tag, "fixture_type": infer_fixture_type(tag, None, proposed),
                                       "x": pos[0], "y": pos[1]})
        flat_labels = sorted((p for ps in labels.values() for p in ps), key=lambda p: (p["y"], p["x"]))
        flat_tags = sorted((p for ps in tags.values() for p in ps), key=lambda p: (p["y"], p["x"]))
        models = sorted({answer.model for _, answer in results})
        return {"pipe_labels": flat_labels, "fixture_tags": flat_tags, "grid": int(GRID), "tiles": len(results),
                "model": models[0] if len(models) == 1 else "+".join(models)}
    except Exception:
        logger.exception("llm: describe_sheet_for_raster failed for %s", Path(image_path).name)
        return {}


def _add_point(index: dict[str, list[dict[str, Any]]], key: str, new: dict[str, Any], radius: float = 15.0) -> None:
    """Record ``new`` unless the same text was already found within ``radius`` grid units
    (overlapping tiles see the same annotation twice); duplicates average their position."""
    bucket = index.setdefault(key, [])
    for item in bucket:
        if math.hypot(item["x"] - new["x"], item["y"] - new["y"]) <= radius:
            item["x"] = round((item["x"] + new["x"]) / 2, 1)
            item["y"] = round((item["y"] + new["y"]) / 2, 1)
            return
    bucket.append(new)
