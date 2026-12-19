# TLS стенда Mini Checkers

Команды выполняйте из корня проекта.

## Первый запуск

До запуска Compose выполните `infra/tls/pki.sh init`. Для браузера импортируйте `.local/tls/ca.crt` в доверенные центры сертификации тестового профиля. После запуска проверьте HTTPS.

```bash
curl --fail --cacert .local/tls/ca.crt --crlfile .local/tls/ca.crl https://localhost:8000/hello
```

## Замена

```bash
old_serial=$(openssl x509 -in .local/tls/runtime/server.crt -noout -serial | cut -d= -f2)
infra/tls/pki.sh rotate
docker compose up -d --no-deps --force-recreate frontend
```

При включённой балансировке вместо пересоздания `frontend` запустите `infra/balancing/start.sh`. Он обновит сертификат HAProxy и перезапустит входной Nginx. С Graylog добавьте перед командой `CHECKERS_SECURITY_MONITORING=1`.

На [стенде мониторинга](../../docs/guide/architecture/monitoring.md) с тем же `COMPOSE_FILE` выполните `docker compose up -d --no-deps --force-recreate grafana`. Если подключён [Graylog](../../docs/guide/architecture/security-monitoring.md), добавьте `graylog` в конец команды.

Сверьте номер сертификата Nginx со значением `Active certificate` из вывода `rotate`. Ответ `ready` от `https://localhost:18080/health/ready` подтверждает TLS-соединение от Nginx до HAProxy.

```bash
openssl s_client -connect localhost:8000 -servername localhost -verify_hostname localhost \
  -CAfile .local/tls/ca.crt -verify_return_error </dev/null | openssl x509 -noout -serial
```

## Отзыв

Когда номера совпадут, выполните `infra/tls/pki.sh revoke "$old_serial"`. Скрипт проверит старый сертификат и выведет `certificate revoked` (ошибка 23).

Передайте клиентам новый список отзыва `.local/tls/ca.crl` и повторите проверку HTTPS. Список действует 30 дней, команда обновления — `infra/tls/pki.sh crl`. При утечке ключа замените доверенный CA в браузерах без проверки списка отзыва.
