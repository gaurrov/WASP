"""Where a case is, who holds it, what must happen next and by when.

Everything here is computed from what is already recorded (status, audit events, milestones,
findings, documents): nothing is stored twice. The same facts are phrased for the viewer: an
institution hears what to do or that AICTE is working, staff hear the next step for their role.
Nothing here changes a case.
"""

import uuid
from datetime import date, datetime, timedelta
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.checklists import APPLICATION_TYPES
from app.config import get_settings
from app.milestones import StageTemplate, day_end, stage_milestones, template_for
from app.models import (
    Application,
    CaseMilestone,
    Document,
    Institution,
    Undertaking,
    User,
    WorkflowEvent,
)
from app.models.enums import (
    ApplicationStatus,
    MilestoneStatus,
    UndertakingStatus,
    UserRole,
    WorkflowRoute,
)
from app.queues import (
    AUTHORITY_STAGES,
    COMMITTEE_STAGES,
    DECIDED,
    STAFF_OWNERS,
    OwnerRole,
    committee_visibility,
    due_at,
    owner_of,
    waiting_since_map,
)
from app.routing import ROUTE_STAGES
from app.validity import Validity, document_validity
from app.workflow.graph import stage_neighbors
from app.workflow.reviews import review_state

ROUTE_LABELS = {
    WorkflowRoute.SCRUTINY_ONLY: "Scrutiny only",
    WorkflowRoute.SCRUTINY_EVC: "Scrutiny and expert visit",
    WorkflowRoute.EVC_SAC_SHC: "Expert visit and hearing",
}
STAGE_LABELS = {
    "submitted": "Submitted",
    ApplicationStatus.NEEDS_REVIEW.value: "Scrutiny",
    ApplicationStatus.EVC_REVIEW.value: "Expert visit committee",
    ApplicationStatus.SAC_SHC_REVIEW.value: "Hearing committee",
    ApplicationStatus.READY_FOR_DECISION.value: "Decision",
}
NEXT_STAGE_PHRASE = {
    ApplicationStatus.EVC_REVIEW: "the expert visit committee",
    ApplicationStatus.SAC_SHC_REVIEW: "the hearing committee",
    ApplicationStatus.READY_FOR_DECISION: "the decision stage",
}
# What a person does for each milestone kind. Unknown kinds (new stage templates) fall back to
# the milestone's own label.
MILESTONE_ACTIONS = {
    "visit_scheduled": "Schedule the expert visit",
    "visit_completed": "Record that the visit took place",
    "report_uploaded": "Upload the visit report",
    "hearing_scheduled": "Schedule the hearing",
    "hearing_held": "Record that the hearing was held",
    "recommendation": "Record the committee's recommendation",
}
WEEK = timedelta(days=7)


class OwnerView(BaseModel):
    role: OwnerRole
    name: str | None = None  # never set for institutions


class NextAction(BaseModel):
    owner: OwnerView
    kind: Literal["act", "wait", "done"]  # act: it is this viewer's turn
    action: str
    detail: str
    due_at: datetime | None
    blocking: list[str]


class MilestoneStep(BaseModel):
    kind: str
    label: str
    state: Literal["done", "current", "overdue", "pending"]
    due_at: datetime | None  # staff only
    completed_at: datetime | None
    date: str | None  # the scheduled visit or hearing date, for the institution too


class StageStep(BaseModel):
    key: str
    label: str
    state: Literal["done", "current", "upcoming"]
    entered_at: datetime | None
    owner_role: OwnerRole
    note: str | None
    milestones: list[MilestoneStep]


class Journey(BaseModel):
    route: WorkflowRoute
    route_label: str
    current: str
    owner: OwnerView
    stages: list[StageStep]


# --- Helpers ------------------------------------------------------------------------------


def _is_institution(viewer: User) -> bool:
    return viewer.role == UserRole.INSTITUTION


def owner_view(application: Application, viewer: User) -> OwnerView:
    held = owner_of(application)
    return OwnerView(role=held.role, name=None if _is_institution(viewer) else held.name)


def viewer_acts(application: Application, viewer: User) -> bool:
    """Whether it is this viewer's turn. An admin acts only on a case they hold themselves: the
    admin's role is oversight, and an overview that listed every case would say nothing."""
    held = owner_of(application)
    if viewer.role == UserRole.ADMIN:
        return held.user_id == viewer.id
    if held.role == OwnerRole.INSTITUTION:
        return _is_institution(viewer)
    if held.role not in STAFF_OWNERS or viewer.role.value != held.role.value:
        return False
    return held.user_id in (None, viewer.id)


def _case_label(application: Application) -> str:
    return f"{APPLICATION_TYPES[application.application_type].label} {application.academic_year}"


def milestone_due(
    template: StageTemplate | None, rows: list[CaseMilestone], row: CaseMilestone
) -> datetime | None:
    """When a milestone is due: its stored deadline, or the end of the day its booking falls on.
    The journey and the next-action card both use this, so they always show the same date."""
    if row.due_at is not None:
        return row.due_at
    definition = template.get(row.kind) if template else None
    if definition is None or definition.due is None or not definition.due.on_date_of:
        return None
    booking = next((r for r in rows if r.kind == definition.due.on_date_of), None)
    if booking is None or booking.status != MilestoneStatus.DONE or "date" not in booking.data:
        return None
    return day_end(date.fromisoformat(booking.data["date"]))


def _scheduled(db: Session, application: Application) -> tuple[date, int] | None:
    """The date and panel size of the booked visit or hearing in the current stage, if any."""
    template = template_for(application.status.value)
    if template is None:
        return None
    for m in stage_milestones(db, application.id, application.status.value):
        d = template.get(m.kind)
        if d and d.input == "schedule" and m.status == MilestoneStatus.DONE:
            return date.fromisoformat(m.data["date"]), len(m.data.get("panel", []))
    return None


def _held(db: Session, application: Application) -> bool:
    template = template_for(application.status.value)
    if template is None:
        return False
    return any(
        (d := template.get(m.kind)) and d.input == "occurred" and m.status == MilestoneStatus.DONE
        for m in stage_milestones(db, application.id, application.status.value)
    )


# --- Next action --------------------------------------------------------------------------


def _institution_action(
    db: Session, application: Application, now: datetime
) -> tuple[str, str, datetime | None, list[str], Literal["act", "wait", "done"]]:
    status = application.status
    if status == ApplicationStatus.DRAFT:
        counts = dict(
            db.execute(
                select(Document.doc_type, func.count())
                .where(Document.application_id == application.id, Document.is_current)
                .group_by(Document.doc_type)
            ).all()
        )
        missing = [
            i.label
            for i in APPLICATION_TYPES[application.application_type].checklist
            if i.required and not counts.get(i.doc_type)
        ]
        detail = (
            "Upload the documents below, then submit. You can submit with gaps, but AICTE "
            "will ask about them."
            if missing
            else "Everything on the checklist is uploaded. Submit when you are ready."
        )
        return "Finish your application and submit it", detail, None, missing, "act"
    if status == ApplicationStatus.CLARIFICATION_REQUESTED and application.clarification:
        due = datetime.fromisoformat(application.clarification["requested_at"]) + timedelta(
            days=get_settings().clarification_response_days
        )
        return (
            f"Respond to AICTE's clarification by {due:%d %b %Y}",
            application.clarification["message"],
            due,
            [],
            "act",
        )
    if status in (ApplicationStatus.SUBMITTED, ApplicationStatus.PROCESSING):
        return (
            "AICTE is reading your documents",
            "This takes a few minutes. There is nothing for you to do.",
            None,
            [],
            "wait",
        )
    if status == ApplicationStatus.NEEDS_REVIEW:
        return (
            "AICTE is checking your application",
            "A reviewer is going through the findings. You will be told if anything more is "
            "needed.",
            None,
            [],
            "wait",
        )
    if status in COMMITTEE_STAGES:
        noun, verb = (
            ("visit", "visit") if status == ApplicationStatus.EVC_REVIEW else ("hearing", "hearing")
        )
        booked = _scheduled(db, application)
        if booked and not _held(db, application) and now < day_end(booked[0]):
            return (
                f"Get ready for the {noun} on {booked[0]:%d %b %Y}",
                f"A panel of {booked[1]} will attend. Keep the original documents and the "
                "facilities ready to show.",
                day_end(booked[0]),
                [],
                "act",
            )
        if booked:
            return (
                "The committee is writing up its findings",
                f"The {noun} has taken place. You will be told the outcome.",
                None,
                [],
                "wait",
            )
        return (
            f"The committee is arranging a {noun}",
            f"You will be told the date as soon as the {noun} is booked.",
            None,
            [],
            "wait",
        )
    if status == ApplicationStatus.READY_FOR_DECISION:
        return (
            "AICTE is preparing the decision",
            "The checks are complete. There is nothing for you to do.",
            None,
            [],
            "wait",
        )
    if status == ApplicationStatus.APPEAL_FILED:
        hearing = (application.appeal or {}).get("hearing_on")
        return (
            "Your appeal is with AICTE",
            f"The hearing is on {date.fromisoformat(hearing):%d %b %Y}."
            if hearing
            else "AICTE will set a hearing date and tell you.",
            None,
            [],
            "wait",
        )
    if status == ApplicationStatus.CLOSED:
        return (
            "Appeal dismissed; the rejection stands and the case is closed",
            "The rejection stands. There is nothing more to do.",
            None,
            [],
            "done",
        )
    if status == ApplicationStatus.REJECTED and (application.decision or {}).get("appeal_until"):
        until = datetime.fromisoformat(application.decision["appeal_until"])
        if now <= until:
            return (
                f"Appeal by {until:%d %b %Y}",
                "If you disagree with the decision, you can appeal it.",
                until,
                [],
                "act",
            )
    if status == ApplicationStatus.APPROVED:
        condition = db.scalar(
            select(Undertaking)
            .where(
                Undertaking.application_id == application.id,
                Undertaking.status == UndertakingStatus.OPEN,
            )
            .order_by(Undertaking.due_at)
            .limit(1)
        )
        if condition is not None:
            sent_back = f" Rejected: {condition.review_note}" if condition.review_note else ""
            return (
                f"Meet a condition of approval by {condition.due_at:%d %b %Y}",
                f"{condition.text}{sent_back}",
                condition.due_at,
                [],
                "act",
            )
        soonest = next(
            (
                i
                for i in document_validity(db, application, now.date())
                if i.status in (Validity.EXPIRED, Validity.EXPIRING) and i.valid_until
            ),
            None,
        )
        if soonest and soonest.valid_until:
            verb = "has expired" if soonest.status == Validity.EXPIRED else "expires"
            return (
                f"Renew your {soonest.label} before {soonest.valid_until:%d %b %Y}",
                f"Your {soonest.label} {verb} on {soonest.valid_until:%d %b %Y}. "
                "Upload a renewed copy to this application.",
                day_end(soonest.valid_until),
                [],
                "act",
            )
        return (
            "Approved: keep your certificates valid",
            "You will be reminded before any certificate expires.",
            None,
            [],
            "done",
        )
    return (
        "Your application was rejected",
        "The reason is in the decision on this page.",
        None,
        [],
        "done",
    )


def _staff_action(
    db: Session, application: Application, since: datetime
) -> tuple[str, str, datetime | None, list[str]]:
    status = application.status
    sla = due_at(application, since)
    if status == ApplicationStatus.DRAFT:
        return "Wait for the institution to submit", "The application is still a draft.", None, []
    if status in (ApplicationStatus.SUBMITTED, ApplicationStatus.PROCESSING):
        return "Documents are being read", "Findings will appear when extraction is done.", None, []
    if status == ApplicationStatus.CLARIFICATION_REQUESTED:
        return (
            f"Waiting for the institution, by {sla:%d %b %Y}"
            if sla
            else "Waiting for the institution",
            "A clarification request is open. The case returns to review when the institution "
            "resubmits.",
            sla,
            [],
        )
    if status in (ApplicationStatus.NEEDS_REVIEW, ApplicationStatus.READY_FOR_DECISION):
        unreviewed, confirmed = review_state(db, application)
        if unreviewed:
            plural = "finding" if unreviewed == 1 else "findings"
            return (
                f"Review {unreviewed} open {plural}",
                "Confirm each one, or override it with a reason.",
                sla,
                [f"{unreviewed} {plural} without a review"],
            )
        if confirmed:
            noun = "deficiency" if confirmed == 1 else "deficiencies"
            return (
                "Request a clarification or reject",
                f"{confirmed} confirmed {noun}: the case can't go on as it is.",
                sla,
                [f"{confirmed} confirmed {noun}"],
            )
        if status == ApplicationStatus.NEEDS_REVIEW:
            _, nxt = stage_neighbors(application)
            if nxt == ApplicationStatus.READY_FOR_DECISION:
                return (
                    "Recommend approval or rejection",
                    "Every open finding has been reviewed.",
                    sla,
                    [],
                )
            phrase = NEXT_STAGE_PHRASE.get(nxt, "the next stage") if nxt else "the next stage"
            return (
                f"Send the case to {phrase}",
                "Every open finding has been reviewed.",
                sla,
                [],
            )
        rec = application.recommendation
        if rec:
            return (
                f"Decide: the recommendation is to {rec['recommendation']}",
                "The committee's recommendation is advice. Give reasons if you disagree.",
                sla,
                [],
            )
        return "Approve or reject the application", "No recommendation was recorded.", sla, []
    if status in COMMITTEE_STAGES:
        template = template_for(status.value)
        rows = stage_milestones(db, application.id, status.value)
        pending = [m for m in rows if m.status == MilestoneStatus.PENDING]
        if pending:
            first = pending[0]
            definition = template.get(first.kind) if template else None
            label = definition.label if definition else first.kind
            action = MILESTONE_ACTIONS.get(first.kind, f"Record “{label}”")
            steps = f"{len(pending)} {'step' if len(pending) == 1 else 'steps'}"
            return (
                action,
                f"{steps} left before the case can move on.",
                milestone_due(template, rows, first) or sla,
                [m.kind for m in pending],  # replaced with labels below
            )
        _, nxt = stage_neighbors(application)
        phrase = NEXT_STAGE_PHRASE.get(nxt, "the next stage") if nxt else "the next stage"
        return (
            f"Advance the case to {phrase}",
            "Every milestone is recorded.",
            sla,
            [],
        )
    if status == ApplicationStatus.APPEAL_FILED:
        hearing = (application.appeal or {}).get("hearing_on")
        if hearing is None:
            return "Schedule the hearing", "Set a date before deciding the appeal.", sla, []
        return (
            "Decide the appeal",
            f"The hearing is on {date.fromisoformat(hearing):%d %b %Y}. Uphold or overturn it.",
            sla,
            [],
        )
    decided = application.decision or {}
    when = decided.get("decided_at")
    return (
        "Decided: " + ("approved" if decided.get("decision") == "approve" else "rejected")
        if decided
        else "Closed",
        f"Decision recorded on {datetime.fromisoformat(when):%d %b %Y}." if when else "",
        None,
        [],
    )


REVIEW_ROLES = {UserRole.REVIEWER, UserRole.ADMIN, UserRole.COMPETENT_AUTHORITY}


def _submitted_conditions(db: Session, application: Application) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(Undertaking)
            .where(
                Undertaking.application_id == application.id,
                Undertaking.status == UndertakingStatus.SUBMITTED,
            )
        )
        or 0
    )


def next_action(
    db: Session,
    application: Application,
    viewer: User,
    now: datetime,
    since: datetime | None = None,
) -> NextAction:
    """The next step for `viewer`. `since` (when the case entered its status) can be passed in
    when computing many cases."""
    owner = owner_view(application, viewer)
    if _is_institution(viewer):
        action, detail, due, blocking, kind = _institution_action(db, application, now)
        return NextAction(
            owner=owner, kind=kind, action=action, detail=detail, due_at=due, blocking=blocking
        )
    since = since or waiting_since_map(db, [application])[application.id]
    action, detail, due, blocking = _staff_action(db, application, since)
    if application.status in COMMITTEE_STAGES and blocking:
        template = template_for(application.status.value)
        blocking = [d.label if template and (d := template.get(k)) else k for k in blocking]
    if application.status == ApplicationStatus.APPROVED and viewer.role in REVIEW_ROLES:
        submitted = _submitted_conditions(db, application)
        if submitted:
            noun = "condition" if submitted == 1 else "conditions"
            return NextAction(
                owner=owner,
                kind="act",
                action=f"Review evidence for {submitted} {noun} of approval",
                detail="The institution has sent evidence. Accept it, or send it back with a note.",
                due_at=None,
                blocking=[],
            )
    if application.status in DECIDED:
        kind: Literal["act", "wait", "done"] = "done"
    elif viewer_acts(application, viewer):
        kind = "act"
    else:
        kind = "wait"
        held = owner_of(application)
        if held.user_id is not None and held.user_id != viewer.id:
            detail = f"{held.name} holds this case. {detail}".strip()
    return NextAction(
        owner=owner, kind=kind, action=action, detail=detail, due_at=due, blocking=blocking
    )


# --- Journey ------------------------------------------------------------------------------


def _entered(db: Session, application: Application) -> dict[str, datetime]:
    return {
        status: at
        for status, at in db.execute(
            select(WorkflowEvent.to_status, func.max(WorkflowEvent.created_at))
            .where(WorkflowEvent.application_id == application.id)
            .where(WorkflowEvent.to_status.is_not(None))
            .group_by(WorkflowEvent.to_status)
        )
    }


def _steps(
    db: Session, application: Application, stage: str, state: str, viewer: User, now: datetime
) -> list[MilestoneStep]:
    template = template_for(stage)
    if template is None:
        return []
    all_rows = stage_milestones(db, application.id, stage)
    rows = {m.kind: m for m in all_rows}
    institution = _is_institution(viewer)
    steps: list[MilestoneStep] = []
    marked_current = False
    for d in template.milestones:
        row = rows.get(d.kind)
        done = row is not None and row.status == MilestoneStatus.DONE
        if done:
            step_state = "done"
        elif state == "current" and row is not None and not marked_current:
            marked_current = True
            due = milestone_due(template, all_rows, row)
            late = due is not None and now > due and not institution
            step_state = "overdue" if late else "current"
        else:
            step_state = "pending"
        steps.append(
            MilestoneStep(
                kind=d.kind,
                label=d.label,
                state=step_state,
                due_at=None
                if institution or row is None
                else milestone_due(template, all_rows, row),
                completed_at=row.completed_at if done and row else None,
                date=row.data.get("date") if done and row and d.input == "schedule" else None,
            )
        )
    return steps


def build_journey(db: Session, application: Application, viewer: User, now: datetime) -> Journey:
    ladder = ROUTE_STAGES.get(application.workflow_route, ROUTE_STAGES[WorkflowRoute.SCRUTINY_ONLY])
    status = application.status
    entered = _entered(db, application)
    decided = status in DECIDED or status == ApplicationStatus.APPEAL_FILED
    # Where the case sits on the ladder. Submitted, processing and clarification are all part of
    # scrutiny; a draft hasn't started the ladder.
    if decided:
        index = len(ladder)
    elif status in ladder:
        index = ladder.index(status)
    elif status == ApplicationStatus.DRAFT:
        index = -1
    else:
        index = 0
    notes = {
        ApplicationStatus.SUBMITTED: "Documents are being read",
        ApplicationStatus.PROCESSING: "Documents are being read",
        ApplicationStatus.CLARIFICATION_REQUESTED: "Waiting for the institution's response",
    }
    stages = [
        StageStep(
            key="submitted",
            label=STAGE_LABELS["submitted"],
            state="current" if index < 0 else "done",
            entered_at=application.submitted_at,
            owner_role=OwnerRole.INSTITUTION,
            note="Not submitted yet" if index < 0 else None,
            milestones=[],
        )
    ]
    for i, stage in enumerate(ladder):
        state = "done" if i < index else "current" if i == index else "upcoming"
        last = stage == ApplicationStatus.READY_FOR_DECISION
        note = notes.get(status) if state == "current" and i == 0 else None
        entered_at = entered.get(stage.value)
        if last and decided and application.decision:
            word = "Approved" if application.decision.get("decision") == "approve" else "Rejected"
            decided_at = datetime.fromisoformat(application.decision["decided_at"])
            note, entered_at = f"{word} on {decided_at:%d %b %Y}", decided_at
        stages.append(
            StageStep(
                key=stage.value,
                label=STAGE_LABELS[stage.value],
                state=state,
                entered_at=entered_at if state != "upcoming" else None,
                owner_role=(
                    OwnerRole.COMPETENT_AUTHORITY
                    if last
                    else OwnerRole.REVIEWER
                    if i == 0
                    else OwnerRole.COMMITTEE_OFFICER
                ),
                note=note,
                milestones=_steps(db, application, stage.value, state, viewer, now),
            )
        )
    if application.appeal:
        appeal = application.appeal
        closed_out = appeal.get("outcome") is not None
        stages.append(
            StageStep(
                key="appeal",
                label="Appeal",
                state="done" if closed_out else "current",
                entered_at=datetime.fromisoformat(appeal["filed_at"]),
                owner_role=OwnerRole.COMPETENT_AUTHORITY,
                note=None
                if closed_out or not appeal.get("hearing_on")
                else f"Hearing on {date.fromisoformat(appeal['hearing_on']):%d %b %Y}",
                milestones=[],
            )
        )
    return Journey(
        route=application.workflow_route,
        route_label=ROUTE_LABELS[application.workflow_route],
        current=status.value,
        owner=owner_view(application, viewer),
        stages=stages,
    )


# --- Pending tasks ------------------------------------------------------------------------


class TaskItem(BaseModel):
    application_id: uuid.UUID
    application_label: str
    institution_name: str
    status: ApplicationStatus
    action: str
    detail: str
    owner: OwnerView
    due_at: datetime | None
    link: str


class TaskGroup(BaseModel):
    key: Literal["overdue", "due_this_week", "later", "waiting_on_others"]
    label: str
    items: list[TaskItem]


class PendingTasks(BaseModel):
    view: Literal["staff", "institution"]
    groups: list[TaskGroup]


GROUPS = [
    ("overdue", "Overdue"),
    ("due_this_week", "Due this week"),
    ("later", "Later"),
    ("waiting_on_others", "Waiting on others"),
]


def _bucket(due: datetime | None, now: datetime) -> str:
    if due is None:
        return "later"
    if due < now:
        return "overdue"
    return "due_this_week" if due <= now + WEEK else "later"


def pending_tasks(db: Session, user: User, now: datetime) -> PendingTasks:
    """The caller's actionable items by urgency, and what they are waiting on others for."""
    query = select(Application, Institution.name).join(
        Institution, Institution.id == Application.institution_id
    )
    if user.role == UserRole.INSTITUTION:
        query = query.where(Application.institution_id == user.institution_id)
    elif user.role == UserRole.COMMITTEE_OFFICER:
        query = query.where(committee_visibility(user))
    elif user.role == UserRole.COMPETENT_AUTHORITY:
        query = query.where(Application.status.in_(AUTHORITY_STAGES))
    else:
        query = query.where(Application.status != ApplicationStatus.DRAFT)
    # Approved cases whose conditions have evidence to review are work for staff, not history.
    awaiting = (
        select(Undertaking.id)
        .where(
            Undertaking.application_id == Application.id,
            Undertaking.status == UndertakingStatus.SUBMITTED,
        )
        .exists()
    )
    if user.role == UserRole.COMPETENT_AUTHORITY:
        query = query.where(or_(Application.status.in_(AUTHORITY_STAGES), awaiting))
    rows = list(
        db.execute(query.add_columns(awaiting.label("awaiting")).order_by(Application.created_at))
    )
    since = waiting_since_map(db, [a for a, *_ in rows])
    buckets: dict[str, list[TaskItem]] = {key: [] for key, _ in GROUPS}
    for application, institution_name, awaiting_evidence in rows:
        if (
            application.status in DECIDED
            and user.role != UserRole.INSTITUTION
            and not awaiting_evidence
        ):
            continue
        if owner_of(application).role == OwnerRole.SYSTEM:
            continue  # the system is working; nobody is waiting on a person
        na = next_action(db, application, user, now, since[application.id])
        if na.kind == "done":
            continue
        key = _bucket(na.due_at, now) if na.kind == "act" else "waiting_on_others"
        buckets[key].append(
            TaskItem(
                application_id=application.id,
                application_label=_case_label(application),
                institution_name=institution_name,
                status=application.status,
                action=na.action,
                detail=na.detail,
                owner=na.owner,
                due_at=na.due_at,
                link=f"/applications/{application.id}",
            )
        )
    far = datetime.max.replace(tzinfo=now.tzinfo)
    for items in buckets.values():
        items.sort(key=lambda i: i.due_at or far)
    return PendingTasks(
        view="institution" if user.role == UserRole.INSTITUTION else "staff",
        groups=[TaskGroup(key=k, label=label, items=buckets[k]) for k, label in GROUPS],  # type: ignore[arg-type]
    )
