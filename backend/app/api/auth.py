import uuid
from typing import Annotated

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import record_event
from app.auth import (
    ACCESS_COOKIE_NAME,
    CurrentUser,
    create_access_token,
    create_mfa_challenge_token,
    decode_mfa_challenge_token,
    extract_token,
    revoke_jti,
    verify_password,
)
from app.config import get_settings
from app.db import get_db
from app.models import User
from app.models.enums import UserRole
from app.security.mfa import (
    consume_backup_code,
    generate_backup_codes,
    generate_totp_secret,
    provisioning_uri,
    verify_totp,
)
from app.security.middleware import login_limiter

router = APIRouter(prefix="/auth", tags=["auth"])


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    mfa_required: bool = False
    mfa_token: str | None = None


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: UserRole
    institution_id: uuid.UUID | None
    region: str | None = None
    mfa_enabled: bool = False


class MfaSetupOut(BaseModel):
    secret: str
    otpauth_uri: str


class MfaCodeIn(BaseModel):
    code: str


class MfaEnableOut(BaseModel):
    mfa_enabled: bool
    backup_codes: list[str]


class MfaChallengeIn(BaseModel):
    mfa_token: str
    code: str


def _set_auth_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=ACCESS_COOKIE_NAME,
        value=token,
        httponly=True,
        secure=settings.env != "dev",
        samesite="lax",
        max_age=settings.jwt_ttl_minutes * 60,
        path="/",
    )


@router.post("/login", response_model=Token)
def login(
    request: Request,
    response: Response,
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
    db: Annotated[Session, Depends(get_db)],
) -> Token:
    client_ip = request.client.host if request.client else "unknown"
    rate_key = f"{client_ip}:{form.username.lower()}"
    login_limiter.check(rate_key)

    user = db.scalar(select(User).where(User.email == form.username.lower()))
    if user is None or not user.is_active or not verify_password(form.password, user.password_hash):
        login_limiter.record_failure(rate_key)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Bad credentials")

    login_limiter.reset(rate_key)

    if user.mfa_enabled and user.mfa_secret:
        challenge = create_mfa_challenge_token(user)
        return Token(access_token="", mfa_required=True, mfa_token=challenge)

    access = create_access_token(user, mfa_verified=False)
    _set_auth_cookie(response, access)
    return Token(access_token=access)


@router.post("/mfa/challenge", response_model=Token)
def mfa_challenge(
    body: MfaChallengeIn,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
) -> Token:
    user_id = decode_mfa_challenge_token(body.mfa_token)
    user = db.get(User, user_id)
    if user is None or not user.is_active or not user.mfa_enabled or not user.mfa_secret:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="MFA not active")

    verified = verify_totp(user.mfa_secret, body.code)
    if not verified:
        matched_backup, remaining = consume_backup_code(body.code, user.mfa_backup_codes)
        if not matched_backup:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid MFA or backup code"
            )
        user.mfa_backup_codes = remaining
        db.commit()

    access = create_access_token(user, mfa_verified=True)
    _set_auth_cookie(response, access)
    return Token(access_token=access, mfa_required=False)


@router.post("/mfa/setup", response_model=MfaSetupOut)
def mfa_setup(user: CurrentUser, db: Annotated[Session, Depends(get_db)]) -> MfaSetupOut:
    secret = generate_totp_secret()
    user.mfa_secret = secret
    user.mfa_enabled = False
    db.commit()
    return MfaSetupOut(secret=secret, otpauth_uri=provisioning_uri(secret, user.email))


@router.post("/mfa/enable", response_model=MfaEnableOut)
def mfa_enable(
    body: MfaCodeIn,
    user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
) -> MfaEnableOut:
    if not user.mfa_secret:
        raise HTTPException(status_code=400, detail="Run /auth/mfa/setup first")
    if not verify_totp(user.mfa_secret, body.code):
        raise HTTPException(status_code=400, detail="Invalid TOTP verification code")

    plain_codes, hashed_codes = generate_backup_codes()
    user.mfa_enabled = True
    user.mfa_backup_codes = hashed_codes
    record_event(db, "mfa_enabled", actor_id=user.id, email=user.email)
    db.commit()
    return MfaEnableOut(mfa_enabled=True, backup_codes=plain_codes)


@router.post("/mfa/disable")
def mfa_disable(
    body: MfaCodeIn,
    user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, bool]:
    if not user.mfa_enabled or not user.mfa_secret:
        return {"mfa_enabled": False}
    if not verify_totp(user.mfa_secret, body.code):
        raise HTTPException(status_code=400, detail="Invalid TOTP verification code")

    user.mfa_enabled = False
    user.mfa_secret = None
    user.mfa_backup_codes = None
    record_event(db, "mfa_disabled", actor_id=user.id, email=user.email)
    db.commit()
    return {"mfa_enabled": False}


@router.post("/logout")
def logout(response: Response, token: Annotated[str, Depends(extract_token)]) -> dict[str, bool]:
    settings = get_settings()
    try:
        claims = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
        revoke_jti(claims.get("jti"))
    except jwt.PyJWTError:
        pass
    response.delete_cookie(ACCESS_COOKIE_NAME, path="/")
    return {"logged_out": True}


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser) -> User:
    return user
