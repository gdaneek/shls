#!/usr/bin/env bash
# Run after starting the monitoring stack, also after changing the exporter secret.
set -euo pipefail
cd "$(dirname "$0")/../.."
primary="$(infra/postgres/postgres-primary.sh)"
docker compose exec -T "$primary" psql -Xq -v ON_ERROR_STOP=1 -1 -U mini_checkers -d mini_checkers <<'SQL'
SELECT 'CREATE ROLE mini_checkers_monitor LOGIN'
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'mini_checkers_monitor')
\gexec
GRANT pg_monitor TO mini_checkers_monitor;
SQL
# psql hashes the password client-side. The cleartext never enters a SQL statement.
docker compose exec -T "$primary" sh -eu -c '
  : "${POSTGRES_EXPORTER_PASSWORD:?start PostgreSQL with the monitoring configuration}"
  printf "%s\n%s\n" "$POSTGRES_EXPORTER_PASSWORD" "$POSTGRES_EXPORTER_PASSWORD" |
    psql -Xq -v ON_ERROR_STOP=1 -U mini_checkers -d mini_checkers -c "\password mini_checkers_monitor"
'
