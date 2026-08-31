#!/usr/bin/env sh
set -eu

BACKUP_FILE=${1:?Usage: ./scripts/restore-postgres.sh backups/jobagent-<timestamp>.dump}
COMPOSE_FILE=${COMPOSE_FILE:-docker-compose.prod.yml}

test -f "$BACKUP_FILE"
docker compose -f "$COMPOSE_FILE" exec -T postgres sh -c \
  'pg_restore --clean --if-exists --no-owner --exit-on-error -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  < "$BACKUP_FILE"

echo "Restore completed from $BACKUP_FILE"
