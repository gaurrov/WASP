"""case_milestones

Revision ID: 8bed7b9ce1de
Revises: eec50e46bc68
Create Date: 2026-12-09 08:45:40.941290

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '8bed7b9ce1de'
down_revision: str | None = 'eec50e46bc68'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Reviewed: new table, so no backfill is needed. Cases already at a committee stage get
    # their milestones the first time they are touched (ensure_stage_milestones), and the advance
    # gate treats "no rows" as "everything missing".
    op.create_table('case_milestones',
    sa.Column('application_id', sa.Uuid(), nullable=False),
    sa.Column('stage', sa.String(length=32), nullable=False),
    sa.Column('kind', sa.String(length=64), nullable=False),
    sa.Column('position', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('status', sa.Enum('pending', 'done', 'voided', name='milestonestatus', native_enum=False, length=32), server_default='pending', nullable=False),
    sa.Column('round', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.Column('due_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('completed_by', sa.Uuid(), nullable=True),
    sa.Column('data', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['application_id'], ['applications.id'], name='fk_case_milestones_application_id_applications'),
    sa.ForeignKeyConstraint(['completed_by'], ['users.id'], name='fk_case_milestones_completed_by_users'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('application_id', 'stage', 'round', 'kind', name='uq_case_milestones_app_stage_round_kind')
    )
    op.create_index(op.f('ix_case_milestones_application_id'), 'case_milestones', ['application_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_case_milestones_application_id'), table_name='case_milestones')
    op.drop_table('case_milestones')
