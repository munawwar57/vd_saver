"""API key check and per-key rate limit."""

import hmac
import time

from fastapi import Security
from fastapi.security import APIKeyHeader

from ..errors import ApiError
from .config import get_settings

# Fixed one-minute window per valid API key, held in memory (per server instance).
_windows: dict[str, tuple[int, int]] = {}


def authorize(key: str | None = Security(APIKeyHeader(name="X-API-Key", auto_error=False))) -> None:
    settings = get_settings()
    if not settings.api_keys:
        raise ApiError(503, "server_misconfigured", "No API keys are configured on this server.")
    # Compare against every key so timing does not reveal which one matched.
    if not any([hmac.compare_digest((key or "").encode(), k.encode()) for k in settings.api_keys]):
        raise ApiError(401, "unauthorized", "A valid X-API-Key header is required.")

    now = int(time.time())
    window, count = _windows.get(key, (0, 0))
    if window != now // 60:
        window, count = now // 60, 0
    if count >= settings.rate_limit_per_minute:
        raise ApiError(429, "rate_limited", "Too many requests. Try again shortly.",
                       headers={"Retry-After": str(60 - now % 60)})
    _windows[key] = (window, count + 1)
