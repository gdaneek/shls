#!/bin/sh
# Share only the CA and a token scoped to GET /metrics with Prometheus.
set -eu
cd /metrics-reader
until token=$(kubectl get secret prometheus-balancing -o 'jsonpath={.data.token}' 2>/dev/null) && [ -n "$token" ]; do
    sleep 1
done
ca=$(kubectl get secret prometheus-balancing -o 'jsonpath={.data.ca\.crt}')
printf '%s' "$ca" | base64 -d > ca.crt.tmp
printf '%s' "$token" | base64 -d > reader.token.tmp
test -s ca.crt.tmp
test -s reader.token.tmp
chmod 0444 ca.crt.tmp reader.token.tmp
mv ca.crt.tmp ca.crt
mv reader.token.tmp reader.token

# Discover this target only after both credentials exist on a fresh volume.
printf '%s\n' '[{"targets":["10.10.4.5:6443"]}]' > k3s.json.tmp
chmod 0444 k3s.json.tmp
mv k3s.json.tmp k3s.json
