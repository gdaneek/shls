# Mini Checkers

[![Tests](https://github.com/gdaneek/shls/actions/workflows/ci.yml/badge.svg?branch=dev)](https://github.com/gdaneek/shls/actions/workflows/ci.yml?query=branch%3Adev)
[![Docs](https://github.com/gdaneek/shls/actions/workflows/docs.yml/badge.svg)](https://github.com/gdaneek/shls/actions/workflows/docs.yml)
<br>
![C++20](https://img.shields.io/badge/Code-C%2B%2B20-8E54E9?style=flat&labelColor=333a41)
![Drogon](https://img.shields.io/badge/Backend-Drogon-7A3DE1?style=flat&labelColor=333a41)
![PostgreSQL](https://img.shields.io/badge/Data-PostgreSQL-4169E1?style=flat&labelColor=333a41)
![Redis + RabbitMQ](https://img.shields.io/badge/Infra-Redis%20%2B%20RabbitMQ-FF6600?style=flat&labelColor=333a41)

Mini Checkers — шашки для двоих в браузере. Можно сыграть с соперником,
посмотреть партию вживую или разобрать её по ходам.

![Главная страница Mini Checkers с начальной расстановкой шашек, таблицей лидеров и формой входа](docs/guide/_static/mini-checkers-home.png)

## Быстрый старт

Для локального запуска нужны Linux, Docker Engine с Compose, `nftables`,
`sudo`, `flock` и `openssl`. Compose запускает три узла K3s в привилегированных
контейнерах. [Требования и проверка запуска](https://gdaneek.github.io/shls/development/setup.html).

Запустите игру из корня проекта.

```bash
infra/init.sh
infra/firewall/firewall.sh apply
docker compose up --build -d --wait --wait-timeout 300
```

Добавьте `.local/tls/ca.crt` в доверенные центры сертификации тестового
профиля браузера и откройте [https://10.10.1.20:8000/](https://10.10.1.20:8000/).

Если администратора ещё нет, создайте его командой
`infra/postgres/bootstrap-admin.sh admin`. Сохраните выданный ключ,
войдите с ним в [панель управления](https://10.10.1.20:8000/admin)
и создайте двух пользователей с ролью **«Игрок»**. Каждый ключ показывается один раз.

## Как играть

Каждому игроку нужен свой ключ от администратора или регистратора.
На одном компьютере можно сыграть в двух вкладках.

1. Войдите с первым ключом и нажмите **«Создать игру»**. Вы играете белыми и ходите первым.
2. Раскройте **«ID партии»**, скопируйте ID и нажмите **«Вторая вкладка»**.
3. Во второй вкладке войдите с ключом соперника, вставьте ID или ссылку в поле **«Открыть партию»** и нажмите **«Присоединиться»**. Соперник играет чёрными.

Оставьте обе вкладки открытыми до конца партии. Страницы можно перезагружать.

Доска подсвечивает возможные ходы выбранной шашки. Взятие обязательно,
а за один ход можно побить несколько шашек подряд. На последнем ряду
шашка становится дамкой.

## Чат и просмотр партии

У каждой партии свой чат. Писать в него могут оба игрока. Зрителям
достаточно открыть ссылку, чтобы следить за игрой и читать чат без входа.

Игроки и зрители могут выбрать любой ход в истории, посмотреть позицию
на доске и вернуться к игре. История доступна и после окончания партии.

## Лидеры

На главной странице можно посмотреть десятку лидеров по числу побед.
Для каждого игрока указаны число партий, побед и поражений, а также процент побед.

[Документация](https://github.com/gdaneek/shls/tree/main/docs) · [История изменений](https://github.com/gdaneek/shls/blob/main/CHANGELOG.md) · [Лицензия MIT](https://github.com/gdaneek/shls/blob/main/LICENSE)
