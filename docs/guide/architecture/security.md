# Сегментация и firewall

## Сети и правила

Корневой `docker-compose.yml` подключает файлы игры, балансировки, метрик
и журналов из `infra/`. Правила для шести мостов находятся
в `infra/firewall/mini-checkers.nft` (таблица `bridge mini_checkers`).

| Сеть / мост | Подсеть | Узлы: последний октет |
|---|---|---|
| `public` / `mc-public` | `10.10.1.0/24` | frontend `.3`, K3s `.4`, Prometheus `.5`, Nginx Exporter `.6`, Grafana `.7`, HAProxy `.8` |
| `data` / `mc-data` | `10.10.2.0/24` | K3s `.2`, PostgreSQL `.3` и `.5`, Redis `.4`, postgres-maintenance `.6`, postgres-init `.7`, экспортёры PostgreSQL `.8` и `.9`, Redis Exporter `.10` |
| `messaging` / `mc-msg` | `10.10.3.0/24` | K3s `.2`, RabbitMQ `.3` / `.5` / `.6`, worker `.4`, Prometheus `.7` |
| `monitoring` / `mc-monitor` | `10.10.4.0/24` | Prometheus `.2`, Grafana `.3`, Node Exporter `.4`, экспортёры PostgreSQL `.10` и `.11`, Redis Exporter `.12` |
| `security` / `mc-security` | `10.10.5.0/24` | Graylog `.2`, notifications `.3`, Fluent Bit (`pod-logs`) `.4` |
| `security-data` / `mc-sec-data` | `10.10.6.0/24` | Graylog `.2`, MongoDB `.3`, OpenSearch `.4` |

`data`, `messaging`, `monitoring` и `security-data` — внутренние Docker-сети. По умолчанию
игра с балансировкой доступна на `https://localhost:8000`. [Grafana](monitoring.md) использует
`https://localhost:3000`, [Graylog](security-monitoring.md) —
`https://localhost:9000`. Все эти порты привязаны к `127.0.0.1` хоста.

| Новое соединение | Порт назначения (по умолчанию TCP) | Решение |
|---|---|---|
| frontend → HAProxy | 8080 | ALLOW для HTTPS |
| HAProxy → K3s | 30080, 30081 | ALLOW для HTTPS |
| frontend → поды в обход HAProxy | 30080, 30081 | DROP |
| Prometheus → K3s | 6443 | ALLOW для метрик по HTTPS |
| Prometheus → HAProxy | 8405 | ALLOW |
| API → оба PostgreSQL | 5432 | ALLOW |
| postgres-init → оба PostgreSQL | 5432 | ALLOW для подготовки БД |
| PostgreSQL ↔ PostgreSQL | 5432 | ALLOW: репликация/rejoin |
| postgres-maintenance → оба PostgreSQL | 5432 | ALLOW для обслуживания |
| API → Redis | 6379 | ALLOW |
| API / worker → все RabbitMQ | 5672 | ALLOW |
| RabbitMQ ↔ RabbitMQ | 4369, 25672, 35672–35682 | ALLOW: cluster и CLI |
| Grafana → Prometheus | 9090 | ALLOW |
| Prometheus → поды API и RabbitMQ | 30080 и 30081, 15692 соответственно | ALLOW |
| Prometheus → Grafana, Node Exporter | 3000, 9100 соответственно | ALLOW |
| Prometheus → экспортёры Nginx, PostgreSQL, Redis | 9113, 9187, 9121 соответственно | ALLOW |
| Экспортёры → свои сервисы | Nginx 8082, PostgreSQL 5432, Redis 6379 | ALLOW |
| Graylog → notifications | 8080 | ALLOW для уведомлений |
| Fluent Bit → Graylog | 1514/TCP | ALLOW для журналов контейнеров Compose |
| notifications и pod-logs → Graylog | 1514/UDP | ALLOW для квитанций и журналов подов |
| Graylog → MongoDB | 27017 | ALLOW |
| Graylog → OpenSearch | 9200 | ALLOW |
| Остальные связи между контейнерами на шести мостах | любые | DROP |

Матрица описывает действующую политику после `infra/firewall/firewall.sh apply`.
Проверить её наличие и счётчики можно командой `infra/firewall/firewall.sh status`.
ARP и ответы установленных соединений разрешены. Чужие мосты пропускаются
без фильтрации этой таблицей. Остальной трафик проектных мостов учитывается
DROP-счётчиком и логируется с ограничением частоты. Worker → PostgreSQL/Redis
не имеет прямого маршрута: это сегментация, а не доказательство срабатывания DROP.

В [сетях мониторинга ИБ](security-monitoring.md) только Graylog
обращается к обеим системам хранения журналов и настроек. У `security-data`
включён [режим isolated](https://docs.docker.com/engine/network/port-publishing/#gateway-modes),
поэтому мосту не назначается адрес на хосте. MongoDB и OpenSearch
не могут устанавливать соединения друг с другом.

Контейнер `graylog-setup` разделяет с Graylog сетевое пространство
и обращается к API по HTTPS через `127.0.0.1:9000`. Docker на хосте
отправляет сообщения в Fluent Bit на `10.10.5.4:24224`. Оба пути проходят
вне [цепочки forward мостов](https://wiki.nftables.org/wiki-nftables/index.php/Bridge_filtering).
Порт 24224 закрыт для других контейнеров в сети `security`.

## Границы доверия и потеря связи

Входной Nginx сам отдаёт файлы сайта. Для API он подключается по HTTPS к HAProxy.
HAProxy проверяет сертификат выбранной реплики API и передаёт запрос
по HTTPS. Порты подов на хост не опубликованы.

На мостах nftables видит исходящий адрес узла K3s. Внутри узла действуют
[сетевые политики Kubernetes](https://kubernetes.io/docs/concepts/services-networking/network-policies/)
из `infra/balancing/workloads.yaml`. Для подов в пространстве `default`
входящие и исходящие соединения по умолчанию закрыты. У Game API есть
разрешения на обращения к PostgreSQL, Redis и AMQP. На порт 8000 поступают
запросы HAProxy и Prometheus. `externalTrafficPolicy: Local` сохраняет
их исходные адреса. Проверки с самого узла разрешены Kubernetes.

Контейнер K3s остаётся привилегированным. Оба пода работают от UID 10001,
без токена Kubernetes и дополнительных Linux capabilities. Скрипт
`infra/balancing/api.sh` подготавливает адрес primary и учётные данные
приложения в Kubernetes Secret. Шифрование секретов в хранилище K3s включено.
API проверяет доменные права и обращается к хранилищам; worker получает только
события. Сетевая доступность не заменяет авторизацию конкретного игрового действия.

Оба узла PostgreSQL принимают подключения Game API с `10.10.2.2` только
к базе `mini_checkers` под ролью `mini_checkers_api`. Это ограничение задаёт
`infra/postgres/pg_hba.conf`. Для [подготовки схемы](storage.md#схема-и-владение-данными)
`postgres-init` подключается с отдельного адреса `10.10.2.7`.

Если firewall блокирует API → PostgreSQL, процесс API остаётся живым, но
readiness и запросы, которым нужна БД, возвращают **503**. Чтение из ещё
доступного кеша может продолжиться. PostgreSQL при этом может быть исправен:
причина отказа — потеря необходимой связи. После снятия блокировки клиент БД
восстанавливает соединение.

## Применение и откат правил

Перед запуском контейнеров выполните из корня проекта

```bash
infra/firewall/firewall.sh apply
infra/firewall/firewall.sh status
```

На хосте с systemd команда `apply` проверяет конфигурацию и устанавливает
две копии под управлением root. Правила лежат в `/etc/mini-checkers.nft`,
служба — в `/etc/systemd/system/mini-checkers-firewall.service`.
[Служба](https://www.freedesktop.org/software/systemd/man/latest/systemd.unit.html)
запускает `nft` сразу и при старте Docker, до запуска его демона. Содержимое
рабочей копии при загрузке не читается. После правок повторите `apply`.
Без systemd повторный вызов нужен также после перезагрузки.

`status` выводит таблицу `bridge mini_checkers` и на хосте с systemd
статус автозапуска `enabled`. Служба выполняется однократно.
Если она завершится с ошибкой, Docker всё равно сможет запуститься.
Проверьте таблицу и журнал до демонстрации.

```bash
journalctl -b -u mini-checkers-firewall.service -u docker.service
```

Для отката выполните `infra/firewall/firewall.sh rollback`. Команда
отключит автозапуск, удалит установленные файлы и таблицу проекта.
Правила других приложений сохранятся.

## Проверка связности

На запущенном стенде с включённым firewall выполните
`python3 -B tests/integration/test_network.py -v`. Тест проверяет
доступность разрешённых портов, таймауты запрещённых соединений и отсутствие
маршрутов между сегментами. Если доступен `sudo -n nft`, он дополнительно
проверяет рост DROP-счётчика. Сценарий `Network.test_security_networks`
проверяет доступ Graylog к notifications, MongoDB и OpenSearch и запреты
Graylog → Fluent Bit и MongoDB → OpenSearch. Доставку UDP-сообщений
проверяет [поиск по индексам Graylog](security-monitoring.md).

Чтобы проверить отказ нужного соединения, на отдельном тестовом стенде
задайте `CHECKERS_ACCESS_TOKEN` с ключом игрока. Тесту нужны права на
изменение правил через `sudo -n nft`. Во время проверки Game API временно
теряет доступ к PostgreSQL.

```bash
CHECKERS_DISRUPTIVE=1 python3 -B tests/integration/test_firewall_failure.py -v
```

Пока соединение заблокировано, проверка готовности Game API возвращает 503.
Тест удаляет временное правило, дожидается ответа 200 и сверяет исходную политику.

## Прикладные ограничения доступа

На входе Nginx проверяет IP TCP-соединения по `frontend/access/clients.conf`.
После проверок WAF он передаёт запрос в HAProxy по TLS.
Клиенты за NAT видны под адресом трансляции. Входной Nginx принимает TLS 1.2/1.3.
У Nginx, HAProxy, Grafana, Graylog и Game API отдельные ключи и сертификаты
от общего локального CA. Реплики API используют одну сервисную пару.
Выпуск, замена и отзыв описаны в `infra/tls/README.md`.

При входе и перезагрузке страницы браузер запрашивает `GET /api/me`
и показывает доступные действия. Game API заново проверяет ключ и права
в PostgreSQL при каждом обращении к защищённому маршруту.
Страница `/admin` содержит форму входа. Данные о пользователях и делах
она запрашивает у `GET /api/users` и `GET /api/bans` с ключом администратора.
Регистратору доступна только форма создания игрока.
Играть может только `player`. Регистратор (`registrar`) создаёт игроков,
администратор (`admin`) создаёт любые аккаунты и меняет роли. Права
проверяются повторно при регистрации под блокировкой строки оператора.
Модератор (`moderator`) может заблокировать игрока в активной партии
до разбирательства. Без решения администратора блокировка истекает
через 30 дней. Только администратор видит историю дел, назначает
срок или снимает бан. Служебные роли не играют и не пишут в чат.
Удалять аккаунты и редактировать чужие сообщения через API нельзя.
Старые записи `viewer` при обновлении сохраняются без роли. Просмотр
партии остаётся открытым для всех клиентов из разрешённой сети.
Для хода и сдачи нужны токен стороны в `X-Player-Token` и ключ учётной
записи, которая заняла эту сторону. Для старых записей без имени API
проверяет роль и токен стороны. В БД хранятся SHA-256 обоих видов ключей.

## Правила WAF

Входной Nginx проверяет запросы на порту 8000 по правилам из `frontend/waf/`.
Статика и API делят одну квоту на IP независимо от выбранного пода.

| Условие | Ответ |
|---|---|
| С одного IP уже допущено 20 запросов за последние 60 секунд | 429 и `Retry-After: 60` |
| Метод отличается от GET, HEAD, POST или PATCH | 405 |
| Управление пользователями, ход, сообщение или блокировка без `Content-Type: application/json` | 415 |

Квота хранится в общей памяти входного Nginx. Каждый принятый запрос занимает
одно место на 60 секунд. Перезапуск контейнера сбрасывает счётчик.
Внутренняя проверка живости frontend на порту 8081 и проверки HAProxy
на репликах проходят вне этой квоты.

Открытие потока `GET /api/games/{id}/updates` расходует один запрос.
Снимки доски и чата приходят в теле этого ответа. Переподключение,
ручное обновление, каждый ход и отправка сообщения расходуют по запросу.
