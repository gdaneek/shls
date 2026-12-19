# Документация Mini Checkers

Главная страница сайта включает [корневой README](../README.md). Там описаны
первый запуск по HTTPS, выдача ключей и игра в браузере. Остальные страницы
перечислены в [оглавлении](guide/index.md).

- [Игра и HTTP API](guide/development/api.md) описывает роли, партии, чат,
  историю ходов и блокировки.
- [Архитектура](guide/architecture/overview.md) охватывает компоненты,
  хранение данных, обмен событиями, сетевые правила и восстановление.
- [Метрики](guide/architecture/monitoring.md) и
  [журналы](guide/architecture/security-monitoring.md) описывают запуск
  дополнительных сервисов и проверку данных в Grafana и Graylog.
- Справочник C++ строится из комментариев в заголовках `shls/`.

При отправке тега или ручном запуске workflow `Docs` собирает HTML,
сохраняет артефакт `documentation` и публикует сайт в ветке `gh-pages`.
[Сайт на GitHub Pages](https://gdaneek.github.io/shls/) показывает последнюю
опубликованную сборку. Создание GitHub Release для существующего тега
само по себе сайт не обновляет.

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

Состав сайта задают `docs/guide/index.md` и исключения в `docs/guide/conf.py`.
Результат сборки находится в игнорируемом Git каталоге `build/`.
