#!/bin/sh
# Run on the server. Do not wait for scheduled pods here: the agents start next.
set -eu -o pipefail
until kubectl get --raw=/readyz >/dev/null 2>&1; do sleep 1; done
sh /opt/primary.sh "$1"

# Read credentials from stdin, keeping them out of command arguments and manifests.
credentials() {
    kubectl create secret generic "$1" --from-env-file=/dev/stdin --dry-run=client -o yaml |
        kubectl apply --server-side -f -
}
printf 'POSTGRES_HOST=10.43.0.81\nPOSTGRES_PASSWORD=%s\nRABBITMQ_PASSWORD=%s\nREDIS_PASSWORD=%s\n' \
    "$POSTGRES_API_PASSWORD" "$RABBITMQ_PUBLISHER_PASSWORD" "$REDIS_API_PASSWORD" | credentials game-api
printf 'RABBITMQ_PASSWORD=%s\n' "$RABBITMQ_CONSUMER_PASSWORD" | credentials event-worker
printf 'REDIS_WAF_PASSWORD=%s\n' "$REDIS_WAF_PASSWORD" | credentials frontend

for service in game-api frontend; do
    kubectl create secret generic "$service-tls" --from-file="/opt/$service-tls" --dry-run=client -o yaml |
        kubectl apply --server-side -f -
done
kubectl apply -f /opt/checkers/workloads.yaml
