"""EVC visit panels: the expert registry, planning a panel for a case, and confirming it.

Planning has no side effects. Only a confirmed panel books the visit, through the milestone
recorder so the same checks apply, and tells the experts. A person confirms every panel; the
solver only suggests one. An institution gets a 404 on every planning route.
"""

import uuid
from dataclasses import asdict
from datetime import UTC, date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.api.applications import load_application, require_case_actor
from app.api.milestones import MAX_NOTES, MAX_PANEL, record_step
from app.audit import record_event
from app.auth import CurrentUser, require_roles
from app.db import get_db
from app.milestones import stage_milestones
from app.models import Application, EvcPanel, EvcPanelMember, Expert, Institution, User
from app.models.enums import ApplicationStatus, MilestoneStatus, UserRole
from app.monitoring.tasks import request_scan
from app.notifications import producers
from app.panels import (
    Infeasible,
    Suggestion,
    active_rules,
    build_candidates,
    month_loads,
    suggest,
    validate,
)
from app.regions import UNMAPPED, region_of

router = APIRouter(tags=["panels"])

DB = Annotated[Session, Depends(get_db)]
Admin = Annotated[User, Depends(require_roles(UserRole.ADMIN))]
ExpertReader = Annotated[User, Depends(require_roles(UserRole.COMMITTEE_OFFICER, UserRole.ADMIN))]
PLANNERS = frozenset({UserRole.REVIEWER, UserRole.COMMITTEE_OFFICER, UserRole.ADMIN})
MAX_EXPERT_TEXT = 255


def planner(user: CurrentUser) -> User:
    """Staff only. An institution gets the same 404 it gets for any case it can't see."""
    if user.role not in PLANNERS:
        raise HTTPException(status_code=404, detail="Application not found")
    return user


Planner = Annotated[User, Depends(planner)]


# --- Experts ------------------------------------------------------------------------------


class BlockedIn(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    from_: date = Field(alias="from")
    to: date
    reason: str = Field(default="", max_length=200)


class ExpertIn(BaseModel):
    """Every field is optional so the same body serves PATCH; POST requires the three basics."""

    name: str | None = Field(default=None, min_length=2, max_length=120)
    email: str | None = Field(
        default=None,
        min_length=5,
        max_length=MAX_EXPERT_TEXT,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
    )
    home_state: str | None = Field(default=None, min_length=2, max_length=64)
    disciplines: list[str] | None = Field(default=None, max_length=10)
    affiliation_institution_id: uuid.UUID | None = None
    coi_institution_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)
    coi_names: list[str] | None = Field(default=None, max_length=50)
    blocked: list[BlockedIn] | None = Field(default=None, max_length=100)
    is_active: bool | None = None


class ExpertOut(BaseModel):
    id: uuid.UUID
    name: str
    email: str
    home_state: str
    region: str
    disciplines: list[str]
    affiliation_institution_id: uuid.UUID | None
    coi_institution_ids: list[str]
    coi_names: list[str]
    blocked: list[dict[str, Any]]
    is_active: bool
    load_this_month: int


def _expert_out(expert: Expert, loads: dict[uuid.UUID, int]) -> ExpertOut:
    return ExpertOut(
        id=expert.id,
        name=expert.name,
        email=expert.email,
        home_state=expert.home_state,
        region=region_of(expert.home_state),
        disciplines=expert.disciplines,
        affiliation_institution_id=expert.affiliation_institution_id,
        coi_institution_ids=expert.coi_institution_ids,
        coi_names=expert.coi_names,
        blocked=expert.blocked,
        is_active=expert.is_active,
        load_this_month=loads.get(expert.id, 0),
    )


def _today() -> date:
    return datetime.now(UTC).date()


def _apply_expert(db: Session, expert: Expert, data: dict[str, Any]) -> None:
    """Validates and writes the fields given in `data` (already JSON-shaped)."""
    rules = active_rules()
    if "email" in data:
        email = data["email"].strip().lower()
        clash = db.scalar(select(Expert.id).where(Expert.email == email, Expert.id != expert.id))
        if clash is not None:
            raise HTTPException(status_code=409, detail="An expert with this email already exists")
        expert.email = email
    if "home_state" in data:
        if region_of(data["home_state"]) == UNMAPPED:
            raise HTTPException(
                status_code=422, detail="Home state must be a state in an AICTE region"
            )
        expert.home_state = data["home_state"]
    if "disciplines" in data:
        unknown = sorted(set(data["disciplines"]) - set(rules.disciplines))
        if unknown:
            raise HTTPException(
                status_code=422, detail=f"Unknown disciplines: {', '.join(unknown)}"
            )
        expert.disciplines = data["disciplines"]
    if "affiliation_institution_id" in data:
        affiliation = data["affiliation_institution_id"]
        if affiliation is not None and db.get(Institution, uuid.UUID(affiliation)) is None:
            raise HTTPException(status_code=422, detail="Affiliation is not an institution")
        expert.affiliation_institution_id = uuid.UUID(affiliation) if affiliation else None
    for field in ("name", "is_active", "coi_institution_ids", "coi_names", "blocked"):
        if field in data:
            setattr(expert, field, data[field])
    for b in expert.blocked:
        if date.fromisoformat(b["to"]) < date.fromisoformat(b["from"]):
            raise HTTPException(status_code=422, detail="A blocked range must end after it starts")


def _expert_data(body: ExpertIn) -> dict[str, Any]:
    raw = body.model_dump(exclude_unset=True, mode="json", by_alias=True)
    if "coi_institution_ids" in raw:
        raw["coi_institution_ids"] = [str(i) for i in raw["coi_institution_ids"]]
    return raw


@router.get("/experts", response_model=list[ExpertOut])
def list_experts(
    user: ExpertReader,
    db: DB,
    q: str | None = None,
    region: str | None = None,
    active: bool | None = None,
) -> list[ExpertOut]:
    loads = month_loads(db, _today())
    out = []
    for expert in db.scalars(select(Expert).order_by(Expert.name, Expert.email)):
        if q and q.lower() not in f"{expert.name} {expert.email}".lower():
            continue
        if region and region_of(expert.home_state) != region:
            continue
        if active is not None and expert.is_active != active:
            continue
        out.append(_expert_out(expert, loads))
    return out


@router.post("/experts", status_code=201, response_model=ExpertOut)
def create_expert(body: ExpertIn, user: Admin, db: DB) -> ExpertOut:
    missing = [f for f in ("name", "email", "home_state") if getattr(body, f) is None]
    if missing:
        raise HTTPException(status_code=422, detail=f"Required: {', '.join(missing)}")
    data = _expert_data(body)
    # Validated before it joins the session, so the email check can't see the expert itself.
    expert = Expert(
        id=uuid.uuid4(),
        disciplines=[],
        coi_institution_ids=[],
        coi_names=[],
        blocked=[],
        is_active=True,
    )
    _apply_expert(db, expert, data)
    db.add(expert)
    db.flush()
    record_event(db, "expert_created", actor_id=user.id, expert_id=str(expert.id), changes=data)
    db.commit()
    return _expert_out(expert, {})


@router.patch("/experts/{expert_id}", response_model=ExpertOut)
def update_expert(expert_id: uuid.UUID, body: ExpertIn, user: Admin, db: DB) -> ExpertOut:
    expert = db.get(Expert, expert_id)
    if expert is None:
        raise HTTPException(status_code=404, detail="Expert not found")
    data = _expert_data(body)
    _apply_expert(db, expert, data)
    record_event(db, "expert_updated", actor_id=user.id, expert_id=str(expert.id), changes=data)
    db.commit()
    return _expert_out(expert, month_loads(db, _today()))


# --- Planning -----------------------------------------------------------------------------


class PlanIn(BaseModel):
    visit_date: date
    keep: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_PANEL)
    exclude: list[uuid.UUID] = Field(default_factory=list, max_length=200)


class ConfirmIn(BaseModel):
    visit_date: date
    expert_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_PANEL)
    notes: str | None = Field(default=None, max_length=MAX_NOTES)


class DropIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


def _planning_stage(application: Application, user: User) -> None:
    if application.status != ApplicationStatus.EVC_REVIEW:
        if user.role == UserRole.COMMITTEE_OFFICER:  # same answer as the milestone recorder
            raise HTTPException(
                status_code=403,
                detail="Committee officers plan panels only at the expert visit stage",
            )
        raise HTTPException(status_code=409, detail="Panels are planned in the EVC review stage")


def _plan_out(rules, visit_date: date, result: Suggestion | Infeasible) -> dict[str, Any]:
    out: dict[str, Any] = {
        "visit_date": visit_date.isoformat(),
        "rules": {"version": rules.version, "status": rules.status, "norm_note": rules.norm_note},
    }
    if isinstance(result, Infeasible):
        return out | {"suggestion": None, "infeasible": asdict(result)}
    return out | {"suggestion": asdict(result), "infeasible": None}


def _current_panel(db: Session, application_id: uuid.UUID) -> EvcPanel | None:
    return db.scalar(
        select(EvcPanel)
        .where(EvcPanel.application_id == application_id, EvcPanel.status == "confirmed")
        .order_by(EvcPanel.round.desc())
    )


@router.post("/applications/{application_id}/panel/suggest")
def suggest_panel(application_id: uuid.UUID, body: PlanIn, user: Planner, db: DB) -> dict:
    application = load_application(db, application_id, user)
    _planning_stage(application, user)
    rules = active_rules()
    case, cands = build_candidates(db, application, body.visit_date, rules)
    result = suggest(
        cands,
        case,
        rules,
        keep=[str(i) for i in body.keep],
        exclude=[str(i) for i in body.exclude],
    )
    return _plan_out(rules, body.visit_date, result)


def _confirm(
    db: Session, application: Application, user: User, body: ConfirmIn
) -> tuple[EvcPanel, list[str]]:
    # Serialise with other recordings, advances and claims on this case, as the milestone does.
    db.execute(select(Application.id).where(Application.id == application.id).with_for_update())
    db.refresh(application)
    _planning_stage(application, user)
    ids = [str(i) for i in body.expert_ids]
    # Lock the chosen experts (in id order) so concurrent confirms can't both pass the load limit.
    db.scalars(
        select(Expert).where(Expert.id.in_(body.expert_ids)).order_by(Expert.id).with_for_update()
    ).all()
    rules = active_rules()
    case, cands = build_candidates(db, application, body.visit_date, rules)
    problems = validate(cands, case, rules, ids)
    if problems:
        raise HTTPException(status_code=422, detail={"violations": problems})
    plan = suggest(cands, case, rules)
    suggested = {m["id"] for m in plan.members} if isinstance(plan, Suggestion) else set()
    swapped = [i for i in ids if i not in suggested]
    previous = db.scalar(
        select(func.max(EvcPanel.round)).where(EvcPanel.application_id == application.id)
    )
    db.execute(
        update(EvcPanel)
        .where(EvcPanel.application_id == application.id, EvcPanel.status == "confirmed")
        .values(status="superseded")
    )
    panel = EvcPanel(
        application_id=application.id,
        round=(previous or 0) + 1,
        visit_date=body.visit_date,
        status="confirmed",
        rules_version=rules.version,
        suggestion={
            "plan": asdict(plan) if isinstance(plan, Suggestion) else None,
            "swapped": swapped,
        },
        confirmed_by=user.id,
        confirmed_at=datetime.now(UTC),
    )
    db.add(panel)
    db.flush()
    experts = {
        str(e.id): e for e in db.scalars(select(Expert).where(Expert.id.in_(body.expert_ids)))
    }
    for i in ids:
        db.add(EvcPanelMember(panel_id=panel.id, expert_id=uuid.UUID(i), status="active"))
    # The visit is booked here, through the milestone recorder, so its checks still apply.
    record_step(
        db,
        application,
        user,
        "visit_scheduled",
        {
            "visit_date": body.visit_date.isoformat(),
            "panel": [experts[i].name for i in ids],
            "notes": body.notes,
        },
        via_panel=True,
    )
    record_event(
        db,
        "evc_panel_confirmed",
        application_id=application.id,
        actor_id=user.id,
        panel_id=str(panel.id),
        expert_ids=ids,
        visit_date=body.visit_date.isoformat(),
        rules_version=rules.version,
        swapped=swapped,
    )
    for i in ids:
        producers.panel_invited(db, application, experts[i], body.visit_date, panel.id)
    return panel, ids


@router.post("/applications/{application_id}/panel/confirm", status_code=201)
async def confirm_panel(
    application_id: uuid.UUID, body: ConfirmIn, user: Planner, db: DB
) -> dict[str, Any]:
    def work() -> dict[str, Any]:
        application = load_application(db, application_id, user)
        try:
            panel, _ = _confirm(db, application, user, body)
            db.commit()
        except HTTPException:
            db.rollback()
            raise
        request_scan(application.id)  # a booked visit alerts the institution right away
        return _panel_out(db, panel)

    return await run_in_threadpool(work)


@router.post("/applications/{application_id}/panel/members/{expert_id}/drop")
def drop_member(
    application_id: uuid.UUID, expert_id: uuid.UUID, body: DropIn, user: Planner, db: DB
) -> dict:
    application = load_application(db, application_id, user)
    _planning_stage(application, user)
    require_case_actor(application, user)
    # Serialise with confirms and other drops on this case, as _confirm does.
    db.execute(select(Application.id).where(Application.id == application.id).with_for_update())
    db.refresh(application)
    rows = stage_milestones(db, application.id, application.status.value)
    if any(r.kind == "visit_completed" and r.status == MilestoneStatus.DONE for r in rows):
        raise HTTPException(status_code=409, detail="The visit is done, so the panel is fixed")
    panel = _current_panel(db, application.id)
    member = None
    if panel is not None:
        member = db.scalar(
            select(EvcPanelMember).where(
                EvcPanelMember.panel_id == panel.id,
                EvcPanelMember.expert_id == expert_id,
                EvcPanelMember.status == "active",
            )
        )
    if member is None:
        raise HTTPException(status_code=404, detail="Not an active member of the current panel")
    member.status, member.dropped_reason = "dropped", body.reason
    record_event(
        db,
        "evc_panel_member_dropped",
        application_id=application.id,
        actor_id=user.id,
        panel_id=str(panel.id),
        expert_id=str(expert_id),
        reason=body.reason,
    )
    remaining = [
        str(m.expert_id)
        for m in db.scalars(
            select(EvcPanelMember).where(
                EvcPanelMember.panel_id == panel.id, EvcPanelMember.status == "active"
            )
        )
    ]
    rules = active_rules()
    case, cands = build_candidates(db, application, panel.visit_date, rules)
    result = suggest(cands, case, rules, keep=remaining, exclude=[str(expert_id)])
    db.commit()
    return _plan_out(rules, panel.visit_date, result)


def _panel_out(db: Session, panel: EvcPanel) -> dict[str, Any]:
    members = db.execute(
        select(EvcPanelMember, Expert)
        .join(Expert, Expert.id == EvcPanelMember.expert_id)
        .where(EvcPanelMember.panel_id == panel.id)
        .order_by(Expert.name)
    ).all()
    return {
        "id": str(panel.id),
        "round": panel.round,
        "visit_date": panel.visit_date.isoformat(),
        "status": panel.status,
        "rules_version": panel.rules_version,
        "confirmed_at": panel.confirmed_at.isoformat() if panel.confirmed_at else None,
        "swapped": panel.suggestion.get("swapped", []),
        "members": [
            {
                "expert_id": str(e.id),
                "name": e.name,
                "email": e.email,
                "status": m.status,
                "dropped_reason": m.dropped_reason,
            }
            for m, e in members
        ],
    }


@router.get("/applications/{application_id}/panel")
def get_panel(application_id: uuid.UUID, user: Planner, db: DB) -> dict:
    application = load_application(db, application_id, user)
    panel = _current_panel(db, application.id)
    return {"panel": _panel_out(db, panel) if panel is not None else None}
