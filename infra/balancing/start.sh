#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../.."
cluster=(docker compose -f infra/balancing/compose.yaml)
ingress=(docker compose -f docker-compose.yml -f infra/balancing/ingress.yaml)
if [[ ${CHECKERS_SECURITY_MONITORING:-0} == 1 ]]; then
  cluster+=(-f infra/balancing/security.yaml)
  ingress+=(-f infra/monitoring/compose.yaml -f infra/security/compose.yaml -f infra/security/logging.yaml)
fi
leaf=.local/tls/runtime/server.pem
if [[ ! -s "$leaf" ]]; then
  echo "Missing $leaf. Initialize the local TLS certificate before starting K3s." >&2
  exit 1
fi
mkdir -p build/t6
docker compose build frontend
if ! docker image inspect haproxy:3.2-alpine >/dev/null 2>&1; then
  docker pull haproxy:3.2-alpine
fi
"${cluster[@]}" up -d --wait --wait-timeout 180

node=("${cluster[@]}" exec -T node)
docker image save mini-checkers-frontend:latest haproxy:3.2-alpine | "${node[@]}" ctr images import -
python3 -c '
import base64, json, sys
pem = base64.b64encode(sys.stdin.buffer.read()).decode("ascii")
json.dump({"apiVersion": "v1", "kind": "Secret", "metadata": {"name": "haproxy-tls"},
           "data": {"server.pem": pem}}, sys.stdout)
' < "$leaf" | "${node[@]}" kubectl apply --server-side --field-manager=mini-checkers-tls -f -
"${node[@]}" kubectl apply -k /opt/mini-checkers/t6
# Both the local image tag and the name of the mounted TLS Secret survive rotation.
"${node[@]}" kubectl rollout restart deployment/frontend deployment/haproxy
"${node[@]}" kubectl rollout status deployment/frontend --timeout=120s
"${node[@]}" kubectl rollout status deployment/haproxy --timeout=120s
"${ingress[@]}" up -d --no-deps --force-recreate --wait frontend
