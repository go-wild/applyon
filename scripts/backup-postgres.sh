#!/usr/bin/env sh
set -eu

BACKUP_DIR=${BACKUP_DIR:-./backups}
TIMESTAMP=$(date -u +%Y%m%dT%H%M%SZ)
mkdir -p "$BACKUP_DIR"

docker compose -f docker-compose.prod.yml exec -T postgres sh -c \
  'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom' \
  > "$BACKUP_DIR/jobagent-$TIMESTAMP.dump"

echo "Backup created: $BACKUP_DIR/jobagent-$TIMESTAMP.dump"
