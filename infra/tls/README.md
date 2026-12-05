# Сертификаты стенда Mini Checkers

Команды выполняются из корня проекта на Linux. Нужны Bash, OpenSSL 3 и
`flock` из util-linux. Перед первым запуском создайте локальный корневой
центр сертификации (CA) и сертификат для HTTPS.

```bash
infra/tls/pki.sh init
openssl x509 -in .local/tls/ca.crt -noout -fingerprint -sha256
```

Повторный `init` проверяет действующий сертификат. Серверный ключ и
сертификат выпускаются на 90 дней для `localhost`, `127.0.0.1`, `::1`,
`frontend` и `haproxy`. Корневой CA действует 10 лет. Для отдельной
учебной PKI можно задать `TLS_DIR` с собственным каталогом режима `0700`.

## Доверие клиентов

Для curl передайте публичный сертификат CA явно. Порт основного входа
задаётся переменной `API_PORT` в `.env`, по умолчанию это 8000.

```bash
curl --cacert .local/tls/ca.crt --crlfile .local/tls/ca.crl https://localhost:8000/hello
```

Для браузера импортируйте `ca.crt` как доверенный центр для веб-сайтов
в тестовом профиле или в используемом им хранилище доверия. При переносе
на другой компьютер сверьте SHA-256 отпечаток с отпечатком у оператора.
После демонстрации удалите этот CA из доверенных.

## Замена

Сохраните номер текущего сертификата. Затем выпустите новый ключ и
сертификат, подписанный прежним CA. Скрипт проверит новый сертификат и
одним переименованием переключит `runtime` на подготовленную пару.

```bash
old_serial=$(openssl x509 -in .local/tls/runtime/server.crt -noout -serial | cut -d= -f2)
infra/tls/pki.sh rotate
docker compose up -d --no-deps --force-recreate frontend
```

Пересоздание контейнера повторно монтирует файлы сертификата и ключа Nginx.
Если запущен стенд HAProxy, выполните `infra/balancing/start.sh`. Скрипт обновит
Kubernetes Secret из нового `runtime/server.pem` и дождётся перезапуска HAProxy.
Проверьте, что оба используемых входа предъявляют номер нового сертификата.

```bash
openssl x509 -in .local/tls/runtime/server.crt -noout -serial
openssl s_client -connect localhost:8000 -servername localhost -verify_hostname localhost \
  -CAfile .local/tls/ca.crt -verify_return_error </dev/null | openssl x509 -noout -serial
```

Для входа HAProxy повторите последнюю команду с портом `18080`. После
проверки отзовите прежний номер.

## Отзыв

```bash
infra/tls/pki.sh revoke "$old_serial"
openssl verify -CAfile .local/tls/ca.crt -CRLfile .local/tls/ca.crl -crl_check \
  ".local/tls/certs/$old_serial.pem"
openssl verify -CAfile .local/tls/ca.crt -CRLfile .local/tls/ca.crl -crl_check \
  .local/tls/runtime/server.crt
```

Для старого сертификата ожидаются ненулевой код возврата и ошибка
`23 (certificate revoked)`, для нового — `OK`. Команда `revoke`
принимает шестнадцатеричный номер одного выпущенного сертификата,
обновляет подписанный список отзыва (CRL) и сама проверяет отказ.
Тот же номер можно передать повторно.

Передайте клиентам свежий `ca.crl` при каждом отзыве. Список действует
30 дней. Обновить его можно командой `infra/tls/pki.sh crl`; срок показан
командой `openssl crl -in .local/tls/ca.crl -noout -nextupdate`.
Браузер сам не получает файл с диска оператора. Поддержка проверки
отзыва зависит от клиента и его политики. Если ключ мог попасть к
посторонним, для браузеров без проверки этой CRL удалите старый CA
из доверенных и настройте новый CA и серверный сертификат. [Проверка сертификатов OpenSSL](https://docs.openssl.org/3.0/man1/openssl-verify/) · [Политика отзыва Chromium](https://www.chromium.org/Home/chromium-security/crlsets/)

## Где лежат ключи

Каталог `.local/tls/` доступен владельцу (режим `0700`). Закрытый ключ CA
в `private/ca.key` имеет режим `0600` и нужен только оператору для подписи.
Храните резервную копию PKI в защищённом месте вместе с базой выпущенных
сертификатов. В контейнер Nginx монтируются только `runtime/server.crt` и
`runtime/server.key`, каждый отдельным файлом в режиме read-only. UID 101
может прочитать ключ на точке монтирования, а на хосте доступ к нему
ограничивает закрытый родительский каталог. HAProxy получает объединённый
`runtime/server.pem` через Kubernetes Secret. Для клиентов предназначены
только публичные `ca.crt` и `ca.crl`.
