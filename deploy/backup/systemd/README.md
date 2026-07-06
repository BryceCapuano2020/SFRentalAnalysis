# VPS backup scheduler

Runs `deploy/backup/backup.sh` against the **prod** db (the
`docker-compose.yml` + `docker-compose.prod.yml` stack), on a Linux
systemd timer — `com.sfrentals.backup` (launchd) only runs on the Mac and
does not apply to the VPS.

## Prerequisites

- `docker` + the Compose plugin. Dump verification (`pg_restore --list`)
  runs *inside* the `db` container via `docker compose exec`, so no
  host-side `postgresql-client` install or version-matching is needed.
- The repo checked out on the VPS (adjust paths below if not
  `/opt/sfrentals/SFRentalAnalysis`).
- `/var/backups/sfrentals` writable by whichever user/group runs the timer
  (root, by default, matching the unit below).

## Install

```sh
sudo mkdir -p /var/backups/sfrentals
sudo cp deploy/backup/systemd/sfrentals-backup.service /etc/systemd/system/
sudo cp deploy/backup/systemd/sfrentals-backup.timer /etc/systemd/system/
# Edit WorkingDirectory/ExecStart paths in the .service file if the repo
# lives somewhere other than /opt/sfrentals/SFRentalAnalysis.
sudo systemctl daemon-reload
sudo systemctl enable --now sfrentals-backup.timer

# Prove it actually runs before trusting the schedule:
sudo systemctl start sfrentals-backup.service
sudo journalctl -u sfrentals-backup.service -n 50
ls -la /var/backups/sfrentals
```

`systemctl list-timers sfrentals-backup.timer` shows the next scheduled run.

## Off-box copy — do not skip

Dumps landing only in `/var/backups/sfrentals` on the same VPS that runs the
db is a single point of failure (disk/VPS loss loses both). Ship them
off-box per `deploy/backup/offsite.md` (`offsite-sync.sh`, rclone) — point
its `BACKUP_DIR` at `/var/backups/sfrentals` on the VPS instead of the Mac's
`~/SFRentalBackups`, and schedule it (its own systemd timer, offset a few
minutes after 03:30) once a remote is configured.

## Restore drill

Before considering backups "done," run the restore drill in
`deploy/backup/restore.md` against a real dump this timer produced.

## Dead-man's-switch heartbeat — do this too

`backup.sh` pings `BACKUP_HEALTHCHECK_URL` (commented out in the `.service`
file above) on a verified-good dump, `<url>/fail` on any failure. Without it
a wedged/failing timer is silent forever. See `deploy/monitoring.md`.
