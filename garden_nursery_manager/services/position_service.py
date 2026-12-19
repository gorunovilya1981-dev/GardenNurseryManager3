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


def position_key(name: str | None, form: str | None) -> tuple[str, str]:
    """Сравнение без учёта регистра и повторных пробелов."""
    return (" ".join((name or "").split()).casefold(), " ".join((form or "").split()).casefold())


def ensure_unique_position(conn: sqlite3.Connection, name: str, form: str | None, exclude_id: int | None = None) -> None:
    key = position_key(name, form)
    if not key[0]:
        raise ValueError("Укажите название позиции")
    rows = conn.execute("SELECT id,name,pot FROM plants")
    for row in rows:
        if row[0] != exclude_id and position_key(row[1], row[2]) == key:
            raise ValueError("Позиция с таким названием и формой поставки уже существует (возможно, в архиве)")
