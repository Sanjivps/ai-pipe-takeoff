"""app.services.takeoff_cache on its own: the saved entries, the TTL and the warmer."""
from __future__ import annotations

import json
import threading
import time

import pytest

from app.config import reset_settings
from app.services import takeoff_cache as tc

PID = "a" * 32
KEY = ("sqlite://", 7, "2026-10-01 10:00:00", "None", "2026-10-01 10:00:00", "{}")
FACTS = tc.TakeoffFacts(digest="d" * 64, measured_pipe_ft=120.5, vertical_pipe_ft=10.0, items_to_review=3)


@pytest.fixture(autouse=True)
def _isolated(data_dir):
    reset_settings()
    (data_dir / "projects" / PID).mkdir(parents=True)
    tc.stop()
    tc.clear()
    yield
    tc.stop()
    tc.clear()
    reset_settings()


def test_saved_entry_is_reused_for_the_same_data_and_code(data_dir):
    tc.put(PID, KEY, FACTS)
    tc.clear(persisted=False)  # a new process
    assert tc.get(PID, KEY) == FACTS
    tc.clear(persisted=False)
    assert tc.get(PID, (*KEY[:1], 8, *KEY[2:])) is None  # another data version


def test_saved_entry_of_other_code_or_a_broken_file_is_ignored(data_dir, monkeypatch):
    tc.put(PID, KEY, FACTS)
    tc.clear(persisted=False)
    monkeypatch.setattr(tc, "code_version", lambda: "next release")
    assert tc.get(PID, KEY) is None
    monkeypatch.undo()
    (data_dir / "projects" / PID / tc.FILE_NAME).write_text("{not json", encoding="utf-8")
    assert tc.get(PID, KEY) is None


def test_no_file_for_a_project_without_a_folder(data_dir):
    other = "b" * 32
    tc.put(other, KEY, FACTS)
    assert not (data_dir / "projects" / other).exists()
    assert tc.get(other, KEY) == FACTS  # still remembered in memory


def test_saved_file_holds_no_raw_key(data_dir):
    tc.put(PID, KEY, FACTS)
    raw = json.loads((data_dir / "projects" / PID / tc.FILE_NAME).read_text(encoding="utf-8"))
    assert raw["key"] == tc.key_digest(KEY) and "sqlite" not in json.dumps(raw)


def test_expired_entry_without_a_warmer_is_a_miss(monkeypatch):
    tc.put(PID, KEY, FACTS)
    monkeypatch.setattr(tc, "TTL_S", -1.0)
    assert tc.get(PID, KEY) is None


def test_expired_entry_with_a_warmer_is_served_and_refreshed_once(monkeypatch):
    calls: list[tuple[str, bool]] = []
    tc.start(lambda pid, force: calls.append((pid, force)))
    tc.put(PID, KEY, FACTS)
    monkeypatch.setattr(tc, "TTL_S", 0.05)
    time.sleep(0.1)
    for _ in range(5):
        assert tc.get(PID, KEY) == FACTS
    assert tc.wait_idle(5)
    assert calls == [(PID, True)]


def test_warmer_coalesces_quick_edits():
    calls: list[str] = []
    tc.start(lambda pid, force: calls.append(pid))
    for _ in range(4):
        assert tc.schedule([PID])
    time.sleep(tc.DEBOUNCE_S + 0.1)
    assert tc.wait_idle(5)
    assert calls == [PID]


def test_warmer_waits_for_a_request_that_is_building():
    started = threading.Event()
    tc.start(lambda pid, force: started.set())
    with tc.foreground():
        tc.schedule([PID], delay=0.0)
        assert not started.wait(0.3)  # the request's build goes first
    assert started.wait(5)


def test_schedule_without_a_warmer_does_nothing():
    assert tc.schedule([PID]) is False
    assert tc.wait_idle(0.1)
