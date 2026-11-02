"""Server errors that reach a toast read as sentences with a next step (DESIGN_SYSTEM §7)."""
from __future__ import annotations

import pytest

from app.api.projects import _clean
from app.benchmark.parse import EXCEL_UNREADABLE
from app.schemas import ScaleSet
from app.services.errors import InvalidInput
from app.services.scales import parse_preset, resolve_scale_request


def _message(fn, *args, **kwargs) -> str:
    with pytest.raises(InvalidInput) as e:
        fn(*args, **kwargs)
    return str(e.value)


def test_project_fields():
    assert _message(_clean, None, "name", required=True) == "Enter a project name."
    assert _message(_clean, "   ", "name", required=True) == "Enter a project name."
    assert _message(_clean, "x" * 301, "client") == "Use a shorter client name, up to 300 characters."
    assert _message(_clean, "x" * 20_001, "notes", limit=20_000) == "Use shorter notes, up to 20,000 characters."
    assert _clean("  ", "client") is None and _clean(" Redwood ", "name", required=True) == "Redwood"


def test_scale_messages():
    assert _message(parse_preset, "x") == "Couldn’t read the scale “x”. Enter it like 1/4\" = 1'-0\"."
    assert _message(resolve_scale_request, ScaleSet(p1=(10, 10), p2=(10.2, 10), distance_ft=5)) \
        == "Pick two points farther apart."
    assert _message(resolve_scale_request, ScaleSet(p1=(0, 0), p2=(1000, 0), distance_ft=0.0001)) \
        == "That scale is out of range. Check the distance you entered."
    assert _message(resolve_scale_request, ScaleSet(p1=(0, 0), p2=(100, 0), distance_ft=0)) \
        == "Enter a distance greater than zero."


def test_excel_message_says_what_to_do():
    assert EXCEL_UNREADABLE.startswith("Couldn’t read this Excel file.") and EXCEL_UNREADABLE.endswith("again.")
