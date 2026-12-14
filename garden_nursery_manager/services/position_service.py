"""Растения (группы форм одного сорта) и метаданные позиции."""
import sqlite3


def get_or_create_species(conn: sqlite3.Connection, name: str | None, category: str | None = None) -> int | None:
    """Возвращает id растения; пустое имя означает «без растения». Транзакцию не завершает."""
    name = (name or "").strip()
    if not name:
        return None
    row = conn.execute("SELECT id FROM species WHERE name=?", (name,)).fetchone()
    if row:
        return int(row[0])
    return int(conn.execute("INSERT INTO species(name,category) VALUES(?,?)", (name, category or None)).lastrowid)


def species_name(conn: sqlite3.Connection, species_id: int | None) -> str:
    """Название растения по id или пустая строка."""
    if not species_id:
        return ""
    row = conn.execute("SELECT name FROM species WHERE id=?", (species_id,)).fetchone()
    return row[0] if row else ""
