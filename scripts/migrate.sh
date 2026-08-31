#!/usr/bin/env sh
set -eu

COMPOSE_FILE=${COMPOSE_FILE:-docker-compose.prod.yml}

docker compose -f "$COMPOSE_FILE" exec -T postgres \
  sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW())"'

for migration in sql/*.sql; do
  version=$(basename "$migration")
  applied=$(docker compose -f "$COMPOSE_FILE" exec -T postgres \
    sh -c "psql -At -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\" -c \"SELECT 1 FROM schema_migrations WHERE version = '$version'\"" | tr -d '\r')

  if [ "$applied" = "1" ]; then
    echo "Skipping $version"
    continue
  fi

  echo "Applying $version"
  docker compose -f "$COMPOSE_FILE" exec -T postgres \
    sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < "$migration"
  docker compose -f "$COMPOSE_FILE" exec -T postgres \
    sh -c "psql -v ON_ERROR_STOP=1 -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\" -c \"INSERT INTO schema_migrations(version) VALUES ('$version')\""
done

echo "Migrations completed"
