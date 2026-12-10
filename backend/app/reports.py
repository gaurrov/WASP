"""Reports for AICTE staff: CSV exports and the summary behind the Reports page.

Nothing here changes a case. Every query starts from the cases the caller may see (a committee
officer sees only the ones in `committee_visibility`; drafts are never reported), then applies
the filters. CSV cells that a spreadsheet could read as a formula are neutralised.
"""

import csv
import io
import json
import uuid
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app import fees
from app.config import get_settings
from app.lease import assess, lease_facts, rule_params
from app.models import (
    Alert,
    Application,
    CaseMilestone,
    Document,
    Institution,
    NotificationDelivery,
    Undertaking,
    User,
    WorkflowEvent,
)
from app.models.enums import (
    ApplicationStatus,
    DeliveryStatus,
    DocumentType,
    MilestoneStatus,
    UserRole,
    WorkflowRoute,
)
from app.public import case_reference
from app.queues import DECIDED, committee_visibility, owner_of, waiting_since_map
from app.regions import in_region, in_state
from app.undertakings import state as undertaking_state

BOM = "﻿"
# A spreadsheet reads a cell that starts with one of these as a formula (CSV injection).
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")
MAX_ROWS = 50_000
CHUNK_ROWS = 200

APPLICATION_COLUMNS = [
    "reference",
    "institution",
    "aicte_id",
    "state",
    "application_type",
    "academic_year",
    "route",
    "status",
    "held_by_role",
    "held_by",
    "submitted_on",
    "decided_on",
    "days_in_stage",
]
ALERT_COLUMNS = [
    "alert_type",
    "severity",
    "status",
    "audience",
    "institution",
    "aicte_id",
    "state",
    "reference",
    "title",
    "message",
    "raised_on",
    "due_on",
    "escalated_on",
    "resolved_on",
]
AUDIT_COLUMNS = [
    "at",
    "event",
    "reference",
    "actor",
    "actor_role",
    "from_status",
    "to_status",
    "detail",
]


@dataclass(frozen=True)
class Filters:
    status: str | None = None
    route: str | None = None
    application_type: str | None = None
    state: str | None = None
    region: str | None = None
    date_from: date | None = None
    date_to: date | None = None

    def recorded(self) -> dict[str, str]:
        """The filters that were set, for the audit event."""
        values = {
            "status": self.status,
            "route": self.route,
            "application_type": self.application_type,
            "state": self.state,
            "region": self.region,
            "date_from": self.date_from.isoformat() if self.date_from else None,
            "date_to": self.date_to.isoformat() if self.date_to else None,
        }
        return {k: v for k, v in values.items() if v}


# --- CSV ----------------------------------------------------------------------------------


def safe_cell(value: Any) -> str | int | float:
    """One CSV cell. Text that starts with a formula character gets a single quote in front, so
    a spreadsheet shows it as text. Numbers are written as they are."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int | float):
        return value
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat(timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    text = str(value)
    return "'" + text if text.startswith(FORMULA_STARTS) else text


def csv_stream(columns: list[str], rows: Iterable[list[Any]]) -> Iterator[bytes]:
    """UTF-8 with a byte-order mark (so Excel reads accents), fixed column order, CRLF lines."""
    yield BOM.encode("utf-8")
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(columns)
    for i, row in enumerate(rows, start=1):
        writer.writerow([safe_cell(v) for v in row])
        if i % CHUNK_ROWS == 0:
            yield buffer.getvalue().encode("utf-8")
            buffer.seek(0)
            buffer.truncate()
    yield buffer.getvalue().encode("utf-8")


# --- Scope --------------------------------------------------------------------------------


def case_query(user: User, filters: Filters) -> Select:
    """Submitted applications the user may see, narrowed by the filters."""
    query = (
        select(Application, Institution)
        .join(Institution, Institution.id == Application.institution_id)
        .where(Application.status != ApplicationStatus.DRAFT)
    )
    if user.role == UserRole.COMMITTEE_OFFICER:
        query = query.where(committee_visibility(user))
    if filters.status:
        query = query.where(Application.status == ApplicationStatus(filters.status))
    if filters.route:
        query = query.where(Application.workflow_route == WorkflowRoute(filters.route))
    if filters.application_type:
        query = query.where(Application.application_type == filters.application_type)
    if filters.region:
        query = query.where(in_region(filters.region))
    if filters.state:
        query = query.where(in_state(filters.state))
    if filters.date_from:
        query = query.where(func.date(Application.submitted_at) >= filters.date_from)
    if filters.date_to:
        query = query.where(func.date(Application.submitted_at) <= filters.date_to)
    return query


def application_rows(db: Session, user: User, filters: Filters) -> list[list[Any]]:
    query = (
        case_query(user, filters).order_by(Application.created_at, Application.id).limit(MAX_ROWS)
    )
    found = list(db.execute(query))
    since = waiting_since_map(db, [a for a, _ in found])
    now = datetime.now(UTC)
    rows: list[list[Any]] = []
    for application, institution in found:
        held = owner_of(application)
        decided_at = (application.decision or {}).get("decided_at")
        rows.append(
            [
                case_reference(application),
                institution.name,
                institution.aicte_id,
                institution.state,
                application.application_type,
                application.academic_year,
                application.workflow_route.value,
                application.status.value,
                held.role.value,
                held.name,
                application.submitted_at.date() if application.submitted_at else None,
                datetime.fromisoformat(decided_at).date() if decided_at else None,
                None if application.status in DECIDED else (now - since[application.id]).days,
            ]
        )
    return rows


def alert_rows(db: Session, visible_alerts: Select, filters: Filters) -> list[list[Any]]:
    """`visible_alerts` is the alerts module's own scoped query (alert, institution,
    application), so who may see which alert stays defined in one place."""
    query = visible_alerts.where(Application.status != ApplicationStatus.DRAFT)
    if filters.application_type:
        query = query.where(Application.application_type == filters.application_type)
    if filters.region:
        query = query.where(in_region(filters.region))
    if filters.state:
        query = query.where(in_state(filters.state))
    if filters.date_from:
        query = query.where(func.date(Alert.created_at) >= filters.date_from)
    if filters.date_to:
        query = query.where(func.date(Alert.created_at) <= filters.date_to)
    return [
        [
            alert.alert_type,
            alert.severity.value,
            alert.status.value,
            alert.audience,
            institution.name,
            institution.aicte_id,
            institution.state,
            case_reference(application),
            alert.title,
            alert.message,
            alert.created_at,
            alert.due_at,
            alert.escalated_at,
            alert.resolved_at,
        ]
        for alert, institution, application in db.execute(
            query.order_by(Alert.created_at).limit(MAX_ROWS)
        )
    ]


def audit_query(
    application_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    event_type: str | None,
    filters: Filters,
) -> Select:
    query = (
        select(WorkflowEvent, Application, User)
        .outerjoin(Application, Application.id == WorkflowEvent.application_id)
        .outerjoin(User, User.id == WorkflowEvent.actor_id)
    )
    if application_id:
        query = query.where(WorkflowEvent.application_id == application_id)
    if actor_id:
        query = query.where(WorkflowEvent.actor_id == actor_id)
    if event_type:
        query = query.where(WorkflowEvent.event_type == event_type)
    if filters.date_from:
        query = query.where(func.date(WorkflowEvent.created_at) >= filters.date_from)
    if filters.date_to:
        query = query.where(func.date(WorkflowEvent.created_at) <= filters.date_to)
    return query


def audit_row(event: WorkflowEvent, application: Application | None, actor: User | None):
    return [
        event.created_at,
        event.event_type,
        case_reference(application) if application else None,
        actor.full_name if actor else "System",
        actor.role.value if actor else None,
        event.from_status,
        event.to_status,
        json.dumps(event.payload, sort_keys=True, default=str, ensure_ascii=False),
    ]


def audit_rows(db: Session, query: Select) -> list[list[Any]]:
    ordered = query.order_by(WorkflowEvent.created_at, WorkflowEvent.id).limit(MAX_ROWS)
    return [audit_row(*row) for row in db.execute(ordered)]


# --- Summary ------------------------------------------------------------------------------

SLA_ALERT_TYPES = ("review_sla", "committee_stage_sla")
STATUS_ORDER = {s.value: i for i, s in enumerate(ApplicationStatus)}


STAGE_LABELS = {
    "submitted": "Reading documents",
    "processing": "Reading documents",
    "needs_review": "Scrutiny",
    "clarification_requested": "With the institution (clarification)",
    "evc_review": "Expert visit committee",
    "sac_shc_review": "Hearing committee",
    "ready_for_decision": "Awaiting decision",
}


def status_label(value: str) -> str:
    return STAGE_LABELS.get(value, value.replace("_", " ").capitalize())


def average_days_per_stage(
    db: Session, application_ids: list[uuid.UUID], now: datetime
) -> list[dict[str, Any]]:
    """Mean days a case spent in each status, from the audit trail. A case still in a status
    counts its time so far; a decided case stops the clock at the decision."""
    if not application_ids:
        return []
    events = db.execute(
        select(WorkflowEvent.application_id, WorkflowEvent.to_status, WorkflowEvent.created_at)
        .where(WorkflowEvent.application_id.in_(application_ids))
        .where(WorkflowEvent.to_status.is_not(None))
        .order_by(WorkflowEvent.application_id, WorkflowEvent.created_at, WorkflowEvent.id)
    )
    timeline: dict[uuid.UUID, list[tuple[str, datetime]]] = {}
    for app_id, to_status, at in events:
        steps = timeline.setdefault(app_id, [])
        if not steps or steps[-1][0] != to_status:  # a repeated status is the same stay
            steps.append((to_status, at))
    final = {s.value for s in DECIDED}
    # Statuses that share a label (submitted and processing) are one row: days per case, summed.
    per_label: dict[str, dict[uuid.UUID, float]] = {}
    first_status: dict[str, str] = {}  # the earliest status in each row names its stage
    for app_id, steps in timeline.items():
        for (status, start), nxt in zip(steps, [*steps[1:], None], strict=True):
            if status == ApplicationStatus.DRAFT.value or (nxt is None and status in final):
                continue  # time spent drafting is the institution's, not a stage of the process
            end = nxt[1] if nxt else now
            label = status_label(status)
            first_status[label] = min(first_status.get(label, status), status, key=_order)
            case_days = per_label.setdefault(label, {})
            case_days[app_id] = case_days.get(app_id, 0) + max((end - start).total_seconds(), 0)
    rows = [
        {
            "stage": first_status[label],
            "label": label,
            "average_days": round(sum(secs.values()) / len(secs) / 86_400, 4),
            "cases": len(secs),
        }
        for label, secs in per_label.items()
    ]
    return sorted(rows, key=lambda r: _order(r["stage"]))


def _order(status: str) -> int:
    return STATUS_ORDER.get(status, 99)


def overdue_milestones(
    db: Session, application_ids: list[uuid.UUID], now: datetime
) -> list[tuple[CaseMilestone, Application, Institution]]:
    if not application_ids:
        return []
    return [
        (m, a, i)
        for m, a, i in db.execute(
            select(CaseMilestone, Application, Institution)
            .join(Application, Application.id == CaseMilestone.application_id)
            .join(Institution, Institution.id == Application.institution_id)
            .where(
                CaseMilestone.application_id.in_(application_ids),
                CaseMilestone.status == MilestoneStatus.PENDING,
                CaseMilestone.due_at < now,
            )
            .order_by(CaseMilestone.due_at)
        )
    ]


def delivery_failures(db: Session) -> dict[str, int]:
    counts = dict(
        db.execute(
            select(NotificationDelivery.status, func.count()).group_by(NotificationDelivery.status)
        ).all()
    )
    return {s.value: counts.get(s, 0) for s in (DeliveryStatus.FAILED, DeliveryStatus.DEAD)}


LEASE_COLUMNS = [
    "reference",
    "institution",
    "aicte_id",
    "programme",
    "lease_expiry",
    "course_years",
    "last_safe_admission",
    "days_remaining",
    "tier",
]


def lease_rows(db: Session, user: User, filters: Filters) -> list[dict[str, Any]]:
    """Cases on leased land, unreadable or nearest the cliff first."""
    query = case_query(user, filters).order_by(Application.created_at, Application.id)
    found = list(db.execute(query.limit(MAX_ROWS)))
    with_land = set(
        db.scalars(
            select(Document.application_id).where(
                Document.application_id.in_([a.id for a, _ in found]),
                Document.is_current,
                Document.doc_type == DocumentType.LAND_DOCUMENT,
            )
        )
    )
    found = [(a, i) for a, i in found if a.id in with_land]
    facts = lease_facts(db, [a.id for a, _ in found])
    params = rule_params(db)
    today = datetime.now(UTC).date()
    threshold = get_settings().low_confidence_threshold
    rows = []
    for application, institution in found:
        programme = application.declared.get("programme")
        status = assess(programme, facts.get(application.id, {}), params, today, threshold)
        if status is None:
            continue
        rows.append(
            {
                "application_id": str(application.id),
                "reference": case_reference(application),
                "institution": institution.name,
                "aicte_id": institution.aicte_id,
                "programme": programme,
                "lease_expiry": status.lease_expiry,
                "course_years": status.course_years,
                "last_safe_admission": status.t_cliff,
                "days_remaining": status.days_remaining,
                "tier": status.tier,
            }
        )
    rows.sort(key=lambda r: (r["days_remaining"] is not None, r["days_remaining"] or 0))
    return rows


UNDERTAKING_COLUMNS = [
    "reference",
    "institution",
    "aicte_id",
    "condition",
    "category",
    "severity",
    "state",
    "due",
    "submitted",
    "reviewed",
    "note",
]


def undertaking_rows(db: Session, user: User, filters: Filters) -> list[list[Any]]:
    """Conditions of approval on the cases the user may see, in case order."""
    query = (
        case_query(user, filters)
        .join(Undertaking, Undertaking.application_id == Application.id)
        .add_columns(Undertaking)
        .where(Application.status == ApplicationStatus.APPROVED)
        .order_by(Application.created_at, Application.id, Undertaking.position)
        .limit(MAX_ROWS)
    )
    now = datetime.now(UTC)
    return [
        [
            case_reference(application),
            institution.name,
            institution.aicte_id,
            u.text,
            u.category,
            u.severity.value,
            undertaking_state(u, now),
            u.due_at.date(),
            u.submitted_at.date() if u.submitted_at else None,
            u.reviewed_at.date() if u.reviewed_at else None,
            u.review_note,
        ]
        for application, institution, u in db.execute(query)
    ]


# --- Fees (illustrative amounts, integer paise) ----------------------------------------------

FEE_COLUMNS = [
    "reference",
    "institution",
    "aicte_id",
    "created_at",
    "seq",
    "kind",
    "amount_paise",
    "running_outstanding_paise",
    "deposit_held_paise",
    "schedule_version",
    "payment_reference",
    "actor",
    "reason",
]


def fee_ledgers(
    db: Session, user: User, filters: Filters
) -> list[tuple[Application, Institution, list]]:
    """Each visible case with its ledger, loaded in one query for all the cases."""
    found = list(
        db.execute(
            case_query(user, filters)
            .order_by(Application.created_at, Application.id)
            .limit(MAX_ROWS)
        )
    )
    ledgers = fees.ledgers_for(db, [a.id for a, _ in found])
    return [(a, i, ledgers.get(a.id, [])) for a, i in found]


def fee_status(db: Session, user: User, filters: Filters) -> list[dict[str, Any]]:
    """Per-case totals and flags, for the reconciliation list."""
    found = fee_ledgers(db, user, filters)
    mismatched = fees.audit_mismatches(db, [a.id for a, _, _ in found])
    now = datetime.now(UTC)
    return [
        {
            "application_id": str(a.id),
            "reference": case_reference(a),
            "institution": i.name,
            "aicte_id": i.aicte_id,
            **fees.summary(entries, a, now, audit_mismatch=a.id in mismatched),
        }
        for a, i, entries in found
    ]


def fee_rows(db: Session, user: User, filters: Filters) -> list[list[Any]]:
    rows: list[list[Any]] = []
    found = fee_ledgers(db, user, filters)
    names = fees.actor_names(db, [e for _, _, entries in found for e in entries])
    for application, institution, entries in found:
        balances = fees.running_balances(entries)
        for entry, (outstanding, deposit) in zip(entries, balances, strict=True):
            rows.append(
                [
                    case_reference(application),
                    institution.name,
                    institution.aicte_id,
                    entry.created_at,
                    entry.seq,
                    entry.kind.value,
                    entry.amount_paise,
                    outstanding,
                    deposit,
                    entry.schedule_version,
                    entry.reference,
                    names.get(entry.actor_id),
                    entry.reason,
                ]
            )
    return rows
