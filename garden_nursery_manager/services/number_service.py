"""Генерация годовых номеров заказов."""
from datetime import date
import sqlite3

def next_order_number(conn: sqlite3.Connection, year: int | None = None) -> str:
    """Формирует следующий свободный номер ГГГГ-NNNNN."""
    current_year = year or date.today().year
    prefix = f"{current_year}-"
    row = conn.execute("SELECT MAX(CAST(substr(number, 6) AS INTEGER)) FROM orders WHERE number LIKE ?", (prefix + "%",)).fetchone()
    return f"{prefix}{(int(row[0] or 0)+1):05d}"
