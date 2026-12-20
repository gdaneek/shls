#!/usr/bin/env bash
# Pin each workload to its local image. Publish complete archives for both agents.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
if (( $# > 1 )) || [[ -n ${1:-} && $1 != --deploy ]]; then
    echo 'Usage: build-api.sh [--deploy]' >&2
    exit 2
fi
mkdir -p build/k3s/{api-images,manifests}
work="$(mktemp -d build/k3s/build.XXXXXX)"
trap 'rm -rf -- "$work"' EXIT
cp infra/balancing/workloads.yaml "$work/workloads.yaml"

prepare() {
    local service=$1 id image
    shift
    docker build --provenance=false --iidfile "$work/id" "$@"
    id="$(cat "$work/id")"
    image="mini-checkers-$service:${id:7:16}"
    docker image tag "$id" "$image"
    docker image save -o "$work/$service.tar" "$image"
    sed -i "s/mini-checkers-$service:BUILD_ID/$image/" "$work/workloads.yaml"
    echo "Prepared $image"
}

prepare game-api --target game-api .
prepare event-worker --target event-worker .
prepare frontend --network="${CHECKERS_BUILD_NETWORK:-default}" frontend
exporter=nginx/nginx-prometheus-exporter:1.5.1
docker image inspect "$exporter" >/dev/null 2>&1 || docker pull "$exporter"
docker image save -o "$work/exporter.tar" "$exporter"
mv "$work"/*.tar build/k3s/api-images/
mv "$work/workloads.yaml" build/k3s/manifests/

if [[ ${1:-} == --deploy ]]; then
    for agent in k3s-a k3s-b; do
        docker compose exec -T "$agent" sh -ec '
            for tar in /var/lib/rancher/k3s/agent/images/*.tar; do
                ctr -n k8s.io images import "$tar"
            done'
    done
    node=(docker compose exec -T k3s kubectl)
    "${node[@]}" apply -f /opt/checkers/workloads.yaml
    for resource in statefulset/game-api deployment/event-worker daemonset/frontend; do
        "${node[@]}" rollout status "$resource" --timeout=90s
    done
fi
