"""Безопасные и повторяемые миграции SQLite."""
from __future__ import annotations
import logging
import sqlite3
from datetime import datetime
from pathlib import Path
from .schema import SCHEMA_VERSION, NEW_TABLES, INDEXES

log = logging.getLogger(__name__)

def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}

def _add_column(conn: sqlite3.Connection, table: str, name: str, declaration: str) -> None:
    if name not in _columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")

def _backup(conn: sqlite3.Connection, db_path: Path) -> Path:
    """Создаёт согласованную SQLite-копию до изменения схемы."""
    folder = db_path.parent.parent / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"pre_migration_{datetime.now():%Y%m%d_%H%M%S_%f}.sqlite3"
    dest = sqlite3.connect(target)
    try:
        conn.backup(dest)
    finally:
        dest.close()
    return target

def migrate(conn: sqlite3.Connection, db_path: str | Path) -> Path | None:
    """Обновляет старую БД без удаления существующих растений и движений."""
    path = Path(db_path)
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version >= SCHEMA_VERSION:
        return None
    backup_path = _backup(conn, path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        _add_column(conn, "plants", "qty_reserved", "INTEGER NOT NULL DEFAULT 0")
        _add_column(conn, "moves", "order_id", "INTEGER NULL REFERENCES orders(id)")
        _add_column(conn, "moves", "order_item_id", "INTEGER NULL REFERENCES order_items(id)")
        for statement in NEW_TABLES:
            conn.execute(statement)
        for statement in INDEXES:
            conn.execute(statement)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
        log.info("Миграция БД выполнена: %s -> %s", version, SCHEMA_VERSION)
        return backup_path
    except Exception:
        conn.rollback()
        log.exception("Ошибка миграции БД; восстановление не требуется, исходная схема сохранена")
        raise
