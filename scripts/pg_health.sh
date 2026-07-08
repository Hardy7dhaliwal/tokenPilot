#!/usr/bin/env bash
# Wait for Postgres to accept a connection (used by CI / healthcheck scripts).
set -euo pipefail
HOST="${PGHOST:-localhost}"
PORT="${PGPORT:-5432}"
USER="${PGUSER:-tokenpilot}"
DB="${PGDATABASE:-tokenpilot}"

echo "Waiting for Postgres at $HOST:$PORT/$DB ..."
for i in $(seq 1 60); do
  if pg_isready -h "$HOST" -p "$PORT" -U "$USER" -d "$DB" >/dev/null 2>&1; then
    echo "Postgres ready."
    exit 0
  fi
  sleep 1
done
echo "Postgres did not become ready in 60s." >&2
exit 1
