"""Undertakings: conditions of approval the institution must evidence by a due date.

`create()` runs inside the decision's finalize node, in the same transaction as the decision, so
a case is never approved with conditions missing. Nothing here changes an application's status:
an approved case stays approved while its undertakings are open, overdue or under review. A
condition's overdue state is computed on read, never stored.
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.audit import record_event
from app.milestones import day_end
from app.models import Application, Undertaking
from app.models.enums import UndertakingStatus


def due_at_for(condition: dict[str, Any], decided_at: datetime) -> datetime:
    if condition.get("due_on"):
        return day_end(date.fromisoformat(condition["due_on"]))
    return decided_at + timedelta(days=condition["within_days"])


def create(
    db: Session,
    application: Application,
    conditions: list[dict[str, Any]],
    actor: uuid.UUID,
    decided_at: datetime,
) -> list[str]:
    rows = [
        Undertaking(
            application_id=application.id,
            position=i,
            text=c["text"],
            category=c["category"],
            severity=c["severity"],
            evidence_doc_type=c["evidence_doc_type"],
            due_at=due_at_for(c, decided_at),
            created_by=actor,
        )
        for i, c in enumerate(conditions)
    ]
    db.add_all(rows)
    db.flush()
    for u in rows:
        record_event(
            db,
            "undertaking_created",
            application_id=application.id,
            actor_id=actor,
            undertaking_id=str(u.id),
            text=u.text,
            due_at=u.due_at.isoformat(),
        )
    return [str(u.id) for u in rows]


def state(u: Undertaking, now: datetime | None = None) -> str:
    """open, submitted, accepted or waived, or overdue while open past its due time."""
    now = now or datetime.now(UTC)
    if u.status == UndertakingStatus.OPEN and now > u.due_at:
        return "overdue"
    return u.status.value
