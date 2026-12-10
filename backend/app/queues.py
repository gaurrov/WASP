"""Who holds a case, and what each role's queue contains.

`owner_of()` is the single source of truth for "whose turn is it": the queues API, the case file
and (later) notifications all call it instead of re-deriving ownership from the status.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from sqlalchemy import ColumnElement, and_, exists, func, or_, select
from sqlalchemy.orm import Session

from app.audit import record_event
from app.config import get_settings
from app.models import Application, User, WorkflowEvent
from app.models.enums import ApplicationStatus, UserRole

COMMITTEE_STAGES = frozenset({ApplicationStatus.EVC_REVIEW, ApplicationStatus.SAC_SHC_REVIEW})
DECIDED = frozenset(
    {ApplicationStatus.APPROVED, ApplicationStatus.REJECTED, ApplicationStatus.CLOSED}
)
# Stages the competent authority works on: the final decision and the appeal.
AUTHORITY_STAGES = frozenset({ApplicationStatus.READY_FOR_DECISION, ApplicationStatus.APPEAL_FILED})
# A committee officer keeps access to cases they have acted on, after the case moves on.
HANDLED_EVENTS = (
    "stage_advanced",
    "stage_reverted",
    "milestone_completed",
    "milestone_rescheduled",
)
# Staffing and committee chatter that an institution has no business seeing in its audit
# timeline. Milestone events carry the committee's notes, report and recommendation.
INTERNAL_EVENTS = frozenset(
    {
        "case_assigned",
        "case_claimed",
        "case_unassigned",
        "assignment_cleared",
        "milestones_opened",
        "milestone_completed",
        "milestone_rescheduled",
        "milestone_report_replaced",
        "milestone_voided",
        "stage_advance_blocked",
        "notification_created",
        "notification_skipped",
        "notification_delivered",
        "notification_delivery_failed",
        "notification_delivery_dead",
        "notification_delivery_retried",
        "evc_panel_confirmed",
        "evc_panel_member_dropped",
        "recommendation_made",
    }
)


class OwnerRole(StrEnum):
    INSTITUTION = "institution"
    REVIEWER = "reviewer"
    COMMITTEE_OFFICER = "committee_officer"
    COMPETENT_AUTHORITY = "competent_authority"
    SYSTEM = "system"
    NONE = "none"


STAGE_OWNER: dict[ApplicationStatus, OwnerRole] = {
    ApplicationStatus.DRAFT: OwnerRole.INSTITUTION,
    ApplicationStatus.CLARIFICATION_REQUESTED: OwnerRole.INSTITUTION,
    ApplicationStatus.SUBMITTED: OwnerRole.SYSTEM,
    ApplicationStatus.PROCESSING: OwnerRole.SYSTEM,
    ApplicationStatus.NEEDS_REVIEW: OwnerRole.REVIEWER,
    ApplicationStatus.READY_FOR_DECISION: OwnerRole.COMPETENT_AUTHORITY,
    ApplicationStatus.APPEAL_FILED: OwnerRole.COMPETENT_AUTHORITY,
    ApplicationStatus.EVC_REVIEW: OwnerRole.COMMITTEE_OFFICER,
    ApplicationStatus.SAC_SHC_REVIEW: OwnerRole.COMMITTEE_OFFICER,
    ApplicationStatus.APPROVED: OwnerRole.NONE,
    ApplicationStatus.REJECTED: OwnerRole.NONE,
    ApplicationStatus.CLOSED: OwnerRole.NONE,
}
STAFF_OWNERS = frozenset(
    {OwnerRole.REVIEWER, OwnerRole.COMMITTEE_OFFICER, OwnerRole.COMPETENT_AUTHORITY}
)


@dataclass(frozen=True)
class Owner:
    role: OwnerRole
    user_id: uuid.UUID | None = None
    name: str | None = None


def stage_owner(status: ApplicationStatus) -> OwnerRole:
    return STAGE_OWNER[status]


def can_hold(user: User, owner_role: OwnerRole) -> bool:
    """Whether `user` may hold a case owned by `owner_role`. Admins can hold any staff case."""
    if owner_role not in STAFF_OWNERS or not user.is_active:
        return False
    return user.role == UserRole.ADMIN or user.role.value == owner_role.value


def owner_of(application: Application) -> Owner:
    """The role whose turn it is, plus the person if one validly holds the case.

    An assignee who was deactivated, or whose role no longer fits the stage, doesn't count: the
    case reads as unassigned and returns to the pool without anyone editing it.
    """
    role = stage_owner(application.status)
    holder = application.assigned_to
    if holder is not None and can_hold(holder, role):
        return Owner(role, holder.id, holder.full_name)
    return Owner(role)


def clear_stale_assignment(db: Session, application: Application, actor_id: uuid.UUID | None):
    """Drop the assignment when the case moves to a stage the assignee can't hold.

    Called by the workflow nodes right after they change the status. Moving through the system's
    own transient statuses (submitted, processing) keeps the assignment, so a re-check doesn't
    cost a reviewer their case. Records `assignment_cleared` in the caller's transaction.
    """
    role = stage_owner(application.status)
    holder = application.assigned_to
    if holder is None or role == OwnerRole.SYSTEM or can_hold(holder, role):
        return
    record_event(
        db,
        "assignment_cleared",
        application_id=application.id,
        actor_id=actor_id,
        previous_assignee_id=str(holder.id),
        previous_assignee=holder.full_name,
        status=application.status.value,
        new_owner=role.value,
    )
    application.assigned_to_id = None
    application.assigned_to = None


# --- Visibility ---------------------------------------------------------------------------


def committee_visibility(user: User) -> ColumnElement[bool]:
    """SQL condition: applications a committee officer may see.

    Only cases in a committee stage, assigned to them, or that they handled before. Never drafts.
    """
    handled = exists().where(
        WorkflowEvent.application_id == Application.id,
        WorkflowEvent.actor_id == user.id,
        WorkflowEvent.event_type.in_(HANDLED_EVENTS),
    )
    return and_(
        Application.status != ApplicationStatus.DRAFT,
        or_(
            Application.status.in_(COMMITTEE_STAGES),
            Application.assigned_to_id == user.id,
            handled,
        ),
    )


def committee_can_see(db: Session, application: Application, user: User) -> bool:
    return (
        db.scalar(
            select(Application.id).where(
                Application.id == application.id, committee_visibility(user)
            )
        )
        is not None
    )


# --- Queue timing -------------------------------------------------------------------------


def waiting_since_map(db: Session, applications: list[Application]) -> dict[uuid.UUID, datetime]:
    """When each case entered its current status, from the audit log."""
    if not applications:
        return {}
    rows = db.execute(
        select(
            WorkflowEvent.application_id,
            WorkflowEvent.to_status,
            func.max(WorkflowEvent.created_at),
        )
        .where(WorkflowEvent.application_id.in_([a.id for a in applications]))
        .where(WorkflowEvent.to_status.is_not(None))
        .group_by(WorkflowEvent.application_id, WorkflowEvent.to_status)
    )
    latest = {(app_id, to_status): at for app_id, to_status, at in rows}
    return {
        a.id: latest.get((a.id, a.status.value)) or a.submitted_at or a.created_at
        for a in applications
    }


def due_at(application: Application, waiting_since: datetime) -> datetime | None:
    """The deadline the current owner is working to: the clarification deadline for the
    institution, the review SLA for staff stages. Nothing is due once decided."""
    settings = get_settings()
    role = stage_owner(application.status)
    if (
        application.status == ApplicationStatus.CLARIFICATION_REQUESTED
        and application.clarification
    ):
        requested = datetime.fromisoformat(application.clarification["requested_at"])
        return requested + timedelta(days=settings.clarification_response_days)
    if role in STAFF_OWNERS:
        return waiting_since + timedelta(days=settings.review_sla_days)
    return None
