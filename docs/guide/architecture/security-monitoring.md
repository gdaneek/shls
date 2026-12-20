# Журналы и уведомления в Graylog

Graylog Open собирает stdout и stderr сервисов Mini Checkers. В **Search**
можно найти записи конкретного контейнера, в **Alerts** — сбои на входе
в игру и срабатывания ограничения запросов. MongoDB хранит настройки Graylog,
OpenSearch — индексы. Их порты доступны только внутри подсистемы мониторинга.

## Вход в Graylog

После [запуска игры](../development/setup.md) откройте
[Graylog](https://localhost:9000) с доверенным проектным CA.
Логин `admin`, пароль хранится в `.local/security/graylog.password`.
Если в `.env` задан `GRAYLOG_ROOT_PASSWORD_SHA2`, перед вызовом `infra/init.sh`
проверьте, что в файле с правами `600` сохранён соответствующий пароль.
Сам хеш для входа в веб-интерфейс не подходит.

Контейнер `graylog-setup` дожидается HTTPS-интерфейса, настраивает вход
syslog, извлечение полей Nginx и подов Game API, а также два правила уведомлений.
При повторном запуске он обновляет правила по названию. Код выхода 0
означает успешную настройку. После этого `pod-logs` начинает читать журналы подов.
Журнал настройки доступен по команде `docker compose logs graylog-setup`.
Настройки и индексы сохраняются в именованных томах.

Если OpenSearch сообщит о низком `vm.max_map_count`, проверьте параметр
командой `sysctl vm.max_map_count`. Документация OpenSearch указывает
значение 262144 или выше. [Настройки OpenSearch](https://docs.opensearch.org/2.19/install-and-configure/install-opensearch/index/#important-settings)

Если VPN блокирует опубликованный порт Docker, задайте в `.env`
`GRAYLOG_HTTP_EXTERNAL_URI=https://localhost:19000/` до запуска Graylog.
После изменения параметра выполните `docker compose up -d --wait --wait-timeout 300`.
В отдельном терминале с установленным `socat` откройте локальный TLS-туннель.

```bash
socat TCP-LISTEN:19000,bind=127.0.0.1,reuseaddr,fork 'EXEC:docker compose exec -T notifications nc graylog 9000'
```

Для браузера используйте `https://localhost:19000`, а в терминале настройки
и проверок задайте `GRAYLOG_URL=https://localhost:19000` и `GRAYLOG_ADMIN_PASSWORD`.

## Что видно на стенде

У строки Nginx Graylog сначала отделяет JSON от префикса syslog, затем
извлекает поля `http_method`, `http_path` и числовой `http_status`.

| Что искать в Graylog | Как интерпретировать |
|---|---|
| `application_name:"mini-checkers-frontend-1" AND http_event:http_access` | Журнал входного Nginx с HTTP-статусами, включая блокировки WAF. |
| `application_name:"mini-checkers-event-worker-1"` | Сообщения обработчика игровых событий. При другом имени проекта подставьте имя контейнера из `docker compose ps`. |
| `api_pod:"game-api-0"` | Журнал первой реплики API. Для второй укажите `game-api-1`. |
| `http_event:http_access AND http_status:(502 OR 503 OR 504)` | Ошибка шлюза, недоступность API или истечение времени ожидания. Правило **Mini Checkers: upstream failure** отправляет POST на `/alert`. |
| `http_event:http_access AND http_status:429` | WAF ограничил запрос клиента. Правило **Mini Checkers: WAF rate limit** отправляет POST на `/warning`. |

Graylog проверяет последнюю минуту раз в минуту. Получатель работает
внутри стенда. Время и результат обработки POST видны в его журнале.
При смене локального порта передайте тесту `GRAYLOG_PORT`. Для локального
адреса тест читает пароль из `.local/security/graylog.password`.
При явном `GRAYLOG_URL` нужна переменная `GRAYLOG_ADMIN_PASSWORD`.

```bash
docker compose logs --since 10m notifications
CHECKERS_SECURITY_MONITORING=1 python3 -B tests/integration/test_security_monitoring.py -v
```

На демонстрационном стенде добавьте `CHECKERS_DISRUPTIVE=1` к команде теста,
чтобы воспроизвести оба условия. Тест останавливает обе реплики Game API,
проверяет ошибку при запросе к приложению, возвращает поды,
вызывает лимит WAF и дожидается ответов `POST /alert 204` и `POST /warning 204`.

## Откуда приходят записи

Драйвер Docker syslog передаёт записи на `10.10.5.2:1514/udp` в сети
`security`. Порт syslog не публикуется на хосте. Первые UDP-сообщения
могут потеряться, если сервисы уже запустились, а Graylog ещё не принимает
записи. При первом запуске в поиске могут отсутствовать сервисы,
которые пишут только при старте. Для диагностики используйте
`docker compose logs postgres-init rabbitmq-init graylog-setup`.

Nginx в сервисе `notifications`
принимает уведомления по HTTP и отправляет копию журнала доставки в Graylog.
Диагностика доступна через `docker compose logs notifications`.

Fluent Bit в контейнере `pod-logs` читает журналы двух подов Game API
из тома `/var/log/pods`. При первом чтении он забирает записи с начала файла,
затем продолжает с сохранённого места. Docker передаёт их в Graylog через
syslog. Graylog извлекает имя пода из пути `pod_log` и записывает его
в поле `api_pod`. Для поиска обеих реплик используйте
`application_name:"mini-checkers-pod-logs-1"` с именем вашего контейнера.

Если на машине включены таймер бэкапов или проектный firewall, их сообщения
пишутся в systemd journal. Чтобы передавать новые записи при демонстрации,
запустите соответствующую команду на хосте. Для чтения журнала ядра нужны
права на этот журнал.

```bash
journalctl --user -fu mini-checkers-backup.service -n 0 -o cat |
  logger --rfc5424 --udp --server 10.10.5.2 --port 1514 --tag checkers-backup
journalctl -kf -n 0 -o cat --grep='mc-fw-drop:' |
  logger --rfc5424 --udp --server 10.10.5.2 --port 1514 --tag checkers-firewall
```
