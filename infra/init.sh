#!/usr/bin/env bash
# Prepare a fresh checkout or add missing credentials to an existing local stack.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
install -d -m 0700 .local/security
exec 9<.local/security
flock 9
if [[ ! -e .env ]]; then
  printf 'API_PORT=8000\nPOSTGRES_PRIMARY_HOST=postgres\n' > .env
fi
chmod 600 .env

# Read individual values without executing the operator's .env as a shell script.
value() {
  sed -n "s/^$1=//p" .env | tail -n 1
}

set_missing() {
  local name=$1 secret=$2
  [[ -z "$(value "$name")" ]] || return 0
  sed -i "/^$name=$/d" .env
  printf '\n%s=%s\n' "$name" "$secret" >> .env
}

for name in POSTGRES_PASSWORD POSTGRES_API_PASSWORD POSTGRES_REPLICATION_PASSWORD RABBITMQ_PASSWORD RABBITMQ_ERLANG_COOKIE; do
  case "$(value "$name")" in
    change-me-*|generate-*)
      echo "Replace the placeholder for $name in .env, or start with an empty .env on a new installation." >&2
      exit 1 ;;
    '') set_missing "$name" "$(openssl rand -hex 32)" ;;
  esac
done
set_missing RABBITMQ_PUBLISHER_PASSWORD "$(openssl rand -hex 32)"
set_missing RABBITMQ_CONSUMER_PASSWORD "$(openssl rand -hex 32)"
if [[ "$(value RABBITMQ_PUBLISHER_PASSWORD)" == "$(value RABBITMQ_CONSUMER_PASSWORD)" ||
      "$(value RABBITMQ_PUBLISHER_PASSWORD)" == "$(value RABBITMQ_PASSWORD)" ||
      "$(value RABBITMQ_CONSUMER_PASSWORD)" == "$(value RABBITMQ_PASSWORD)" ]]; then
  echo "Use distinct passwords for the RabbitMQ administrator, publisher and consumer" >&2
  exit 1
fi
redis_passwords=()
for role in API WAF EXPORTER MAINTENANCE; do
  set_missing "REDIS_${role}_PASSWORD" "$(openssl rand -hex 32)"
  password=$(value "REDIS_${role}_PASSWORD")
  for other in "${redis_passwords[@]}"; do
    if [[ "$password" == "$other" ]]; then
      echo "Use distinct passwords for Redis clients" >&2
      exit 1
    fi
  done
  redis_passwords+=("$password")
done
unset redis_passwords password other
set_missing K3S_AGENT_TOKEN "$(openssl rand -hex 32)"
set_missing LOCAL_UID "$(id -u)"
set_missing POSTGRES_EXPORTER_PASSWORD "$(openssl rand -hex 32)"
set_missing GRAFANA_ADMIN_PASSWORD "$(openssl rand -hex 32)"
set_missing GRAYLOG_PASSWORD_SECRET "$(openssl rand -hex 48)"

password=.local/security/graylog.password
if [[ ! -s $password ]]; then
  if [[ -n "$(value GRAYLOG_ROOT_PASSWORD_SHA2)" ]]; then
    echo "Save the existing Graylog admin password in $password before continuing." >&2
    exit 1
  fi
  openssl rand -hex 32 > "$password"
fi
chmod 600 "$password"
digest=$(printf '%s' "$(cat "$password")" | sha256sum)
set_missing GRAYLOG_ROOT_PASSWORD_SHA2 "${digest%% *}"
if [[ "$(value GRAYLOG_ROOT_PASSWORD_SHA2)" != "${digest%% *}" ]]; then
  echo "Graylog password in $password does not match GRAYLOG_ROOT_PASSWORD_SHA2." >&2
  exit 1
fi

infra/tls/pki.sh init

docker build --network="${CHECKERS_BUILD_NETWORK:-default}" \
  -t mini-checkers-keepalived:local infra/balancing/keepalived

# K3s uses containerd. Preload the application images without sharing the Docker socket.
images=build/k3s/api-images
mkdir -p "$images"
pause=rancher/mirrored-pause:3.6
if [[ ! -s "$images/pause.tar" ]]; then
  docker image inspect "$pause" >/dev/null 2>&1 || docker pull "$pause"
  docker image save -o "$images/pause.tar" "$pause"
fi
infra/balancing/build-api.sh
infra/postgres/install-watch.sh
