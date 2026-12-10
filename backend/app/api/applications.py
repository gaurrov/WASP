import hashlib
import re
import uuid
from datetime import UTC, datetime
from io import BytesIO
from pathlib import PurePath
from typing import Annotated

import pymupdf
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app import fees
from app.audit import record_event
from app.auth import CurrentUser, require_roles
from app.checklists import APPLICATION_TYPES
from app.config import get_settings
from app.db import get_db
from app.docintel.tasks import enqueue_processing
from app.integrations import RateLimited, call, digilocker, nsws
from app.models import Alert, Application, Document, ExtractedFact, Institution, Undertaking, User
from app.models.enums import (
    ApplicationStatus,
    DocumentType,
    ProcessingStatus,
    UndertakingStatus,
    UserRole,
    WorkflowRoute,
)
from app.monitoring.scan import OPEN as OPEN_ALERTS
from app.notifications import producers
from app.queues import (
    COMMITTEE_STAGES,
    OwnerRole,
    committee_can_see,
    committee_visibility,
    owner_of,
)
from app.regions import (
    UNMAPPED,
    RegionParam,
    in_region,
    in_state,
    load_regions,
    normalise_state,
    region_of,
    state_label,
)
from app.routing import derive_route
from app.storage import get_s3
from app.workflow.tasks import send_event

router = APIRouter(tags=["applications"])

DB = Annotated[Session, Depends(get_db)]
InstitutionUser = Annotated[User, Depends(require_roles(UserRole.INSTITUTION))]

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
# Sniff file signatures instead of trusting the client's Content-Type.
MAGIC_BYTES = {
    b"%PDF-": "application/pdf",
    b"\x89PNG\r\n\x1a\n": "image/png",
    b"\xff\xd8\xff": "image/jpeg",
}
EDITABLE_STATUSES = {ApplicationStatus.DRAFT, ApplicationStatus.CLARIFICATION_REQUESTED}


# --- Schemas -----------------------------------------------------------------------------


class ChecklistItemOut(BaseModel):
    doc_type: DocumentType
    label: str
    required: bool
    multiple: bool


class ApplicationTypeOut(BaseModel):
    code: str
    label: str
    description: str
    checklist: list[ChecklistItemOut]
    declares: list[str]


class DeclaredValues(BaseModel):
    """Values the institution declares on the form; later checked against document evidence."""

    programme: str = Field(min_length=1, max_length=255)
    sanctioned_intake: int = Field(ge=0, le=10_000)
    faculty_count: int = Field(ge=0, le=10_000)
    accredited: bool | None = None  # only for types that declare it; see ApplicationType.declares
    nsws_id: str | None = Field(None, pattern=r"^[A-Za-z0-9-]{6,32}$")  # optional, mock lookup


class ApplicationCreate(BaseModel):
    """The route is derived by app/routing.py; a `workflow_route` sent by the client is ignored."""

    application_type: str
    academic_year: str
    declared: DeclaredValues

    @field_validator("application_type")
    @classmethod
    def known_type(cls, v: str) -> str:
        if v not in APPLICATION_TYPES:
            raise ValueError(f"Unknown application type: {v}")
        return v

    @field_validator("academic_year")
    @classmethod
    def year_format(cls, v: str) -> str:
        m = re.fullmatch(r"(\d{4})-(\d{2})", v)
        if not m or (int(m[1]) + 1) % 100 != int(m[2]):
            raise ValueError("Academic year must look like 2026-27")
        return v

    @model_validator(mode="after")
    def accredited_only_where_declared(self):
        # Only types that declare it may carry it; elsewhere it would show but never route.
        if self.declared.accredited is not None and (
            "accredited" not in APPLICATION_TYPES[self.application_type].declares
        ):
            raise ValueError("This application type doesn't take an accreditation declaration")
        return self


class DocumentOut(BaseModel):
    id: uuid.UUID
    doc_type: DocumentType
    filename: str
    mime_type: str
    sha256: str
    page_count: int | None
    version: int
    supersedes_id: uuid.UUID | None
    processing_status: ProcessingStatus
    processing_error: str | None
    detected_doc_type: DocumentType | None
    detection_confidence: float | None
    ocr_used: bool | None
    source: str | None = None
    created_at: datetime
    fact_count: int = 0
    low_confidence_count: int = 0


class ChecklistStatus(ChecklistItemOut):
    document_count: int
    satisfied: bool


class RoutingOut(BaseModel):
    rule_code: str | None = None
    version: int | None = None
    reason: str
    derived_at: datetime | None = None
    # True once an administrator changed the route. Who and why are staff-only: institutions
    # get the flag, never the name or the free-text reason.
    overridden: bool = False
    overridden_by: str | None = None
    overridden_by_name: str | None = None
    override_reason: str | None = None
    provisional: bool = True
    norm_note: str | None = None


class OwnerOut(BaseModel):
    """Whose turn it is. `user_id` and `name` are set only when a person holds the case, and are
    never sent to institutions."""

    role: OwnerRole
    user_id: uuid.UUID | None = None
    name: str | None = None


class AssigneeOut(BaseModel):
    """The person holding the case. Never sent to institutions."""

    user_id: uuid.UUID
    name: str
    role: UserRole


class ApplicationSummary(BaseModel):
    id: uuid.UUID
    institution_id: uuid.UUID
    institution_name: str
    application_type: str
    application_type_label: str
    academic_year: str
    workflow_route: WorkflowRoute
    routing: RoutingOut | None
    owner: OwnerOut
    # Set only when a person holds the case; null for the role pool (and always for institutions).
    assigned_to: AssigneeOut | None = None
    status: ApplicationStatus
    submitted_at: datetime | None
    created_at: datetime
    document_count: int


class ApplicationDetail(ApplicationSummary):
    declared: DeclaredValues
    documents: list[DocumentOut]
    checklist: list[ChecklistStatus]
    missing_required: list[DocumentType]


# --- Helpers -----------------------------------------------------------------------------


def load_application(db: Session, application_id: uuid.UUID, user: User) -> Application:
    """Fetch an application the user may see. Returns 404 (not 403) to avoid leaking existence."""
    application = db.get(Application, application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found")
    if user.role == UserRole.INSTITUTION and application.institution_id != user.institution_id:
        raise HTTPException(status_code=404, detail="Application not found")
    if user.role in (UserRole.REVIEWER, UserRole.COMPETENT_AUTHORITY) and (
        application.status == ApplicationStatus.DRAFT
    ):
        raise HTTPException(status_code=404, detail="Application not found")
    if user.role == UserRole.COMMITTEE_OFFICER and not committee_can_see(db, application, user):
        raise HTTPException(status_code=404, detail="Application not found")
    return application


def require_case_actor(application: Application, user: User) -> None:
    """Assignment is ownership: while a person holds the case, only they (or an administrator)
    may act on it as the stage owner. Anyone else is told who holds it and what to do instead.
    An unassigned case can be acted on by any user the endpoint already allows.
    """
    holder = owner_of(application)
    if holder.user_id is None or holder.user_id == user.id or user.role == UserRole.ADMIN:
        return
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=(
            f"{holder.name} holds this case, so only they or an administrator can act on it. "
            "A reviewer can reassign it first."
        ),
    )


def is_compliance_update(
    db: Session, application: Application, replaces_id: uuid.UUID | None
) -> bool:
    """Outside draft/clarification, an institution may still replace a document that an open
    certificate-expiry alert points at: that's how a renewed certificate gets uploaded."""
    if replaces_id is None:
        return False
    return (
        db.scalar(
            select(Alert.id).where(
                Alert.application_id == application.id,
                Alert.alert_type.in_(("certificate_expiry", "lease_cliff")),
                Alert.status.in_(OPEN_ALERTS),
                Alert.details["document_id"].astext == str(replaces_id),
            )
        )
        is not None
    )


def require_editable(application: Application) -> None:
    if application.status not in EDITABLE_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Application is {application.status.value} and cannot be modified",
        )


def current_documents(
    db: Session, application_id: uuid.UUID, viewer: User | None = None
) -> list[Document]:
    """Current files on the case. The committee's own report is never the institution's to see."""
    query = select(Document).where(Document.application_id == application_id, Document.is_current)
    if viewer is not None and viewer.role == UserRole.INSTITUTION:
        query = query.where(Document.doc_type != DocumentType.EVC_REPORT)
    return list(db.scalars(query.order_by(Document.created_at)))


def routing_for(application: Application, viewer: User) -> dict | None:
    """The stored routing record, as the viewer may see it."""
    routing = application.routing
    if routing is None:
        return None
    routing = {**routing, "overridden": bool(routing.get("overridden_by"))}
    if viewer.role == UserRole.INSTITUTION:
        routing.update(overridden_by=None, overridden_by_name=None, override_reason=None)
    return routing


def to_summary(
    application: Application, institution_name: str, doc_count: int, viewer: User
) -> dict:
    held = owner_of(application)
    # The owner's role is public; the person holding the case is not shown to institutions.
    staff_view = viewer.role != UserRole.INSTITUTION
    owner = (
        OwnerOut(role=held.role, user_id=held.user_id, name=held.name)
        if staff_view
        else OwnerOut(role=held.role)
    )
    assignee = (
        AssigneeOut(user_id=held.user_id, name=held.name or "", role=application.assigned_to.role)
        if staff_view and held.user_id is not None and application.assigned_to is not None
        else None
    )
    return {
        "owner": owner,
        "assigned_to": assignee,
        "id": application.id,
        "institution_id": application.institution_id,
        "institution_name": institution_name,
        "application_type": application.application_type,
        "application_type_label": APPLICATION_TYPES[application.application_type].label,
        "academic_year": application.academic_year,
        "workflow_route": application.workflow_route,
        "routing": routing_for(application, viewer),
        "status": application.status,
        "submitted_at": application.submitted_at,
        "created_at": application.created_at,
        "document_count": doc_count,
    }


def build_detail(db: Session, application: Application, viewer: User) -> ApplicationDetail:
    docs = current_documents(db, application.id, viewer)
    counts: dict[DocumentType, int] = {}
    for d in docs:
        counts[d.doc_type] = counts.get(d.doc_type, 0) + 1

    checklist = [
        ChecklistStatus(
            doc_type=item.doc_type,
            label=item.label,
            required=item.required,
            multiple=item.multiple,
            document_count=counts.get(item.doc_type, 0),
            satisfied=not item.required or counts.get(item.doc_type, 0) > 0,
        )
        for item in APPLICATION_TYPES[application.application_type].checklist
    ]
    threshold = get_settings().low_confidence_threshold
    fact_stats = {
        doc_id: (total, low or 0)
        for doc_id, total, low in db.execute(
            select(
                ExtractedFact.document_id,
                func.count(),
                func.count().filter(ExtractedFact.confidence < threshold),
            )
            .where(ExtractedFact.application_id == application.id)
            .group_by(ExtractedFact.document_id)
        )
    }
    documents = []
    for d in docs:
        out = DocumentOut.model_validate(d, from_attributes=True)
        out.fact_count, out.low_confidence_count = fact_stats.get(d.id, (0, 0))
        documents.append(out)

    institution = db.get(Institution, application.institution_id)
    return ApplicationDetail(
        **to_summary(
            application,
            institution.name,
            sum(d.doc_type != DocumentType.EVC_REPORT for d in docs),
            viewer,
        ),
        declared=DeclaredValues(**application.declared),
        documents=documents,
        checklist=checklist,
        missing_required=[c.doc_type for c in checklist if not c.satisfied],
    )


def sniff_mime(head: bytes) -> str | None:
    return next((mime for magic, mime in MAGIC_BYTES.items() if head.startswith(magic)), None)


def safe_filename(name: str | None) -> str:
    base = PurePath((name or "upload").replace("\\", "/")).name
    base = re.sub(r"[^A-Za-z0-9._ -]", "_", base).strip() or "upload"
    return base[-120:]


def count_pages(data: bytes, mime: str) -> int | None:
    if mime != "application/pdf":
        return 1
    try:
        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            return pdf.page_count
    except Exception:  # corrupt PDFs are caught again (and flagged) by M2 processing
        return None


# --- Endpoints ---------------------------------------------------------------------------


@router.get("/application-types", response_model=list[ApplicationTypeOut])
def list_application_types(_: CurrentUser) -> list[ApplicationTypeOut]:
    return [
        ApplicationTypeOut(
            code=t.code,
            label=t.label,
            description=t.description,
            checklist=[ChecklistItemOut(**vars(i)) for i in t.checklist],
            declares=list(t.declares),
        )
        for t in APPLICATION_TYPES.values()
    ]


@router.post("/applications", response_model=ApplicationDetail, status_code=201)
def create_application(body: ApplicationCreate, user: InstitutionUser, db: DB) -> ApplicationDetail:
    institution = db.get(Institution, user.institution_id)
    declared = body.declared.model_dump(exclude_none=True)
    decision = derive_route(body.application_type, declared, institution.state)
    application = Application(
        institution_id=user.institution_id,
        application_type=body.application_type,
        academic_year=body.academic_year,
        workflow_route=decision.route,
        routing=decision.as_record(),
        declared=declared,
        status=ApplicationStatus.DRAFT,
    )
    db.add(application)
    db.flush()
    record_event(
        db,
        "application_created",
        application_id=application.id,
        actor_id=user.id,
        to_status=ApplicationStatus.DRAFT,
    )
    record_event(
        db,
        "route_assigned",
        application_id=application.id,
        actor_id=user.id,
        route=decision.route.value,
        rule_code=decision.rule_code,
        version=decision.version,
        reason=decision.reason,
        provisional=decision.provisional,
    )
    if declared.get("nsws_id"):  # audited; a failed lookup never blocks the case
        call(
            db,
            "nsws",
            "lookup",
            nsws.lookup,
            application_id=application.id,
            actor_id=user.id,
            nsws_id=declared["nsws_id"],
            institution_id=user.institution_id,
        )
    db.commit()
    return build_detail(db, application, user)


@router.get("/applications", response_model=list[ApplicationSummary])
def list_applications(
    user: CurrentUser, db: DB, state: str | None = None, region: RegionParam = None
) -> list[dict]:
    doc_count = (
        select(func.count(Document.id))
        .where(
            Document.application_id == Application.id,
            Document.is_current,
            Document.doc_type != DocumentType.EVC_REPORT,
        )
        .scalar_subquery()
    )
    query = (
        select(Application, Institution.name, doc_count)
        .join(Institution, Institution.id == Application.institution_id)
        .order_by(Application.created_at.desc())
    )
    if user.role == UserRole.INSTITUTION:
        query = query.where(Application.institution_id == user.institution_id)
    elif user.role in (UserRole.REVIEWER, UserRole.COMPETENT_AUTHORITY):
        query = query.where(Application.status != ApplicationStatus.DRAFT)
    elif user.role == UserRole.COMMITTEE_OFFICER:
        query = query.where(committee_visibility(user))
    if state and user.role != UserRole.INSTITUTION:
        query = query.where(in_state(state))
    if region and user.role != UserRole.INSTITUTION:
        query = query.where(in_region(region))
    return [to_summary(a, name, n, user) for a, name, n in db.execute(query)]


class AgeingBucketOut(BaseModel):
    bucket: str
    count: int


class StateStatsOut(BaseModel):
    state: str
    total: int
    pending: int
    approved: int
    rejected: int
    oldest_pending_days: int | None


class RegionStatsOut(BaseModel):
    code: str
    name: str
    office: str | None
    total: int
    pending: int
    approved: int
    rejected: int
    oldest_pending_days: int | None
    states: list[StateStatsOut]


class AnalyticsOut(BaseModel):
    total_submitted: int
    pending_count: int
    by_stage: dict[str, int]
    by_route: dict[str, int]
    ageing_buckets: list[AgeingBucketOut]
    by_region: list[RegionStatsOut]
    regions_version: int
    regions_provisional: bool
    regions_note: str


def region_stats(
    code: str, name: str, office: str | None, states: list[tuple[str, dict]]
) -> RegionStatsOut:
    rows = [
        StateStatsOut(**st) for _, st in sorted(states, key=lambda kv: (-kv[1]["total"], kv[0]))
    ]
    oldest = [r.oldest_pending_days for r in rows if r.oldest_pending_days is not None]
    totals = {
        k: sum(getattr(r, k) for r in rows) for k in ("total", "pending", "approved", "rejected")
    }
    return RegionStatsOut(
        code=code,
        name=name,
        office=office,
        oldest_pending_days=max(oldest, default=None),
        states=rows,
        **totals,
    )


@router.get("/applications/analytics", response_model=AnalyticsOut)
def get_applications_analytics(
    user: Annotated[
        User,
        Depends(
            require_roles(
                UserRole.REVIEWER,
                UserRole.COMMITTEE_OFFICER,
                UserRole.ADMIN,
                UserRole.COMPETENT_AUTHORITY,
            )
        ),
    ],
    db: DB,
    state: str | None = None,
    region: RegionParam = None,
) -> AnalyticsOut:
    """Submitted applications by stage and route, pending ones by age, and counts by region and
    state. Every region is always listed; unmapped states appear only when there are any."""
    query = (
        select(Application, Institution.state)
        .join(Institution, Institution.id == Application.institution_id)
        .where(Application.status != ApplicationStatus.DRAFT)
    )
    if user.role == UserRole.COMMITTEE_OFFICER:
        # Their numbers describe their own queue, not cases they handled earlier.
        query = query.where(committee_visibility(user), Application.status.in_(COMMITTEE_STAGES))
    if state:
        query = query.where(in_state(state))
    if region:
        query = query.where(in_region(region))
    rows = list(db.execute(query))
    now = datetime.now(UTC)
    by_stage: dict[str, int] = {}
    by_route: dict[str, int] = {}
    buckets = {"0–7 days": 0, "8–15 days": 0, "16–30 days": 0, "30+ days": 0}
    by_state: dict[str, dict] = {}
    decided = {ApplicationStatus.APPROVED, ApplicationStatus.REJECTED, ApplicationStatus.CLOSED}
    pending_count = 0

    for app, state in rows:
        st_val = app.status.value
        rt_val = app.workflow_route.value
        by_stage[st_val] = by_stage.get(st_val, 0) + 1
        by_route[rt_val] = by_route.get(rt_val, 0) + 1

        key = normalise_state(state) or "unspecified"  # the same key as the SQL state filter
        st = by_state.setdefault(
            key,
            {
                "state": state_label(state),
                "total": 0,
                "pending": 0,
                "approved": 0,
                "rejected": 0,
                "oldest_pending_days": None,
            },
        )
        st["total"] += 1

        if app.status == ApplicationStatus.APPROVED:
            st["approved"] += 1
        elif app.status in (ApplicationStatus.REJECTED, ApplicationStatus.CLOSED):
            st["rejected"] += 1
        else:
            st["pending"] += 1

        if app.status not in decided:
            pending_count += 1
            anchor = app.submitted_at or app.created_at
            if anchor.tzinfo is None:
                anchor = anchor.replace(tzinfo=UTC)
            age_days = max(0, (now - anchor).days)
            oldest = st["oldest_pending_days"]
            st["oldest_pending_days"] = age_days if oldest is None else max(oldest, age_days)
            if age_days <= 7:
                buckets["0–7 days"] += 1
            elif age_days <= 15:
                buckets["8–15 days"] += 1
            elif age_days <= 30:
                buckets["16–30 days"] += 1
            else:
                buckets["30+ days"] += 1

    spec = load_regions()
    grouped: dict[str, list[tuple[str, dict]]] = {}
    for label, st in by_state.items():
        grouped.setdefault(region_of(label), []).append((label, st))
    by_region = [
        region_stats(r.code, r.name, r.office, grouped.get(r.code, [])) for r in spec.regions
    ]
    if UNMAPPED in grouped:
        by_region.append(region_stats(UNMAPPED, "Unmapped", None, grouped[UNMAPPED]))

    return AnalyticsOut(
        total_submitted=len(rows),
        pending_count=pending_count,
        by_stage=by_stage,
        by_route=by_route,
        ageing_buckets=[AgeingBucketOut(bucket=k, count=v) for k, v in buckets.items()],
        by_region=by_region,
        regions_version=spec.version,
        regions_provisional=spec.status == "provisional",
        regions_note=spec.note,
    )


@router.get("/applications/{application_id}", response_model=ApplicationDetail)
def get_application(application_id: uuid.UUID, user: CurrentUser, db: DB) -> ApplicationDetail:
    return build_detail(db, load_application(db, application_id, user), user)


@router.post(
    "/applications/{application_id}/documents", response_model=DocumentOut, status_code=201
)
def upload_document(
    application_id: uuid.UUID,
    user: InstitutionUser,
    db: DB,
    file: Annotated[UploadFile, File()],
    doc_type: Annotated[DocumentType | None, Form()] = None,
    replaces_id: Annotated[uuid.UUID | None, Form()] = None,
    undertaking_id: Annotated[uuid.UUID | None, Form()] = None,
) -> Document:
    return _store_upload(
        application_id,
        user,
        db,
        file=file,
        doc_type=doc_type,
        replaces_id=replaces_id,
        undertaking_id=undertaking_id,
        source=None,
    )


def _store_upload(
    application_id: uuid.UUID,
    user: User,
    db: Session,
    *,
    file: UploadFile,
    doc_type: DocumentType | None,
    replaces_id: uuid.UUID | None,
    undertaking_id: uuid.UUID | None,
    source: str | None,
) -> Document:
    """Shared by uploads and DigiLocker fetches. `source` is server-chosen, never the filename."""
    application = load_application(db, application_id, user)
    undertaking: Undertaking | None = None
    if undertaking_id is not None:  # evidence for a condition of approval
        undertaking = db.get(Undertaking, undertaking_id, with_for_update=True)
        if undertaking is None or undertaking.application_id != application.id:
            raise HTTPException(status_code=404, detail="Condition not found")
        if (
            application.status != ApplicationStatus.APPROVED
            or replaces_id is not None
            or undertaking.status != UndertakingStatus.OPEN
        ):
            raise HTTPException(status_code=409, detail="This condition is not awaiting evidence")
        doc_type = doc_type or undertaking.evidence_doc_type
    compliance_update = application.status not in EDITABLE_STATUSES and is_compliance_update(
        db, application, replaces_id
    )
    # An appeal can add new evidence (never a replacement) while it is open.
    appeal_upload = application.status == ApplicationStatus.APPEAL_FILED and replaces_id is None
    if not compliance_update and not appeal_upload and undertaking is None:
        require_editable(application)

    replaced: Document | None = None
    if replaces_id is not None:
        replaced = db.get(Document, replaces_id)
        if replaced is None or replaced.application_id != application.id or not replaced.is_current:
            raise HTTPException(status_code=404, detail="Document to replace not found")
        if doc_type is not None and doc_type != replaced.doc_type:
            raise HTTPException(
                status_code=422,
                detail=f"A replacement must be the same type ({replaced.doc_type.value})",
            )
        doc_type = replaced.doc_type
    if doc_type is None:
        raise HTTPException(status_code=422, detail="doc_type is required")

    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds 25 MB limit")
    mime = sniff_mime(data[:16])
    if mime is None:
        raise HTTPException(status_code=415, detail="Only PDF, PNG and JPEG files are accepted")

    sha256 = hashlib.sha256(data).hexdigest()
    duplicate = db.scalar(
        select(Document).where(
            Document.application_id == application.id,
            Document.sha256 == sha256,
            Document.is_current,
        )
    )
    if duplicate is not None:
        raise HTTPException(
            status_code=409,
            detail=f"This file was already uploaded as '{duplicate.filename}'",
        )

    doc_id = uuid.uuid4()
    filename = safe_filename(file.filename)
    folder = f"{application.id}/digilocker" if source == "digilocker" else str(application.id)
    key = f"applications/{folder}/{doc_id}/{filename}"
    get_s3().put_object(
        Bucket=get_settings().s3_bucket,
        Key=key,
        Body=data,
        ContentType=mime,
        Metadata={"sha256": sha256},
    )

    document = Document(
        id=doc_id,
        application_id=application.id,
        institution_id=application.institution_id,
        doc_type=doc_type,
        filename=filename,
        storage_key=key,
        sha256=sha256,
        mime_type=mime,
        page_count=count_pages(data, mime),
        uploaded_by=user.id,
    )
    if replaced is not None:
        replaced.is_current = False
        document.version = replaced.version + 1
        document.supersedes_id = replaced.id
    db.add(document)
    record_event(
        db,
        "compliance_document_updated" if compliance_update else "document_uploaded",
        application_id=application.id,
        actor_id=user.id,
        document_id=str(doc_id),
        doc_type=doc_type.value,
        sha256=sha256,
        replaces_id=str(replaced.id) if replaced else None,
    )
    if undertaking is not None:
        db.flush()
        undertaking.status = UndertakingStatus.SUBMITTED
        undertaking.evidence_document_id = doc_id
        undertaking.submitted_at = datetime.now(UTC)
        record_event(
            db,
            "undertaking_evidence_submitted",
            application_id=application.id,
            actor_id=user.id,
            undertaking_id=str(undertaking.id),
            document_id=str(doc_id),
        )
    db.commit()
    enqueue_processing(document.id)
    return document


class DigiLockerFetch(BaseModel):
    uri: str = Field(min_length=1, max_length=255)
    doc_type: DocumentType


@router.post(
    "/applications/{application_id}/documents/digilocker",
    response_model=DocumentOut,
    status_code=201,
)
def fetch_digilocker_document(
    application_id: uuid.UUID, body: DigiLockerFetch, user: InstitutionUser, db: DB
) -> Document:
    """Mock DigiLocker fetch. The bytes then go through the normal upload path and its checks."""
    application = load_application(db, application_id, user)
    require_editable(application)
    try:
        fetched = call(
            db,
            "digilocker",
            "fetch",
            digilocker.fetch,
            application_id=application.id,
            actor_id=user.id,
            institution_id=application.institution_id,
            raise_on_limit=True,
            uri=body.uri,
        )
    except RateLimited:
        db.commit()  # keeps the refused attempt in the audit log
        raise HTTPException(
            status_code=429,
            detail="Too many requests to the DigiLocker mock; try again in a minute.",
        ) from None
    if fetched is None:
        db.commit()  # keeps the failed attempt in the audit log
        raise HTTPException(status_code=502, detail="DigiLocker (mock) did not return a document")
    file = UploadFile(
        file=BytesIO(fetched["data"]),
        filename=f"digilocker_{fetched['issuer']}_{body.doc_type.value}.pdf",
    )
    return _store_upload(
        application_id,
        user,
        db,
        file=file,
        doc_type=body.doc_type,
        replaces_id=None,
        undertaking_id=None,
        source="digilocker",
    )


@router.delete("/applications/{application_id}/documents/{document_id}", status_code=204)
def delete_document(
    application_id: uuid.UUID, document_id: uuid.UUID, user: InstitutionUser, db: DB
) -> None:
    application = load_application(db, application_id, user)
    # After submission documents are evidence: replace them (keeps history), don't delete.
    if application.status != ApplicationStatus.DRAFT:
        raise HTTPException(status_code=409, detail="Documents can only be deleted from drafts")
    document = db.get(Document, document_id)
    if document is None or document.application_id != application.id:
        raise HTTPException(status_code=404, detail="Document not found")
    get_s3().delete_object(Bucket=get_settings().s3_bucket, Key=document.storage_key)
    db.execute(delete(ExtractedFact).where(ExtractedFact.document_id == document.id))
    db.delete(document)
    record_event(
        db,
        "document_deleted",
        application_id=application.id,
        actor_id=user.id,
        document_id=str(document_id),
    )
    db.commit()


@router.post("/applications/{application_id}/submit", response_model=ApplicationDetail)
def submit_application(
    application_id: uuid.UUID, user: InstitutionUser, db: DB
) -> ApplicationDetail:
    application = load_application(db, application_id, user)
    require_editable(application)
    # Missing documents don't block submission: completeness becomes a reviewable finding.
    previous = application.status
    resubmission = previous == ApplicationStatus.CLARIFICATION_REQUESTED
    application.status = ApplicationStatus.SUBMITTED
    now = datetime.now(UTC)
    if resubmission:
        asked_by = (application.clarification or {}).get("requested_by")
        application.clarification = None
    else:
        application.submitted_at = now
    record_event(
        db,
        "application_resubmitted" if resubmission else "application_submitted",
        application_id=application.id,
        actor_id=user.id,
        from_status=previous,
        to_status=ApplicationStatus.SUBMITTED,
    )
    if resubmission:
        producers.resubmitted(db, application, asked_by, now)
    else:
        producers.submitted(db, application, now)
        fees.raise_fee_due(db, application, user.id)  # first submission only
    db.commit()
    # Starts the case workflow, or resumes it where it waits for the institution.
    send_event(application.id, {"type": "resubmitted"} if resubmission else None)
    db.refresh(application)  # the workflow may already have run (eager mode in tests)
    return build_detail(db, application, user)
