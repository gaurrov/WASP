"""Role-specific queues, assignment and the staff picker.

Ownership comes from `app.queues.owner_of()`. Assignment endpoints lock the application row, so
two people claiming the same case at once get one winner and one 409.
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.applications import (
    ApplicationSummary,
    load_application,
    to_summary,
)
from app.audit import record_event
from app.auth import CurrentUser, require_roles
from app.db import get_db
from app.models import Application, Document, Institution, User
from app.models.enums import ApplicationStatus, DocumentType, UserRole
from app.notifications import producers
from app.queues import (
    AUTHORITY_STAGES,
    COMMITTEE_STAGES,
    DECIDED,
    STAFF_OWNERS,
    OwnerRole,
    can_hold,
    committee_visibility,
    due_at,
    owner_of,
    stage_owner,
    waiting_since_map,
)
from app.regions import RegionParam, in_region, in_state

router = APIRouter(tags=["queues"])

DB = Annotated[Session, Depends(get_db)]
Staff = Annotated[User, Depends(require_roles(UserRole.REVIEWER, UserRole.ADMIN))]
STAFF_ROLES = (
    UserRole.REVIEWER,
    UserRole.COMMITTEE_OFFICER,
    UserRole.ADMIN,
    UserRole.COMPETENT_AUTHORITY,
)
StaffOrCommittee = Annotated[User, Depends(require_roles(*STAFF_ROLES))]


class QueueItem(ApplicationSummary):
    due_at: datetime | None
    waiting_since: datetime


class QueueGroup(BaseModel):
    key: str
    label: str
    items: list[QueueItem]


class QueuesOut(BaseModel):
    view: Literal["staff", "institution"]
    groups: list[QueueGroup]


class AssignIn(BaseModel):
    user_id: uuid.UUID
    note: str | None = Field(default=None, max_length=500)


class UserOut(BaseModel):
    id: uuid.UUID
    full_name: str
    role: UserRole


# --- Queues -------------------------------------------------------------------------------


def staff_group(app: Application, me: User) -> str | None:
    owner = owner_of(app)
    if app.status in DECIDED:
        return "decided"
    if owner.role == OwnerRole.INSTITUTION:
        return "with_institution"
    if owner.role not in STAFF_OWNERS:
        return None  # submitted or processing: nobody's turn yet
    if owner.user_id == me.id:
        return "assigned_to_me"
    if owner.user_id is None:
        mine = me.role == UserRole.ADMIN or me.role.value == owner.role.value
        return "unassigned" if mine else "with_others"
    return "with_others"


STAFF_GROUPS = [
    ("assigned_to_me", "Assigned to me"),
    ("unassigned", "Unassigned"),
    ("with_others", "With others"),
    ("with_institution", "With institution"),
    ("decided", "Decided"),
]


@router.get("/queues", response_model=QueuesOut)
def get_queues(
    user: CurrentUser, db: DB, state: str | None = None, region: RegionParam = None
) -> QueuesOut:
    query = (
        select(Application, Institution.name)
        .join(Institution, Institution.id == Application.institution_id)
        .order_by(Application.created_at)
    )
    if user.role == UserRole.INSTITUTION:
        query = query.where(Application.institution_id == user.institution_id)
    elif user.role == UserRole.COMMITTEE_OFFICER:
        # Their queue is the committee stages and nothing else, even for cases they handled.
        query = query.where(committee_visibility(user), Application.status.in_(COMMITTEE_STAGES))
    elif user.role == UserRole.COMPETENT_AUTHORITY:
        query = query.where(Application.status.in_(AUTHORITY_STAGES))
    else:
        query = query.where(Application.status != ApplicationStatus.DRAFT)
    if state and user.role != UserRole.INSTITUTION:
        query = query.where(in_state(state))  # a filter the user can widen, not a restriction
    if region and user.role != UserRole.INSTITUTION:
        query = query.where(in_region(region))
    rows = list(db.execute(query))
    apps = [a for a, _ in rows]
    since = waiting_since_map(db, apps)
    doc_count = dict(
        db.execute(
            select(Document.application_id, func.count())
            .where(
                Document.application_id.in_([a.id for a in apps]),
                Document.is_current,
                Document.doc_type != DocumentType.EVC_REPORT,
            )
            .group_by(Document.application_id)
        ).all()
    )

    def item(app: Application, name: str) -> QueueItem:
        due = due_at(app, since[app.id])
        if user.role == UserRole.INSTITUTION and stage_owner(app.status) != OwnerRole.INSTITUTION:
            due = None  # AICTE's internal review target is not the institution's business
        return QueueItem(
            **to_summary(app, name, doc_count.get(app.id, 0), user),
            due_at=due,
            waiting_since=since[app.id],
        )

    if user.role == UserRole.INSTITUTION:
        spec = [("with_you", "With you"), ("with_aicte", "With AICTE"), ("decided", "Decided")]
        buckets: dict[str, list[QueueItem]] = {k: [] for k, _ in spec}
        for app, name in rows:
            if app.status in DECIDED:
                key = "decided"
            elif stage_owner(app.status) == OwnerRole.INSTITUTION:
                key = "with_you"
            else:
                key = "with_aicte"
            buckets[key].append(item(app, name))
        view: Literal["staff", "institution"] = "institution"
    else:
        spec = STAFF_GROUPS
        buckets = {k: [] for k, _ in spec}
        for app, name in rows:
            key = staff_group(app, user)
            if key:
                buckets[key].append(item(app, name))
        view = "staff"

    oldest_first = {"assigned_to_me", "unassigned", "with_others", "with_you", "with_aicte"}
    for key, items in buckets.items():
        items.sort(key=lambda i: i.waiting_since, reverse=key not in oldest_first)
    return QueuesOut(
        view=view, groups=[QueueGroup(key=k, label=label, items=buckets[k]) for k, label in spec]
    )


# --- Assignment ---------------------------------------------------------------------------


def lock_application(db: Session, application_id: uuid.UUID, user: User) -> Application:
    """Visibility check, then a row lock so concurrent claims and assignments serialise.

    The lock is taken on the id alone and the row is refreshed afterwards: after waiting for
    another transaction, Postgres re-checks only the locked table, so an eagerly joined
    `assigned_to` could still show the holder from before the wait.
    """
    application = load_application(db, application_id, user)
    db.execute(select(Application.id).where(Application.id == application.id).with_for_update())
    db.refresh(application)
    return application


def require_staff_stage(application: Application) -> OwnerRole:
    role = stage_owner(application.status)
    if role not in STAFF_OWNERS:
        raise HTTPException(
            status_code=409,
            detail=f"A case in {application.status.value} isn't in a staff queue",
        )
    return role


def holder_summary(application: Application) -> dict[str, str | None]:
    holder = owner_of(application)
    return {"id": str(holder.user_id) if holder.user_id else None, "name": holder.name}


@router.post("/applications/{application_id}/assign", response_model=ApplicationSummary)
def assign(application_id: uuid.UUID, body: AssignIn, user: Staff, db: DB) -> dict:
    application = lock_application(db, application_id, user)
    role = require_staff_stage(application)
    assignee = db.get(User, body.user_id)
    if assignee is None or not can_hold(assignee, role):
        raise HTTPException(
            status_code=422,
            detail=f"The assignee must be an active {role.value.replace('_', ' ')} (or an admin)",
        )
    previous = holder_summary(application)
    application.assigned_to = assignee
    record_event(
        db,
        "case_assigned",
        application_id=application.id,
        actor_id=user.id,
        assignee_id=str(assignee.id),
        assignee=assignee.full_name,
        previous_assignee_id=previous["id"],
        note=body.note,
        status=application.status.value,
    )
    producers.case_assigned(db, application, assignee, user, datetime.now(UTC))
    db.commit()
    return summary_for(db, application, user)


@router.post("/applications/{application_id}/claim", response_model=ApplicationSummary)
def claim(application_id: uuid.UUID, user: StaffOrCommittee, db: DB) -> dict:
    application = lock_application(db, application_id, user)
    role = require_staff_stage(application)
    if not can_hold(user, role):
        raise HTTPException(status_code=403, detail="This case isn't in your queue")
    current = owner_of(application)
    if current.user_id is not None:
        detail = (
            "You already hold this case"
            if current.user_id == user.id
            else "Someone else has already claimed this case"
        )
        raise HTTPException(status_code=409, detail=detail)
    application.assigned_to = user
    record_event(
        db,
        "case_claimed",
        application_id=application.id,
        actor_id=user.id,
        assignee_id=str(user.id),
        assignee=user.full_name,
        status=application.status.value,
    )
    db.commit()
    return summary_for(db, application, user)


@router.post("/applications/{application_id}/unassign", response_model=ApplicationSummary)
def unassign(application_id: uuid.UUID, user: StaffOrCommittee, db: DB) -> dict:
    """Reviewers and admins can release any case; others only their own."""
    application = lock_application(db, application_id, user)
    current = owner_of(application)
    if current.user_id is None:
        raise HTTPException(status_code=409, detail="This case isn't assigned to anyone")
    if user.role not in (UserRole.REVIEWER, UserRole.ADMIN) and current.user_id != user.id:
        raise HTTPException(status_code=403, detail="You can only release a case you hold")
    application.assigned_to = None
    record_event(
        db,
        "case_unassigned",
        application_id=application.id,
        actor_id=user.id,
        previous_assignee_id=str(current.user_id),
        previous_assignee=current.name,
        status=application.status.value,
    )
    db.commit()
    return summary_for(db, application, user)


def summary_for(db: Session, application: Application, user: User) -> dict:
    institution = db.get(Institution, application.institution_id)
    count = db.scalar(
        select(func.count(Document.id)).where(
            Document.application_id == application.id,
            Document.is_current,
            Document.doc_type != DocumentType.EVC_REPORT,
        )
    )
    return to_summary(application, institution.name, count, user)


# --- Pickers ------------------------------------------------------------------------------


@router.get("/users", response_model=list[UserOut])
def list_staff(user: Staff, db: DB, role: UserRole | None = None) -> list[User]:
    """Active AICTE-side users for assignment pickers: id, name and role only."""
    if role is not None and role not in STAFF_ROLES:
        raise HTTPException(status_code=422, detail="Only staff roles can be listed")
    query = select(User).where(User.is_active, User.role.in_(STAFF_ROLES))
    if role is not None:
        query = query.where(User.role == role)
    return list(db.scalars(query.order_by(User.full_name, User.email)))
