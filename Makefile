.PHONY: help db-up db-down migrate scrape-once test test-backend

help:
	@echo "db-up        Start the Postgres/PostGIS container"
	@echo "db-down      Stop and remove the db container"
	@echo "migrate      Apply DB migrations + seed neighborhoods"
	@echo "scrape-once  Run a single scrape cycle now"
	@echo "test         Run the backend test suite (needs db up)"

db-up:
	docker compose up -d db

db-down:
	docker compose down

migrate:
	cd backend && python -m sfrentals.runner migrate

scrape-once:
	cd backend && python -m sfrentals.runner once

# Backend tests. db-backed tests use the compose `db` service.
test-backend: db-up
	cd backend && python -m pytest -q

# Aggregate target; later milestones extend with frontend tests.
test: test-backend
