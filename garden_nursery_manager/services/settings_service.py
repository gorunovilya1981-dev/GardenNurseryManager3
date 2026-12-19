"""Хранение настроек приложения в SQLite."""
import sqlite3
from decimal import Decimal, InvalidOperation

class SettingsService:
    """Читает и записывает параметры приложения."""
    def __init__(self, conn: sqlite3.Connection): self.conn = conn
    def get(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else default
    def set(self, key: str, value: object) -> None:
        self.conn.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
        self.conn.commit()

    def max_discount_percent(self) -> Decimal:
        """Возвращает действующий предел процентной скидки (по умолчанию 50%)."""
        try:
            value = Decimal(self.get("max_discount_percent", "50"))
        except (InvalidOperation, TypeError):
            raise ValueError("Некорректная настройка максимальной скидки") from None
        if not value.is_finite() or not 0 <= value <= 100:
            raise ValueError("Максимальная скидка должна быть от 0 до 100%")
        return value
