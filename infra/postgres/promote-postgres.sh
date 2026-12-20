#!/usr/bin/env bash
# Explicit/manual failover. Never promote while the other node can run writes.
set -euo pipefail
cd "$(dirname "$0")/../.."
case "${1:-}" in
  postgres) candidate=postgres; old=postgres-standby ;;
  postgres-standby) candidate=postgres-standby; old=postgres ;;
  *) echo "usage: $0 postgres|postgres-standby" >&2; exit 2 ;;
esac
old_id="$(docker compose ps -aq "$old")"
[[ -n "$old_id" ]] &&
  [[ "$(docker inspect -f '{{.State.Running}} {{.State.Restarting}}' "$old_id")" == 'false false' ]] || {
    echo "Refusing promotion: $old must be stopped, not running or restarting" >&2
    exit 1
  }
docker update --restart=no "$old_id" >/dev/null
docker compose --profile tools run --rm -T --no-deps postgres-maintenance fence "$old" >/dev/null
role="$(docker compose exec -T "$candidate" psql -X -U mini_checkers -d mini_checkers -tAc 'SELECT pg_is_in_recovery()')"
if [[ "$role" == t ]]; then
  docker compose exec -T --user postgres "$candidate" sh -c 'exec pg_ctl -D "$PGDATA" promote -w -t 30'
elif [[ "$role" != f ]]; then
  echo 'Cannot determine the candidate role' >&2; exit 1
fi
# Stop both old clients before clearing cached states that may be ahead of the replica.
node=(docker compose exec -T k3s)
"${node[@]}" kubectl scale statefulset/game-api --replicas=0
"${node[@]}" kubectl wait --for=delete pod -l app=game-api --timeout=40s

[[ -f .env ]] || { echo '.env is required to persist the selected primary' >&2; exit 1; }
if grep -q '^POSTGRES_PRIMARY_HOST=' .env; then
  sed -i "s/^POSTGRES_PRIMARY_HOST=.*/POSTGRES_PRIMARY_HOST=$candidate/" .env
else
  printf '\nPOSTGRES_PRIMARY_HOST=%s\n' "$candidate" >> .env
fi
if docker compose exec -T redis bash -o pipefail -c \
  'export REDISCLI_AUTH="$REDIS_MAINTENANCE_PASSWORD"
   redis-cli --user maintenance -e --scan --pattern "game:*" |
     while IFS= read -r key; do redis-cli --user maintenance -e UNLINK "$key" >/dev/null || exit 1; done'; then
  echo 'Game cache invalidated after promotion (unrelated Redis keys retained).'
else
  echo 'WARNING: Redis unavailable; ensure the disposable cache is empty when it returns.' >&2
fi
# Update the shared Secret before the StatefulSet recreates its two replicas.
"${node[@]}" timeout 30 sh /opt/api.sh "$candidate"
"${node[@]}" kubectl rollout status statefulset/game-api --timeout=45s
echo "Primary: $candidate; $old is stopped and fenced. Rejoin it before normal compose up."
