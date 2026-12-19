# Журналы и уведомления в Graylog

Graylog Open собирает stdout и stderr сервисов Mini Checkers. В **Search**
можно найти записи конкретного контейнера, в **Alerts** — сбои на входе
в игру и срабатывания ограничения запросов. MongoDB хранит настройки Graylog,
OpenSearch — индексы. Их порты доступны только внутри подсистемы мониторинга.

## Первый запуск на Linux

Graylog запускается вместе с игрой. Из корня проекта выполните

```bash
infra/init.sh
infra/firewall/firewall.sh apply
docker compose up -d --build --wait --wait-timeout 300
docker compose logs graylog-setup
```

Откройте [Graylog](https://localhost:9000) с доверенным проектным CA.
Логин `admin`, пароль хранится в `.local/security/graylog.password`.
При обновлении сохраните этот файл и `.env`. Если в старой установке уже
задан `GRAYLOG_ROOT_PASSWORD_SHA2`, перед первым вызовом `infra/init.sh`
поместите соответствующий пароль в этот файл с правами `600`. Хеш
в `.env` нельзя использовать для входа в веб-интерфейс.

Контейнер `graylog-setup` дожидается HTTPS-интерфейса, настраивает вход
syslog, извлечение полей Nginx и два правила уведомлений. Код выхода 0
означает успешную настройку. После этого Compose запускает приложение.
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
| `application_name:"mini-checkers-frontend-1" AND http_event:http_access` | Только запросы на входе. У реплик собственные журналы, включая проверки HAProxy. |
| `application_name:"mini-checkers-event-worker-1"` | Сообщения обработчика игровых событий. При другом имени проекта подставьте имя контейнера из `docker compose ps`. |
| `http_event:http_access AND http_status:(502 OR 504)` | Nginx получил ошибку шлюза при обращении к приложению. Правило **Mini Checkers: upstream failure** отправляет POST на `/alert`. |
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
чтобы воспроизвести оба условия. Тест останавливает и возвращает Game API,
вызывает лимит WAF и дожидается ответов `POST /alert 204` и `POST /warning 204`.

## Откуда приходят записи

Драйвер Docker syslog передаёт записи на `10.10.5.2:1514/udp` в сети
`security`. Порт syslog не публикуется на хосте. При недоступности
Graylog возможна потеря датаграмм. Nginx в сервисе `notifications`
принимает уведомления по HTTP и отправляет копию журнала доставки в Graylog.
Диагностика доступна через `docker compose logs notifications`.

Для [сценария K3s](monitoring.md) Fluent Bit читает файлы подов frontend,
экспортёров и HAProxy из тома узла. В поле `message` сохраняется путь
к файлу с именами пода и контейнера.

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
