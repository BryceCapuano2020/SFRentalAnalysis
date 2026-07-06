# Tailscale: encrypt + isolate the Mac -> VPS write path

**PROVISIONING-GATED — apply during VPS setup, not auto-run.** Nothing in this
repo installs or configures Tailscale; this is a runbook for wiring the Mac
scraper to the VPS Postgres once the VPS exists (REVIEW.md #5).

Goal: the scraper's write path (`Mac -> VPS:5432`) never touches the public
internet — it rides an encrypted WireGuard tailnet, and Postgres itself
refuses connections from anywhere else.

The Mac's `com.sfrentals.scrape` launchd agent is the sole prod scraper; it
writes to the VPS over this tailnet. The VPS's container `scraper` service
(`docker-compose.prod.yml`) must stay profile-gated off — do not run it
alongside the Mac agent. Two scrapers writing to the same database at once
double-writes: double Craigslist volume (ban risk), double LLM spend,
interleaved `scrape_runs`.

## 1. Install + join the tailnet

On both the Mac and the VPS:

```sh
# macOS
brew install tailscale
sudo tailscale up

# VPS (Debian/Ubuntu)
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
```

Each device authenticates once (browser SSO) and gets a stable `100.x.y.z`
address on the `100.64.0.0/10` CGNAT range, plus MagicDNS name
(`<device>.<tailnet>.ts.net`). Note the VPS's tailnet IP/name — that's what
the scraper's `DATABASE_URL` will point at.

## 2. ACL: restrict to Mac -> VPS:5432

Default tailnet ACLs allow all devices to reach all devices. Tighten via the
Tailscale admin console (Access Controls), tagging the two devices first:

```sh
sudo tailscale up --advertise-tags=tag:sfrentals-mac     # on the Mac
sudo tailscale up --advertise-tags=tag:sfrentals-vps     # on the VPS
```

Then in the ACL policy (HuJSON), scope traffic to just the DB port:

```jsonc
{
  "tagOwners": {
    "tag:sfrentals-mac": ["autogroup:admin"],
    "tag:sfrentals-vps": ["autogroup:admin"],
  },
  "acls": [
    // Mac scraper -> VPS Postgres only. No other tailnet device, no other port.
    {"action": "accept", "src": ["tag:sfrentals-mac"],
     "dst": ["tag:sfrentals-vps:5432"]},
  ],
}
```

Everything else on the tailnet is denied by default once any ACL rule exists
(no implicit allow-all fallback). Add SSH-to-VPS separately if needed.

## 3. Postgres: listen on the tailnet interface only

In `postgresql.conf` on the VPS:

```
listen_addresses = 'localhost,100.x.y.z'   # VPS's tailnet IP only — no 0.0.0.0
```

In `pg_hba.conf`, allow only the tailnet CIDR (not the VPS's public IP range):

```
# TYPE  DATABASE  USER   ADDRESS          METHOD
host    sfrentals sfr_writer  100.64.0.0/10   scram-sha-256
host    sfrentals sfr_api     127.0.0.1/32    scram-sha-256   # local, api runs on-box
```

Reload (`pg_ctl reload` / `systemctl reload postgresql`) after editing either
file. A connection attempt from the VPS's public IP now gets refused at the
network layer, before Postgres even evaluates credentials.

## 4. App DSN: require TLS

Point the Mac scraper's `DATABASE_URL` (env, not committed) at the VPS's
tailnet address with `sslmode=require`:

```
DATABASE_URL=postgresql://sfr_writer:<password>@100.x.y.z:5432/sfrentals?sslmode=require
```

Tailscale already encrypts the transport (WireGuard), so `sslmode=require`
here is defense-in-depth against a misconfigured route rather than the sole
guard — but psycopg honors it and it costs nothing to require.

## Alternative: managed Postgres (Neon / Supabase)

If self-hosting Postgres on the VPS is more ops burden than wanted, a managed
provider folds TLS + automated backups + role management into the platform:

- Connections are TLS-only by default (`sslmode=require` enforced server-side).
- Point-in-time backups replace `deploy/backup/` entirely.
- Role/grant SQL in `deploy/db/roles.sql` still applies as-is — same `CREATE
  ROLE` + `GRANT` statements, run against the provider's connection string.
- No Tailscale needed: the DSN is the only secret, and the provider's network
  boundary replaces the tailnet ACL.

Trade-off: no host-side control over `listen_addresses`/`pg_hba.conf`, and a
recurring cost instead of a VPS you already pay for. Worth it if the ops time
saved exceeds the price delta.
