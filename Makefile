.PHONY: help db-up db-down migrate scrape-once api test test-backend

help:
	@echo "db-up        Start the Postgres/PostGIS container"
	@echo "db-down      Stop and remove the db container"
	@echo "migrate      Apply DB migrations + seed neighborhoods"
	@echo "scrape-once  Run a single scrape cycle now"
	@echo "api          Run the analytics API locally (uvicorn, port 8000)"
	@echo "test         Run the backend test suite (needs db up)"

db-up:
	docker compose up -d db

db-down:
	docker compose down

migrate:
	cd backend && python -m sfrentals.runner migrate

scrape-once:
	cd backend && python -m sfrentals.runner once

# Local API dev server. Expects db up + migrated (make db-up migrate).
api: db-up
	cd backend && uvicorn sfrentals.api.app:app --reload --port 8000

# Backend tests. db-backed tests use the compose `db` service.
test-backend: db-up
	cd backend && python -m pytest -q

# Aggregate target; later milestones extend with frontend tests.
test: test-backend
