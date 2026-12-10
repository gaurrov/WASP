import hashlib
import json
import uuid
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import approval_order, fees
from app.agents import draft_clarification_notice, summarize_case_findings
from app.api.applications import InstitutionUser, load_application, require_case_actor
from app.audit import record_event
from app.auth import CurrentUser, require_roles
from app.config import get_settings
from app.db import get_db
from app.integrations import call, esign
from app.milestones import ensure_stage_milestones, missing_milestones
from app.models import (
    Application,
    ComplianceRule,
    ExtractedFact,
    Finding,
    Institution,
    ReviewDecision,
    User,
    WorkflowEvent,
)
from app.models.enums import (
    ApplicationStatus,
    DocumentType,
    ReviewOutcome,
    UserRole,
    WorkflowRoute,
)
from app.queues import COMMITTEE_STAGES, INTERNAL_EVENTS
from app.rules.engine import active_rules
from app.workflow import runner
from app.workflow.graph import stage_neighbors
from app.workflow.reviews import OPEN, latest_reviews, review_state
from app.workflow.tasks import send_event

router = APIRouter(tags=["workflow"])

DB = Annotated[Session, Depends(get_db)]
Staff = Annotated[User, Depends(require_roles(UserRole.REVIEWER, UserRole.ADMIN))]
Authority = Annotated[User, Depends(require_roles(UserRole.COMPETENT_AUTHORITY))]
StageActor = Annotated[
    User,
    Depends(
        require_roles(
            UserRole.REVIEWER,
            UserRole.COMMITTEE_OFFICER,
            UserRole.ADMIN,
            UserRole.COMPETENT_AUTHORITY,
        )
    ),
]


class EventOut(BaseModel):
    event_type: str
    from_status: str | None
    to_status: str | None
    actor: str | None
    payload: dict[str, Any]
    created_at: datetime


class WorkflowOut(BaseModel):
    started: bool
    finished: bool
    waiting_for: str | None
    workflow_route: WorkflowRoute
    previous_stage: ApplicationStatus | None
    next_stage: ApplicationStatus | None
    round: int
    rechecked: list[str]
    total_rules: int
    clarification: dict[str, Any] | None
    decision: dict[str, Any] | None
    recommendation: dict[str, Any] | None  # advice to the authority; None for institutions
    appeal: dict[str, Any] | None
    unreviewed_findings: int
    confirmed_deficiencies: int
    # Milestones to record before the case can leave its committee stage (staff only).
    missing_milestones: list[str]
    events: list[EventOut]


class StageActionIn(BaseModel):
    action: Literal["advance", "revert"]
    reason: str = Field(min_length=5, max_length=2000)


class ReviewIn(BaseModel):
    outcome: Literal["confirm", "override"]
    comment: str | None = Field(default=None, max_length=2000)


class ClarificationIn(BaseModel):
    message: str = Field(min_length=5, max_length=4000)
    finding_ids: list[uuid.UUID] = Field(min_length=1)


class RecommendationIn(BaseModel):
    recommendation: Literal["approve", "reject"]
    reason: str = Field(min_length=5, max_length=4000)


class ConditionIn(BaseModel):
    """A condition of approval the institution must evidence (see app/undertakings.py)."""

    text: str = Field(min_length=5, max_length=2000)
    category: Literal["faculty", "infrastructure", "land", "documents", "other"]
    due_on: date | None = None
    within_days: int | None = Field(default=None, ge=1, le=730)
    evidence_doc_type: DocumentType
    severity: Literal["low", "medium", "high"]

    @model_validator(mode="after")
    def one_due_field(self) -> "ConditionIn":
        if (self.due_on is None) == (self.within_days is None):
            raise ValueError("Give either a due date or a number of days, not both or neither")
        if self.due_on is not None and self.due_on <= datetime.now(UTC).date():
            raise ValueError("The due date must be in the future")
        return self

    @field_validator("evidence_doc_type")
    @classmethod
    def evidence_is_institutional(cls, value: DocumentType) -> DocumentType:
        if value in (DocumentType.EVC_REPORT, DocumentType.UNCLASSIFIED):
            raise ValueError("Evidence must be a document the institution can upload")
        return value


class DecisionIn(BaseModel):
    decision: Literal["approve", "reject"]
    # Optional when the authority follows the recommendation (the reason is copied from it).
    reason: str = Field(default="", max_length=4000)
    # Only an approval can carry conditions.
    conditions: list[ConditionIn] = Field(default_factory=list, max_length=20)


class AppealIn(BaseModel):
    grounds: str = Field(min_length=20, max_length=4000)


class HearingIn(BaseModel):
    hearing_on: date


class AppealDecisionIn(BaseModel):
    outcome: Literal["uphold", "overturn"]
    reason: str = Field(min_length=5, max_length=4000)


# What institutions read when the authority simply follows the recommendation.
AGREED_REASON = "Decided by the competent authority in line with the recommendation."
RECOMMENDATION_KEYS = ("recommendation", "agrees_with_recommendation")


def _event_out(event: WorkflowEvent, names: dict[uuid.UUID, str], viewer: User) -> EventOut:
    payload, actor = event.payload, names.get(event.actor_id)
    if viewer.role == UserRole.INSTITUTION and event.event_type == "route_overridden":
        # The administrator's name and free-text reason are internal; the change itself isn't.
        payload = {k: v for k, v in payload.items() if k in ("previous_route", "route")}
        actor = None
    if viewer.role == UserRole.INSTITUTION and event.event_type == "application_decided":
        payload = {k: v for k, v in payload.items() if k not in RECOMMENDATION_KEYS}
    return EventOut(
        event_type=event.event_type,
        from_status=event.from_status,
        to_status=event.to_status,
        actor=actor,
        payload=payload,
        created_at=event.created_at,
    )


def require_waiting_for_reviewer(application: Application) -> None:
    if runner.status(application.id).waiting_for != "reviewer":
        raise HTTPException(status_code=409, detail="This application is not awaiting review")


def require_open_for_review(application: Application) -> None:
    """Once a reviewer has recommended, the case belongs to the competent authority."""
    if application.status == ApplicationStatus.READY_FOR_DECISION:
        raise HTTPException(status_code=409, detail="This application is ready for decision")


@router.get("/applications/{application_id}/workflow", response_model=WorkflowOut)
def get_workflow(application_id: uuid.UUID, user: CurrentUser, db: DB) -> WorkflowOut:
    application = load_application(db, application_id, user)
    case = runner.status(application.id)
    names = {u.id: u.full_name for u in db.scalars(select(User))}
    query = select(WorkflowEvent).where(WorkflowEvent.application_id == application.id)
    if user.role == UserRole.INSTITUTION:  # staffing events are internal
        query = query.where(WorkflowEvent.event_type.not_in(INTERNAL_EVENTS))
    events = db.scalars(query.order_by(WorkflowEvent.created_at))
    unreviewed, confirmed = review_state(db, application)
    prev_stage, next_stage = stage_neighbors(application)
    return WorkflowOut(
        started=case.started,
        finished=case.finished,
        waiting_for=case.waiting_for,
        workflow_route=application.workflow_route,
        previous_stage=prev_stage,
        next_stage=next_stage,
        round=case.round,
        rechecked=case.rechecked,
        total_rules=len(active_rules(db, application)),
        clarification=application.clarification,
        decision=application.decision,
        recommendation=(None if user.role == UserRole.INSTITUTION else application.recommendation),
        appeal=application.appeal,
        unreviewed_findings=unreviewed,
        confirmed_deficiencies=confirmed,
        missing_milestones=(
            [] if user.role == UserRole.INSTITUTION else missing_milestones(db, application)
        ),
        events=[_event_out(e, names, user) for e in events],
    )


@router.post("/findings/{finding_id}/review", status_code=201)
def review_finding(
    finding_id: uuid.UUID, body: ReviewIn, user: Staff, db: DB, response: Response
) -> dict[str, str]:
    finding = db.get(Finding, finding_id)
    if finding is None or not finding.is_current:
        raise HTTPException(status_code=404, detail="Finding not found")
    application = load_application(db, finding.application_id, user)
    require_open_for_review(application)
    require_waiting_for_reviewer(application)
    require_case_actor(application, user)
    if finding.status not in OPEN:
        raise HTTPException(status_code=409, detail="Only open findings need a review")
    if body.outcome == "override" and not (body.comment and len(body.comment.strip()) >= 5):
        raise HTTPException(status_code=422, detail="Overriding a finding requires a justification")
    previous = latest_reviews(db, [finding.id]).get(finding.id)
    if previous and previous.outcome.value == body.outcome and previous.comment == body.comment:
        response.status_code = 200  # the same review again: nothing new to record or audit
        return {"status": "unchanged"}
    db.add(
        ReviewDecision(
            finding_id=finding.id,
            application_id=application.id,
            reviewer_id=user.id,
            outcome=ReviewOutcome(body.outcome),
            comment=body.comment,
        )
    )
    record_event(
        db,
        "finding_reviewed",
        application_id=application.id,
        actor_id=user.id,
        finding_id=str(finding.id),
        outcome=body.outcome,
        comment=body.comment,
    )
    db.commit()
    return {"status": "recorded"}


@router.post("/applications/{application_id}/clarification", status_code=202)
def request_clarification(
    application_id: uuid.UUID, body: ClarificationIn, user: Staff, db: DB
) -> dict[str, str]:
    application = load_application(db, application_id, user)
    require_open_for_review(application)
    require_waiting_for_reviewer(application)
    require_case_actor(application, user)
    current = set(
        db.scalars(
            select(Finding.id).where(Finding.application_id == application.id, Finding.is_current)
        )
    )
    if not set(body.finding_ids) <= current:
        raise HTTPException(status_code=422, detail="Unknown finding for this application")
    send_event(
        application.id,
        {
            "type": "request_clarification",
            "message": body.message,
            "finding_ids": [str(f) for f in body.finding_ids],
            "actor_id": str(user.id),
        },
    )
    return {"status": "queued"}


@router.post("/applications/{application_id}/stage", status_code=202)
def update_stage(
    application_id: uuid.UUID, body: StageActionIn, user: StageActor, db: DB
) -> dict[str, str]:
    """Move to the next committee stage on the route (EVC, SAC/SHC, final), or back one stage.

    Both directions need a reason, which goes into the audit trail. A committee officer may only
    act from a committee stage: scrutiny and the final decision stay with reviewers.
    """
    application = load_application(db, application_id, user)
    if user.role == UserRole.COMMITTEE_OFFICER and application.status not in COMMITTEE_STAGES:
        raise HTTPException(
            status_code=403, detail="Committee officers can only act on a committee stage"
        )
    at_decision = application.status == ApplicationStatus.READY_FOR_DECISION
    if user.role == UserRole.COMPETENT_AUTHORITY and not (at_decision and body.action == "revert"):
        raise HTTPException(
            status_code=403,
            detail="The competent authority can only revert a case ready for decision",
        )
    if at_decision and user.role == UserRole.REVIEWER:
        raise HTTPException(status_code=403, detail="The competent authority decides this case")
    require_waiting_for_reviewer(application)
    require_case_actor(application, user)
    prev_stage, next_stage = stage_neighbors(application)
    if body.action == "advance":
        if next_stage is None:
            raise HTTPException(status_code=409, detail="Application is already at the final stage")
        if next_stage == ApplicationStatus.READY_FOR_DECISION and (
            application.status == ApplicationStatus.NEEDS_REVIEW
        ):
            raise HTTPException(
                status_code=409, detail="Recommend an outcome to move this case to decision"
            )
        if application.status in COMMITTEE_STAGES:
            # A case that entered the stage before milestones existed gets its set now.
            ensure_stage_milestones(db, application, actor_id=user.id)
            db.commit()
            if missing := missing_milestones(db, application):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Record the remaining milestones before advancing: " + ", ".join(missing)
                    ),
                )
        if application.status == ApplicationStatus.NEEDS_REVIEW:
            unreviewed, confirmed = review_state(db, application)
            if unreviewed:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Review every open finding before leaving scrutiny "
                        f"({unreviewed} remaining)"
                    ),
                )
            if confirmed:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"{confirmed} confirmed deficiency(ies): request a clarification or reject"
                    ),
                )
        event_type = "advance_stage"
    else:
        if prev_stage is None:
            raise HTTPException(status_code=409, detail="Application cannot be reverted further")
        event_type = "revert_stage"

    send_event(
        application.id,
        {
            "type": event_type,
            "reason": body.reason.strip(),
            "actor_id": str(user.id),
        },
    )
    return {"status": "queued"}


@router.post("/applications/{application_id}/recommendation", status_code=202)
def recommend(
    application_id: uuid.UUID, body: RecommendationIn, user: Staff, db: DB
) -> dict[str, str]:
    """A reviewer's advice to the competent authority. Approval is only recommended for a
    scrutiny-only case with every finding reviewed. Committee routes go by the committee."""
    application = load_application(db, application_id, user)
    if application.status != ApplicationStatus.NEEDS_REVIEW:
        raise HTTPException(status_code=409, detail="Only a case under review can be recommended")
    require_waiting_for_reviewer(application)
    require_case_actor(application, user)
    if body.recommendation == "approve":
        if application.workflow_route != WorkflowRoute.SCRUTINY_ONLY:
            raise HTTPException(
                status_code=409,
                detail="Only a scrutiny-only case can be recommended for approval here",
            )
        unreviewed, confirmed = review_state(db, application)
        if unreviewed:
            raise HTTPException(
                status_code=409,
                detail=f"Review all open findings before approving ({unreviewed} remaining)",
            )
        if confirmed:
            raise HTTPException(
                status_code=409,
                detail=f"{confirmed} confirmed deficiency(ies): request clarification or reject",
            )
    send_event(
        application.id,
        {
            "type": "recommend",
            "recommendation": body.recommendation,
            "reason": body.reason.strip(),
            "actor_id": str(user.id),
        },
    )
    return {"status": "queued"}


@router.post("/applications/{application_id}/decision", status_code=202)
def decide(application_id: uuid.UUID, body: DecisionIn, user: Authority, db: DB) -> dict[str, str]:
    """The final decision. A rejection always needs a reason; an approval that follows the
    recommendation doesn't."""
    application = load_application(db, application_id, user)
    if application.status != ApplicationStatus.READY_FOR_DECISION:
        raise HTTPException(status_code=409, detail="This application is not ready for decision")
    require_waiting_for_reviewer(application)
    require_case_actor(application, user)
    if body.conditions and body.decision != "approve":
        raise HTTPException(status_code=422, detail="Only an approval can carry conditions")
    advice = application.recommendation
    agrees = advice is not None and advice["recommendation"] == body.decision
    reason = body.reason.strip()
    if body.decision == "reject" and len(reason) < 5:
        # A rejected institution is owed the grounds: it needs them to comply or to appeal.
        raise HTTPException(
            status_code=422, detail="Give the institution the reason for rejecting its application"
        )
    if agrees:
        reason = reason or AGREED_REASON  # the advice itself stays internal
    elif len(reason) < 5:
        raise HTTPException(
            status_code=422,
            detail="Give reasons of at least 5 characters for a decision that differs from the "
            "recommendation",
        )
    if body.decision == "approve":
        unreviewed, confirmed = review_state(db, application)
        if unreviewed:
            raise HTTPException(
                status_code=409,
                detail=f"Review all open findings before approving ({unreviewed} remaining)",
            )
        if confirmed:
            raise HTTPException(
                status_code=409,
                detail=f"{confirmed} confirmed deficiency(ies): request clarification or reject",
            )
        # Off by default: placeholder fee amounts must not decide a statutory outcome.
        if (
            get_settings().fee_gates_approval
            and fees.summary(fees.entries_for(db, application.id), application, datetime.now(UTC))[
                "status"
            ]
            == "due"
        ):
            raise HTTPException(
                status_code=409,
                detail="Fees are outstanding on this case; record the payment first",
            )
    send_event(
        application.id,
        {
            "type": "decide",
            "decision": body.decision,
            "reason": reason,
            "conditions": [c.model_dump(mode="json") for c in body.conditions],
            "actor_id": str(user.id),
        },
    )
    return {"status": "queued"}


@router.get("/applications/{application_id}/approval-order.pdf")
def get_approval_order(application_id: uuid.UUID, user: CurrentUser, db: DB) -> Response:
    application = load_application(db, application_id, user)
    if application.status != ApplicationStatus.APPROVED:
        raise HTTPException(status_code=409, detail="Only an approved case has an approval order")
    return Response(approval_order.render(db, application), media_type="application/pdf")


@router.post("/applications/{application_id}/approval-order/esign")
def esign_approval_order(application_id: uuid.UUID, user: Authority, db: DB) -> dict[str, Any]:
    """Mock eSign of the decision. It records a signature only and never changes the status."""
    # Row lock, no eager join: two signings of one case can't both pass the "already signed" check.
    db.execute(select(Application.id).where(Application.id == application_id).with_for_update())
    application = load_application(db, application_id, user)
    if application.status != ApplicationStatus.APPROVED or application.decision is None:
        raise HTTPException(status_code=409, detail="Only an approved case can be signed")
    if "esign" in application.decision:
        raise HTTPException(status_code=409, detail="This approval order is already signed")
    require_case_actor(application, user)
    decision = application.decision
    payload = json.dumps(decision, sort_keys=True, separators=(",", ":"), default=str)
    digest = hashlib.sha256(payload.encode()).hexdigest()
    signed = call(
        db,
        "esign",
        "sign",
        esign.sign,
        application_id=application.id,
        actor_id=user.id,
        institution_id=application.institution_id,
        payload_sha256=digest,
        signer=user.full_name,
    )
    if signed is None:
        db.commit()  # keeps the failed attempt in the audit log
        raise HTTPException(status_code=502, detail="eSign (mock) did not sign the approval order")
    application.decision = {**decision, "esign": {**signed, "payload_sha256": digest}}
    db.commit()
    return {"esign": application.decision["esign"]}


@router.post("/applications/{application_id}/appeal", status_code=202)
def file_appeal(
    application_id: uuid.UUID, body: AppealIn, user: InstitutionUser, db: DB
) -> dict[str, str]:
    application = load_application(db, application_id, user)
    if application.status != ApplicationStatus.REJECTED or (
        runner.status(application.id).waiting_for != "appeal"
    ):
        raise HTTPException(status_code=409, detail="Only a rejected application can be appealed")
    until = (application.decision or {}).get("appeal_until")
    if until is None:
        raise HTTPException(status_code=409, detail="This rejection cannot be appealed")
    if datetime.now(UTC) > datetime.fromisoformat(until):
        raise HTTPException(
            status_code=409,
            detail=f"The appeal window closed on {datetime.fromisoformat(until):%d %B %Y}",
        )
    send_event(
        application.id,
        {"type": "appeal_filed", "grounds": body.grounds.strip(), "actor_id": str(user.id)},
    )
    return {"status": "queued"}


@router.post("/applications/{application_id}/appeal/hearing", status_code=200)
def schedule_appeal_hearing(
    application_id: uuid.UUID, body: HearingIn, user: Authority, db: DB
) -> dict[str, str]:
    """Record the hearing date. A data change only: the appeal stays open in the same state."""
    application = load_application(db, application_id, user)
    if application.status != ApplicationStatus.APPEAL_FILED:
        raise HTTPException(status_code=409, detail="No appeal is awaiting a hearing")
    require_case_actor(application, user)
    if body.hearing_on > datetime.now(UTC).date():
        raise HTTPException(status_code=422, detail="A hearing cannot be set in the future")
    application.appeal = application.appeal | {"hearing_on": body.hearing_on.isoformat()}
    record_event(
        db,
        "appeal_hearing_scheduled",
        application_id=application.id,
        actor_id=user.id,
        hearing_on=body.hearing_on.isoformat(),
    )
    db.commit()
    return {"status": "recorded"}


@router.post("/applications/{application_id}/appeal/decision", status_code=202)
def decide_appeal(
    application_id: uuid.UUID, body: AppealDecisionIn, user: Authority, db: DB
) -> dict[str, str]:
    application = load_application(db, application_id, user)
    if application.status != ApplicationStatus.APPEAL_FILED or (
        runner.status(application.id).waiting_for != "appeal_decision"
    ):
        raise HTTPException(status_code=409, detail="No appeal is awaiting a decision")
    require_case_actor(application, user)
    hearing = (application.appeal or {}).get("hearing_on")
    if hearing is None or date.fromisoformat(hearing) > datetime.now(UTC).date():
        raise HTTPException(status_code=409, detail="Hold the hearing before deciding the appeal")
    send_event(
        application.id,
        {
            "type": "decide_appeal",
            "outcome": body.outcome,
            "reason": body.reason.strip(),
            "actor_id": str(user.id),
        },
    )
    return {"status": "queued"}


@router.get("/applications/{application_id}/ai-brief")
def get_ai_brief(application_id: uuid.UUID, db: DB, user: Staff) -> dict[str, str]:
    """Generate an on-demand local edge AI reviewer brief and clarification draft."""
    application = load_application(db, application_id, user)
    rows = list(
        db.execute(
            select(Finding, ComplianceRule)
            .join(ComplianceRule, ComplianceRule.id == Finding.rule_id)
            .where(
                Finding.application_id == application.id,
                Finding.is_current,
            )
        )
    )
    payload = [
        {
            "rule_id": rule.rule_code,
            "title": rule.title,
            "status": f.status.value if hasattr(f.status, "value") else str(f.status),
            "detail": f.reason or "",
        }
        for f, rule in rows
    ]
    auth_facts = list(
        db.scalars(
            select(ExtractedFact).where(
                ExtractedFact.application_id == application.id,
                ExtractedFact.field_name == "document_authenticity",
            )
        )
    )
    for af in auth_facts:
        if af.value == "fake":
            payload.append(
                {
                    "rule_id": "AUTHENTICITY-SCAN",
                    "title": "Document authenticity scan (advisory)",
                    "status": "needs_review",
                    "detail": f"Possible tampering or duplication: {af.raw_text or af.value}",
                }
            )
    inst = db.get(Institution, application.institution_id)
    inst_name = inst.name if inst else "Institution"
    return {
        "reviewer_brief": summarize_case_findings(payload),
        "clarification_draft": draft_clarification_notice(inst_name, payload),
    }
