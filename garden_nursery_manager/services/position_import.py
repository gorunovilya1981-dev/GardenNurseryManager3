"""Импорт позиций из Excel (лист «Позиции» файла «Позиции_миграция.xlsx»)."""
from __future__ import annotations
import sqlite3
from pathlib import Path
from ..domain import DEFAULT_POSITION_STATUS, POSITION_STATUSES
from .money_service import to_kopecks
from .position_service import get_or_create_species, position_identity_keys, position_key

REQUIRED = ("Исходное название", "Растение", "Категория", "Форма поставки", "Цена, ₽", "Статус позиции")
PRIORITY_COLUMN = "Паспорт (приоритет)"  # необязательный: «да» помечает растение приоритетным для паспорта


def import_positions(conn: sqlite3.Connection, file_path: str | Path) -> dict:
    """Добавляет позиции, которых ещё нет, и сообщает о расхождениях у совпадающих позиций.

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
    conflicts: list[str] = []
    known = {}

    def remember(entry):
        position_id, name, form, species, category, price, status = entry
        for key in position_identity_keys(name, form, species):
            known.setdefault(key, []).append(entry)

    def metadata(entry):
        return (position_key(entry[3], None)[0], position_key(entry[4], None)[0], entry[5], entry[6])

    conn.execute("SAVEPOINT position_import")
    try:
        # Сравнение в Python: SQLite NOCASE не различает регистр кириллицы.
        for existing in conn.execute("SELECT p.id,p.name,p.pot,s.name,p.category,p.price_kop,p.status "
                                     "FROM plants p LEFT JOIN species s ON s.id=p.species_id"):
            remember(tuple(existing))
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
                if not 0 <= price_kop <= 2**63 - 1:
                    raise ValueError
            except Exception:
                errors.append(f"строка {line}: некорректная цена «{cell(row, 'Цена, ₽')}»")
                continue
            species = cell(row, "Растение")
            category = cell(row, "Категория")
            status = cell(row, "Статус позиции")
            status = status if status in POSITION_STATUSES else DEFAULT_POSITION_STATUS
            entry = (None, name, form, species, category, price_kop, status)
            matches = {existing[0]: existing for key in position_identity_keys(name, form, species)
                       for existing in known.get(key, [])}
            flagged = priority_index is not None and priority_index < len(row) and str(row[priority_index] or "").strip().casefold() in ("да", "yes", "1", "true")
            if matches:
                skipped += 1
                if len(matches) > 1:
                    conflicts.append(f"строка {line}: несколько существующих позиций совпадают с «{name}»")
                else:
                    existing = next(iter(matches.values()))
                    labels = ("растение", "категория", "цена", "статус")
                    different = [label for label, old, new in zip(labels, metadata(existing), metadata(entry)) if old != new]
                    if different:
                        conflicts.append(f"строка {line}: «{name}» — отличаются " + ", ".join(different))
                    if flagged and species and metadata(existing)[0] == metadata(entry)[0]:
                        priority += conn.execute("UPDATE species SET passport_priority=1 WHERE id=(SELECT species_id FROM plants WHERE id=?) "
                                                 "AND passport_priority=0", (existing[0],)).rowcount
                continue
            try:
                species_id = get_or_create_species(conn, species, category)
            except ValueError as exc:
                errors.append(f"строка {line}: {exc}")
                continue
            if flagged and species_id:
                priority += conn.execute("UPDATE species SET passport_priority=1 WHERE id=? AND passport_priority=0", (species_id,)).rowcount
            cursor = conn.execute(
                "INSERT INTO plants(sku,name,category,pot,qty,cost,price,cost_kop,price_kop,status,species_id) "
                "VALUES(NULL,?,?,?,0,0,?,0,?,?,?)",
                (name, category or None, form or None, price_kop / 100, price_kop, status, species_id))
            remember((cursor.lastrowid, *entry[1:]))
            added += 1
            no_price += price_kop == 0
        conn.execute("RELEASE position_import")
    except Exception:
        conn.execute("ROLLBACK TO position_import")
        conn.execute("RELEASE position_import")
        raise
    return {"added": added, "skipped": skipped, "no_price": no_price, "errors": errors, "priority": priority, "conflicts": conflicts}
