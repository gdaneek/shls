# Технический мониторинг

Prometheus раз в 15 секунд собирает метрики приложения и инфраструктуры.
Grafana читает их из Prometheus. Оба сервиса запускаются поверх обычного Compose-стека.

## Запуск на Linux

Для нового стенда сначала заполните корневой `.env` по `.env.example`,
как для обычного запуска игры. Затем задайте `POSTGRES_EXPORTER_PASSWORD` и `GRAFANA_ADMIN_PASSWORD`.
Для каждого пароля отдельно выполните `openssl rand -hex 32`. Существующие настройки
проекта и значение `POSTGRES_PRIMARY_HOST` сохраните.

```bash
infra/tls/pki.sh init
install -d -m 0700 build/monitoring
install -d -m 0755 build/monitoring/balancing
export COMPOSE_FILE=docker-compose.yml:infra/monitoring/compose.yaml
docker compose up -d --build --wait
infra/postgres/configure-monitoring.sh
```

Если на хосте включён проектный firewall, примените обновлённую политику
командой `infra/firewall/firewall.sh apply`. Скрипт PostgreSQL создаёт роль
`mini_checkers_monitor` на текущем primary и выдаёт ей `pg_monitor`. Для смены
пароля экспортёров обновите `.env`, повторите `docker compose up -d --wait`
и снова запустите скрипт. Пароль Grafana из `.env` задаёт пароль `admin` при
создании тома. Позднее его можно сменить через профиль в Grafana.

Откройте `https://localhost:3000` с доверенным проектным CA и войдите как `admin`.
В **Explore** уже выбран источник **Prometheus**. Интерфейс Grafana привязан к
loopback хоста. Команда `curl --fail --cacert .local/tls/ca.crt https://localhost:3000/api/health`
показывает версию Grafana и состояние её базы. Prometheus и экспортёры обслуживают внутренние адреса. При ротации
сертификата пересоздайте также Grafana командой
`docker compose up -d --no-deps --force-recreate grafana`.

Если соединение с опубликованным портом сбрасывается, Grafana доступна через
локальный TCP-туннель. Запустите его в терминале с тем же `COMPOSE_FILE`.

```bash
socat TCP-LISTEN:13000,bind=127.0.0.1,reuseaddr,fork 'EXEC:docker compose exec -T grafana nc 127.0.0.1 3000'
```

Откройте `https://localhost:13000` с тем же CA. Для проверки через этот адрес
передайте тесту `GRAFANA_PORT=13000`. Туннель работает до Ctrl+C.

## Дашборд Mini Checkers

На новом стенде откройте **Dashboards → Import** и загрузите
`infra/monitoring/mini-checkers.json`. Источник Prometheus уже настроен в Compose.

[Mini Checkers](https://localhost:3000/d/mini-checkers/mini-checkers) открывается
за последние 7 дней и обновляется раз в 15 секунд. Для наблюдения за одной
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
| `count by (job) (up == 1)` | Число доступных целей. В базовом стенде их 11, в том числе две для PostgreSQL и три для RabbitMQ. |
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

## Стенд с балансировкой

На стенде с балансировкой доступны статистика HAProxy, метрики K3s и счётчики
каждого frontend-пода. Подключите их к запущенному Prometheus из корня проекта.

```bash
export COMPOSE_FILE=docker-compose.yml:infra/monitoring/compose.yaml:infra/balancing/ingress.yaml
infra/balancing/start.sh
infra/balancing/monitoring.sh
docker compose kill -s HUP prometheus
```

Prometheus обнаруживает поды через Kubernetes API. В Explore запрос
`up{job=~"k3s|haproxy|nginx-exporter"}` покажет узел, балансировщик и каждую
реплику. `haproxy_backend_current_sessions` показывает соединения на стороне
бэкенда. Перед отключением кластера удалите файл
`build/monitoring/balancing/scrapes.yml` и снова отправьте Prometheus сигнал HUP.
