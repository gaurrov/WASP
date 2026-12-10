"""Derive the obligations that should be alerted on *right now* from the current data.

Each detector is a function of (application, now) that returns zero or more Obligations. The
scan turns them into alerts; an obligation that stops being returned (e.g. a renewed certificate
was uploaded) is how an alert gets resolved. Detectors never send anything themselves.
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.lease import assess, lease_facts, rule_params
from app.milestones import day_end, stage_milestones, template_for
from app.models import Alert, Application, Document, ExtractedFact, Undertaking, WorkflowEvent
from app.models.enums import (
    AlertStatus,
    ApplicationStatus,
    MilestoneStatus,
    Severity,
    UndertakingStatus,
)

# Applications whose obligations are monitored: under review, waiting, or approved.
MONITORED = {
    ApplicationStatus.SUBMITTED,
    ApplicationStatus.PROCESSING,
    ApplicationStatus.NEEDS_REVIEW,
    ApplicationStatus.EVC_REVIEW,
    ApplicationStatus.SAC_SHC_REVIEW,
    ApplicationStatus.CLARIFICATION_REQUESTED,
    ApplicationStatus.READY_FOR_DECISION,
    ApplicationStatus.APPEAL_FILED,
    ApplicationStatus.APPROVED,
}
# Stages a reviewer owns. Committee stages have their own stage deadline (committee_stage_sla).
AWAITING_REVIEW = {ApplicationStatus.NEEDS_REVIEW}
# Stages the competent authority owns: the decision, and an appeal awaiting its decision.
AUTHORITY_STAGES = {ApplicationStatus.READY_FOR_DECISION, ApplicationStatus.APPEAL_FILED}
COMMITTEE_STAGES = {ApplicationStatus.EVC_REVIEW, ApplicationStatus.SAC_SHC_REVIEW}
CERTIFICATE_LABELS = {"fire_noc": "Fire safety NOC"}


@dataclass
class Obligation:
    dedup_key: str
    institution_id: uuid.UUID
    application_id: uuid.UUID
    alert_type: str
    audience: str  # "institution" | "reviewer" | "committee"
    severity: Severity
    title: str
    message: str
    due_at: datetime
    details: dict[str, Any] = field(default_factory=dict)


TIERS = ("notice", "warning", "imminent", "overdue")


def alert_tier(alert: Alert, now: datetime) -> str | None:
    """How close an open alert is to its due date. Derived from the clock, never stored."""
    if alert.status == AlertStatus.RESOLVED or alert.due_at is None:
        return None
    if now > alert.due_at or alert.status in (AlertStatus.OVERDUE, AlertStatus.ESCALATED):
        return "overdue"
    # shortcut: window starts at created_at, so a reopened alert keeps its first start;
    # store a window start if that matters.
    start = alert.created_at or now
    window = (alert.due_at - start).total_seconds()
    used = (now - start).total_seconds() / window if window > 0 else 1.0
    settings = get_settings()
    if used >= settings.alert_tier_imminent:
        return "imminent"
    return "warning" if used >= settings.alert_tier_warning else "notice"


def _start_of_day(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=UTC)


def certificate_expiry(db: Session, app: Application, now: datetime) -> list[Obligation]:
    """Certificates whose extracted validity date is within the warning window or past."""
    settings = get_settings()
    rows = db.execute(
        select(ExtractedFact, Document)
        .join(Document, Document.id == ExtractedFact.document_id)
        .where(
            Document.application_id == app.id,
            Document.is_current,
            ExtractedFact.field_name == "valid_until",
        )
    ).all()
    obligations = []
    for fact, document in rows:
        try:
            valid_until = date.fromisoformat(fact.value)
        except (TypeError, ValueError):
            continue  # unreadable dates are already a finding for the reviewer
        days = (valid_until - now.date()).days
        if days > settings.expiry_warning_days:
            continue
        label = CERTIFICATE_LABELS.get(document.doc_type.value, document.doc_type.value)
        if days < 0:
            severity, when = Severity.CRITICAL, f"expired on {valid_until:%d %b %Y}"
        elif days <= settings.expiry_urgent_days:
            severity, when = Severity.HIGH, f"expires in {days} days ({valid_until:%d %b %Y})"
        else:
            severity, when = Severity.MEDIUM, f"expires in {days} days ({valid_until:%d %b %Y})"
        obligations.append(
            Obligation(
                dedup_key=f"cert-expiry:{app.id}:{document.doc_type.value}",
                institution_id=app.institution_id,
                application_id=app.id,
                alert_type="certificate_expiry",
                audience="institution",
                severity=severity,
                title=f"{label} {when}",
                message=(
                    f"Upload a renewed {label} to this application. The alert closes "
                    "automatically once a document with a later validity date is processed."
                ),
                due_at=_start_of_day(valid_until),
                details={
                    "document_id": str(document.id),
                    "fact_id": str(fact.id),
                    "valid_until": valid_until.isoformat(),
                    "days_remaining": days,
                },
            )
        )
    return obligations


LEASE_SEVERITY = {
    "within_365": Severity.LOW,
    "within_180": Severity.MEDIUM,
    "within_90": Severity.HIGH,
    "breached": Severity.CRITICAL,
}


def lease_cliff(db: Session, app: Application, now: datetime) -> list[Obligation]:
    """Leased land whose last safe admission date is inside a warning window or past. A lease
    that can't be read keeps a review alert open rather than letting the old one clear."""
    status = assess(
        app.declared.get("programme"),
        lease_facts(db, [app.id]).get(app.id, {}),
        rule_params(db),
        now.date(),
        get_settings().low_confidence_threshold,
    )
    if status is None or status.tier in ("unknown", "ok"):
        return []
    fact = status.expiry_fact or status.tenure_fact
    if status.tier not in LEASE_SEVERITY:  # unreadable or unknown_course: a person must check it
        return [
            Obligation(
                dedup_key=f"lease-cliff:{app.id}:unreadable",
                institution_id=app.institution_id,
                application_id=app.id,
                alert_type="lease_cliff",
                audience="institution",
                severity=Severity.MEDIUM,
                title="Leased land: the lease could not be read reliably",
                message=(
                    f"{status.note} Upload a readable lease deed to this application. "
                    "The course length is a provisional working table."
                ),
                due_at=_start_of_day(now.date()),
                details={
                    "document_id": str(fact.document_id),
                    "fact_id": str(fact.id),
                    "tier": status.tier,
                    "provisional": True,
                },
            )
        ]
    cliff = status.t_cliff
    when = "has passed" if status.tier == "breached" else f"is {status.days_remaining} days away"
    return [
        Obligation(
            dedup_key=f"lease-cliff:{app.id}:{status.tier}",
            institution_id=app.institution_id,
            application_id=app.id,
            alert_type="lease_cliff",
            audience="institution",
            severity=LEASE_SEVERITY[status.tier],
            title=f"Leased land: last safe admission {cliff:%d %b %Y} {when}",
            message=(
                f"The lease ends {status.lease_expiry:%d %b %Y}, too soon for a "
                f"{status.course_years}-year course admitted after {cliff:%d %b %Y}. Upload a "
                "renewed lease deed to this application. The alert closes automatically once a "
                "document with a later expiry date is processed. The course length is a "
                "provisional working table."
            ),
            due_at=_start_of_day(cliff),
            details={
                "document_id": str(fact.document_id),
                "fact_id": str(fact.id),
                "lease_expiry": status.lease_expiry.isoformat(),
                "t_cliff": cliff.isoformat(),
                "course_years": status.course_years,
                "days_remaining": status.days_remaining,
                "tier": status.tier,
                "provisional": True,
            },
        )
    ]


def clarification_response(db: Session, app: Application, now: datetime) -> list[Obligation]:
    """An open clarification request is a task for the institution with a response deadline."""
    if app.status != ApplicationStatus.CLARIFICATION_REQUESTED or not app.clarification:
        return []
    requested_at = datetime.fromisoformat(app.clarification["requested_at"])
    due = requested_at + timedelta(days=get_settings().clarification_response_days)
    overdue = now > due
    return [
        Obligation(
            dedup_key=f"clarification:{app.id}:{requested_at.isoformat()}",
            institution_id=app.institution_id,
            application_id=app.id,
            alert_type="clarification_response",
            audience="institution",
            severity=Severity.HIGH if overdue else Severity.LOW,
            title=(
                f"Clarification response overdue since {due:%d %b %Y}"
                if overdue
                else f"Respond to AICTE's clarification request by {due:%d %b %Y}"
            ),
            message=app.clarification["message"],
            due_at=due,
            details={"requested_at": requested_at.isoformat()},
        )
    ]


_SLA_MESSAGE = {
    "reviewer": "This application is waiting for a reviewer's decision or clarification.",
    "authority": "This case is waiting for the competent authority's decision.",
    "committee": "This committee stage has been open longer than its target.",
}


def _sla_obligation(
    app: Application, since: datetime, now: datetime, audience: str, alert_type: str, label: str
) -> list[Obligation]:
    """The stage deadline, alerted two days before it falls due."""
    due = since + timedelta(days=get_settings().review_sla_days)
    if now < due - timedelta(days=2):
        return []
    overdue = now > due
    return [
        Obligation(
            dedup_key=f"review-sla:{app.id}:{since.isoformat()}",
            institution_id=app.institution_id,
            application_id=app.id,
            alert_type=alert_type,
            audience=audience,
            severity=Severity.HIGH if overdue else Severity.MEDIUM,
            title=(
                f"{label} overdue since {due:%d %b %Y}"
                if overdue
                else f"{label} due by {due:%d %b %Y}"
            ),
            message=_SLA_MESSAGE[audience],
            due_at=due,
            details={"waiting_since": since.isoformat()},
        )
    ]


def _entered_at(db: Session, app: Application, statuses: list[str]) -> datetime | None:
    return db.scalar(
        select(WorkflowEvent.created_at)
        .where(WorkflowEvent.application_id == app.id, WorkflowEvent.to_status.in_(statuses))
        .order_by(WorkflowEvent.created_at.desc())
        .limit(1)
    )


def review_sla(db: Session, app: Application, now: datetime) -> list[Obligation]:
    """Applications waiting for a reviewer longer than the SLA. Reviewer-owned stages only: a
    case held by the committee is the committee's alert (committee_stage_sla)."""
    if app.status not in AWAITING_REVIEW:
        return []
    since = _entered_at(db, app, [s.value for s in AWAITING_REVIEW])
    if since is None:
        return []
    return _sla_obligation(app, since, now, "reviewer", "review_sla", "Review")


def decision_sla(db: Session, app: Application, now: datetime) -> list[Obligation]:
    """Cases waiting for the competent authority longer than the SLA."""
    if app.status not in AUTHORITY_STAGES:
        return []
    since = _entered_at(db, app, [s.value for s in AUTHORITY_STAGES])
    if since is None:
        return []
    return _sla_obligation(app, since, now, "authority", "decision_sla", "Decision")


def committee_stage_sla(db: Session, app: Application, now: datetime) -> list[Obligation]:
    """The committee officer's stage deadline, counted from entering the stage.

    Milestones carry their own deadlines (milestone_due). While one of those is already due or
    overdue it is the more specific alert, so the stage deadline stays quiet rather than
    saying the same thing twice.
    """
    if app.status not in COMMITTEE_STAGES:
        return []
    since = _entered_at(db, app, [app.status.value])
    if since is None:
        return []
    notice = timedelta(days=get_settings().milestone_notice_days)
    for m in stage_milestones(db, app.id, app.status.value):
        if (
            m.status == MilestoneStatus.PENDING
            and m.due_at is not None
            and now >= m.due_at - notice
        ):
            return []
    return _sla_obligation(app, since, now, "committee", "committee_stage_sla", "Committee stage")


def milestone_due(db: Session, app: Application, now: datetime) -> list[Obligation]:
    """A committee milestone with a deadline, from shortly before it falls due until it is done.

    Aimed at the committee (and staff). Overdue ones are high severity and escalate through the
    usual alert lifecycle. A milestone that was voided or completed stops being an obligation,
    which is how its alert resolves.
    """
    template = template_for(app.status.value)
    if template is None:
        return []
    notice = timedelta(days=get_settings().milestone_notice_days)
    obligations = []
    for m in stage_milestones(db, app.id, app.status.value):
        definition = template.get(m.kind)
        if m.status != MilestoneStatus.PENDING or m.due_at is None or definition is None:
            continue
        if now < m.due_at - notice:
            continue
        overdue = now > m.due_at
        obligations.append(
            Obligation(
                dedup_key=f"milestone:{app.id}:{m.stage}:{m.kind}:{m.round}",
                institution_id=app.institution_id,
                application_id=app.id,
                alert_type="milestone_due",
                audience="committee",
                severity=Severity.HIGH if overdue else Severity.MEDIUM,
                title=(
                    f"{definition.label} overdue since {m.due_at:%d %b %Y}"
                    if overdue
                    else f"{definition.label} due by {m.due_at:%d %b %Y}"
                ),
                message="This committee stage can't move on until the milestone is recorded.",
                due_at=m.due_at,
                details={"milestone_id": str(m.id), "kind": m.kind, "stage": m.stage},
            )
        )
    return obligations


def evc_visit_upcoming(db: Session, app: Application, now: datetime) -> list[Obligation]:
    """Tells the institution an expert visit is scheduled, from the moment it is booked until the
    day has passed or the visit is recorded as done. Says when and how many people, nothing else."""
    if app.status != ApplicationStatus.EVC_REVIEW:
        return []
    rows = stage_milestones(db, app.id, app.status.value)
    template = template_for(app.status.value)
    if template is None:
        return []
    scheduled = next(
        (
            m
            for m in rows
            if (d := template.get(m.kind)) and d.input == "schedule" and m.status == "done"
        ),
        None,
    )
    if scheduled is None:
        return []
    held = any(
        (d := template.get(m.kind)) and d.input == "occurred" and m.status == "done" for m in rows
    )
    visit_day = date.fromisoformat(scheduled.data["date"])
    if held or now.date() > visit_day:
        return []
    panel = len(scheduled.data.get("panel", []))
    return [
        Obligation(
            dedup_key=f"visit:{app.id}:{scheduled.stage}:{scheduled.round}",
            institution_id=app.institution_id,
            application_id=app.id,
            alert_type="evc_visit_upcoming",
            audience="institution",
            severity=Severity.LOW,
            title=f"Expert visit on {visit_day:%d %b %Y}",
            message=(
                f"A panel of {panel} will visit your institution on {visit_day:%d %b %Y}. "
                "Keep the original documents and the facilities ready to show."
            ),
            due_at=day_end(visit_day),
            details={"visit_date": visit_day.isoformat(), "panel_size": panel},
        )
    ]


def undertaking_due(db: Session, app: Application, now: datetime) -> list[Obligation]:
    """Conditions of an approval: the institution's to evidence before the due date, the
    authority's once it has passed, and a reviewer's while submitted evidence waits. Accepted or
    waived conditions drop out, so their alerts resolve; a rejection reopens the institution's."""
    if app.status != ApplicationStatus.APPROVED:
        return []
    notice = timedelta(days=get_settings().undertaking_notice_days)
    review_days = timedelta(days=get_settings().review_sla_days)
    obligations = []
    for u in db.scalars(select(Undertaking).where(Undertaking.application_id == app.id)):
        details = {"undertaking_id": str(u.id)}
        if u.status == UndertakingStatus.OPEN and now >= u.due_at - notice:
            overdue = now > u.due_at
            obligations.append(
                Obligation(
                    dedup_key=f"undertaking:{u.id}",
                    institution_id=app.institution_id,
                    application_id=app.id,
                    alert_type="undertaking_due",
                    audience="institution",
                    severity=Severity.HIGH if overdue else u.severity,
                    title=(
                        f"Condition overdue since {u.due_at:%d %b %Y}"
                        if overdue
                        else f"Condition due by {u.due_at:%d %b %Y}"
                    ),
                    message=u.text,
                    due_at=u.due_at,
                    details=details,
                )
            )
            if overdue:
                obligations.append(
                    Obligation(
                        dedup_key=f"undertaking-overdue:{u.id}",
                        institution_id=app.institution_id,
                        application_id=app.id,
                        alert_type="undertaking_overdue",
                        audience="authority",
                        severity=Severity.HIGH,
                        title=f"Condition overdue since {u.due_at:%d %b %Y}",
                        message="The institution has not evidenced this condition of approval.",
                        due_at=u.due_at,
                        details=details,
                    )
                )
        elif u.status == UndertakingStatus.SUBMITTED and u.submitted_at is not None:
            obligations.append(
                Obligation(
                    dedup_key=f"undertaking-review:{u.id}:{u.submitted_at.isoformat()}",
                    institution_id=app.institution_id,
                    application_id=app.id,
                    alert_type="undertaking_review",
                    audience="reviewer",
                    severity=Severity.MEDIUM,
                    title="Evidence for a condition of approval is waiting for review",
                    message="Accept it, or send it back with a note.",
                    due_at=u.submitted_at + review_days,
                    details=details,
                )
            )
    return obligations


DETECTORS = [
    certificate_expiry,
    lease_cliff,
    clarification_response,
    review_sla,
    decision_sla,
    committee_stage_sla,
    milestone_due,
    evc_visit_upcoming,
    undertaking_due,
]


def obligations_for(db: Session, app: Application, now: datetime) -> list[Obligation]:
    if app.status not in MONITORED:
        return []
    return [o for detect in DETECTORS for o in detect(db, app, now)]
