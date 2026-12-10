"""Routing: preview the derived route, list the rules, and let an admin override a route."""

import re
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy.orm import Session

from app.api.applications import ApplicationDetail, build_detail, load_application
from app.audit import record_event
from app.auth import CurrentUser, require_roles
from app.checklists import APPLICATION_TYPES
from app.db import get_db
from app.models import Institution, User
from app.models.enums import ApplicationStatus, UserRole, WorkflowRoute
from app.routing import IN_SCRUTINY, ROUTE_STAGES, derive_route, load_rules

router = APIRouter(tags=["routing"])

DB = Annotated[Session, Depends(get_db)]
Staff = Annotated[User, Depends(require_roles(UserRole.REVIEWER, UserRole.ADMIN))]
Admin = Annotated[User, Depends(require_roles(UserRole.ADMIN))]


class PreviewDeclared(BaseModel):
    """Whatever the form holds so far; blank fields simply cannot satisfy a condition."""

    programme: str | None = Field(default=None, max_length=255)
    sanctioned_intake: int | None = Field(default=None, ge=0, le=10_000)
    faculty_count: int | None = Field(default=None, ge=0, le=10_000)
    accredited: bool | None = None


class PreviewIn(BaseModel):
    application_type: str
    academic_year: str | None = None
    declared: PreviewDeclared = PreviewDeclared()
    state: str | None = Field(default=None, max_length=64)  # staff only; institutions use theirs

    @field_validator("application_type")
    @classmethod
    def known_type(cls, v: str) -> str:
        if v not in APPLICATION_TYPES:
            raise ValueError(f"Unknown application type: {v}")
        return v

    @field_validator("academic_year")
    @classmethod
    def year_format(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return None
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


class PreviewOut(BaseModel):
    route: WorkflowRoute
    stages: list[ApplicationStatus]
    rule_code: str | None
    version: int | None
    reason: str
    provisional: bool
    norm_note: str


class RoutingRuleOut(BaseModel):
    code: str
    version: int
    status: str
    priority: int
    application_type: str
    conditions: list[str]
    states: list[str]
    route: WorkflowRoute
    reason: str
    provisional: bool
    norm_note: str


class RouteOverrideIn(BaseModel):
    route: WorkflowRoute
    reason: str = Field(min_length=5, max_length=2000)


SYMBOLS = {"gte": ">=", "gt": ">", "lte": "<=", "lt": "<", "eq": "="}


def _show(value: float | bool) -> str:
    return str(value).lower() if isinstance(value, bool) else f"{value:g}"


@router.post("/routing/preview", response_model=PreviewOut)
def preview_route(body: PreviewIn, user: CurrentUser, db: DB) -> PreviewOut:
    state = body.state
    if user.institution_id is not None:
        institution = db.get(Institution, user.institution_id)
        state = institution.state if institution else None
    decision = derive_route(
        body.application_type, body.declared.model_dump(exclude_none=True), state
    )
    return PreviewOut(
        route=decision.route,
        stages=decision.stages,
        rule_code=decision.rule_code,
        version=decision.version,
        reason=decision.reason,
        provisional=decision.provisional,
        norm_note=decision.norm_note,
    )


@router.get("/routing/rules", response_model=list[RoutingRuleOut])
def list_routing_rules(_: Staff) -> list[RoutingRuleOut]:
    return [
        RoutingRuleOut(
            code=r.code,
            version=r.version,
            status=r.status,
            priority=r.priority,
            application_type=r.application_type,
            conditions=[f"{c.field} {SYMBOLS[c.op]} {_show(c.value)}" for c in r.conditions],
            states=list(r.states),
            route=r.route,
            reason=r.reason,
            provisional=r.provisional,
            norm_note=r.norm_note,
        )
        for r in sorted(load_rules(), key=lambda r: (r.code, -r.version))
    ]


@router.post("/applications/{application_id}/route", response_model=ApplicationDetail)
def override_route(
    application_id: uuid.UUID, body: RouteOverrideIn, user: Admin, db: DB
) -> ApplicationDetail:
    """Admin only, and only before the case leaves scrutiny."""
    application = load_application(db, application_id, user)
    if application.status not in IN_SCRUTINY:
        raise HTTPException(
            status_code=409,
            detail="The route can only be changed while the case is still in scrutiny",
        )
    if body.route == application.workflow_route:
        raise HTTPException(status_code=409, detail="The application is already on this route")
    if application.status in ROUTE_STAGES[WorkflowRoute.EVC_SAC_SHC] and (
        application.status not in ROUTE_STAGES[body.route]
    ):
        raise HTTPException(
            status_code=409,
            detail=f"The current stage ({application.status.value}) is not on that route",
        )
    previous = application.workflow_route
    application.workflow_route = body.route
    routing = dict(application.routing or {})
    routing.update(
        {
            "reason": routing.get("reason")
            or "Route chosen by applicant (before automatic routing)",
            "overridden_by": str(user.id),
            "overridden_by_name": user.full_name,
            "override_reason": body.reason.strip(),
            "provisional": True,
        }
    )
    application.routing = routing
    record_event(
        db,
        "route_overridden",
        application_id=application.id,
        actor_id=user.id,
        previous_route=previous.value,
        route=body.route.value,
        reason=body.reason.strip(),
    )
    db.commit()
    return build_detail(db, application, user)
