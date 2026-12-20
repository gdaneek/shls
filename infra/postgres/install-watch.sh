#!/usr/bin/env bash
# Run as the same local user that operates Docker Compose.
set -euo pipefail
cd "$(dirname "$0")/../.."
if ! systemctl --user show-environment >/dev/null 2>&1; then
  echo 'No user systemd. For automatic failover run infra/postgres/watch-postgres.sh on the Docker host.' >&2
  exit 0
fi

project=$(docker compose config | sed -n 's/^name: //p')
[[ $project =~ ^[a-z0-9][a-z0-9_-]*$ ]]
unit="$project-postgres.service"
directory="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$directory"
file="$directory/$unit"
if [[ -L $file ]] || { [[ -e $file ]] && ! grep -Fxq 'Description=Mini Checkers PostgreSQL supervisor' "$file"; }; then
  echo "Refusing to overwrite unrelated $file" >&2
  exit 1
fi

# Keep the checkout path on a single systemd directive.
[[ $PWD != *$'\n'* && $PWD != *$'\r'* && $PWD != *\\ ]] || exit 1
root="${PWD//%/%%}"
cat >"$file" <<UNIT
[Unit]
Description=Mini Checkers PostgreSQL supervisor

[Service]
WorkingDirectory=$root
Environment=COMPOSE_PROJECT_NAME=$project
ExecStart=/usr/bin/bash infra/postgres/watch-postgres.sh
Restart=on-failure
RestartSec=5s

[Install]
WantedBy=default.target
UNIT
systemctl --user daemon-reload
systemctl --user enable "$unit"
systemctl --user restart "$unit"
echo "PostgreSQL supervisor: $unit"
