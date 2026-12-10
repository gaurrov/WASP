"""The notification centre (everyone's own messages) and the admin view of the outbox."""

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.audit import record_event
from app.auth import CurrentUser, require_roles
from app.config import get_settings
from app.db import get_db
from app.models import Notification, NotificationDelivery, User, WorkflowEvent
from app.models.enums import DeliveryStatus, UserRole
from app.notifications.channels import enabled_channels, outage_active, set_outage
from app.notifications.delivery import attempt_now, retry_delivery

router = APIRouter(tags=["notifications"])

DB = Annotated[Session, Depends(get_db)]
Admin = Annotated[User, Depends(require_roles(UserRole.ADMIN))]
PROBLEMS = (DeliveryStatus.FAILED, DeliveryStatus.DEAD)


class NotificationOut(BaseModel):
    id: uuid.UUID
    kind: str
    title: str
    body: str
    link: str | None
    application_id: uuid.UUID | None
    created_at: datetime
    read_at: datetime | None


class DeliveryOut(BaseModel):
    id: uuid.UUID
    channel: str
    status: DeliveryStatus
    attempts: int
    next_attempt_at: datetime | None
    last_error: str | None
    sent_at: datetime | None
    created_at: datetime
    notification_title: str
    notification_kind: str
    recipient: str
    # The rendered email, shown in the dev mailbox preview.
    subject: str
    body: str


class SkippedOut(BaseModel):
    kind: str
    title: str
    reason: str
    application_id: uuid.UUID | None
    created_at: datetime


class OutboxOut(BaseModel):
    counts: dict[str, int]
    backlog: int  # deliveries waiting to be sent now or retried
    max_attempts: int
    channels: list[str]
    dev_mailbox_in_use: bool
    outage_simulated: bool
    can_simulate_outage: bool
    problems: list[DeliveryOut]  # failed and dead, newest first
    mailbox: list[DeliveryOut]  # recent emails
    skipped: list[SkippedOut]  # notifications with nobody to tell


class OutageIn(BaseModel):
    broken: bool


def _mine(user: User):
    return Notification.recipient_user_id == user.id


@router.get("/notifications", response_model=list[NotificationOut])
def list_notifications(
    user: CurrentUser,
    db: DB,
    unread: bool = False,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[Notification]:
    query = select(Notification).where(_mine(user))
    if unread:
        query = query.where(Notification.read_at.is_(None))
    return list(
        db.scalars(
            query.order_by(Notification.created_at.desc(), Notification.id)
            .limit(limit)
            .offset(offset)
        )
    )


@router.get("/notifications/unread-count")
def unread_count(user: CurrentUser, db: DB) -> dict[str, int]:
    n = db.scalar(select(func.count()).where(_mine(user), Notification.read_at.is_(None)))
    return {"unread": n or 0}


@router.post("/notifications/read-all")
def read_all(user: CurrentUser, db: DB) -> dict[str, int]:
    result = db.execute(
        update(Notification)
        .where(_mine(user), Notification.read_at.is_(None))
        .values(read_at=func.now())
    )
    db.commit()
    return {"marked": result.rowcount or 0}


@router.post("/notifications/{notification_id}/read", response_model=NotificationOut)
def mark_read(notification_id: uuid.UUID, user: CurrentUser, db: DB) -> Notification:
    notification = db.scalar(
        select(Notification).where(Notification.id == notification_id, _mine(user))
    )
    if notification is None:
        raise HTTPException(status_code=404, detail="Notification not found")
    if notification.read_at is None:
        notification.read_at = func.now()
        db.commit()
        db.refresh(notification)
    return notification


# --- Admin: the outbox --------------------------------------------------------------------


def _delivery_out(row: tuple[NotificationDelivery, Notification, User | None]) -> DeliveryOut:
    delivery, notification, recipient = row
    rendered: dict[str, Any] = delivery.rendered
    # An expert has no login, so the address was stored with the delivery.
    to = recipient.email if recipient is not None else rendered.get("to", "")
    return DeliveryOut(
        id=delivery.id,
        channel=delivery.channel,
        status=delivery.status,
        attempts=delivery.attempts,
        next_attempt_at=delivery.next_attempt_at,
        last_error=delivery.last_error,
        sent_at=delivery.sent_at,
        created_at=delivery.created_at,
        notification_title=notification.title,
        notification_kind=notification.kind,
        recipient=to,
        subject=rendered.get("subject", notification.title),
        body=rendered.get("body", notification.body),
    )


def _deliveries(db: Session, *conditions, limit: int):
    return db.execute(
        select(NotificationDelivery, Notification, User)
        .join(Notification, Notification.id == NotificationDelivery.notification_id)
        .outerjoin(User, User.id == Notification.recipient_user_id)
        .where(*conditions)
        .order_by(NotificationDelivery.created_at.desc())
        .limit(limit)
    )


@router.get("/notifications/outbox", response_model=OutboxOut)
def outbox(_: Admin, db: DB) -> OutboxOut:
    counts = {s.value: 0 for s in DeliveryStatus}
    for status, n in db.execute(
        select(NotificationDelivery.status, func.count()).group_by(NotificationDelivery.status)
    ):
        counts[status.value] = n
    channels = [c.name for c in enabled_channels()]
    skipped = db.scalars(
        select(WorkflowEvent)
        .where(WorkflowEvent.event_type == "notification_skipped")
        .order_by(WorkflowEvent.created_at.desc())
        .limit(10)
    )
    return OutboxOut(
        counts=counts,
        backlog=counts["pending"] + counts["failed"],
        max_attempts=get_settings().notify_max_attempts,
        channels=channels,
        dev_mailbox_in_use="dev_mailbox" in channels,
        outage_simulated=outage_active(),
        can_simulate_outage=get_settings().env == "dev" and "dev_mailbox" in channels,
        problems=[
            _delivery_out(r)
            for r in _deliveries(db, NotificationDelivery.status.in_(PROBLEMS), limit=25)
        ],
        mailbox=[_delivery_out(r) for r in _deliveries(db, limit=10)],
        skipped=[
            SkippedOut(
                kind=e.payload.get("kind", ""),
                title=e.payload.get("title", ""),
                reason=e.payload.get("reason", ""),
                application_id=e.application_id,
                created_at=e.created_at,
            )
            for e in skipped
        ],
    )


@router.post("/notifications/deliveries/{delivery_id}/retry", response_model=DeliveryOut)
def retry(delivery_id: uuid.UUID, user: Admin, db: DB) -> DeliveryOut:
    delivery = db.scalar(
        select(NotificationDelivery).where(NotificationDelivery.id == delivery_id).with_for_update()
    )
    if delivery is None:
        raise HTTPException(status_code=404, detail="Delivery not found")
    if delivery.status not in (*PROBLEMS, DeliveryStatus.PENDING):
        raise HTTPException(status_code=409, detail="Only failed or dead deliveries can be retried")
    if delivery.status != DeliveryStatus.PENDING:
        retry_delivery(db, delivery, user.id)
    db.commit()
    (row,) = _deliveries(db, NotificationDelivery.id == delivery.id, limit=1)
    return _delivery_out(row)


@router.post("/notifications/dev-mailbox/outage")
def simulate_outage(body: OutageIn, user: Admin, db: DB) -> dict[str, bool]:
    """Dev only: make the dev mailbox fail (or recover), to show retries, dead rows and retry."""
    if get_settings().env != "dev":
        raise HTTPException(status_code=403, detail="Simulated outages are only allowed in dev")
    set_outage(body.broken)
    record_event(db, "notification_outage_simulated", actor_id=user.id, broken=body.broken)
    db.commit()
    return {"outage_simulated": body.broken}


@router.post("/notifications/deliveries/{delivery_id}/attempt", response_model=DeliveryOut)
def attempt(delivery_id: uuid.UUID, user: Admin, db: DB) -> DeliveryOut:
    """Dev only: try a failed delivery now, skipping its backoff. Counts as an attempt, so a few
    of these on a broken mailbox end in `dead` within seconds."""
    if get_settings().env != "dev":
        raise HTTPException(status_code=403, detail="Trying early is only allowed in dev")
    delivery = db.scalar(
        select(NotificationDelivery).where(NotificationDelivery.id == delivery_id).with_for_update()
    )
    if delivery is None:
        raise HTTPException(status_code=404, detail="Delivery not found")
    if delivery.status != DeliveryStatus.FAILED:
        raise HTTPException(status_code=409, detail="Only a delivery that is retrying can be tried")
    attempt_now(db, delivery)
    db.commit()
    (row,) = _deliveries(db, NotificationDelivery.id == delivery.id, limit=1)
    return _delivery_out(row)
