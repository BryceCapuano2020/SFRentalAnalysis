# deploy/

Infra for the current local/compose setup (`launchd/`, `backup/backup.sh` —
live today) plus artifacts prepared ahead of moving Postgres + `api` + `web`
to a cloud VPS with the Mac scraper writing to it remotely. The four below
are **PROVISIONING-GATED — apply during VPS setup, not auto-run**: nothing in
the running system references them yet. See `REVIEW.md` #5–#7 and
`LAUNCH_HARDENING_REVIEW.md` #2 for the findings that motivated each.

| Artifact | Closes | Apply when |
|---|---|---|
| [`caddy/README.md`](caddy/README.md) | site launches over plain HTTP, no TLS | VPS exists; before exposing the site publicly (first prod `up`) |
| [`tailscale/README.md`](tailscale/README.md) | Mac→cloud DB traffic is unencrypted/unrestricted | VPS exists; before pointing the scraper's `DATABASE_URL` at it |
| [`db/roles.sql`](db/roles.sql) | one superuser role does DDL + writes + reads | Once, against the provisioned DB, after its first `runner migrate` |
| [`backup/offsite.md`](backup/offsite.md) (+ optional `backup/offsite-sync.sh`) | nightly dumps live only on the same Mac they'd need to survive | Once an offsite remote/second host is chosen |

Order of operations at provisioning: bring up Postgres on the VPS -> run
`sfrentals.runner migrate` once (creates the schema) -> apply `db/roles.sql`
-> wire the tailnet per `tailscale/README.md` -> flip `DATABASE_URL`s to the
tailnet address + least-privilege roles -> point backups offsite per
`backup/offsite.md` -> put the site behind TLS per `caddy/README.md` before
announcing it publicly.

**The Mac's `com.sfrentals.scrape` launchd agent is the sole prod scraper,**
writing to the VPS over the tailnet set up above. The VPS itself runs only
`db` + `api` + `web` (`docker-compose.prod.yml`); its container `scraper`
service must stay profile-gated off — never enable it (`--profile scraper` /
`COMPOSE_PROFILES=scraper`) on the VPS. Running the container scraper and the
Mac agent against the same database at once double-writes: double
Craigslist volume (ban risk), double LLM spend, interleaved `scrape_runs`.

[`hardening.md`](hardening.md) is different: container hardening (non-root,
resource limits, healthchecks, digest pins, log caps) already applied in
`docker-compose.yml`/`Dockerfile`s, plus patch-cadence and deploy-key-perms
runbook notes.
