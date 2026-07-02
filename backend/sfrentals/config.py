"""Runtime configuration from environment. Stdlib-only; no framework needed here."""
from __future__ import annotations

import os
from dataclasses import dataclass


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
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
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
    # Comps-based price rule stays disabled until data accrues (DESIGN §5).
    price_rule_enabled: bool = False
    # Scheduler
    scrape_interval_hours: int = 2

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=os.environ.get(
                "DATABASE_URL",
                "postgresql://sfrentals:sfrentals@localhost:5432/sfrentals",
            ),
            anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY"),
            scam_llm_backend=os.environ.get("SCAM_LLM_BACKEND"),
        )


settings = Settings.from_env()
