"""Паспорта сортов: сведения о растении, проверенные владельцем."""
import sqlite3
from ..domain import PASSPORT_FIELDS, PASSPORT_REQUIRED

_COLUMNS = ", ".join(key for key, _ in PASSPORT_FIELDS)


def get_passport(conn: sqlite3.Connection, species_id: int) -> dict | None:
    """Паспорт растения или None, если растения нет."""
    row = conn.execute(
        f"SELECT id,name,category,{_COLUMNS},passport_verified,passport_priority,passport_updated_at FROM species WHERE id=?",
        (species_id,)).fetchone()
    return dict(row) if row else None


def save_passport(conn: sqlite3.Connection, species_id: int, values: dict, verified: bool = False) -> None:
    """Сохраняет паспорт. Отметить «проверен» можно, только когда заполнены аромат/вкус и применение."""
    if get_passport(conn, species_id) is None:
        raise ValueError("Растение не найдено")
    clean = {key: str(values.get(key) or "").strip() for key, _ in PASSPORT_FIELDS}
    if verified and not all(clean[key] for key in PASSPORT_REQUIRED):
        names = ", ".join(f"«{label}»" for key, label in PASSPORT_FIELDS if key in PASSPORT_REQUIRED)
        raise ValueError(f"Чтобы отметить паспорт проверенным, заполните {names}")
    assignments = ", ".join(f"{key}=?" for key in clean)
    with conn:
        conn.execute(
            f"UPDATE species SET {assignments},passport_verified=?,passport_updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (*clean.values(), int(verified), species_id))


def set_priority(conn: sqlite3.Connection, species_id: int, priority: bool) -> None:
    """Помечает растение как приоритетное для заполнения паспорта."""
    with conn:
        conn.execute("UPDATE species SET passport_priority=? WHERE id=?", (int(priority), species_id))


def list_species(conn: sqlite3.Connection, query: str = "", only_priority: bool = False) -> list[dict]:
    """Растения с числом активных позиций и заполненностью паспорта (приоритетные и непроверенные выше)."""
    sql = (f"SELECT s.id,s.name,s.category,{', '.join('s.' + k for k, _ in PASSPORT_FIELDS)},s.passport_verified,s.passport_priority,"
           "(SELECT COUNT(*) FROM plants p WHERE p.species_id=s.id AND p.is_archived=0) positions FROM species s")
    if only_priority:
        sql += " WHERE s.passport_priority=1"
    needle = query.strip().casefold()  # фильтр в Python: LIKE в SQLite не различает регистр кириллицы
    rows = []
    for row in conn.execute(sql + " ORDER BY s.passport_priority DESC, s.passport_verified, s.name"):
        item = dict(row)
        if needle and needle not in (item["name"] or "").casefold():
            continue
        item["filled"] = sum(1 for key, _ in PASSPORT_FIELDS if (item[key] or "").strip())
        rows.append(item)
    return rows
