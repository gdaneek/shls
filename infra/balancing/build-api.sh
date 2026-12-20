#!/usr/bin/env bash
# Prepare the local image archive and matching Kubernetes manifest together.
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

docker build --target game-api --provenance=false --iidfile "$work/id" .
id="$(cat "$work/id")"
image="mini-checkers-game-api:${id:7:16}"
docker image tag "$id" "$image"
docker image save -o "$work/game-api.tar" "$image"
sed "s/mini-checkers-game-api:BUILD_ID/$image/" infra/balancing/workloads.yaml >"$work/workloads.yaml"

# K3s watches the image directory. Never expose a partially written tar.
mv "$work/game-api.tar" build/k3s/api-images/game-api.tar
mv "$work/workloads.yaml" build/k3s/manifests/workloads.yaml
echo "Prepared $image"

if [[ ${1:-} == --deploy ]]; then
    # A running node may not see a bind-mounted archive change before the
    # first pod starts. Import it before applying the new image reference.
    node=(docker compose exec -T k3s)
    "${node[@]}" ctr -n k8s.io images import /var/lib/rancher/k3s/agent/images/game-api.tar
    "${node[@]}" kubectl apply -f /opt/checkers/workloads.yaml
    "${node[@]}" kubectl rollout status statefulset/game-api --timeout=90s
fi
