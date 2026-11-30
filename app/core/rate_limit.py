"""Fixed-window rate limiting for sensitive (auth) endpoints.

Rates are strings like "10/minute". Keys are built from a scope plus the client IP and/or a
hashed email, so no raw email addresses end up in the counter store.
"""

import asyncio
import hashlib
import random
import time
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Protocol

from sqlalchemy import delete, func
from sqlalchemy.dialects.postgresql import insert

from app.core.config import get_settings
from app.core.errors import RateLimitedError

_PERIODS = {"second": 1, "minute": 60, "hour": 3600, "day": 86400}


def parse_rate(rate: str) -> tuple[int, int]:
    count, _, period = rate.partition("/")
    period = period.strip().rstrip("s")
    if period not in _PERIODS:
        raise ValueError(f"Invalid rate '{rate}'")
    return int(count), _PERIODS[period]


def hashed(value: str) -> str:
    return hashlib.sha256(value.strip().lower().encode()).hexdigest()[:32]


class RateLimitBackend(Protocol):
    async def incr(self, key: str, window_start: int, period: int) -> int: ...


class MemoryBackend:
    """Per-process counters. Suitable for dev and tests only."""

    def __init__(self) -> None:
        self._counts: dict[tuple[str, int], int] = {}
        self._lock = asyncio.Lock()

    async def incr(self, key: str, window_start: int, period: int) -> int:
        async with self._lock:
            now = int(time.time())
            if len(self._counts) > 10_000:
                self._counts = {
                    k: v for k, v in self._counts.items() if k[1] + 86400 > now - period
                }
            count = self._counts.get((key, window_start), 0) + 1
            self._counts[(key, window_start)] = count
            return count

    def reset(self) -> None:
        self._counts.clear()


class DatabaseBackend:
    """Counters in Postgres (rate_limit_buckets), shared by all API instances.

    Uses its own short transaction so attempts are counted even when the request fails.
    """

    async def incr(self, key: str, window_start: int, period: int) -> int:
        from app.db.session import engine
        from app.models import RateLimitBucket

        expires = datetime.fromtimestamp(window_start + period, UTC)
        stmt = insert(RateLimitBucket).values(
            key=key, window_start=window_start, count=1, expires_at=expires
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[RateLimitBucket.key, RateLimitBucket.window_start],
            set_={"count": RateLimitBucket.count + 1},
        ).returning(RateLimitBucket.count)
        async with engine.begin() as conn:
            count = (await conn.execute(stmt)).scalar_one()
            if random.random() < 0.01:
                await conn.execute(
                    delete(RateLimitBucket).where(
                        RateLimitBucket.expires_at < func.now() - timedelta(minutes=1)
                    )
                )
        return int(count)


class RateLimiter:
    def __init__(self, backend: RateLimitBackend, enabled: bool = True) -> None:
        self.backend = backend
        self.enabled = enabled

    async def hit(self, scope: str, rate: str, *parts: str | None) -> None:
        """Count one attempt for scope+parts; raise 429 when the window's limit is exceeded."""
        if not self.enabled:
            return
        limit, period = parse_rate(rate)
        now = int(time.time())
        window_start = now - now % period
        key = ":".join([scope, *(p or "-" for p in parts)])[:255]
        count = await self.backend.incr(key, window_start, period)
        if count > limit:
            raise RateLimitedError(retry_after=max(1, window_start + period - now))


@lru_cache
def get_rate_limiter() -> RateLimiter:
    settings = get_settings()
    backend: RateLimitBackend = (
        DatabaseBackend() if settings.rate_limit_backend == "database" else MemoryBackend()
    )
    return RateLimiter(backend, enabled=settings.rate_limit_enabled)
