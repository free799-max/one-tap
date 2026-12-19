"""add OneTap self update setting

Revision ID: c4e8a1b6d9f2
Revises: b7d3e9f1a2c4
Create Date: 2026-12-19 00:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c4e8a1b6d9f2"
down_revision: Union[str, None] = "b7d3e9f1a2c4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "system_config",
        sa.Column(
            "onetap_auto_update_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade() -> None:
    op.drop_column("system_config", "onetap_auto_update_enabled")
