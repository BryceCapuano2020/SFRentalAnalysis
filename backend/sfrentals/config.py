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


def _int_env(name: str, default: int) -> int:
    val = os.environ.get(name)
    return default if val is None else int(val)


def _float_env(name: str, default: float) -> float:
    val = os.environ.get(name)
    return default if val is None else float(val)


@dataclass(frozen=True)
class Settings:
    database_url: str
    # Per-role DSN overrides (deploy/db/roles.sql): least-privilege roles for
    # each execution path. Each defaults to `database_url` when unset, so a
    # single-DSN dev/test setup (one superuser) keeps working unchanged; prod
    # sets all three to the matching sfr_api/sfr_writer/sfr_migrate DSNs.
    database_url_api: str
    database_url_writer: str
    database_url_migrate: str
    # Optional, unset by default and NOT wired into any compose file (prod's
    # migrate step deliberately never has superuser creds -- see roles.sql).
    # Opt-in for a human re-applying migrations by hand with superuser creds
    # on their own shell: when set, `runner migrate` auto-fixes matview
    # ownership after a DROP+CREATE matview migration instead of just
    # warning (migrate.matview_migrations / runner._handle_matview_ownership).
    database_url_superuser: str | None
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
    # Honor robots.txt rules + Crawl-delay per host (scraper/client.py). A
    # failed/missing robots.txt fetch fails OPEN (allow) -- never hard-fails
    # the scrape over a transient robots.txt outage.
    respect_robots: bool = True
    # Lifecycle (DESIGN §4): delist after N consecutive absent cycles.
    miss_limit: int = 3
    # Politeness cap: delisted-URL rechecks per cycle (scraper/pipeline.py).
    max_delist_rechecks: int = 20
    # Gate-accuracy: hidden-but-still-live listing rechecks per cycle (measures
    # M1 escape rate / M2 wrongful-hide rate; scraper/pipeline.py).
    max_hidden_rechecks: int = 10
    # Content-fingerprint capture budget (politeness): dhash at most this many
    # photos per NEW listing, capped at this many downloads per cycle overall.
    images_per_listing: int = 2
    image_fetch_budget: int = 60
    # Parser-drift detection (review #26): a field's per-cycle NULL rate is
    # "suspected drift" above this absolute floor AND this much above baseline.
    drift_abs_threshold: float = 0.5
    drift_jump_threshold: float = 0.3
    # Second-look sweep (DESIGN §5 gap fix, scam/sweep.py)
    regate_batch_cap: int = 20        # LLM cost governor: band candidates/cycle
    regate_review_ttl_days: int = 7   # re-review cooldown per listing
    cl_flag_lookback_days: int = 14   # scam-ring condemnation scan window
    ring_condemn_cap: int = 10        # fan-out cap: siblings condemned per flagged seed/cycle
    # Fast-delist ring seeding (sweep.condemn_scam_rings): a listing delisted
    # within this many hours of posting, ALSO below-market, is corroborated
    # enough to seed condemnation of its still-live fingerprint siblings (data:
    # fast-delist alone is noisy churn, but fast-delist AND below-market was
    # 307/681 -- see sweep.py docstring). Mirrors cl_flag_lookback_days as an
    # ops cadence knob, not a pure rule threshold.
    fast_delist_hours: int = 24
    exoneration_cap: int = 5          # safety rail: hides auto-reversed per cycle
    # Quarantine (DESIGN §6 bounded reversal): rule-stage hard rejects are
    # persisted + soft-hidden ('quarantine:<reason_code>') for audit instead of
    # discarded, then hard-deleted past this TTL (maintenance.purge_expired_quarantine).
    quarantine_ttl_days: int = 30
    # Scam gate
    llm_model: str = "claude-haiku-4-5"
    # Confidence below this on an LLM verdict is tagged for audit (gate.py) and
    # changes sweep re-review cadence (sweep.py::llm_band_review) — see DESIGN §5.
    scam_lowconf_threshold: float = 0.5
    # Stage-2 LLM backend: 'api' | 'claude-cli' | None (auto-resolve). See
    # scam/backend.py for the resolution order (documented in .env.example).
    scam_llm_backend: str | None = None
    claude_cli_bin: str = "claude"
    claude_cli_timeout_s: float = 120.0
    # Blast-radius cap: ambiguous listings batch into `claude -p` calls of at
    # most this many each (own timeout per call), so one bad call fail-opens
    # only its chunk instead of the whole cycle. See regate_batch_cap for the
    # analogous cost-governor pattern.
    claude_cli_chunk_size: int = 20
    # Vision budget (API backend only): at most this many photos attached per
    # listing, and at most this many image-bearing listings per batch.
    max_images_per_listing: int = 2
    max_image_listings_per_batch: int = 10
    # Scheduler
    scrape_interval_hours: int = 2
    # Dead-man's-switch heartbeat (healthchecks.io/cronitor; see heartbeat.py):
    # pinged at the end of every completed scrape cycle. Optional -- unset is
    # a no-op, so dev/local is unaffected.
    scrape_heartbeat_url: str | None = None
    # A single 'degraded' cycle is tolerable (fail-open is by design), but N
    # consecutive ones likely means the scam gate has been silently blind for
    # hours (revoked API key, expired claude CLI login) -- that needs fast
    # alerting a missed heartbeat doesn't cover, since a degraded run still
    # completes and pings success. See scraper/pipeline.py::_sustained_degraded.
    degraded_streak_threshold: int = 3
    # API docs (/docs, /redoc, /openapi.json): off by default (prod-safe).
    api_docs_enabled: bool = False
    # Day/week stat bucketing (api/queries.APP_TZ, matview day columns): a named
    # zone, not a fixed offset, so DST shifts with it. SF renters live here, so
    # "today" on a chart means the SF calendar day, not the UTC one.
    app_timezone: str = "America/Los_Angeles"
    # CORS allow-list (DESIGN §2): dev origins by default. In production the
    # frontend is served same-origin via nginx (/api proxy), so CORS is largely
    # moot there — but set CORS_ORIGINS to the real site origin regardless.
    cors_origins: tuple[str, ...] = ("http://localhost:5173", "http://localhost:8080")

    @classmethod
    def from_env(cls) -> "Settings":
        database_url = os.environ.get(
            "DATABASE_URL",
            "postgresql://sfrentals:sfrentals@localhost:5432/sfrentals",
        )
        return cls(
            database_url=database_url,
            database_url_api=os.environ.get("DATABASE_URL_API", database_url),
            database_url_writer=os.environ.get("DATABASE_URL_WRITER", database_url),
            database_url_migrate=os.environ.get("DATABASE_URL_MIGRATE", database_url),
            database_url_superuser=os.environ.get("DATABASE_URL_SUPERUSER"),
            anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY"),
            max_delist_rechecks=_int_env("MAX_DELIST_RECHECKS", 20),
            max_hidden_rechecks=_int_env("MAX_HIDDEN_RECHECKS", 10),
            images_per_listing=_int_env("IMAGES_PER_LISTING", 2),
            image_fetch_budget=_int_env("IMAGE_FETCH_BUDGET", 60),
            drift_abs_threshold=_float_env("DRIFT_ABS_THRESHOLD", 0.5),
            drift_jump_threshold=_float_env("DRIFT_JUMP_THRESHOLD", 0.3),
            regate_batch_cap=_int_env("REGATE_BATCH_CAP", 20),
            regate_review_ttl_days=_int_env("REGATE_REVIEW_TTL_DAYS", 7),
            cl_flag_lookback_days=_int_env("CL_FLAG_LOOKBACK_DAYS", 14),
            ring_condemn_cap=_int_env("RING_CONDEMN_CAP", 10),
            fast_delist_hours=_int_env("FAST_DELIST_HOURS", 24),
            exoneration_cap=_int_env("EXONERATION_CAP", 5),
            quarantine_ttl_days=_int_env("QUARANTINE_TTL_DAYS", 30),
            scam_lowconf_threshold=_float_env("SCAM_LOWCONF_THRESHOLD", 0.5),
            scam_llm_backend=os.environ.get("SCAM_LLM_BACKEND"),
            claude_cli_chunk_size=_int_env("CLAUDE_CLI_CHUNK_SIZE", 20),
            max_images_per_listing=_int_env("MAX_IMAGES_PER_LISTING", 2),
            max_image_listings_per_batch=_int_env("MAX_IMAGE_LISTINGS_PER_BATCH", 10),
            respect_robots=_bool_env("RESPECT_ROBOTS", True),
            api_docs_enabled=_bool_env("API_DOCS"),
            app_timezone=os.environ.get("APP_TIMEZONE", "America/Los_Angeles"),
            scrape_heartbeat_url=os.environ.get("SCRAPE_HEARTBEAT_URL"),
            degraded_streak_threshold=_int_env("DEGRADED_STREAK_THRESHOLD", 3),
            cors_origins=_tuple_env(
                "CORS_ORIGINS", ("http://localhost:5173", "http://localhost:8080")
            ),
        )


settings = Settings.from_env()
