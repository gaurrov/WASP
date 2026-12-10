"""The public verification portal: no sign-in, read-only, allow-listed fields only.

Anyone can call these endpoints, so they return what is safe to publish and nothing more:
institutions with an approved application (name, AICTE id, city, state, and per approval the
type, programme, year and date), the coarse stage of a case for someone who holds both its
reference and the institution's AICTE id, and approved-institution counts by state. They never
return findings, documents, alerts, declared faculty or intake figures, contact details, users,
reviewers, internal ids, or any case that is not approved (apart from the coarse stage).
Responses are built from the explicit models below, never from a database row.
"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app import public
from app.db import get_db
from app.ratelimit import public_rate_limit

router = APIRouter(prefix="/public", tags=["public"], dependencies=[Depends(public_rate_limit)])
DB = Annotated[Session, Depends(get_db)]
MAX_LIMIT = 50


class PublicApproval(BaseModel):
    application_type: str
    programme: str | None
    academic_year: str
    approved_on: date | None
    with_conditions: bool  # approved subject to conditions; the conditions themselves are not shown


class PublicInstitution(BaseModel):
    name: str
    aicte_id: str
    city: str | None
    state: str | None
    approvals: list[PublicApproval]


class PublicInstitutionPage(BaseModel):
    items: list[PublicInstitution]
    total: int
    limit: int
    offset: int
    disclaimer: str


class PublicInstitutionDetail(BaseModel):
    institution: PublicInstitution
    disclaimer: str


class PublicTrack(BaseModel):
    stage: str
    stage_index: int
    stages: list[str]
    last_updated: date
    disclaimer: str


class StateCount(BaseModel):
    state: str
    institutions: int


class PublicStats(BaseModel):
    approved_institutions: int
    by_state: list[StateCount]
    disclaimer: str


def _institution(row: public.PublicInstitutionRow) -> PublicInstitution:
    return PublicInstitution(
        name=row.name,
        aicte_id=row.aicte_id,
        city=row.city,
        state=row.state,
        approvals=[
            PublicApproval(
                application_type=a.application_type,
                programme=a.programme,
                academic_year=a.academic_year,
                approved_on=a.approved_on,
                with_conditions=a.with_conditions,
            )
            for a in row.approvals
        ],
    )


@router.get("/institutions", response_model=PublicInstitutionPage)
def list_institutions(
    db: DB,
    q: Annotated[str | None, Query(max_length=100)] = None,
    state: Annotated[str | None, Query(max_length=64)] = None,
    academic_year: Annotated[str | None, Query(max_length=16)] = None,
    limit: Annotated[int, Query(ge=1)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PublicInstitutionPage:
    limit = min(limit, MAX_LIMIT)
    rows, total = public.search_institutions(db, q, state, academic_year, limit, offset)
    return PublicInstitutionPage(
        items=[_institution(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
        disclaimer=public.DISCLAIMER,
    )


@router.get("/institutions/{aicte_id}", response_model=PublicInstitutionDetail)
def get_institution(aicte_id: str, db: DB) -> PublicInstitutionDetail:
    row = public.find_institution(db, aicte_id)
    if row is None:
        # The same answer for an unknown institution and one with nothing approved.
        raise HTTPException(status_code=404, detail="No approved institution has this AICTE ID")
    return PublicInstitutionDetail(institution=_institution(row), disclaimer=public.DISCLAIMER)


@router.get("/track", response_model=PublicTrack)
def track_case(
    response: Response,
    db: DB,
    reference: Annotated[str, Query(min_length=1, max_length=64)],
    aicte_id: Annotated[str, Query(min_length=1, max_length=64)],
) -> PublicTrack:
    response.headers["Cache-Control"] = "no-store"
    tracked = public.track(db, reference, aicte_id)
    if tracked is None:
        raise HTTPException(
            status_code=404,
            detail="No application matches that reference and AICTE ID. Check both and try again.",
            headers={"Cache-Control": "no-store"},
        )
    return PublicTrack(
        stage=public.TRACK_STAGES[tracked.stage_index],
        stage_index=tracked.stage_index,
        stages=public.TRACK_STAGES,
        last_updated=tracked.last_updated,
        disclaimer=public.DISCLAIMER,
    )


@router.get("/stats", response_model=PublicStats)
def stats(response: Response, db: DB) -> PublicStats:
    response.headers["Cache-Control"] = "public, max-age=60"
    by_state = public.approved_by_state(db)
    return PublicStats(
        approved_institutions=sum(n for _, n in by_state),
        by_state=[StateCount(state=s, institutions=n) for s, n in by_state],
        disclaimer=public.DISCLAIMER,
    )
