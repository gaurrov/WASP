import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin, str_enum
from app.models.enums import MilestoneStatus


class CaseMilestone(IdMixin, TimestampMixin, Base):
    """One step of a committee stage (visit scheduled, report uploaded, ...).

    The set of steps comes from app/stages.yaml and is created when a case enters the stage.
    Each time the case re-enters the stage it gets a new `round`; leaving early voids what was
    still open, and finished rounds stay as history.
    """

    __tablename__ = "case_milestones"
    __table_args__ = (
        UniqueConstraint(
            "application_id",
            "stage",
            "round",
            "kind",
            name="uq_case_milestones_app_stage_round_kind",
        ),
    )

    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("applications.id"), index=True)
    stage: Mapped[str] = mapped_column(String(32))  # an ApplicationStatus value, e.g. "evc_review"
    kind: Mapped[str] = mapped_column(String(64))  # e.g. "visit_scheduled"
    position: Mapped[int] = mapped_column(Integer, server_default=text("0"))  # order in the stage
    status: Mapped[MilestoneStatus] = mapped_column(
        str_enum(MilestoneStatus), default=MilestoneStatus.PENDING, server_default="pending"
    )
    round: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    # What was recorded: dates, panel, notes, the report's document id, the recommendation.
    data: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
