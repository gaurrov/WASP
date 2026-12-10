"""Reports for AICTE staff: CSV exports (each one audited), the summary, and the admin audit log.

Reviewers and admins see every case; a committee officer sees only the cases they can see
elsewhere. Institutions have no access. The state filter narrows what is shown; a user's own
region is only the default the screen starts with.
"""

import hashlib
import io
import json
import uuid
import zipfile
from datetime import UTC, date, datetime
from pathlib import PurePath
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import reports
from app.api.alerts import visible as visible_alerts
from app.api.applications import build_detail, load_application
from app.api.documents import fetch_bytes
from app.api.fees import DISCLAIMER
from app.audit import record_event, verify_chain
from app.auth import require_roles
from app.checklists import APPLICATION_TYPES
from app.db import get_db
from app.journey import ROUTE_LABELS
from app.milestones import template_for
from app.models import (
    Alert,
    Application,
    ComplianceRule,
    Document,
    Finding,
    Institution,
    User,
    WorkflowEvent,
)
from app.models.enums import AlertStatus, ApplicationStatus, UserRole, WorkflowRoute
from app.monitoring.scan import OPEN
from app.public import case_reference
from app.regions import RegionParam

router = APIRouter(prefix="/reports", tags=["reports"])
DB = Annotated[Session, Depends(get_db)]
Staff = Annotated[
    User,
    Depends(
        require_roles(
            UserRole.REVIEWER,
            UserRole.COMMITTEE_OFFICER,
            UserRole.COMPETENT_AUTHORITY,
            UserRole.ADMIN,
        )
    ),
]
Admin = Annotated[User, Depends(require_roles(UserRole.ADMIN))]
CaseReviewer = Annotated[
    User,
    Depends(require_roles(UserRole.REVIEWER, UserRole.ADMIN, UserRole.COMPETENT_AUTHORITY)),
]
OVERDUE_LISTED = 10


def filters_from(
    status: ApplicationStatus | None = None,
    route: WorkflowRoute | None = None,
    application_type: Annotated[str | None, Query(max_length=64)] = None,
    state: Annotated[str | None, Query(max_length=64)] = None,
    region: RegionParam = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> reports.Filters:
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="The start date is after the end date")
    if application_type and application_type not in APPLICATION_TYPES:
        raise HTTPException(status_code=422, detail="Unknown application type")
    return reports.Filters(
        status=status.value if status else None,
        route=route.value if route else None,
        application_type=application_type or None,
        state=state.strip() if state and state.strip() else None,
        region=region,
        date_from=date_from,
        date_to=date_to,
    )


FilterParams = Annotated[reports.Filters, Depends(filters_from)]


def download(
    db: Session,
    user: User,
    name: str,
    columns: list[str],
    rows: list[list[Any]],
    filters: dict[str, str],
    application_id: uuid.UUID | None = None,
) -> StreamingResponse:
    """Record the export (who, what, how many rows) in the caller's transaction, then stream it."""
    record_event(
        db,
        "report_exported",
        application_id=application_id,
        actor_id=user.id,
        report=name,
        filters=filters,
        rows=len(rows),
    )
    db.commit()
    filename = f"wasp-{name}-{datetime.now(UTC):%Y-%m-%d}.csv"
    return StreamingResponse(
        reports.csv_stream(columns, rows),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "X-Row-Count": str(len(rows)),
        },
    )


@router.get("/applications.csv")
def applications_csv(user: Staff, db: DB, filters: FilterParams) -> StreamingResponse:
    rows = reports.application_rows(db, user, filters)
    return download(db, user, "applications", reports.APPLICATION_COLUMNS, rows, filters.recorded())


@router.get("/alerts.csv")
def alerts_csv(
    user: Staff,
    db: DB,
    filters: FilterParams,
    alert_status: Annotated[Literal["open", "resolved", "all"], Query(alias="alerts")] = "all",
) -> StreamingResponse:
    query = visible_alerts(
        select(Alert, Institution, Application)
        .join(Institution, Institution.id == Alert.institution_id)
        .outerjoin(Application, Application.id == Alert.application_id),
        user,
    )
    if alert_status == "open":
        query = query.where(Alert.status.in_(OPEN))
    elif alert_status == "resolved":
        query = query.where(Alert.status == AlertStatus.RESOLVED)
    rows = reports.alert_rows(db, query, filters)
    recorded = {**filters.recorded(), "alerts": alert_status}
    return download(db, user, "alerts", reports.ALERT_COLUMNS, rows, recorded)


@router.get("/audit.csv")
def audit_csv(
    user: Staff,
    db: DB,
    filters: FilterParams,
    application_id: uuid.UUID | None = None,
    event_type: Annotated[str | None, Query(max_length=64)] = None,
) -> StreamingResponse:
    """One case's audit trail, for anyone who can see the case. The whole log is admin only."""
    if application_id is not None:
        load_application(db, application_id, user)  # 404 when the case isn't theirs to see
    elif user.role != UserRole.ADMIN:
        raise HTTPException(status_code=403, detail="Choose a case: the whole log is admin only")
    rows = reports.audit_rows(db, reports.audit_query(application_id, None, event_type, filters))
    recorded = {**filters.recorded(), **({"event_type": event_type} if event_type else {})}
    return download(db, user, "audit", reports.AUDIT_COLUMNS, rows, recorded, application_id)


# --- Integrity and evidence ---------------------------------------------------------------


def document_mismatches(db: Session, application_id: uuid.UUID) -> dict[str, Any]:
    """Re-hash each stored document of the case against its recorded sha256."""
    docs = db.scalars(select(Document).where(Document.application_id == application_id)).all()
    mismatched = [
        {"id": str(d.id), "filename": d.filename}
        for d in docs
        if hashlib.sha256(fetch_bytes(d)).hexdigest() != d.sha256
    ]
    return {"checked": len(docs), "mismatched": mismatched}


@router.get("/audit/verify")
def verify_audit(user: Staff, db: DB, application_id: uuid.UUID | None = None) -> dict[str, Any]:
    """Re-hash the audit chain. One case also re-hashes its documents. Read only, not audited."""
    if application_id is not None:
        load_application(db, application_id, user)  # 404 when the case isn't theirs to see
        chain = verify_chain(db, application_id)
        documents = document_mismatches(db, application_id)
        return {
            **chain,
            "intact": chain["intact"] and not documents["mismatched"],
            "documents": documents,
        }
    if user.role != UserRole.ADMIN:
        raise HTTPException(status_code=403, detail="Choose a case: the whole log is admin only")
    # shortcut: loads every event; paginate per chain if the log passes ~1e5 rows.
    heads = db.scalars(select(WorkflowEvent.application_id).distinct()).all()
    broken = None
    for head in heads:
        result = verify_chain(db, head)
        if not result["intact"]:
            broken = {"application_id": str(head) if head else None, **result["broken"]}
            break
    events = db.scalar(select(func.count(WorkflowEvent.id)))
    return {"intact": broken is None, "chains": len(heads), "events": events, "broken": broken}


@router.get("/applications/{application_id}/evidence-pack.zip")
def evidence_pack(
    application_id: uuid.UUID, user: Staff, db: DB, files: bool = False
) -> StreamingResponse:
    """A case's record, audit chain, findings and documents in one zip for an outside auditor."""
    application = load_application(db, application_id, user)
    record_event(
        db,
        "evidence_pack_exported",
        application_id=application.id,
        actor_id=user.id,
        files=files,
    )
    db.commit()  # the export is itself the last event in events.json
    events = db.scalars(
        select(WorkflowEvent)
        .where(WorkflowEvent.application_id == application.id)
        .order_by(WorkflowEvent.seq)
    ).all()
    findings = db.execute(
        select(Finding, ComplianceRule)
        .join(ComplianceRule, ComplianceRule.id == Finding.rule_id)
        .where(Finding.application_id == application.id)
        .order_by(ComplianceRule.rule_code)
    ).all()
    docs = db.scalars(
        select(Document).where(Document.application_id == application.id).order_by(Document.id)
    ).all()
    parts: dict[str, Any] = {
        "case.json": build_detail(db, application, user).model_dump(mode="json"),
        "events.json": [
            {
                "id": e.id,
                "seq": e.seq,
                "event_type": e.event_type,
                "from_status": e.from_status,
                "to_status": e.to_status,
                "actor_id": e.actor_id,
                "payload": e.payload,
                "created_at": e.created_at,
                "prev_hash": e.prev_hash,
                "hash": e.hash,
            }
            for e in events
        ],
        "findings.json": [
            {
                "rule_code": rule.rule_code,
                "version": rule.version,
                "status": f.status,
                "severity": f.severity,
                "reason": f.reason,
                "evidence_fact_ids": f.evidence_fact_ids,
                "source_chunk_ids": f.source_chunk_ids,
                "is_current": f.is_current,
                "details": f.details,
            }
            for f, rule in findings
        ],
        "documents.json": [
            {
                "id": d.id,
                "filename": d.filename,
                "doc_type": d.doc_type,
                "sha256": d.sha256,
                "is_current": d.is_current,
            }
            for d in docs
        ],
        "verification.json": verify_chain(db, application.id),
    }
    buf = io.BytesIO()
    # shortcut: in-memory zip; stream to a temp file if packs with files exceed ~100 MB.
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, body in parts.items():
            zf.writestr(name, json.dumps(body, default=str, indent=2))
        if files:
            for d in docs:
                zf.writestr(f"files/{d.id}-{PurePath(d.filename).name}", fetch_bytes(d))
    buf.seek(0)
    ref = case_reference(application).replace("/", "-")
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={
            "Content-Disposition": (
                f'attachment; filename="wasp-evidence-{ref}-{datetime.now(UTC):%Y-%m-%d}.zip"'
            ),
            "Cache-Control": "no-store",
        },
    )


# --- Summary ------------------------------------------------------------------------------


class RouteCount(BaseModel):
    route: WorkflowRoute
    label: str
    count: int


class StageTime(BaseModel):
    stage: str
    label: str
    average_days: float
    cases: int


class OverdueMilestone(BaseModel):
    application_id: uuid.UUID
    reference: str
    institution_name: str
    label: str
    due_at: datetime
    days_overdue: int


class SlaBreaches(BaseModel):
    total: int
    open: int


class SummaryOut(BaseModel):
    applications: int
    by_route: list[RouteCount]
    stage_times: list[StageTime]
    overdue_milestone_count: int
    overdue_milestones: list[OverdueMilestone]  # the oldest few
    sla_breaches: SlaBreaches
    # Notification delivery trouble is the admin's and reviewers' concern; not shown to others.
    notification_failures: dict[str, int] | None
    state: str | None
    region: str | None


@router.get("/summary", response_model=SummaryOut)
def summary(user: Staff, db: DB, filters: FilterParams) -> SummaryOut:
    now = datetime.now(UTC)
    cases = list(db.execute(reports.case_query(user, filters)))
    ids = [a.id for a, _ in cases]
    routes: dict[WorkflowRoute, int] = {}
    for application, _ in cases:
        routes[application.workflow_route] = routes.get(application.workflow_route, 0) + 1

    late = reports.overdue_milestones(db, ids, now)
    listed = []
    for milestone, application, institution in late[:OVERDUE_LISTED]:
        template = template_for(milestone.stage)
        definition = template.get(milestone.kind) if template else None
        assert milestone.due_at is not None
        listed.append(
            OverdueMilestone(
                application_id=application.id,
                reference=case_reference(application),
                institution_name=institution.name,
                label=definition.label if definition else milestone.kind,
                due_at=milestone.due_at,
                days_overdue=max((now - milestone.due_at).days, 0),
            )
        )

    sla = visible_alerts(
        select(Alert.status)
        .join(Institution, Institution.id == Alert.institution_id)
        .join(Application, Application.id == Alert.application_id)
        .where(Alert.alert_type.in_(reports.SLA_ALERT_TYPES), Alert.application_id.in_(ids)),
        user,
    )
    sla_states = list(db.scalars(sla))
    return SummaryOut(
        applications=len(cases),
        by_route=[
            RouteCount(route=r, label=ROUTE_LABELS[r], count=routes[r])
            for r in WorkflowRoute
            if r in routes
        ],
        stage_times=[StageTime(**row) for row in reports.average_days_per_stage(db, ids, now)],
        overdue_milestone_count=len(late),
        overdue_milestones=listed,
        sla_breaches=SlaBreaches(
            total=len(sla_states), open=sum(1 for s in sla_states if s in OPEN)
        ),
        notification_failures=(
            None if user.role == UserRole.COMMITTEE_OFFICER else reports.delivery_failures(db)
        ),
        state=filters.state,
        region=filters.region,
    )


# --- Admin audit log ----------------------------------------------------------------------


class AuditEntry(BaseModel):
    id: uuid.UUID
    at: datetime
    event_type: str
    application_id: uuid.UUID | None
    reference: str | None
    actor: str
    actor_role: UserRole | None
    from_status: str | None
    to_status: str | None
    detail: dict[str, Any]


class AuditPage(BaseModel):
    items: list[AuditEntry]
    total: int
    limit: int
    offset: int
    event_types: list[str]


@router.get("/audit-log", response_model=AuditPage)
def audit_log(
    _: Admin,
    db: DB,
    filters: FilterParams,
    actor_id: uuid.UUID | None = None,
    application_id: uuid.UUID | None = None,
    event_type: Annotated[str | None, Query(max_length=64)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AuditPage:
    """The whole audit trail, newest first, for administrators."""
    query = reports.audit_query(application_id, actor_id, event_type, filters)
    total = db.scalar(
        select(func.count()).select_from(query.with_only_columns(WorkflowEvent.id).subquery())
    )
    page = db.execute(
        query.order_by(WorkflowEvent.created_at.desc(), WorkflowEvent.id)
        .limit(limit)
        .offset(offset)
    )
    items = [
        AuditEntry(
            id=event.id,
            at=event.created_at,
            event_type=event.event_type,
            application_id=event.application_id,
            reference=case_reference(application) if application else None,
            actor=actor.full_name if actor else "System",
            actor_role=actor.role if actor else None,
            from_status=event.from_status,
            to_status=event.to_status,
            detail=event.payload,
        )
        for event, application, actor in page
    ]
    types = db.scalars(
        select(WorkflowEvent.event_type).distinct().order_by(WorkflowEvent.event_type)
    )
    return AuditPage(
        items=items, total=total or 0, limit=limit, offset=offset, event_types=list(types)
    )


@router.get("/lease-risk")
def lease_risk(user: Staff, db: DB, filters: FilterParams) -> list[dict[str, Any]]:
    return reports.lease_rows(db, user, filters)


@router.get("/lease-risk.csv")
def lease_risk_csv(user: Staff, db: DB, filters: FilterParams) -> StreamingResponse:
    rows = reports.lease_rows(db, user, filters)
    table = [[row[c] for c in reports.LEASE_COLUMNS] for row in rows]
    return download(db, user, "lease-risk", reports.LEASE_COLUMNS, table, filters.recorded())


@router.get("/undertakings.csv")
def undertakings_csv(user: CaseReviewer, db: DB, filters: FilterParams) -> StreamingResponse:
    rows = reports.undertaking_rows(db, user, filters)
    return download(db, user, "undertakings", reports.UNDERTAKING_COLUMNS, rows, filters.recorded())


@router.get("/fees")
def fee_status(
    user: Staff, db: DB, filters: FilterParams, mismatches: bool = False
) -> dict[str, Any]:
    rows = reports.fee_status(db, user, filters)
    if mismatches:
        rows = [r for r in rows if r["flags"]["audit_mismatch"]]
    return {"disclaimer": DISCLAIMER, "cases": rows}


@router.get("/fees.csv")
def fees_csv(user: Staff, db: DB, filters: FilterParams) -> StreamingResponse:
    rows = reports.fee_rows(db, user, filters)
    return download(db, user, "fees", reports.FEE_COLUMNS, rows, filters.recorded())
