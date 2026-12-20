# TLS Mini Checkers

При [первом запуске](../../docs/guide/development/setup.md) `infra/init.sh`
создаёт общий CA и пять пар ключей. У `frontend`, `haproxy`, `grafana`,
`graylog` и `game-api` свои каталоги в `.local/tls/`. Для тестового профиля
браузера импортируйте только `ca.crt`.

## Замена одного сертификата

Выполняйте команды из корня проекта. Для замены сертификата другого
сервиса измените `service`.

```bash
service=frontend
old_serial=$(openssl x509 -in ".local/tls/$service/server.crt" -noout -serial | cut -d= -f2)
infra/tls/pki.sh rotate "$service"
if [ "$service" = game-api ]; then
  docker compose up -d --no-deps --force-recreate --wait k3s
  docker compose exec -T k3s kubectl rollout restart statefulset/game-api
  docker compose exec -T k3s kubectl rollout status statefulset/game-api --timeout=90s
else
  docker compose up -d --no-deps --force-recreate --wait "$service"
fi
```

При замене ключа API узел K3s перезапускается. Обе реплики временно
недоступны. Проверьте HTTPS и состояние сервиса перед отзывом старого сертификата.

```bash
curl --fail --cacert .local/tls/ca.crt --crlfile .local/tls/ca.crl https://localhost:8000/api/health/ready
docker compose ps
```

## Отзыв и обновление CRL

```bash
infra/tls/pki.sh revoke "$old_serial"
docker compose up -d --no-deps --force-recreate --wait haproxy frontend
```

Для старого сертификата ожидается `certificate revoked` (код 23).
Передайте клиентам обновлённый `.local/tls/ca.crl`. Список действует 30 дней.
Для обновления без отзыва выполните `infra/tls/pki.sh crl` и пересоздайте
HAProxy и Nginx той же командой. При запуске `infra/init.sh` обновляет
список, если до истечения осталось не больше недели.
