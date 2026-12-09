import logging
from datetime import UTC, datetime

from app.db import SessionLocal
from app.notifications.delivery import deliver_pending
from app.worker import celery_app

log = logging.getLogger(__name__)


def request_delivery() -> None:
    """Deliver now rather than at the next beat tick. Never raises: the beat task is the safety
    net, so a broker that is down must not fail the request that queued the mail."""
    try:
        deliver_pending_task.delay()
    except Exception:  # noqa: BLE001 - enqueueing is best effort
        log.exception("Could not enqueue notification delivery")


@celery_app.task(name="app.notifications.deliver_pending")
def deliver_pending_task() -> dict[str, int]:
    with SessionLocal() as db:
        result = deliver_pending(db, datetime.now(UTC))
    if result.attempted:
        log.info("Notification delivery: %s", vars(result))
    return vars(result)
