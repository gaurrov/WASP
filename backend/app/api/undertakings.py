"""Undertakings: the conditions of an approval, the institution's evidence, and staff review.

Reviewing evidence is a decision about one condition. It never changes the application's status:
an approved case stays approved, and revoking an approval is outside this module.
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.applications import load_application
from app.audit import record_event
from app.auth import CurrentUser, require_roles
from app.db import get_db
from app.models import Undertaking, User
from app.models.enums import UndertakingStatus, UserRole
from app.monitoring.tasks import request_scan
from app.notifications import producers
from app.undertakings import state

router = APIRouter(tags=["undertakings"])

DB = Annotated[Session, Depends(get_db)]
Staff = Annotated[
    User,
    Depends(require_roles(UserRole.REVIEWER, UserRole.ADMIN, UserRole.COMPETENT_AUTHORITY)),
]


class UndertakingOut(BaseModel):
    id: uuid.UUID
    position: int
    text: str
    category: str
    severity: str
    evidence_doc_type: str
    due_at: datetime
    state: str  # open, submitted, accepted, waived, or overdue while open past due
    submitted_at: datetime | None
    reviewed_at: datetime | None
    review_note: str | None


FIELDS = (
    "id",
    "position",
    "text",
    "category",
    "severity",
    "evidence_doc_type",
    "due_at",
    "submitted_at",
    "reviewed_at",
    "review_note",
)


def _out(u: Undertaking, now: datetime) -> UndertakingOut:
    return UndertakingOut(state=state(u, now), **{f: getattr(u, f) for f in FIELDS})


class ReviewIn(BaseModel):
    outcome: Literal["accept", "reject", "waive"]
    # Required for anything but an accept: the institution is told why it was sent back.
    note: str = Field(default="", max_length=2000)


@router.get("/applications/{application_id}/undertakings", response_model=list[UndertakingOut])
def list_undertakings(application_id: uuid.UUID, user: CurrentUser, db: DB) -> list[UndertakingOut]:
    application = load_application(db, application_id, user)
    rows = db.scalars(
        select(Undertaking)
        .where(Undertaking.application_id == application.id)
        .order_by(Undertaking.position)
    )
    now = datetime.now(UTC)
    return [_out(u, now) for u in rows]


@router.post(
    "/applications/{application_id}/undertakings/{undertaking_id}/review",
    response_model=UndertakingOut,
)
def review_undertaking(
    application_id: uuid.UUID,
    undertaking_id: uuid.UUID,
    body: ReviewIn,
    user: Staff,
    db: DB,
) -> UndertakingOut:
    application = load_application(db, application_id, user)
    u = db.get(Undertaking, undertaking_id, with_for_update=True)
    if u is None or u.application_id != application.id:
        raise HTTPException(status_code=404, detail="Condition not found")
    if body.outcome == "waive" and user.role != UserRole.COMPETENT_AUTHORITY:
        raise HTTPException(status_code=403, detail="Only the competent authority can waive")
    note = body.note.strip()
    if body.outcome != "accept" and len(note) < 5:
        raise HTTPException(status_code=422, detail="Give a note of at least 5 characters")
    if body.outcome == "waive":
        if u.status in (UndertakingStatus.ACCEPTED, UndertakingStatus.WAIVED):
            raise HTTPException(status_code=409, detail="This condition is already closed")
    elif u.status != UndertakingStatus.SUBMITTED:
        raise HTTPException(status_code=409, detail="No evidence has been submitted for review")

    now = datetime.now(UTC)
    u.status = {
        "accept": UndertakingStatus.ACCEPTED,
        "reject": UndertakingStatus.OPEN,  # back to the institution; the old evidence stays on file
        "waive": UndertakingStatus.WAIVED,
    }[body.outcome]
    u.reviewed_by, u.reviewed_at, u.review_note = user.id, now, note or None
    record_event(
        db,
        "undertaking_reviewed",
        application_id=application.id,
        actor_id=user.id,
        undertaking_id=str(u.id),
        outcome=body.outcome,
        note=note,
        document_id=str(u.evidence_document_id) if u.evidence_document_id else None,
    )
    producers.undertaking_reviewed(
        db, application, u.text, body.outcome, note, f"{u.id}:{body.outcome}:{now.isoformat()}"
    )
    db.commit()
    request_scan(application.id)
    return _out(u, now)
