.PHONY: help db-up db-down migrate scrape-once seed-demo api web up down \
        test test-backend test-frontend verify-ui stress-ui

help:
	@echo "db-up         Start the Postgres/PostGIS container"
	@echo "db-down       Stop and remove the db container"
	@echo "migrate       Apply DB migrations + seed neighborhoods"
	@echo "scrape-once   Run a single scrape cycle now"
	@echo "seed-demo     Seed synthetic demo data (--wipe to replace: make seed-demo ARGS=--wipe)"
	@echo "api           Run the analytics API locally (uvicorn, port 8000)"
	@echo "web           Vite dev server against the real API (port 5173)"
	@echo "up / down     Bring the full stack (db+api+web) up / down (web on :8080)"
	@echo "test          Backend pytest + frontend vitest + production build"
	@echo "verify-ui     Playwright UI pass (seeded; EMPTY=1 for empty-state)"
	@echo "stress-ui     Adversarial UI stress pass (STRESS_NO_OUTAGE=1 skips outage)"

db-up:
	docker compose up -d db

db-down:
	docker compose down

migrate:
	cd backend && python -m sfrentals.runner migrate

scrape-once:
	cd backend && python -m sfrentals.runner once

# Idempotent synthetic demo data. `make seed-demo ARGS=--wipe` to replace.
seed-demo:
	cd backend && python -m sfrentals.seed_demo $(ARGS)

# Local API dev server. Expects db up + migrated (make db-up migrate).
api: db-up
	cd backend && uvicorn sfrentals.api.app:app --reload --port 8000

web:
	cd frontend && npm run dev

# Full stack via compose. Browse http://localhost:8080.
up:
	docker compose up -d --build

down:
	docker compose down

# --- tests ---------------------------------------------------------------
# db-backed backend tests use the compose `db` service.
test-backend: db-up
	cd backend && python -m pytest -q

test-frontend:
	cd frontend && npm run test && npm run build

# Full regression gate: fails on any backend/frontend/build failure.
test: test-backend test-frontend

# Playwright pass against a running server (default :5173). Seeded by default;
# `make verify-ui EMPTY=1` asserts the empty-DB state instead.
verify-ui:
	cd frontend && VERIFY_EMPTY=$(EMPTY) node scripts/verify-ui.mjs $(BASE)

# Adversarial UI stress pass: filter matrix, rapid interaction, listings edge
# cases, URL history, an induced API outage + recovery, extreme viewports, soak.
# Bounces the `api` container; `STRESS_NO_OUTAGE=1` skips that scenario.
stress-ui:
	cd frontend && STRESS_NO_OUTAGE=$(STRESS_NO_OUTAGE) node scripts/stress-ui.mjs $(BASE)
