#!/usr/bin/env bash
# Single-host supervisor. No container gets the Docker socket.
set -euo pipefail
cd "$(dirname "$0")/../.."
umask 077
ready=.local/security/postgres.ready
pending=.local/security/postgres.pending
exec 8>.local/security/postgres-watch.lock
flock -n 8 || { echo 'PostgreSQL supervisor already running' >&2; exit 1; }

disarm() {
  if [[ -n ${pair:-} ]]; then echo 'Automatic promotion suspended'; fi
  pair=''
  failures=0
  if [[ -e $ready ]]; then rm -f "$ready"; fi
}
trap 'rm -f "$ready"' EXIT
disarm

# A pause, a user-requested clean stop, or a lost Docker connection is
# insufficient evidence of a primary crash. Probe the local Unix socket.
check_pair() {
  local primary standby snapshot service id state exit_code old= new= status= code= sample
  primary=$(sed -n 's/^POSTGRES_PRIMARY_HOST=//p' .env | tail -1) || return 1
  case "${primary:-postgres}" in
    postgres) primary=postgres; standby=postgres-standby ;;
    postgres-standby) standby=postgres ;;
    *) return 1 ;;
  esac
  snapshot=$(timeout 5 docker compose ps -a --no-trunc --format '{{.Service}} {{.ID}} {{.State}} {{.ExitCode}}' \
    postgres postgres-standby) || return 1
  while read -r service id state exit_code; do
    case "$service" in
      "$primary") old=$id; status=$state; code=$exit_code ;;
      "$standby") [[ $state == running ]] && new=$id ;;
    esac
  done <<< "$snapshot"
  [[ -n $old && -n $new ]] || return 1

  if [[ $status == running ]]; then
    if sample=$(timeout 4 docker exec "$old" psql -XAtw -U mini_checkers -d mini_checkers -c "
      SELECT system_identifier, pg_current_wal_flush_lsn()
      FROM pg_control_system(), pg_stat_replication
      WHERE application_name = '$standby' AND usename = 'mini_checkers_repl'
        AND state = 'streaming' AND replay_lsn IS NOT NULL" 2>/dev/null); then
      [[ $sample =~ ^[0-9]+\|[0-9A-F]+/[0-9A-F]+$ ]] || return 1
      if [[ $pair != "$old $new" || $failures != 0 ]]; then
        echo "Monitoring $primary -> $standby"
        echo "$old $new" > "$ready"
      fi
      pair="$old $new"
      observed=$sample
      failures=0
      return 0
    fi
    # Failure to run SQL (e.g. too many clients) alone must not stop a server.
    local rc=0
    timeout 4 docker exec "$old" pg_isready -qt 2 -U mini_checkers -d mini_checkers 2>/dev/null || rc=$?
    if [[ $rc != 2 ]]; then
      # It can exit between the Compose snapshot and the socket probe.
      # Count a confirmed crash of this exact container, never a Docker error.
      state=$(timeout 4 docker inspect -f '{{.State.Status}} {{.State.ExitCode}}' "$old") || return 1
      [[ $state == "restarting "* || $state =~ ^exited\ [1-9][0-9]*$ ]] || return 1
    fi
  elif [[ $status != restarting && ! ( $status == exited && $code != 0 ) ]]; then
    return 1
  fi

  [[ $pair == "$old $new" ]] || return 1
  rm -f "$ready"
  failures=$((failures + 1))
  if (( failures >= 3 )); then
    echo "Persistent primary failure: $primary"
    infra/postgres/promote-postgres.sh "$standby" --auto "$old" "$new" "$observed" || return 0
    disarm
  fi
}

while true; do
  if [[ -s $pending ]]; then
    disarm
    read -r candidate _ < "$pending"
    infra/postgres/promote-postgres.sh "$candidate" --resume || sleep 10
  elif ! check_pair; then
    disarm
  fi
  sleep 3
done
