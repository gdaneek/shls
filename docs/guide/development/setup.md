# Локальный запуск на Linux

Нужны Docker Engine, Docker Compose с поддержкой `include`, `post_start` и `gw_priority`,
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
образы для K3s в `build/k3s/images/`. Оба пода Nginx работают от непривилегированного пользователя.
В выводе `kubectl` у `frontend-0` и `frontend-1` ожидается `1/1 Running`.
Команда `firewall.sh status` должна показать таблицу `bridge mini_checkers`.
После перезагрузки компьютера повторно примените [правила firewall](../architecture/security.md).

Вместе с игрой запускаются балансировщик, две реплики сайта, сбор метрик
и журналов. В списке контейнеров должны работать 25 сервисов.
У трёх одноразовых контейнеров ожидается статус `Exited (0)`.
`postgres-init` готовит схему и права API, `rabbitmq-init` настраивает
очередь и доступ к ней, `graylog-setup` — приём журналов и уведомления.
Ожидаемый ответ на запрос — `{"message":"hello-world"}`.

Параметр `--wait` проверяет готовность всего стенда. Игра может быть доступна,
пока Graylog ещё настраивается. Если команда завершилась с ошибкой,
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

```bash
docker compose logs -f     # просмотр журналов до Ctrl+C
docker compose down        # остановка с сохранением именованных томов
docker compose up -d --wait --wait-timeout 300
```

После правок сайта обновите образ и пересоздайте контейнеры веб-интерфейса.

```bash
infra/init.sh
docker compose up -d --no-deps --force-recreate --wait --wait-timeout 180 k3s haproxy frontend
```

[Резервное копирование PostgreSQL](../architecture/reliability.md#политика-резервного-копирования)
по расписанию включается отдельно.
