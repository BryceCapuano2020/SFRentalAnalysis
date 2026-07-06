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

## Firewall: only 80/443 reach the VPS from the internet

Referenced from `deploy/caddy/README.md` #5 — this is that content.

**What should be internet-published on the VPS**, per
`docker-compose.prod.yml`: only `caddy`'s `80`/`443`. `api` has
`ports: !override []`, `web` has no host port at all in prod (Caddy ->
`web:8080` over the compose network only), and `db` is never published to
the internet — it binds `127.0.0.1:5432` in the base file for local dev and,
once the tailnet is wired per `deploy/tailscale/README.md`, only the
tailnet interface (`listen_addresses`) for the Mac scraper. Nothing else
should ever get a host port added.

**The gotcha: Docker bypasses `ufw` (and most host firewalls) for published
ports.** Docker manages its own `iptables`/`nftables` rules (`DOCKER`,
`DOCKER-USER` chains) to implement `ports:` publishing, and those rules are
inserted with higher precedence than `ufw`'s. A `ufw deny 5432` or `ufw allow
from <cidr> to any port 8000` does **not** do what it looks like — if a
service's compose entry publishes a host port, Docker's own NAT/forward
rules answer the connection before `ufw`'s chain is ever consulted. This has
bitten enough people that it's a known Docker/ufw issue, not a config
mistake specific to this repo.

**Guidance: don't fight it — rely on not publishing the port at all**, which
is what this repo already does (`!override []` on `api`/`web` above, `db`
never gets a `ports:` entry in prod). That's a real guarantee — no docker
rule to bypass if there's no published port to bypass it with. Do **not**
assume adding a `ufw` rule for `5432`/`8000` protects anything in prod; it
doesn't, and its absence is not a gap because those ports were never
published there to begin with.

If a host firewall is still wanted for defense-in-depth on ports Docker
*does* publish (80/443, or 22 for SSH), add the rules to the **`DOCKER-USER`**
chain, not `ufw`'s default chain — `DOCKER-USER` is evaluated before
Docker's own forwarding rules and is the documented hook point for
host-level policy over containers:

```sh
# Example: still restrict SSH (22) to a known source even though it's not
# compose-managed. Docker-published ports (80/443) generally shouldn't be
# restricted this way — the whole tailnet/public internet needs them.
sudo iptables -I DOCKER-USER -p tcp --dport 22 -s <trusted-cidr> -j ACCEPT
sudo iptables -I DOCKER-USER -p tcp --dport 22 -j DROP
```

**Verify after every `up`** that only 80/443 are actually reachable from
outside — don't just trust the compose file:

```sh
# From the VPS itself: confirm compose's view of published ports.
docker compose -f docker-compose.yml -f docker-compose.prod.yml ps
# PORTS column should show 0.0.0.0:80->80, 0.0.0.0:443->443 on caddy only —
# db/api/web should show no host-side mapping.

# Cross-check per container (catches a stray host port a future compose
# edit might reintroduce):
docker port sfrentalanalysis-db-1
docker port sfrentalanalysis-api-1
docker port sfrentalanalysis-web-1
docker port sfrentalanalysis-caddy-1

# Or, listening sockets host-wide (needs iproute2, usually preinstalled):
ss -tlnp
```

`ss -tlnp` (or `sudo netstat -tlnp`) is the ground truth for what's actually
bound and listening on the host's interfaces — run it once from a machine
*outside* the VPS too (e.g. `nc -zv <vps-public-ip> 5432`, expect
connection refused/timeout) since `ss` alone can't distinguish "bound to
127.0.0.1" from "bound to 0.0.0.0" reachability at a glance.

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

## `.env` file permissions

`.env` holds `POSTGRES_PASSWORD`, the `SFR_*_PASSWORD` role secrets, and
`ANTHROPIC_API_KEY` — same sensitivity class as the SSH key above, so mirror
the same fix: tighten it off the world/group-readable default left by `cp`.

```sh
chmod 600 .env
ls -l .env   # confirm: -rw-------
```

Run this right after `cp .env.example .env` (Quickstart, README.md), on the
Mac and on the VPS both — anywhere the file is populated with real secrets.
