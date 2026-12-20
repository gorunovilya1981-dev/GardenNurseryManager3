"""Последовательные и повторяемые миграции SQLite."""
from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

from .schema import SCHEMA_VERSION, NEW_TABLES, INDEXES
from ..services.backup_service import create_backup

log = logging.getLogger(__name__)


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _add_column(conn: sqlite3.Connection, table: str, name: str, declaration: str) -> None:
    if name not in _columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")


def _backup(db_path: Path) -> Path:
    """Создаёт проверенную копию базы и фотографий до изменения схемы."""
    data_directory = db_path.parent.parent
    return create_backup(db_path, data_directory / "backups", data_directory / "photos", pre_migration=True)


def _migrate_0_to_1(conn: sqlite3.Connection) -> None:
    """Добавляет базовые таблицы заказов и покупателей к старой БД."""
    _add_column(conn, "plants", "qty_reserved", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "moves", "order_id", "INTEGER NULL REFERENCES orders(id)")
    _add_column(conn, "moves", "order_item_id", "INTEGER NULL REFERENCES order_items(id)")
    for statement in NEW_TABLES:
        conn.execute(statement)
    for statement in INDEXES:
        # Индексы новых полей версии 2 создаются только после добавления этих полей.
        if "is_archived" not in statement and "created_at_utc" not in statement:
            conn.execute(statement)


def _migrate_1_to_2(conn: sqlite3.Connection) -> None:
    """Добавляет архивирование растений и UTC-время новых движений."""
    _add_column(conn, "plants", "is_archived", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "moves", "created_at_utc", "TEXT")
    for statement in INDEXES:
        if "is_archived" in statement or "created_at_utc" in statement:
            conn.execute(statement)


def _migrate_2_to_3(conn: sqlite3.Connection) -> None:
    """Добавляет целочисленные денежные поля и переносит суммы без потери копеек."""
    plants_cost_missing = "cost_kop" not in _columns(conn, "plants")
    plants_price_missing = "price_kop" not in _columns(conn, "plants")
    moves_cost_missing = "cost_kop" not in _columns(conn, "moves")
    moves_price_missing = "price_kop" not in _columns(conn, "moves")

    _add_column(conn, "plants", "cost_kop", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "plants", "price_kop", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "moves", "cost_kop", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "moves", "price_kop", "INTEGER NOT NULL DEFAULT 0")

    if plants_cost_missing:
        conn.execute("UPDATE plants SET cost_kop=CAST(ROUND(COALESCE(cost,0)*100) AS INTEGER)")
    if plants_price_missing:
        conn.execute("UPDATE plants SET price_kop=CAST(ROUND(COALESCE(price,0)*100) AS INTEGER)")
    if moves_cost_missing:
        conn.execute("UPDATE moves SET cost_kop=CAST(ROUND(COALESCE(cost,0)*100) AS INTEGER)")
    if moves_price_missing:
        conn.execute("UPDATE moves SET price_kop=CAST(ROUND(COALESCE(price,0)*100) AS INTEGER)")


def _migrate_3_to_4(conn: sqlite3.Connection) -> None:
    """Добавляет статус позиции, таблицу растений и источник заказа."""
    _add_column(conn, "plants", "status", "TEXT NOT NULL DEFAULT 'уточнить'")
    _add_column(conn, "plants", "species_id", "INTEGER NULL REFERENCES species(id)")
    conn.execute("CREATE TABLE IF NOT EXISTS species (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, category TEXT)")
    _add_column(conn, "orders", "source", "TEXT NOT NULL DEFAULT 'Не указан'")
    _add_column(conn, "orders", "contact", "TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_source ON orders(source)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_plants_species ON plants(species_id)")


def _migrate_4_to_5(conn: sqlite3.Connection) -> None:
    """Добавляет паспорта сортов и таблицы публикаций (черновиков) для раздела «Контент»."""
    for column, declaration in (
        ("aroma_taste", "TEXT"), ("usage", "TEXT"), ("height", "TEXT"), ("hardiness", "TEXT"),
        ("origin", "TEXT"), ("care", "TEXT"), ("passport_verified", "INTEGER NOT NULL DEFAULT 0"),
        ("passport_priority", "INTEGER NOT NULL DEFAULT 0"), ("passport_updated_at", "TEXT"),
    ):
        _add_column(conn, "species", column, declaration)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS posts (id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('sales','useful','personal')), "
        "status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','approved','archived')), plan_date TEXT, "
        "topic TEXT, body TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
        "updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, approved_at TEXT)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS post_plants (post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE, "
        "plant_id INTEGER NOT NULL REFERENCES plants(id) ON DELETE CASCADE, PRIMARY KEY (post_id, plant_id))")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS post_photos (id INTEGER PRIMARY KEY, post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE, "
        "path TEXT NOT NULL, sort_order INTEGER NOT NULL DEFAULT 0)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_posts_plan_date ON posts(plan_date)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_posts_status ON posts(status)")


def _migrate_5_to_6(conn: sqlite3.Connection) -> None:
    """Добавляет учёт отправки публикаций на площадки (по одной записи на публикацию и площадку)."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS post_deliveries (id INTEGER PRIMARY KEY, "
        "post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE, platform TEXT NOT NULL, "
        "status TEXT NOT NULL CHECK(status IN ('sending','published','failed','unknown')), "
        "mode TEXT NOT NULL CHECK(mode IN ('api','manual')), guid TEXT NOT NULL, external_id TEXT, url TEXT, error TEXT, "
        "attempts INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
        "updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, published_at TEXT, UNIQUE(post_id, platform))")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_deliveries_status ON post_deliveries(status)")


def _migrate_6_to_7(conn: sqlite3.Connection) -> None:
    """Целочисленные фиксированные скидки и варианты текста площадок."""
    from ..services.money_service import to_kopecks
    for table, prefix in (("orders", "order"), ("order_items", "line")):
        column = f"{prefix}_fixed_discount_kop"
        _add_column(conn, table, column, "INTEGER")
        for row_id, value in conn.execute(f"SELECT id,{prefix}_discount_value FROM {table} WHERE {prefix}_discount_type='fixed'"):
            conn.execute(f"UPDATE {table} SET {column}=? WHERE id=?", (to_kopecks(value), row_id))
    conn.execute("CREATE TABLE IF NOT EXISTS post_versions (post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE, "
                 "platform TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY (post_id,platform))")


def migrate(conn: sqlite3.Connection, db_path: str | Path) -> Path | None:
    """Обновляет схему последовательно, сохраняя исходные данные."""
    path = Path(db_path)
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version > SCHEMA_VERSION:
        raise RuntimeError(
            f"Версия базы данных {version} новее поддерживаемой {SCHEMA_VERSION}"
        )
    if version == SCHEMA_VERSION:
        return None

    if conn.in_transaction:
        raise ValueError("Перед миграцией необходимо завершить текущую транзакцию базы")
    backup_path = _backup(path)
    migrations = {
        0: _migrate_0_to_1,
        1: _migrate_1_to_2,
        2: _migrate_2_to_3,
        3: _migrate_3_to_4,
        4: _migrate_4_to_5,
        5: _migrate_5_to_6,
        6: _migrate_6_to_7,
    }
    try:
        conn.execute("BEGIN IMMEDIATE")
        while version < SCHEMA_VERSION:
            migration = migrations.get(version)
            if migration is None:
                raise RuntimeError(f"Не найдена миграция из версии {version}")
            migration(conn)
            version += 1
            conn.execute(f"PRAGMA user_version = {version}")
        conn.commit()
        log.info("Миграция БД выполнена до версии %s", version)
        return backup_path
    except Exception:
        conn.rollback()
        log.exception("Ошибка миграции БД; изменения транзакции отменены")
        raise
