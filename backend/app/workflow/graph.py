"""The case workflow for one application, as a LangGraph state machine.

    START → wait_for_extraction ⟲ → evaluate → human_review
               ↑                                   ├─ recommend → recommend → human_review
               │                                   ├─ decide (authority) → finalize
               │                                   │      ├─ approve → END
               │                                   │      └─ reject → await_appeal
               │                                   │           → file_appeal → await_appeal_decision
               │                                   │           → decide_appeal → END
               │                                   ├─ clarification → request_clarification
               │                                   │      → await_institution ⟲ (until resubmitted)
               └── resubmitted / reevaluate ───────┘

Pauses (`interrupt`) wait for the outside world: extraction to finish, a reviewer to act, or the
institution to resubmit. State is checkpointed in Postgres, so a case can wait for days and
resume in any worker process. On resume LangGraph re-runs the paused node from the top, so nodes
that pause do nothing else; side effects live in separate nodes that run exactly once per pass.

The database (applications, findings, events) remains the source of truth; graph state only
holds what the workflow needs to route and to compute what changed between evaluations.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from sqlalchemy import select

from app import fees, undertakings
from app.audit import record_event
from app.config import get_settings
from app.db import SessionLocal
from app.integrations.tasks import request_nsws_push
from app.milestones import ensure_stage_milestones, missing_milestones, stage_milestones
from app.models import Application, Document, Finding
from app.models.enums import (
    ApplicationStatus,
    FindingStatus,
    MilestoneStatus,
    ProcessingStatus,
    WorkflowRoute,
)
from app.notifications import producers
from app.queues import COMMITTEE_STAGES, clear_stale_assignment
from app.routing import ROUTE_STAGES
from app.rules.engine import active_rules, evaluate
from app.workflow.affected import affected_rule_codes, changed_documents, document_snapshot

CLEAN = {FindingStatus.PASS, FindingStatus.NOT_APPLICABLE}
# A committee's recommendation milestone, read as the verdict the authority is advised to give.
COMMITTEE_VERDICT = {
    "supports": "approve",
    "supports_with_conditions": "approve",
    "does_not_support": "reject",
}


def stage_neighbors(
    application: Application,
) -> tuple[ApplicationStatus | None, ApplicationStatus | None]:
    """Return (previous_stage, next_stage) along the application's configured workflow route."""
    ladder = ROUTE_STAGES.get(application.workflow_route, ROUTE_STAGES[WorkflowRoute.SCRUTINY_ONLY])
    if application.status not in ladder:
        return None, None
    idx = ladder.index(application.status)
    prev_stage = ladder[idx - 1] if idx > 0 else None
    next_stage = ladder[idx + 1] if idx + 1 < len(ladder) else None
    return prev_stage, next_stage


class CaseState(TypedDict, total=False):
    application_id: str
    evaluated_documents: dict[str, str]  # {doc id: doc type} at the last evaluation
    round: int
    rechecked: list[str]
    extraction_pending: bool
    event: dict[str, Any]  # the last external event that resumed the graph


def _application(db, state: CaseState) -> Application:
    return db.get(Application, uuid.UUID(state["application_id"]))


# --- Nodes ---------------------------------------------------------------------------------


def wait_for_extraction(state: CaseState) -> CaseState:
    with SessionLocal() as db:
        application = _application(db, state)
        pending = db.scalar(
            select(Document.id).where(
                Document.application_id == application.id,
                Document.is_current,
                Document.processing_status.in_(
                    [ProcessingStatus.PENDING, ProcessingStatus.PROCESSING]
                ),
            )
        )
        if pending is None:
            return {"extraction_pending": False}
        if application.status != ApplicationStatus.PROCESSING:
            application.status = ApplicationStatus.PROCESSING
            db.commit()
    interrupt({"waiting_for": "extraction"})
    return {"extraction_pending": True}  # re-check on the next pass


def evaluate_rules(state: CaseState) -> CaseState:
    with SessionLocal() as db:
        application = _application(db, state)
        current = document_snapshot(db, application)
        rules = active_rules(db, application)
        previous = state.get("evaluated_documents")
        forced = state.get("event", {}).get("type") == "reevaluate"
        if previous is None or forced:
            only = None  # first evaluation, or reviewer asked for a full re-run
        else:
            only = affected_rule_codes(db, application, rules, changed_documents(previous, current))

        findings = evaluate(db, application, only=only)
        db.flush()
        rechecked = sorted({r.rule_code for r in rules} if only is None else only)
        statuses = list(
            db.scalars(
                select(Finding.status).where(
                    Finding.application_id == application.id, Finding.is_current
                )
            )
        )
        previous_status = application.status
        ladder = ROUTE_STAGES.get(
            application.workflow_route, ROUTE_STAGES[WorkflowRoute.SCRUTINY_ONLY]
        )
        # If every scrutiny check passed, move on to the next stage in the route (EVC for
        # multi-stage routes). Scrutiny-only cases wait here: a reviewer recommends, then the
        # authority decides.
        clean = all(s in CLEAN for s in statuses)
        application.status = (
            ladder[1]
            if clean and ladder[1] != ApplicationStatus.READY_FOR_DECISION
            else ApplicationStatus.NEEDS_REVIEW
        )
        if previous_status == ApplicationStatus.READY_FOR_DECISION:
            application.recommendation = None  # made on evidence that has now changed
        round_no = state.get("round", 0) + 1
        clear_stale_assignment(db, application, None)
        record_event(
            db,
            "application_evaluated",
            application_id=application.id,
            from_status=previous_status,
            to_status=application.status,
            round=round_no,
            rechecked=rechecked,
            carried_over=len(rules) - len(rechecked),
            findings={s.value: statuses.count(s) for s in FindingStatus if statuses.count(s)},
            new_findings=len(findings),
        )
        # After the evaluation event, so the audit trail reads in the order things happened.
        ensure_stage_milestones(db, application, previous_status)
        if application.status != previous_status:
            producers.stage_entered(db, application, f"round-{round_no}")
        db.commit()
    return {"evaluated_documents": current, "rechecked": rechecked, "round": round_no}


def human_review(state: CaseState) -> CaseState:
    event = interrupt({"waiting_for": "reviewer"})
    return {"event": event}


def request_clarification(state: CaseState) -> CaseState:
    event = state["event"]
    with SessionLocal() as db:
        application = _application(db, state)
        previous = application.status
        application.status = ApplicationStatus.CLARIFICATION_REQUESTED
        requested_at = datetime.now(UTC)
        application.clarification = {
            "message": event["message"],
            "finding_ids": event["finding_ids"],
            "requested_by": event["actor_id"],
            "requested_at": requested_at.isoformat(),
        }
        clear_stale_assignment(db, application, uuid.UUID(event["actor_id"]))
        record_event(
            db,
            "clarification_requested",
            application_id=application.id,
            actor_id=uuid.UUID(event["actor_id"]),
            from_status=previous,
            to_status=application.status,
            message=event["message"],
            finding_ids=event["finding_ids"],
        )
        ensure_stage_milestones(db, application, previous, uuid.UUID(event["actor_id"]))
        producers.clarification_requested(
            db,
            application,
            event["message"],
            requested_at.isoformat(),
            producers.respond_by(application),
        )
        db.commit()
    return {}


def await_institution(state: CaseState) -> CaseState:
    event = interrupt({"waiting_for": "institution"})
    return {"event": event}


def recommend(state: CaseState) -> CaseState:
    """A reviewer's advice on the case: it moves the case to the authority's decision stage."""
    event = state["event"]
    with SessionLocal() as db:
        application = _application(db, state)
        previous = application.status
        actor = uuid.UUID(event["actor_id"])
        recorded_at = datetime.now(UTC).isoformat()
        application.status = ApplicationStatus.READY_FOR_DECISION
        application.recommendation = {
            "recommendation": event["recommendation"],
            "reason": event["reason"],
            "by": event["actor_id"],
            "at": recorded_at,
            "source": "reviewer",
        }
        clear_stale_assignment(db, application, actor)
        record_event(
            db,
            "recommendation_made",
            application_id=application.id,
            actor_id=actor,
            from_status=previous,
            to_status=application.status,
            recommendation=event["recommendation"],
            reason=event["reason"],
        )
        ensure_stage_milestones(db, application, previous, actor)
        producers.stage_entered(db, application, recorded_at)
        db.commit()
    return {}


def finalize(state: CaseState) -> CaseState:
    event = state["event"]
    approved = event["decision"] == "approve"
    with SessionLocal() as db:
        application = _application(db, state)
        previous = application.status
        advice = application.recommendation
        actor = uuid.UUID(event["actor_id"])
        application.status = ApplicationStatus.APPROVED if approved else ApplicationStatus.REJECTED
        decided_at = datetime.now(UTC)
        # The appeal window applies to rejections only.
        appeal = (
            {}
            if approved
            else {
                "appeal_until": (
                    decided_at + timedelta(days=get_settings().appeal_window_days)
                ).isoformat()
            }
        )
        application.decision = {
            "decision": event["decision"],
            "reason": event["reason"],
            "decided_by": event["actor_id"],
            "decided_at": decided_at.isoformat(),
            **appeal,
        }
        conds = event.get("conditions") or []
        if conds:  # same transaction as the decision, so a case is never approved without them
            ids = undertakings.create(db, application, conds, actor, decided_at)
            # A new dict, so the JSONB change is tracked (in-place edits can be lost on flush).
            application.decision = {**application.decision, "conditions": ids}
        if approved:
            fees.hold_deposit(db, application, actor)  # same transaction as the approval
        clear_stale_assignment(db, application, actor)
        record_event(
            db,
            "application_decided",
            application_id=application.id,
            actor_id=actor,
            from_status=previous,
            to_status=application.status,
            decision=event["decision"],
            reason=event["reason"],
            recommendation=advice["recommendation"] if advice else None,
            agrees_with_recommendation=bool(advice)
            and advice["recommendation"] == event["decision"],
            conditions=len(conds),
        )
        ensure_stage_milestones(db, application, previous, actor)
        producers.decision_made(
            db,
            application,
            event["decision"],
            event["reason"],
            decided_at.isoformat(),
            conditions=len(conds),
        )
        db.commit()
        request_nsws_push(application.id)
    return {}


def await_appeal(state: CaseState) -> CaseState:
    event = interrupt({"waiting_for": "appeal"})
    return {"event": event}


def file_appeal(state: CaseState) -> CaseState:
    event = state["event"]
    with SessionLocal() as db:
        application = _application(db, state)
        previous = application.status
        actor = uuid.UUID(event["actor_id"])
        filed_at = datetime.now(UTC).isoformat()
        application.status = ApplicationStatus.APPEAL_FILED
        application.appeal = {
            "grounds": event["grounds"],
            "filed_by": event["actor_id"],
            "filed_at": filed_at,
            "hearing_on": None,
            "outcome": None,
            "reason": None,
            "decided_by": None,
            "decided_at": None,
        }
        clear_stale_assignment(db, application, None)
        record_event(
            db,
            "appeal_filed",
            application_id=application.id,
            actor_id=actor,
            from_status=previous,
            to_status=application.status,
            grounds=event["grounds"],
        )
        producers.stage_entered(db, application, filed_at)
        db.commit()
    return {}


def await_appeal_decision(state: CaseState) -> CaseState:
    event = interrupt({"waiting_for": "appeal_decision"})
    return {"event": event}


def decide_appeal(state: CaseState) -> CaseState:
    """Uphold the rejection (closed) or overturn it (approved). Only the authority gets here."""
    event = state["event"]
    overturn = event["outcome"] == "overturn"
    with SessionLocal() as db:
        application = _application(db, state)
        previous = application.status
        actor = uuid.UUID(event["actor_id"])
        decided_at = datetime.now(UTC).isoformat()
        application.status = ApplicationStatus.APPROVED if overturn else ApplicationStatus.CLOSED
        if overturn:
            application.decision = {
                "decision": "approve",
                "reason": event["reason"],
                "decided_by": event["actor_id"],
                "decided_at": decided_at,
                "on_appeal": True,
            }
        application.appeal = application.appeal | {
            "outcome": event["outcome"],
            "reason": event["reason"],
            "decided_by": event["actor_id"],
            "decided_at": decided_at,
        }
        if overturn:
            fees.hold_deposit(db, application, actor)
        clear_stale_assignment(db, application, actor)
        record_event(
            db,
            "appeal_decided",
            application_id=application.id,
            actor_id=actor,
            from_status=previous,
            to_status=application.status,
            outcome=event["outcome"],
            reason=event["reason"],
        )
        producers.appeal_decided(db, application, event["outcome"], event["reason"], decided_at)
        db.commit()
        request_nsws_push(application.id)
    return {}


def _committee_recommendation(
    db, application: Application, stage: ApplicationStatus
) -> dict[str, Any] | None:
    """The committee's recommendation milestone for the stage the case just left, as advice."""
    row = next(
        (
            m
            for m in stage_milestones(db, application.id, stage.value)
            if m.kind == "recommendation" and m.status == MilestoneStatus.DONE
        ),
        None,
    )
    if row is None:
        return None
    return {
        "recommendation": COMMITTEE_VERDICT[row.data["value"]],
        "value": row.data["value"],  # keeps "with conditions" so the authority can prefill
        "reason": row.data["rationale"],
        "by": str(row.completed_by) if row.completed_by else None,
        "at": row.completed_at.isoformat() if row.completed_at else None,
        "source": "committee",
    }


def transition_stage(state: CaseState) -> CaseState:
    """Advance to the next committee stage or revert to the previous stage with mandatory reason."""
    event = state["event"]
    direction = event["type"]  # "advance_stage" | "revert_stage"
    with SessionLocal() as db:
        application = _application(db, state)
        prev_stage, next_stage = stage_neighbors(application)
        target = next_stage if direction == "advance_stage" else prev_stage
        actor = uuid.UUID(event["actor_id"])
        # The API checks this too; here it stops a stale request from skipping the gate.
        if (
            direction == "advance_stage"
            and application.status in COMMITTEE_STAGES
            and (missing := missing_milestones(db, application))
        ):
            record_event(
                db,
                "stage_advance_blocked",
                application_id=application.id,
                actor_id=actor,
                missing=missing,
            )
            db.commit()
            return {}
        if target is not None:
            previous = application.status
            application.status = target
            if target == ApplicationStatus.READY_FOR_DECISION:
                application.recommendation = _committee_recommendation(db, application, previous)
            elif previous == ApplicationStatus.READY_FOR_DECISION:
                application.recommendation = None
            clear_stale_assignment(db, application, actor)
            record_event(
                db,
                "stage_advanced" if direction == "advance_stage" else "stage_reverted",
                application_id=application.id,
                actor_id=actor,
                from_status=previous,
                to_status=target,
                reason=event.get("reason", ""),
            )
            ensure_stage_milestones(db, application, previous, actor)
            producers.stage_entered(
                db,
                application,
                datetime.now(UTC).isoformat(),
                reverted=direction == "revert_stage",
                reason=event.get("reason", ""),
            )
            db.commit()
    return {}


# --- Routing -------------------------------------------------------------------------------


def after_extraction(state: CaseState) -> Literal["wait_for_extraction", "evaluate"]:
    return "wait_for_extraction" if state.get("extraction_pending") else "evaluate"


def after_review(
    state: CaseState,
) -> Literal[
    "finalize",
    "recommend",
    "request_clarification",
    "wait_for_extraction",
    "transition_stage",
    "human_review",
]:
    match state["event"].get("type"):
        case "recommend":
            return "recommend"
        case "decide":
            return "finalize"
        case "request_clarification":
            return "request_clarification"
        case "advance_stage" | "revert_stage":
            return "transition_stage"
        case "reevaluate" | "documents_changed":
            return "wait_for_extraction"
        case _:  # anything else (e.g. a stray event) keeps waiting for the reviewer
            return "human_review"


def after_institution(state: CaseState) -> Literal["wait_for_extraction", "await_institution"]:
    # Re-uploads during clarification process in the background; only resubmission continues.
    resubmitted = state["event"].get("type") == "resubmitted"
    return "wait_for_extraction" if resubmitted else "await_institution"


def after_finalize(state: CaseState) -> Literal["await_appeal", "__end__"]:
    return "await_appeal" if state["event"]["decision"] == "reject" else END


def after_appeal(state: CaseState) -> Literal["file_appeal", "await_appeal"]:
    # Uploads and stray events while the appeal is open leave the decision alone.
    return "file_appeal" if state["event"].get("type") == "appeal_filed" else "await_appeal"


def after_appeal_decision(
    state: CaseState,
) -> Literal["decide_appeal", "await_appeal_decision"]:
    return (
        "decide_appeal"
        if state["event"].get("type") == "decide_appeal"
        else "await_appeal_decision"
    )


def build() -> StateGraph:
    g = StateGraph(CaseState)
    g.add_node("wait_for_extraction", wait_for_extraction)
    g.add_node("evaluate", evaluate_rules)
    g.add_node("human_review", human_review)
    g.add_node("recommend", recommend)
    g.add_node("transition_stage", transition_stage)
    g.add_node("request_clarification", request_clarification)
    g.add_node("await_institution", await_institution)
    g.add_node("finalize", finalize)
    g.add_node("await_appeal", await_appeal)
    g.add_node("file_appeal", file_appeal)
    g.add_node("await_appeal_decision", await_appeal_decision)
    g.add_node("decide_appeal", decide_appeal)

    g.add_edge(START, "wait_for_extraction")
    g.add_conditional_edges("wait_for_extraction", after_extraction)
    g.add_edge("evaluate", "human_review")
    g.add_conditional_edges("human_review", after_review)
    g.add_edge("recommend", "human_review")
    g.add_edge("transition_stage", "human_review")
    g.add_edge("request_clarification", "await_institution")
    g.add_conditional_edges("await_institution", after_institution)
    g.add_conditional_edges("finalize", after_finalize, {"await_appeal": "await_appeal", END: END})
    g.add_conditional_edges("await_appeal", after_appeal)
    g.add_edge("file_appeal", "await_appeal_decision")
    g.add_conditional_edges("await_appeal_decision", after_appeal_decision)
    g.add_edge("decide_appeal", END)
    return g
