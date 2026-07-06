# Caddy: TLS edge for the public site

**PROVISIONING-GATED — apply during VPS setup, not auto-run.** This closes
the "no TLS/edge-termination plan exists" P0 (`LAUNCH_HARDENING_REVIEW.md`
#2): today `frontend/nginx.conf` serves plain HTTP, which is "Not Secure" in
every browser and gives an on-path attacker response-injection, undermining
the CSP already shipped.

Goal: Caddy sits in front of `web` (nginx), is the only service with a
published host port, and gets a Let's Encrypt cert automatically — no manual
certbot/cron.

## 1. Point DNS at the VPS

Before bringing the stack up, create an A record (and AAAA if the VPS has
IPv6) for the domain you'll use, pointing at the VPS's public IP:

```
rentals.example.com.   A       203.0.113.10
rentals.example.com.   AAAA    2001:db8::10   # if applicable
```

Let's Encrypt's HTTP-01 challenge (what Caddy uses by default) needs this to
already resolve *before* first start, or the cert issuance fails.

## 2. Set `SITE_DOMAIN` / `ACME_EMAIL`

In the VPS's `.env` (see `.env.example`):

```
SITE_DOMAIN=rentals.example.com
ACME_EMAIL=you@example.com
```

`docker-compose.prod.yml` hard-fails startup if either is unset (same `:?`
guard pattern as `POSTGRES_PASSWORD`). The email is only used for Let's
Encrypt renewal/expiry notices — not shown to visitors.

## 3. Bring up the stack

```sh
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

`caddy` starts, requests a cert for `SITE_DOMAIN` via HTTP-01 (needs port 80
reachable from the internet for that one exchange), then serves HTTPS on
443 and redirects HTTP -> HTTPS automatically. `web` no longer publishes a
host port in this override — `caddy` is the only internet-facing service;
confirm with `docker compose -f docker-compose.yml -f docker-compose.prod.yml
config` (grep for `ports:` under each service) or `docker port <container>`
against a running stack.

## 4. Certs persist — no cron needed

Caddy renews automatically in the background well before expiry. The only
requirement is that the `caddy_data` volume (account key + certs) survives
restarts/redeploys — it's a named volume in `docker-compose.prod.yml`, not a
container-local path, so `docker compose down` (without `-v`) and
`up -d --build` on a new image keep it. **Never `docker compose down -v`** or
manually `docker volume rm caddy_data` — Let's Encrypt rate-limits repeated
issuance for the same domain (5 certs/week), so losing this volume repeatedly
can lock you out of re-issuing for a while.

## 5. Firewall: only 80/443 inbound

Docker publishes bypass `ufw`/host firewall rules by writing directly to
`iptables` (`DOCKER-USER` chain precedence) — see `deploy/hardening.md`. Two
things to verify on the VPS:

- Only `caddy`'s `80`/`443` are published (confirmed above); `web`/`api`/`db`
  are not reachable from outside the compose network.
- If you still run a host firewall for defense-in-depth, add rules to the
  `DOCKER-USER` chain (not the default `ufw` chain, which Docker's rules take
  precedence over) restricting inbound to 80/443/22.

## 6. nginx trusts only Caddy for the real client IP

`frontend/nginx.conf`'s `limit_req_zone $binary_remote_addr` rate-limits
per visitor IP. Once Caddy fronts nginx, nginx would otherwise see every
request as coming from Caddy's container address, collapsing all visitors
into one rate-limit bucket. `nginx.conf` sets:

```
real_ip_header X-Forwarded-For;
real_ip_recursive on;
set_real_ip_from 172.28.0.0/16;   # docker-compose.prod.yml's fixed compose subnet
```

`docker-compose.prod.yml` pins the default network to `172.28.0.0/16`
(`networks.default.ipam`) specifically so this trust range is deterministic
instead of a Compose-assigned subnet that can shift between `up`s. Don't
widen this to `0.0.0.0/0` — that would let internet clients spoof
`X-Forwarded-For` and bypass rate limiting entirely.

## Files

- [`Caddyfile`](Caddyfile) — the edge config: `{$SITE_DOMAIN}` site block,
  automatic HTTPS, `reverse_proxy` to `web:8080` (nginx's internal
  nginx-unprivileged listen port).
- `docker-compose.prod.yml` — `caddy` service (pinned `caddy:2.9-alpine`
  digest, `80`/`443` published, `caddy_data`/`caddy_config` named volumes,
  `depends_on: web`) + `web: ports: !override []` + the fixed-subnet
  `networks.default`.
