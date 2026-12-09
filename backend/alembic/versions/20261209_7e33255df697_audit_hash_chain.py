"""audit hash chain

Adds seq, prev_hash and hash to workflow_events. Existing rows are backfilled in chain order
(one chain per application, plus the null chain) with app.audit.event_hash, so the chain verifies
from the first event. Ordering inside a chain uses created_at then id, because events recorded in
one transaction share created_at and their true order is lost.

Revision ID: 7e33255df697
Revises: 1309eba4d535
Create Date: 2026-12-09 17:53:58.032100

"""

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC
from decimal import Decimal

import sqlalchemy as sa
from alembic import op

# The hash format is frozen here so later changes to app.audit can't change what this computes.
GENESIS = "0" * 64


def _plain(value):
    if isinstance(value, float) and value.is_integer():
        return int(Decimal(repr(value)))
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


def event_hash(prev: str, row: dict, seq: int) -> str:
    body = {
        "id": str(row["id"]),
        "application_id": str(row["application_id"]) if row["application_id"] else None,
        "seq": seq,
        "event_type": row["event_type"],
        "from_status": row["from_status"],
        "to_status": row["to_status"],
        "actor_id": str(row["actor_id"]) if row["actor_id"] else None,
        "payload": _plain(row["payload"]),
        "created_at": row["created_at"].astimezone(UTC).isoformat(timespec="microseconds"),
    }
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256((prev + canonical).encode()).hexdigest()

revision: str = "7e33255df697"
down_revision: str | None = "1309eba4d535"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("workflow_events", sa.Column("seq", sa.BigInteger(), nullable=True))
    op.add_column("workflow_events", sa.Column("prev_hash", sa.String(64), nullable=True))
    op.add_column("workflow_events", sa.Column("hash", sa.String(64), nullable=True))

    conn = op.get_bind()
    rows = conn.execute(
        sa.text(
            "SELECT id, application_id, event_type, from_status, to_status, actor_id, payload, "
            "created_at FROM workflow_events "
            "ORDER BY application_id NULLS FIRST, created_at, id"
        )
    ).mappings()
    prev: dict = {}
    seq: dict = {}
    for row in rows:
        key = row["application_id"]
        seq[key] = seq.get(key, 0) + 1
        prev_hash = prev.get(key, GENESIS)
        digest = event_hash(prev_hash, row, seq[key])
        conn.execute(
            sa.text(
                "UPDATE workflow_events SET seq = :seq, prev_hash = :prev, hash = :hash "
                "WHERE id = :id"
            ),
            {"seq": seq[key], "prev": prev_hash, "hash": digest, "id": row["id"]},
        )
        prev[key] = digest

    op.alter_column("workflow_events", "seq", nullable=False)
    op.alter_column("workflow_events", "prev_hash", nullable=False)
    op.alter_column("workflow_events", "hash", nullable=False)
    op.create_unique_constraint(
        "uq_workflow_events_chain_seq", "workflow_events", ["application_id", "seq"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_workflow_events_chain_seq", "workflow_events", type_="unique")
    op.drop_column("workflow_events", "hash")
    op.drop_column("workflow_events", "prev_hash")
    op.drop_column("workflow_events", "seq")
