#!/usr/bin/env bash
set -euo pipefail
printf "\ninclude_if_exists = '/etc/postgresql/replication.conf'\n" >> "$PGDATA/postgresql.conf"

if [[ -n ${POSTGRES_EXPORTER_PASSWORD:-} ]]; then
  psql -Xq -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
    -c 'CREATE ROLE mini_checkers_monitor LOGIN IN ROLE pg_monitor'
  printf '%s\n%s\n' "$POSTGRES_EXPORTER_PASSWORD" "$POSTGRES_EXPORTER_PASSWORD" |
    psql -Xq -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c '\password mini_checkers_monitor'
fi
