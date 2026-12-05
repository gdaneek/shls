#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../.."
cluster=(docker compose -f infra/balancing/compose.yaml)
mkdir -p build/t6
docker compose build frontend
if ! docker image inspect haproxy:3.2-alpine >/dev/null 2>&1; then
  docker pull haproxy:3.2-alpine
fi
"${cluster[@]}" up -d --wait --wait-timeout 180

node=("${cluster[@]}" exec -T node)
docker image save mini-checkers-frontend:latest haproxy:3.2-alpine | "${node[@]}" ctr images import -
"${node[@]}" kubectl apply -k /opt/mini-checkers/t6
# Reuse the current local frontend image even when its tag and manifest are unchanged.
"${node[@]}" kubectl rollout restart deployment/frontend
"${node[@]}" kubectl rollout status deployment/frontend --timeout=120s
"${node[@]}" kubectl rollout status deployment/haproxy --timeout=120s
