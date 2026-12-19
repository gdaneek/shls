# TLS стенда Mini Checkers

Команды выполняйте из корня проекта.

## Первый запуск

До запуска Compose выполните `infra/init.sh`. Для браузера импортируйте `.local/tls/ca.crt` в доверенные центры сертификации тестового профиля. После запуска проверьте HTTPS.

```bash
curl --fail --cacert .local/tls/ca.crt --crlfile .local/tls/ca.crl https://localhost:8000/hello
```

## Замена

```bash
old_serial=$(openssl x509 -in .local/tls/runtime/server.crt -noout -serial | cut -d= -f2)
infra/tls/pki.sh rotate
docker compose up -d --no-deps --force-recreate --wait haproxy frontend grafana graylog
```

Если дополнительно запущен K3s, обновите его TLS Secret через `infra/balancing/start.sh`.

Сверьте номер сертификата с `Active certificate` из вывода `rotate`.
Ответ `ready` подтверждает TLS-соединение от входного Nginx до HAProxy.

```bash
curl --fail --cacert .local/tls/ca.crt https://localhost:8000/health/ready
openssl s_client -connect localhost:8000 -servername localhost -verify_hostname localhost \
  -CAfile .local/tls/ca.crt -verify_return_error </dev/null | openssl x509 -noout -serial
```

## Отзыв

Когда номера совпадут, выполните `infra/tls/pki.sh revoke "$old_serial"`. Скрипт проверит старый сертификат и выведет `certificate revoked` (ошибка 23).

Передайте клиентам новый список отзыва `.local/tls/ca.crl` и повторите проверку HTTPS. Список действует 30 дней, команда обновления — `infra/tls/pki.sh crl`. При утечке ключа замените доверенный CA в браузерах без проверки списка отзыва.
