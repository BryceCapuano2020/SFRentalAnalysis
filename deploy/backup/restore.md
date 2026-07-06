# Restore procedure + drill

An untested backup is a hope, not a backup. This documents restoring a
`backup.sh` dump and a drill the owner can actually run quarterly to prove
it works — do this once right after installing
`deploy/backup/systemd/sfrentals-backup.timer` on the VPS, and again each
quarter.

Dumps are `pg_dump -Fc` (custom format, compressed, `pg_restore`-only — not
plain SQL) named `sfrentals-<timestamp>.dump`, written atomically
(temp-then-`mv`) into `$BACKUP_DIR` (`/var/backups/sfrentals` on the VPS
per `deploy/backup/systemd/`, `~/SFRentalBackups` on the Mac dev box), with
14-day local pruning. See `deploy/backup/offsite.md` for why a copy must
also leave the VPS — this doc only covers restoring from a dump you already
have in hand, wherever it came from.

## Step 1: sanity check (seconds, no data touched)

```sh
deploy/backup/restore.sh /var/backups/sfrentals/sfrentals-<timestamp>.dump \
  docker-compose.yml docker-compose.prod.yml   # omit the prod file for the Mac dev db
```

This runs `pg_restore --list` **inside the running `db` container**
(not a host binary — a host `pg_restore` older than the `pg_dump` that made
the archive can't read it, since custom-format archive versions aren't
backward-compatible across major Postgres versions; routing through the
container sidesteps that entirely). A healthy dump prints a table of
contents (schema + every table/sequence/index). An empty or truncated dump
errors immediately — that's the signal to fall back to an older backup (or
the offsite copy).

## Step 2: scratch-DB restore (proves actual recoverability)

TOC-readable isn't the same as restorable — prove the bytes actually load.
Run this against a **scratch** database, never the live one:

```sh
# Against the same running db container the dump came from (has createdb/psql):
docker compose -f docker-compose.yml [-f docker-compose.prod.yml] exec db \
  createdb -U sfrentals sfrentals_restore_test

docker compose -f docker-compose.yml [-f docker-compose.prod.yml] exec -T db \
  pg_restore -U sfrentals -d sfrentals_restore_test \
  < /var/backups/sfrentals/sfrentals-<timestamp>.dump

docker compose -f docker-compose.yml [-f docker-compose.prod.yml] exec db \
  psql -U sfrentals -d sfrentals_restore_test -c "SELECT count(*) FROM listings;"

docker compose -f docker-compose.yml [-f docker-compose.prod.yml] exec db \
  dropdb -U sfrentals sfrentals_restore_test
```

A non-zero, plausible `listings` count confirms the dump is a real,
restorable snapshot — not just a readable TOC.

## Step 3 (disaster only): restoring the live db

Only if the live `sfrentals` db is actually gone/corrupted:

```sh
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec db \
  dropdb -U sfrentals sfrentals   # only once you're sure the current db is unrecoverable
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec db \
  createdb -U sfrentals sfrentals
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T db \
  pg_restore -U sfrentals -d sfrentals \
  < /var/backups/sfrentals/sfrentals-<latest-good>.dump
```

Restart `api`/`web`/`scraper` afterward so connection pools reconnect
cleanly.

## Quarterly drill checklist

1. Pick the most recent dump (VPS local, or the offsite copy per
   `offsite.md` — drill the offsite copy occasionally too, since that's the
   one that survives a VPS loss).
2. Run Step 1 + Step 2 above.
3. Record the date, dump filename, and `listings` count somewhere durable
   (a line in this file's git history via a commit is enough) so "when did
   we last confirm restores work" has an answer.

| Date | Dump | `listings` count | Result |
|---|---|---|---|
| _(add rows here after each drill)_ | | | |
