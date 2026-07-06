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

## 5. Disable key expiry on both nodes — or this silently kills the write path

**Default Tailscale node keys expire after ~180 days.** When a key expires,
that device drops off the tailnet — no crash, no error in this app, just
silent packet loss on the Mac -> VPS route. Since the scraper only *writes*
(the site's read path is `api`/`web` on the VPS, unaffected), the failure
mode is specifically: the Mac's `com.sfrentals.scrape` launchd agent keeps
firing every 2h, keeps scraping Craigslist, and then fails to reach Postgres
on every single run — the scrape volume/LLM spend still happens, but nothing
lands in the DB and the site goes stale. This is exactly the unattended
time-bomb this project is exposed to: nobody is watching a VPS console at
11pm six months from now when the key quietly lapses.

**Disable expiry for both the Mac and VPS devices**, in the Tailscale admin
console (Machines tab, click each device's `...` menu -> "Disable key
expiry") — do this for both nodes, not just one, right after `tailscale up`
on each in step 1 above. Alternatively, generate the initial auth key with
expiry disabled up front (Settings -> Keys -> Generate auth key -> uncheck
"Expiry", or tag the device so an ACL `autoApprovers`/tagged-device policy
exempts it) so it never needs a manual console visit at all. Either way,
confirm both devices show "Key expiry: Disabled" in the admin console before
moving on — this is a two-minute checkbox click per device, not a one-time
setting that happens automatically.

**Add this to the provisioning checklist** (`deploy/README.md`'s order of
operations, right after "wire the tailnet"): disable key expiry on both
nodes before flipping `DATABASE_URL` to the tailnet address, so the write
path being stood up doesn't start a 180-day countdown on day one.

**How this shows up if missed:** a dead tailnet looks identical to a dead
scraper from the DB's point of view — `scrape_runs` simply stops getting new
rows. The scrape heartbeat in `deploy/monitoring.md`
(`SCRAPE_HEARTBEAT_URL`, ~2h period) is the fastest signal: the ping happens
*after* a successful scrape cycle including the DB write, so a lapsed
tailnet key makes that check go missing/red within one missed interval (or
fire `/fail` if the run gets far enough to know the write failed) — check
that heartbeat's dashboard first, then `tailscale status` on the Mac (a
disabled/expired node shows as such immediately) before assuming the
scraper itself, Craigslist, or the `claude` CLI login is at fault. See
`deploy/incident.md` for the full stale-data triage checklist.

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
