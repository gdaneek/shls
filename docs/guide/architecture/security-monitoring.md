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

Контейнер `graylog-setup` дожидается HTTPS-интерфейса, настраивает входы
syslog по TCP и UDP, извлечение полей Nginx и два правила уведомлений.
При повторном запуске он обновляет правила по названию. Код выхода 0
означает успешную настройку. После этого `pod-logs` начинает читать журналы подов.
Журнал настройки доступен по команде `docker compose logs graylog-setup`.
Настройки и индексы сохраняются в именованных томах.

Если OpenSearch сообщит о низком `vm.max_map_count`, проверьте параметр
командой `sysctl vm.max_map_count`. Документация OpenSearch указывает
значение 262144 или выше. [Настройки OpenSearch](https://docs.opensearch.org/2.19/install-and-configure/install-opensearch/index/#important-settings)

## Что видно на стенде

У строки Nginx Graylog сначала отделяет JSON от префикса syslog, затем
извлекает поля `http_method`, `http_path` и числовой `http_status`.

| Что искать в Graylog | Как интерпретировать |
|---|---|
| `application_name:frontend* AND http_event:http_access` | Журнал входного Nginx с HTTP-статусами, включая блокировки WAF. |
| `application_name:event-worker*` | Сообщения обоих обработчиков событий. Точное имя пода показывает `docker compose exec -T k3s kubectl get pods`. |
| `application_name:"game-api-0"` | Журнал первой реплики API. Для второй укажите `game-api-1`. |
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

Пока Graylog запускается, [драйвер Docker Fluentd](https://docs.docker.com/engine/logging/drivers/fluentd/)
хранит в памяти до 4096 сообщений на контейнер. Подключение асинхронное,
поэтому игра не ждёт систему журналирования. После настройки Graylog
контейнер `pod-logs` принимает эти записи на `10.10.5.4:24224/tcp`.
Fluent Bit отправляет накопленные журналы в Graylog по syslog на
`10.10.5.2:1514/tcp`, сохраняя имя контейнера. TCP позволяет приёмнику
регулировать скорость передачи при одновременном запуске сервисов.
Эти порты не опубликованы на хосте.

При переполнении буфера или остановке источника до отправки
сообщение может не попасть в индекс. Вывод разовых задач
доступен через `docker compose logs postgres-init rabbitmq-init graylog-setup`.

Nginx в сервисе `notifications`
принимает уведомления по HTTP и отправляет копию журнала доставки в Graylog.
Диагностика доступна через `docker compose logs notifications`.

Fluent Bit читает журналы подов с обоих рабочих узлов. Каждый узел пишет
в свой том. При первом чтении сборщик забирает записи с начала файла,
затем продолжает с сохранённого места. Он снимает оболочку CRI, сохраняет
исходное время и передаёт имя пода в `application_name`. Записи подов
поступают на тот же вход TCP, что и сообщения Compose. Это позволяет
Graylog разбирать JSON Nginx и проверять правила 429 и 502/503/504.
Диагностика самого сборщика и квитанции `notifications` передаются по
UDP на порт 1514. При этом возможна потеря пакетов.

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
