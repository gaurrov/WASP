"""What the public may learn, and nothing else.

Everything the public portal returns is built here from explicit allow-list fields. The route
handlers never serialise a model row: a field reaches the public only if it is named in the
response models of `app/api/public.py` and copied across in this file. Public code only reads;
it can't change an application.
"""

import uuid
from datetime import date, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.checklists import APPLICATION_TYPES
from app.models import Application, Institution
from app.models.enums import ApplicationStatus

DISCLAIMER = "Demonstration data from WASP. This is not an official AICTE record."
NO_STATE = "State not stated"

# The coarse steps an applicant sees. Outcomes are not part of them: a decided case reads
# "Decided" whether it was approved or rejected (an approval is public on the institution's page).
TRACK_STAGES = ["Received", "Under scrutiny", "With the committee", "Awaiting decision", "Decided"]
STATUS_STAGE = {
    ApplicationStatus.SUBMITTED: 0,
    ApplicationStatus.PROCESSING: 0,
    ApplicationStatus.NEEDS_REVIEW: 1,
    ApplicationStatus.CLARIFICATION_REQUESTED: 1,
    ApplicationStatus.EVC_REVIEW: 2,
    ApplicationStatus.SAC_SHC_REVIEW: 2,
    ApplicationStatus.READY_FOR_DECISION: 3,
    ApplicationStatus.APPROVED: 4,
    ApplicationStatus.REJECTED: 4,
    ApplicationStatus.APPEAL_FILED: 3,
    ApplicationStatus.CLOSED: 4,
}
TYPE_CODES = {
    "extension_of_approval": "EoA",
    "increase_in_intake": "IiI",
    "new_programme": "NewProg",
    "new_institution": "NewInst",
    "change_of_site": "CoS",
    "merger_of_institutions": "Merger",
    "conversion_to_coed": "CoEd",
    "reduction_in_intake": "RiI",
}


def case_reference(application: Application) -> str:
    """The reference the institution sees on its case file, e.g. EoA/2026-27/2944A6. The same
    format as `caseRef` in the frontend."""
    code = TYPE_CODES.get(application.application_type, application.application_type)
    return f"{code}/{application.academic_year}/{str(application.id)[:6].upper()}"


def _like_escape(text: str) -> str:
    """Make `%`, `_` and the escape character itself literal in a LIKE pattern."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _approval_date(application: Application) -> date | None:
    decided_at = (application.decision or {}).get("decided_at")
    return datetime.fromisoformat(decided_at).date() if decided_at else None


def _approved():
    """Approved by a reviewer's decision: the only cases the public may see."""
    return Application.status == ApplicationStatus.APPROVED


class Approval:
    """One approved application, as the public sees it."""

    def __init__(self, application: Application) -> None:
        self.application_type = APPLICATION_TYPES[application.application_type].label
        programme = (application.declared or {}).get("programme")
        self.programme = programme if isinstance(programme, str) else None
        self.academic_year = application.academic_year
        self.approved_on = _approval_date(application)
        self.with_conditions = bool((application.decision or {}).get("conditions"))


class PublicInstitutionRow:
    def __init__(self, institution: Institution, approvals: list[Approval]) -> None:
        self.name = institution.name
        self.aicte_id = institution.aicte_id
        self.city = institution.city
        self.state = institution.state
        self.approvals = approvals


def _approvals_by_institution(
    db: Session, institution_ids: list[uuid.UUID], academic_year: str | None
) -> dict[uuid.UUID, list[Approval]]:
    query = select(Application).where(_approved(), Application.institution_id.in_(institution_ids))
    if academic_year:
        query = query.where(Application.academic_year == academic_year)
    grouped: dict[uuid.UUID, list[Approval]] = {i: [] for i in institution_ids}
    for application in db.scalars(query.order_by(Application.academic_year.desc())):
        grouped[application.institution_id].append(Approval(application))
    return grouped


def search_institutions(
    db: Session,
    q: str | None,
    state: str | None,
    academic_year: str | None,
    limit: int,
    offset: int,
) -> tuple[list[PublicInstitutionRow], int]:
    """Institutions with at least one approved application, newest approvals first inside each."""
    matching = select(Application.institution_id).where(_approved())
    if academic_year:
        matching = matching.where(Application.academic_year == academic_year)
    query = select(Institution).where(Institution.id.in_(matching))
    if q and q.strip():
        pattern = f"%{_like_escape(q.strip())}%"
        query = query.where(
            or_(
                Institution.name.ilike(pattern, escape="\\"),
                Institution.aicte_id.ilike(pattern, escape="\\"),
            )
        )
    if state:
        query = query.where(func.lower(Institution.state) == state.strip().lower())
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    institutions = list(
        db.scalars(query.order_by(Institution.name, Institution.id).limit(limit).offset(offset))
    )
    grouped = _approvals_by_institution(db, [i.id for i in institutions], academic_year)
    return [PublicInstitutionRow(i, grouped[i.id]) for i in institutions], total


def find_institution(db: Session, aicte_id: str) -> PublicInstitutionRow | None:
    """One institution by AICTE id, only if it has an approval. Otherwise the same as unknown."""
    institution = db.scalar(select(Institution).where(Institution.aicte_id == aicte_id.strip()))
    if institution is None:
        return None
    approvals = _approvals_by_institution(db, [institution.id], None)[institution.id]
    return PublicInstitutionRow(institution, approvals) if approvals else None


def approved_by_state(db: Session) -> list[tuple[str, int]]:
    state = func.coalesce(Institution.state, NO_STATE)
    rows = db.execute(
        select(state, func.count(func.distinct(Institution.id)))
        .join(Application, Application.institution_id == Institution.id)
        .where(_approved())
        .group_by(state)
        .order_by(state)
    )
    return [(name, int(n)) for name, n in rows]


class Tracked:
    def __init__(self, application: Application) -> None:
        self.stage_index = STATUS_STAGE[application.status]
        self.last_updated = application.updated_at.date()


def track(db: Session, reference: str, aicte_id: str) -> Tracked | None:
    """Look a case up by its reference and the institution's AICTE id. A reference that doesn't
    exist, one that belongs to a different institution, and a draft (never received) all return
    None, so the caller can't tell them apart."""
    wanted = reference.strip().upper()
    institution = db.scalar(select(Institution).where(Institution.aicte_id == aicte_id.strip()))
    if institution is None or not wanted:
        return None
    submitted = db.scalars(
        select(Application).where(
            Application.institution_id == institution.id,
            Application.status != ApplicationStatus.DRAFT,
        )
    )
    match = next((a for a in submitted if case_reference(a).upper() == wanted), None)
    return Tracked(match) if match else None
