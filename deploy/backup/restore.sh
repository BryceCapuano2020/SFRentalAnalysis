#!/usr/bin/env bash
# Smoke-test a backup.sh dump without touching any live DB: prints the
# pg_restore table of contents so a corrupt/truncated dump is caught before
# you need it for real. Does NOT restore any data — see restore.md for the
# full drill (scratch-DB restore + row-count check).
#
# Runs pg_restore INSIDE the db container (not a host binary): a host
# pg_restore older than the pg_dump that made the archive can't read it
# (custom-format archive versions aren't backward-compatible across major
# versions) — the container's own client always matches.
#
# Usage: deploy/backup/restore.sh <path-to-dump> [compose-file ...]
#   deploy/backup/restore.sh /var/backups/sfrentals/sfrentals-20260705-0330.dump \
#     docker-compose.yml docker-compose.prod.yml
set -euo pipefail

DUMP="${1:?usage: restore.sh <path-to-dump> [compose-file ...]}"
shift
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
[[ -s "$DUMP" ]] || { echo "restore.sh: empty or missing dump: $DUMP" >&2; exit 1; }

COMPOSE_ARGS=()
if [[ $# -gt 0 ]]; then
    for f in "$@"; do COMPOSE_ARGS+=(-f "$REPO/$f"); done
else
    COMPOSE_ARGS=(-f "$REPO/docker-compose.yml")
fi

docker compose "${COMPOSE_ARGS[@]}" exec -T db pg_restore --list < "$DUMP"
echo "OK: $DUMP is a valid, readable pg_dump archive ($(wc -c < "$DUMP" | tr -d ' ') bytes)" >&2
