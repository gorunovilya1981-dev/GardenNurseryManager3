"""Импорт позиций из Excel (лист «Позиции» файла «Позиции_миграция.xlsx»)."""
from __future__ import annotations
import sqlite3
from pathlib import Path
from ..domain import DEFAULT_POSITION_STATUS, POSITION_STATUSES
from .money_service import to_kopecks
from .position_service import get_or_create_species

REQUIRED = ("Исходное название", "Растение", "Категория", "Форма поставки", "Цена, ₽", "Статус позиции")
PRIORITY_COLUMN = "Паспорт (приоритет)"  # необязательный: «да» помечает растение приоритетным для паспорта


def import_positions(conn: sqlite3.Connection, file_path: str | Path) -> dict:
    """Добавляет позиции, которых ещё нет (совпадение по названию без учёта регистра и по форме).

    Существующие карточки, в том числе архивные, не изменяются. Транзакцию вызывающего кода не завершает.
    """
    from openpyxl import load_workbook
    path = Path(file_path)
    if path.suffix.lower() != ".xlsx":
        raise ValueError("Поддерживаются файлы Excel (.xlsx)")
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        if "Позиции" not in workbook.sheetnames:
            raise ValueError("В файле нет листа «Позиции»")
        rows = workbook["Позиции"].iter_rows(values_only=True)
        header = [str(cell).strip() if cell is not None else "" for cell in (next(rows, None) or ())]
        missing = [name for name in REQUIRED if name not in header]
        if missing:
            raise ValueError("В листе «Позиции» нет столбцов: " + ", ".join(missing))
        index = {name: header.index(name) for name in REQUIRED}
        priority_index = header.index(PRIORITY_COLUMN) if PRIORITY_COLUMN in header else None
        data = [tuple(row) for row in rows]
    finally:
        workbook.close()

    def cell(row, name):
        position = index[name]
        value = row[position] if position < len(row) else None
        return "" if value is None else str(value).strip()

    added = skipped = no_price = priority = 0
    errors: list[str] = []
    # Сравнение в Python: SQLite NOCASE не различает регистр кириллицы.
    known = {((r[0] or "").casefold(), (r[1] or "").strip().casefold()) for r in conn.execute("SELECT name,pot FROM plants")}
    conn.execute("SAVEPOINT position_import")
    try:
        for line, row in enumerate(data, start=2):
            if not any(value not in (None, "") for value in row):
                continue
            name, form = cell(row, "Исходное название"), cell(row, "Форма поставки")
            if not name:
                errors.append(f"строка {line}: не указано название")
                continue
            raw_price = cell(row, "Цена, ₽").replace("\u00a0", "").replace(" ", "").replace(",", ".")
            try:
                price_kop = to_kopecks(raw_price) if raw_price else 0
                if price_kop < 0:
                    raise ValueError
            except Exception:
                errors.append(f"строка {line}: некорректная цена «{cell(row, 'Цена, ₽')}»")
                continue
            key = (name.casefold(), form.casefold())
            flagged = priority_index is not None and priority_index < len(row) and str(row[priority_index] or "").strip().casefold() in ("да", "yes", "1", "true")
            if flagged:
                found = conn.execute("SELECT id FROM species WHERE name=?", (cell(row, "Растение"),)).fetchone()
                if found:
                    priority += conn.execute("UPDATE species SET passport_priority=1 WHERE id=? AND passport_priority=0", (found[0],)).rowcount
            if key in known:
                skipped += 1
                continue
            status = cell(row, "Статус позиции")
            status = status if status in POSITION_STATUSES else DEFAULT_POSITION_STATUS
            category = cell(row, "Категория")
            species_id = get_or_create_species(conn, cell(row, "Растение"), category)
            if flagged and species_id:
                priority += conn.execute("UPDATE species SET passport_priority=1 WHERE id=? AND passport_priority=0", (species_id,)).rowcount
            conn.execute(
                "INSERT INTO plants(sku,name,category,pot,qty,cost,price,cost_kop,price_kop,status,species_id) "
                "VALUES(NULL,?,?,?,0,0,?,0,?,?,?)",
                (name, category or None, form or None, price_kop / 100, price_kop, status, species_id))
            known.add(key)
            added += 1
            no_price += price_kop == 0
        conn.execute("RELEASE position_import")
    except Exception:
        conn.execute("ROLLBACK TO position_import")
        conn.execute("RELEASE position_import")
        raise
    return {"added": added, "skipped": skipped, "no_price": no_price, "errors": errors, "priority": priority}
