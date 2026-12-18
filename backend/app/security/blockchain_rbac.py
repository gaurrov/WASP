"""Blockchain-backed Immutable RBAC Ledger.

Every role assignment, revocation, and privileged permission grant is recorded as a
cryptographically linked, HMAC-SHA256 signed block with a Merkle root over its
permission payload. The chain is serialized with a PostgreSQL advisory lock so
concurrent writes cannot fork the ledger.
"""

import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Integer, String, func, select
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.config import get_settings
from app.models.base import Base
from app.models.enums import UserRole

RBAC_GENESIS_HASH = "0" * 64
RBAC_LOCK_CLASS = 26264

# Canonical role -> permission matrix enforced by the Blockchain RBAC verifier.
ROLE_PERMISSIONS: dict[UserRole, list[str]] = {
    UserRole.INSTITUTION: [
        "applications:create",
        "applications:read_own",
        "documents:upload",
        "clarifications:respond",
        "appeals:submit",
        "fees:pay",
    ],
    UserRole.REVIEWER: [
        "applications:read_all",
        "findings:review",
        "clarifications:request",
        "cases:claim",
        "cases:recommend",
    ],
    UserRole.COMMITTEE_OFFICER: [
        "applications:read_all",
        "panels:manage",
        "milestones:manage",
        "stages:advance_or_revert",
    ],
    UserRole.COMPETENT_AUTHORITY: [
        "applications:read_all",
        "cases:decide",
        "orders:esign",
        "appeals:decide",
    ],
    UserRole.ADMIN: [
        "applications:read_all",
        "findings:review",
        "clarifications:request",
        "cases:claim",
        "cases:recommend",
        "routes:override",
        "rules:propose_or_approve",
        "rbac:manage",
        "security:audit",
    ],
}


class RbacBlock(Base):
    """Immutable hash-chained RBAC ledger block."""

    __tablename__ = "rbac_blocks"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    block_index: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    prev_hash: Mapped[str] = mapped_column(String(64))
    merkle_root: Mapped[str] = mapped_column(String(64))
    block_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    signature: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(32))  # GRANT | REVOKE | VERIFY | GENESIS
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    target_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    role: Mapped[str] = mapped_column(String(64))
    permissions: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    reason: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


def compute_merkle_root(items: list[str]) -> str:
    """Compute a binary SHA-256 Merkle root over sorted permission strings."""
    if not items:
        return hashlib.sha256(b"").hexdigest()
    level = [hashlib.sha256(item.encode("utf-8")).hexdigest() for item in sorted(items)]
    while len(level) > 1:
        if len(level) % 2 == 1:
            level.append(level[-1])
        level = [
            hashlib.sha256((level[i] + level[i + 1]).encode("utf-8")).hexdigest()
            for i in range(0, len(level), 2)
        ]
    return level[0]


def _canonical_block(block: RbacBlock) -> str:
    return json.dumps(
        {
            "id": str(block.id),
            "block_index": block.block_index,
            "prev_hash": block.prev_hash,
            "merkle_root": block.merkle_root,
            "action": block.action,
            "actor_id": str(block.actor_id) if block.actor_id else None,
            "target_user_id": str(block.target_user_id) if block.target_user_id else None,
            "role": block.role,
            "permissions": sorted(block.permissions or []),
            "reason": block.reason,
            "created_at": block.created_at.astimezone(UTC).isoformat(timespec="microseconds"),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )


def compute_block_hash(block: RbacBlock) -> str:
    return hashlib.sha256((block.prev_hash + _canonical_block(block)).encode("utf-8")).hexdigest()


def sign_block_hash(block_hash: str) -> str:
    secret = get_settings().jwt_secret.encode("utf-8")
    return hmac.new(secret, block_hash.encode("utf-8"), hashlib.sha256).hexdigest()


def append_rbac_block(
    db: Session,
    *,
    action: str,
    role: UserRole | str,
    target_user_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
    permissions: list[str] | None = None,
    reason: str | None = None,
) -> RbacBlock:
    """Append a signed, hash-chained RBAC block inside the caller's transaction."""
    db.execute(select(func.pg_advisory_xact_lock(RBAC_LOCK_CLASS, 1)))
    tail = db.execute(
        select(RbacBlock.block_index, RbacBlock.block_hash)
        .order_by(RbacBlock.block_index.desc())
        .limit(1)
    ).first()

    role_enum = role if isinstance(role, UserRole) else UserRole(role)
    perms = sorted(permissions if permissions is not None else ROLE_PERMISSIONS.get(role_enum, []))

    block = RbacBlock(
        id=uuid.uuid4(),
        block_index=(tail.block_index + 1) if tail else 0,
        prev_hash=tail.block_hash if tail else RBAC_GENESIS_HASH,
        merkle_root=compute_merkle_root(perms),
        action=action,
        actor_id=actor_id,
        target_user_id=target_user_id,
        role=role_enum.value,
        permissions=perms,
        reason=reason,
        created_at=datetime.now(UTC),
    )
    block.block_hash = compute_block_hash(block)
    block.signature = sign_block_hash(block.block_hash)
    db.add(block)
    return block


def verify_rbac_chain(db: Session) -> dict[str, Any]:
    """Verify every block's prev_hash, Merkle root, SHA-256 block_hash, and HMAC signature."""
    blocks = db.scalars(select(RbacBlock).order_by(RbacBlock.block_index)).all()
    prev = RBAC_GENESIS_HASH
    for idx, block in enumerate(blocks):
        expected_merkle = compute_merkle_root(block.permissions or [])
        expected_hash = compute_block_hash(block)
        expected_sig = sign_block_hash(expected_hash)
        if (
            block.block_index != idx
            or block.prev_hash != prev
            or block.merkle_root != expected_merkle
            or block.block_hash != expected_hash
            or not hmac.compare_digest(block.signature, expected_sig)
        ):
            return {
                "intact": False,
                "checked": idx + 1,
                "head_hash": None,
                "broken_block_index": block.block_index,
                "broken_block_id": str(block.id),
            }
        prev = block.block_hash
    return {
        "intact": True,
        "checked": len(blocks),
        "head_hash": prev if blocks else RBAC_GENESIS_HASH,
        "broken_block_index": None,
    }


def has_permission(role: UserRole, permission: str) -> bool:
    return permission in ROLE_PERMISSIONS.get(role, [])
