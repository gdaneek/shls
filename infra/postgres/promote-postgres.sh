#!/usr/bin/env bash
# Both the supervisor and the operator use the same fencing and promotion path.
set -euo pipefail
cd "$(dirname "$0")/../.."
case "${1:-}" in
  postgres) candidate=postgres; old=postgres-standby ;;
  postgres-standby) candidate=postgres-standby; old=postgres ;;
  *) echo "usage: $0 postgres|postgres-standby" >&2; exit 2 ;;
esac
umask 077
exec 9<.local/security
flock -n 9 || { echo 'PostgreSQL maintenance already in progress' >&2; exit 1; }
[[ -w .env ]] || { echo 'A writable .env is required' >&2; exit 1; }
pending=.local/security/postgres.pending
old_id=$(docker compose ps -aq "$old")
new_id=$(docker compose ps -aq "$candidate")
[[ -n $old_id && -n $new_id ]] || { echo 'Missing database container' >&2; exit 1; }

stopped() {
  [[ $(docker inspect -f '{{.State.Status}}' "$old_id") == exited ]]
}

# Never fence a replacement container or an unrelated checkout of this project.
for id in "$old_id" "$new_id"; do
  [[ $(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' "$id") == "$PWD" ]] ||
    { echo 'Unexpected Compose directory' >&2; exit 1; }
done
psql=(timeout 5 docker exec "$new_id" psql -XAtw -U mini_checkers -d mini_checkers -c)
check_replay() {
  [[ $observed =~ ^([0-9]+)\|([0-9A-F]+/[0-9A-F]+)$ ]] || exit 1
  local cluster=${BASH_REMATCH[1]} lsn=${BASH_REMATCH[2]}
  # Compare durable byte positions. Replay ends at record boundaries and can
  # differ from the receive position even when no more records can be applied.
  # PostgreSQL replays remaining complete records during promotion.
  [[ $("${psql[@]}" "SELECT system_identifier = '$cluster'
    AND pg_is_in_recovery() AND NOT pg_is_wal_replay_paused()
    AND pg_last_wal_receive_lsn() >= '$lsn'::pg_lsn
    FROM pg_control_system()") == t ]] ||
    { echo 'Standby is not ready or has not received the observed WAL' >&2; exit 1; }
}

observed=manual
case "${2:-}" in
  --auto)
    [[ ! -e $pending && $old_id == "$3" && $new_id == "$4" ]] || exit 1
    observed=$5
    check_replay
    timeout 5 docker compose exec -T k3s kubectl get --raw=/readyz >/dev/null
    case $(docker inspect -f '{{.State.Status}} {{.State.ExitCode}}' "$old_id") in
      'exited 0') exit 1 ;;
      'exited '*) ;;
      'restarting '*) docker stop -t 5 "$old_id" >/dev/null ;;
      'running '*)
        rc=0
        timeout 4 docker exec "$old_id" pg_isready -qt 2 -U mini_checkers -d mini_checkers || rc=$?
        [[ $rc == 2 ]] || exit 1
        docker stop -t 5 "$old_id" >/dev/null ;;
      *) exit 1 ;;
    esac
    ;;
  --resume)
    read -r saved from to observed < "$pending"
    [[ $saved == "$candidate" && $from == "$old_id" && $to == "$new_id" ]] || exit 1 ;;
  '') [[ ! -e $pending ]] || { echo 'An interrupted promotion needs --resume' >&2; exit 1; } ;;
  *) exit 2 ;;
esac
stopped || { echo "Refusing promotion: $old must be stopped" >&2; exit 1; }
role=$("${psql[@]}" 'SELECT pg_is_in_recovery()')
[[ $role == t || $role == f ]] || { echo 'Cannot determine the candidate role' >&2; exit 1; }
docker update --restart=no "$old_id" >/dev/null
docker compose --profile tools run --rm -T --no-deps postgres-maintenance fence "$old" >/dev/null
stopped && [[ $(docker compose ps -aq "$old") == "$old_id" && $(docker compose ps -aq "$candidate") == "$new_id" ]] ||
  { echo 'Database containers changed while fencing' >&2; exit 1; }
# Persist the direction before pg_ctl. A retry may complete the same switch only.
printf '%s %s %s %s\n' "$candidate" "$old_id" "$new_id" "$observed" > "$pending.tmp"
mv "$pending.tmp" "$pending"
if [[ $role == t ]]; then
  if [[ $observed != manual ]]; then check_replay; fi
  docker exec --user postgres "$new_id" sh -c 'exec pg_ctl -D "$PGDATA" promote -w -t 30'
fi

if grep -q '^POSTGRES_PRIMARY_HOST=' .env; then
  sed -i "s/^POSTGRES_PRIMARY_HOST=.*/POSTGRES_PRIMARY_HOST=$candidate/" .env
else
  printf '\nPOSTGRES_PRIMARY_HOST=%s\n' "$candidate" >> .env
fi
# Stop both old clients before clearing cached states that may be ahead of the replica.
node=(docker compose exec -T k3s)
"${node[@]}" kubectl scale statefulset/game-api --replicas=0
pods=$("${node[@]}" kubectl get pods -l app=game-api -o name)
if [[ -n $pods ]]; then
  "${node[@]}" kubectl wait --for=delete pod -l app=game-api --timeout=40s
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
rm -f "$pending"
echo "Primary: $candidate; $old is stopped and fenced. Rejoin it before normal compose up."
