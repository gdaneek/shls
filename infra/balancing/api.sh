#!/bin/sh
# Run inside the K3s node. Install application credentials and the API TLS identity separately.
set -eu -o pipefail
case "$1" in
    postgres) primary=10.10.2.3 ;;
    postgres-standby) primary=10.10.2.5 ;;
    *) echo 'Invalid PostgreSQL primary' >&2; exit 1 ;;
esac

until kubectl get --raw=/readyz >/dev/null 2>&1; do sleep 1; done
# Do not put passwords in process arguments or in the checked-in manifest.
printf 'POSTGRES_HOST=%s\nPOSTGRES_PASSWORD=%s\nRABBITMQ_PASSWORD=%s\nREDIS_PASSWORD=%s\n' \
    "$primary" "$POSTGRES_API_PASSWORD" "$RABBITMQ_PUBLISHER_PASSWORD" "$REDIS_API_PASSWORD" |
    kubectl create secret generic game-api --from-env-file=/dev/stdin --dry-run=client -o yaml |
    kubectl apply --server-side -f -
kubectl create secret generic game-api-tls --from-file=/opt/game-api-tls --dry-run=client -o yaml |
    kubectl apply --server-side -f -
kubectl apply -f /opt/checkers/workloads.yaml
