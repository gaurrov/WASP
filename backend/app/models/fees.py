import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, str_enum
from app.models.enums import FeeKind


class FeeEntry(IdMixin, Base):
    """One line of a case's fee ledger. Integer paise, and append-only: a trigger refuses UPDATE
    and DELETE (see the migration). Amounts are illustrative until the fee norms are loaded.
    """

    __tablename__ = "fee_entries"
    __table_args__ = (
        UniqueConstraint("application_id", "seq"),
        UniqueConstraint("application_id", "idempotency_key"),  # NULLs may repeat
        CheckConstraint(
            "amount_paise <> 0 AND (kind = 'adjustment' OR amount_paise > 0)",
            name="ck_fee_entries_amount_sign",
        ),
    )

    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("applications.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    kind: Mapped[FeeKind] = mapped_column(str_enum(FeeKind))
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    reference: Mapped[str | None] = mapped_column(String(64))
    idempotency_key: Mapped[str | None] = mapped_column(String(64))
    schedule_code: Mapped[str | None] = mapped_column(String(32))
    schedule_version: Mapped[int | None] = mapped_column(Integer)
    reason: Mapped[str | None] = mapped_column(Text)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
