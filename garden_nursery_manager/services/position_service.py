"""Растения (группы форм одного сорта) и метаданные позиции."""
import sqlite3
import re


def get_or_create_species(conn: sqlite3.Connection, name: str | None, category: str | None = None) -> int | None:
    """Возвращает id растения; пустое имя означает «без растения». Транзакцию не завершает."""
    name = (name or "").strip()
    if not name:
        return None
    row = conn.execute("SELECT id FROM species WHERE name=?", (name,)).fetchone()
    if row:
        return int(row[0])
    matches = [row[0] for row in conn.execute("SELECT id,name FROM species")
               if position_key(row[1], None)[0] == position_key(name, None)[0]]
    if len(matches) > 1:
        raise ValueError("Найдено несколько растений с таким названием: уточните существующую запись")
    if matches:
        return int(matches[0])
    return int(conn.execute("INSERT INTO species(name,category) VALUES(?,?)", (name, category or None)).lastrowid)


def species_name(conn: sqlite3.Connection, species_id: int | None) -> str:
    """Название растения по id или пустая строка."""
    if not species_id:
        return ""
    row = conn.execute("SELECT name FROM species WHERE id=?", (species_id,)).fetchone()
    return row[0] if row else ""


def position_key(name: str | None, form: str | None) -> tuple[str, str]:
    """Нормализует название, регистр, пробелы и распространённые обозначения форм."""
    name = " ".join((name or "").split()).casefold()
    form = " ".join((form or "").split()).casefold()
    pot = re.fullmatch(r"[pр]\s*(\d+)", form)
    volume = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*[лl]", form)
    if pot:
        form = "р" + pot.group(1)
    elif volume:
        amount = volume.group(1).replace(",", ".")
        if "." in amount:
            amount = amount.rstrip("0").rstrip(".")
        form = f"{amount} л"
    return name, form


def position_identity_keys(name: str | None, form: str | None, species: str | None = None) -> set[tuple[str, str, str]]:
    """Связывает форму с исходным названием и, если определено, с растением."""
    name_key, form_key = position_key(name, form)
    species_key = position_key(species, None)[0]
    keys = {("name", name_key, form_key)}
    if species_key and form_key:
        keys.add(("species", species_key, form_key))
    return keys


def ensure_unique_position(conn: sqlite3.Connection, name: str, form: str | None, exclude_id: int | None = None,
                           species: str | None = None) -> None:
    key = position_key(name, form)
    if not key[0]:
        raise ValueError("Укажите название позиции")
    keys = position_identity_keys(name, form, species)
    rows = conn.execute("SELECT p.id,p.name,p.pot,s.name FROM plants p LEFT JOIN species s ON s.id=p.species_id")
    for row in rows:
        if row[0] != exclude_id and keys & position_identity_keys(row[1], row[2], row[3]):
            raise ValueError("Позиция этого растения с такой формой поставки уже существует (возможно, в архиве)")
