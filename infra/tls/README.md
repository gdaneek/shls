# TLS стенда Mini Checkers

Команды выполняйте из корня проекта.

## Первый запуск

Выполните `infra/init.sh` до [запуска Compose](../../README.md#первый-запуск-на-своём-компьютере). Для браузера импортируйте `.local/tls/ca.crt` в доверенные центры сертификации тестового профиля. После запуска проверьте HTTPS.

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

Входной Nginx, HAProxy, Grafana и Graylog используют один сертификат.
Ответ `ready` подтверждает TLS-соединение от входного Nginx до HAProxy
и доступность как минимум одной реплики. Сверьте номера сертификатов
трёх опубликованных портов с `Active certificate` из вывода `rotate`.

```bash
curl --fail --cacert .local/tls/ca.crt https://localhost:8000/health/ready
for port in 8000 3000 9000; do
  openssl s_client -connect "localhost:$port" -servername localhost -verify_hostname localhost \
    -CAfile .local/tls/ca.crt -verify_return_error </dev/null | openssl x509 -noout -serial
done
```

## Отзыв

Когда номера совпадут, выполните `infra/tls/pki.sh revoke "$old_serial"`. Скрипт проверит старый сертификат и выведет `certificate revoked` (ошибка 23).

Передайте клиентам новый список отзыва `.local/tls/ca.crl` и повторите проверку HTTPS. Список действует 30 дней, команда обновления — `infra/tls/pki.sh crl`. При утечке ключа замените доверенный CA в браузерах без проверки списка отзыва.
