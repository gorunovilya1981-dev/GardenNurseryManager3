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
    from garden_nursery_manager.services.backup_service import validate_backup
    assert validate_backup(backup_path)["schema_version"] == 0
    assert tuple(
        conn.execute("SELECT id, name, qty, qty_reserved FROM plants").fetchone()
    ) == (9, "Туя", 15, 0)
    assert tuple(
        conn.execute("SELECT id, kind FROM moves").fetchone()
    ) == (4, "SALE")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 7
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


def test_failed_migration_rolls_back_schema_and_data_and_keeps_verified_copy(tmp_path, monkeypatch):
    import pytest
    from garden_nursery_manager.db import migrations
    from garden_nursery_manager.services.backup_service import validate_backup
    from tests.helpers import LEGACY_SCHEMA
    data = tmp_path / "data"
    data.mkdir()
    photos = tmp_path / "photos"
    photos.mkdir()
    (photos / "plant.jpg").write_bytes(b"plant")
    path = data / "legacy.sqlite3"
    conn = sqlite3.connect(path)
    conn.executescript(LEGACY_SCHEMA)
    conn.commit()
    original = migrations._migrate_5_to_6

    def fail(connection):
        original(connection)
        raise RuntimeError("проверка отката")

    monkeypatch.setattr(migrations, "_migrate_5_to_6", fail)
    with pytest.raises(RuntimeError, match="проверка отката"):
        migrate(conn, path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 0
    assert conn.execute("SELECT name,qty FROM plants").fetchone() == ("Пион", 8)
    assert conn.execute("SELECT 1 FROM sqlite_master WHERE name='orders'").fetchone() is None
    backup, = (tmp_path / "backups").glob("pre_migration_*.sqlite3")
    assert validate_backup(backup)["photo_count"] == 1
    conn.close()



def test_v6_to_v7_preserves_historical_totals_and_delivery(tmp_path):
    from garden_nursery_manager.db import migrations
    from garden_nursery_manager.services.content_service import ContentService
    from garden_nursery_manager.services.delivery_service import DeliveryService
    from tests.helpers import LEGACY_SCHEMA
    path = tmp_path / "v6.sqlite3"
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(LEGACY_SCHEMA)
    for version in range(6):
        getattr(migrations, f"_migrate_{version}_to_{version+1}")(conn)
    conn.execute("PRAGMA user_version=6")
    conn.execute("INSERT INTO orders(id,number,status,payment_status,order_discount_type,order_discount_value,order_discount_kop,total_kop) "
                 "VALUES(1,'old','shipped','paid','fixed',1.25,125,9875)")
    conn.execute("INSERT INTO order_items(id,order_id,name_snapshot,qty,unit_price_kop,line_discount_type,line_discount_value,line_discount_kop) "
                 "VALUES(1,1,'старый',1,10000,'fixed',0.15,15)")
    conn.execute("INSERT INTO posts(id,kind,status,body) VALUES(1,'personal','approved','прежний текст')")
    conn.execute("INSERT INTO post_deliveries(post_id,platform,status,mode,guid,url) VALUES(1,'vk','published','manual','guid','https://example.test/1')")
    conn.commit()
    migrate(conn, path)
    assert tuple(conn.execute("SELECT order_fixed_discount_kop,order_discount_kop,total_kop FROM orders").fetchone()) == (125,125,9875)
    assert tuple(conn.execute("SELECT line_fixed_discount_kop,line_discount_kop FROM order_items").fetchone()) == (15,15)
    post = ContentService(conn).get(1)
    assert ContentService.version_text(post, "vk") == "прежний текст" and post["versions"] == {}
    assert DeliveryService(conn).get(1,"vk")["guid"] == "guid"
    conn.close()
