#!/usr/bin/env bash
# Create the first application administrator and print the bearer token once.
set +x
set -euo pipefail
export LC_ALL=C
if [[ $# != 1 || ! $1 =~ ^[a-z][a-z0-9_-]{0,31}$ ]]; then
  echo 'Usage: bootstrap-admin.sh USERNAME (1-32 lowercase letters, digits, _ or -, starting with a letter)' >&2
  exit 2
fi
cd "$(dirname "$0")/../.."
node="$(infra/postgres/postgres-primary.sh)"
token="$(openssl rand -hex 32)"
digest="$(printf '%s' "$token" | sha256sum)"
created="$(docker compose exec -T "$node" psql -X -qAt -v ON_ERROR_STOP=1 \
  -U mini_checkers -d mini_checkers -v username="$1" -v digest="${digest%% *}" <<'SQL'
BEGIN;
LOCK TABLE app_users IN EXCLUSIVE MODE;
INSERT INTO app_users (username, role, token_hash)
SELECT :'username', 'admin', :'digest'
WHERE NOT EXISTS (SELECT FROM app_users WHERE role = 'admin')
ON CONFLICT (username) DO NOTHING
RETURNING username;
COMMIT;
SQL
)"
if [[ "$created" != "$1" ]]; then
  echo 'Administrator already initialized or username already exists.' >&2
  exit 1
fi
printf '%s\n' "$token"
