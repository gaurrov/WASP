import hashlib
import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Application, WorkflowEvent

GENESIS = "0" * 64
AUDIT_LOCK_CLASS = 26263


def _chain(application_id: uuid.UUID | None) -> Any:
    """Each case is its own chain; events with no case share the null chain."""
    if application_id is None:
        return WorkflowEvent.application_id.is_(None)
    return WorkflowEvent.application_id == application_id


def _plain(value: Any) -> Any:
    # JSONB stores whole floats as numerics, so 1e300 reads back as an int. Normalise both sides.
    if isinstance(value, float) and value.is_integer():
        return int(Decimal(repr(value)))
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


def canonical(event: Any) -> str:
    return json.dumps(
        {
            "id": str(event.id),
            "application_id": str(event.application_id) if event.application_id else None,
            "seq": event.seq,
            "event_type": event.event_type,
            "from_status": event.from_status,
            "to_status": event.to_status,
            "actor_id": str(event.actor_id) if event.actor_id else None,
            "payload": _plain(event.payload),
            "created_at": event.created_at.astimezone(UTC).isoformat(timespec="microseconds"),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )


def event_hash(prev: str, event: Any) -> str:
    return hashlib.sha256((prev + canonical(event)).encode()).hexdigest()


def record_event(
    db: Session,
    event_type: str,
    *,
    application_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
    from_status: str | None = None,
    to_status: str | None = None,
    **payload: Any,
) -> None:
    """Append to the audit log in the caller's transaction, so the event commits with the change."""
    # Serialise writers to one chain; released at commit or rollback. The two-key form is its own
    # keyspace: the workflow runner's case lock uses the one-key form on the same application id.
    key = str(application_id) if application_id else "global"
    if application_id is not None:
        # Take the case row's key-share lock first: the event's foreign key needs it anyway, and
        # a writer that already holds the row FOR UPDATE then reaches the chain lock unopposed.
        # Taking the chain lock first deadlocked against such writers.
        db.execute(
            select(Application.id)
            .where(Application.id == application_id)
            .with_for_update(read=True, key_share=True)
        )
    db.execute(select(func.pg_advisory_xact_lock(AUDIT_LOCK_CLASS, func.hashtext(key))))
    tail = db.execute(
        select(WorkflowEvent.seq, WorkflowEvent.hash)
        .where(_chain(application_id))
        .order_by(WorkflowEvent.seq.desc())
        .limit(1)
    ).first()
    event = WorkflowEvent(
        id=uuid.uuid4(),
        created_at=datetime.now(UTC),
        application_id=application_id,
        seq=(tail.seq if tail else 0) + 1,
        prev_hash=tail.hash if tail else GENESIS,
        event_type=event_type,
        actor_id=actor_id,
        from_status=from_status,
        to_status=to_status,
        payload=payload,
    )
    event.hash = event_hash(event.prev_hash, event)
    db.add(event)


def verify_chain(db: Session, application_id: uuid.UUID | None) -> dict[str, Any]:
    """Re-hash one chain in order and report the first event that doesn't link or recompute."""
    rows = db.scalars(
        select(WorkflowEvent).where(_chain(application_id)).order_by(WorkflowEvent.seq)
    ).all()
    prev = GENESIS
    for checked, event in enumerate(rows, start=1):
        expected = event_hash(prev, event)
        if event.prev_hash != prev or event.hash != expected:
            broken = {
                "event_id": str(event.id),
                "seq": event.seq,
                "expected": expected,
                "stored": event.hash,
            }
            return {"intact": False, "checked": checked, "head_hash": None, "broken": broken}
        prev = event.hash
    return {"intact": True, "checked": len(rows), "head_hash": prev, "broken": None}
