from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import integrations
from app.auth import require_roles
from app.db import get_db
from app.models import User
from app.models.enums import UserRole

router = APIRouter(tags=["health"])


@router.get("/health")
def health(db: Annotated[Session, Depends(get_db)]) -> dict[str, str]:
    db.execute(text("SELECT 1"))
    return {"status": "ok", "database": "ok"}


@router.get("/integrations/status")
def integrations_status(
    user: Annotated[User, Depends(require_roles(UserRole.ADMIN))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, object]:
    return {"adapters": integrations.status(db), "notice": integrations.NOTICE}
