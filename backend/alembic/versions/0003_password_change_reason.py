"""Why an account must choose a new password: a temporary one, or the password rules.

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-27

Adds ``users.password_change_reason`` (NULL, ``temporary`` or ``policy``). ``temporary``: the
account was created or reset by an admin (what ``must_change_password`` always meant before).
``policy``: the password the user signed in with no longer meets the install's password rules
(shorter than ``PASSWORD_MIN_LENGTH``, or on the common-password list), so the app asks for a
new one; nothing is checked until the user signs in, since only then is the password known.
Existing accounts that must change their password are marked ``temporary``.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("password_change_reason", sa.String(16), nullable=True))
    users = sa.table("users", sa.column("must_change_password", sa.Boolean),
                     sa.column("password_change_reason", sa.String))
    op.execute(users.update().where(users.c.must_change_password.is_(True)).values(password_change_reason="temporary"))


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.drop_column("password_change_reason")
