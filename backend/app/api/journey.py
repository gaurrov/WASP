"""Next action, journey, pending tasks and document validity. Read-only views of a case."""

import uuid
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.applications import load_application
from app.auth import CurrentUser
from app.db import get_db
from app.journey import Journey, NextAction, PendingTasks, build_journey, next_action, pending_tasks
from app.models.enums import DocumentType
from app.validity import Validity, document_validity

router = APIRouter(tags=["journey"])

DB = Annotated[Session, Depends(get_db)]


class ValidityOut(BaseModel):
    document_id: uuid.UUID
    doc_type: DocumentType
    label: str
    filename: str
    status: Validity
    valid_until: date | None
    days_remaining: int | None
    fact_id: uuid.UUID | None
    page: int | None
    read_as: str | None
    note: str


@router.get("/applications/{application_id}/next-action", response_model=NextAction)
def get_next_action(application_id: uuid.UUID, user: CurrentUser, db: DB) -> NextAction:
    application = load_application(db, application_id, user)
    return next_action(db, application, user, datetime.now(UTC))


@router.get("/applications/{application_id}/journey", response_model=Journey)
def get_journey(application_id: uuid.UUID, user: CurrentUser, db: DB) -> Journey:
    application = load_application(db, application_id, user)
    return build_journey(db, application, user, datetime.now(UTC))


@router.get("/applications/{application_id}/document-validity", response_model=list[ValidityOut])
def get_document_validity(
    application_id: uuid.UUID, user: CurrentUser, db: DB
) -> list[ValidityOut]:
    application = load_application(db, application_id, user)
    items = document_validity(db, application, datetime.now(UTC).date())
    return [ValidityOut(**vars(i)) for i in items]


@router.get("/pending-tasks", response_model=PendingTasks)
def get_pending_tasks(user: CurrentUser, db: DB) -> PendingTasks:
    return pending_tasks(db, user, datetime.now(UTC))
