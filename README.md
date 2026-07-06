# SF Rental Analysis

Craigslist SF rental market tracker: a polite scraper + two-stage scam gate
(M1), a read-only FastAPI analytics API (M2), and a React/Vite/ECharts dashboard
(M3). See [`DESIGN.md`](DESIGN.md) for the full spec and [`REVIEW.md`](REVIEW.md)
for the hardening backlog (P0–P2 all shipped).

## Stack

| Service   | What                                  | URL                   |
|-----------|---------------------------------------|-----------------------|
| `db`      | Postgres 16 + PostGIS                 | localhost:5432        |
| `api`     | Analytics API (read-only)             | http://localhost:8000 |
| `web`     | Dashboard (nginx, proxies `/api`)     | http://localhost:8080 |
| `scraper` | Scrape loop (every ~2h), opt-in on host | —                   |

## Quickstart

```sh
cp .env.example .env          # set ANTHROPIC_API_KEY (only the scraper needs it)
chmod 600 .env                # holds secrets — see deploy/hardening.md

docker compose up -d --build  # db + api + web only — or: make up
docker compose run --rm api python -m sfrentals.runner migrate   # schema + neighborhoods
docker compose exec -T db psql -U sfrentals -d sfrentals -f - < deploy/db/roles.sql  # least-privilege roles
make seed-demo ARGS=--wipe    # synthetic demo data (see below)
```

`docker compose up` does not start `scraper` on the host — the `launchd`
agent below is the scraper (see [Scheduling](#scheduling)). To run the
container scraper instead, opt in explicitly:

```sh
docker compose --profile scraper up -d --build   # or COMPOSE_PROFILES=scraper
```

That requires `SCAM_LLM_BACKEND=api` and a real `ANTHROPIC_API_KEY` in `.env`
— the container has no `claude` CLI.

Then browse **http://localhost:8080**. Before any data is loaded the dashboard
renders a graceful "no data yet" state rather than erroring.

### Demo data vs. real scrapes

- **`make seed-demo`** — idempotent, clearly-synthetic data: ~8 weeks of listings
  across several neighborhoods (beds 0–3) with lifecycle/delistings, price history
  + cuts, reposts, scam rejections and a run per cycle, so every chart shows a
  meaningful shape. Refuses to run if listings already exist unless `--force`;
  `make seed-demo ARGS=--wipe` replaces existing data. Never mixed silently with
  real scrapes.
- **`make scrape-once`** — one real scrape cycle against Craigslist. The
  scheduler runs this every ~2h automatically.

### LLM backend (stage-2 scam gate)

The ambiguous middle of the scam gate is classified by an LLM. Two backends,
selected via `SCAM_LLM_BACKEND` (see `.env.example`):

- **`api`** — Anthropic SDK; needs a real `ANTHROPIC_API_KEY`.
- **`claude-cli`** — headless Claude Code CLI on your subscription login (no
  API key); batches a whole cycle's ambiguous listings into one `claude -p`
  call. **Host-only** — the CLI isn't in the docker scraper container, so
  containerized scrapes must use `api` mode (a `claude-cli` selection there
  fails loudly at startup).

Unset auto-resolves: real API key → `api`; else CLI on PATH → `claude-cli`;
else `api`.

## Local development

```sh
make db-up migrate            # Postgres + schema
make api                      # API on :8000 (uvicorn --reload)
make web                      # Vite dev server on :5173 (proxies /api → :8000)
```

The frontend hits the real API by default; set `VITE_MOCK=1` to run the UI
standalone against generated mock data (no backend).

## Make targets

| Target        | Does                                                        |
|---------------|-------------------------------------------------------------|
| `up` / `down` | Full stack via compose (`web` on :8080)                     |
| `db-up`       | Start the db container                                      |
| `migrate`     | Apply migrations + seed neighborhoods                       |
| `seed-demo`   | Seed synthetic demo data (`ARGS=--wipe` to replace)         |
| `scrape-once` | Run one real scrape cycle                                   |
| `api` / `web` | Local dev servers (:8000 / :5173)                           |
| `test`        | Backend pytest + frontend vitest + production build         |
| `verify-ui`   | Playwright UI pass (`EMPTY=1` for the empty-DB state)       |
| `schedule-*`  | Install/uninstall/status the host scrape schedule (below)   |

## Scheduling

A `launchd` agent runs one scrape cycle every 2h on the host. It runs
host-side (not the docker scraper) so the stage-2 scam gate can use the host
`claude` CLI on your subscription login (`SCAM_LLM_BACKEND=claude-cli`, no API
key). Requires `claude` on PATH and the backend `.venv` built.

```sh
make schedule-install     # render deploy/launchd template → ~/Library/LaunchAgents, bootstrap
make schedule-status      # agent state + last log lines
make schedule-uninstall   # bootout + remove the agent
```

Logs (stdout+stderr combined): `~/Library/Logs/sfrentals-scrape.log`. Force a
run now: `launchctl kickstart gui/$(id -u)/com.sfrentals.scrape`. Postgres
(compose `db`) must be up; if it's down at fire time the cycle exits nonzero
and launchd retries on the next 2h tick.

## Production deployment

The canonical prod architecture is **Mac launchd → VPS Postgres over a
Tailscale tailnet**: the VPS runs only `db` + `api` + `web`; the Mac's
`com.sfrentals.scrape` launchd agent (see [Scheduling](#scheduling) above)
is the sole scraper, writing remotely via the tailnet. Provision per
[`deploy/README.md`](deploy/README.md) and [`deploy/tailscale/README.md`](deploy/tailscale/README.md)
before pointing the agent's `DATABASE_URL_WRITER` at the VPS.

```sh
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

`docker-compose.prod.yml` drops `api`'s published `8000:8000` host port — in
prod `api` is reachable only over the internal compose network (`web` proxies
`/api` → `api:8000`). The container `scraper` service stays profile-gated off
by this command, same as the host/dev default. Containers run non-root with
resource limits, healthchecks, and digest-pinned images. Tune per env:
`CORS_ORIGINS` (allow-list), `API_DOCS` (expose `/docs`, off by default).
Schema changes need an explicit `runner migrate` (as `sfr_migrate`); the
per-cycle `runner once`/`serve` paths run as `sfr_writer` and are DDL-free —
see [`deploy/db/roles.sql`](deploy/db/roles.sql) for the role split, which
must be applied (with real `SFR_*_PASSWORD` secrets) before first prod `up`.

**Container scraper (opt-in, non-Mac/self-contained deployments only):** if
there's no Mac to run the launchd agent, the container scraper can run
instead — explicitly:

```sh
POSTGRES_PASSWORD=... SCAM_LLM_BACKEND=api ANTHROPIC_API_KEY=... \
  docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile scraper up -d --build
```

requires `SCAM_LLM_BACKEND=api` + a real `ANTHROPIC_API_KEY` (no `claude` CLI
in the container). **Exactly one scraper may write to a given database at a
time** — never run the container scraper and the Mac launchd agent against
the same DB simultaneously; doing so double-writes (double Craigslist
volume/ban risk, double LLM spend, interleaved `scrape_runs`).

Hardening runbooks + a ready-to-apply kit live in [`deploy/`](deploy/): edge
TLS and private-network access (`tailscale/`), least-privilege DB roles
(`db/roles.sql` — wired into compose/`config.py` today; apply the SQL once per
database), off-box backups (`backup/`), plus `hardening.md` / `maintenance.md`.

## Testing & verification

```sh
make test                     # 355 backend + 155 frontend + build; fails on any error
```

The db-backed backend tests run against a dedicated `sfrentals_test` database
(auto-created on the compose `db` server) and never touch app data.

End-to-end UI verification (Playwright screenshots + console-error gate) against a
running server:

```sh
make web &                    # or point BASE at the :8080 web container
make verify-ui                # seeded state → verification/dashboard.png, listings.png
make verify-ui EMPTY=1        # empty-DB state → *-empty.png
```
