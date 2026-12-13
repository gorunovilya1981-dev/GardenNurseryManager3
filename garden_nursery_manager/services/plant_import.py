"""Импорт справочника растений из CSV/TXT."""
from __future__ import annotations
import csv
import sqlite3
import math
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

_NAME_HEADERS = {"name", "название", "наименование", "растение"}
_PRICE_HEADERS = {"price", "цена", "розница", "розничная цена"}

def _read_text(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            pass
    raise ValueError("Не удалось прочитать файл: используйте UTF-8 или Windows-1251")

def _price(value: str, line: int) -> float:
    cleaned = value.strip().replace("\u00a0", "").replace(" ", "").replace(",", ".")
    if not cleaned:
        return 0.0
    try:
        result = float(cleaned)
    except ValueError as exc:
        raise ValueError(f"строка {line}: некорректная цена «{value}»") from exc
    if not math.isfinite(result) or result < 0:
        raise ValueError(f"строка {line}: цена должна быть конечным неотрицательным числом")
    return result

def import_plants(conn: sqlite3.Connection, file_path: str | Path) -> dict:
    """Импортирует новые названия. Совпадающие имена пропускает без изменения карточек."""
    path = Path(file_path)
    if path.suffix.lower() not in {".csv", ".txt"}:
        raise ValueError("Поддерживаются файлы CSV и TXT")
    text = _read_text(path)
    if path.suffix.lower() == ".txt":
        rows = [[line.strip()] for line in text.splitlines()]
        has_header, name_col, price_col = False, 0, None
    else:
        try:
            dialect = csv.Sniffer().sniff(text[:8192], delimiters=";,\t")
        except csv.Error:
            dialect = csv.excel
        rows = list(csv.reader(text.splitlines(), dialect))
        if not rows:
            return {"added": 0, "skipped": 0, "errors": []}
        header = [cell.strip().casefold() for cell in rows[0]]
        name_col = next((i for i, value in enumerate(header) if value in _NAME_HEADERS), None)
        price_col = next((i for i, value in enumerate(header) if value in _PRICE_HEADERS), None)
        has_header = name_col is not None
        if has_header:
            rows = rows[1:]
        else:
            name_col, price_col = 0, 1 if len(rows[0]) > 1 else None
    added = skipped = 0
    errors = []
    conn.execute("SAVEPOINT plant_import")
    columns = {row[1] for row in conn.execute("PRAGMA table_info(plants)")}
    try:
        for line_no, row in enumerate(rows, start=2 if has_header else 1):
            if not row or not any(cell.strip() for cell in row):
                continue
            if name_col >= len(row) or not row[name_col].strip():
                errors.append(f"строка {line_no}: не указано название")
                continue
            name = row[name_col].strip()
            raw_price = row[price_col] if price_col is not None and price_col < len(row) else ""
            try:
                price = _price(raw_price, line_no)
            except ValueError as exc:
                errors.append(str(exc))
                continue
            exists = conn.execute("SELECT 1 FROM plants WHERE name = ? COLLATE NOCASE LIMIT 1", (name,)).fetchone()
            if exists:
                skipped += 1
                continue
            if "price_kop" in columns:
                price_kop = int(
                    (Decimal(str(price)) * 100).quantize(
                        Decimal("1"), rounding=ROUND_HALF_UP
                    )
                )
                conn.execute(
                    "INSERT INTO plants(name, price, price_kop) VALUES (?, ?, ?)",
                    (name, price_kop / 100, price_kop),
                )
            else:
                conn.execute("INSERT INTO plants(name, price) VALUES (?, ?)", (name, price))
            added += 1
        conn.execute("RELEASE plant_import")
    except Exception:
        conn.execute("ROLLBACK TO plant_import")
        conn.execute("RELEASE plant_import")
        raise
    return {"added": added, "skipped": skipped, "errors": errors}
