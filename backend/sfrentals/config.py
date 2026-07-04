"""Runtime configuration from environment. Stdlib-only; no framework needed here."""
from __future__ import annotations

import os
from dataclasses import dataclass


def _bool_env(name: str, default: bool = False) -> bool:
    val = os.environ.get(name)
    return default if val is None else val.strip().lower() in ("1", "true", "yes")


def _tuple_env(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    val = os.environ.get(name)
    if val is None:
        return default
    return tuple(item.strip() for item in val.split(",") if item.strip())


@dataclass(frozen=True)
class Settings:
    database_url: str
    anthropic_api_key: str | None
    # Craigslist target
    hostname: str = "sfbay"
    subarea: str = "sfc"
    category: str = "apa"
    area_id: int = 1  # sfbay areaId in the CL search API
    user_agent: str = (
        "SFRentalAnalytics/1.0 (personal market research; contact: bryce.capuano@gmail.com)"
    )
    # Politeness (DESIGN §4): 1 req / 2-3s jittered, backoff, halt on repeated 403.
    min_delay_s: float = 2.0
    max_delay_s: float = 3.0
    max_retries: int = 3
    block_threshold: int = 3  # consecutive 403s -> abort run as "blocked"
    request_timeout_s: float = 25.0
    # Lifecycle (DESIGN §4): delist after N consecutive absent cycles.
    miss_limit: int = 3
    # Scam gate
    llm_model: str = "claude-haiku-4-5"
    # Stage-2 LLM backend: 'api' | 'claude-cli' | None (auto-resolve). See
    # scam/backend.py for the resolution order (documented in .env.example).
    scam_llm_backend: str | None = None
    claude_cli_bin: str = "claude"
    claude_cli_timeout_s: float = 120.0
    # Scheduler
    scrape_interval_hours: int = 2
    # API docs (/docs, /redoc, /openapi.json): off by default (prod-safe).
    api_docs_enabled: bool = False
    # CORS allow-list (DESIGN §2): dev origins by default. In production the
    # frontend is served same-origin via nginx (/api proxy), so CORS is largely
    # moot there — but set CORS_ORIGINS to the real site origin regardless.
    cors_origins: tuple[str, ...] = ("http://localhost:5173", "http://localhost:8080")

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=os.environ.get(
                "DATABASE_URL",
                "postgresql://sfrentals:sfrentals@localhost:5432/sfrentals",
            ),
            anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY"),
            scam_llm_backend=os.environ.get("SCAM_LLM_BACKEND"),
            api_docs_enabled=_bool_env("API_DOCS"),
            cors_origins=_tuple_env(
                "CORS_ORIGINS", ("http://localhost:5173", "http://localhost:8080")
            ),
        )


settings = Settings.from_env()
