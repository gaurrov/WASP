"""rule change proposals

Maker-checker for rule changes: an app-authored version is a new row with status `proposed`
and points at the version it changes. All columns are nullable, so existing YAML rows are
untouched (proposed_by IS NULL marks a YAML row). The foreign keys are named so the downgrade
can drop them.

Revision ID: 1c9680b7e13b
Revises: 7e33255df697
Create Date: 2026-12-10 03:41:26.905986

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "1c9680b7e13b"
down_revision: str | None = "7e33255df697"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PROPOSER_FK = "fk_compliance_rules_proposed_by_id_users"
DECIDER_FK = "fk_compliance_rules_decided_by_id_users"
BASED_ON_FK = "fk_compliance_rules_based_on_id"


def upgrade() -> None:
    op.add_column("compliance_rules", sa.Column("based_on_id", sa.Uuid(), nullable=True))
    op.add_column("compliance_rules", sa.Column("proposed_by", sa.Uuid(), nullable=True))
    op.add_column(
        "compliance_rules",
        sa.Column("proposed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("compliance_rules", sa.Column("change_reason", sa.Text(), nullable=True))
    op.add_column("compliance_rules", sa.Column("decided_by", sa.Uuid(), nullable=True))
    op.add_column(
        "compliance_rules",
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("compliance_rules", sa.Column("decision_reason", sa.Text(), nullable=True))
    op.create_foreign_key(
        BASED_ON_FK, "compliance_rules", "compliance_rules", ["based_on_id"], ["id"]
    )
    op.create_foreign_key(PROPOSER_FK, "compliance_rules", "users", ["proposed_by"], ["id"])
    op.create_foreign_key(DECIDER_FK, "compliance_rules", "users", ["decided_by"], ["id"])


def downgrade() -> None:
    # Proposals never went live; drop them so a rollback cannot resurrect them as live rules.
    op.execute(
        "DELETE FROM compliance_rules WHERE proposed_by IS NOT NULL AND status IN ('proposed', 'rejected')"
    )
    op.drop_constraint(DECIDER_FK, "compliance_rules", type_="foreignkey")
    op.drop_constraint(PROPOSER_FK, "compliance_rules", type_="foreignkey")
    op.drop_constraint(BASED_ON_FK, "compliance_rules", type_="foreignkey")
    op.drop_column("compliance_rules", "decision_reason")
    op.drop_column("compliance_rules", "decided_at")
    op.drop_column("compliance_rules", "decided_by")
    op.drop_column("compliance_rules", "change_reason")
    op.drop_column("compliance_rules", "proposed_at")
    op.drop_column("compliance_rules", "proposed_by")
    op.drop_column("compliance_rules", "based_on_id")
