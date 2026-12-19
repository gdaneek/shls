#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."

node=(docker compose -f infra/balancing/compose.yaml -f infra/balancing/security.yaml exec -T node)
kubectl=("${node[@]}" kubectl -n default)
image=nginx/nginx-prometheus-exporter:1.5.1
config=/opt/mini-checkers/t6/monitoring
if ! docker image inspect "$image" >/dev/null 2>&1; then docker pull "$image"; fi
docker image save "$image" | "${node[@]}" ctr images import -
"${kubectl[@]}" patch deployment frontend --patch-file "$config/nginx-exporter.yaml"
"${kubectl[@]}" rollout status deployment/frontend --timeout=120s
"${kubectl[@]}" apply -f "$config/access.yaml"
"${kubectl[@]}" wait --for='jsonpath={.data.token}' secret/prometheus-balancing --timeout=30s

# Prometheus mounts only the child directory. The host operator owns its private parent.
out=build/monitoring/balancing
install -d -m 0700 build/monitoring
install -d -m 0755 "$out"
work=$(mktemp -d build/monitoring/.reader.XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
"${kubectl[@]}" get secret prometheus-balancing -o 'jsonpath={.data.ca\.crt}' | base64 -d > "$work/ca.crt"
"${kubectl[@]}" get secret prometheus-balancing -o 'jsonpath={.data.token}' | base64 -d > "$work/reader.token"
cp infra/balancing/monitoring/scrapes.yml "$work/"
chmod 0444 "$work/"*
mv -f "$work/ca.crt" "$work/reader.token" "$out/"
mv -f "$work/scrapes.yml" "$out/"
