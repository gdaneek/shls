# Журналы и уведомления в Graylog

Graylog Open собирает stdout и stderr сервисов Mini Checkers. В **Search**
можно найти записи конкретного контейнера, в **Alerts** — сбои на входе
в игру и срабатывания ограничения запросов. MongoDB хранит настройки Graylog,
OpenSearch — индексы. Их порты доступны только внутри подсистемы мониторинга.

## Первый запуск на Linux

Заполните корневой `.env` для [стенда мониторинга](monitoring.md). Добавьте
`GRAYLOG_PASSWORD_SECRET` из вывода `openssl rand -hex 48` и сохраните это
значение для следующих запусков. Выберите пароль пользователя `admin`.
Следующая команда читает его без вывода на экран. Запишите полученный
хеш из первого столбца в `GRAYLOG_ROOT_PASSWORD_SHA2` в том же `.env`.

```bash
read -rsp 'Пароль Graylog: ' GRAYLOG_ADMIN_PASSWORD && echo
printf '%s' "$GRAYLOG_ADMIN_PASSWORD" | sha256sum
export GRAYLOG_ADMIN_PASSWORD
```

Из корня проекта выполните:

```bash
infra/tls/pki.sh init
install -d -m 0700 .local/security build/monitoring
install -d -m 0733 .local/security/syslog
install -d -m 0755 build/monitoring/balancing
export COMPOSE_FILE=docker-compose.yml:infra/monitoring/compose.yaml:infra/security/compose.yaml:infra/security/logging.yaml
docker compose up -d --wait notifications mongodb opensearch graylog
python3 infra/security/configure.py
docker compose up -d --build --wait
infra/postgres/configure-monitoring.sh
```

Если OpenSearch сообщит о низком `vm.max_map_count`, проверьте параметр
командой `sysctl vm.max_map_count`. Документация OpenSearch указывает
значение 262144 или выше. [Настройки OpenSearch](https://docs.opensearch.org/2.19/install-and-configure/install-opensearch/index/#important-settings)

Порядок важен при первом запуске. После настройки входа Graylog сможет
принять и стартовые журналы приложения. Настройки и индексы сохраняются
в именованных томах. Повторный запуск `configure.py` обновляет правила.
Веб-интерфейс доступен на `https://localhost:9000` с проектным CA.
Если порт изменён в `.env`, укажите фактический адрес в `GRAYLOG_URL`
перед запуском скрипта настройки или теста.

Если VPN блокирует опубликованный порт Docker, задайте в `.env`
`GRAYLOG_HTTP_EXTERNAL_URI=https://localhost:19000/` до запуска Graylog.
В отдельном терминале с тем же `COMPOSE_FILE` откройте локальный TLS-туннель:

```bash
socat TCP-LISTEN:19000,bind=127.0.0.1,reuseaddr,fork 'EXEC:docker compose exec -T notifications nc graylog 9000'
```

Для браузера используйте `https://localhost:19000`, а в терминале настройки
и проверок экспортируйте `GRAYLOG_URL=https://localhost:19000`.

## Что видно на стенде

У строки Nginx Graylog сначала отделяет JSON от префикса syslog, затем
извлекает поля `http_method`, `http_path` и числовой `http_status`.

| Что искать в Graylog | Как интерпретировать |
|---|---|
| `application_name:"mini-checkers-event-worker-1"` | Сообщения обработчика игровых событий. При другом имени проекта подставьте имя контейнера из `docker compose ps`. |
| `http_event:http_access AND http_status:(502 OR 504)` | Nginx получил ошибку шлюза при обращении к приложению. Правило **Mini Checkers: upstream failure** отправляет POST на `/alert`. |
| `http_event:http_access AND http_status:429` | WAF ограничил запрос клиента. Правило **Mini Checkers: WAF rate limit** отправляет POST на `/warning`. |

Graylog проверяет последнюю минуту раз в минуту. Получатель работает
внутри стенда. Время и результат обработки POST видны в его журнале.
Для проверки в новой оболочке снова задайте `COMPOSE_FILE` и экспортируйте
`GRAYLOG_ADMIN_PASSWORD` с паролем администратора, как при первом запуске.

```bash
docker compose logs --since 10m notifications
CHECKERS_SECURITY_MONITORING=1 python3 -B tests/integration/test_security_monitoring.py -v
```

На демонстрационном стенде добавьте `CHECKERS_DISRUPTIVE=1` к команде теста,
чтобы воспроизвести оба условия. Тест останавливает и возвращает Game API,
вызывает лимит WAF и дожидается ответов `POST /alert 204` и `POST /warning 204`.

## Откуда приходят записи

Драйвер Docker syslog передаёт записи через Unix-сокет в
`.local/security/syslog`. Nginx в сервисе `notifications` пересылает их на
внутренний UDP-вход Graylog и принимает HTTP-уведомления. Внешнего порта syslog
нет. Недоступность входа Graylog может привести к потере датаграмм.
Доступ к каталогу сокета на хосте ограничен владельцем `.local/security`.
Сам Nginx отправляет в Graylog копию журнала доставки. Его диагностические
ошибки доступны через `docker compose logs notifications`.

Для дополнительного стенда с балансировкой выполните
`CHECKERS_SECURITY_MONITORING=1 infra/balancing/start.sh` после основного запуска.
Узел K3s пишет через тот же сокет. Fluent Bit читает файлы подов frontend,
его экспортёра и HAProxy из тома узла. В поле `message` сохраняется путь
к файлу с именами пода и контейнера.

Если на машине включены таймер бэкапов или проектный firewall, их сообщения
пишутся в systemd journal. Чтобы передавать новые записи при демонстрации,
запустите соответствующую команду на хосте. Для чтения журнала ядра нужны
права на этот журнал.

```bash
journalctl --user -fu mini-checkers-backup.service -n 0 -o cat |
  logger --rfc5424 --socket .local/security/syslog/input.sock --tag checkers-backup
journalctl -kf -n 0 -o cat --grep='mc-fw-drop:' |
  logger --rfc5424 --socket .local/security/syslog/input.sock --tag checkers-firewall
```
