# Технический мониторинг

Prometheus раз в 15 секунд собирает метрики приложения и инфраструктуры.
Grafana читает их из Prometheus. Оба сервиса входят в обычный запуск игры.

Prometheus начинает сбор метрик, не дожидаясь K3s. При первом запуске
узел K3s сохраняет сертификат центра сертификации и токен доступа к метрикам,
затем публикует адрес в `/metrics-reader/k3s.json`. Prometheus автоматически
добавляет эту цель без перезапуска.

На каждом рабочем узле в сети `public` (`10.10.1.9` и `10.10.1.10`)
Prometheus опрашивает Game API на порту `30081` и экспортёр Nginx
на `30083`. NodePort направляет запрос к поду на том же узле.
Метка `instance` указывает адрес узла и порт. Чтобы сопоставить
реплику с узлом, выполните `docker compose exec -T k3s kubectl get pods -o wide`.
Метрики обоих HAProxy доступны Prometheus на порту `8405`, в том числе
у резервного экземпляра.

## Метрики подсистемы журналов

Graylog отдаёт встроенные метрики по адресу `graylog:9833/api/metrics/prometheus`.
Для MongoDB и OpenSearch работают два экспортёра. Они подключаются к
своим хранилищам через `security-data` и отдают метрики только в сети
`monitoring`. У Prometheus нет прямого подключения к этим хранилищам.
[Сетевые правила](security.md#сети-и-правила) разрешают опрос Graylog
на порту 9833 и закрывают для Prometheus его интерфейс управления.

После обновления конфигурации примените правила firewall и пересоздайте
изменённые сервисы по [инструкции запуска](../development/setup.md).
Если на существующем стенде не появились новые панели, выполните
`docker compose restart grafana` для повторной загрузки дашборда.

## Вход в Grafana

При [запуске](../development/setup.md) PostgreSQL использует роль
`mini_checkers_monitor` с правами `pg_monitor` для сбора метрик.
Если роль отсутствует или изменился `POSTGRES_EXPORTER_PASSWORD`, после
обновления контейнеров выполните `infra/postgres/configure-monitoring.sh`.
Значение `GRAFANA_ADMIN_PASSWORD` задаёт пароль пользователя `admin`
при создании тома. Позднее его можно сменить через профиль в Grafana.

Откройте [Grafana](https://localhost:3000) с доверенным проектным CA и войдите как `admin`.
При изменении `GRAFANA_PORT` в `.env` подставьте новый порт в адрес.
В **Explore** уже выбран источник **Prometheus**. Интерфейс Grafana привязан к
loopback хоста. Команда `curl --fail --cacert .local/tls/ca.crt https://localhost:3000/api/health`
показывает версию Grafana и состояние её базы. Prometheus и экспортёры обслуживают внутренние адреса. При ротации
сертификата пересоздайте также Grafana командой
`docker compose up -d --no-deps --force-recreate grafana`.

## Дашборд Mini Checkers

Grafana автоматически загружает источник Prometheus и
[дашборд Mini Checkers](https://localhost:3000/d/mini-checkers/mini-checkers)
из `infra/monitoring/`. На графике трафика показаны суммарное число
HTTP-запросов в секунду на двух Nginx и частота TCP-соединений с каждым
веб-подом по данным HAProxy. Одно соединение может обслужить несколько
HTTP-запросов. Счётчик Nginx учитывает также статику, служебные проверки
и запросы, отклонённые WAF.

По умолчанию видны последние 7 дней. Данные обновляются раз в 15 секунд. Для наблюдения за одной
партией выберите в правом верхнем углу последние 15 минут.

Карточки «Партии за период» и «Ходы за период» показывают прирост счётчиков
обеих реплик за выбранное время. В расчёт входят и партии, у которых ещё нет соперника.
Каждое взятие в серии считается отдельным шагом. Функция `increase` учитывает
видимые сбросы счётчиков после перезапуска API. Итоги приблизительные,
поскольку Prometheus опрашивает API с интервалом в 15 секунд.

На графике «Чтения партий в секунду» отдельные линии показывают частоту
успешных чтений из Redis и PostgreSQL. В неё входят и обновления доски зрителя.

## Что посмотреть в Explore

| Запрос PromQL | Что показывает |
|---|---|
| `sum(up)` | Число доступных целей. В штатной конфигурации ожидается 19. |
| `count by (job) (up == 1)` | Доступные цели по группам. Три для RabbitMQ, по две для PostgreSQL, Game API, Nginx и HAProxy, по одной для Linux, K3s, Prometheus, Grafana, Redis, Graylog, MongoDB и OpenSearch. |
| `up{job="k3s"}` | Доступность метрик Kubernetes. Prometheus получает их по HTTPS с правом чтения `/metrics`. |
| `up{job="game-api"}` | Успешность последнего сбора с каждого пода. |
| `haproxy_server_status{proxy="replicas", state="UP"}` | Готовность обоих веб-подов с точки зрения каждого HAProxy. Значение 1 означает успешную проверку `/health/ready`. |
| `gl_journal_entries_uncommitted` | Сколько записей ожидают подтверждения в журнале Graylog. |
| `mongodb_ss_connections{conn_type="current"}` | Открытые соединения MongoDB. Активные соединения показывает метка `conn_type="active"`. |
| `elasticsearch_jvm_memory_used_bytes{job="opensearch",area="heap"}` | Занятая память кучи JVM узла OpenSearch. Префикс метрик задаёт Elasticsearch Exporter. |
| `node_memory_MemAvailable_bytes` | Доступная память Linux-хоста. Node Exporter читает хостовые файловые системы и `/proc/1/net` только для чтения. Его HTTP-порт доступен внутри сети мониторинга. |
| `pg_replication_is_replica` | Текущий primary возвращает 0, standby — 1. |
| `redis_memory_used_bytes` | Объём памяти, занятый Redis. |
| `nginx_connections_active` | Активные соединения Nginx по данным `stub_status`. |
| `rabbitmq_queue_consumers` | Число потребителей очередей на узлах RabbitMQ, включая Event Worker. |
| `mini_checkers_games_created_total`, `mini_checkers_moves_total` | Созданные партии и сохранённые ходы с момента запуска Game API. |
| `mini_checkers_game_reads_total` | Успешные чтения партии по источнику, `postgres` или `redis`. |

`up` показывает, получил ли Prometheus метрики. Значения `pg_up`, `redis_up`,
`nginx_up`, `mongodb_up` и `elasticsearch_clusterinfo_up` показывают, смог ли экспортёр опросить свой сервис. После смены
адресов старые ряды могут оставаться на графике несколько минут. Текущий
список целей можно проверить напрямую из контейнера Prometheus.

```bash
docker compose exec -T prometheus wget -qO- 'http://10.10.4.2:9090/api/v1/targets?state=active' |
  jq -r '.data.activeTargets[] | [.labels.job, .labels.instance, .health] | @tsv'
```

Команда использует `jq` на хосте. Прямой порт Prometheus на хосте закрыт.

Войдите с [ключом игрока](../development/api.md#вход-на-сайте) и создайте
партию. После следующего сбора счётчик созданных партий вырастет на единицу.
История хранится в томе Prometheus семь дней.
Для проверки через Grafana дождитесь двух интервалов сбора и выполните
`CHECKERS_MONITORING=1 python3 -B tests/integration/test_monitoring.py -v`.
Тест учитывает данные за последние 30 секунд.
Если порт или пароль администратора менялись, передайте тесту действующие
значения в переменных окружения `GRAFANA_PORT` и `GRAFANA_ADMIN_PASSWORD`.

## Проверка балансировки

```bash
python3 -B tests/integration/test_balancing.py
```

Четыре клиента открывают по два HTTPS-соединения к общему адресу
и запрашивают `GET /api/hello`. В `reads_by_pod` видны имена веб-подов
из заголовка `X-Frontend-Pod`. Для успешной проверки нужны 8 корректных
ответов при участии обоих Nginx. Для внутреннего соединения с Game API
сервис предпочитает местный под (`PreferSameNode`). Пока он недоступен,
оба Nginx могут направлять запросы к одной и той же готовой реплике.

Для проверки чтения партии укажите `--scenario game` и передайте ключ
игрока в `CHECKERS_ACCESS_TOKEN`. Создание и завершение партии добавляют
два запроса к 8 чтениям. Браузер и тест делят лимит в 10 запросов
за минуту на один IP. Закройте вкладки с игрой и подождите минуту перед каждым прогоном.

Проверить состояние подов и порты сервисов можно внутри узла K3s.

```bash
docker compose exec -T k3s kubectl get pods -o wide
docker compose exec -T k3s kubectl get services
```
