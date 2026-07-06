# Off-box backup shipping

**PROVISIONING-GATED — apply during VPS setup, not auto-run.** `backup.sh`
writes dumps to the same host that runs the db it's backing up — on the VPS
that's `/var/backups/sfrentals` (see `deploy/backup/systemd/`), on the Mac
dev box it's `~/SFRentalBackups`. Either way, one disk/host failure loses
both the live DB and every dump (REVIEW.md #7 remainder). This documents
shipping those dumps somewhere else; nothing here is scheduled or wired in
yet.

## What exists today

- **VPS (prod db):** `deploy/backup/backup.sh` with
  `COMPOSE_FILES="docker-compose.yml docker-compose.prod.yml"`, run nightly
  at 03:30 by the `sfrentals-backup.timer` systemd timer (see
  `deploy/backup/systemd/`) — `pg_dump -Fc` (atomic temp-then-`mv`, verified
  non-empty + TOC-readable before pruning) into
  `/var/backups/sfrentals/sfrentals-<timestamp>.dump`, pruning local files
  older than 14 days.
- **Mac (dev db only):** the same script, same schedule, run by the
  `com.sfrentals.backup` LaunchAgent against the local `docker-compose.yml`
  base stack — `~/SFRentalBackups`. This one backs up dev data only; it is
  **not** a prod backup and shouldn't be treated as one.

Either way, the 14-day local retention window is the gap this closes — it
protects against a bad migration or fat-fingered `DELETE`, not against the
host itself failing.

## Option A: rclone to object storage

[rclone](https://rclone.org) speaks S3/B2/GCS/etc. with one config. Run this
**on the VPS** (install via the distro package manager, not `brew`) against
`/var/backups/sfrentals`:

```sh
rclone config          # add a remote, e.g. name it "sfr-offsite"
```

Sync (not `move` — keep local copies for the 14-day fast-restore window too);
`BACKUP_DIR` matches whatever `backup.sh` used on this host:

```sh
BACKUP_DIR=/var/backups/sfrentals deploy/backup/offsite-sync.sh
# equivalent to: rclone copy /var/backups/sfrentals sfr-offsite:sfrentals-backups \
#   --include "sfrentals-*.dump" --min-age 5m
```

`--min-age 5m` skips a dump still being written by a concurrent backup.sh run.

## Option B: scp/rsync to a second host

Simpler than object storage if a second always-on host is already available.
Prod dumps now originate **on the VPS**, so ship them off it — e.g. back to
the Mac (which already has a Tailscale identity for the scraper's DB writes,
see `deploy/tailscale/README.md`) or any other tailnet member:

```sh
rsync -az /var/backups/sfrentals/ mac-host.<tailnet>.ts.net:/Users/<you>/SFRentalOffsite/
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

An untested backup is a hope, not a backup — including (especially) the
offsite copy, since that's the one meant to survive losing the VPS
entirely. See `deploy/backup/restore.md` for the full quarterly drill
(`pg_restore --list` sanity check + scratch-DB restore + row-count check);
run it against an offsite-shipped dump occasionally, not just the local one.

## Optional: `offsite-sync.sh`

`deploy/backup/offsite-sync.sh` is a standalone script for Option A
(rclone). It is **not** called by `backup.sh` and **not** scheduled by any
systemd timer or LaunchAgent — wire it in (its own timer, offset a few
minutes after `sfrentals-backup.timer`'s 03:30 run) only after picking a
remote and running it by hand a few times.
