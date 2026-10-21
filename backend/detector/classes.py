"""Class vocabulary of the symbol detector.

Every class is either a fixture type (``app.systems.FIXTURE_TYPES`` code, ``other``
excluded) or an inline pipe component (``app.pipeline.symbol_detector.COMPONENT_TYPES``).
A trained model knows the subset it saw examples of; its own list is in its metadata.
"""
from __future__ import annotations

from typing import Optional

from app.pipeline.symbol_detector import COMPONENT_TYPES
from app.systems import FIXTURE_TYPES

FIXTURE_CLASSES: tuple[str, ...] = tuple(c for c in FIXTURE_TYPES if c != "other")
ALL_CLASSES: tuple[str, ...] = FIXTURE_CLASSES + tuple(c for c in COMPONENT_TYPES if c not in FIXTURE_CLASSES)

#: Other spellings of component types that review items may carry.
ALIASES: dict[str, str] = {
    "valve_gate": "gate_valve", "gv": "gate_valve",
    "valve_ball": "ball_valve", "bv": "ball_valve",
    "valve_check": "check_valve", "cv": "check_valve",
    "valve_balancing": "balancing_valve", "circuit_setter": "balancing_valve", "cbv": "balancing_valve",
    "pt": "pt_port", "p/t": "pt_port", "pressure_temperature_port": "pt_port", "pete_plug": "pt_port",
    "y_strainer": "strainer", "inline_cleanout": "cleanout", "in_line_cleanout": "cleanout",
}


def normalize(item_type: Optional[str]) -> Optional[str]:
    """A review item's type as a detector class, or None (unknown / ``other``)."""
    if not item_type:
        return None
    t = str(item_type).strip().lower().replace("-", "_").replace(" ", "_")
    t = ALIASES.get(t, t)
    return t if t in ALL_CLASSES else None
