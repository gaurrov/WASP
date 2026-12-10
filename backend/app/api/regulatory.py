import hashlib
import uuid
from collections import Counter
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.applications import safe_filename, sniff_mime
from app.audit import record_event
from app.auth import require_roles
from app.config import get_settings
from app.db import get_db
from app.models import Application, ComplianceRule, RegulatoryChunk, RegulatorySource, User
from app.models.enums import (
    LIVE_RULE_STATUSES,
    ApplicationStatus,
    ProcessingStatus,
    RuleStatus,
    Severity,
    UserRole,
)
from app.rag.search import hybrid_search
from app.rag.tasks import ingest_source
from app.rules.engine import build_context, check_params, run_rule
from app.storage import get_s3

router = APIRouter(tags=["regulatory"])

DB = Annotated[Session, Depends(get_db)]
Staff = Annotated[User, Depends(require_roles(UserRole.REVIEWER, UserRole.ADMIN))]
Admin = Annotated[User, Depends(require_roles(UserRole.ADMIN))]
MAX_SOURCE_BYTES = 100 * 1024 * 1024


class SourceOut(BaseModel):
    id: uuid.UUID
    title: str
    source_type: str
    version: str
    published_on: date | None
    effective_from: date | None
    effective_to: date | None
    source_url: str | None
    sha256: str
    ingest_status: ProcessingStatus
    ingest_error: str | None
    chunk_count: int
    created_at: datetime


class HitOut(BaseModel):
    chunk_id: uuid.UUID
    source_id: uuid.UUID
    source_title: str
    source_version: str
    section: str | None
    heading: str | None
    page: int | None
    text: str
    score: float
    matched_by: list[str]


class RuleOut(BaseModel):
    id: uuid.UUID
    rule_code: str
    version: int
    title: str
    evaluator: str
    severity: Severity
    internal: bool
    status: RuleStatus
    params: dict
    citation_query: str | None
    norm_note: str | None
    source_id: uuid.UUID | None
    source_section: str | None
    source_page: int | None
    based_on_id: uuid.UUID | None
    proposed_by: uuid.UUID | None
    proposed_at: datetime | None
    change_reason: str | None
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    decision_reason: str | None


class VerifyRule(BaseModel):
    chunk_id: uuid.UUID  # the clause the admin read and confirmed


class ProposalIn(BaseModel):
    title: str | None = Field(default=None, min_length=1)
    severity: Severity | None = None
    norm_note: str | None = Field(default=None, min_length=1)
    params: dict | None = None
    chunk_id: uuid.UUID | None = None  # the clause that supports the change (regulatory rules)
    reason: str = Field(min_length=10)


class ApproveIn(BaseModel):
    reason: str | None = None


class RejectIn(BaseModel):
    reason: str = Field(min_length=3)


def to_hits(hits) -> list[HitOut]:
    return [
        HitOut(
            chunk_id=h.chunk.id,
            source_id=h.source.id,
            source_title=h.source.title,
            source_version=h.source.version,
            section=h.chunk.section,
            heading=h.chunk.heading,
            page=h.chunk.page,
            text=h.chunk.text,
            score=round(h.score, 4),
            matched_by=h.matched_by,
        )
        for h in hits
    ]


@router.get("/regulatory/sources", response_model=list[SourceOut])
def list_sources(_: Staff, db: DB) -> list[RegulatorySource]:
    return list(db.scalars(select(RegulatorySource).order_by(RegulatorySource.created_at.desc())))


@router.post("/regulatory/sources", response_model=SourceOut, status_code=201)
def upload_source(
    user: Admin,
    db: DB,
    file: Annotated[UploadFile, File()],
    title: Annotated[str, Form(min_length=3)],
    version: Annotated[str, Form(min_length=1)],
    source_type: Annotated[str, Form()] = "handbook",
    effective_from: Annotated[date | None, Form()] = None,
    effective_to: Annotated[date | None, Form()] = None,
    source_url: Annotated[str | None, Form()] = None,
) -> RegulatorySource:
    data = file.file.read(MAX_SOURCE_BYTES + 1)
    if len(data) > MAX_SOURCE_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds 100 MB limit")
    if sniff_mime(data[:16]) != "application/pdf":
        raise HTTPException(status_code=415, detail="Regulatory sources must be PDFs")
    if db.scalar(
        select(RegulatorySource).where(
            RegulatorySource.title == title, RegulatorySource.version == version
        )
    ):
        raise HTTPException(status_code=409, detail="A source with this title and version exists")

    source_id = uuid.uuid4()
    key = f"regulatory/{source_id}/{safe_filename(file.filename)}"
    get_s3().put_object(
        Bucket=get_settings().s3_bucket, Key=key, Body=data, ContentType="application/pdf"
    )
    source = RegulatorySource(
        id=source_id,
        title=title,
        version=version,
        source_type=source_type,
        effective_from=effective_from,
        effective_to=effective_to,
        source_url=source_url,
        sha256=hashlib.sha256(data).hexdigest(),
        storage_key=key,
    )
    db.add(source)
    record_event(
        db,
        "regulatory_source_uploaded",
        actor_id=user.id,
        source_id=str(source_id),
        title=title,
        version=version,
    )
    db.commit()
    ingest_source.delay(str(source_id))
    db.refresh(source)
    return source


@router.post("/regulatory/sources/{source_id}/reingest", status_code=202)
def reingest_source(source_id: uuid.UUID, _: Admin, db: DB) -> dict[str, str]:
    if db.get(RegulatorySource, source_id) is None:
        raise HTTPException(status_code=404, detail="Source not found")
    ingest_source.delay(str(source_id))
    return {"status": "queued"}


@router.get("/regulatory/search", response_model=list[HitOut])
def search(_: Staff, db: DB, q: str, k: int = 5, on_date: date | None = None) -> list[HitOut]:
    return to_hits(hybrid_search(db, q, k=min(k, 20), on_date=on_date))


@router.get("/rules", response_model=list[RuleOut])
def list_rules(_: Staff, db: DB) -> list[ComplianceRule]:
    return list(
        db.scalars(
            select(ComplianceRule).order_by(ComplianceRule.rule_code, ComplianceRule.version)
        )
    )


@router.get("/rules/{rule_id}/candidates", response_model=list[HitOut])
def rule_candidates(rule_id: uuid.UUID, _: Staff, db: DB) -> list[HitOut]:
    """Handbook passages most likely to contain this rule's norm, for a reviewer to confirm."""
    rule = db.get(ComplianceRule, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="Rule not found")
    if not rule.citation_query:
        return []
    return to_hits(hybrid_search(db, rule.citation_query, k=6))


@router.post("/rules/{rule_id}/verify", response_model=RuleOut)
def verify_rule(rule_id: uuid.UUID, body: VerifyRule, user: Admin, db: DB) -> ComplianceRule:
    """Record that an admin read the clause and confirmed the rule's norm matches it."""
    rule = db.get(ComplianceRule, rule_id)
    chunk = db.get(RegulatoryChunk, body.chunk_id)
    if rule is None or chunk is None:
        raise HTTPException(status_code=404, detail="Rule or clause not found")
    if rule.internal:
        raise HTTPException(status_code=409, detail="Internal rules have no regulatory citation")
    if rule.status not in LIVE_RULE_STATUSES:
        raise HTTPException(status_code=409, detail="Only a live rule version can be verified")
    rule.source_id, rule.source_section, rule.source_page = (
        chunk.source_id,
        chunk.section,
        chunk.page,
    )
    rule.status = RuleStatus.APPROVED
    rule.verified_by = user.id
    record_event(
        db,
        "rule_verified",
        actor_id=user.id,
        rule_code=rule.rule_code,
        version=rule.version,
        source_id=str(chunk.source_id),
        section=chunk.section,
        page=chunk.page,
    )
    db.commit()
    return rule


def newest_live(db: Session, rule_code: str) -> ComplianceRule | None:
    return db.scalar(
        select(ComplianceRule)
        .where(ComplianceRule.rule_code == rule_code, ComplianceRule.status.in_(LIVE_RULE_STATUSES))
        .order_by(ComplianceRule.version.desc())
    )


def awaiting_decision(db: Session, rule_id: uuid.UUID) -> ComplianceRule:
    """A proposed row, locked for the decision."""
    row = db.scalar(select(ComplianceRule).where(ComplianceRule.id == rule_id).with_for_update())
    if row is None:
        raise HTTPException(status_code=404, detail="Rule not found")
    if row.status != RuleStatus.PROPOSED:
        raise HTTPException(status_code=409, detail="This change is not awaiting a decision")
    return row


@router.post("/rules/{rule_code}/proposals", response_model=RuleOut, status_code=201)
def propose_rule(rule_code: str, body: ProposalIn, user: Admin, db: DB) -> ComplianceRule:
    """Propose a change to the newest live version. It takes effect only when a second admin
    approves it; the version it changes keeps its history."""
    base = newest_live(db, rule_code)
    if base is None:
        raise HTTPException(status_code=404, detail="Rule not found")
    pending = db.scalar(
        select(ComplianceRule.id).where(
            ComplianceRule.rule_code == rule_code, ComplianceRule.status == RuleStatus.PROPOSED
        )
    )
    if pending is not None:
        raise HTTPException(status_code=409, detail="A change to this rule is already pending")

    changes: dict = {}
    for field in ("title", "severity", "norm_note"):
        new = getattr(body, field)
        if new is not None and new != getattr(base, field):
            changes[field] = [getattr(base, field), new]
    if body.params is not None and body.params != base.params:
        if error := check_params(base.params, body.params):
            raise HTTPException(status_code=422, detail=error)
        changes["params"] = [base.params, body.params]
    chunk = None
    if body.chunk_id is not None:
        if base.internal:
            raise HTTPException(
                status_code=409, detail="Internal rules have no regulatory citation"
            )
        chunk = db.get(RegulatoryChunk, body.chunk_id)
        if chunk is None:
            raise HTTPException(status_code=404, detail="Clause not found")
        old_chunk = None  # the clause the base cites, found the same way find_citations does
        if base.source_id:
            q = select(RegulatoryChunk.id).where(RegulatoryChunk.source_id == base.source_id)
            q = (
                q.where(RegulatoryChunk.section == base.source_section)
                if base.source_section
                else q.where(RegulatoryChunk.page == base.source_page)
            )
            old_chunk = db.scalar(q.limit(1))
        changes["clause_id"] = [str(old_chunk) if old_chunk else None, str(chunk.id)]
    if not changes:
        raise HTTPException(status_code=422, detail="Nothing changed; edit at least one field")

    version = db.scalar(
        select(func.max(ComplianceRule.version)).where(ComplianceRule.rule_code == rule_code)
    )
    row = ComplianceRule(
        rule_code=rule_code,
        version=version + 1,
        based_on_id=base.id,
        title=body.title or base.title,
        evaluator=base.evaluator,
        internal=base.internal,
        applicability=base.applicability,
        required_evidence=base.required_evidence,
        citation_query=base.citation_query,
        params=body.params or base.params,
        severity=body.severity or base.severity,
        norm_note=body.norm_note or base.norm_note,
        status=RuleStatus.PROPOSED,
        proposed_by=user.id,
        proposed_at=datetime.now(UTC),
        change_reason=body.reason,
    )
    if chunk is not None:
        row.source_id, row.source_section, row.source_page = (
            chunk.source_id,
            chunk.section,
            chunk.page,
        )
    elif "params" not in changes:  # same norm, so the same clause still supports it
        row.source_id, row.source_section, row.source_page = (
            base.source_id,
            base.source_section,
            base.source_page,
        )
        row.verified_by = base.verified_by
    db.add(row)
    try:
        db.flush()
    except IntegrityError:  # a concurrent proposal took the same version number
        db.rollback()
        raise HTTPException(
            status_code=409, detail="Another change was proposed at the same time"
        ) from None
    record_event(
        db,
        "rule_change_proposed",
        actor_id=user.id,
        rule_code=rule_code,
        version=row.version,
        based_on_version=base.version,
        changes=changes,
        reason=body.reason,
    )
    db.commit()
    db.refresh(row)
    return row


@router.post("/rules/{rule_id}/approve", response_model=RuleOut)
def approve_rule(rule_id: uuid.UUID, body: ApproveIn, user: Admin, db: DB) -> ComplianceRule:
    """A second administrator makes a proposed version live. Without a verified clause it stays
    draft, so its findings remain provisional until someone verifies it."""
    row = awaiting_decision(db, rule_id)
    if row.proposed_by == user.id:
        raise HTTPException(
            status_code=403, detail="A different administrator must approve this change"
        )
    newest = newest_live(db, row.rule_code)
    if newest is None or newest.id != row.based_on_id:
        raise HTTPException(
            status_code=409, detail="Stale: a newer version was published after this proposal"
        )
    base = newest
    cited = (row.source_id, row.source_section, row.source_page)
    if row.source_id and cited != (base.source_id, base.source_section, base.source_page):
        source = db.get(RegulatorySource, row.source_id)
        if source.source_type != "handbook":
            raise HTTPException(status_code=422, detail="Cite a handbook clause")
    row.status = RuleStatus.APPROVED if row.internal or row.source_id else RuleStatus.DRAFT
    if row.source_id:  # a clause picked for this change is confirmed by the approver
        row.verified_by = row.verified_by or user.id
    row.decided_by, row.decided_at, row.decision_reason = user.id, datetime.now(UTC), body.reason
    record_event(
        db,
        "rule_change_approved",
        actor_id=user.id,
        rule_code=row.rule_code,
        version=row.version,
        supersedes_version=newest.version,
        from_status=RuleStatus.PROPOSED.value,
        to_status=row.status.value,
        reason=body.reason,
    )
    db.commit()
    db.refresh(row)
    return row


@router.post("/rules/{rule_id}/reject", response_model=RuleOut)
def reject_rule(rule_id: uuid.UUID, body: RejectIn, user: Admin, db: DB) -> ComplianceRule:
    """Decline a proposed version. The row stays for the record; the proposer may withdraw it."""
    row = awaiting_decision(db, rule_id)
    row.status = RuleStatus.REJECTED
    row.decided_by, row.decided_at, row.decision_reason = user.id, datetime.now(UTC), body.reason
    record_event(
        db,
        "rule_change_rejected",
        actor_id=user.id,
        rule_code=row.rule_code,
        version=row.version,
        withdrawn=user.id == row.proposed_by,
        reason=body.reason,
    )
    db.commit()
    db.refresh(row)
    return row


@router.get("/rules/{rule_id}/simulate")
def simulate_rule(
    rule_id: uuid.UUID, _: Admin, db: DB, application_id: uuid.UUID | None = None
) -> dict:
    """Run a proposed change and the version it changes on the same cases. Read-only: stores
    nothing and records no event."""
    draft = db.get(ComplianceRule, rule_id)
    if draft is None or draft.based_on_id is None:
        raise HTTPException(status_code=404, detail="Rule change not found")
    base = db.get(ComplianceRule, draft.based_on_id)
    if application_id is not None:
        case = db.get(Application, application_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Application not found")
        cases, truncated = [case], False
    else:
        # shortcut: synchronous loop, cap 500; move to a Celery task if case volume grows
        found = list(
            db.scalars(
                select(Application)
                .where(Application.status != ApplicationStatus.DRAFT)
                .order_by(Application.created_at, Application.id)
                .limit(501)
            )
        )
        truncated = len(found) > 500
        cases = found[:500]
    rows, transitions = [], Counter()
    for case in cases:
        if case.application_type not in draft.applicability.get(
            "application_type", [case.application_type]
        ):
            continue
        ctx = build_context(db, case)
        before, after = run_rule(ctx, base), run_rule(ctx, draft)
        transitions[f"{before.status.value}->{after.status.value}"] += 1
        rows.append(
            {
                "application_id": case.id,
                "application_type": case.application_type,
                "academic_year": case.academic_year,
                "base_status": before.status.value,
                "draft_status": after.status.value,
                "base_reason": before.reason,
                "draft_reason": after.reason,
            }
        )
    return {
        "rule_code": draft.rule_code,
        "base_version": base.version,
        "proposed_version": draft.version,
        "transitions": dict(transitions),
        "truncated": truncated,
        "cases": rows,
    }
