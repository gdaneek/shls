# Локальный запуск на Linux

Нужны Docker Engine с Buildx, Docker Compose с поддержкой `include`, `post_start`,
`interface_name` и `gw_priority`,
`nftables`, `sudo`, `flock` и `openssl`. Три узла K3s работают
в привилегированных контейнерах. Устанавливать Kubernetes или `kubectl` на хосте не требуется.
Все команды выполняются из корня проекта.

## Запуск и проверка

```bash
infra/init.sh
infra/firewall/firewall.sh apply
docker compose up --build -d --wait --wait-timeout 300
docker compose ps --all
docker compose exec -T k3s kubectl get nodes
docker compose exec -T k3s kubectl get pods -o wide
infra/firewall/firewall.sh status
curl -fsS --cacert .local/tls/ca.crt https://10.10.1.20:8000/api/hello
```

`infra/init.sh` готовит сертификаты, заполняет недостающие пароли,
собирает один образ Keepalived для обоих балансировщиков и сохраняет
образы сайта, API, обработчика событий, экспортёра Nginx и `pause`
в `build/k3s/api-images/`. Оба рабочих узла импортируют эти образы в containerd.

Если при сборке Nginx и Keepalived менеджеры пакетов не могут разрешить
имена репозиториев, а на хосте DNS работает, перед запуском команд можно
выполнить `export CHECKERS_BUILD_NETWORK=host`. Это даст шагам сборки этих
двух образов доступ к сети хоста. Сети запущенных контейнеров останутся прежними.

В выводе `kubectl get nodes` ожидаются три узла в состоянии `Ready`.
Управляющий узел называется `checkers`. На каждом из двух рабочих узлов,
`checkers-a` и `checkers-b`, должны запуститься три пода. В столбце `READY`
ожидается `1/1` у Game API и Event Worker, `2/2` у frontend с экспортёром Nginx.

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

Вместе с игрой запускаются два HAProxy с Keepalived, сбор метрик и журналов.
В `docker compose ps` видны контейнеры узлов K3s, а их поды показывает `kubectl`.
У трёх одноразовых контейнеров ожидается статус `Exited (0)`.
`postgres-init` готовит схему и права API, `rabbitmq-init` настраивает
очередь и доступ к ней, `graylog-setup` — приём журналов и уведомления.
Ожидаемый ответ на запрос — `{"message":"hello-world"}`.

Параметр `--wait` проверяет сервисы Compose. HAProxy считает вход готовым,
когда доступен хотя бы один Nginx. У Game API своя проверка готовности.
Если команда завершилась с ошибкой,
проверьте состояние сервисов через `docker compose ps --all` и готовность
игрового API по адресу `https://10.10.1.20:8000/api/health/ready`.

Для [проверки распределения запросов](../architecture/monitoring.md#проверка-балансировки)
выполните `python3 -B tests/integration/test_balancing.py`.

Импортируйте `.local/tls/ca.crt` как доверенный центр сертификации для сайтов
в тестовом профиле браузера. Откройте [Mini Checkers](https://10.10.1.20:8000/).
Адрес `10.10.1.20` принадлежит активному балансировщику. Хост обращается
к нему напрямую через мост `mc-public`. Для проверки маршрута выполните
`ip route get 10.10.1.20`. Ожидается `dev mc-public src 10.10.1.1`.
Если вы меняли `API_PORT` в `.env`, подставьте свой порт вместо 8000.

## Доступ

- [Управление игрой](https://10.10.1.20:8000/admin) открывается по ключу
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

Для повторного запуска с теми же учётными записями и партиями
сохраните `.env`, каталог `.local/` и именованные тома.

```bash
docker compose logs -f     # просмотр журналов до Ctrl+C
docker compose down        # остановка с сохранением именованных томов
docker compose up -d --wait --wait-timeout 300
```

После правок сайта, Game API или обработчика событий обновите поды.

```bash
infra/balancing/build-api.sh --deploy
```

Скрипт присваивает образам теги по первым 16 символам их идентификаторов,
импортирует образы на оба рабочих узла и применяет подготовленный манифест.
Kubernetes обновляет поды с изменившимися тегами. Скрипт ждёт их готовности.
Замена паролей и [сертификатов](../architecture/security.md#прикладные-ограничения-доступа)
проводится отдельно.

[Резервное копирование PostgreSQL](../architecture/reliability.md#политика-резервного-копирования)
по расписанию включается отдельно.
