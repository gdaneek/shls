# Документация Mini Checkers

На главной странице сайта собраны [основные возможности игры](../README.md).
Все разделы документации перечислены в [оглавлении](guide/index.md).

- [Локальный запуск на Linux](guide/development/setup.md) описывает подготовку
  окружения, проверку трёх узлов K3s и вход через общий адрес HAProxy.
- [Игра и HTTP API](guide/development/api.md) описывает роли, партии, чат,
  историю ходов и блокировки.
- [Архитектура](guide/architecture/overview.md) охватывает компоненты,
  хранение данных, обмен событиями, сетевые правила и восстановление.
- [Метрики](guide/architecture/monitoring.md) и
  [журналы](guide/architecture/security-monitoring.md) описывают проверку
  данных в Grafana и Graylog после запуска игры.
- Справочник C++ строится из комментариев в заголовках `shls/`.

При отправке тега или ручном запуске workflow `Docs` собирает HTML,
сохраняет артефакт `documentation` и публикует сайт в ветке `gh-pages`.
[Сайт на GitHub Pages](https://gdaneek.github.io/shls/) показывает последнюю
опубликованную сборку. Создание GitHub Release для существующего тега
само по себе сайт не обновляет.

## Сборка через Docker

Из корня репозитория выполните команды ниже. Для первой сборки образа нужен
доступ к репозиториям пакетов Debian и PyPI. Сам сайт собирается без сети.

```bash
docker build -t mini-checkers-docs:local docs/guide
mkdir -p build/docs
docker run --rm --network none --user "$(id -u):$(id -g)" \
  -v "$PWD/docs:/project/docs:ro" \
  -v "$PWD/README.md:/project/README.md:ro" \
  -v "$PWD/shls:/project/shls:ro" \
  -v "$PWD/build/docs:/project/build/docs" \
  mini-checkers-docs:local
```

Откройте `build/docs/html/index.html`. Публикация на GitHub Pages при
локальной сборке не запускается.

## Сборка через Python

Нужны Python 3.10–3.13 с `venv`, Graphviz (`dot`) и Doxygen (`doxygen`);
из корня репозитория:

```bash
python3 -m venv build/docs-venv
build/docs-venv/bin/python -m pip install -r docs/guide/requirements.txt
build/docs-venv/bin/python -B docs/build.py
```

Откройте `build/docs/html/index.html`. Sphinx автоматически запускает
`doxygen docs/Doxyfile` перед генерацией справочника.
XML сохраняется в `build/docs/doxygen/xml/`, главная страница справочника —
`build/docs/html/api/library_root.html`. Отдельная генерация XML из корня
репозитория: `doxygen docs/Doxyfile`. Недокументированные объявления в заголовках
и ошибки Doxygen останавливают сборку.

Главная страница включает корневой README. Состав сайта задают
`docs/guide/index.md` и исключения в `docs/guide/conf.py`. В сборку входят
страницы из оглавления и сгенерированный справочник C++. Локальные отчёты
`results/` и заметки из `docs/*.md` в сайт не включаются.
Результат сборки находится в игнорируемом Git каталоге `build/`.
