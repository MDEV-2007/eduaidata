"""Per-key fixed-window rate limiting in Redis (one window per minute)."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Protocol

from redis.asyncio import Redis


@dataclass(frozen=True, slots=True)
class RateDecision:
    allowed: bool
    limit: int
    remaining: int
    reset_seconds: int


class RateLimiter(Protocol):
    async def hit(self, key_id: uuid.UUID, limit: int) -> RateDecision: ...


class RedisRateLimiter:
    def __init__(self, url: str) -> None:
        self._redis: Redis = Redis.from_url(url)

    async def hit(self, key_id: uuid.UUID, limit: int) -> RateDecision:
        now = int(time.time())
        window = now // 60
        name = f"ei:rl:{key_id}:{window}"
        pipe = self._redis.pipeline()
        pipe.incr(name)
        pipe.expire(name, 70)
        count, _ = await pipe.execute()
        used = int(count)
        return RateDecision(
            allowed=used <= limit,
            limit=limit,
            remaining=max(0, limit - used),
            reset_seconds=60 - now % 60,
        )

    async def close(self) -> None:
        await self._redis.aclose()
