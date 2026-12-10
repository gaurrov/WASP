"""Pushes a decided case's status to NSWS (mock). Queued after the decision commits."""

import logging
import uuid

from app.db import SessionLocal
from app.integrations import call, nsws
from app.models import Application
from app.public import case_reference
from app.worker import celery_app

log = logging.getLogger(__name__)


@celery_app.task(name="app.integrations.push_nsws_status")
def push_nsws_status(application_id: str) -> None:
    with SessionLocal() as db:
        application = db.get(Application, uuid.UUID(application_id))
        nsws_id = (application.declared or {}).get("nsws_id") if application else None
        if nsws_id:
            call(
                db,
                "nsws",
                "push_status",
                nsws.push_status,
                application_id=application.id,
                nsws_id=nsws_id,
                institution_id=application.institution_id,
                status=application.status.value,
                case_ref=case_reference(application),
            )
            db.commit()


def request_nsws_push(application_id: uuid.UUID) -> None:
    """Push after a commit. Never raises: the decision is already recorded."""
    try:
        push_nsws_status.delay(str(application_id))
    except Exception:  # noqa: BLE001 - enqueueing is best effort
        log.exception("Could not enqueue the NSWS status push")
