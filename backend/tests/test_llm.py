"""Tests for app.pipeline.llm (Claude vision assists).

Every test runs against a fake Anthropic client — no network. The optional live smoke
test at the bottom runs only with TAKEOFF_LIVE_LLM=1 and a real ANTHROPIC_API_KEY.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from pathlib import Path
from types import SimpleNamespace

import anthropic
import numpy as np
import pytest

from app.pipeline import llm
from app.pipeline.types import Legend, PipeLabel, SheetMeta
from llm_helpers import (
    FakeClient,
    api_error,
    connection_error,
    make_sheet,
    request_images,
    request_text,
    response,
    symbol_crop,
)

REPO = Path(__file__).resolve().parents[2]
SCAN_SET = REPO / "samples" / "scan_set.pdf"
LIVE = os.environ.get("TAKEOFF_LIVE_LLM") == "1"
TEST_KEY = "sk-ant-test-0123456789-secret"

SHEET_PAYLOAD = {
    "sheet_number": "p1.0a",
    "title": "Plumbing Plan",
    "discipline": "plumbing",
    "sheet_type": "plan",
    "confidence": 0.92,
    "evidence": "title block bottom right",
}


# ----------------------------------------------------------------------------- fixtures


@pytest.fixture(autouse=True)
def llm_env(request, monkeypatch, tmp_path):
    """Isolated config: fake key, tmp cache, no backend/.env, no app.config, no sleeping."""
    llm.reset_state()
    if request.node.name.startswith("test_live_"):
        yield
        llm.reset_state()
        return
    monkeypatch.setenv("ANTHROPIC_API_KEY", TEST_KEY)
    monkeypatch.setenv("LLM_CACHE_DIR", str(tmp_path / "llm_cache"))
    monkeypatch.setenv("LLM_DOTENV_PATH", str(tmp_path / "missing.env"))
    for name in ("LLM_MODEL", "LLM_DISABLED", "LLM_MAX_CALLS_PER_DOC", "LLM_MAX_CALLS_PER_DAY", "LLM_EFFORT", "LLM_CACHE", "LLM_FALLBACKS",
                 "LLM_TILE_MAX_PX", "LLM_MAX_TILES", "LLM_SYMBOL_BATCH", "LLM_MAX_RETRIES", "RENDER_DPI", "DATA_DIR",
                 "LLM_ESCALATE_BELOW", *(f"LLM_{kind}_{suffix}" for kind in ("MODEL", "EFFORT")
                                         for suffix in llm.TASKS.values())):
        monkeypatch.delenv(name, raising=False)
    # One request per assist unless a test is about escalation (those set LLM_ESCALATE=1).
    monkeypatch.setenv("LLM_ESCALATE", "0")
    monkeypatch.setattr(llm, "_app_settings", lambda: None)

    def no_network(cfg):
        raise AssertionError("tests must not create a real Anthropic client")

    monkeypatch.setattr(llm, "_create_client", no_network)
    sleeps: list[float] = []
    monkeypatch.setattr(llm, "_sleep", sleeps.append)
    yield sleeps
    llm.reset_state()


@pytest.fixture()
def sleeps(llm_env):
    return llm_env


@pytest.fixture()
def fake(monkeypatch):
    """Install a FakeClient; call ``fake(handler)`` to set what it answers."""
    holder: dict[str, FakeClient] = {}

    def install(handler) -> FakeClient:
        client = FakeClient(handler)
        holder["client"] = client
        monkeypatch.setattr(llm, "_create_client", lambda cfg: client)
        llm.reset_state()
        return client

    return install


@pytest.fixture()
def sheet(tmp_path) -> Path:
    return make_sheet(tmp_path / "doc1" / "pages" / "page_000.png")


# ----------------------------------------------------------------------------- config / availability


def test_is_available_requires_key_and_not_disabled(monkeypatch):
    assert llm.is_available()
    monkeypatch.setenv("LLM_DISABLED", "1")
    assert not llm.is_available()
    monkeypatch.setenv("LLM_DISABLED", "0")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "   ")
    assert not llm.is_available()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    assert not llm.is_available()


def test_config_defaults_and_overrides(monkeypatch, tmp_path):
    monkeypatch.delenv("LLM_ESCALATE")
    cfg = llm.get_config()
    assert cfg.model_override is None and cfg.escalate is True and cfg.escalate_below == 0.6
    assert {task: cfg.route(task) for task in llm.TASKS} == llm.DEFAULT_ROUTES
    assert cfg.max_calls_per_doc == 40
    assert cfg.tile_max_px == 1568
    assert TEST_KEY not in repr(cfg)
    monkeypatch.setenv("LLM_MODEL", "claude-sonnet-5-5")
    monkeypatch.setenv("LLM_MAX_CALLS_PER_DOC", "not-a-number")
    monkeypatch.setenv("LLM_EFFORT", "bogus")
    cfg = llm.get_config()
    assert cfg.model_override == "claude-sonnet-5-5"
    assert all(cfg.route(task).model == "claude-sonnet-5-5" for task in llm.TASKS)
    assert cfg.max_calls_per_doc == 40  # invalid -> default
    assert cfg.effort_override is None
    assert all(cfg.route(task).effort == llm.DEFAULT_ROUTES[task].effort for task in llm.TASKS)
    monkeypatch.delenv("LLM_CACHE_DIR")
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    assert llm.get_config().cache_dir == tmp_path / "data" / "llm_cache"
    monkeypatch.delenv("DATA_DIR")
    assert llm.get_config().cache_dir == llm.BACKEND_DIR / "data" / "llm_cache"


def test_dotenv_is_a_fallback_layer_and_env_wins(monkeypatch, tmp_path):
    env_file = tmp_path / "test.env"
    env_file.write_text("ANTHROPIC_API_KEY=from-dotenv\nLLM_MODEL=claude-haiku-5-5\n")
    monkeypatch.setenv("LLM_DOTENV_PATH", str(env_file))
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    llm.reset_state()
    cfg = llm.get_config()
    assert cfg.api_key == "from-dotenv" and cfg.route("read_legend").model == "claude-haiku-5-5"
    assert "ANTHROPIC_API_KEY" not in os.environ  # read, never injected into the process env
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")  # explicit env (even empty) wins over .env
    assert not llm.is_available()


def test_app_config_layer_is_used_when_env_and_dotenv_are_silent(monkeypatch):
    class Secret:
        def get_secret_value(self):
            return "from-app-config"

    settings = type("S", (), {"ANTHROPIC_API_KEY": Secret(), "llm_model": "claude-opus-5", "LLM_EFFORT_LEGEND": "high"})()
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    monkeypatch.setattr(llm, "_app_settings", lambda: settings)
    cfg = llm.get_config()
    assert cfg.api_key == "from-app-config"
    assert cfg.model_override == "claude-opus-5" and cfg.route("classify_sheet").model == "claude-opus-5"
    assert cfg.route("read_legend").effort == "high"


def test_app_config_field_defaults_do_not_override_the_routing(monkeypatch):
    """app.config declares LLM_MODEL with a default; only an explicitly set value counts."""

    class Settings:
        LLM_MODEL = "claude-opus-5-5"  # the field default ...
        model_fields_set = {"ANTHROPIC_API_KEY"}  # ... not set from env / .env

    monkeypatch.setattr(llm, "_app_settings", lambda: Settings())
    cfg = llm.get_config()
    assert cfg.model_override is None
    assert cfg.route("classify_sheet") == llm.DEFAULT_ROUTES["classify_sheet"]
    Settings.model_fields_set = {"ANTHROPIC_API_KEY", "LLM_MODEL"}
    assert llm.get_config().model_override == "claude-opus-5-5"


def test_per_task_model_and_effort_overrides(monkeypatch, caplog):
    monkeypatch.setenv("LLM_MODEL", "claude-opus-5-5")
    monkeypatch.setenv("LLM_EFFORT", "high")
    monkeypatch.setenv("LLM_MODEL_SCHEDULE", "claude-haiku-5-5")
    monkeypatch.setenv("LLM_EFFORT_SCHEDULE", "low")
    monkeypatch.setenv("LLM_MODEL_RASTER", "claude-sonnet-5-5")
    monkeypatch.setenv("LLM_EFFORT_SYMBOLS", "nonsense")
    with caplog.at_level(logging.WARNING, logger="app.pipeline.llm"):
        cfg = llm.get_config()
    assert cfg.route("read_schedule") == llm.Route("claude-haiku-5-5", "low")  # task-specific wins
    assert cfg.route("describe_sheet") == llm.Route("claude-sonnet-5-5", "high")  # global effort applies
    assert cfg.route("classify_symbols") == llm.Route("claude-opus-5-5", "high")  # invalid task effort ignored
    assert cfg.route("classify_sheet") == llm.Route("claude-opus-5-5", "high")  # global model applies
    assert "LLM_EFFORT_SYMBOLS" in caplog.text
    overridden = [t for t, r in llm.DEFAULT_ROUTES.items() if t not in ("read_schedule", "describe_sheet")
                  and r.model != "claude-opus-5-5"]
    if overridden:  # the global LLM_MODEL hides measured routes: say so once
        assert "overrides the measured per-task routing" in caplog.text


def test_next_tier_ladder():
    assert llm.next_tier("claude-haiku-5-5") == "claude-sonnet-5-5"
    assert llm.next_tier("claude-sonnet-5-5") == "claude-opus-5-5"
    assert llm.next_tier("claude-opus-5-5") is None
    assert llm.next_tier("claude-haiku-4-5") == "claude-sonnet-5-5"
    assert llm.next_tier("claude-sonnet-5") == "claude-opus-5-5"
    assert llm.next_tier("claude-fable-5-1") is None


def test_unavailable_paths_return_empty_without_any_client(monkeypatch, sheet):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    label = PipeLabel(raw='2"V', text_ids=[1], bbox=(10, 10, 30, 20), angle=0, size_in=2.0, system="VENT")
    assert llm.classify_sheet(sheet) is None
    assert llm.read_legend(sheet) is None
    assert llm.read_schedule(sheet) == {}
    assert llm.classify_symbols([symbol_crop("circle")], ["floor_drain"]) == [None]
    out = llm.review_labels(sheet, (0, 0, 100, 100), [label])
    assert out == [label] and out[0] is label
    assert llm.describe_sheet_for_raster(sheet) == {}


# ----------------------------------------------------------------------------- classify_sheet / request shape


def test_classify_sheet_parses_and_builds_expected_request(fake, sheet):
    client = fake(lambda params: response(SHEET_PAYLOAD))
    meta = llm.classify_sheet(sheet)
    assert isinstance(meta, SheetMeta)
    assert meta.sheet_number == "P1.0A"
    assert meta.title == "PLUMBING PLAN"
    assert (meta.discipline, meta.sheet_type) == ("plumbing", "plan")
    assert meta.confidence == pytest.approx(0.92)
    assert meta.analyze is True

    (call,) = client.calls
    route = llm.DEFAULT_ROUTES["classify_sheet"]
    assert call["model"] == route.model
    if route.model in llm.FALLBACK_MODELS:
        assert call["_beta"] is True and call["betas"] == [llm.FALLBACK_BETA] and call["fallbacks"] == "default"
    else:  # Haiku: no server-side fallback exists; a refusal escalates instead
        assert call["_beta"] is False and "fallbacks" not in call
    assert call["output_config"]["effort"] == route.effort
    fmt = call["output_config"]["format"]
    assert fmt["type"] == "json_schema" and fmt["schema"] == llm.SHEET_SCHEMA
    assert call["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "temperature" not in call and "thinking" not in call and "tool_choice" not in call
    images = request_images(call)
    assert len(images) == 2  # overview + detected right-hand title-block strip
    assert all(max(im.shape[:2]) <= 1568 for im in images)
    assert images[1].shape[1] < images[1].shape[0]  # a tall strip


def test_classify_sheet_normalizes_invalid_fields(fake, sheet):
    fake(lambda p: response({"sheet_number": " sheet no. M2.01 ", "title": None, "discipline": "hvac!!",
                             "sheet_type": "drawing", "confidence": 7, "evidence": ""}))
    meta = llm.classify_sheet(sheet)
    assert meta.sheet_number == "M2.01"
    assert meta.discipline == "mechanical"  # inferred from the sheet-number prefix
    assert meta.sheet_type == "other"
    assert meta.confidence == 1.0
    assert meta.analyze is False


@pytest.mark.parametrize(
    "number,expected",
    [("P1.0A", "plumbing"), ("MP1.0", "mep"), ("M-101", "mechanical"), ("E2.1", "electrical"), ("FP-1", "fire"), ("X9", None)],
)
def test_discipline_from_sheet_number(number, expected):
    assert llm._discipline_from_sheet_number(number) == expected


def test_classify_sheet_bad_inputs_never_raise(fake, tmp_path):
    client = fake(lambda p: response(SHEET_PAYLOAD))
    assert llm.classify_sheet(tmp_path / "nope.png") is None
    junk = tmp_path / "junk.png"
    junk.write_bytes(b"not an image at all")
    assert llm.classify_sheet(junk) is None
    tiny = tmp_path / "tiny.png"
    tiny.write_bytes(b"")
    assert llm.classify_sheet(tiny) is None
    assert client.calls == []


@pytest.mark.parametrize(
    "resp",
    [
        response(None),  # no text block
        response("I cannot read this sheet."),  # prose, no JSON
        response("[1, 2, 3]"),  # JSON but not an object
        response(SHEET_PAYLOAD, stop_reason="refusal"),
    ],
)
def test_unusable_responses_yield_none(fake, sheet, resp):
    fake(lambda p: resp)
    assert llm.classify_sheet(sheet) is None


def test_json_in_code_fence_or_prose_is_recovered(fake, sheet):
    fake(lambda p: response("Here you go:\n```json\n" + json.dumps(SHEET_PAYLOAD) + "\n```"))
    assert llm.classify_sheet(sheet).sheet_number == "P1.0A"


def test_fallback_switch_uses_text_after_last_fallback_block(fake, sheet):
    declined_text = SimpleNamespace(type="text", text='{"sheet_number": "TRUNC')
    resp = response(SHEET_PAYLOAD, extra_blocks=[declined_text, SimpleNamespace(type="fallback")])
    fake(lambda p: resp)
    assert llm.classify_sheet(sheet).sheet_number == "P1.0A"


def test_truncated_output_is_retried_with_more_tokens(fake, sheet):
    client = fake([response('{"sheet_number": "P1', stop_reason="max_tokens"), response(SHEET_PAYLOAD)])
    assert llm.classify_sheet(sheet).sheet_number == "P1.0A"
    assert client.calls[1]["max_tokens"] == 2 * client.calls[0]["max_tokens"]


# ----------------------------------------------------------------------------- caching


def test_disk_cache_hits_skip_the_api(fake, sheet, tmp_path):
    client = fake(lambda p: response(SHEET_PAYLOAD))
    first = llm.classify_sheet(sheet)
    second = llm.classify_sheet(sheet)
    assert first == second and len(client.calls) == 1
    files = list((tmp_path / "llm_cache").rglob("*.json"))
    assert len(files) == 1
    entry = json.loads(files[0].read_text())
    assert entry["payload"]["sheet_number"] == "p1.0a" and entry["task"] == "classify_sheet"
    assert TEST_KEY not in files[0].read_text()

    other = make_sheet(tmp_path / "doc1" / "pages" / "page_001.png", sheet_number="P2.0", seed=3)
    llm.classify_sheet(other)
    assert len(client.calls) == 2  # different image bytes -> different key


def test_cache_key_depends_on_model_and_effort(fake, sheet, monkeypatch):
    client = fake(lambda p: response(SHEET_PAYLOAD))
    llm.classify_sheet(sheet)
    monkeypatch.setenv("LLM_MODEL", "claude-sonnet-5-5")
    llm.classify_sheet(sheet)
    monkeypatch.setenv("LLM_EFFORT", "high")
    llm.classify_sheet(sheet)
    assert len(client.calls) == 3
    assert client.calls[2]["output_config"]["effort"] == "high"


def test_cache_can_be_disabled_and_corrupt_entries_are_ignored(fake, sheet, tmp_path, monkeypatch):
    client = fake(lambda p: response(SHEET_PAYLOAD))
    llm.classify_sheet(sheet)
    for f in (tmp_path / "llm_cache").rglob("*.json"):
        f.write_text("{corrupt")
    assert llm.classify_sheet(sheet).sheet_number == "P1.0A"
    assert len(client.calls) == 2
    monkeypatch.setenv("LLM_CACHE", "0")
    llm.classify_sheet(sheet)
    assert len(client.calls) == 3


def test_concurrent_identical_requests_make_one_call(fake, sheet):
    gate = threading.Event()

    def slow(params):
        gate.wait(2)
        return response(SHEET_PAYLOAD)

    client = fake(slow)
    results: list = []
    threads = [threading.Thread(target=lambda: results.append(llm.classify_sheet(sheet))) for _ in range(6)]
    for t in threads:
        t.start()
    gate.set()
    for t in threads:
        t.join(10)
    assert len(results) == 6 and all(r.sheet_number == "P1.0A" for r in results)
    assert len(client.calls) == 1


# ----------------------------------------------------------------------------- retries / errors


def test_retries_on_rate_limit_overloaded_5xx_and_connection_errors(fake, sheet, sleeps):
    client = fake([
        api_error(anthropic.RateLimitError, 429, "rate limited"),
        api_error(anthropic.OverloadedError, 529, "overloaded"),
        api_error(anthropic.InternalServerError, 500, "boom"),
        connection_error(),
        response(SHEET_PAYLOAD),
    ])
    assert llm.classify_sheet(sheet).sheet_number == "P1.0A"
    assert len(client.calls) == 5
    assert len(sleeps) == 4
    # exponential: base 2s * 2^attempt with +-25% jitter
    for attempt, delay in enumerate(sleeps):
        assert 0.75 * 2 * 2**attempt <= delay <= 1.25 * 2 * 2**attempt


def test_retry_after_header_is_honoured(fake, sheet, sleeps):
    fake([api_error(anthropic.RateLimitError, 429, headers={"retry-after": "7"}), response(SHEET_PAYLOAD)])
    assert llm.classify_sheet(sheet) is not None
    assert 7.0 <= sleeps[0] <= 7.3


def test_gives_up_after_max_retries(fake, sheet, sleeps, monkeypatch):
    monkeypatch.setenv("LLM_MAX_RETRIES", "2")
    client = fake(lambda p: api_error(anthropic.ServiceUnavailableError, 503, "unavailable"))
    assert llm.classify_sheet(sheet) is None
    assert len(client.calls) == 3 and len(sleeps) == 2


def test_non_retryable_errors_fail_fast(fake, sheet, sleeps):
    client = fake(lambda p: api_error(anthropic.BadRequestError, 400, "image could not be processed"))
    assert llm.classify_sheet(sheet) is None
    assert len(client.calls) == 1 and sleeps == []


def test_auth_failure_disables_assists_and_never_logs_key(fake, sheet, caplog):
    caplog.set_level(logging.DEBUG, logger="app.pipeline.llm")
    client = fake(lambda p: api_error(anthropic.AuthenticationError, 401, "invalid x-api-key"))
    assert llm.classify_sheet(sheet) is None
    assert not llm.is_available()
    assert llm.classify_sheet(sheet) is None
    assert len(client.calls) == 1
    assert "auth_failed" in caplog.text
    assert TEST_KEY not in caplog.text


def test_unavailable_reason_never_calls_the_api(fake, sheet, monkeypatch):
    client = fake(lambda p: api_error(anthropic.AuthenticationError, 401, "invalid x-api-key"))
    assert llm.unavailable_reason() is None
    llm.classify_sheet(sheet)  # the API answers 401: remembered for this key
    assert llm.unavailable_reason() == "key_rejected"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "another-key")
    assert llm.unavailable_reason() is None  # a new key gets a fresh chance
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    assert llm.unavailable_reason() == "no_key"
    monkeypatch.setenv("LLM_DISABLED", "1")
    assert llm.unavailable_reason() == "disabled_by_server"
    assert len(client.calls) == 1


def test_success_logs_structured_usage_without_key(fake, sheet, caplog):
    caplog.set_level(logging.INFO, logger="app.pipeline.llm")
    fake(lambda p: response(SHEET_PAYLOAD))
    llm.classify_sheet(sheet)
    records = [r for r in caplog.records if getattr(r, "llm_event", None) == "call"]
    assert records and records[0].llm["task"] == "classify_sheet"
    assert records[0].llm["input_tokens"] == 1200 and records[0].llm["request_id"] == "req_test"
    assert TEST_KEY not in caplog.text


@pytest.mark.parametrize(
    "message,feature",
    [
        ("fallbacks: not supported for this model", "fallbacks"),
        ("output_config.effort: unsupported for this model", "effort"),
        ("output_config.format: json_schema is not supported", "format"),
    ],
)
def test_bad_request_naming_optional_feature_degrades_once(fake, sheet, message, feature, monkeypatch):
    monkeypatch.setenv("LLM_MODEL_CLASSIFY", "claude-opus-5-5")  # a model that takes fallbacks
    client = fake([api_error(anthropic.BadRequestError, 400, message), response(SHEET_PAYLOAD), response(SHEET_PAYLOAD)])
    assert llm.classify_sheet(sheet).sheet_number == "P1.0A"
    retry = client.calls[1]
    if feature == "fallbacks":
        assert retry["_beta"] is False and "fallbacks" not in retry
    elif feature == "effort":
        assert "effort" not in retry.get("output_config", {})
    else:
        assert "format" not in retry.get("output_config", {})
        assert "JSON schema" in request_text(retry)
    # The rejection is remembered for the model: the next request starts degraded.
    other = make_sheet(sheet.parent / "page_009.png", sheet_number="P9.9", seed=9)
    assert llm.classify_sheet(other) is not None
    assert len(client.calls) == 3
    later = client.calls[2]
    if feature == "fallbacks":
        assert later["_beta"] is False
    elif feature == "effort":
        assert "effort" not in later.get("output_config", {})
    else:
        assert "format" not in later.get("output_config", {})


def test_models_without_fallback_support_use_plain_endpoint(fake, sheet, monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "claude-haiku-5-5")
    client = fake(lambda p: response(SHEET_PAYLOAD))
    llm.classify_sheet(sheet)
    assert client.calls[0]["_beta"] is False and client.calls[0]["model"] == "claude-haiku-5-5"
    monkeypatch.setenv("LLM_MODEL", "claude-opus-5-5")
    monkeypatch.setenv("LLM_FALLBACKS", "0")
    llm.classify_sheet(sheet)
    assert client.calls[1]["_beta"] is False


# ----------------------------------------------------------------------------- budget


def test_budget_limits_api_calls_per_document_but_not_cache_hits(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_MAX_CALLS_PER_DOC", "2")
    client = fake(lambda p: response(SHEET_PAYLOAD))
    pages = [make_sheet(tmp_path / "docA" / "pages" / f"page_{i:03d}.png", seed=i) for i in range(3)]
    assert llm.classify_sheet(pages[0]) is not None
    assert llm.classify_sheet(pages[1]) is not None
    assert llm.classify_sheet(pages[2]) is None  # budget exhausted
    assert llm.classify_sheet(pages[0]) is not None  # cache hit is free
    other_doc = make_sheet(tmp_path / "docB" / "pages" / "page_000.png", seed=5)
    assert llm.classify_sheet(other_doc) is not None  # separate document, separate budget
    assert len(client.calls) == 3


def test_document_budget_scope(fake, tmp_path):
    client = fake(lambda p: response(SHEET_PAYLOAD))
    pages = [make_sheet(tmp_path / "docC" / "pages" / f"page_{i:03d}.png", seed=10 + i) for i in range(3)]
    with llm.document_budget("doc-c", max_calls=1) as budget:
        assert llm.classify_sheet(pages[0]) is not None
        assert llm.classify_sheet(pages[1]) is None
        assert budget.used == 1 and budget.remaining == 0
    with llm.document_budget("doc-c", max_calls=-1) as budget:  # fresh scope, unlimited
        assert llm.classify_sheet(pages[1]) is not None
        assert llm.classify_sheet(pages[2]) is not None
        assert budget.remaining is None
    with llm.document_budget("doc-c", max_calls=0):
        assert llm.classify_sheet(pages[0]) is not None  # cached -> allowed
    assert len(client.calls) == 3


def test_daily_cap_counts_api_calls_on_disk_across_documents(fake, tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger="app.pipeline.llm")
    monkeypatch.setenv("LLM_MAX_CALLS_PER_DAY", "2")
    client = fake(lambda p: response(SHEET_PAYLOAD))
    pages = [make_sheet(tmp_path / f"doc{i}" / "pages" / "page_000.png", seed=40 + i) for i in range(4)]
    assert llm.classify_sheet(pages[0]) is not None
    assert llm.classify_sheet(pages[1]) is not None  # another document, same day
    assert llm.classify_sheet(pages[2]) is None  # cap reached: empty result, no request
    assert llm.read_schedule(pages[3]) == {}
    assert llm.classify_sheet(pages[0]) is not None  # cache hits stay free
    assert len(client.calls) == 2
    assert llm.daily_calls_used() == 2
    assert caplog.text.count("daily AI call cap reached") == 1  # logged once
    usage = list((tmp_path / "llm_cache" / "usage").glob("calls_*.txt"))
    assert len(usage) == 1 and usage[0].read_text().strip() == "2"

    llm.reset_state()  # a restart keeps the count: it lives on disk
    assert llm.classify_sheet(pages[2]) is None and len(client.calls) == 2

    monkeypatch.setattr(llm, "_utc_day", lambda: "2099-01-01")  # a new UTC day starts from 0
    assert llm.classify_sheet(pages[2]) is not None and len(client.calls) == 3


def test_daily_cap_does_not_spend_the_document_budget(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_MAX_CALLS_PER_DAY", "0")
    client = fake(lambda p: response(SHEET_PAYLOAD))
    page = make_sheet(tmp_path / "docD" / "pages" / "page_000.png", seed=50)
    with llm.document_budget("doc-d", max_calls=3) as budget:
        assert llm.classify_sheet(page) is None
        assert budget.used == 0
    monkeypatch.setenv("LLM_MAX_CALLS_PER_DAY", "-1")  # no daily limit
    assert llm.classify_sheet(page) is not None and len(client.calls) == 1


def test_daily_cap_is_thread_safe(fake, tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setenv("LLM_MAX_CALLS_PER_DAY", "5")
    monkeypatch.setenv("LLM_MAX_CALLS_PER_DOC", "-1")
    fake(lambda p: response(SHEET_PAYLOAD))
    cfg = llm.get_config()
    with ThreadPoolExecutor(8) as pool:
        allowed = list(pool.map(lambda _i: llm._daily_try_consume(cfg), range(20)))
    assert sum(allowed) == 5 and llm.daily_calls_used() == 5


def test_daily_cap_default(monkeypatch):
    assert llm.get_config().max_calls_per_day == 300
    monkeypatch.setenv("LLM_MAX_CALLS_PER_DAY", "25")
    assert llm.get_config().max_calls_per_day == 25


def test_retries_do_not_consume_budget(fake, sheet, monkeypatch):
    monkeypatch.setenv("LLM_MAX_CALLS_PER_DOC", "1")
    fake([api_error(anthropic.RateLimitError, 429), api_error(anthropic.RateLimitError, 429), response(SHEET_PAYLOAD)])
    assert llm.classify_sheet(sheet) is not None


# ----------------------------------------------------------------------------- image geometry


def test_plan_tiles_single_tile_for_small_region():
    tiles = llm.plan_tiles((0, 0, 1200, 800), 1568)
    assert len(tiles) == 1 and tiles[0].scale == 1.0
    assert (tiles[0].x0, tiles[0].y0, tiles[0].x1, tiles[0].y1) == (0, 0, 1200, 800)


def test_plan_tiles_prefers_slight_downscale_over_extra_tiles():
    # 150-dpi ARCH sheet content: 2050 x 1645 px. 4 tiles at 1:1, 2 tiles at 0.95.
    tiles = llm.plan_tiles((100, 3, 2150, 1648), 1568, min_scale=130 / 150)
    assert len(tiles) == 2 and 0.86 <= tiles[0].scale < 1.0
    assert llm.plan_tiles((100, 3, 2150, 1648), 1568, min_scale=1.0)[0].count == 4


def test_plan_tiles_split_evenly_with_requested_overlap():
    tiles = llm.plan_tiles((0, 0, 3000, 1000), 1568, overlap=0.35)
    assert len(tiles) == 3
    for a, b in zip(tiles, tiles[1:]):
        assert abs((a.x1 - b.x0) - 0.35 * 1568) <= 2  # exactly the requested overlap
    assert tiles[0].x0 == 0 and tiles[-1].x1 == 3000
    assert all(t.x1 - t.x0 < 1568 for t in tiles)  # tiles only as large as needed


@pytest.mark.parametrize("region,max_tiles", [((0, 0, 5100, 3300), 9), ((50, 40, 7000, 2000), 6), ((0, 0, 9000, 9000), 4)])
def test_plan_tiles_cover_region_with_overlap_and_size_limit(region, max_tiles):
    tiles = llm.plan_tiles(region, 1568, max_tiles=max_tiles)
    assert 1 <= len(tiles) <= max_tiles
    x0, y0, x1, y1 = region
    xs, ys = np.meshgrid(np.r_[np.arange(x0, x1, 7), x1 - 1], np.r_[np.arange(y0, y1, 7), y1 - 1])
    covered = np.zeros(xs.shape, bool)
    for t in tiles:
        assert x0 <= t.x0 < t.x1 <= x1 and y0 <= t.y0 < t.y1 <= y1
        assert max(t.x1 - t.x0, t.y1 - t.y0) * t.scale <= 1568 + 2
        covered |= (xs >= t.x0) & (xs < t.x1) & (ys >= t.y0) & (ys < t.y1)
    assert covered.all()
    cols = sorted({(t.x0, t.x1) for t in tiles})
    for (a0, a1), (b0, b1) in zip(cols, cols[1:]):
        assert a1 - b0 >= 0.12 * 1568 / tiles[0].scale - 2  # neighbours overlap


def test_tiling_warns_only_when_forced_below_readability_floor(caplog):
    import cv2

    caplog.set_level(logging.WARNING, logger="app.pipeline.llm")
    img = np.full((1650, 2550), 255, np.uint8)
    cv2.rectangle(img, (60, 60), (2400, 1590), 0, 3)
    cfg = llm.get_config()
    _, tiles = llm._analysis_tiles(img, cfg, 150 / 72, min_dpi=10_000.0, max_tiles=9)
    assert len(tiles) == 4 and "tiling" not in caplog.text  # native resolution, no warning
    _, tiles = llm._analysis_tiles(img, cfg, 150 / 72, min_dpi=llm.MIN_READABLE_DPI, max_tiles=1)
    assert len(tiles) == 1 and "small text may be unreadable" in caplog.text


def test_find_title_block_picks_frame_line_not_table_rules(tmp_path):
    img = llm.load_image(make_sheet(tmp_path / "a.png", long_table_lines=True))
    regions = llm.find_title_block(img)
    assert regions.right is not None
    assert abs(regions.right[0] - int(0.85 * 2550)) < 40  # frame line at 0.86 W minus 1% pad
    plain = llm.load_image(make_sheet(tmp_path / "b.png", title_block=False))
    assert llm.find_title_block(plain).right is None


def test_content_bbox_excludes_title_block_and_margins(tmp_path):
    img = np.full((1000, 1600), 255, np.uint8)
    img[200:600, 300:900] = 0
    x0, y0, x1, y1 = llm.content_bbox(img)
    assert 270 <= x0 <= 300 and 170 <= y0 <= 200 and 900 <= x1 <= 930 and 600 <= y1 <= 630
    blank = np.full((300, 400), 255, np.uint8)
    assert llm.content_bbox(blank) == (0, 0, 400, 300)


def test_load_image_handles_alpha_16bit_and_color(tmp_path):
    import cv2

    rgba = np.zeros((50, 60, 4), np.uint8)
    rgba[..., 3] = 0  # fully transparent -> white
    cv2.imwrite(str(tmp_path / "a.png"), rgba)
    img = llm.load_image(tmp_path / "a.png")
    assert img.ndim == 2 and img.min() == 255
    deep = (np.arange(50 * 60, dtype=np.uint16).reshape(50, 60) * 20)
    cv2.imwrite(str(tmp_path / "d.png"), deep)
    assert llm.load_image(tmp_path / "d.png").dtype == np.uint8
    color = np.zeros((40, 40, 3), np.uint8)
    color[..., 2] = 255
    cv2.imwrite(str(tmp_path / "c.png"), color)
    assert llm.load_image(tmp_path / "c.png").ndim == 3


# ----------------------------------------------------------------------------- normalization


@pytest.mark.parametrize(
    "raw,expected",
    [('2"', 2.0), ('1-1/2"', 1.5), ("1 1/4", 1.25), ("1½", 1.5), ("3/4", 0.75), ("0.75", 0.75), (4, 4.0),
     ("1/2''", 0.5), ('12"Ø', 12.0), ("2.9", None), ("—", None), ("abc", None), (None, None), (True, None), ("1/0", None),
     (float("nan"), None)],
)
def test_parse_size_in(raw, expected):
    assert llm.parse_size_in(raw) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [("VENT", "VENT"), ("v", "VENT"), ("W", "SAN"), ("hot water", "HW"), ("HWR", "HWR"), ("T", "CW"), ("CWS", "CNDW"),
     ("UNKNOWN", None), ("duct", None), ("", None), (None, None)],
)
def test_normalize_system(raw, expected):
    assert llm.normalize_system(raw) == expected


def test_normalize_system_with_legend_aliases():
    assert llm.normalize_system("X", {"X": "GAS"}) == "GAS"
    assert llm.normalize_system("X", {"X": "NOT_A_CODE"}) is None


@pytest.mark.parametrize(
    "tag,desc,proposed,expected",
    [("WC-1", "", None, "water_closet"), ("P-1", "FLOOR-MOUNTED WATER CLOSET", "other", "water_closet"),
     ("P-1", "", None, "other"), ("FS", "FLOOR SINK 12X12", None, "floor_sink"), ("JS", "", None, "mop_sink"),
     ("X1", "THERMOSTATIC MIXING VALVE", None, "mixing_valve"), ("EWC", "", "drinking_fountain", "drinking_fountain"),
     ("WH-1", "", "not_a_code", "water_heater"),
     # The description outranks the model's proposal when they disagree; WHA is a wall hydrant on some sets.
     ("WHA", "WALL HYDRANT, TYPE A", "arrester", "hose_bibb"),
     ("WHA", "HOSE BIBB, KEYED", "arrester", "hose_bibb"),
     ("WHA", "WATER HAMMER ARRESTER, PDI A", "arrester", "arrester"),
     ("WHA", "SHOCK ARRESTER", None, "arrester"),
     ("WHA", None, None, "other"),
     ("FS-1", "FLOOR SINK WITH TRAP PRIMER", "floor_sink", "floor_sink"),
     ("P-2", "WALL-HUNG LAVATORY", "sink", "lavatory")],
)
def test_infer_fixture_type(tag, desc, proposed, expected):
    assert llm.infer_fixture_type(tag, desc, proposed) == expected


# ----------------------------------------------------------------------------- read_legend (tiling + merge)


def _tile_no(params) -> int:
    m = re.search(r"tile (\d+) of (\d+)", request_text(params))
    return int(m.group(1)) if m else 1


def test_read_legend_tiles_merges_and_validates(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_LEGEND_DPI", "130")  # no upsampling: the sheet is read as two tiles
    path = make_sheet(tmp_path / "doc" / "pages" / "page_010.png", sheet_number="MP1.0")
    tile_payloads = {
        1: {
            "abbreviations": [
                {"abbr": "CW", "meaning": "DOMESTIC COLD", "system": "CW"},  # truncated at the tile edge
                {"abbr": "W", "meaning": "WASTE", "system": "SAN"},
                {"abbr": "AFF", "meaning": "ABOVE FINISHED FLOOR", "system": None},
                {"abbr": "BAD ABBR!!", "meaning": "x", "system": None},
                "garbage",
            ],
            "line_types": [
                {"label": "Vent", "system": "VENT", "abbreviation": None, "dashed": True,
                 "bbox": {"x0": 100, "y0": 200, "x1": 300, "y1": 210}},
                {"label": "Duct", "system": "NOPE", "abbreviation": None, "dashed": False, "bbox": None},
            ],
            "symbols": [{"label": "Floor drain", "fixture_type": "floor_drain", "abbreviation": "FD", "bbox": None}],
        },
        2: {
            "abbreviations": [
                {"abbr": "CW", "meaning": "DOMESTIC COLD WATER", "system": "CW"},
                {"abbr": "G", "meaning": "NATURAL GAS", "system": "GAS"},
                {"abbr": "W", "meaning": "WASTE", "system": "VENT"},  # conflicting duplicate -> first kept
            ],
            "line_types": [
                {"label": "VENT", "system": "VENT", "abbreviation": None, "dashed": True, "bbox": None},  # dup
                {"label": "HOT WATER RETURN", "system": "HWR", "abbreviation": "HWR", "dashed": False,
                 "bbox": {"x0": 500, "y0": 500, "x1": 100, "y1": 520}},
            ],
            "symbols": [{"label": "Wall cleanout", "fixture_type": "bogus_type", "abbreviation": "W C O", "bbox": None}],
        },
    }
    client = fake(lambda params: response(tile_payloads[_tile_no(params)]))
    legend = llm.read_legend(path)
    assert isinstance(legend, Legend)
    assert len(client.calls) == 2  # the 2550x1650 sheet is read as two overlapping tiles
    assert all(c["output_config"]["effort"] == llm.DEFAULT_ROUTES["read_legend"].effort for c in client.calls)
    assert all(c["model"] == llm.DEFAULT_ROUTES["read_legend"].model for c in client.calls)
    assert legend.abbreviations == {"CW": "DOMESTIC COLD WATER", "W": "WASTE", "AFF": "ABOVE FINISHED FLOOR",
                                    "G": "NATURAL GAS"}
    assert legend.system_aliases == {"CW": "CW", "W": "SAN", "G": "GAS", "HWR": "HWR"}
    assert [(lt.system, lt.label) for lt in legend.line_types] == [("VENT", "VENT"), ("HWR", "HOT WATER RETURN")]
    vent = legend.line_types[0]
    x0, y0, x1, y1 = vent.bbox
    assert x0 < x1 and y0 < y1 and 0 < x0 < 1224 and 0 < y1 < 792  # page points at 150 dpi
    assert legend.line_types[1].bbox[0] < legend.line_types[1].bbox[2]  # swapped corners fixed
    assert [(s.label, s.fixture_type, s.abbreviation) for s in legend.symbols] == [
        ("FLOOR DRAIN", "floor_drain", "FD"), ("WALL CLEANOUT", None, "WCO")]
    assert legend.source_pages == [10]


def test_read_legend_never_moves_known_tokens_across_system_categories(fake, tmp_path):
    """Combined M/P legends (like the client's MP1.0) define HWR as heating hot water return
    and RD as refrigerant discharge; plumbing labels keep their plumbing meaning."""
    path = make_sheet(tmp_path / "doc" / "pages" / "page_010.png")
    payload = {"line_types": [], "symbols": [], "abbreviations": [
        {"abbr": "HWR", "meaning": "HEATING HOT WATER RETURN", "system": "HHW"},
        {"abbr": "RD", "meaning": "REFRIGERANT DISCHARGE (HOT GAS)", "system": "RL"},
        {"abbr": "CWS", "meaning": "CHILLED WATER SUPPLY", "system": "CHW"},  # same category: legend wins
        {"abbr": "SCW", "meaning": "SOFTENED COLD WATER", "system": "CW"},  # new token
        {"abbr": "T", "meaning": "TRAP PRIMER LINE", "system": "CW"},  # agrees with default
    ]}
    fake(lambda p: response(payload))
    legend = llm.read_legend(path)
    assert legend.system_aliases == {"CWS": "CHW", "SCW": "CW", "T": "CW"}
    assert legend.abbreviations["HWR"] == "HEATING HOT WATER RETURN"  # meaning still recorded


def test_read_legend_bbox_uses_page_size(fake, tmp_path, monkeypatch):
    import cv2

    monkeypatch.setenv("LLM_LEGEND_DPI", "130")  # one tile

    img = np.full((800, 1200), 255, np.uint8)
    cv2.rectangle(img, (0, 0), (1199, 799), 0, 2)
    path = tmp_path / "legend.png"
    cv2.imwrite(str(path), img)
    payload = {"abbreviations": [], "symbols": [], "line_types": [
        {"label": "GAS", "system": "GAS", "abbreviation": "G", "dashed": False, "bbox": {"x0": 0, "y0": 0, "x1": 1000, "y1": 1000}}]}
    fake(lambda p: response(payload))
    legend = llm.read_legend(path, page_size=(600.0, 400.0))  # 2 px per point
    x0, y0, x1, y1 = legend.line_types[0].bbox
    assert x0 >= 0 and y0 >= 0 and x1 <= 600 and y1 <= 400 and x1 - x0 > 550


def test_legend_sheets_are_upsampled_within_the_tile_budget(fake, tmp_path, monkeypatch):
    """Legend text on half-size prints is ~5 px tall at 150 dpi: tiles are sent at ~220 dpi."""
    import cv2

    img = np.full((1650, 2550), 255, np.uint8)
    cv2.rectangle(img, (40, 40), (2510, 1610), 0, 3)  # drawing frame: not content
    cv2.line(img, (2150, 40), (2150, 1610), 0, 3)  # title-block border
    for y in range(100, 1500, 30):  # a legend filling the right half of the drawing area
        cv2.line(img, (1000, y), (1150, y), 0, 2)
        cv2.putText(img, "DOMESTIC COLD WATER", (1170, y + 5), cv2.FONT_HERSHEY_SIMPLEX, 0.4, 0, 1)
    path = tmp_path / "doc" / "pages" / "page_010.png"
    path.parent.mkdir(parents=True)
    cv2.imwrite(str(path), img)
    client = fake(lambda p: response({"abbreviations": [], "line_types": [], "symbols": []}))
    llm.read_legend(path, page_size=(1224.0, 792.0))
    images = [im for c in client.calls for im in request_images(c)]
    assert 2 <= len(images) <= 6
    region = llm.content_bbox(img, llm.find_title_block(img))
    assert 900 < region[0] < 1000 and region[2] <= 2150 and region[1] > 40  # frame and blank half trimmed
    sent_px = sum(im.shape[0] * im.shape[1] for im in images)
    area = (region[2] - region[0]) * (region[3] - region[1])
    assert sent_px > (220 / 150) ** 2 * area  # upsampled ~1.47x (plus tile overlap), not shrunk
    assert all(max(im.shape[:2]) <= 1568 for im in images)
    monkeypatch.setenv("LLM_LEGEND_DPI", "100")
    monkeypatch.setenv("LLM_CACHE", "0")
    before = len(client.calls)
    llm.read_legend(path, page_size=(1224.0, 792.0))
    assert len(client.calls) - before == 1  # upsampling off: the legend fits one tile


def test_read_legend_partial_and_total_failure(fake, tmp_path):
    path = make_sheet(tmp_path / "doc" / "pages" / "page_002.png")
    fake(lambda p: response({"abbreviations": [{"abbr": "V", "meaning": "VENT", "system": "VENT"}], "line_types": [],
                             "symbols": []}) if _tile_no(p) == 1 else api_error(anthropic.BadRequestError, 400, "nope"))
    legend = llm.read_legend(path)
    assert legend is not None and legend.abbreviations == {"V": "VENT"}
    llm.reset_state()
    fake(lambda p: api_error(anthropic.BadRequestError, 400, "nope"))
    assert llm.read_legend(make_sheet(tmp_path / "doc" / "pages" / "page_003.png", seed=4)) is None


# ----------------------------------------------------------------------------- read_schedule


def test_read_schedule_merges_rows_and_validates(fake, tmp_path):
    path = make_sheet(tmp_path / "doc" / "pages" / "page_015.png", sheet_number="P2.0")
    tile_payloads = {
        1: {"rows": [
            {"tag": "WC", "fixture_type": "water_closet", "description": "Floor-mounted water closet",
             "schedule": "PLUMBING FIXTURES", "connections": []},
            {"tag": "lv", "fixture_type": "other", "description": "Wall-mounted lavatory", "schedule": "FIXTURES",
             "connections": [{"system": "SAN", "size": '2"'}, {"system": "CW", "size": "1/2\""}]},
            {"tag": "", "fixture_type": "sink", "description": "no tag", "schedule": "", "connections": []},
            {"tag": "P - 1", "fixture_type": "other", "description": "", "schedule": "X", "connections": [
                {"system": "BOGUS", "size": '2"'}, {"system": "VENT", "size": "—"}]},
        ]},
        2: {"rows": [
            {"tag": "WC", "fixture_type": "water_closet", "description": "Water closet",
             "schedule": "FIXTURE BRANCH CONNECTION SCHEDULE",
             "connections": [{"system": "SAN", "size": '4"'}, {"system": "VENT", "size": '3"'},
                             {"system": "CW", "size": '1-1/4"'}]},
            {"tag": "LV", "fixture_type": "lavatory", "description": "Lavatory", "schedule": "BRANCH",
             "connections": [{"system": "HW", "size": "1/2"}, {"system": "SAN", "size": '1-1/2"'}]},
            {"tag": "RP", "fixture_type": "pump", "description": "Recirculation pump", "schedule": "PUMP",
             "connections": [{"system": "HWR", "size": "1/2\""}]},
        ]},
    }
    fake(lambda params: response(tile_payloads[_tile_no(params)]))
    rows = llm.read_schedule(path)
    assert set(rows) == {"WC", "LV", "P-1", "RP"}
    wc = rows["WC"]
    assert wc.fixture_type == "water_closet" and wc.description == "FLOOR-MOUNTED WATER CLOSET"
    assert wc.connections == {"SAN": 4.0, "VENT": 3.0, "CW": 1.25}
    lv = rows["LV"]
    assert lv.fixture_type == "lavatory"  # 'other' upgraded by the later row / description
    assert lv.connections == {"SAN": 2.0, "CW": 0.5, "HW": 0.5}  # first schedule's SAN size kept
    assert rows["P-1"].fixture_type == "other" and rows["P-1"].connections == {}
    assert rows["RP"].connections == {"HWR": 0.5}


def test_read_schedule_failure_returns_empty_dict(fake, sheet):
    fake(lambda p: response({"rows": "not a list"}))
    assert llm.read_schedule(sheet) == {}
    llm.reset_state()
    fake(lambda p: response(None))
    assert llm.read_schedule(sheet) == {}


# ----------------------------------------------------------------------------- classify_symbols


def test_classify_symbols_batches_and_validates(fake, monkeypatch):
    monkeypatch.setenv("LLM_SYMBOL_BATCH", "2")
    crops = [symbol_crop("circle"), b"\x89PNG broken", symbol_crop("square"), symbol_crop("circle", 300)]

    def handler(params):
        if len(request_images(params)) == 2:  # batch [crop 0, crop 2]
            return response({"answers": [{"index": 1, "choice": "FLOOR_DRAIN", "confidence": 0.9},
                                         {"index": 2, "choice": "not-a-candidate", "confidence": 0.9},
                                         {"index": 7, "choice": "cleanout", "confidence": 0.9},
                                         {"index": True, "choice": "cleanout", "confidence": 0.9}]})
        return response({"answers": [{"index": 1, "choice": "Cleanout ", "confidence": 0.8}]})  # batch [crop 3]

    client = fake(handler)
    out = llm.classify_symbols(crops, ["floor_drain", "Cleanout", "floor_drain", "  "])
    assert len(client.calls) == 2  # 3 decodable crops in batches of 2
    first = next(c for c in client.calls if len(request_images(c)) == 2)
    schema_enum = first["output_config"]["format"]["schema"]["properties"]["answers"]["items"][
        "properties"]["choice"]["anyOf"][0]["enum"]
    assert schema_enum == ["floor_drain", "Cleanout"]
    assert out[1] is None  # undecodable crop
    assert out[0] == "floor_drain"
    assert out[2] is None  # answer not among candidates
    assert out[3] == "Cleanout"  # caller's original spelling
    for call in client.calls:
        assert all(min(im.shape[:2]) >= 64 for im in request_images(call))  # tiny crops upscaled


def test_classify_symbols_edge_cases(fake):
    client = fake(lambda p: response({"answers": []}))
    assert llm.classify_symbols([], ["a"]) == []
    assert llm.classify_symbols([symbol_crop("circle")], []) == [None]
    assert client.calls == []


# ----------------------------------------------------------------------------- review_labels


def _labels() -> list[PipeLabel]:
    return [
        PipeLabel(raw='2"V', text_ids=[1], bbox=(100, 100, 118, 108), angle=0, size_in=2.0, size_label='2"', system="VENT"),
        PipeLabel(raw='3/4"HW', text_ids=[2], bbox=(140, 130, 166, 138), angle=0, size_in=0.75, size_label='3/4"', system="HW"),
        PipeLabel(raw='4"', text_ids=[3], bbox=(180, 160, 190, 168), angle=0, size_in=4.0, size_label='4"', system=None,
                  extra={"keep": 1}),
        PipeLabel(raw='1"G', text_ids=[4], bbox=(300, 300, 315, 308), angle=0, size_in=1.0, size_label='1"', system="GAS"),
    ]


def test_review_labels_applies_corrections_and_keeps_alignment(fake, sheet):
    labels = _labels()
    snapshot = [dict(lab.extra) for lab in labels]

    def handler(params):
        text = request_text(params)
        assert '#1: parser read "2"V" -> size 2", system VENT (Vent), new' in text
        assert '#3: parser read "4"" -> size 4", system none, new' in text
        return response({"results": [
            {"index": 1, "text": '2-1/2"V', "size": '2-1/2"', "system": "VENT", "existing": False, "verdict": "corrected",
             "confidence": 0.9},
            {"index": 2, "text": '3/4"HW', "size": '3/4"', "system": "HW", "existing": False, "verdict": "confirmed",
             "confidence": 0.95},
            {"index": 3, "text": "4", "size": None, "system": None, "existing": False, "verdict": "not_a_label",
             "confidence": 0.8},
            {"index": 4, "text": '(E)1"G', "size": '1"', "system": "GAS", "existing": True, "verdict": "corrected",
             "confidence": 0.3},  # low confidence -> not applied
            {"index": 99, "verdict": "corrected"},
        ]})

    client = fake(handler)
    out = llm.review_labels(sheet, (90, 90, 320, 320), labels)
    assert len(client.calls) == 1
    (img,) = request_images(client.calls[0])
    assert img.ndim == 3 and max(img.shape[:2]) <= 1568  # annotated colour crop
    assert len(out) == 4
    assert out[0].size_in == 2.5 and out[0].size_label == '2-1/2"' and out[0].system == "VENT"
    assert out[0].extra["llm_before"] == {"size_in": 2.0, "system": "VENT", "existing": False}
    assert out[0].raw == '2"V'  # source text untouched
    assert out[1].extra["llm_review"]["verdict"] == "confirmed" and out[1].size_in == 0.75
    assert out[2].extra["llm_review"]["verdict"] == "not_a_label" and out[2].extra["keep"] == 1
    assert out[3].existing is False and out[3].extra["llm_review"]["confidence"] == 0.3
    assert [dict(lab.extra) for lab in labels] == snapshot  # inputs not mutated
    assert labels[0].size_in == 2.0


def test_review_labels_groups_distant_labels_into_separate_crops(fake, sheet):
    far = [
        PipeLabel(raw='2"V', text_ids=[1], bbox=(50, 50, 70, 58), angle=0, size_in=2.0, system="VENT"),
        PipeLabel(raw='3"W', text_ids=[2], bbox=(1100, 700, 1120, 708), angle=0, size_in=3.0, system="SAN"),
    ]
    client = fake(lambda p: response({"results": [{"index": 1, "text": "x", "size": None, "system": None,
                                                   "existing": False, "verdict": "confirmed", "confidence": 1}]}))
    out = llm.review_labels(sheet, (0, 0, 1224, 792), far)
    assert len(client.calls) == 2
    assert all(o.extra["llm_review"]["verdict"] == "confirmed" for o in out)


def test_review_labels_failure_returns_inputs(fake, sheet):
    labels = _labels()
    fake(lambda p: api_error(anthropic.BadRequestError, 400, "bad"))
    out = llm.review_labels(sheet, (0, 0, 10, 10), labels)
    assert out == labels and all(a is b for a, b in zip(out, labels))
    assert llm.review_labels(sheet, (0, 0, 10, 10), []) == []
    bad = [PipeLabel(raw="x", text_ids=[], bbox=(float("nan"), 0, 1, 1), angle=0)]
    assert llm.review_labels(sheet, (0, 0, 10, 10), bad) == bad


# ----------------------------------------------------------------------------- describe_sheet_for_raster


def test_describe_sheet_maps_tile_coordinates_and_dedupes(fake, tmp_path):
    path = make_sheet(tmp_path / "doc" / "pages" / "page_012.png")

    def handler(params):
        tile = _tile_no(params)
        return response({
            "pipe_labels": [
                {"text": '2"v', "size": '2"', "system": "VENT", "existing": False, "x": 500, "y": 500},
                {"text": '(E)4"S', "size": '4"', "system": "SAN", "existing": True, "x": "bad", "y": 1},
            ],
            "fixture_tags": [{"tag": "WC", "fixture_type": None, "x": 10 * tile, "y": 990}],
        })

    client = fake(handler)
    out = llm.describe_sheet_for_raster(path)
    n = len(client.calls)
    assert n >= 2 and out["tiles"] == n and out["grid"] == 1000 and out["model"] == llm.DEFAULT_ROUTES["describe_sheet"].model
    assert all(0 <= p["x"] <= 1000 and 0 <= p["y"] <= 1000 for p in out["pipe_labels"] + out["fixture_tags"])
    vent = [p for p in out["pipe_labels"] if p["text"] == '2"V']
    assert vent and vent[0]["size_in"] == 2.0 and vent[0]["system"] == "VENT"
    assert all(p["fixture_type"] == "water_closet" for p in out["fixture_tags"])
    # tile-centre points of different tiles are far apart -> kept separately
    assert len(vent) == n


def test_describe_sheet_merges_duplicates_from_overlapping_tiles(fake, tmp_path):
    path = make_sheet(tmp_path / "doc" / "pages" / "page_013.png")
    calls: list = []

    def handler(params):
        calls.append(1)
        tile = _tile_no(params)
        # The same label inside the overlap band, reported by both tiles at matching sheet positions.
        tiles = llm._analysis_tiles(llm.load_image(path), llm.get_config(), 150 / 72, min_dpi=10_000.0, max_tiles=9)[1]
        target_px = (tiles[0].x1 - 50, tiles[0].y0 + 300)
        t = tiles[tile - 1]
        nx = (target_px[0] - t.x0) / (t.x1 - t.x0) * 1000
        ny = (target_px[1] - t.y0) / (t.y1 - t.y0) * 1000
        return response({"pipe_labels": [{"text": '3/4"CW', "size": '3/4"', "system": "CW", "existing": False,
                                          "x": nx, "y": ny}] if 0 <= nx <= 1000 and 0 <= ny <= 1000 else [],
                         "fixture_tags": []})

    fake(handler)
    out = llm.describe_sheet_for_raster(path)
    assert len([p for p in out["pipe_labels"] if p["text"] == '3/4"CW']) == 1


# ----------------------------------------------------------------------------- routing / escalation


@pytest.fixture()
def escalation(monkeypatch):
    """Escalation on (the production default), every task routed to Haiku first."""
    monkeypatch.setenv("LLM_ESCALATE", "1")
    for suffix in llm.TASKS.values():
        monkeypatch.setenv(f"LLM_MODEL_{suffix}", "claude-haiku-5-5")
        monkeypatch.setenv(f"LLM_EFFORT_{suffix}", "low")


def _by_model(answers: dict[str, object]):
    """Handler answering per requested model (a value may be an exception to raise)."""

    def handler(params):
        value = answers[params["model"]]
        if isinstance(value, BaseException):
            raise value
        return value(params) if callable(value) else value

    return handler


def test_low_confidence_escalates_once_to_the_next_tier(fake, sheet, escalation, caplog):
    unsure = {**SHEET_PAYLOAD, "sheet_number": "P1.0B", "confidence": 0.3}
    client = fake(_by_model({"claude-haiku-5-5": response(unsure), "claude-sonnet-5-5": response(SHEET_PAYLOAD)}))
    with caplog.at_level(logging.INFO, logger="app.pipeline.llm"):
        meta = llm.classify_sheet(sheet)
    assert meta.sheet_number == "P1.0A"  # the stronger model's answer is kept
    assert [c["model"] for c in client.calls] == ["claude-haiku-5-5", "claude-sonnet-5-5"]
    assert client.calls[0]["_beta"] is False  # Haiku: no server-side fallbacks
    assert client.calls[1]["_beta"] is True and client.calls[1]["fallbacks"] == "default"
    assert client.calls[1]["output_config"]["effort"] == "low"  # the task's effort carries over
    events = [r for r in caplog.records if getattr(r, "llm_event", None) == "escalate"]
    assert len(events) == 1 and events[0].llm["from_model"] == "claude-haiku-5-5"
    assert events[0].llm["to_model"] == "claude-sonnet-5-5" and "confidence" in events[0].llm["reason"]


def test_confident_answer_is_not_escalated_and_threshold_is_configurable(fake, sheet, escalation, monkeypatch):
    client = fake(lambda p: response({**SHEET_PAYLOAD, "confidence": 0.7}))
    assert llm.classify_sheet(sheet).sheet_number == "P1.0A"
    assert len(client.calls) == 1
    monkeypatch.setenv("LLM_ESCALATE_BELOW", "0.8")
    monkeypatch.setenv("LLM_CACHE", "0")
    llm.classify_sheet(sheet)
    assert [c["model"] for c in client.calls[1:]] == ["claude-haiku-5-5", "claude-sonnet-5-5"]


@pytest.mark.parametrize(
    "first",
    [
        response(SHEET_PAYLOAD, stop_reason="refusal"),  # Haiku has no server-side fallback
        response("not json at all"),
        response({**SHEET_PAYLOAD, "sheet_number": None}),  # no sheet number read
        api_error(anthropic.BadRequestError, 400, "image could not be processed"),
    ],
)
def test_failures_and_invalid_answers_escalate(fake, sheet, escalation, first):
    client = fake(_by_model({"claude-haiku-5-5": first, "claude-sonnet-5-5": response(SHEET_PAYLOAD)}))
    assert llm.classify_sheet(sheet).sheet_number == "P1.0A"
    assert [c["model"] for c in client.calls] == ["claude-haiku-5-5", "claude-sonnet-5-5"]


def test_failed_escalation_keeps_the_first_answer(fake, sheet, escalation):
    unsure = {**SHEET_PAYLOAD, "confidence": 0.2}
    client = fake(_by_model({"claude-haiku-5-5": response(unsure),
                             "claude-sonnet-5-5": response(SHEET_PAYLOAD, stop_reason="refusal")}))
    meta = llm.classify_sheet(sheet)
    assert meta.sheet_number == "P1.0A" and meta.confidence == pytest.approx(0.2)
    assert len(client.calls) == 2


def test_no_escalation_from_the_top_tier_when_disabled_or_on_auth_failure(fake, sheet, escalation, monkeypatch):
    monkeypatch.setenv("LLM_CACHE", "0")
    unsure = {**SHEET_PAYLOAD, "confidence": 0.2}
    monkeypatch.setenv("LLM_MODEL_CLASSIFY", "claude-opus-5-5")
    client = fake(lambda p: response(unsure))
    assert llm.classify_sheet(sheet) is not None and len(client.calls) == 1  # nothing above Opus

    monkeypatch.setenv("LLM_MODEL_CLASSIFY", "claude-haiku-5-5")
    monkeypatch.setenv("LLM_ESCALATE", "0")
    client = fake(lambda p: response(unsure))
    assert llm.classify_sheet(sheet).confidence == pytest.approx(0.2) and len(client.calls) == 1

    monkeypatch.setenv("LLM_ESCALATE", "1")
    client = fake(lambda p: api_error(anthropic.AuthenticationError, 401, "invalid x-api-key"))
    assert llm.classify_sheet(sheet) is None and len(client.calls) == 1
    assert not llm.is_available()


def test_escalation_uses_the_document_budget(fake, tmp_path, escalation, monkeypatch):
    monkeypatch.setenv("LLM_MAX_CALLS_PER_DOC", "1")
    unsure = {**SHEET_PAYLOAD, "confidence": 0.2}
    client = fake(_by_model({"claude-haiku-5-5": response(unsure), "claude-sonnet-5-5": response(SHEET_PAYLOAD)}))
    page = make_sheet(tmp_path / "docA" / "pages" / "page_000.png")
    meta = llm.classify_sheet(page)
    assert meta.confidence == pytest.approx(0.2)  # no budget left to escalate: first answer kept
    assert [c["model"] for c in client.calls] == ["claude-haiku-5-5"]


def test_cache_is_keyed_by_model_so_tiers_replay_without_calls(fake, sheet, escalation, tmp_path):
    unsure = {**SHEET_PAYLOAD, "sheet_number": "P1.0B", "confidence": 0.3}
    client = fake(_by_model({"claude-haiku-5-5": response(unsure), "claude-sonnet-5-5": response(SHEET_PAYLOAD)}))
    assert llm.classify_sheet(sheet).sheet_number == "P1.0A"
    assert len(client.calls) == 2
    entries = [json.loads(f.read_text()) for f in (tmp_path / "llm_cache").rglob("*.json")]
    assert sorted(e["model"] for e in entries) == ["claude-haiku-5-5", "claude-sonnet-5-5"]
    assert llm.classify_sheet(sheet).sheet_number == "P1.0A"  # both tiers replayed from disk
    assert len(client.calls) == 2


def test_schedule_tile_with_unreadable_sizes_escalates_alone(fake, tmp_path, escalation):
    path = make_sheet(tmp_path / "doc" / "pages" / "page_015.png", sheet_number="P2.0")
    good = {"rows": [{"tag": "WC", "fixture_type": "water_closet", "description": "Water closet", "schedule": "S",
                      "connections": [{"system": "SAN", "size": '4"'}, {"system": "CW", "size": '1-1/4"'}]}]}
    smudged = {"rows": [{"tag": "LV", "fixture_type": "lavatory", "description": "Lavatory", "schedule": "S",
                         "connections": [{"system": "SAN", "size": "2??"}, {"system": "CW", "size": "illegible"}]}]}
    fixed = {"rows": [{"tag": "LV", "fixture_type": "lavatory", "description": "Lavatory", "schedule": "S",
                       "connections": [{"system": "SAN", "size": '2"'}, {"system": "CW", "size": '1/2"'}]}]}

    def haiku(params):
        return response(good if _tile_no(params) == 1 else smudged)

    client = fake(_by_model({"claude-haiku-5-5": haiku, "claude-sonnet-5-5": response(fixed)}))
    rows = llm.read_schedule(path)
    assert rows["WC"].connections == {"SAN": 4.0, "CW": 1.25}
    assert rows["LV"].connections == {"SAN": 2.0, "CW": 0.5}
    assert sorted(c["model"] for c in client.calls) == ["claude-haiku-5-5", "claude-haiku-5-5", "claude-sonnet-5-5"]


def test_symbol_batch_with_unsure_or_missing_answers_escalates(fake, escalation, monkeypatch):
    monkeypatch.setenv("LLM_CACHE", "0")
    crops = [symbol_crop("circle"), symbol_crop("square")]
    unsure = {"answers": [{"index": 1, "choice": "floor_drain", "confidence": 0.95},
                          {"index": 2, "choice": "cleanout", "confidence": 0.3}]}
    sure = {"answers": [{"index": 1, "choice": "floor_drain", "confidence": 0.9},
                        {"index": 2, "choice": "floor_sink", "confidence": 0.9}]}
    client = fake(_by_model({"claude-haiku-5-5": response(unsure), "claude-sonnet-5-5": response(sure)}))
    assert llm.classify_symbols(crops, ["floor_drain", "cleanout", "floor_sink"]) == ["floor_drain", "floor_sink"]
    assert [c["model"] for c in client.calls] == ["claude-haiku-5-5", "claude-sonnet-5-5"]

    missing = {"answers": [{"index": 1, "choice": "floor_drain", "confidence": 0.95}]}
    client = fake(_by_model({"claude-haiku-5-5": response(missing), "claude-sonnet-5-5": response(sure)}))
    assert llm.classify_symbols(crops, ["floor_drain", "cleanout", "floor_sink"]) == ["floor_drain", "floor_sink"]
    assert len(client.calls) == 2


def test_review_escalates_unreadable_verdicts_and_records_the_serving_model(fake, sheet, escalation):
    labels = _labels()[:2]
    unreadable = {"results": [
        {"index": 1, "text": '2"V', "size": '2"', "system": "VENT", "existing": False, "verdict": "confirmed", "confidence": 0.9},
        {"index": 2, "text": "", "size": None, "system": None, "existing": False, "verdict": "unreadable", "confidence": 0.9},
    ]}
    read = {"results": [
        {"index": 1, "text": '2"V', "size": '2"', "system": "VENT", "existing": False, "verdict": "confirmed", "confidence": 0.9},
        {"index": 2, "text": '1"HW', "size": '1"', "system": "HW", "existing": False, "verdict": "corrected", "confidence": 0.9},
    ]}
    client = fake(_by_model({"claude-haiku-5-5": response(unreadable), "claude-sonnet-5-5": response(read)}))
    out = llm.review_labels(sheet, (0, 0, 1224, 792), labels)
    assert [c["model"] for c in client.calls] == ["claude-haiku-5-5", "claude-sonnet-5-5"]
    assert out[1].size_in == 1.0 and out[1].extra["llm_review"]["model"] == "claude-sonnet-5-5"
    assert out[0].extra["llm_review"]["verdict"] == "confirmed"


def test_describe_sheet_reports_the_serving_models(fake, tmp_path, escalation):
    path = make_sheet(tmp_path / "doc" / "pages" / "page_014.png")
    payload = {"pipe_labels": [{"text": '2"V', "size": '2"', "system": "VENT", "existing": False, "x": 500, "y": 500}],
               "fixture_tags": []}
    fake(lambda p: response(payload))
    out = llm.describe_sheet_for_raster(path)
    assert out["model"] == "claude-haiku-5-5" and out["pipe_labels"]


# ----------------------------------------------------------------------------- real client data (robustness only)


@pytest.mark.skipif(not SCAN_SET.exists(), reason="client sample set not present")
def test_scan_set_raster_pages_prepare_cleanly(fake, tmp_path):
    """The client's raster set: title-block strip found, tiles legible, request well-formed."""
    import cv2

    client = fake(lambda p: response({**SHEET_PAYLOAD, "sheet_number": "P2.0", "sheet_type": "schedule"}))
    for index in (10, 15):
        arr = llm.render_pdf_page(SCAN_SET, index, dpi=150)
        assert arr.shape == (1650, 2550)
        regions = llm.find_title_block(arr)
        assert regions.right is not None and 0.80 * 2550 < regions.right[0] < 0.86 * 2550
        _, tiles = llm._analysis_tiles(arr, llm.get_config(), 150 / 72, min_dpi=llm.MIN_READABLE_DPI)
        assert 1 <= len(tiles) <= 4 and all(t.scale * 150 >= 125 for t in tiles)
        path = tmp_path / "scan_set" / "pages" / f"page_{index:03d}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(path), arr)
        meta = llm.classify_sheet(path)
        assert meta is not None and meta.sheet_number == "P2.0" and meta.analyze is False
    assert len(client.calls) == 2


# ----------------------------------------------------------------------------- live (opt-in)


@pytest.mark.skipif(not LIVE, reason="set TAKEOFF_LIVE_LLM=1 (and ANTHROPIC_API_KEY) to call the real API")
def test_live_classify_sheet(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_CACHE_DIR", str(tmp_path / "cache"))
    if not llm.is_available():
        pytest.skip("no ANTHROPIC_API_KEY configured")
    if SCAN_SET.exists():
        import cv2

        path = tmp_path / "doc" / "pages" / "page_015.png"
        path.parent.mkdir(parents=True)
        cv2.imwrite(str(path), llm.render_pdf_page(SCAN_SET, 15, dpi=150))
        expected = "P2.0"
    else:
        path = make_sheet(tmp_path / "doc" / "pages" / "page_000.png", sheet_number="P1.0")
        expected = "P1.0"
    meta = llm.classify_sheet(path)
    assert meta is not None and meta.sheet_number == expected and meta.discipline == "plumbing"
