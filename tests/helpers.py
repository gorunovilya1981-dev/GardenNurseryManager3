import sqlite3
from garden_nursery_manager.db.migrations import migrate

LEGACY_SCHEMA = """
CREATE TABLE plants(id INTEGER PRIMARY KEY,sku TEXT UNIQUE,name TEXT NOT NULL,latin TEXT,variety TEXT,category TEXT,height TEXT,age TEXT,pot TEXT,qty INTEGER DEFAULT 0,cost REAL DEFAULT 0,price REAL DEFAULT 0,photo TEXT,notes TEXT);
CREATE TABLE moves(id INTEGER PRIMARY KEY,plant_id INTEGER,kind TEXT,qty INTEGER,cost REAL,price REAL,note TEXT,created TEXT DEFAULT CURRENT_TIMESTAMP);
INSERT INTO plants(id,name,pot,qty,cost,price) VALUES(1,'Пион','корень 3–5 почек',8,100,200);
"""


def full_database(tmp_path):
    """База с той же схемой plants/moves, что создаёт приложение, после всех миграций."""
    path = tmp_path / "full.sqlite3"
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(LEGACY_SCHEMA)
    conn.commit()
    migrate(conn, path)
    return conn


def wait_for_delivery(page):
    """Дожидается результата фоновой отправки, обрабатывая события Qt."""
    from time import monotonic
    from PySide6.QtTest import QTest

    deadline = monotonic() + 10
    while page.delivery_in_progress and monotonic() < deadline:
        QTest.qWait(10)
    assert not page.delivery_in_progress


def isolate_main_data(main, tmp_path, monkeypatch):
    """Все файловые операции UI-теста выполняются в его временном каталоге."""
    for folder in ("data", "photos", "backups"):
        (tmp_path / folder).mkdir()
    monkeypatch.setattr(main, "DATA", tmp_path)
    monkeypatch.setattr(main, "DBDIR", tmp_path / "data")
    monkeypatch.setattr(main, "DB", tmp_path / "data" / "nursery.sqlite3")
    monkeypatch.setattr(main, "PHOTOS", tmp_path / "photos")
    monkeypatch.setattr(main, "BACKUPS", tmp_path / "backups")
