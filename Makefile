.PHONY: help db-up db-down migrate scrape-once backfill-reposts seed-demo purge-demo api web up down \
        test test-backend test-frontend verify-ui stress-ui \
        schedule-install schedule-uninstall schedule-status

help:
	@echo "db-up         Start the Postgres/PostGIS container"
	@echo "db-down       Stop and remove the db container"
	@echo "migrate       Apply DB migrations + seed neighborhoods"
	@echo "scrape-once   Run a single scrape cycle now"
	@echo "backfill-reposts  Group existing active duplicate listings (one-off, idempotent)"
	@echo "seed-demo     Seed synthetic demo data (--wipe to replace: make seed-demo ARGS=--wipe)"
	@echo "purge-demo    Delete only synthetic rows, leaving any real data untouched"
	@echo "api           Run the analytics API locally (uvicorn, port 8000)"
	@echo "web           Vite dev server against the real API (port 5173)"
	@echo "up / down     Bring the full stack (db+api+web) up / down (web on :8080)"
	@echo "test          Backend pytest + frontend vitest + production build"
	@echo "verify-ui     Playwright UI pass (seeded; EMPTY=1 for empty-state)"
	@echo "stress-ui     Adversarial UI stress pass (STRESS_NO_OUTAGE=1 skips outage)"
	@echo "schedule-install    Install the host-side 2h scrape launchd agent"
	@echo "schedule-uninstall  Remove the scrape launchd agent"
	@echo "schedule-status     Print the agent state + tail its log"

db-up:
	docker compose up -d db

db-down:
	docker compose down

migrate:
	cd backend && python -m sfrentals.runner migrate

scrape-once:
	cd backend && python -m sfrentals.runner once

# One-off, idempotent: group existing active duplicates that predate concurrent
# repost matching. Safe to re-run.
backfill-reposts:
	cd backend && python -m sfrentals.runner backfill-reposts

# Idempotent synthetic demo data. `make seed-demo ARGS=--wipe` to replace.
# SEED_DEMO_ALLOWED gates seed_demo.py itself: set here so the deliberate `make`
# invocation just works, while any unexpected/direct invocation against a real
# DATABASE_URL (e.g. prod, which never sets this) still refuses outright.
seed-demo:
	cd backend && SEED_DEMO_ALLOWED=1 python -m sfrentals.seed_demo $(ARGS)

# Delete only is_synthetic rows (all seeded tables); real data untouched.
purge-demo:
	cd backend && SEED_DEMO_ALLOWED=1 python -m sfrentals.seed_demo --purge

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

# --- host-side scrape schedule (launchd) ---------------------------------
# The cycle runs on the host (not the docker scraper) so the stage-2 scam gate
# can use the host `claude` CLI on your subscription login. Fires every 2h.
SCHED_LABEL := com.sfrentals.scrape
SCHED_PLIST := $(HOME)/Library/LaunchAgents/$(SCHED_LABEL).plist

# Render the template with this repo path, home, and the dir holding `claude`,
# then (re)bootstrap into the per-user GUI domain.
schedule-install:
	@command -v claude >/dev/null || { echo "claude CLI not on PATH"; exit 1; }
	@mkdir -p $(HOME)/Library/LaunchAgents $(HOME)/Library/Logs
	@sed -e 's#__REPO__#$(PWD)#g' \
	     -e 's#__HOME__#$(HOME)#g' \
	     -e 's#__CLAUDE_DIR__#'"$$(dirname $$(command -v claude))"'#g' \
	     deploy/launchd/$(SCHED_LABEL).plist > $(SCHED_PLIST)
	@launchctl bootout gui/$$(id -u)/$(SCHED_LABEL) 2>/dev/null || true
	@launchctl bootstrap gui/$$(id -u) $(SCHED_PLIST)
	@echo "installed $(SCHED_LABEL) (every 2h) -> $(SCHED_PLIST)"

schedule-uninstall:
	@launchctl bootout gui/$$(id -u)/$(SCHED_LABEL) 2>/dev/null || true
	@rm -f $(SCHED_PLIST)
	@echo "removed $(SCHED_LABEL)"

schedule-status:
	@launchctl print gui/$$(id -u)/$(SCHED_LABEL) 2>/dev/null \
	  | grep -E 'state|program|run interval|PID|exit code|arguments' \
	  || echo "$(SCHED_LABEL) not loaded"
	@echo "--- last log lines ($(HOME)/Library/Logs/sfrentals-scrape.log) ---"
	@tail -n 20 $(HOME)/Library/Logs/sfrentals-scrape.log 2>/dev/null || echo "(no log yet)"
