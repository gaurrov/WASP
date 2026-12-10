"""A case's fee ledger. The institution pays (mock gateway); an administrator records other lines.

Amounts are integer paise and illustrative (see app/fees.yaml). Nothing here decides an application.
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, Field, StrictInt, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import fees
from app.api.applications import InstitutionUser, load_application
from app.auth import CurrentUser, require_roles
from app.db import get_db
from app.integrations import RateLimited, call, mode, payments
from app.models import FeeEntry, User
from app.models.enums import FeeKind, UserRole

router = APIRouter()

DB = Annotated[Session, Depends(get_db)]
Admin = Annotated[User, Depends(require_roles(UserRole.ADMIN))]
PAYMENT_NOTICE = "Mock payment: no money moves. Amounts are illustrative, not AICTE's fee schedule."
DISCLAIMER = "Illustrative amounts, not AICTE's fee schedule. Money never decides an application."
MAX_PAISE = 10**12


class EntryIn(BaseModel):
    kind: Literal["payment_received", "refund", "deposit_released", "adjustment"]
    amount_paise: StrictInt = Field(ge=-MAX_PAISE, le=MAX_PAISE)
    reference: str | None = Field(default=None, max_length=64)
    reason: str = Field(min_length=5, max_length=500)

    @model_validator(mode="after")
    def sign_follows_kind(self) -> "EntryIn":
        if self.kind == "adjustment":
            if self.amount_paise == 0:
                raise ValueError("An adjustment must not be zero")
        elif self.amount_paise <= 0:
            raise ValueError("This kind of entry takes a positive amount")
        return self


def entry_view(entry: FeeEntry, names: dict[uuid.UUID, str]) -> dict[str, Any]:
    return {
        "id": str(entry.id),
        "seq": entry.seq,
        "kind": entry.kind.value,
        "amount_paise": entry.amount_paise,
        "reference": entry.reference,
        "schedule_code": entry.schedule_code,
        "schedule_version": entry.schedule_version,
        "reason": entry.reason,
        "actor": names.get(entry.actor_id) if entry.actor_id else None,
        "created_at": entry.created_at.isoformat(),
    }


def ledger_body(db: Session, application, user: User) -> dict[str, Any]:
    entries = fees.entries_for(db, application.id)
    now = datetime.now(UTC)
    mismatch = application.id in fees.audit_mismatches(db, [application.id])
    summary = fees.summary(entries, application, now, audit_mismatch=mismatch)
    names = fees.actor_names(db, entries)
    rule = fees.current_for(application.application_type)
    rows = []
    for entry, (outstanding, deposit) in zip(entries, fees.running_balances(entries), strict=True):
        rows.append(
            {
                **entry_view(entry, names),
                "running_outstanding_paise": outstanding,
                "running_deposit_paise": deposit,
            }
        )
    return {
        "summary": summary,
        "entries": rows,
        "can_pay": user.role == UserRole.INSTITUTION
        and mode("payments") == "mock"
        and summary["outstanding_paise"] > 0,
        "norm_note": rule.norm_note if rule else None,
        "disclaimer": DISCLAIMER,
    }


@router.get("/applications/{application_id}/fees")
def get_fees(application_id: uuid.UUID, user: CurrentUser, db: DB) -> dict[str, Any]:
    application = load_application(db, application_id, user)
    return ledger_body(db, application, user)


@router.post("/applications/{application_id}/fees/pay")
def pay_fee(
    application_id: uuid.UUID,
    user: InstitutionUser,
    db: DB,
    response: Response,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=64)],
) -> dict[str, Any]:
    """Pay what is outstanding. The server computes the amount; a repeated key returns the first."""
    application = load_application(db, application_id, user)
    fees.lock_case(db, application.id)  # the lookup and the new line see each other's commits
    existing = db.scalar(
        select(FeeEntry).where(
            FeeEntry.application_id == application.id,
            FeeEntry.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        response.status_code = 200
        return {**entry_view(existing, fees.actor_names(db, [existing])), "notice": PAYMENT_NOTICE}
    outstanding = fees.summary(
        fees.entries_for(db, application.id), application, datetime.now(UTC)
    )["outstanding_paise"]
    if outstanding <= 0:
        raise HTTPException(status_code=409, detail="Nothing is outstanding on this case")
    # Gateway call under the case lock: fine for the mock; move it out for a real gateway.
    try:
        charged = call(
            db,
            "payments",
            "charge",
            payments.charge,
            application_id=application.id,
            actor_id=user.id,
            institution_id=application.institution_id,
            raise_on_limit=True,
            case_id=str(application.id),
            key=idempotency_key,
            amount_paise=outstanding,
        )
    except RateLimited:
        db.commit()  # keeps the refused attempt in the audit log
        raise HTTPException(
            status_code=429, detail="Too many payment requests; try again in a minute."
        ) from None
    if charged is None:
        db.commit()  # keeps the failed attempt in the audit log
        raise HTTPException(status_code=502, detail="The payment mock did not return a reference")
    entry = fees.append(
        db,
        application,
        FeeKind.PAYMENT_RECEIVED,
        outstanding,
        actor=user.id,
        reference=charged["reference"],
        key=idempotency_key,
        reason="Paid by the institution (mock gateway)",
    )
    db.commit()
    db.refresh(entry)
    response.status_code = 201
    return {**entry_view(entry, fees.actor_names(db, [entry])), "notice": PAYMENT_NOTICE}


@router.post("/applications/{application_id}/fees/entries", status_code=201)
def record_entry(application_id: uuid.UUID, body: EntryIn, user: Admin, db: DB) -> dict[str, Any]:
    application = load_application(db, application_id, user)
    kind = FeeKind(body.kind)
    fees.lock_case(db, application.id)
    summary = fees.summary(fees.entries_for(db, application.id), application, datetime.now(UTC))
    if kind == FeeKind.DEPOSIT_RELEASED and body.amount_paise > summary["deposit_held_paise"]:
        raise HTTPException(
            status_code=422,
            detail=f"Only {summary['deposit_held_paise']} paise of deposit is held on this case",
        )
    if kind == FeeKind.REFUND and body.amount_paise > summary["paid_paise"]:
        raise HTTPException(
            status_code=422, detail=f"Only {summary['paid_paise']} paise has been paid to refund"
        )
    if kind == FeeKind.PAYMENT_RECEIVED and body.amount_paise > summary["outstanding_paise"]:
        raise HTTPException(
            status_code=422,
            detail="Payment is more than the outstanding balance. "
            "Record an adjustment if an overpayment is intended.",
        )
    entry = fees.append(
        db,
        application,
        kind,
        body.amount_paise,
        actor=user.id,
        reference=body.reference,
        reason=body.reason,
    )
    db.commit()
    db.refresh(entry)
    return entry_view(entry, fees.actor_names(db, [entry]))
