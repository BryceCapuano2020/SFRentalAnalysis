#!/usr/bin/env bash
set -euo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
BACKUP_DIR="${BACKUP_DIR:-$HOME/SFRentalBackups}"
mkdir -p "$BACKUP_DIR"

# Compose files to layer, base first, space-separated, relative to $REPO.
# Dev/Mac default: base file only (the dev db). VPS prod overrides via:
#   COMPOSE_FILES="docker-compose.yml docker-compose.prod.yml" backup.sh
# (same pair the systemd unit in deploy/backup/systemd/ sets) so this targets
# the prod db container, not the dev one. Word-splitting on the env var is
# intentional — compose file names never contain spaces.
COMPOSE_FILES="${COMPOSE_FILES:-docker-compose.yml}"
COMPOSE_ARGS=()
for f in $COMPOSE_FILES; do
    COMPOSE_ARGS+=(-f "$REPO/$f")
done

OUTFILE="$BACKUP_DIR/sfrentals-$(date +%Y%m%d-%H%M).dump"
TMPFILE="$(mktemp "$BACKUP_DIR/sfrentals-XXXXXX.tmp")"
trap 'rm -f "$TMPFILE"' EXIT

# Dead-man's-switch heartbeat (healthchecks.io/cronitor convention: hitting
# <url> signals success, <url>/fail signals failure). Optional — unset is a
# no-op — and best-effort: curl failure here must never change this script's
# own exit code, or a monitoring feature could take down the backup it watches.
_heartbeat() {
    local url="${BACKUP_HEALTHCHECK_URL:-}"
    [[ -z "$url" ]] && return 0
    [[ "$1" == "fail" ]] && url="${url%/}/fail"
    curl -fsS --max-time 10 --retry 3 -o /dev/null "$url" || true
}

if ! docker compose "${COMPOSE_ARGS[@]}" exec -T db pg_dump -U sfrentals -Fc sfrentals > "$TMPFILE"; then
    echo "backup.sh: pg_dump failed (compose files: $COMPOSE_FILES)" >&2
    _heartbeat fail
    exit 1
fi

# pg_dump can exit 0 but still hand back a truncated/empty stream (e.g. exec
# raced container startup). Verify the archive is non-empty and its table of
# contents is actually readable BEFORE trusting it or pruning older dumps —
# otherwise a bad dump can rotate away the last known-good one. Verify via
# the container's own pg_restore (not a host binary) so this never breaks on
# a host/server pg_restore version mismatch — custom-format archives aren't
# readable by an older major-version pg_restore than the pg_dump that made them.
if [[ ! -s "$TMPFILE" ]] || ! docker compose "${COMPOSE_ARGS[@]}" exec -T db pg_restore --list < "$TMPFILE" >/dev/null 2>&1; then
    echo "backup.sh: dump failed verification (empty or unreadable archive)" >&2
    _heartbeat fail
    exit 1
fi

mv "$TMPFILE" "$OUTFILE"
trap - EXIT
_heartbeat ok

# Prune dumps older than 14 days (only reached once a verified-good dump landed).
find "$BACKUP_DIR" -name "sfrentals-*.dump" -mtime +14 -delete
