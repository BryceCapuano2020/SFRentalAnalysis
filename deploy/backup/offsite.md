# Off-box backup shipping

**PROVISIONING-GATED — apply during VPS setup, not auto-run.** `backup.sh`
today only writes to `~/SFRentalBackups` on the same Mac that runs the
scraper — one disk failure loses both the live DB and every dump (REVIEW.md
#7 remainder). This documents shipping those dumps somewhere else; nothing
here is scheduled or wired in yet.

## What exists today

`deploy/backup/backup.sh`, run nightly at 03:30 by the `com.sfrentals.backup`
LaunchAgent: `pg_dump -Fc` (atomic temp-then-`mv`) into
`~/SFRentalBackups/sfrentals-<timestamp>.dump`, pruning local files older than
14 days. That local retention window is the gap this closes — it protects
against a bad migration or fat-fingered `DELETE`, not against the Mac itself
failing.

## Option A: rclone to object storage

[rclone](https://rclone.org) speaks S3/B2/GCS/etc. with one config. Once the
VPS/cloud provider is chosen:

```sh
brew install rclone
rclone config          # add a remote, e.g. name it "sfr-offsite"
```

Sync (not `move` — keep local copies for the 14-day fast-restore window too):

```sh
rclone copy ~/SFRentalBackups sfr-offsite:sfrentals-backups \
  --include "sfrentals-*.dump" --min-age 5m
```

`--min-age 5m` skips a dump still being written by a concurrent backup.sh run.

## Option B: scp to a second host

Simpler if the VPS is already provisioned and object storage feels like
overkill — ship straight to the VPS (or any second machine) over the
Tailscale tailnet (see `deploy/tailscale/README.md`) via `scp`/`rsync`:

```sh
rsync -az ~/SFRentalBackups/ sfrentals-vps.<tailnet>.ts.net:/var/backups/sfrentals/
```

Downside vs. Option A: the "second host" needs its own retention/pruning and
isn't geographically/provider-independent from the VPS it's backing up for.

## Retention offsite

Keep more than the 14-day local window — the local copy is for fast restores,
the offsite copy is the disaster-recovery one:

- Daily dumps: 30 days.
- One dump per month (e.g. the 1st): 12 months.

Either option's remote-side pruning can reuse the same `find -mtime +N`
pattern as `backup.sh`, or the object-storage provider's native lifecycle
rules (S3/B2/GCS all support age-based expiry — cheaper than a cron doing
`rclone delete`).

## Restore-test cadence

An untested backup is a hope, not a backup. Quarterly, pick a recent offsite
dump and verify it actually restores:

```sh
pg_restore --list sfrentals-<timestamp>.dump          # sanity: TOC readable
createdb sfrentals_restore_test
pg_restore -d sfrentals_restore_test sfrentals-<timestamp>.dump
psql -d sfrentals_restore_test -c "SELECT count(*) FROM listings;"
dropdb sfrentals_restore_test
```

Log the date + result somewhere durable (even a line in this file's git
history via a commit) so "when did we last confirm restores work" has an
answer.

## Optional: `offsite-sync.sh`

`deploy/backup/offsite-sync.sh`, if present, is a standalone script for
Option A (rclone). It is **not** called by `backup.sh` and **not** scheduled
by any LaunchAgent — wire it in only after picking a remote and running it
by hand a few times.
