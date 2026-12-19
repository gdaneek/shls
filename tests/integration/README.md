# Интеграционные проверки

Правила ходов, формат снимка партии и журнал обработчика событий проверяет
GoogleTest. Для них достаточно [сборки C++ и CTest](../../third-party/README.md).
Здесь собраны сценарии, которым нужны сервисы, браузер или утилиты стенда.

Нужны Python 3.9+ (стандартная библиотека), Docker Compose и запущенный
локальный стенд со штатным firewall. Подготовьте CA по [инструкции TLS](../../infra/tls/README.md) и выдайте тестовому игроку ключ через [API пользователей](../../docs/guide/development/api.md).
Перед запуском задайте `CHECKERS_ACCESS_TOKEN` — ключ учётной записи с ролью `player`.
Для проверок ролей в `test_access.py`, блокировок в `test_bans.py` и
админки в Firefox нужен ещё `CHECKERS_ADMIN_TOKEN`.
По умолчанию клиенты доверяют `.local/tls/ca.crt`, другой файл задаёт `CHECKERS_CA_FILE`.
Из корня проекта:

```bash
python3 -B -m unittest discover -s tests/integration -p 'test_*.py' -v
python3 -B tests/integration/test_captures.py -v
```

Запускайте проверки на учебном стенде. Часть тестов оставляет партии в БД.
Проверки схемы и восстановления используют отдельные временные БД, а для
архивов создаётся временный каталог. Остановки сервисов и переключения
по умолчанию пропускаются. Для проверки опубликованного порта с хоста выполните

```bash
CHECKERS_HOST_TEST=1 python3 -B tests/integration/test_startup.py Startup.test_frontend_from_host -v
CHECKERS_HOST_TEST=1 python3 -B tests/integration/test_updates.py -v
```

Отказные проверки запускайте отдельно, без параллельной игры:

```bash
CHECKERS_DISRUPTIVE=1 python3 -B tests/integration/test_failure.py -v
CHECKERS_DISRUPTIVE=1 python3 -B tests/integration/test_startup.py Startup.test_replica_recovery -v
CHECKERS_DISRUPTIVE=1 python3 -B tests/integration/test_postgres_failover.py -v
CHECKERS_DISRUPTIVE=1 python3 -B tests/integration/test_rabbitmq_failover.py -v
CHECKERS_DISRUPTIVE=1 python3 -B tests/integration/test_firewall_failure.py -v
CHECKERS_DISRUPTIVE=1 python3 -B tests/integration/test_captures.py Captures.test_chain_survives_api_restart -v
```

Отказные тесты останавливают сервисы, меняют роли PostgreSQL и `.env`, создают бэкапы.
После прерванного PostgreSQL failover сначала проверьте роли и выполните
rejoin; старый primary нельзя запускать вслепую. Firewall требует sudo/nft.
Контекстные менеджеры `stopped`/`crashed` запускают остановленные ими
контейнеры и восстанавливают restart policy при ошибке, Ctrl-C и SIGTERM;
firewall-тест удаляет свою временную таблицу. Проверка авторестарта процессов
полагается на Docker restart policy. Ошибка запуска контейнера или SIGKILL
тестового процесса могут потребовать ручного восстановления.
При отключённом проектном firewall сетевой тест принимает `FIREWALL=off`;
эта переменная меняет ожидания теста, но сама правила не отключает.
Проверка DROP-счётчика выполняется при доступном `sudo -n nft`, иначе
выводится `INFO`; TCP-пробы продолжают проверяться.

Для браузерных проверок нужны Firefox, geckodriver и certutil из libnss3-tools.

```bash
python3 -B tests/integration/test_ui.py
python3 -B tests/integration/test_ui.py --full
python3 -B tests/integration/test_roles_ui.py
python3 -B tests/integration/test_replay_ui.py
```

Первая команда открывает игру через публичный WAF с обычной проверкой сертификата.
По умолчанию это `https://127.0.0.1:8000`. Адрес меняется через `FRONTEND_URL`.
При исчерпанной квоте дождитесь срока из `Retry-After`. Для запуска через
TCP-туннель в контейнер frontend добавьте `--docker-bridge`. Отдельная проверка
`--http-only` выполняется без Firefox.

`--full` проверяет игру в двух вкладках, чат, автообновление и сдачу.
`test_roles_ui.py` проверяет выдачу ключей, смену ролей и рассмотрение бана.
`test_replay_ui.py` открывает партию по ссылке и перематывает ходы у зрителя.
Эти три сценария запускайте по очереди. Каждый поднимает временный Nginx
на loopback в сети frontend и обращается к тому же Game API.

Команды обслуживания находятся в `infra/backups/`, `infra/postgres/` и
`infra/rabbitmq/`.

## Короткие замеры параметров обслуживания

Нужны Python 3.9+, запущенный стек и `CHECKERS_ACCESS_TOKEN`. Для MTTR также
нужен Docker CLI. На публичном входе пробы раз в секунду исчерпывают лимит
WAF в 20 запросов за минуту. Ответы 429 учитываются как неудачные чтения
и могут помешать замеру восстановления. Запускайте команды по очереди,
из корня проекта.

```bash
bash tests/integration/measure-sli.sh 180
CHECKERS_DISRUPTIVE=1 bash tests/integration/measure-mttr.sh 5
```

Первый запуск наблюдает чтение одной новой партии три минуты: доля корректных
ответов, p95 успешных чтений, проверка целей ≥99% и ≤0,5 с **за весь запуск**.
Запросы идут с хоста через `https://127.0.0.1:8000/api`; адрес меняется переменной
`BASE_URL`. Это сквозное HTTP-время, в отличие от измерения внутри API в
`test_slo.py`. Прокси из переменных окружения не используются. Проверка доставки
событий в эти два запуска не входит.

Второй запуск пять раз завершает **только процесс Game API** сигналом SIGTERM
и проверяет автоматический рестарт, readiness и сохранность партии. Redis и
worker продолжают работать. Время измеряется от начала команды сигнала до трёх
успешных проверок после рестарта, включая накладные расходы Docker и опроса.
Между сбоями выдерживается 12 с; предел ожидания одного восстановления — 60 с.
Считаются среднее и максимум; цель среднего — ≤30 с, соблюдение 30 с в каждом
повторении показывается отдельно. При таймауте среднее не выдаётся. При прерывании
или таймауте выполняется `docker start` исходного API-контейнера.

Журналы проб и итоговая сводка сохраняются в `build/service-metrics/*.jsonl`.
Код выхода: 0 — цели выполнены, 1 — не выполнены, 2 — ошибка/прерывание.
Тестовые партии остаются в БД; токены в журнал не записываются.

SLI-скрипт считает переходы исправного чтения в отказ и приблизительное время
работы между ними с разрешением около секунды плюс задержки запросов. Если
отказов нет, MTBF равен `null`: известен только безотказный интервал наблюдения.
Короткий замер не является недельным наблюдением. Для настоящей недели можно
передать `604800` вместо `180`; искусственные отказы параллельно не запускать.

## Проверка WAF

```bash
docker compose build frontend
python3 -B tests/integration/test_waf.py -v
```

Тест запускает временные контейнеры в отдельной сети без опубликованных портов.
Проверяются оба HTTPS-входа, граница 20 запросов, восстановление квоты через 60 с,
статусы 405 и 415 и передача разрешённых запросов в тестовый HTTPS-сервер.

## Балансировка и мониторинг

```bash
python3 -B tests/integration/test_balancing.py
CHECKERS_MONITORING=1 python3 -B tests/integration/test_monitoring.py -v
CHECKERS_SECURITY_MONITORING=1 python3 -B tests/integration/test_security_monitoring.py -v
```

Дайте Prometheus собрать первый набор метрик. В Graylog дождитесь
индексации. Балансировщик проверяется на основном порту 8000 четырьмя
клиентами по три запроса. Для дополнительного входа K3s задайте `--port 18080`.
Для нагрузки в 120 запросов добавьте `--reads 30`. При такой нагрузке ожидаются ответы 429.

## Сценарии

| Файл | Что проверяет |
|---|---|
| `test_monitoring.py` | Через Grafana проверяет сбор штатных и прикладных метрик. На [стенде мониторинга](../../docs/guide/architecture/monitoring.md) запустите `CHECKERS_MONITORING=1 python3 -B tests/integration/test_monitoring.py -v`. |
| `test_security_monitoring.py` | На [стенде Graylog](../../docs/guide/architecture/security-monitoring.md) с `CHECKERS_SECURITY_MONITORING=1` проверяет журналы сервисов. Дополнительно задайте `CHECKERS_DISRUPTIVE=1` для проверки уведомлений о сбое API и ограничении WAF. |
| `test_access.py` | Версии TLS, допуск и отказ по IP, выдача ключей, применение ролей и конкурентная смена прав |
| `test_bans.py` | Блокировки, решения администратора, технические поражения и таблица лидеров |
| `test_certificates.py` | Выпуск, замена и отзыв в отдельном временном CA, проверка нового и отозванного сертификатов |
| `test_startup.py` | Health, hello, БД/кеш/quorum, опубликованные порты |
| `test_flows.py` | Запись и чтение партии, кеш, чат, авторизация, конкурентные ходы и события |
| `test_updates.py` | Публичный HTTPS-поток, интервал обновления и закрытие после окончания партии |
| `test_schema.py` | Создание схемы, повторная миграция ролей и откат блокировки при ошибке записи |
| `test_network.py` | Разрешённые/запрещённые TCP-связи, изоляция сегментов, DROP-счётчик |
| `test_backup.py` | Восстановленные данные, права архива, запрет перезаписи и ротация |
| `test_slo.py` | 100 чтений, p95, доставка пяти событий за ≤15 с каждое |
| `test_failure.py` | Авторестарт, деградация, сохранность событий, потеря quorum, полный отказ брокера и outbox |
| `test_firewall_failure.py` | Ошибка SQL-связи и откат без изменения основной политики |
| `test_postgres_failover.py` | SIGKILL, promotion, чтение/запись, кеш, rejoin и backup |
| `test_rabbitmq_failover.py` | Отказ лидера, backlog, reconnect consumer, непрерывная работа клиентов и догоняние реплик |
| `test_captures.py` | Сохранение серии взятий, история ходов и событие победы |
| `test_balancing.py` | Распределение запросов между двумя репликами через HAProxy в режимах `--scenario static` и `--scenario game` |
| `test_harness.py` | Аварийный cleanup на моках без остановки стенда |
