# TLS Mini Checkers

`infra/init.sh` создаёт локальный CA. В тестовый профиль браузера
импортируйте только `.local/tls/ca.crt`. За HTTPS на `10.10.1.20`
отвечает Nginx. HAProxy передаёт TCP без расшифровки.

## Замена сертификата

Из корня проекта задайте `service` равным `frontend`, `game-api`, `grafana` или `graylog`.

```bash
service=frontend
old_serial=$(openssl x509 -in ".local/tls/$service/server.crt" -noout -serial | cut -d= -f2)
infra/tls/pki.sh rotate "$service"
case "$service" in
  frontend|game-api)
    workload=daemonset/frontend
    if [ "$service" = game-api ]; then workload=statefulset/game-api; fi
    docker compose up -d --no-deps --force-recreate --wait k3s
    docker compose exec -T k3s kubectl rollout restart "$workload"
    docker compose exec -T k3s kubectl rollout status "$workload" --timeout=90s
    ;;
  grafana|graylog)
    docker compose up -d --no-deps --force-recreate --wait "$service"
    ;;
esac
```

Сервер K3s обновляет Secret при запуске. Перед отзывом старого сертификата
проверьте обновлённый сервис. Для сайта и API выполните

```bash
curl --fail --cacert .local/tls/ca.crt --crlfile .local/tls/ca.crl https://10.10.1.20:8000/api/health/ready
```

## Отзыв и обновление CRL

```bash
infra/tls/pki.sh revoke "$old_serial"
docker compose up -d --no-deps --force-recreate --wait k3s
docker compose exec -T k3s kubectl rollout restart daemonset/frontend
docker compose exec -T k3s kubectl rollout status daemonset/frontend --timeout=90s
```

Для старого сертификата ожидается `certificate revoked` (код 23).
Nginx использует CRL при проверке Game API. Передайте клиентам обновлённый
`.local/tls/ca.crl`. Список действует 30 дней. Чтобы обновить его без отзыва,
замените первую команду на `infra/tls/pki.sh crl`.
