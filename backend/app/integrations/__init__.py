"""Mock government integrations (NSWS, DigiLocker, eSign). Nothing here reaches a real endpoint.

Every call goes through `call()`: it rate-limits, catches every error, and writes one
`integration_call` audit event in the caller's transaction. A failing integration returns None;
it never fails the case. Sandes is a notification channel and lives in notifications/channels.py.
"""

import logging
import time
import uuid
from collections.abc import Callable
from typing import Any

import redis
from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app import ratelimit
from app.audit import record_event
from app.config import get_settings
from app.models import WorkflowEvent

log = logging.getLogger(__name__)

ADAPTERS = ("nsws", "digilocker", "esign", "sandes", "payments")
LABELS = {
    "nsws": "NSWS",
    "digilocker": "DigiLocker",
    "esign": "eSign",
    "sandes": "Sandes",
    "payments": "Payments",
}
NOTICE = "Mock integrations - no real government access"


class IntegrationError(Exception):
    """An integration could not do what was asked."""


class NotConfigured(IntegrationError):
    """A real mode with no base URL or API key set."""


def mode(adapter: str) -> str:
    return getattr(get_settings(), f"{adapter}_mode")


def configured(adapter: str) -> bool:
    s = get_settings()
    return bool(getattr(s, f"{adapter}_base_url") and getattr(s, f"{adapter}_api_key"))


def check_remote(adapter: str) -> None:
    """The shared stub for sandbox and production: there is no real client, so it always raises."""
    label, current = LABELS[adapter], mode(adapter)
    if not configured(adapter):
        env = adapter.upper()
        raise NotConfigured(
            f"{label} {current} is not configured: set WASP_{env}_BASE_URL and WASP_{env}_API_KEY"
        )
    raise IntegrationError(
        f"{label} {current} client not implemented - contract pending onboarding"
    )


class RateLimited(IntegrationError):
    """Raised only when a caller asks for it, so a route can answer 429 after the audit commits."""


def _limited(adapter: str, institution_id: uuid.UUID | None) -> bool:
    window = int(time.time() // ratelimit.WINDOW_SECONDS)
    who = institution_id or "system"  # one institution's burst must not block another
    try:
        count = ratelimit._store.hit(
            f"wasp:integ:{adapter}:{who}:{window}", ratelimit.WINDOW_SECONDS
        )
    except redis.RedisError:
        return False  # fail open, as the public rate limit does
    return count > get_settings().integration_calls_per_minute


def call(
    db: Session,
    adapter: str,
    op: str,
    mock: Callable[..., dict[str, Any]],
    *,
    application_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
    institution_id: uuid.UUID | None = None,
    raise_on_limit: bool = False,
    **request: Any,
) -> dict[str, Any] | None:
    """Run one integration operation. Returns the result, or None (the outcome is audited)."""
    request_id, current = uuid.uuid4().hex, mode(adapter)
    result: dict[str, Any] | None = None
    outcome, error = "ok", None
    try:
        if _limited(adapter, institution_id):
            outcome, error = "rate_limited", "Too many calls to this integration; try again shortly"
        elif current == "mock":
            result = mock(**request)
        else:
            check_remote(adapter)
    except Exception as exc:  # the case must never fail because an integration did
        log.warning("%s %s failed: %s", adapter, op, exc)
        outcome, error = "error", f"{type(exc).__name__}: {exc}"
    record_event(
        db,
        "integration_call",
        application_id=application_id,
        actor_id=actor_id,
        adapter=adapter,
        op=op,
        mode=current,
        request_id=request_id,
        outcome=outcome,
        error=error,
    )
    if raise_on_limit and outcome == "rate_limited":
        raise RateLimited(error)
    return result


def status(db: Session) -> list[dict[str, Any]]:
    """Each adapter's mode, whether it is wired up, and its most recent audited call."""
    rows = []
    for adapter in ADAPTERS:
        if adapter == "sandes":
            where = and_(
                WorkflowEvent.event_type.like("notification_deliver%"),
                WorkflowEvent.payload["channel"].astext == adapter,
            )
        else:
            where = and_(
                WorkflowEvent.event_type == "integration_call",
                WorkflowEvent.payload["adapter"].astext == adapter,
            )
        last = db.scalar(
            select(WorkflowEvent).where(where).order_by(WorkflowEvent.created_at.desc()).limit(1)
        )
        rows.append(
            {
                "adapter": adapter,
                "label": LABELS[adapter],
                "mode": mode(adapter),
                "configured": configured(adapter),
                "last_call": None
                if last is None
                else {
                    "at": last.created_at.isoformat(),
                    "op": last.payload.get("op", "deliver"),
                    "outcome": last.payload.get("outcome")
                    or last.event_type.removeprefix("notification_"),
                    "error": last.payload.get("error"),
                },
            }
        )
    return rows
