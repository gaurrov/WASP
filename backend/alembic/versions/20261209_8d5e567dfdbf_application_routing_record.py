"""application routing record

Nullable on purpose: applications created before automatic routing keep a null record and are
shown as "Route chosen by applicant (before automatic routing)".

Revision ID: 8d5e567dfdbf
Revises: f1a2b3c4d5e6
Create Date: 2026-12-09 07:59:16.231075

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "8d5e567dfdbf"
down_revision: str | None = "f1a2b3c4d5e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "applications",
        sa.Column("routing", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("applications", "routing")
