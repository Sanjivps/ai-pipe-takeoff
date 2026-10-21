"""Shared pytest setup. Module-specific helpers live in tests/<module>_helpers.py."""
import os
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

# Never call the real LLM from tests unless explicitly requested.
if os.environ.get("TAKEOFF_LIVE_LLM") != "1":
    os.environ["ANTHROPIC_API_KEY"] = ""

FIXTURES = BACKEND / "tests" / "fixtures"
GENERATED = FIXTURES / "generated"


@pytest.fixture(scope="session")
def generated_dir() -> Path:
    return GENERATED


@pytest.fixture()
def data_dir(tmp_path, monkeypatch) -> Path:
    """Isolated DATA_DIR + SQLite DB for service tests."""
    d = tmp_path / "data"
    d.mkdir()
    monkeypatch.setenv("DATA_DIR", str(d))
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{d}/app.db")
    return d
