"""Deliver queued messages: backoff between attempts, a dead state, safe to run twice at once."""

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import record_event
from app.config import get_settings
from app.models import Notification, NotificationDelivery
from app.models.enums import DeliveryStatus
from app.notifications.channels import Channel, ChannelError, Message, enabled_channels

log = logging.getLogger(__name__)

DUE = (DeliveryStatus.PENDING, DeliveryStatus.FAILED)


@dataclass
class DeliveryResult:
    sent: int = 0
    failed: int = 0
    dead: int = 0

    @property
    def attempted(self) -> int:
        return self.sent + self.failed + self.dead


def backoff_seconds(attempts: int) -> int:
    """Delay before the next try, after `attempts` failures: base, 2x base, 4x base ... capped."""
    s = get_settings()
    return min(s.notify_backoff_seconds * 2 ** max(attempts - 1, 0), s.notify_backoff_cap_seconds)


def claim_due(db: Session, now: datetime, limit: int = 50) -> list[NotificationDelivery]:
    """Lock the deliveries that are due. Rows another worker has locked are skipped, so two
    workers never send the same message; the lock is held until the transaction ends."""
    return list(
        db.scalars(
            select(NotificationDelivery)
            .where(
                NotificationDelivery.status.in_(DUE), NotificationDelivery.next_attempt_at <= now
            )
            .order_by(NotificationDelivery.next_attempt_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    )


def _attempt(
    db: Session,
    delivery: NotificationDelivery,
    available: Mapping[str, Channel],
    now: datetime,
    result: DeliveryResult,
) -> None:
    """One delivery attempt: send, or record the failure (backoff, or dead at the limit)."""
    notification = db.get(Notification, delivery.notification_id)
    max_attempts = get_settings().notify_max_attempts
    delivery.attempts += 1
    try:
        channel = available.get(delivery.channel)
        if channel is None:
            raise ChannelError(f"Channel '{delivery.channel}' is not configured")
        channel.send(Message(**delivery.rendered))
    except ChannelError as exc:
        delivery.last_error = str(exc)[:500]
        dead = delivery.attempts >= max_attempts
        delivery.status = DeliveryStatus.DEAD if dead else DeliveryStatus.FAILED
        delivery.next_attempt_at = (
            None if dead else now + timedelta(seconds=backoff_seconds(delivery.attempts))
        )
        result.dead += dead
        result.failed += not dead
        outcome = "notification_delivery_dead" if dead else "notification_delivery_failed"
    else:
        delivery.status, delivery.sent_at = DeliveryStatus.SENT, now
        delivery.last_error, delivery.next_attempt_at = None, None
        result.sent += 1
        outcome = "notification_delivered"
    record_event(
        db,
        outcome,
        application_id=notification.application_id if notification else None,
        delivery_id=str(delivery.id),
        notification_id=str(delivery.notification_id),
        channel=delivery.channel,
        attempts=delivery.attempts,
        error=delivery.last_error,
    )


def deliver_pending(
    db: Session,
    now: datetime | None = None,
    channels: Mapping[str, Channel] | None = None,
    limit: int = 50,
) -> DeliveryResult:
    """Attempt every due delivery once, record the outcome, and commit."""
    now = now or datetime.now(UTC)
    available = channels if channels is not None else {c.name: c for c in enabled_channels()}
    result = DeliveryResult()
    for delivery in claim_due(db, now, limit):
        _attempt(db, delivery, available, now, result)
    db.commit()
    return result


def attempt_now(
    db: Session,
    delivery: NotificationDelivery,
    channels: Mapping[str, Channel] | None = None,
) -> None:
    """Dev tool: make one attempt on a failed delivery without waiting for its backoff, counting
    it like any other attempt. Five of these on a broken channel reach `dead`, so the whole
    lifecycle can be shown live. The caller holds the row lock and commits."""
    available = channels if channels is not None else {c.name: c for c in enabled_channels()}
    _attempt(db, delivery, available, datetime.now(UTC), DeliveryResult())


def retry_delivery(db: Session, delivery: NotificationDelivery, actor_id) -> None:
    """Put a failed or dead delivery back in the outbox with a fresh set of attempts."""
    from app.notifications.core import QUEUED_FLAG

    notification = db.get(Notification, delivery.notification_id)
    previous = delivery.status
    delivery.status, delivery.attempts = DeliveryStatus.PENDING, 0
    delivery.next_attempt_at = datetime.now(UTC)
    record_event(
        db,
        "notification_delivery_retried",
        application_id=notification.application_id if notification else None,
        actor_id=actor_id,
        delivery_id=str(delivery.id),
        channel=delivery.channel,
        previous_status=previous.value,
    )
    db.info[QUEUED_FLAG] = True
