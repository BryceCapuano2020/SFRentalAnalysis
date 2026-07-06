# deploy/

Infra for the current local/compose setup (`launchd/`, `backup/backup.sh`,
`db/roles.sql` — live today) plus artifacts prepared ahead of moving
Postgres + `api` + `web` to a cloud VPS with the Mac scraper writing to it
remotely. The three below are **PROVISIONING-GATED — apply during VPS setup,
not auto-run**: nothing in the running system references them yet. See
`REVIEW.md` #5–#7 and `LAUNCH_HARDENING_REVIEW.md` #2 for the findings that
motivated each.

| Artifact | Closes | Apply when |
|---|---|---|
| [`caddy/README.md`](caddy/README.md) | site launches over plain HTTP, no TLS | VPS exists; before exposing the site publicly (first prod `up`) |
| [`tailscale/README.md`](tailscale/README.md) | Mac→cloud DB traffic is unencrypted/unrestricted | VPS exists; before pointing the scraper's `DATABASE_URL_WRITER` at it |
| [`backup/systemd/`](backup/systemd/README.md) | prod DB (VPS, `docker-compose.prod.yml`) had **zero** backup coverage — `backup.sh` + the Mac's LaunchAgent only ever touched the dev DB | VPS exists; install + first verified restore before calling backups done |
| [`backup/offsite.md`](backup/offsite.md) (+ optional `backup/offsite-sync.sh`) | dumps live only on the same VPS as the DB they'd need to survive | Once the VPS backup timer above is installed and an offsite remote/second host is chosen |
| [`monitoring.md`](monitoring.md) | **zero** outbound alerting -- every failure (dead scraper, expired CLI login, wedged backup) fails silently today | Anytime -- cheap, optional, no infra dependency; do it now, don't wait for the VPS |

**[`db/roles.sql`](db/roles.sql)** is wired, not provisioning-gated: compose
(`docker-compose.yml`/`.prod.yml`) and `backend/sfrentals/config.py` already
point `api`/`scraper` at the `sfr_api`/`sfr_writer`/`sfr_migrate` roles it
creates (`DATABASE_URL_API`/`_WRITER`/`_MIGRATE`, each falling back to
`DATABASE_URL` when unset). Applying the SQL against a given database is
still a manual one-time step, same as `runner migrate`:
```sh
docker compose exec -T db psql -U sfrentals -d sfrentals -f - < deploy/db/roles.sql
```
Re-run it any time after a schema change that adds a table/matview (every
statement is idempotent). See the file's header for the real-password
invocation (`-v api_pw=... -v writer_pw=... -v migrate_pw=...`).

Order of operations at provisioning: bring up Postgres on the VPS -> run
`sfrentals.runner migrate` once (creates the schema) -> apply `db/roles.sql`
with real passwords (`SFR_API_PASSWORD`/`SFR_WRITER_PASSWORD`/
`SFR_MIGRATE_PASSWORD`) -> wire the tailnet per `tailscale/README.md`,
**disabling key expiry on both the Mac and VPS nodes** (tailscale/README.md
#5 — a lapsed key silently kills the scraper's write path) -> flip
`DATABASE_URL_WRITER`/`DATABASE_URL_MIGRATE` (Mac agent + one-off `runner
migrate`) and the VPS `api` service's `DATABASE_URL`/`DATABASE_URL_MIGRATE`
to the tailnet address, already on the least-privilege roles -> install
`backup/systemd/` and run the `backup/restore.md` drill against a real dump
-> point backups offsite per `backup/offsite.md` -> put the site behind TLS
per `caddy/README.md` before announcing it publicly. If anything goes wrong
at any point after launch, see [`incident.md`](incident.md) for triage.

**Backups, concretely:** `deploy/backup/backup.sh` is the same script on
both hosts, pointed at different compose files via `COMPOSE_FILES`. The
Mac's `com.sfrentals.backup` LaunchAgent runs it against the local
`docker-compose.yml` dev DB only — it is not, and never was, a production
backup. The VPS's `sfrentals-backup.timer` (systemd, see
`backup/systemd/README.md`) is what actually protects the live prod DB
(`docker-compose.yml` + `docker-compose.prod.yml`). Don't conflate the two.

**The Mac's `com.sfrentals.scrape` launchd agent is the sole prod scraper,**
writing to the VPS over the tailnet set up above. The VPS itself runs only
`db` + `api` + `web` (`docker-compose.prod.yml`); its container `scraper`
service must stay profile-gated off — never enable it (`--profile scraper` /
`COMPOSE_PROFILES=scraper`) on the VPS. Running the container scraper and the
Mac agent against the same database at once double-writes: double
Craigslist volume (ban risk), double LLM spend, interleaved `scrape_runs`.

[`hardening.md`](hardening.md) is different: container hardening (non-root,
resource limits, healthchecks, digest pins, log caps) already applied in
`docker-compose.yml`/`Dockerfile`s, plus patch-cadence, deploy-key-perms, and
firewall/`ufw`-vs-Docker runbook notes.

[`incident.md`](incident.md) is the "site is down" runbook — live today, not
provisioning-gated: triage checklist for edge/app/data failures, disk full,
Postgres bloat, TLS breakage, and stale-data/dead-scraper symptoms, with the
actual commands for this stack.
