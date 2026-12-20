# Локальный запуск на Linux

Нужны Docker Engine с Buildx, Docker Compose с поддержкой `include`, `post_start` и `gw_priority`,
`nftables`, `sudo`, `flock` и `openssl`. Узел K3s работает в привилегированном
контейнере. Устанавливать Kubernetes или `kubectl` на хосте не требуется.
Все команды выполняются из корня проекта.

## Запуск и проверка

```bash
infra/init.sh
infra/firewall/firewall.sh apply
docker compose up --build -d --wait --wait-timeout 300
docker compose ps --all
docker compose exec -T k3s kubectl get pods
infra/firewall/firewall.sh status
curl -fsS --cacert .local/tls/ca.crt https://localhost:8000/api/hello
```

`infra/init.sh` готовит сертификаты, заполняет недостающие пароли и сохраняет
образы Game API и `pause` для K3s в `build/k3s/api-images/`.
В выводе `kubectl` у подов `game-api-0` и `game-api-1` ожидается `1/1 Running`.
Обе реплики работают от непривилегированного пользователя.
Команда `firewall.sh status` должна показать таблицу `bridge mini_checkers`.
На хосте с systemd команда `apply` включает загрузку [правил firewall](../architecture/security.md)
перед запуском Docker. В выводе `status` ожидается также `enabled`. Без systemd
после перезагрузки повторите `apply`.

При доступном пользовательском systemd `infra/init.sh` устанавливает
и запускает `mini-checkers-postgres.service` от имени текущего пользователя.
Служба следит за [репликацией PostgreSQL](../architecture/reliability.md#postgresql-primary-и-standby)
на хосте. Ей нужен доступ к Docker. Без пользовательского systemd
запустите `infra/postgres/watch-postgres.sh` в отдельном терминале
и оставьте процесс работающим на время демонстрации.

Вместе с игрой запускаются балансировщик, сбор метрик и журналов.
В списке Compose ожидаются 22 работающих контейнера. Оба пода Game API
работают внутри контейнера `k3s` и видны через `kubectl`.
У трёх одноразовых контейнеров ожидается статус `Exited (0)`.
`postgres-init` готовит схему и права API, `rabbitmq-init` настраивает
очередь и доступ к ней, `graylog-setup` — приём журналов и уведомления.
Ожидаемый ответ на запрос — `{"message":"hello-world"}`.

Параметр `--wait` ждёт готовности сервисов Compose. Для K3s и HAProxy
достаточно одной готовой реплики API. Вторая может ещё запускаться.
Если команда завершилась с ошибкой,
проверьте состояние сервисов через `docker compose ps --all` и готовность
игрового API по адресу `https://localhost:8000/api/health/ready`.

Для [проверки распределения запросов](../architecture/monitoring.md#проверка-балансировки)
выполните `python3 -B tests/integration/test_balancing.py`.

Импортируйте `.local/tls/ca.crt` как доверенный центр сертификации для сайтов
в тестовом профиле браузера. Откройте [Mini Checkers](https://localhost:8000/).
По умолчанию сайт доступен только на этом компьютере. Если вы меняли
`API_PORT` в `.env`, подставьте свой порт вместо 8000.

## Доступ

- [Управление игрой](https://localhost:8000/admin) открывается по ключу
  администратора или регистратора. Порядок создания администратора и выдачи
  ключей игрокам описан в разделе [«Вход на сайте»](api.md#вход-на-сайте).
- Для [партии на одном компьютере](api.md#как-открыть-партию) нужны два
  ключа игроков. После создания игры откройте «Вторую вкладку» рядом с ID
  партии и войдите в ней со вторым ключом.
- В [Grafana](https://localhost:3000/d/mini-checkers/mini-checkers) и
  [Graylog](https://localhost:9000/) войдите как `admin`. Начальный пароль
  Grafana указан в `GRAFANA_ADMIN_PASSWORD` в `.env`, пароль Graylog хранится
  в `.local/security/graylog.password`. Проверка [метрик](../architecture/monitoring.md)
  и [журналов](../architecture/security-monitoring.md) описана отдельно.

## Остановка и повторный запуск

Если запущен отдельный контейнер `game-api`, он занимает адреса
`10.10.2.2` и `10.10.3.2`, которые теперь нужны K3s. Запланируйте
остановку игры. Из корня проекта после `infra/init.sh` проверьте список
контейнеров проекта и выполните `docker compose down --remove-orphans`
перед обычным запуском. Команда удалит и контейнеры проекта, которых
больше нет в конфигурации. Именованные тома с партиями и журналами
сохранятся. Оставьте на месте `.env` и `.local/`.

```bash
docker compose logs -f     # просмотр журналов до Ctrl+C
docker compose down        # остановка с сохранением именованных томов
docker compose up -d --wait --wait-timeout 300
```

После правок сайта достаточно пересобрать входной Nginx.

```bash
docker compose up -d --no-deps --build frontend
```

После правок кода Game API обновите поды работающего стенда.

```bash
infra/balancing/build-api.sh --deploy
```

Скрипт присваивает образу тег по первым 16 символам его идентификатора,
импортирует образ в containerd узла K3s и применяет манифест. При смене
тега StatefulSet по очереди обновляет поды. Скрипт ждёт их готовности.
Замена паролей и [сертификатов](../architecture/security.md#прикладные-ограничения-доступа)
проводится отдельно.

[Резервное копирование PostgreSQL](../architecture/reliability.md#политика-резервного-копирования)
по расписанию включается отдельно.
