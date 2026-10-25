"""Per-project settings (stored as JSON on ``projects.settings``)."""
from __future__ import annotations

import logging
import math

from app.models import Project
from app.schemas import MaterialRule, ProjectSettings
from app.services import validation
from app.services.errors import InvalidInput
from app.takeoff import catalog

log = logging.getLogger(__name__)


def load(project: Project) -> ProjectSettings:
    """Stored settings (schema defaults for anything missing; tolerant of stale keys)."""
    raw = project.settings if isinstance(project.settings, dict) else {}
    try:
        return ProjectSettings.model_validate(raw)
    except Exception:
        log.warning("Project %s has invalid stored settings; using defaults", project.id)
        return ProjectSettings()


def default_materials() -> list[MaterialRule]:
    """``app.takeoff.catalog.default_materials()`` as API models."""
    rules = catalog.default_materials()
    return [r if isinstance(r, MaterialRule) else MaterialRule.model_validate(r) for r in rules]


def load_effective(project: Project) -> ProjectSettings:
    """Settings as the UI / takeoff should see them: empty materials -> catalog defaults."""
    s = load(project)
    if not s.materials:
        s = s.model_copy(update={"materials": default_materials()})
    return s


def validate(s: ProjectSettings) -> ProjectSettings:
    if not math.isfinite(s.waste_factor_pct) or not 0 <= s.waste_factor_pct <= 100:
        raise InvalidInput("waste_factor_pct must be between 0 and 100")
    if not math.isfinite(s.hanger_spacing_ft) or s.hanger_spacing_ft < 0:
        raise InvalidInput("hanger_spacing_ft must be >= 0")
    for h in s.hanger_rules or []:
        if h.min_size_in > h.max_size_in:
            raise InvalidInput(f"Hanger rule '{h.name}': min_size_in > max_size_in")
    for m in s.materials:
        validation.system_code(m.system)
        if m.min_size_in > m.max_size_in:
            raise InvalidInput(f"Material '{m.material}': min_size_in > max_size_in")
        if m.stick_length_ft <= 0:
            raise InvalidInput(f"Material '{m.material}': stick_length_ft must be > 0")
        if m.unit_cost_per_ft < 0:
            raise InvalidInput(f"Material '{m.material}': unit_cost_per_ft must be >= 0")
    # Cost-map keys are not restricted to the vocabularies (the takeoff engine may price
    # extra line types, e.g. hangers); only the values are checked.
    for cost in (*s.fitting_unit_cost.values(), *s.fixture_unit_cost.values()):
        if not math.isfinite(cost) or cost < 0:
            raise InvalidInput("Unit costs must be finite and >= 0")
    overrides = validation.merge_style_overrides({}, s.style_overrides)
    return s.model_copy(
        update={
            "materials": [m.model_copy(update={"system": validation.system_code(m.system)}) for m in s.materials],
            "style_overrides": overrides,
        }
    )


def save(project: Project, s: ProjectSettings) -> ProjectSettings:
    s = validate(s)
    if s.spec_rule_edits is None:  # not sent (e.g. an older client): keep the stored rule edits
        s = s.model_copy(update={"spec_rule_edits": load(project).spec_rule_edits})
    if s.vertical_heights is None:  # not sent (e.g. an older client): keep the stored heights
        s = s.model_copy(update={"vertical_heights": load(project).vertical_heights})
    project.settings = s.model_dump(mode="json")
    return s
