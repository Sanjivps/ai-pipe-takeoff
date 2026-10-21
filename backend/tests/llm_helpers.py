"""Test doubles for app.pipeline.llm: a fake Anthropic client, canned responses, sheet images.

No test in tests/test_llm.py touches the network: the fake client below replaces
``llm._create_client`` and records every request it receives.
"""
from __future__ import annotations

import json
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anthropic
import cv2
import httpx2
import numpy as np

Handler = Callable[[dict[str, Any]], Any]


def response(
    payload: dict[str, Any] | str | None = None,
    *,
    stop_reason: str = "end_turn",
    extra_blocks: list[Any] | None = None,
    model: str = "claude-opus-5-5",
) -> SimpleNamespace:
    """A Message-like object: an (empty) thinking block, then the JSON payload as text."""
    blocks: list[Any] = [SimpleNamespace(type="thinking", thinking="")]
    blocks += extra_blocks or []
    if payload is not None:
        text = payload if isinstance(payload, str) else json.dumps(payload)
        blocks.append(SimpleNamespace(type="text", text=text))
    return SimpleNamespace(
        content=blocks,
        stop_reason=stop_reason,
        stop_details=SimpleNamespace(category="cyber") if stop_reason == "refusal" else None,
        usage=SimpleNamespace(input_tokens=1200, output_tokens=80, cache_read_input_tokens=900, cache_creation_input_tokens=0),
        model=model,
        _request_id="req_test",
    )


def api_error(
    cls: type[anthropic.APIStatusError],
    status: int,
    message: str = "error",
    headers: dict[str, str] | None = None,
) -> anthropic.APIStatusError:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    resp = httpx2.Response(status, request=request, headers=headers or {})
    body = {"type": "error", "error": {"type": "error", "message": message}}
    return cls(message, response=resp, body=body)


def connection_error() -> anthropic.APIConnectionError:
    return anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))


class _Endpoint:
    def __init__(self, owner: FakeClient, beta: bool) -> None:
        self._owner = owner
        self._beta = beta

    def create(self, **params: Any) -> Any:
        return self._owner._dispatch(params, self._beta)


class FakeClient:
    """Stands in for ``anthropic.Anthropic``; ``handler(params)`` returns a response or raises.

    ``handler`` may also be a list: items are consumed in order (exceptions are raised).
    """

    def __init__(self, handler: Handler | list[Any]) -> None:
        self._handler = handler
        self._lock = threading.Lock()
        self.calls: list[dict[str, Any]] = []
        self.messages = SimpleNamespace(create=_Endpoint(self, beta=False).create)
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=_Endpoint(self, beta=True).create))

    def _dispatch(self, params: dict[str, Any], beta: bool) -> Any:
        with self._lock:
            self.calls.append({**params, "_beta": beta})
            if isinstance(self._handler, list):
                if not self._handler:
                    raise AssertionError("FakeClient: no more scripted responses")
                item = self._handler.pop(0)
            else:
                item = None
        if item is None:
            item = self._handler(params)  # type: ignore[operator]
        if isinstance(item, BaseException):
            raise item
        return item


def request_text(params: dict[str, Any]) -> str:
    """All text blocks of the (single) user message, joined."""
    content = params["messages"][0]["content"]
    return "\n".join(block["text"] for block in content if block.get("type") == "text")


def request_images(params: dict[str, Any]) -> list[np.ndarray]:
    import base64

    out = []
    for block in params["messages"][0]["content"]:
        if block.get("type") == "image":
            data = base64.standard_b64decode(block["source"]["data"])
            out.append(cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED))
    return out


def make_sheet(
    path: Path,
    width: int = 2550,
    height: int = 1650,
    *,
    title_block: bool = True,
    sheet_number: str = "P1.0",
    long_table_lines: bool = False,
    seed: int = 0,
) -> Path:
    """A synthetic 150-dpi-like sheet: frame, optional right title-block strip, some linework."""
    rng = np.random.default_rng(seed)
    img = np.full((height, width), 255, np.uint8)
    m = int(0.02 * height)
    cv2.rectangle(img, (m, m), (width - m, height - m), 0, 3)
    if title_block:
        x = int(0.86 * width)
        cv2.line(img, (x, m), (x, height - m), 0, 3)
        cv2.putText(img, sheet_number, (x + 40, height - 80), cv2.FONT_HERSHEY_SIMPLEX, 2.0, 0, 4)
        cv2.putText(img, "PLUMBING PLAN", (x + 20, height - 200), cv2.FONT_HERSHEY_SIMPLEX, 0.9, 0, 2)
    if long_table_lines:  # legend-table rules that also span most of the sheet height
        for fx in (0.70, 0.75, 0.80):
            cv2.line(img, (int(fx * width), int(0.05 * height)), (int(fx * width), int(0.95 * height)), 0, 2)
    for _ in range(40):  # pipes / walls
        x0, y0 = int(rng.integers(100, int(0.8 * width))), int(rng.integers(100, height - 100))
        if rng.random() < 0.5:
            cv2.line(img, (x0, y0), (min(int(0.84 * width), x0 + int(rng.integers(50, 600))), y0), 0, 2)
        else:
            cv2.line(img, (x0, y0), (x0, min(height - 60, y0 + int(rng.integers(50, 400)))), 0, 2)
    cv2.putText(img, '2"V', (400, 400), cv2.FONT_HERSHEY_SIMPLEX, 0.6, 0, 1)
    path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(path), img)
    return path


def png_bytes(img: np.ndarray) -> bytes:
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def symbol_crop(kind: str, size: int = 48) -> bytes:
    img = np.full((size, size), 255, np.uint8)
    c = size // 2
    if kind == "circle":
        cv2.circle(img, (c, c), size // 3, 0, 2)
    else:
        cv2.rectangle(img, (size // 4, size // 4), (3 * size // 4, 3 * size // 4), 0, 2)
    return png_bytes(img)
