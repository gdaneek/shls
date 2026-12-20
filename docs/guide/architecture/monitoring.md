# Технический мониторинг

Prometheus раз в 15 секунд собирает метрики приложения и инфраструктуры.
Grafana читает их из Prometheus. Оба сервиса входят в обычный запуск игры.

Prometheus начинает сбор метрик, не дожидаясь K3s. При первом запуске
узел K3s сохраняет сертификат центра сертификации и токен доступа к метрикам,
затем публикует адрес в `/metrics-reader/k3s.json`. Prometheus автоматически
добавляет эту цель без перезапуска.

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

Если соединение с опубликованным портом сбрасывается, Grafana доступна через
локальный TCP-туннель. Запустите его в отдельном терминале.

```bash
socat TCP-LISTEN:13000,bind=127.0.0.1,reuseaddr,fork 'EXEC:docker compose exec -T grafana nc 127.0.0.1 3000'
```

Откройте `https://localhost:13000` с тем же CA. Для проверки через этот адрес
передайте тесту `GRAFANA_PORT=13000`. Туннель работает до Ctrl+C.

## Дашборд Mini Checkers

Grafana автоматически загружает источник Prometheus и
[дашборд Mini Checkers](https://localhost:3000/d/mini-checkers/mini-checkers)
из `infra/monitoring/`. График запросов показывает входной Nginx и ответы
каждой реплики за секунду. Счётчик входа включает запросы, которые WAF
отклонил до HAProxy, и служебные обращения к Nginx. Поэтому сумма ответов
реплик может отличаться от числа входящих запросов.

По умолчанию видны последние 7 дней. Данные обновляются раз в 15 секунд. Для наблюдения за одной
партией выберите в правом верхнем углу последние 15 минут.

Карточки «Партии за период» и «Ходы за период» показывают прирост счётчиков
за выбранное время. В расчёт входят и партии, у которых ещё нет соперника.
Каждое взятие в серии считается отдельным шагом. Функция `increase` учитывает
видимые сбросы счётчиков после перезапуска API. Итоги приблизительные,
поскольку Prometheus опрашивает API с интервалом в 15 секунд.

На графике «Чтения партий в секунду» отдельные линии показывают частоту
успешных чтений из Redis и PostgreSQL. В неё входят и обновления доски зрителя.

## Что посмотреть в Explore

| Запрос PromQL | Что показывает |
|---|---|
| `sum(up)` | Число доступных целей. В штатной конфигурации ожидается 15. |
| `count by (job) (up == 1)` | Доступные цели по группам. По три для Nginx и RabbitMQ, две для PostgreSQL, по одной для Linux, HAProxy, K3s, Game API, Prometheus, Grafana и Redis. |
| `up{job="k3s"}` | Доступность метрик Kubernetes. Prometheus получает их по HTTPS с правом чтения `/metrics`. |
| `haproxy_server_status{proxy="replicas", state="UP"}` | По одной единице для каждой работающей реплики. |
| `node_memory_MemAvailable_bytes` | Доступная память Linux-хоста. Node Exporter читает хостовые файловые системы и `/proc/1/net` только для чтения. Его HTTP-порт доступен внутри сети мониторинга. |
| `pg_replication_is_replica` | Текущий primary возвращает 0, standby — 1. |
| `redis_memory_used_bytes` | Объём памяти, занятый Redis. |
| `nginx_connections_active` | Активные соединения Nginx по данным `stub_status`. |
| `rabbitmq_queue_consumers` | Число потребителей очередей на узлах RabbitMQ, включая Event Worker. |
| `mini_checkers_games_created_total`, `mini_checkers_moves_total` | Созданные партии и сохранённые ходы с момента запуска Game API. |
| `mini_checkers_game_reads_total` | Успешные чтения партии по источнику, `postgres` или `redis`. |

`up` показывает, получил ли Prometheus метрики. Значения `pg_up`, `redis_up`
и `nginx_up` показывают, смог ли экспортёр опросить свой сервис. У Nginx
отдельные группы для входа (`nginx`) и реплик (`frontend`). После смены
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
Для автоматической проверки базовых целей через Grafana выполните после первого сбора
`CHECKERS_MONITORING=1 python3 -B tests/integration/test_monitoring.py -v`.
Если порт или пароль администратора менялись, передайте тесту действующие
значения в переменных окружения `GRAFANA_PORT` и `GRAFANA_ADMIN_PASSWORD`.

## Проверка балансировки

```bash
python3 -B tests/integration/test_balancing.py
```

Проверка отправляет 12 запросов через входной Nginx на порту 8000.
В `reads_by_pod` видны имена подов из заголовка `X-Frontend-Pod`.
При равномерной нагрузке без других клиентов ожидаются 6 ответов от
`frontend-0` и 6 от `frontend-1`. Браузер и тест делят лимит в 20 запросов
за минуту на один IP.

Проверить состояние подов и порты сервисов можно внутри узла K3s.

```bash
docker compose exec -T k3s kubectl get pods -o wide
docker compose exec -T k3s kubectl get services
```
