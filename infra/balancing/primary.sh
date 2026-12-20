#!/bin/sh
# A single endpoint keeps Drogon's connection pool independent of the database role.
set -eu
case "$1" in
    postgres) address=10.10.2.3 ;;
    postgres-standby) address=10.10.2.5 ;;
    *) echo "Invalid primary" >&2; exit 1 ;;
esac

kubectl apply -f - <<MANIFEST
apiVersion: v1
kind: Service
metadata:
  name: postgres-primary
spec:
  clusterIP: 10.43.0.81
  ports: [{name: postgres, port: 5432}]
---
apiVersion: discovery.k8s.io/v1
kind: EndpointSlice
metadata:
  name: postgres-primary
  labels:
    kubernetes.io/service-name: postgres-primary
    endpointslice.kubernetes.io/managed-by: mini-checkers
addressType: IPv4
ports: [{name: postgres, port: 5432, protocol: TCP}]
endpoints:
  - addresses: ["$address"]
MANIFEST
