"""Sharp close-ups of a sheet for the viewer.

The sheet image is rendered once at ``RENDER_DPI`` (150 dpi). Zoomed in past that density the
viewer asks for the visible part of the sheet at a higher resolution
(``GET /api/sheets/{id}/image/region``); this module renders that rectangle from the uploaded
drawing (``source.pdf``, also written for DXF / DWG uploads) in a short-lived reader process
with the readers' time and memory limits, at most two at a time, and keeps the last few in
memory.
"""
from __future__ import annotations

import logging
import math
import threading
from collections import OrderedDict

from app import sandbox, storage
from app.config import get_settings
from app.models import Sheet
from app.pipeline import sheet_render
from app.services.errors import InvalidInput, NotFound, Unavailable

log = logging.getLogger(__name__)

#: Highest resolution served (px per inch) and the largest close-up (pixels).
MAX_DPI = 1200
MAX_PIXELS = 16_000_000
#: Seconds one close-up may take, and how long a request waits for a free renderer.
RENDER_TIMEOUT_S = 30.0
QUEUE_WAIT_S = 20.0
#: Memory kept for recent close-ups (bytes of PNG).
CACHE_BYTES = 64 * 1024 * 1024

_slots = threading.BoundedSemaphore(2)
_cache: OrderedDict[tuple, bytes] = OrderedDict()
_cache_lock = threading.Lock()
_cache_size = 0


def _cached(key: tuple) -> bytes | None:
    with _cache_lock:
        png = _cache.get(key)
        if png is not None:
            _cache.move_to_end(key)
        return png


def _remember(key: tuple, png: bytes) -> None:
    global _cache_size
    with _cache_lock:
        if key in _cache or len(png) > CACHE_BYTES // 4:
            return
        _cache[key] = png
        _cache_size += len(png)
        while _cache_size > CACHE_BYTES and _cache:
            _, old = _cache.popitem(last=False)
            _cache_size -= len(old)


def clear_cache() -> None:
    global _cache_size
    with _cache_lock:
        _cache.clear()
        _cache_size = 0


def region_png(sheet: Sheet, x: float, y: float, w: float, h: float, dpi: int) -> bytes:
    """PNG of the sheet rectangle (``x``, ``y``, ``w``, ``h`` in sheet points, clipped to the
    sheet) at ``dpi``."""
    values = (x, y, w, h)
    if not all(math.isfinite(v) for v in values) or w <= 0 or h <= 0:
        raise InvalidInput("The close-up needs a rectangle inside the sheet.")
    if not 36 <= int(dpi) <= MAX_DPI:
        raise InvalidInput(f"The close-up resolution must be between 36 and {MAX_DPI} dpi.")
    width, height = float(sheet.width or 0), float(sheet.height or 0)
    x0, y0 = max(0.0, x), max(0.0, y)
    x1, y1 = min(width, x + w), min(height, y + h)
    if x1 - x0 < 0.5 or y1 - y0 < 0.5:
        raise InvalidInput("The close-up needs a rectangle inside the sheet.")
    scale = int(dpi) / 72.0
    if (x1 - x0) * scale * (y1 - y0) * scale > MAX_PIXELS:
        raise InvalidInput("This close-up is too large: zoom in further or lower the resolution.")
    path = storage.source_pdf_path(sheet.project_id, sheet.document_id)
    if not path.is_file():
        raise NotFound("The drawing this sheet came from is not available.")
    clip = tuple(round(v, 2) for v in (x0, y0, x1, y1))
    key = (sheet.id, sheet.page_index, path.stat().st_mtime_ns, clip, int(dpi))
    png = _cached(key)
    if png is not None:
        return png
    if not _slots.acquire(timeout=QUEUE_WAIT_S):
        raise Unavailable("The server is busy drawing other close-ups. Try again in a moment.")
    try:
        settings = get_settings()
        limits = sandbox.Limits(memory_mb=int(settings.reader_memory_mb),
                                address_space_mb=int(settings.READER_ADDRESS_SPACE_MB))
        png = sandbox.run_isolated(sheet_render.render_region_png, str(path), int(sheet.page_index), clip,
                                   float(dpi), timeout=RENDER_TIMEOUT_S, limits=limits, name="sheet-region")
    except sandbox.SandboxError as exc:
        log.warning("Close-up of sheet %s failed: %s (%s)", sheet.id, exc.reason, exc.detail)
        raise Unavailable(f"The close-up couldn’t be drawn ({exc.reason}).") from exc
    except (ValueError, IndexError, FileNotFoundError) as exc:
        raise NotFound("The drawing this sheet came from couldn’t be read.") from exc
    finally:
        _slots.release()
    _remember(key, png)
    return png
