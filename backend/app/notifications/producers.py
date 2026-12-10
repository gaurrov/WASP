"""What gets said, and to whom. Each producer is called from the code that made the change, in
its transaction, with a deterministic dedupe key so repeats are harmless.

Wording is plain and kept to what the recipient may know: institutions never hear about internal
staffing, committee notes or recommendations.
"""

import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.checklists import APPLICATION_TYPES
from app.config import get_settings
from app.models import Alert, Application, Expert, Institution, Notification, User
from app.models.enums import AlertStatus, ApplicationStatus
from app.monitoring.obligations import TIERS, alert_tier
from app.notifications.core import (
    holder_or_pool,
    institution_users,
    notify,
    notify_email,
    resolve_recipients,
)
from app.queues import STAFF_OWNERS, OwnerRole, stage_owner

IST = timezone(timedelta(hours=5, minutes=30))  # India has no DST, so no tzdata is needed

STAGE_PHRASE = {
    ApplicationStatus.NEEDS_REVIEW: "scrutiny",
    ApplicationStatus.EVC_REVIEW: "the expert visit committee stage",
    ApplicationStatus.SAC_SHC_REVIEW: "the hearing committee stage",
    ApplicationStatus.READY_FOR_DECISION: "the decision stage",
    ApplicationStatus.APPEAL_FILED: "an appeal",
}


def case_link(application: Application) -> str:
    return f"/applications/{application.id}"


def case_label(db: Session, application: Application) -> str:
    kind = APPLICATION_TYPES[application.application_type].label
    institution = db.get(Institution, application.institution_id)
    name = institution.name if institution else "An institution"
    return f"{kind} {application.academic_year} from {name}"


def _stamp(moment: datetime) -> str:
    return moment.isoformat()


# --- Alerts -------------------------------------------------------------------------------


def alert_event(
    db: Session, alert: Alert, event: str, now: datetime, application: Application
) -> list[Notification]:
    """Tell the audience an alert was raised, went overdue, escalated or reopened."""
    escalated = event == "escalated"
    people = resolve_recipients(db, application, alert.audience, escalate=escalated)
    prefix = {
        "raised": "",
        "imminent": "Due soon: ",
        "overdue": "Overdue: ",
        "escalated": "Escalated: ",
        "reopened": "",
    }[event]
    lead = {
        "raised": "",
        "imminent": "This is due soon. ",
        "overdue": "This is now overdue. ",
        "escalated": "This has been overdue for some time and needs attention. ",
        "reopened": "The condition is back. ",
    }[event]
    # Overdue and escalated repeat only if the deadline itself moved (a rescheduled milestone).
    due = _stamp(alert.due_at) if alert.due_at else "-"
    token = {
        "raised": "",
        "imminent": f":{due}",
        "overdue": f":{due}",
        "escalated": f":{due}",
        "reopened": f":{_stamp(now)}",
    }
    return notify(
        db,
        f"alert_{event}",
        people,
        title=f"{prefix}{alert.title}",
        body=f"{lead}{alert.message}",
        link=case_link(application),
        application=application,
        alert=alert,
        dedupe_key=f"alert:{alert.id}:{event}{token[event]}",
    )


TIER_HEADINGS = {
    "overdue": "Overdue",
    "imminent": "Due soon",
    "warning": "Warning",
    "notice": "Notice",
}


def daily_digest(db: Session, now: datetime) -> int:
    """One summary per person per day of their open alerts. Returns how many were new."""
    day = now.astimezone(IST).date()
    alerts = db.scalars(
        select(Alert).where(Alert.status != AlertStatus.RESOLVED, Alert.application_id.is_not(None))
    ).all()
    buckets: dict[uuid.UUID, tuple[User, list[tuple[str, str, Alert]]]] = {}
    for alert in alerts:
        # shortcut: recipients resolved per alert (N queries); batch if alert counts grow.
        application = db.get(Application, alert.application_id)
        tier = alert_tier(alert, now) or "notice"
        for person in resolve_recipients(db, application, alert.audience):
            buckets.setdefault(person.id, (person, []))[1].append(
                (tier, case_label(db, application), alert)
            )
    sent = 0
    for person, items in buckets.values():
        lines = []
        for tier in reversed(TIERS):
            group = sorted((i for i in items if i[0] == tier), key=lambda i: i[1])
            if not group:
                continue
            lines.append(f"{TIER_HEADINGS[tier]}")
            for _, label, alert in group:
                due = f" (due {alert.due_at.astimezone(IST):%d %b %Y})" if alert.due_at else ""
                lines.append(f"- {label}: {alert.title}{due}")
            lines.append("")
        sent += len(
            notify(
                db,
                "alert_digest",
                [person],
                title=f"Your open alerts, {day:%d %b %Y}: {len(items)}",
                body="\n".join(lines).strip(),
                link="/alerts",
                dedupe_key=f"digest:{day.isoformat()}",
            )
        )
    return sent


# --- Case movement ------------------------------------------------------------------------


def stage_entered(
    db: Session,
    application: Application,
    token: str,
    *,
    reverted: bool = False,
    reason: str = "",
) -> list[Notification]:
    """The case reached a stage a person works on: tell whoever holds it (or the pool)."""
    role = stage_owner(application.status)
    if role not in STAFF_OWNERS:
        return []
    phrase = STAGE_PHRASE.get(application.status, application.status.value)
    label = case_label(db, application)
    if reverted:
        title, body = "A case was sent back to you", f"{label} was sent back to {phrase}."
        if reason:
            body += f" Reason: {reason}"
    else:
        title, body = "A case is ready for you", f"{label} is now at {phrase}."
    return notify(
        db,
        "stage_reverted" if reverted else "stage_entered",
        holder_or_pool(db, application, role),
        title=title,
        body=body,
        link=case_link(application),
        application=application,
        dedupe_key=f"stage:{application.id}:{application.status.value}:{token}",
    )


def clarification_requested(
    db: Session, application: Application, message: str, requested_at: str, respond_by: datetime
) -> list[Notification]:
    return notify(
        db,
        "clarification_requested",
        institution_users(db, application),
        title=f"AICTE needs a clarification, by {respond_by:%d %b %Y}",
        body=message,
        link=case_link(application),
        application=application,
        dedupe_key=f"clarification:{application.id}:{requested_at}",
    )


def submitted(db: Session, application: Application, submitted_at: datetime) -> list[Notification]:
    label = APPLICATION_TYPES[application.application_type].label
    return notify(
        db,
        "application_received",
        institution_users(db, application),
        title="We have received your application",
        body=(
            f"Your {label} {application.academic_year} application was submitted. AICTE will "
            "check the documents and tell you if anything more is needed."
        ),
        link=case_link(application),
        application=application,
        dedupe_key=f"received:{application.id}:{_stamp(submitted_at)}",
    )


def resubmitted(
    db: Session, application: Application, requested_by: str | None, at: datetime
) -> list[Notification]:
    """The institution answered a clarification: tell the reviewer who asked (else the pool)."""
    asker = db.get(User, uuid.UUID(requested_by)) if requested_by else None
    people = [asker] if asker is not None and asker.is_active else []
    if not people:
        people = holder_or_pool(db, application, OwnerRole.REVIEWER)
    return notify(
        db,
        "application_resubmitted",
        people,
        title="The institution responded to your clarification",
        body=f"{case_label(db, application)} was resubmitted and is being checked again.",
        link=case_link(application),
        application=application,
        dedupe_key=f"resubmitted:{application.id}:{_stamp(at)}",
    )


def case_assigned(
    db: Session, application: Application, assignee: User, actor: User, at: datetime
) -> list[Notification]:
    return notify(
        db,
        "case_assigned",
        [] if assignee.id == actor.id else [assignee],
        title="A case was assigned to you",
        body=f"{actor.full_name} assigned {case_label(db, application)} to you.",
        link=case_link(application),
        application=application,
        dedupe_key=f"assigned:{application.id}:{assignee.id}:{_stamp(at)}",
        skip_if_empty=False,
    )


def milestone_recorded(
    db: Session,
    application: Application,
    actor: User,
    label: str,
    token: str,
    rescheduled: bool = False,
) -> list[Notification]:
    """A committee step was recorded: tell the person holding the case (or the pool), unless
    they did it themselves."""
    role = stage_owner(application.status)
    people = [p for p in holder_or_pool(db, application, role) if p.id != actor.id]
    verb = "was updated" if rescheduled else "was recorded"
    return notify(
        db,
        "milestone_recorded",
        people,
        title=f"{label} {verb}",
        body=f"{actor.full_name} recorded “{label}” on {case_label(db, application)}.",
        link=case_link(application),
        application=application,
        dedupe_key=f"milestone-note:{application.id}:{token}",
        skip_if_empty=False,
    )


def panel_invited(
    db: Session, application: Application, expert: Expert, visit_date: date, panel_id: uuid.UUID
) -> Notification | None:
    """An expert is asked to sit on a visit panel. Only the visit date and institution: no notes."""
    institution = db.get(Institution, application.institution_id)
    name = institution.name if institution else "an institution"
    return notify_email(
        db,
        "evc_panel_invited",
        expert.email,
        title="You are invited to an EVC visit panel",
        body=(
            f"You have been asked to sit on the visit panel for {name} on {visit_date:%d %b %Y}."
        ),
        dedupe_key=f"evc-panel:{panel_id}:{expert.id}",
        application=application,
    )


def decision_made(
    db: Session,
    application: Application,
    decision: str,
    reason: str,
    at: str,
    conditions: int = 0,
):
    approved = decision == "approve"
    if conditions:
        reason = f"{reason} Approved with {conditions} condition(s); see the case page."
    return notify(
        db,
        "application_decided",
        institution_users(db, application),
        title="Your application was approved" if approved else "Your application was rejected",
        body=reason,
        link=case_link(application),
        application=application,
        dedupe_key=f"decision:{application.id}:{at}",
    )


def appeal_decided(db: Session, application: Application, outcome: str, reason: str, at: str):
    overturned = outcome == "overturn"
    return notify(
        db,
        "appeal_decided",
        institution_users(db, application),
        title=(
            "Your appeal succeeded; the application is approved"
            if overturned
            else "Your appeal was dismissed; the rejection stands"
        ),
        body=reason,
        link=case_link(application),
        application=application,
        dedupe_key=f"appeal:{application.id}:{at}",
    )


def respond_by(application: Application) -> datetime:
    days = get_settings().clarification_response_days
    return datetime.fromisoformat(application.clarification["requested_at"]) + timedelta(days=days)


def undertaking_reviewed(
    db: Session, application: Application, text: str, outcome: str, note: str, token: str
):
    """A condition of approval was accepted, sent back or waived. The condition's own text is
    shown to the institution, which was the one who agreed to it."""
    verb = {"accept": "accepted", "reject": "sent back", "waive": "waived"}[outcome]
    return notify(
        db,
        "undertaking_reviewed",
        institution_users(db, application),
        title=f"A condition of approval was {verb}",
        body=f"{text}\n\nNote: {note}" if note else text,
        link=case_link(application),
        application=application,
        dedupe_key=f"undertaking:{application.id}:{token}",
    )
