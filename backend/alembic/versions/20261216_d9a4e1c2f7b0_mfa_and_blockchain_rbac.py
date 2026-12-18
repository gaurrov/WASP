"""Add TOTP MFA fields on users and immutable rbac_blocks ledger table.

Revision ID: d9a4e1c2f7b0
Revises: 0643ce03aff5
Create Date: 2026-12-16
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "d9a4e1c2f7b0"
down_revision = "0643ce03aff5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("mfa_enabled", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.add_column("users", sa.Column("mfa_secret", sa.String(length=64), nullable=True))
    op.add_column("users", sa.Column("mfa_backup_codes", postgresql.JSONB(), nullable=True))

    op.create_table(
        "rbac_blocks",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("block_index", sa.Integer(), nullable=False),
        sa.Column("prev_hash", sa.String(length=64), nullable=False),
        sa.Column("merkle_root", sa.String(length=64), nullable=False),
        sa.Column("block_hash", sa.String(length=64), nullable=False),
        sa.Column("signature", sa.String(length=64), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("actor_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column(
            "target_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True
        ),
        sa.Column("role", sa.String(length=64), nullable=False),
        sa.Column("permissions", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("reason", sa.String(length=512), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_rbac_blocks_block_index", "rbac_blocks", ["block_index"], unique=True)
    op.create_index("ix_rbac_blocks_block_hash", "rbac_blocks", ["block_hash"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_rbac_blocks_block_hash", table_name="rbac_blocks")
    op.drop_index("ix_rbac_blocks_block_index", table_name="rbac_blocks")
    op.drop_table("rbac_blocks")
    op.drop_column("users", "mfa_backup_codes")
    op.drop_column("users", "mfa_secret")
    op.drop_column("users", "mfa_enabled")
