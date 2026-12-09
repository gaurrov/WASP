"""application assignee

Nullable: most cases are unassigned. The foreign key is named so the downgrade can drop it.

Revision ID: eec50e46bc68
Revises: 8d5e567dfdbf
Create Date: 2026-12-09 08:07:01.760452

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "eec50e46bc68"
down_revision: str | None = "8d5e567dfdbf"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FK_NAME = "fk_applications_assigned_to_id_users"


def upgrade() -> None:
    op.add_column("applications", sa.Column("assigned_to_id", sa.Uuid(), nullable=True))
    op.create_index(
        op.f("ix_applications_assigned_to_id"), "applications", ["assigned_to_id"], unique=False
    )
    op.create_foreign_key(FK_NAME, "applications", "users", ["assigned_to_id"], ["id"])


def downgrade() -> None:
    op.drop_constraint(FK_NAME, "applications", type_="foreignkey")
    op.drop_index(op.f("ix_applications_assigned_to_id"), table_name="applications")
    op.drop_column("applications", "assigned_to_id")
