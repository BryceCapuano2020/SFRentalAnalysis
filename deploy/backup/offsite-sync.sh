#!/usr/bin/env bash
# PROVISIONING-GATED — standalone, NOT scheduled, NOT called by backup.sh.
# Ships local pg_dump backups (deploy/backup/backup.sh's output) to an rclone
# remote (see deploy/backup/offsite.md, Option A). Run by hand until an
# rclone remote is configured and a few manual runs have been verified; only
# then consider adding its own LaunchAgent (mirroring
# deploy/launchd/com.sfrentals.backup.plist, offset a few minutes after the
# 03:30 local backup so same-night dumps are already on disk).
set -euo pipefail

# Same BACKUP_DIR convention as backup.sh: defaults to the Mac dev path,
# override for the VPS, e.g. BACKUP_DIR=/var/backups/sfrentals ./offsite-sync.sh
BACKUP_DIR="${BACKUP_DIR:-$HOME/SFRentalBackups}"

# Name of the remote configured via `rclone config` (deploy/backup/offsite.md).
# Override: OFFSITE_REMOTE=my-remote ./offsite-sync.sh
REMOTE="${OFFSITE_REMOTE:-sfr-offsite}"
REMOTE_PATH="${REMOTE}:sfrentals-backups"

command -v rclone >/dev/null || { echo "rclone not found; brew install rclone" >&2; exit 1; }
rclone listremotes | grep -q "^${REMOTE}:$" || {
    echo "rclone remote '${REMOTE}' not configured; run 'rclone config' first" >&2
    exit 1
}

# --min-age skips a dump still being written by a concurrent backup.sh run.
# copy (not move/sync): local 14-day retention and offsite retention are
# independent, so local files must survive after shipping.
rclone copy "$BACKUP_DIR" "$REMOTE_PATH" \
    --include "sfrentals-*.dump" --min-age 5m --stats-one-line

echo "synced $(rclone size "$REMOTE_PATH" --json | python3 -c \
    'import json,sys; print(json.load(sys.stdin)["count"])' 2>/dev/null || echo '?') dumps to ${REMOTE_PATH}"
