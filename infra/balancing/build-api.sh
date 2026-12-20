#!/usr/bin/env bash
# Prepare the local image archive and matching Kubernetes manifest together.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
mkdir -p build/k3s/{api-images,manifests}
work="$(mktemp -d build/k3s/build.XXXXXX)"
trap 'rm -rf -- "$work"' EXIT

docker build --target game-api --iidfile "$work/id" .
id="$(cat "$work/id")"
image="mini-checkers-game-api:${id:7:16}"
docker image tag "$id" "$image"
docker image save -o "$work/game-api.tar" "$image"
sed "s/mini-checkers-game-api:BUILD_ID/$image/" infra/balancing/workloads.yaml >"$work/workloads.yaml"

# K3s watches the image directory. Never expose a partially written tar.
mv "$work/game-api.tar" build/k3s/api-images/game-api.tar
mv "$work/workloads.yaml" build/k3s/manifests/workloads.yaml
echo "Prepared $image"
