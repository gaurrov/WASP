"""Illustrative fee and security-deposit ledger. Read the amounts as placeholders.

fees.yaml prices each application type in integer paise. A case's ledger is append-only (a trigger
refuses UPDATE and DELETE), and every line also goes into the hash-chained audit log. Money here
decides nothing: only the competent authority decides an application, and the approval gate that
could block a decision is off by default.
"""

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit import AUDIT_LOCK_CLASS, record_event
from app.checklists import APPLICATION_TYPES
from app.config import get_settings
from app.models import Application, FeeEntry, User, WorkflowEvent
from app.models.enums import ApplicationStatus, FeeKind

FEES_FILE = Path(__file__).with_name("fees.yaml")
STATUSES = {"active", "draft"}
CLOSED_STATES = {ApplicationStatus.REJECTED, ApplicationStatus.CLOSED}
OUTSTANDING_UP = {FeeKind.FEE_DUE, FeeKind.ADJUSTMENT, FeeKind.REFUND}


@dataclass(frozen=True)
class FeeRule:
    code: str
    version: int
    status: str
    application_type: str
    fee_paise: int
    deposit_paise: int
    norm_note: str

    @property
    def provisional(self) -> bool:
        return True  # every amount is a placeholder until a person verifies it against a norm


def _paise(where: str, name: str, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{where}: {name} must be a non-negative integer number of paise")
    return value


def _parse(spec: dict[str, Any]) -> FeeRule:
    where = f"fee entry {spec.get('code')} v{spec.get('version')}"
    if spec["application_type"] not in APPLICATION_TYPES:
        raise ValueError(f"{where}: unknown application type {spec['application_type']}")
    if spec["status"] not in STATUSES:
        raise ValueError(f"{where}: status must be one of {sorted(STATUSES)}")
    if not spec.get("norm_note"):
        raise ValueError(f"{where}: every fee entry needs a norm_note (illustrative amounts)")
    return FeeRule(
        code=spec["code"],
        version=int(spec["version"]),
        status=spec["status"],
        application_type=spec["application_type"],
        fee_paise=_paise(where, "fee_paise", spec["fee_paise"]),
        deposit_paise=_paise(where, "deposit_paise", spec["deposit_paise"]),
        norm_note=" ".join(spec["norm_note"].split()),
    )


def parse_schedule(specs: list[dict[str, Any]]) -> list[FeeRule]:
    rules = [_parse(s) for s in specs]
    seen = [(r.code, r.version) for r in rules]
    if len(seen) != len(set(seen)):
        raise ValueError("fees.yaml has a duplicate (code, version)")
    return rules


@lru_cache
def load_schedule() -> tuple[FeeRule, ...]:
    return tuple(parse_schedule(yaml.safe_load(FEES_FILE.read_text())))


def current_for(application_type: str) -> FeeRule | None:
    """The latest active version priced for this type. New cases get this one."""
    active = [
        r
        for r in load_schedule()
        if r.status == "active" and r.application_type == application_type
    ]
    return max(active, key=lambda r: r.version, default=None)


def by_version(code: str, version: int) -> FeeRule | None:
    """An exact published version, so a case keeps the amounts it was raised under."""
    return next((r for r in load_schedule() if r.code == code and r.version == version), None)


# --- Ledger -------------------------------------------------------------------------------


def lock_case(db: Session, application_id: uuid.UUID) -> None:
    """The per-case audit lock record_event takes. Held to commit, so one writer at a time reads
    the next seq and writes its line and event together."""
    db.execute(
        select(func.pg_advisory_xact_lock(AUDIT_LOCK_CLASS, func.hashtext(str(application_id))))
    )


def entries_for(db: Session, application_id: uuid.UUID) -> list[FeeEntry]:
    query = select(FeeEntry).where(FeeEntry.application_id == application_id)
    return list(db.scalars(query.order_by(FeeEntry.seq)))


def _has(db: Session, application_id: uuid.UUID, kind: FeeKind) -> FeeEntry | None:
    query = select(FeeEntry).where(FeeEntry.application_id == application_id, FeeEntry.kind == kind)
    return db.scalars(query.order_by(FeeEntry.seq).limit(1)).first()


def append(
    db: Session,
    application: Application,
    kind: FeeKind,
    amount: int,
    *,
    actor: uuid.UUID | None,
    reference: str | None = None,
    key: str | None = None,
    reason: str | None = None,
    schedule: FeeRule | None = None,
) -> FeeEntry:
    """Add one ledger line and its audit event. The caller commits, so both land or neither does."""
    lock_case(db, application.id)
    seq = db.scalar(
        select(func.coalesce(func.max(FeeEntry.seq), 0)).where(
            FeeEntry.application_id == application.id
        )
    )
    entry = FeeEntry(
        id=uuid.uuid4(),
        application_id=application.id,
        seq=seq + 1,
        kind=kind,
        amount_paise=amount,
        reference=reference,
        idempotency_key=key,
        schedule_code=schedule.code if schedule else None,
        schedule_version=schedule.version if schedule else None,
        reason=reason,
        actor_id=actor,
    )
    db.add(entry)
    record_event(
        db,
        "fee_entry_recorded",
        application_id=application.id,
        actor_id=actor,
        entry_id=str(entry.id),
        seq=entry.seq,
        kind=kind.value,
        amount_paise=amount,
        reference=reference,
        schedule_version=entry.schedule_version,
    )
    db.flush()
    return entry


def raise_fee_due(
    db: Session, application: Application, actor: uuid.UUID | None
) -> FeeEntry | None:
    """On first submission: raise the fee for the case's type, once, at the current version."""
    rule = current_for(application.application_type)
    if rule is None or rule.fee_paise == 0:
        return None
    lock_case(db, application.id)
    if _has(db, application.id, FeeKind.FEE_DUE):
        return None
    return append(
        db,
        application,
        FeeKind.FEE_DUE,
        rule.fee_paise,
        actor=actor,
        reason="Fee raised on submission",
        schedule=rule,
    )


def hold_deposit(db: Session, application: Application, actor: uuid.UUID | None) -> FeeEntry | None:
    """On approval (or an appeal overturned): hold the deposit set by the fee's own version."""
    lock_case(db, application.id)
    due = _has(db, application.id, FeeKind.FEE_DUE)
    if due is None or _has(db, application.id, FeeKind.DEPOSIT_HELD):
        return None
    rule = by_version(due.schedule_code or "", due.schedule_version or 0)
    if rule is None or rule.deposit_paise == 0:
        return None
    return append(
        db,
        application,
        FeeKind.DEPOSIT_HELD,
        rule.deposit_paise,
        actor=actor,
        reason="Deposit held on decision",
        schedule=rule,
    )


def _outstanding(entry: FeeEntry) -> int:
    if entry.kind in OUTSTANDING_UP:
        return entry.amount_paise
    if entry.kind == FeeKind.PAYMENT_RECEIVED:
        return -entry.amount_paise
    return 0


def _deposit(entry: FeeEntry) -> int:
    if entry.kind == FeeKind.DEPOSIT_HELD:
        return entry.amount_paise
    if entry.kind == FeeKind.DEPOSIT_RELEASED:
        return -entry.amount_paise
    return 0


def running_balances(entries: list[FeeEntry]) -> list[tuple[int, int]]:
    """After each line in seq order: (outstanding, deposit held)."""
    outstanding = deposit = 0
    out = []
    for entry in entries:
        outstanding += _outstanding(entry)
        deposit += _deposit(entry)
        out.append((outstanding, deposit))
    return out


def summary(
    entries: list[FeeEntry],
    application: Application,
    now: datetime,
    *,
    audit_mismatch: bool = False,
) -> dict[str, Any]:
    """Totals and flags for a case. Paise throughout; the caller decides how to show them."""
    due = sum(e.amount_paise for e in entries if e.kind in (FeeKind.FEE_DUE, FeeKind.ADJUSTMENT))
    paid = sum(e.amount_paise for e in entries if e.kind == FeeKind.PAYMENT_RECEIVED)
    paid -= sum(e.amount_paise for e in entries if e.kind == FeeKind.REFUND)
    outstanding = sum(_outstanding(e) for e in entries)
    deposit = sum(_deposit(e) for e in entries)
    if not entries:
        status = "none"
    elif outstanding > 0:
        status = "due"
    elif outstanding == 0:
        status = "paid"
    else:
        status = "overpaid"
    submitted = application.submitted_at
    overdue = (
        status == "due"
        and submitted is not None
        and submitted + timedelta(days=get_settings().fee_due_days) < now
    )
    refund_pending = status == "overpaid" or (deposit > 0 and application.status in CLOSED_STATES)
    return {
        "status": status,
        "due_paise": due,
        "paid_paise": paid,
        "outstanding_paise": outstanding,
        "deposit_held_paise": deposit,
        "flags": {
            "overdue": overdue,
            "refund_pending": refund_pending,
            "audit_mismatch": audit_mismatch,
        },
    }


def audit_mismatches(db: Session, application_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Cases whose ledger no longer matches the audit events written when each line was added."""
    if not application_ids:
        return set()
    rows = db.scalars(select(FeeEntry).where(FeeEntry.application_id.in_(application_ids))).all()
    recorded = {
        (app_id, payload.get("entry_id")): payload
        for app_id, payload in db.execute(
            select(WorkflowEvent.application_id, WorkflowEvent.payload).where(
                WorkflowEvent.event_type == "fee_entry_recorded",
                WorkflowEvent.application_id.in_(application_ids),
            )
        )
    }
    bad = set()
    for row in rows:
        payload = recorded.get((row.application_id, str(row.id)))
        if payload is None or (
            payload.get("seq"),
            payload.get("kind"),
            payload.get("amount_paise"),
        ) != (row.seq, row.kind.value, row.amount_paise):
            bad.add(row.application_id)
    ledger_ids = {(row.application_id, str(row.id)) for row in rows}
    bad |= {app_id for app_id, entry_id in recorded if (app_id, entry_id) not in ledger_ids}
    return bad


def ledgers_for(db: Session, application_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[FeeEntry]]:
    """Every case's ledger in one query, for reports that list many cases."""
    grouped: dict[uuid.UUID, list[FeeEntry]] = defaultdict(list)
    query = select(FeeEntry).where(FeeEntry.application_id.in_(application_ids))
    for entry in db.scalars(query.order_by(FeeEntry.application_id, FeeEntry.seq)):
        grouped[entry.application_id].append(entry)
    return grouped


def actor_names(db: Session, entries: list[FeeEntry]) -> dict[uuid.UUID, str]:
    ids = {e.actor_id for e in entries if e.actor_id}
    if not ids:
        return {}
    return dict(db.execute(select(User.id, User.full_name).where(User.id.in_(ids))).all())
