# Garden Nursery Manager — этап 1

Исходная версия интерфейса находится в `main.py`. Новый сервисный слой размещён в `garden_nursery_manager/` и пока не подключён к GUI: это будет сделано на этапе 2.

## Требования
- Windows 10/11
- Python 3.11+
- PySide6 6.6+

## Установка

    py -3.11 -m venv .venv
    .venv\\Scripts\\activate
    python -m pip install -r requirements-dev.txt

## Тесты

    python -m pytest -q

## Миграция БД
Мигратор `garden_nursery_manager.db.migrations.migrate` создаёт резервную копию SQLite перед изменением схемы. Существующие таблицы `plants` и `moves` сохраняются; версия схемы фиксируется через `PRAGMA user_version`.

Пользовательские данные размещаются в `%LOCALAPPDATA%\\GardenNurseryManager`.
