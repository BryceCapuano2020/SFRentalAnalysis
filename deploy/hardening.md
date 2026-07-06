# Container hardening

Live today, applied directly in `docker-compose.yml`/`Dockerfile`s (unlike
the PROVISIONING-GATED artifacts above — REVIEW.md P2). Two items below are
runbook notes, not code, and need to be done by hand.

## What's applied

- **Non-root**: `backend` (scraper/api) runs as `appuser` (uid 1000);
  `frontend` serves via `nginxinc/nginx-unprivileged` (uid 101, binds
  `:8080` — no root/setuid needed for the privileged-port bind that
  `nginx:1.27-alpine` would require).
- **Resource limits**: `deploy.resources.limits.memory`/`cpus` per service
  (db 1G/1cpu, api/scraper 512M/0.5cpu, web 128M/0.25cpu). Verified this
  Compose version enforces it under plain `docker compose up` (not just
  Swarm) via `docker inspect --format '{{.HostConfig.Memory}}'`. If a future
  Compose version stops honoring `deploy.resources.limits` outside Swarm,
  mirror the same numbers into the legacy `mem_limit`/`cpus` fields instead.
- **Healthchecks**: `api` hits `/health` via stdlib `urllib`
  (`python:3.12-slim` has no curl/wget); `web` hits `/` via BusyBox
  `wget --spider`. Both probe `127.0.0.1` explicitly — `localhost` resolves
  to `::1` first inside these containers and neither service binds IPv6, so
  `wget` fails outright on that first attempt (unlike Python's `urllib`,
  which silently retries the next resolved address).
- **Digest-pinned base images**: `postgis/postgis`, `python:3.12-slim`,
  `node:22-alpine`, `nginxinc/nginx-unprivileged:1.27-alpine` pinned to
  `@sha256:...`, human-readable tag kept alongside as a comment. Re-resolve
  per the patch cadence below.
- **Log caps**: `json-file` driver, `max-size: 10m`, `max-file: 3` on every
  service — bounds worst-case log disk use to ~30MB/service regardless of a
  restart-crash loop.
- **No default DB password in prod**: the base compose file falls back to
  `POSTGRES_PASSWORD=sfrentals` for frictionless local dev, but
  `docker-compose.prod.yml` hard-fails `config`/`up` if `POSTGRES_PASSWORD`
  isn't set in the environment/`.env`. Required provisioning step: set a
  strong, unique `POSTGRES_PASSWORD` before bringing up the prod stack.

## Patch cadence

Pinning means base images never drift silently — which also means they never
pick up a security patch without a deliberate bump. Pick one:

- **Cron re-pull + rebuild**: a monthly LaunchAgent (mirroring
  `deploy/launchd/`) that, for each pinned image, runs `docker pull
  <repo>:<tag>` + `docker inspect --format '{{index .RepoDigests 0}}'`,
  diffs against the pinned digest, and on a change updates the
  Dockerfile/compose comment + `docker compose up -d --build`. Manual review
  before rebuild is the point of pinning — don't auto-apply.
- **Watchtower**, run monitor-only (`WATCHTOWER_MONITOR_ONLY=true` or
  `--no-restart`) against this stack, so it notifies on new digests instead
  of swapping pinned images out from under a running stack unattended.

Either way: monthly, or immediately on a published CVE for Postgres/PostGIS,
Python, Node, or nginx.

## Mac deploy/SSH key permissions

Whatever SSH key ends up reaching the VPS (`tailscale/README.md`,
`backup/offsite.md` Option B) must be `chmod 600`. OpenSSH's client refuses a
group/world-readable *private* key outright, but a key left at the macOS
default (often `644`) is still readable by any other local account/process
until tightened:

```sh
chmod 600 ~/.ssh/<vps-deploy-key>
ls -l ~/.ssh/<vps-deploy-key>   # confirm: -rw-------
```

Apply once the VPS is provisioned and the deploy key exists — same gate as
`tailscale/README.md` and `backup/offsite.md`.
