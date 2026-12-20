import sqlite3
from garden_nursery_manager.db.migrations import migrate
from garden_nursery_manager.services.position_service import get_or_create_species, species_name
from tests.helpers import full_database as database


def _columns(conn, table):
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def test_migration_v4_adds_status_species_and_order_source_keeping_data(tmp_path):
    path = tmp_path / "old.sqlite3"
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        "CREATE TABLE plants(id INTEGER PRIMARY KEY, sku TEXT, name TEXT NOT NULL, category TEXT, qty INTEGER DEFAULT 0, cost REAL DEFAULT 0, price REAL DEFAULT 0);"
        "CREATE TABLE moves(id INTEGER PRIMARY KEY, plant_id INTEGER, kind TEXT, qty INTEGER, cost REAL, price REAL, note TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);"
        "INSERT INTO plants(id,name,qty,price) VALUES(1,'Мята Мама',5,650);"
    )
    conn.commit()
    migrate(conn, path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 7
    assert {"status", "species_id"} <= _columns(conn, "plants")
    assert {"source", "contact"} <= _columns(conn, "orders")
    assert "species" in {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    plant = conn.execute("SELECT name, qty, price_kop, status, species_id FROM plants WHERE id=1").fetchone()
    assert tuple(plant) == ("Мята Мама", 5, 65000, "уточнить", None)
    conn.execute("INSERT INTO orders(number,status,payment_status) VALUES('2026-00001','draft','unpaid')")
    assert conn.execute("SELECT source FROM orders").fetchone()[0] == "Не указан"
    assert migrate(conn, path) is None
    conn.close()


def test_species_are_reused_by_name(tmp_path):
    conn = database(tmp_path)
    first = get_or_create_species(conn, " Мята Мама ", "Мята")
    assert get_or_create_species(conn, "Мята Мама") == first
    assert species_name(conn, first) == "Мята Мама"
    assert get_or_create_species(conn, "  ") is None
    assert species_name(conn, None) == ""
    assert conn.execute("SELECT COUNT(*) FROM species").fetchone()[0] == 1
    conn.close()


def test_duplicate_position_normalization_and_archive(tmp_path):
    import pytest
    from garden_nursery_manager.services.position_service import ensure_unique_position
    conn = database(tmp_path)
    cur = conn.execute("INSERT INTO plants(name,pot,is_archived) VALUES(?,?,1)", ("Мята  Мама", "2 л"))
    with pytest.raises(ValueError, match="уже существует"):
        ensure_unique_position(conn, " мята мама ", "2  Л")
    ensure_unique_position(conn, "Мята Мама", "р9")
    ensure_unique_position(conn, "Мята Мама", "2 л", cur.lastrowid)
    conn.close()


def test_explicit_species_and_form_prevent_renamed_position_duplicate(tmp_path):
    import pytest
    from garden_nursery_manager.services.position_service import ensure_unique_position
    conn = database(tmp_path)
    species = get_or_create_species(conn, "Мята Мама")
    conn.execute("INSERT INTO plants(name,pot,species_id) VALUES(?,?,?)", ("Мята Мама", "р9", species))
    assert get_or_create_species(conn, " МЯТА  МАМА ") == species
    with pytest.raises(ValueError, match="уже существует"):
        ensure_unique_position(conn, "Мята Мама (новое название)", "P9", species="мята мама")
    ensure_unique_position(conn, "Мята Мама 2 л", "2л", species="Мята Мама")
    conn.close()
