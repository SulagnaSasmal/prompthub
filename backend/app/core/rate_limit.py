"""Simple per-process request limits for the sign-in endpoints."""

import time
from threading import Lock

from fastapi import HTTPException, Request

from app.core.config import settings

WINDOW_SECONDS = 60
MAX_KEYS = 10_000
# Many people can share one address (an office, or the web front end), so an
# address gets more attempts than a single account does.
ADDRESS_MULTIPLIER = 5

_attempts: dict[str, list[float]] = {}
_lock = Lock()


def client_address(request: Request) -> str:
    hops = settings.trusted_proxy_hops
    if hops > 0:
        forwarded = [part.strip() for part in request.headers.get("x-forwarded-for", "").split(",") if part.strip()]
        if len(forwarded) >= hops:
            return forwarded[-hops]
    return request.client.host if request.client else "unknown"


def limit(key: str, maximum: int | None = None) -> None:
    maximum = maximum or settings.auth_rate_limit_per_minute
    now = time.monotonic()
    with _lock:
        if key not in _attempts and len(_attempts) >= MAX_KEYS:
            _forget_old(now)
        recent = [ts for ts in _attempts.get(key, []) if now - ts < WINDOW_SECONDS]
        if len(recent) >= maximum:
            raise HTTPException(status_code=429, detail="Too many attempts. Try again shortly.")
        recent.append(now)
        _attempts[key] = recent


def limit_address(action: str, request: Request) -> None:
    limit(f"{action}:from:{client_address(request)}", settings.auth_rate_limit_per_minute * ADDRESS_MULTIPLIER)


def reset() -> None:
    with _lock:
        _attempts.clear()


def _forget_old(now: float) -> None:
    for key in [k for k, times in _attempts.items() if now - times[-1] >= WINDOW_SECONDS]:
        del _attempts[key]
    # Still full, so this is a flood of made-up names: drop the oldest entries.
    while len(_attempts) >= MAX_KEYS:
        del _attempts[next(iter(_attempts))]
