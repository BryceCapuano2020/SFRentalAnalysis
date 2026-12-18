# SF Rental Analysis

Craigslist SF rental tracker. A scraper, a read-only FastAPI analytics API and a
React/Vite/ECharts dashboard. Specs are in [`DESIGN.md`](DESIGN.md) and
[`REVIEW.md`](REVIEW.md).

## Services

| Service   | What                              | URL                   |
|-----------|-----------------------------------|-----------------------|
| `db`      | Postgres 16 + PostGIS             | localhost:5432        |
| `api`     | Analytics API (read-only)         | http://localhost:8000 |
| `web`     | Dashboard (nginx, proxies `/api`) | http://localhost:8080 |
| `scraper` | Scrape loop, opt-in               |                       |

## Run

```sh
cp .env.example .env
docker compose up -d --build
docker compose run --rm api python -m sfrentals.runner migrate
make seed-demo ARGS=--wipe    # synthetic demo data
```

Open http://localhost:8080.

## Develop

```sh
make db-up migrate
make api                      # API on :8000
make web                      # Vite on :5173
```

Set `VITE_MOCK=1` to run the UI on generated mock data with no backend.

## Make targets

| Target        | Does                                  |
|---------------|---------------------------------------|
| `up` / `down` | Full stack via compose                |
| `db-up`       | Start the db container                |
| `migrate`     | Apply migrations                      |
| `seed-demo`   | Seed synthetic data                   |
| `scrape-once` | Run one scrape cycle                  |
| `test`        | Backend, frontend and build           |
| `verify-ui`   | Playwright UI pass                    |
| `schedule-*`  | Install, remove, check the scheduler  |

## Deploy

See [`deploy/README.md`](deploy/README.md) for production setup, roles, backups
and hardening.
