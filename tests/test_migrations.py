import sqlite3
from garden_nursery_manager.db.migrations import migrate

def test_legacy_db_is_preserved_and_migration_is_repeatable(tmp_path):
 p=tmp_path/'old.sqlite3'; c=sqlite3.connect(p); c.row_factory=sqlite3.Row
 c.executescript("""CREATE TABLE plants(id INTEGER PRIMARY KEY,sku TEXT,name TEXT NOT NULL,category TEXT,qty INTEGER DEFAULT 0,cost REAL DEFAULT 0,price REAL DEFAULT 0); CREATE TABLE moves(id INTEGER PRIMARY KEY,plant_id INTEGER,kind TEXT,qty INTEGER,cost REAL,price REAL,note TEXT,created TEXT DEFAULT CURRENT_TIMESTAMP); INSERT INTO plants(id,name,qty) VALUES(9,'Туя',15); INSERT INTO moves(id,plant_id,kind,qty) VALUES(4,9,'SALE',2);"""); c.commit()
 b=migrate(c,p); assert b and b.exists()
 assert tuple(c.execute('SELECT id,name,qty,qty_reserved FROM plants').fetchone())==(9,'Туя',15,0)
 assert tuple(c.execute('SELECT id,kind FROM moves').fetchone())==(4,'SALE')
 assert c.execute('PRAGMA user_version').fetchone()[0]==2
 assert migrate(c,p) is None\n assert 'is_archived' in {row[1] for row in c.execute('PRAGMA table_info(plants)')}\n assert 'created_at_utc' in {row[1] for row in c.execute('PRAGMA table_info(moves)')}
 c.close()
