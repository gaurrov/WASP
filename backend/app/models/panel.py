import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin


class Expert(IdMixin, TimestampMixin, Base):
    """A person who can sit on an EVC visit panel. Experts are reference data, not login users."""

    __tablename__ = "experts"

    name: Mapped[str] = mapped_column(String(255))
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    home_state: Mapped[str] = mapped_column(String(64))
    disciplines: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    affiliation_institution_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("institutions.id")
    )
    # Declared conflicts of interest: institution ids, and trust names matched by normalised name.
    coi_institution_ids: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    coi_names: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    # Date ranges the expert can't attend: [{from, to, reason}].
    blocked: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))


class EvcPanel(IdMixin, TimestampMixin, Base):
    """A panel confirmed by a person for one case's visit. Superseded when it is replaced."""

    __tablename__ = "evc_panels"

    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("applications.id"), index=True)
    round: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    visit_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default="confirmed", server_default="confirmed")
    rules_version: Mapped[int] = mapped_column(Integer)
    # The suggestion the panel was confirmed from, with its reasons, and any swaps made.
    suggestion: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    confirmed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EvcPanelMember(IdMixin, TimestampMixin, Base):
    __tablename__ = "evc_panel_members"
    __table_args__ = (UniqueConstraint("panel_id", "expert_id", name="uq_evc_panel_members"),)

    panel_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("evc_panels.id"), index=True)
    expert_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("experts.id"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="active", server_default="active")
    dropped_reason: Mapped[str | None] = mapped_column(String(500))
