import sqlite3

from garden_nursery_manager.db.migrations import migrate


def test_legacy_db_is_preserved_and_migration_is_repeatable(tmp_path):
    path = tmp_path / "old.sqlite3"
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE plants(
            id INTEGER PRIMARY KEY, sku TEXT, name TEXT NOT NULL,
            category TEXT, qty INTEGER DEFAULT 0, cost REAL DEFAULT 0,
            price REAL DEFAULT 0
        );
        CREATE TABLE moves(
            id INTEGER PRIMARY KEY, plant_id INTEGER, kind TEXT, qty INTEGER,
            cost REAL, price REAL, note TEXT,
            created TEXT DEFAULT CURRENT_TIMESTAMP
        );
        INSERT INTO plants(id, name, qty, cost, price) VALUES(9, 'Туя', 15, 12.34, 56.78);
        INSERT INTO moves(id, plant_id, kind, qty, cost, price) VALUES(4, 9, 'SALE', 2, 3.45, 4.56);
        """
    )
    conn.commit()

    backup_path = migrate(conn, path)

    assert backup_path is not None and backup_path.exists()
    assert tuple(
        conn.execute("SELECT id, name, qty, qty_reserved FROM plants").fetchone()
    ) == (9, "Туя", 15, 0)
    assert tuple(
        conn.execute("SELECT id, kind FROM moves").fetchone()
    ) == (4, "SALE")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 5
    assert "is_archived" in {
        row[1] for row in conn.execute("PRAGMA table_info(plants)")
    }
    assert "created_at_utc" in {
        row[1] for row in conn.execute("PRAGMA table_info(moves)")
    }
    assert tuple(conn.execute("SELECT cost_kop, price_kop FROM plants WHERE id=9").fetchone()) == (1234, 5678)
    assert tuple(conn.execute("SELECT cost_kop, price_kop FROM moves WHERE id=4").fetchone()) == (345, 456)
    assert migrate(conn, path) is None
    conn.close()


def test_database_from_future_version_is_not_modified(tmp_path):
    path = tmp_path / "future.sqlite3"
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version = 999")
    conn.commit()

    try:
        migrate(conn, path)
    except RuntimeError as exc:
        assert "новее поддерживаемой" in str(exc)
    else:
        raise AssertionError("База более новой версии не была отклонена")

    assert conn.execute("PRAGMA user_version").fetchone()[0] == 999
    conn.close()
