"""Lease cliff: the last admission date by which a leased campus still covers the whole course.

Shared by the rule evaluator, the monitoring detector, the validity panel and the risk register.
The cliff is `lease_expiry` minus the course length. Only the course table and warning windows
come from the rule's params. Missing or unreadable evidence is never `ok`.
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ComplianceRule, Document, ExtractedFact
from app.models.enums import LIVE_RULE_STATUSES, DocumentType

LEASE_RULE = "LAND-LEASE-001"
LEASE_FIELDS = ("tenure", "lessor", "lease_start", "lease_expiry")


@dataclass
class LeaseStatus:
    expiry_fact: ExtractedFact | None
    tenure_fact: ExtractedFact | None
    lease_expiry: date | None
    course_years: int | None
    t_cliff: date | None
    days_remaining: int | None
    tier: str  # breached | within_<days> | ok | unreadable | unknown | unknown_course
    note: str


def course_years(programme: str | None, table: dict[str, int]) -> int | None:
    words = (programme or "").split()
    return table.get(words[0].replace(".", "").lower()) if words else None


def minus_years(d: date, n: int) -> date:
    try:
        return d.replace(year=d.year - n)
    except ValueError:  # 29 February in a non-leap year
        return d.replace(year=d.year - n, day=28)


def tier(t_cliff: date, today: date, windows: list[int]) -> str:
    days = (t_cliff - today).days
    if days < 0:
        return "breached"
    for window in sorted(windows):
        if days <= window:
            return f"within_{window}"
    return "ok"


def assess(
    programme: str | None,
    facts: dict[str, ExtractedFact],
    params: dict,
    today: date,
    threshold: float,
) -> LeaseStatus | None:
    """None means owned land. `facts` holds the best reading per LEASE_FIELDS name."""
    expiry, tenure = facts.get("lease_expiry"), facts.get("tenure")
    if expiry is None:
        if tenure is not None and tenure.value == "sale":
            return None
        if tenure is not None and tenure.value == "lease":
            note = "The lease deed has no readable expiry date. Check it by eye."
            return LeaseStatus(None, tenure, None, None, None, None, "unreadable", note)
        note = "Couldn't tell whether the land is leased. Check the land document by eye."
        return LeaseStatus(None, tenure, None, None, None, None, "unknown", note)
    try:
        lease_expiry = date.fromisoformat(expiry.value)
    except (TypeError, ValueError):
        note = f"The lease expiry “{expiry.raw_text}” couldn't be read. Check it by eye."
        return LeaseStatus(expiry, tenure, None, None, None, None, "unreadable", note)
    years = course_years(programme, params.get("course_years", {}))
    if years is None:
        note = f"Course length not configured for “{programme}”."
        return LeaseStatus(expiry, tenure, lease_expiry, None, None, None, "unknown_course", note)
    t_cliff = minus_years(lease_expiry, years)
    days = (t_cliff - today).days
    note = (
        f"Lease ends {lease_expiry:%d %b %Y}. A {years}-year course must start by "
        f"{t_cliff:%d %b %Y} to finish within it."
    )
    if expiry.confidence < threshold:
        status = "unreadable"  # a low-confidence date is a question for a person, not a cliff
        note = f"Read as {lease_expiry:%d %b %Y}, but with low confidence. Check it by eye."
    else:
        status = tier(t_cliff, today, params.get("warning_days", []))
    return LeaseStatus(expiry, tenure, lease_expiry, years, t_cliff, days, status, note)


def best_by_name(facts: Iterable[ExtractedFact]) -> dict[str, ExtractedFact]:
    best: dict[str, ExtractedFact] = {}
    for f in facts:
        if f.field_name not in best or f.confidence > best[f.field_name].confidence:
            best[f.field_name] = f
    return best


def lease_facts(db: Session, app_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, ExtractedFact]]:
    """Current land-document lease facts per application; the most confident reading wins."""
    rows = db.scalars(
        select(ExtractedFact)
        .join(Document, Document.id == ExtractedFact.document_id)
        .where(
            ExtractedFact.application_id.in_(app_ids),
            Document.is_current,
            Document.doc_type == DocumentType.LAND_DOCUMENT,
            ExtractedFact.field_name.in_(LEASE_FIELDS),
        )
    ).all()
    grouped: dict[uuid.UUID, list[ExtractedFact]] = defaultdict(list)
    for fact in rows:
        grouped[fact.application_id].append(fact)
    return {app_id: best_by_name(fs) for app_id, fs in grouped.items()}


def rule_params(db: Session) -> dict:
    """Params of the latest non-retired LAND-LEASE-001 version, or {} if it isn't loaded."""
    latest = db.scalars(
        select(ComplianceRule)
        .where(
            ComplianceRule.rule_code == LEASE_RULE,
            ComplianceRule.status.in_(LIVE_RULE_STATUSES),
        )
        .order_by(ComplianceRule.version.desc())
    ).first()
    return latest.params if latest else {}
