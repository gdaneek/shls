# Локальный запуск на Linux

Нужны Docker Engine, Docker Compose с поддержкой `include` и `gw_priority`,
`nftables`, `sudo`, `flock` и `openssl`. Все команды выполняются из корня проекта.

## Запуск и проверка

```bash
infra/init.sh
infra/firewall/firewall.sh apply
docker compose up --build -d --wait --wait-timeout 300
docker compose ps --all
curl -fsS --cacert .local/tls/ca.crt https://localhost:8000/api/hello
```

`infra/init.sh` готовит сертификаты и заполняет недостающие пароли.
После перезагрузки компьютера повторно примените правила firewall.

Вместе с игрой запускаются балансировщик, две реплики сайта, сбор метрик
и журналов. В списке контейнеров должны работать 25 сервисов.
Одноразовый `graylog-setup` завершает работу с кодом 0.
Ожидаемый ответ на запрос — `{"message":"hello-world"}`.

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

Для пересборки добавьте `--build` к `docker compose up`.
[Резервное копирование PostgreSQL](../architecture/reliability.md#политика-резервного-копирования)
по расписанию включается отдельно.
