"""Settings from environment variables. They are read on every use, so changes need no code."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    api_keys: tuple[str, ...]
    rate_limit_per_minute: int
    max_concurrent_extractions: int
    cache_ttl_seconds: int
    threads_access_token: str


def get_settings() -> Settings:
    return Settings(
        api_keys=tuple(key.strip() for key in os.getenv("API_KEYS", "").split(",") if key.strip()),
        rate_limit_per_minute=int(os.getenv("RATE_LIMIT_PER_MINUTE") or 60),
        max_concurrent_extractions=max(1, int(os.getenv("MAX_CONCURRENT_EXTRACTIONS") or 3)),
        cache_ttl_seconds=int(os.getenv("CACHE_TTL_SECONDS") or 120),
        threads_access_token=os.getenv("THREADS_ACCESS_TOKEN", "").strip(),
    )
