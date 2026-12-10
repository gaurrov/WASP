"""notify() and resolve_recipients(): the only way a notification is created.

Both work in the caller's transaction and never commit. A duplicate `dedupe_key` is a no-op, so
producers can be careless about repeats (a scan running twice, a task retried).
"""

import logging
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime

from sqlalchemy import event, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.audit import record_event
from app.config import get_settings
from app.models import Alert, Application, Notification, NotificationDelivery, User
from app.models.enums import DeliveryStatus, UserRole
from app.notifications.channels import enabled_channels
from app.queues import STAFF_OWNERS, OwnerRole, owner_of

log = logging.getLogger(__name__)

QUEUED_FLAG = "notify_queued"  # on Session.info: this transaction queued mail to deliver


# --- Who ----------------------------------------------------------------------------------


def _active(db: Session, *conditions) -> list[User]:
    return list(db.scalars(select(User).where(User.is_active, *conditions).order_by(User.email)))


def institution_users(db: Session, application: Application) -> list[User]:
    return _active(
        db,
        User.role == UserRole.INSTITUTION,
        User.institution_id == application.institution_id,
    )


def staff_pool(db: Session, role: OwnerRole) -> list[User]:
    return _active(db, User.role == UserRole(role.value))


def holder_or_pool(db: Session, application: Application, role: OwnerRole) -> list[User]:
    """The person holding the case if one validly does, otherwise everyone who could take it."""
    holder = owner_of(application)
    if holder.role == role and holder.user_id is not None:
        person = db.get(User, holder.user_id)
        if person is not None:
            return [person]
    return staff_pool(db, role)


AUDIENCE_ROLE = {
    "institution": OwnerRole.INSTITUTION,
    "reviewer": OwnerRole.REVIEWER,
    "committee": OwnerRole.COMMITTEE_OFFICER,
    "authority": OwnerRole.COMPETENT_AUTHORITY,
}


def resolve_recipients(
    db: Session, application: Application, audience: str, *, escalate: bool = False
) -> list[User]:
    """Who hears about something. `audience` is an alert audience ("institution", "reviewer",
    "committee") or "owner" for whoever's turn the case's stage says it is. Escalations also
    reach the administrators."""
    role = owner_of(application).role if audience == "owner" else AUDIENCE_ROLE[audience]
    if role == OwnerRole.INSTITUTION:
        people = institution_users(db, application)
    elif role in STAFF_OWNERS:
        people = holder_or_pool(db, application, role)
    else:
        people = []  # the system, or nobody: decided cases have no owner to tell
    if escalate:
        people = people + _active(db, User.role == UserRole.ADMIN)
    seen: set[uuid.UUID] = set()
    return [p for p in people if not (p.id in seen or seen.add(p.id))]


# --- Writing ------------------------------------------------------------------------------


def render_email(title: str, body: str, link: str | None) -> tuple[str, str]:
    text = body
    if link:
        text += f"\n\nOpen it in WASP: {get_settings().public_base_url.rstrip('/')}{link}"
    return title, text + "\n\nYou get this message because of your role in WASP."


def notify(
    db: Session,
    kind: str,
    recipients: Iterable[User],
    *,
    title: str,
    body: str,
    dedupe_key: str,
    link: str | None = None,
    application: Application | None = None,
    alert: Alert | None = None,
    email: bool = True,
    skip_if_empty: bool = True,
) -> list[Notification]:
    """Write one notification per recipient, and an outbox row per outgoing channel.

    Returns only the notifications that are new. With nobody to tell, records a
    `notification_skipped` event (the admin Delivery tab lists these) instead of raising.
    """
    people = list(recipients)
    app_id = application.id if application else None
    if not people:
        if skip_if_empty:
            record_event(
                db,
                "notification_skipped",
                application_id=app_id,
                kind=kind,
                title=title,
                reason="No one to notify",
            )
        return []
    channels = enabled_channels() if email else []
    subject, text = render_email(title, body, link)
    created: list[Notification] = []
    for person in people:
        stmt = (
            pg_insert(Notification)
            .values(
                id=uuid.uuid4(),
                recipient_user_id=person.id,
                institution_id=application.institution_id if application else None,
                application_id=app_id,
                alert_id=alert.id if alert else None,
                kind=kind,
                title=title[:255],
                body=body,
                link=link,
                dedupe_key=f"{dedupe_key}:{person.id}"[:255],
            )
            .on_conflict_do_nothing(index_elements=["dedupe_key"])
            .returning(Notification.id)
        )
        new_id = db.scalar(stmt)
        if new_id is None:
            continue  # this person already has this notification
        for channel in channels:
            db.add(
                NotificationDelivery(
                    notification_id=new_id,
                    channel=channel.name,
                    status=DeliveryStatus.PENDING,
                    next_attempt_at=datetime.now(UTC),
                    rendered={"to": person.email, "subject": subject, "body": text},
                )
            )
        created.append(db.get(Notification, new_id))
    if created:
        record_event(
            db,
            "notification_created",
            application_id=app_id,
            kind=kind,
            title=title,
            recipient_ids=[str(n.recipient_user_id) for n in created],
        )
        if channels:
            db.info[QUEUED_FLAG] = True
    return created


def notify_email(
    db: Session,
    kind: str,
    to: str,
    *,
    title: str,
    body: str,
    dedupe_key: str,
    application: Application,
    link: str | None = None,
) -> Notification | None:
    """Email someone with no login (an expert): a notification with no recipient, and an outbox row
    per enabled channel. Returns None for a repeat."""
    stmt = (
        pg_insert(Notification)
        .values(
            id=uuid.uuid4(),
            recipient_user_id=None,
            institution_id=application.institution_id,
            application_id=application.id,
            kind=kind,
            title=title[:255],
            body=body,
            link=link,
            dedupe_key=dedupe_key[:255],
        )
        .on_conflict_do_nothing(index_elements=["dedupe_key"])
        .returning(Notification.id)
    )
    new_id = db.scalar(stmt)
    if new_id is None:
        return None
    channels = enabled_channels()
    subject, text = render_email(title, body, link)
    for channel in channels:
        db.add(
            NotificationDelivery(
                notification_id=new_id,
                channel=channel.name,
                status=DeliveryStatus.PENDING,
                next_attempt_at=datetime.now(UTC),
                rendered={"to": to, "subject": subject, "body": text},
            )
        )
    # One outside recipient; the address stays out of the audit trail institutions can read.
    record_event(
        db,
        "notification_created",
        application_id=application.id,
        kind=kind,
        title=title,
        recipient_count=1,
    )
    if channels:
        db.info[QUEUED_FLAG] = True
    return db.get(Notification, new_id)


# --- Delivery trigger ---------------------------------------------------------------------


@event.listens_for(Session, "after_commit")
def _deliver_after_commit(session: Session) -> None:
    """Enqueue delivery once the transaction that queued mail has committed."""
    if not session.info.pop(QUEUED_FLAG, False) or not get_settings().notify_deliver_on_commit:
        return
    from app.notifications.tasks import request_delivery

    request_delivery()


@event.listens_for(Session, "after_rollback")
def _forget_queued(session: Session) -> None:
    session.info.pop(QUEUED_FLAG, None)
