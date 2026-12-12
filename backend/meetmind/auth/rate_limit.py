"""Fixed-window rate limiting on Redis. Fails open (with a logged error) if Redis is down,
so an outage of the cache never locks everyone out of sign-in."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import Depends, Request

from meetmind.api.request_info import client_ip
from meetmind.core.errors import RateLimitedError
from meetmind.core.logging import get_logger
from meetmind.core.redis import get_redis

log = get_logger(__name__)


def rate_limit(
    name: str, limit: int, window_s: int
) -> Callable[[Request], Coroutine[Any, Any, None]]:
    async def dependency(request: Request) -> None:
        key = f"rl:{name}:{client_ip(request)}"
        try:
            redis = get_redis()
            async with redis.pipeline(transaction=True) as pipe:
                pipe.incr(key)
                pipe.expire(key, window_s, nx=True)
                count, _ = await pipe.execute()
        except Exception as exc:  # noqa: BLE001
            log.error("rate_limit.redis_unavailable", error=str(exc))
            return
        if int(count) > limit:
            raise RateLimitedError("Too many attempts, try again shortly")

    return dependency


def RateLimited(name: str, limit: int, window_s: int) -> Any:  # noqa: N802
    return Depends(rate_limit(name, limit, window_s))
