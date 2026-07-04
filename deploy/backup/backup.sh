#!/usr/bin/env bash
set -euo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
BACKUP_DIR="$HOME/SFRentalBackups"
mkdir -p "$BACKUP_DIR"

OUTFILE="$BACKUP_DIR/sfrentals-$(date +%Y%m%d-%H%M).dump"
TMPFILE="$(mktemp "$BACKUP_DIR/sfrentals-XXXXXX.tmp")"

if docker compose -f "$REPO/docker-compose.yml" exec -T db pg_dump -U sfrentals -Fc sfrentals > "$TMPFILE"; then
    mv "$TMPFILE" "$OUTFILE"
else
    rm -f "$TMPFILE"
    exit 1
fi

# Prune dumps older than 14 days
find "$BACKUP_DIR" -name "sfrentals-*.dump" -mtime +14 -delete
