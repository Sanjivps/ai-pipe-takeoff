"""Projects made before hangers were spaced per material keep the spacing they had.

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-24

Data only, no schema change. This release counts hangers at each material's code spacing
(``ProjectSettings.hanger_rules`` unset = ``app.takeoff.catalog.default_hanger_rules``) and
leaves pipe below the slab unhung. A project that already existed would otherwise change its
hanger quantities on upgrade (and its approval would read "changed since" with nothing in its
Activity to say why), and the hanger spacing an estimator set for it would be overridden for
every material the rules cover. So each existing project whose settings say nothing about it
gets what it had: one spacing for all pipe (``hanger_rules = []``, its ``hanger_spacing_ft``)
and hangers on all pipe (``hangers_below_slab = true``). The estimator turns per-material
spacing on in Settings > Hangers. Projects created after this revision get the new defaults.

The rows are rewritten in the upgrade's transaction (one small JSON update per project).
Downgrade leaves the settings as they are (the older code ignores the two keys).
"""
from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

#: What release 1 did, written out so the project keeps doing it.
LEGACY_HANGERS = {"hanger_rules": [], "hangers_below_slab": True}


def legacy_settings(raw: object) -> dict | None:
    """The project's settings with the release-1 hanger behaviour made explicit, or ``None``
    when nothing needs writing (already says how to space hangers, or unreadable)."""
    if isinstance(raw, (str, bytes)):
        try:
            raw = json.loads(raw or "{}")
        except ValueError:
            return None
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        return None
    missing = {k: v for k, v in LEGACY_HANGERS.items() if k not in raw}
    if not missing:
        return None
    return {**raw, **missing}


def upgrade() -> None:
    projects = sa.table("projects", sa.column("id", sa.String), sa.column("settings", sa.JSON))
    conn = op.get_bind()
    for pid, raw in conn.execute(sa.select(projects.c.id, projects.c.settings)).all():
        new = legacy_settings(raw)
        if new is not None:
            conn.execute(projects.update().where(projects.c.id == pid).values(settings=new))


def downgrade() -> None:
    pass
