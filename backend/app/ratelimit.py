"""A fixed-window rate limit per client, for the endpoints anyone can call.

The counter store is injectable: Redis in the running stack, an in-memory store in tests. If the
store can't be reached the request is let through (fail open): a Redis outage must not take the
public pages down with it.
"""

import logging
import time
from collections import defaultdict
from typing import Protocol

import redis
from fastapi import HTTPException, Request

from app.config import get_settings

log = logging.getLogger(__name__)
WINDOW_SECONDS = 60


class CounterStore(Protocol):
    def hit(self, key: str, window_seconds: int) -> int:
        """Count one request under `key` and return how many the current window has seen."""
        ...


class RedisStore:
    def __init__(self) -> None:
        self._client: redis.Redis | None = None

    def hit(self, key: str, window_seconds: int) -> int:
        if self._client is None:
            self._client = redis.Redis.from_url(
                get_settings().redis_url, socket_connect_timeout=1, socket_timeout=1
            )
        pipe = self._client.pipeline()
        pipe.incr(key)
        pipe.expire(key, window_seconds)
        count, _ = pipe.execute()
        return int(count)


class MemoryStore:
    """Counts in process memory. For tests and single-process use."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = defaultdict(int)

    def hit(self, key: str, window_seconds: int) -> int:
        self.counts[key] += 1
        return self.counts[key]


_store: CounterStore = RedisStore()


def set_store(store: CounterStore) -> None:
    global _store
    _store = store


def client_ip(request: Request) -> str:
    # The socket address, not X-Forwarded-For: a header the caller controls would let anyone pick
    # their own bucket. Behind a trusted proxy, configure the server to rewrite the client address.
    return request.client.host if request.client else "unknown"


def public_rate_limit(request: Request) -> None:
    """FastAPI dependency: at most `public_rate_limit_per_minute` requests per IP per minute."""
    limit = get_settings().public_rate_limit_per_minute
    window = int(time.time() // WINDOW_SECONDS)
    try:
        count = _store.hit(f"wasp:ratelimit:public:{client_ip(request)}:{window}", WINDOW_SECONDS)
    except redis.RedisError:
        log.warning("Rate limit store unreachable; letting the request through")
        return
    if count > limit:
        retry = WINDOW_SECONDS - int(time.time()) % WINDOW_SECONDS
        raise HTTPException(
            status_code=429,
            detail="Too many requests. Please wait a minute and try again.",
            headers={"Retry-After": str(retry)},
        )
