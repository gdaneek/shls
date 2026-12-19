#!/bin/sh
# Share only the CA and a token scoped to GET /metrics with Prometheus.
set -eu
cd /metrics-reader
until token=$(kubectl get secret prometheus-balancing -o 'jsonpath={.data.token}' 2>/dev/null) && [ -n "$token" ]; do
    sleep 1
done
kubectl get secret prometheus-balancing -o 'jsonpath={.data.ca\.crt}' | base64 -d > ca.crt
printf '%s' "$token" | base64 -d > reader.token
chmod 0444 ca.crt reader.token
