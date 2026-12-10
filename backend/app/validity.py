"""Document validity: how long each certificate on the case stays valid.

A date is shown as valid only when it was read with enough confidence. A missing, unparseable or
low-confidence date is `unreadable`, never valid: the person is told to check the document.
"""

import uuid
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.docintel.fields import SPECS
from app.lease import assess, lease_facts, rule_params
from app.models import Application, Document, ExtractedFact
from app.models.enums import DocumentType, ProcessingStatus

# Document types whose extraction includes a validity date (derived, not listed twice).
VALIDITY_TYPES = frozenset(
    doc_type for doc_type, specs in SPECS.items() if any(s.name == "valid_until" for s in specs)
)
LABELS = {DocumentType.FIRE_NOC: "Fire safety NOC"}


class Validity(StrEnum):
    VALID = "valid"
    EXPIRING = "expiring"
    EXPIRED = "expired"
    UNREADABLE = "unreadable"


@dataclass(frozen=True)
class ValidityItem:
    document_id: uuid.UUID
    doc_type: DocumentType
    label: str
    filename: str
    status: Validity
    valid_until: date | None  # only when it was read reliably
    days_remaining: int | None
    fact_id: uuid.UUID | None  # opens the evidence viewer on the date
    page: int | None
    read_as: str | None  # what the reader saw, when it can't be trusted
    note: str
    provisional: bool = False  # the course length comes from a working table, not the APH


def label_for(doc_type: DocumentType) -> str:
    return LABELS.get(doc_type, doc_type.value.replace("_", " ").capitalize())


def classify(fact: ExtractedFact | None, doc: Document, today: date) -> ValidityItem:
    base = {
        "document_id": doc.id,
        "doc_type": doc.doc_type,
        "label": label_for(doc.doc_type),
        "filename": doc.filename,
        "fact_id": fact.id if fact else None,
        "page": fact.page if fact else None,
    }

    def unreadable(note: str, read_as: str | None = None) -> ValidityItem:
        return ValidityItem(
            **base,
            status=Validity.UNREADABLE,
            valid_until=None,
            days_remaining=None,
            read_as=read_as,
            note=note,
        )

    if doc.processing_status in (ProcessingStatus.PENDING, ProcessingStatus.PROCESSING):
        return unreadable("This document hasn't been read yet.")
    if fact is None:
        return unreadable("No validity date could be read from this document. Check it by eye.")
    shown = fact.raw_text or str(fact.value)
    try:
        valid_until = date.fromisoformat(fact.value)
    except (TypeError, ValueError):
        return unreadable(f"The date “{shown}” couldn't be read. Check it by eye.", shown)
    if fact.confidence < get_settings().low_confidence_threshold:
        return unreadable(
            f"Read as {valid_until:%d %b %Y}, but with low confidence. Check it by eye.",
            valid_until.isoformat(),
        )
    days = (valid_until - today).days
    if days < 0:
        status, note = Validity.EXPIRED, f"Expired on {valid_until:%d %b %Y}."
    elif days <= get_settings().expiry_warning_days:
        status, note = Validity.EXPIRING, f"Expires on {valid_until:%d %b %Y}, in {days} days."
    else:
        status, note = Validity.VALID, f"Valid until {valid_until:%d %b %Y}."
    return ValidityItem(
        **base,
        status=status,
        valid_until=valid_until,
        days_remaining=days,
        read_as=None,
        note=note,
    )


def lease_item(
    db: Session, application: Application, docs: list[Document], today: date
) -> ValidityItem | None:
    """The land lease, judged by the last admission date it still covers (owned land: none)."""
    land = next((d for d in docs if d.doc_type == DocumentType.LAND_DOCUMENT), None)
    facts = lease_facts(db, [application.id]).get(application.id, {})
    lease = assess(
        application.declared.get("programme"),
        facts,
        rule_params(db),
        today,
        get_settings().low_confidence_threshold,
    )
    if land is None or lease is None:
        return None
    if lease.tier == "breached":
        status = Validity.EXPIRED
    elif lease.tier.startswith("within_"):
        status = Validity.EXPIRING
    elif lease.tier == "ok":
        status = Validity.VALID
    else:
        status = Validity.UNREADABLE
    readable = status is not Validity.UNREADABLE
    fact = lease.expiry_fact
    return ValidityItem(
        document_id=land.id,
        doc_type=land.doc_type,
        label="Land lease (latest admission covered)",
        filename=land.filename,
        status=status,
        valid_until=lease.t_cliff if readable else None,
        days_remaining=lease.days_remaining if readable else None,
        fact_id=fact.id if fact else None,
        page=fact.page if fact else None,
        read_as=None,
        note=lease.note,
        provisional=True,
    )


def document_validity(db: Session, application: Application, today: date) -> list[ValidityItem]:
    """Every current document that carries (or should carry) a validity date, soonest first."""
    docs = list(
        db.scalars(
            select(Document)
            .where(Document.application_id == application.id, Document.is_current)
            .order_by(Document.created_at)
        )
    )
    facts: dict[uuid.UUID, ExtractedFact] = {}
    for f in db.scalars(
        select(ExtractedFact)
        .where(ExtractedFact.application_id == application.id)
        .where(ExtractedFact.field_name == "valid_until")
        .order_by(ExtractedFact.confidence)  # the most confident reading wins (written last)
    ):
        facts[f.document_id] = f
    items = [
        classify(facts.get(d.id), d, today)
        for d in docs
        if d.doc_type in VALIDITY_TYPES or d.id in facts
    ]
    if lease := lease_item(db, application, docs, today):
        items.append(lease)
    order = {Validity.EXPIRED: 0, Validity.UNREADABLE: 1, Validity.EXPIRING: 2, Validity.VALID: 3}
    return sorted(items, key=lambda i: (order[i.status], i.days_remaining or 0))
