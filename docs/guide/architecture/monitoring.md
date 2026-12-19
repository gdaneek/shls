# Технический мониторинг

Prometheus раз в 15 секунд собирает метрики приложения и инфраструктуры.
Grafana читает их из Prometheus. Оба сервиса входят в обычный запуск игры.

## Запуск на Linux

```bash
infra/init.sh
infra/firewall/firewall.sh apply
docker compose up -d --build --wait --wait-timeout 300
```

На новой установке PostgreSQL создаёт роль `mini_checkers_monitor` с правами
`pg_monitor`. Если том уже существовал до подключения мониторинга, после
старта выполните `infra/postgres/configure-monitoring.sh`. Снова запустите этот
скрипт при смене `POSTGRES_EXPORTER_PASSWORD` после обновления контейнеров.
Значение `GRAFANA_ADMIN_PASSWORD` задаёт пароль пользователя `admin`
при создании тома. Позднее его можно сменить через профиль в Grafana.

Откройте `https://localhost:3000` с доверенным проектным CA и войдите как `admin`.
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

Источник Prometheus и [дашборд](https://localhost:3000/d/mini-checkers/mini-checkers)
загружаются автоматически из `infra/monitoring/`. График запросов показывает
входной Nginx и ответы каждой реплики за секунду.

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
| `count by (job) (up == 1)` | Число доступных целей. При обычном запуске их 14, включая HAProxy, три Nginx, два PostgreSQL и три RabbitMQ. |
| `haproxy_server_status{proxy="replicas", state="UP"}` | По одной единице для каждой работающей реплики. |
| `node_memory_MemAvailable_bytes` | Доступная память Linux-хоста. Node Exporter читает хостовые файловые системы и `/proc/1/net` только для чтения. Его HTTP-порт доступен внутри сети мониторинга. |
| `pg_replication_is_replica` | Текущий primary возвращает 0, standby — 1. |
| `redis_memory_used_bytes` | Объём памяти, занятый Redis. |
| `nginx_connections_active` | Активные соединения Nginx по данным `stub_status`. |
| `rabbitmq_queue_consumers` | Число потребителей очередей на узлах RabbitMQ, включая Event Worker. |
| `mini_checkers_games_created_total`, `mini_checkers_moves_total` | Созданные партии и сохранённые ходы с момента запуска Game API. |
| `mini_checkers_game_reads_total` | Успешные чтения партии по источнику, `postgres` или `redis`. |

`pg_up` и `redis_up` показывают, смог ли экспортёр прочитать статистику
своего сервиса. По `up` видно, успешно ли Prometheus опросил саму цель.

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
В `reads_by_pod` видны обе реплики по заголовку `X-Frontend-Pod`.
Проверка делит с браузером лимит в 20 запросов за минуту на один IP.

## Дополнительный сценарий с подами K3s

На выделенной Linux-машине с Docker выполните `infra/balancing/start.sh`.
Скрипт запускает основной стенд и отдельный привилегированный узел K3s,
загружает в него образы, настраивает два пода frontend и HAProxy, сбор
метрик и журналов. Порт 8000 остаётся у основного маршрута. Подам соответствует
`python3 -B tests/integration/test_balancing.py --port 18080`.
На хосте с VPN сетевые правила K3s могут нарушить связь между контейнерами.

Prometheus обнаруживает поды через Kubernetes API. Запрос
`up{job=~"k3s|k3s-haproxy|k3s-nginx-exporter"}` показывает узел, балансировщик
и обе реплики. Для возврата к обычному запуску отключите дополнительные
цели, остановите проект K3s и пересоздайте входной Nginx.

```bash
mv build/monitoring/balancing/scrapes.yml build/monitoring/scrapes.disabled
docker compose kill -s HUP prometheus
docker compose -f infra/balancing/compose.yaml -f infra/balancing/security.yaml down
docker compose up -d --no-deps --force-recreate --wait frontend
```
