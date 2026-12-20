#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

: "${POSTGRES_API_PASSWORD:?missing API database password}"
if [[ "$POSTGRES_API_PASSWORD" == "${PGPASSWORD:-}" ]]; then
  echo 'The API and database owner must use different passwords' >&2
  exit 1
fi
export PGTARGETSESSIONATTRS=read-write PGCONNECT_TIMEOUT=5

# Compose starts the selected primary before this job, but it may still be initializing.
until pg_isready -q -t 2; do
  if (( SECONDS >= 90 )); then
    echo "PostgreSQL at $PGHOST is unavailable" >&2
    exit 1
  fi
  sleep 1
done

# psql hashes the password locally. Keep it out of SQL text and command arguments.
printf '%s\n%s\n' "$POSTGRES_API_PASSWORD" "$POSTGRES_API_PASSWORD" |
  psql -Xqw -v ON_ERROR_STOP=1 --single-transaction \
    -f schema.sql -f api-role.sql -c '\password mini_checkers_api'
echo 'Game schema and API permissions ready'
