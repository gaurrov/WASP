"""Blockchain RBAC ledger inspection, verification, and role governance endpoints."""

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import record_event
from app.auth import require_permission
from app.db import get_db
from app.models import User
from app.models.enums import UserRole
from app.security.blockchain_rbac import (
    ROLE_PERMISSIONS,
    RbacBlock,
    append_rbac_block,
    verify_rbac_chain,
)

router = APIRouter(prefix="/security", tags=["security"])
DB = Annotated[Session, Depends(get_db)]


class RbacBlockOut(BaseModel):
    id: uuid.UUID
    block_index: int
    prev_hash: str
    merkle_root: str
    block_hash: str
    signature: str
    action: str
    actor_id: uuid.UUID | None
    target_user_id: uuid.UUID | None
    role: str
    permissions: list[str]
    reason: str | None
    created_at: datetime


class RbacRoleChangeIn(BaseModel):
    target_user_id: uuid.UUID
    role: UserRole
    reason: str = "Administrative role update"


@router.get("/rbac/ledger", response_model=list[RbacBlockOut])
def list_rbac_ledger(
    db: DB,
    _: Annotated[User, Depends(require_permission("security:audit"))],
) -> list[RbacBlock]:
    return list(db.scalars(select(RbacBlock).order_by(RbacBlock.block_index.desc()).limit(200)))


@router.get("/rbac/verify")
def verify_rbac_ledger(
    db: DB,
    _: Annotated[User, Depends(require_permission("security:audit"))],
) -> dict[str, Any]:
    return verify_rbac_chain(db)


@router.post("/rbac/grant", response_model=RbacBlockOut)
def grant_role(
    body: RbacRoleChangeIn,
    db: DB,
    actor: Annotated[User, Depends(require_permission("rbac:manage"))],
) -> RbacBlock:
    target = db.get(User, body.target_user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Target user not found")
    previous_role = target.role.value
    target.role = body.role
    block = append_rbac_block(
        db,
        action="GRANT",
        role=body.role,
        target_user_id=target.id,
        actor_id=actor.id,
        permissions=ROLE_PERMISSIONS.get(body.role, []),
        reason=body.reason,
    )
    record_event(
        db,
        "rbac_role_granted",
        actor_id=actor.id,
        target_user_id=str(target.id),
        previous_role=previous_role,
        new_role=body.role.value,
        block_hash=block.block_hash,
    )
    db.commit()
    db.refresh(block)
    return block


@router.post("/rbac/revoke", response_model=RbacBlockOut)
def revoke_role(
    body: RbacRoleChangeIn,
    db: DB,
    actor: Annotated[User, Depends(require_permission("rbac:manage"))],
) -> RbacBlock:
    target = db.get(User, body.target_user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Target user not found")
    if target.id == actor.id:
        raise HTTPException(status_code=400, detail="Administrators cannot revoke their own role")
    target.is_active = False
    block = append_rbac_block(
        db,
        action="REVOKE",
        role=body.role,
        target_user_id=target.id,
        actor_id=actor.id,
        permissions=[],
        reason=body.reason,
    )
    record_event(
        db,
        "rbac_role_revoked",
        actor_id=actor.id,
        target_user_id=str(target.id),
        revoked_role=body.role.value,
        block_hash=block.block_hash,
    )
    db.commit()
    db.refresh(block)
    return block
