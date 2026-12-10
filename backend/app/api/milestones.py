"""Committee stage milestones: read them, and record the next one in order.

The set of milestones per stage comes from app/stages.yaml (see app/milestones.py), so this module
knows only the kinds of input (schedule, occurred, report, recommendation), not particular stages.
A recommendation is advisory: recording one never changes the application's status; a person
still advances the stage, and the competent authority still decides.
"""

import hashlib
import uuid
from datetime import UTC, date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app.api.applications import (
    MAX_UPLOAD_BYTES,
    count_pages,
    load_application,
    require_case_actor,
    safe_filename,
    sniff_mime,
)
from app.audit import record_event
from app.auth import CurrentUser, require_roles
from app.config import get_settings
from app.db import get_db
from app.milestones import (
    MilestoneDef,
    StageTemplate,
    day_end,
    due_after,
    ensure_stage_milestones,
    stage_milestones,
    template_for,
)
from app.models import Application, CaseMilestone, Document, User
from app.models.enums import (
    DocumentType,
    MilestoneStatus,
    ProcessingStatus,
    Recommendation,
    UserRole,
)
from app.monitoring.tasks import request_scan
from app.notifications import producers
from app.queues import COMMITTEE_STAGES
from app.storage import get_s3
from app.workflow import runner

router = APIRouter(tags=["milestones"])

DB = Annotated[Session, Depends(get_db)]
StageActor = Annotated[
    User, Depends(require_roles(UserRole.REVIEWER, UserRole.COMMITTEE_OFFICER, UserRole.ADMIN))
]
MAX_PANEL = 10
MAX_NAME = 120
MAX_NOTES = 2000
MIN_RATIONALE = 20
MAX_RATIONALE = 4000
# What an institution may learn: that a step is done, and the date and size of a scheduled visit.
INSTITUTION_VISIBLE_INPUTS = frozenset({"schedule"})


class MilestoneOut(BaseModel):
    id: uuid.UUID
    stage: str
    kind: str
    label: str
    input: str
    status: MilestoneStatus
    round: int
    current: bool  # in the stage's latest round
    due_at: datetime | None
    completed_at: datetime | None
    completed_by: str | None
    # Staff see everything recorded; institutions get `date` and `panel_size` of a schedule only.
    data: dict[str, Any]


class MilestonesOut(BaseModel):
    stage: str | None
    round: int | None
    template_version: int | None
    items: list[MilestoneOut]
    missing: list[str]
    complete: bool
    next_kind: str | None  # the milestone that can be recorded now, for staff


# --- Reading ------------------------------------------------------------------------------


def _definition(template: StageTemplate | None, kind: str) -> MilestoneDef | None:
    return template.get(kind) if template else None


def _visible_data(row: CaseMilestone, definition: MilestoneDef | None, institution: bool) -> dict:
    if not institution:
        return row.data
    if row.status != MilestoneStatus.DONE or not definition:
        return {}
    if definition.input not in INSTITUTION_VISIBLE_INPUTS:
        return {}
    return {"date": row.data.get("date"), "panel_size": len(row.data.get("panel", []))}


def _view(db: Session, application: Application, user: User) -> MilestonesOut:
    institution = user.role == UserRole.INSTITUTION
    stage = application.status.value
    template = template_for(stage)
    rows = list(
        db.scalars(
            select(CaseMilestone)
            .where(
                CaseMilestone.application_id == application.id,
                CaseMilestone.status != MilestoneStatus.VOIDED,
            )
            .order_by(CaseMilestone.created_at, CaseMilestone.stage, CaseMilestone.position)
        )
    )
    latest: dict[str, int] = {}
    for r in rows:
        latest[r.stage] = max(latest.get(r.stage, 0), r.round)
    names = {u.id: u.full_name for u in db.scalars(select(User))}
    items = []
    for r in rows:
        definition = _definition(template_for(r.stage), r.kind)
        if definition is None:
            continue
        items.append(
            MilestoneOut(
                id=r.id,
                stage=r.stage,
                kind=r.kind,
                label=definition.label,
                input=definition.input,
                status=r.status,
                round=r.round,
                current=r.round == latest[r.stage],
                due_at=None if institution else r.due_at,
                completed_at=r.completed_at,
                completed_by=None if institution else names.get(r.completed_by),
                data=_visible_data(r, definition, institution),
            )
        )
    current = [i for i in items if i.stage == stage and i.current]
    pending = [i for i in current if i.status == MilestoneStatus.PENDING]
    in_stage = template is not None and stage in {s.value for s in COMMITTEE_STAGES}
    if in_stage:
        complete = bool(current) and not pending
    else:
        # Read-only history after the case has left the stage: complete when nothing is pending.
        latest_items = [i for i in items if i.current]
        complete = bool(latest_items) and all(
            i.status == MilestoneStatus.DONE for i in latest_items
        )
    return MilestonesOut(
        stage=stage if in_stage else None,
        round=latest.get(stage) if in_stage else None,
        template_version=template.version if in_stage and template else None,
        items=items,
        missing=[] if institution else [i.label for i in pending],
        complete=complete,
        next_kind=None if institution or not pending else pending[0].kind,
    )


@router.get("/applications/{application_id}/milestones", response_model=MilestonesOut)
def list_milestones(application_id: uuid.UUID, user: CurrentUser, db: DB) -> MilestonesOut:
    application = load_application(db, application_id, user)
    if user.role != UserRole.INSTITUTION and application.status in COMMITTEE_STAGES:
        try:  # a case that was in the stage before milestones existed gets its set here
            if ensure_stage_milestones(db, application, actor_id=user.id):
                db.commit()
        except IntegrityError:
            db.rollback()  # someone else created it in the same instant
            application = load_application(db, application_id, user)
    return _view(db, application, user)


# --- Recording ----------------------------------------------------------------------------


def _text(payload: dict[str, Any], key: str, limit: int, required: bool = False) -> str | None:
    value = payload.get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise HTTPException(
                status_code=422, detail=f"{key.replace('_', ' ').capitalize()} is required"
            )
        return None
    if not isinstance(value, str) or len(value.strip()) > limit:
        raise HTTPException(
            status_code=422, detail=f"{key.capitalize()} must be text of up to {limit} characters"
        )
    return value.strip()


def _date(payload: dict[str, Any], field: str) -> date:
    raw = payload.get(field)
    try:
        return date.fromisoformat(str(raw))
    except ValueError:
        raise HTTPException(
            status_code=422, detail=f"{field} is required, as a date like 2026-12-20"
        ) from None


def parse_schedule(definition: MilestoneDef, payload: dict[str, Any]) -> dict[str, Any]:
    day = _date(payload, definition.date_field or "date")
    if day < datetime.now(UTC).date():
        raise HTTPException(status_code=422, detail="Choose today or a later date, not a past one")
    panel = payload.get("panel")
    if not isinstance(panel, list) or not 1 <= len(panel) <= MAX_PANEL:
        raise HTTPException(status_code=422, detail=f"Name between 1 and {MAX_PANEL} panel members")
    names = []
    for n in panel:
        if not isinstance(n, str) or not n.strip() or len(n.strip()) > MAX_NAME:
            raise HTTPException(status_code=422, detail="Each panel member needs a name")
        names.append(n.strip())
    return {"date": day.isoformat(), "panel": names, "notes": _text(payload, "notes", MAX_NOTES)}


def parse_occurred(
    definition: MilestoneDef,
    payload: dict[str, Any],
    scheduled: tuple[str, date] | None = None,
) -> dict[str, Any]:
    """A visit or hearing that took place: not in the future, and not before the day it was booked
    for (the record must not contradict the schedule; move the booking first if it changed)."""
    day = _date(payload, definition.date_field or "date")
    if day > datetime.now(UTC).date():
        raise HTTPException(status_code=422, detail="This can't be recorded for a future date")
    if scheduled is not None and day < scheduled[1]:
        raise HTTPException(
            status_code=422,
            detail=(
                f"{scheduled[0]} is booked for {scheduled[1]:%d %b %Y}, so it can't be recorded "
                f"as done on {day:%d %b %Y}. If the date changed, reschedule it first."
            ),
        )
    return {"date": day.isoformat(), "notes": _text(payload, "notes", MAX_NOTES)}


def parse_recommendation(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        value = Recommendation(payload.get("value"))
    except ValueError:
        options = ", ".join(r.value for r in Recommendation)
        raise HTTPException(status_code=422, detail=f"value must be one of: {options}") from None
    rationale = _text(payload, "rationale", MAX_RATIONALE, required=True) or ""
    if len(rationale) < MIN_RATIONALE:
        raise HTTPException(
            status_code=422, detail=f"Give a rationale of at least {MIN_RATIONALE} characters"
        )
    return {"value": value.value, "rationale": rationale}


def store_report(
    db: Session, application: Application, user: User, file: UploadFile, replaces: Document | None
) -> Document:
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds 25 MB limit")
    if sniff_mime(data[:16]) != "application/pdf":
        raise HTTPException(status_code=415, detail="The visit report must be a PDF")
    doc_id = uuid.uuid4()
    filename = safe_filename(file.filename)
    key = f"applications/{application.id}/{doc_id}/{filename}"
    get_s3().put_object(
        Bucket=get_settings().s3_bucket,
        Key=key,
        Body=data,
        ContentType="application/pdf",
    )
    document = Document(
        id=doc_id,
        application_id=application.id,
        institution_id=application.institution_id,
        doc_type=DocumentType.EVC_REPORT,
        filename=filename,
        storage_key=key,
        sha256=hashlib.sha256(data).hexdigest(),
        mime_type="application/pdf",
        page_count=count_pages(data, "application/pdf"),
        uploaded_by=user.id,
        # Nothing is extracted from a committee report, so it never waits for the reader.
        processing_status=ProcessingStatus.DONE,
        processed_at=datetime.now(UTC),
    )
    if replaces is not None:
        replaces.is_current = False
        document.version = replaces.version + 1
        document.supersedes_id = replaces.id
    db.add(document)
    return document


async def read_payload(request: Request) -> dict[str, Any]:
    """JSON for most milestones, multipart for the report."""
    if request.headers.get("content-type", "").startswith("multipart/"):
        form = await request.form()
        return dict(form)
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(status_code=422, detail="The request body must be JSON") from None
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="The request body must be a JSON object")
    return body


def record_step(
    db: Session,
    application: Application,
    user: User,
    kind: str,
    payload: dict[str, Any],
    via_panel: bool = False,
) -> CaseMilestone:
    # Serialise with other recordings, advances and claims on this case.
    db.execute(select(Application.id).where(Application.id == application.id).with_for_update())
    db.refresh(application)
    stage = application.status.value
    template = template_for(stage)
    if user.role == UserRole.COMMITTEE_OFFICER and application.status not in COMMITTEE_STAGES:
        raise HTTPException(
            status_code=403, detail="Committee officers can only act on a committee stage"
        )
    if template is None or application.status not in COMMITTEE_STAGES:
        raise HTTPException(status_code=409, detail="This case isn't at a stage with milestones")
    if runner.status(application.id).waiting_for != "reviewer":
        raise HTTPException(status_code=409, detail="This application is not awaiting review")
    require_case_actor(application, user)
    definition = template.get(kind)
    if definition is None:
        raise HTTPException(status_code=404, detail=f"This stage has no '{kind}' milestone")

    ensure_stage_milestones(db, application, actor_id=user.id)
    rows = stage_milestones(db, application.id, stage)
    row = next(r for r in rows if r.kind == kind)
    earlier = [r for r in rows if r.position < row.position and r.status != MilestoneStatus.DONE]
    if earlier:
        first = template.get(earlier[0].kind)
        raise HTTPException(
            status_code=409,
            detail=(
                f"Record '{first.label if first else earlier[0].kind}' first: "
                "milestones go in order"
            ),
        )
    later_done = any(r.position > row.position and r.status == MilestoneStatus.DONE for r in rows)
    if row.status == MilestoneStatus.DONE and (
        definition.input not in ("schedule", "report") or later_done
    ):
        raise HTTPException(status_code=409, detail=f"'{definition.label}' is already recorded")

    now = datetime.now(UTC)
    previous = dict(row.data)
    replacing = row.status == MilestoneStatus.DONE
    match definition.input:
        case "schedule":
            # A visit is booked only through a confirmed panel, so the hard rules can't be skipped.
            if kind == "visit_scheduled" and not via_panel:
                raise HTTPException(status_code=409, detail="Book the visit by confirming a panel")
            data = parse_schedule(definition, payload)
        case "occurred":
            data = parse_occurred(definition, payload, _booked(rows, template, row))
        case "recommendation":
            data = parse_recommendation(payload)
        case _:  # report
            upload = payload.get("file")
            if not isinstance(upload, UploadFile):
                raise HTTPException(status_code=422, detail="Attach the visit report as a PDF file")
            old = db.get(Document, uuid.UUID(previous["document_id"])) if replacing else None
            document = store_report(db, application, user, upload, old)
            data = {
                "document_id": str(document.id),
                "filename": document.filename,
                "notes": _text(payload, "notes", MAX_NOTES),
            }

    row.data, row.status = data, MilestoneStatus.DONE
    row.completed_at, row.completed_by = now, user.id
    _set_dependent_due_dates(rows, template, row, data, now)
    event = "milestone_completed"
    extra: dict[str, Any] = {}
    if replacing:
        event = (
            "milestone_rescheduled"
            if definition.input == "schedule"
            else "milestone_report_replaced"
        )
        extra = {"previous": previous}
    record_event(
        db,
        event,
        application_id=application.id,
        actor_id=user.id,
        stage=stage,
        round=row.round,
        kind=kind,
        label=definition.label,
        recorded=data,
        **extra,
    )
    producers.milestone_recorded(
        db, application, user, definition.label, str(row.id) + now.isoformat(), replacing
    )
    return row


def _booked(
    rows: list[CaseMilestone], template: StageTemplate, row: CaseMilestone
) -> tuple[str, date] | None:
    """The label and date of the booking this milestone happens on (its `on_date_of` schedule)."""
    definition = template.get(row.kind)
    if definition is None or definition.due is None or not definition.due.on_date_of:
        return None
    booking = next((r for r in rows if r.kind == definition.due.on_date_of), None)
    booked = template.get(definition.due.on_date_of)
    if booking is None or booked is None or booking.status != MilestoneStatus.DONE:
        return None
    return booked.label, date.fromisoformat(booking.data["date"])


def _set_dependent_due_dates(
    rows: list[CaseMilestone],
    template: StageTemplate,
    done: CaseMilestone,
    data: dict[str, Any],
    now: datetime,
) -> None:
    """Later milestones whose deadline hangs on this one get it now (or a new one on reschedule)."""
    for r in rows:
        d = template.get(r.kind)
        if d is None or d.due is None or r.status == MilestoneStatus.DONE:
            continue
        if d.due.from_event == done.kind and d.due.days_setting:
            r.due_at = due_after(d.due.days_setting, now)
        if d.due.on_date_of == done.kind:
            r.due_at = day_end(date.fromisoformat(data["date"]))


@router.post("/applications/{application_id}/milestones/{kind}", status_code=201)
async def record_milestone(
    application_id: uuid.UUID, kind: str, request: Request, user: StageActor, db: DB
) -> MilestonesOut:
    payload = await read_payload(request)

    def work() -> MilestonesOut:
        application = load_application(db, application_id, user)
        try:
            record_step(db, application, user, kind, payload)
            db.commit()
            request_scan(application.id)  # a booked visit alerts the institution right away
        except HTTPException:
            db.rollback()
            raise
        db.refresh(application)
        return _view(db, application, user)

    return await run_in_threadpool(work)
