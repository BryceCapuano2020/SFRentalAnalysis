# Dead-man's-switch heartbeats

Closes `LAUNCH_HARDENING_REVIEW.md` #1 (Ops/Infra, P1): every health signal in
this system is passive today (renders on the site, or sits in `scrape_runs`)
-- a dead Mac scraper, a logged-out `claude` CLI, failed DB writes, or a
stalled backup all fail **silently**. The owner only finds out by manually
looking.

This is the fix: two independent heartbeat pings to an external monitor
(healthchecks.io or cronitor, free tier). A **missed** ping (monitor-side) is
what alerts -- this survives total process/network/host death, unlike
anything raised in-process. Both are optional (unset = no-op, dev/local
unaffected) and fail-safe (a ping that itself errors never breaks the scrape
cycle or the backup it's watching).

## Convention

Pinging `<url>` signals success; pinging `<url>/fail` signals failure -- so a
hard failure alerts fast via the explicit `/fail` hit, not only once the
schedule's grace period lapses waiting for a heartbeat that never comes.

## Set up two checks

Create two checks in healthchecks.io (or cronitor):

1. **Scrape** -- period ~2h (matches `scrape_interval_hours`/the launchd
   `StartInterval` in `com.sfrentals.scrape.plist`), grace ~30-60min (image
   fetch + LLM gating can stretch a cycle).
2. **Backup** -- period 1 day (matches the 03:30 Mac `com.sfrentals.backup`
   cadence and the VPS `sfrentals-backup.timer`'s `03:30` `OnCalendar`),
   grace ~1-2h.

Each check gives you a ping URL (`https://hc-ping.com/<uuid>` or your
cronitor equivalent).

## Where the URLs go

- **`SCRAPE_HEARTBEAT_URL`** -- set in the Mac's scrape launchd agent, since
  the Mac is the sole prod scraper (`deploy/launchd/com.sfrentals.scrape.plist`
  `EnvironmentVariables`, alongside the existing `SCAM_LLM_BACKEND`). Re-run
  `make schedule-install` (or edit the installed plist directly under
  `~/Library/LaunchAgents/`) after adding it, then `launchctl kickstart` or
  wait for the next natural fire to confirm the check goes green.
- **`BACKUP_HEALTHCHECK_URL`** -- set on whichever host actually protects
  prod: the VPS's `sfrentals-backup.timer` (see
  `deploy/backup/systemd/sfrentals-backup.service`'s `Environment=` lines,
  same place `COMPOSE_FILES`/`BACKUP_DIR` are set) -- that's the backup that
  matters (`deploy/README.md` explains why the Mac's local dev backup isn't
  it). Add it there and `sudo systemctl daemon-reload`.

Both env vars also work unchanged wherever `backup.sh` or the scrape runner
run (e.g. local `.env` for a quick manual test against a real healthchecks.io
check) -- see `.env.example`.

## Why this is the whole ballgame

Until these two checks are created and wired up, there is genuinely **no**
outbound notification anywhere in this system -- this is the only thing
standing between a silent multi-week failure (dead scraper, expired `claude`
CLI login, wedged backup) and an actual notification reaching the owner.
