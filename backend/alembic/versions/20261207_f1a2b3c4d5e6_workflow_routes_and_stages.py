"""workflow routes and committee stages

Revision ID: f1a2b3c4d5e6
Revises: de01ac060c69
Create Date: 2026-12-07 20:55:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f1a2b3c4d5e6"
down_revision: str | None = "de01ac060c69"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "applications",
        sa.Column(
            "workflow_route",
            sa.String(length=32),
            nullable=False,
            server_default="scrutiny_only",
        ),
    )


def downgrade() -> None:
    op.drop_column("applications", "workflow_route")
