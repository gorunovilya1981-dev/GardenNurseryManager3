"""Хранение настроек приложения в SQLite."""
import sqlite3

class SettingsService:
    """Читает и записывает параметры приложения."""
    def __init__(self, conn: sqlite3.Connection): self.conn = conn
    def get(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else default
    def set(self, key: str, value: object) -> None:
        self.conn.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
        self.conn.commit()
