# Incident runbook: "the site is down / looks wrong"

Practical triage for the VPS stack (`db` + `api` + `web` + `caddy`, via
`docker compose -f docker-compose.yml -f docker-compose.prod.yml`) and the
Mac scraper. Commands assume you're SSH'd into the VPS at
`/opt/sfrentals/SFRentalAnalysis` unless marked **(Mac)**. Define once:

```sh
alias dc='docker compose -f docker-compose.yml -f docker-compose.prod.yml'
```

## 1. Quick triage: edge, app, or data?

```sh
curl -sSI https://$SITE_DOMAIN/                      # edge + app alive, TLS valid?
curl -s https://$SITE_DOMAIN/api/meta/last-run        # DB reachable + scrape freshness
dc ps                                                 # all 4 services Up, health "healthy"?
```

| Symptom | Likely layer | Next step |
|---|---|---|
| `curl` to `https://$SITE_DOMAIN/` times out / connection refused | Edge (Caddy / DNS / firewall) | §2, §6 |
| TLS handshake fails / cert errors | Edge (Caddy/ACME) | §6 |
| Site loads, `/api/...` calls fail (500s, spinners that never resolve) | App (`api`/`web`) | §2, §3 |
| Site loads, data is old / "last updated" is stale | Data (scraper not writing) | §7 |
| Everything above looks fine but something's still wrong | Check `dc ps` health column + logs | §2 |

```sh
dc ps --format 'table {{.Name}}\t{{.Status}}\t{{.Health}}'
dc logs --tail=100 caddy
dc logs --tail=100 web
dc logs --tail=100 api
dc logs --tail=100 db
```

## 2. Restart a service (or the whole stack)

```sh
# Single service, in place (keeps others running):
dc restart api

# Recreate a single service (picks up an env/image change, not just a restart):
dc up -d api

# Whole stack, same command used to bring it up initially:
dc up -d --build

# Nuclear but safe (keeps volumes -- pgdata, caddy_data/caddy_config):
dc down && dc up -d --build
```

Never `dc down -v` — that drops named volumes (`pgdata`, `caddy_data`,
`caddy_config`). Losing `caddy_data` mid-incident means re-issuing a cert
under Let's Encrypt's rate limit (5/week/domain) on top of whatever else is
broken — see §6.

## 3. Postgres down / unhealthy

```sh
dc ps db                                    # health column: healthy/unhealthy/starting
dc exec db pg_isready -U sfrentals -d sfrentals
dc logs --tail=200 db
```

`db`'s data lives in the named volume `pgdata` (`/var/lib/postgresql/data`
inside the container) — not a bind mount, so it survives `dc down`
(without `-v`) and image rebuilds. If `db` won't come healthy after a
restart (`dc up -d db`), check disk (§4) first — Postgres refuses writes
and can fail to start cleanly on a full disk. If the DB itself is
corrupted/unrecoverable, this is a restore, not a restart:
**see [`backup/restore.md`](backup/restore.md)** (Step 3, disaster
restore — dumps live in `/var/backups/sfrentals`). Restart `api`/`web`
afterward so connection pools reconnect.

## 4. Disk full

A full disk on the VPS takes Postgres down first (it refuses writes) and
then everything downstream of it.

```sh
df -h /                          # overall disk pressure
docker system df -v              # images/containers/volumes/build-cache breakdown
du -sh /var/backups/sfrentals    # dump accumulation (14-day local prune should cap this)
du -sh /var/lib/docker/containers/*/*-json.log   # shouldn't matter -- see log caps below
```

Safe cleanup, in order of how likely it is to actually help:

```sh
docker image prune -f            # dangling/unused images from old builds -- safe
docker builder prune -f          # build cache -- safe, just slower next build
find /var/backups/sfrentals -name "sfrentals-*.dump" -mtime +14 -delete  # backup.sh already does this on every successful run; only needed if it's stuck failing
```

Container logs are capped by compose already (`json-file`, `max-size: 10m`,
`max-file: 3` per service, `deploy/hardening.md`) — ~30MB/service worst
case, so log growth alone shouldn't fill the disk. If `docker system df`
shows containers/images as the big number, `dc down && dc up -d --build`
after pruning reclaims stopped-container layers too. Don't `docker system
prune -a --volumes` — the `-a`/`--volumes` forms will happily take
`pgdata`/`caddy_data` with them if they're momentarily unreferenced.

## 5. Postgres bloat / VACUUM

The DB only grows — every scrape cycle inserts/updates `listings` +
`price_history`, and `listings_archive`/`price_history_archive`
(`deploy/maintenance.md`) hold the retained-but-delisted rows. Autovacuum
handles routine bloat by default; check it's actually keeping up before
manually intervening:

```sh
dc exec db psql -U sfrentals -d sfrentals -c "
  SELECT relname, n_dead_tup, n_live_tup, last_autovacuum
  FROM pg_stat_user_tables ORDER BY n_dead_tup DESC LIMIT 10;"
```

`n_dead_tup` much larger than `n_live_tup`, or `last_autovacuum` far in the
past on a hot table (`listings`, `price_history`), means autovacuum isn't
keeping pace with the scrape cycle's update volume. Manual intervention:

```sh
dc exec db psql -U sfrentals -d sfrentals -c "VACUUM (ANALYZE) listings;"
dc exec db psql -U sfrentals -d sfrentals -c "VACUUM (ANALYZE) price_history;"
```

If the tables themselves (not just dead tuples) are the growing concern —
i.e. the live working set is large, not just bloated — that's a retention
question, not a VACUUM one: run `deploy/maintenance.md`'s archival
(`python -m sfrentals.maintenance --days 365 --apply`) to move aged-out
delisted listings into the `*_archive` tables first, then VACUUM.

## 6. TLS / HTTPS broken

Caddy renews automatically — this section is for when it visibly hasn't.

```sh
dc logs --tail=200 caddy | grep -i -E 'error|acme|certificate'
curl -sSI http://$SITE_DOMAIN/     # HTTP should 301/308 -> https, not hang/refuse
```

Checklist:

- **DNS**: does `$SITE_DOMAIN` still resolve to this VPS's IP
  (`dig +short $SITE_DOMAIN`)? A DNS change breaks HTTP-01 renewal silently.
- **ACME rate limits**: Let's Encrypt caps issuance at 5 certs/week/domain
  (`deploy/caddy/README.md`). Repeated `caddy_data` loss (see below) or
  rapid `dc down -v`/`up` cycles can burn through this — Caddy's logs will
  say so explicitly (`rateLimited` in the ACME error).
- **`caddy_data` volume**: the account key + certs live in the named volume
  `caddy_data` (`docker-compose.prod.yml`), not on a bind mount. Confirm it
  still exists and is attached: `docker volume inspect
  sfrentalanalysis_caddy_data`. If it's gone, Caddy will re-issue from
  scratch on next start (subject to the rate limit above) —
  **never `dc down -v`** or `docker volume rm` it (`deploy/caddy/README.md`).
- **Port 80 reachable**: HTTP-01 needs port 80 open from the public
  internet for the challenge. Re-verify per `deploy/hardening.md`'s firewall
  section (`dc ps`, `docker port`, `ss -tlnp`) that nothing changed there.

## 7. Stale data / scraper not writing

The site's freshness comes entirely from the Mac's `com.sfrentals.scrape`
launchd agent (every ~2h) writing over the tailnet to the VPS's Postgres —
the VPS's own container `scraper` service is profile-gated off and should
stay that way (`deploy/README.md`). "Last updated" going stale
(`/api/meta/last-run` on the site, or the homepage freshness indicator) has
four distinct causes — check in this order, fastest signal first:

1. **Scrape heartbeat** (`deploy/monitoring.md`): if `SCRAPE_HEARTBEAT_URL`
   is configured, check the healthchecks.io/cronitor dashboard first — a
   missed ping or explicit `/fail` narrows this immediately without SSH'ing
   anywhere.
2. **Is the Mac even on and awake?** launchd agents don't fire while the
   Mac is asleep/off. Check `pmset -g log | grep -i wake` **(Mac)** or just
   whether the Mac has been reachable at all recently.
3. **Is the tailnet up?** **(Mac)** `tailscale status` — look for the VPS
   node and confirm it's not offline/expired. A lapsed Tailscale key
   (`deploy/tailscale/README.md` #5) silently drops the Mac off the tailnet;
   the scraper still runs and still hits Craigslist, it just can't reach
   Postgres. Confirm both nodes still show "Key expiry: Disabled" in the
   Tailscale admin console.
4. **Is `claude` CLI still logged in?** **(Mac)** the scrape log at
   `~/Library/Logs/sfrentals-scrape.log` is the single combined stdout+stderr
   for `com.sfrentals.scrape` — tail it for the actual error:
   `tail -100 ~/Library/Logs/sfrentals-scrape.log`. An expired CLI login
   (`SCAM_LLM_BACKEND=claude-cli`) fails loudly there (distinct from a DB
   connection error).
5. **Is Postgres actually reachable from the Mac?** **(Mac)** once tailnet +
   CLI are ruled out, a manual connectivity check:
   `psql "$DATABASE_URL" -c 'select 1;'` (or let the next scheduled run's
   log speak for itself) tests the last hop directly.

Force a manual cycle to test a fix **(Mac)** rather than waiting up to 2h
for the next natural fire:

```sh
launchctl kickstart -k gui/$(id -u)/com.sfrentals.scrape
tail -f ~/Library/Logs/sfrentals-scrape.log
```
