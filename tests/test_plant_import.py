import sqlite3
from garden_nursery_manager.services.plant_import import import_plants

def _db():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE plants(id INTEGER PRIMARY KEY, name TEXT NOT NULL, price REAL DEFAULT 0)")
    conn.execute("INSERT INTO plants(name, price) VALUES('Роза', 120)")
    return conn

def test_import_csv_with_optional_price_and_duplicates(tmp_path):
    path = tmp_path / "plants.csv"
    path.write_text("Название;Цена\nТуя;250,50\nРоза;999\nПион;\n", encoding="utf-8-sig")
    conn = _db()
    assert conn.in_transaction
    result = import_plants(conn, path)
    assert conn.in_transaction  # the importer must not commit the caller's transaction
    assert result == {"added": 2, "skipped": 1, "errors": []}
    assert conn.execute("SELECT name, price FROM plants ORDER BY name").fetchall() == [
        ("Пион", 0.0), ("Роза", 120.0), ("Туя", 250.5)
    ]

def test_import_txt_one_name_per_line(tmp_path):
    path = tmp_path / "plants.txt"
    path.write_text("Лаванда\n\nГортензия\n", encoding="utf-8")
    result = import_plants(_db(), path)
    assert result["added"] == 2

def test_import_reports_missing_name_and_invalid_price(tmp_path):
    path = tmp_path / "plants.csv"
    path.write_text("name,price\n,10\nКлён,дорого\n", encoding="utf-8")
    result = import_plants(_db(), path)
    assert result["added"] == 0
    assert len(result["errors"]) == 2


def test_import_updates_kopeck_price_column_when_available(tmp_path):
    path = tmp_path / "plants.csv"
    path.write_text("name,price\nКалина,123.45\n", encoding="utf-8")
    conn = _db()
    conn.execute("ALTER TABLE plants ADD COLUMN price_kop INTEGER NOT NULL DEFAULT 0")
    result = import_plants(conn, path)
    assert result["added"] == 1
    assert conn.execute(
        "SELECT price, price_kop FROM plants WHERE name='Калина'"
    ).fetchone() == (123.45, 12345)


def test_import_matches_cyrillic_names_and_repeated_spaces(tmp_path):
    path = tmp_path / "plants.txt"
    path.write_text("РОЗА\nМята  Мама\nмята мама\n", encoding="utf-8")
    conn = _db()
    result = import_plants(conn, path)
    assert (result["added"], result["skipped"]) == (1, 2)
    assert conn.execute("SELECT price FROM plants WHERE name='Роза'").fetchone()[0] == 120
    conn.close()
