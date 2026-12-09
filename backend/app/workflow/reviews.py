import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Application, Finding, ReviewDecision
from app.models.enums import FindingStatus, ReviewOutcome

OPEN = {FindingStatus.FAIL, FindingStatus.NEEDS_REVIEW, FindingStatus.UNABLE_TO_DETERMINE}


def latest_reviews(db: Session, finding_ids: list[uuid.UUID]) -> dict[uuid.UUID, ReviewDecision]:
    latest: dict[uuid.UUID, ReviewDecision] = {}
    for r in db.scalars(
        select(ReviewDecision)
        .where(ReviewDecision.finding_id.in_(finding_ids))
        .order_by(ReviewDecision.created_at)
    ):
        latest[r.finding_id] = r
    return latest


def review_state(db: Session, application: Application) -> tuple[int, int]:
    """(open findings without a review, open findings a reviewer confirmed as deficiencies)."""
    open_findings = list(
        db.scalars(
            select(Finding).where(
                Finding.application_id == application.id,
                Finding.is_current,
                Finding.status.in_(OPEN),
            )
        )
    )
    reviews = latest_reviews(db, [f.id for f in open_findings])
    unreviewed = sum(f.id not in reviews for f in open_findings)
    confirmed = sum(
        f.id in reviews and reviews[f.id].outcome == ReviewOutcome.CONFIRM for f in open_findings
    )
    return unreviewed, confirmed
