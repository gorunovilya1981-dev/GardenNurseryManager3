import sqlite3

from garden_nursery_manager.services.customer_service import CustomerService


def test_customer_addresses_are_saved_as_customer_owned_records():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE customers (
            id INTEGER PRIMARY KEY,
            full_name TEXT NOT NULL,
            phone TEXT NOT NULL,
            phone_norm TEXT,
            email TEXT,
            client_type TEXT NOT NULL DEFAULT 'individual',
            inn TEXT,
            comment TEXT,
            personal_discount_pct REAL NOT NULL DEFAULT 0,
            is_archived INTEGER NOT NULL DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE customer_addresses (
            id INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            address TEXT NOT NULL,
            is_primary INTEGER NOT NULL DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        INSERT INTO customers(id, full_name, phone) VALUES (1, 'Покупатель', '+70000000000');
    """)
    service = CustomerService(conn)

    service.replace_addresses(1, [
        {"address": "Москва, ул. Садовая, 1", "is_primary": False},
        {"address": "Москва, ул. Садовая, 2", "is_primary": True},
        {"address": " москва, ул. садовая, 2 ", "is_primary": False},
    ])

    rows = conn.execute(
        "SELECT customer_id, address, is_primary FROM customer_addresses ORDER BY id"
    ).fetchall()
    assert len(rows) == 2
    assert all(row["customer_id"] == 1 for row in rows)
    assert [row["is_primary"] for row in rows] == [0, 1]

    service.replace_addresses(1, [])
    assert conn.execute("SELECT COUNT(*) FROM customer_addresses").fetchone()[0] == 0
    conn.close()



def test_customer_csv_export_neutralizes_spreadsheet_formulas(tmp_path):
    import csv

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE customers (
            id INTEGER PRIMARY KEY,
            full_name TEXT NOT NULL,
            phone TEXT NOT NULL,
            phone_norm TEXT,
            email TEXT,
            client_type TEXT NOT NULL DEFAULT 'individual',
            inn TEXT,
            comment TEXT,
            personal_discount_pct REAL NOT NULL DEFAULT 0,
            is_archived INTEGER NOT NULL DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE customer_addresses (
            id INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            address TEXT NOT NULL,
            is_primary INTEGER NOT NULL DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
    """)
    service = CustomerService(conn)
    service.save({
        "full_name": "=HYPERLINK('https://bad.example')",
        "phone": "+123456789",
        "email": "@SUM(1,1)",
    })
    path = tmp_path / "customers.csv"
    service.export_csv(path)

    with path.open(encoding="utf-8-sig", newline="") as stream:
        row = list(csv.reader(stream, delimiter=";"))[1]
    assert row[0].startswith("'=")
    assert row[1].startswith("'+")
    assert row[2].startswith("'@")
    conn.close()


def test_customer_and_addresses_rollback():
    import pytest
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
        CREATE TABLE customers (
            id INTEGER PRIMARY KEY,
            full_name TEXT NOT NULL,
            phone TEXT NOT NULL,
            phone_norm TEXT,
            email TEXT,
            client_type TEXT NOT NULL DEFAULT 'individual',
            inn TEXT,
            comment TEXT,
            personal_discount_pct REAL NOT NULL DEFAULT 0,
            is_archived INTEGER NOT NULL DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE customer_addresses (
            id INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            address TEXT NOT NULL,
            is_primary INTEGER NOT NULL DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        INSERT INTO customers(id, full_name, phone) VALUES (1, 'Покупатель', '+70000000000');
    
        CREATE TRIGGER reject_address BEFORE INSERT ON customer_addresses
        BEGIN SELECT RAISE(ABORT, 'test failure'); END;
    """)
    service = CustomerService(conn)
    for customer_id in (None, 1):
        with pytest.raises(sqlite3.IntegrityError):
            service.save({"full_name": "Changed", "phone": "+123456789", "addresses": [{"address": "Test"}]}, customer_id)
        assert conn.execute("SELECT full_name FROM customers").fetchall() == [("Покупатель",)]
    conn.close()
