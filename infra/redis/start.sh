#!/bin/sh
set -eu
umask 077

# Keep the ACL file in tmpfs. Redis only needs the SHA-256 digests.
digest() {
    printf '%s' "$1" | sha256sum | cut -d' ' -f1
}

cat > /tmp/users.acl <<EOF
user default off
user api on #$(digest "$REDIS_API_PASSWORD") ~game:* +get +set +del +eval
user exporter on #$(digest "$REDIS_EXPORTER_PASSWORD") +info +ping +latency|latest +latency|histogram
user maintenance on #$(digest "$REDIS_MAINTENANCE_PASSWORD") ~game:* +ping +scan +unlink +exists +ttl (+get +set +del ~test:postgres-failover:*)
EOF
unset REDIS_API_PASSWORD REDIS_EXPORTER_PASSWORD REDIS_MAINTENANCE_PASSWORD

# Leave room for allocator overhead and clients below the 256 MiB container limit.
exec redis-server --aclfile /tmp/users.acl --save '' --appendonly no \
    --maxmemory 128mb --maxmemory-policy allkeys-lru
