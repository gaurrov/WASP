import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin, str_enum
from app.models.enums import DocumentType, Severity, UndertakingStatus


class Undertaking(IdMixin, TimestampMixin, Base):
    """A condition of approval the institution must evidence by a due date.

    Created when the authority approves with conditions. Fulfilment and review never change the
    application's status: the application stays approved.
    """

    __tablename__ = "undertakings"

    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("applications.id"), index=True)
    position: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    text: Mapped[str] = mapped_column(String(2000))
    category: Mapped[str] = mapped_column(String(32))
    severity: Mapped[Severity] = mapped_column(str_enum(Severity))
    evidence_doc_type: Mapped[DocumentType] = mapped_column(str_enum(DocumentType))
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[UndertakingStatus] = mapped_column(
        str_enum(UndertakingStatus),
        default=UndertakingStatus.OPEN,
        server_default="open",
    )
    evidence_document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
