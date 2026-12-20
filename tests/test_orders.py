import sqlite3
from garden_nursery_manager.db.migrations import migrate
from garden_nursery_manager.services.order_service import OrderService

def database(tmp_path):
 p=tmp_path/'test.sqlite3'; c=sqlite3.connect(p); c.row_factory=sqlite3.Row
 c.executescript("""CREATE TABLE plants(id INTEGER PRIMARY KEY,sku TEXT,name TEXT NOT NULL,category TEXT,qty INTEGER DEFAULT 0,cost REAL DEFAULT 0,price REAL DEFAULT 0); CREATE TABLE moves(id INTEGER PRIMARY KEY,plant_id INTEGER,kind TEXT,qty INTEGER,cost REAL,price REAL,note TEXT,created TEXT DEFAULT CURRENT_TIMESTAMP); INSERT INTO plants(id,name,qty,cost,price) VALUES(1,'Пион',8,100,200);"""); c.commit(); migrate(c,p); return c

def test_number_status_and_stock_cycle(tmp_path):
 c=database(tmp_path); s=OrderService(c); oid=s.create(); assert c.execute('SELECT number FROM orders WHERE id=?',(oid,)).fetchone()[0].endswith('00001')
 s.add_item(oid,{'plant_id':1,'name':'Пион','qty':2,'unit_price_kop':20000,'unit_cost_kop':10000})
 s.transition(oid,'confirmed'); assert c.execute('SELECT qty_reserved FROM plants WHERE id=1').fetchone()[0]==2
 s.transition(oid,'assembled'); s.transition(oid,'shipped'); assert tuple(c.execute('SELECT qty,qty_reserved FROM plants WHERE id=1').fetchone())==(6,0)
 assert tuple(c.execute("SELECT cost_kop,price_kop FROM moves WHERE kind='SALE' AND order_id=?",(oid,)).fetchone())==(10000,20000)
 s.transition(oid,'cancelled',reason='Тест'); assert c.execute('SELECT qty FROM plants WHERE id=1').fetchone()[0]==8
 assert c.execute("SELECT COUNT(*) FROM moves WHERE kind='RETURN' AND order_id=?",(oid,)).fetchone()[0]==1
 assert tuple(c.execute("SELECT cost_kop,price_kop FROM moves WHERE kind='RETURN' AND order_id=?",(oid,)).fetchone())==(10000,20000)

def test_draft_only_can_be_deleted(tmp_path):
 c=database(tmp_path); s=OrderService(c); oid=s.create(); s.delete_draft(oid)
 assert c.execute('SELECT COUNT(*) FROM orders').fetchone()[0]==0

def test_confirmed_order_edit_recalculates_reservation_atomically(tmp_path):
 c=database(tmp_path); s=OrderService(c); oid=s.create()
 s.add_item(oid,{"plant_id":1,"name":"Пион","qty":2,"unit_price_kop":20000,"unit_cost_kop":10000})
 s.transition(oid,"confirmed")
 assert c.execute("SELECT qty_reserved FROM plants WHERE id=1").fetchone()[0]==2
 s.add_item(oid,{"plant_id":1,"name":"Пион","qty":3,"unit_price_kop":20000,"unit_cost_kop":10000})
 assert c.execute("SELECT qty_reserved FROM plants WHERE id=1").fetchone()[0]==5
 item=s.get_items(oid)[0]
 s.remove_item(oid,item["id"])
 assert c.execute("SELECT qty_reserved FROM plants WHERE id=1").fetchone()[0]==3
 c.close()

def test_confirmed_edit_rolls_back_if_reservation_cannot_be_rebuilt(tmp_path):
 import pytest
 c=database(tmp_path); s=OrderService(c); oid=s.create()
 s.add_item(oid,{"plant_id":1,"name":"Пион","qty":7,"unit_price_kop":20000,"unit_cost_kop":10000})
 s.transition(oid,"confirmed")
 with pytest.raises(ValueError):
  s.add_item(oid,{"plant_id":1,"name":"Пион","qty":2,"unit_price_kop":20000,"unit_cost_kop":10000})
 assert c.execute("SELECT qty_reserved FROM plants WHERE id=1").fetchone()[0]==7
 assert len(s.get_items(oid))==1
 c.close()


def test_archived_position_cannot_be_added_or_confirmed(tmp_path):
 import pytest
 c=database(tmp_path); s=OrderService(c); oid=s.create()
 item={"plant_id":1,"name":"Пион","qty":1,"unit_price_kop":20000}
 s.add_item(oid,item)
 c.execute("UPDATE plants SET is_archived=1 WHERE id=1"); c.commit()
 with pytest.raises(ValueError, match="архив"):
  s.add_item(oid,item)
 with pytest.raises(ValueError, match="архив"):
  s.transition(oid,"confirmed")
 assert len(s.get_items(oid))==1
 assert s.get_order(oid)["status"]=="draft"
 assert c.execute("SELECT qty_reserved FROM plants WHERE id=1").fetchone()[0]==0
 c.close()


def test_order_discount_uses_settings_and_preserves_history(tmp_path):
 import pytest
 from garden_nursery_manager.services.settings_service import SettingsService
 c = database(tmp_path); s = OrderService(c); settings = SettingsService(c)
 oid = s.create()
 item = {"plant_id": 1, "name": "Пион", "qty": 1, "unit_price_kop": 10000,
         "discount_type": "percent", "discount_value": 60}
 settings.set("max_discount_percent", 75)
 s.add_item(oid, item)
 s.update_header(oid, None, {}, discount_type="percent", discount_value=25)
 assert s.get_order(oid)["total_kop"] == 3000
 for target in ("confirmed", "assembled", "shipped"):
  s.transition(oid, target)
 settings.set("max_discount_percent", 0)
 with pytest.raises(ValueError, match="редактировать"):
  s.recalculate(oid, "percent", 0)
 assert s.get_order(oid)["total_kop"] == 3000
 draft = s.create()
 with pytest.raises(ValueError, match="0%"):
  s.add_item(draft, item)
 assert not s.get_items(draft)
 c.close()


def test_order_keeps_customer_snapshot_and_searches_contact(tmp_path):
 from garden_nursery_manager.services.customer_service import CustomerService
 c = database(tmp_path); s = OrderService(c); customers = CustomerService(c)
 cid = customers.save({"full_name": "Первый", "phone": "+70000000000"})
 oid = s.create(cid)
 s.update_header(oid, cid, {}, address="Старый адрес")
 customers.save({"full_name": "Новый", "phone": "+71111111111"}, cid)
 assert s.list_orders("Первый")[0]["customer_name"] == "Первый"
 assert s.list_orders("Новый")[0]["customer_name"] == "Первый"
 s.update_header(oid, cid, {}, address="Старый адрес")
 assert s.get_order(oid)["customer_snapshot_json"].find("Первый") >= 0
 anonymous = s.create()
 s.set_source(anonymous, "Telegram", "@buyer")
 assert s.list_orders("@buyer")[0]["customer_name"] == "@buyer"
 c.close()


def test_empty_order_cannot_be_confirmed_and_last_confirmed_item_stays_reserved(tmp_path):
 import pytest
 c = database(tmp_path); s = OrderService(c); oid = s.create()
 with pytest.raises(ValueError, match="хотя бы одну позицию"):
  s.transition(oid, "confirmed")
 item_id = s.add_item(oid, {"plant_id": 1, "name": "Пион", "qty": 2, "unit_price_kop": 20000})
 s.transition(oid, "confirmed")
 with pytest.raises(ValueError, match="хотя бы одна позиция"):
  s.remove_item(oid, item_id)
 assert len(s.get_items(oid)) == 1
 assert c.execute("SELECT qty_reserved FROM plants WHERE id=1").fetchone()[0] == 2
 c.close()


def test_fixed_discount_is_normalized_before_storage_and_recalculation(tmp_path):
    from decimal import Decimal
    conn = database(tmp_path)
    service = OrderService(conn)
    oid = service.create()
    for amount in (Decimal("0.0049999999999999999"), Decimal("0.005")):
        service.add_item(oid, {"name": "Услуга", "qty": 1, "unit_price_kop": 100,
                               "discount_type": "fixed", "discount_value": amount})
    totals=service.recalculate(oid, "fixed", Decimal("0.0049999999999999999"))
    assert totals["total_kop"] == 199 and totals["order_discount_kop"] == 0
    assert [row["line_fixed_discount_kop"] for row in service.get_items(oid)] == [0, 1]
    assert service.get_order(oid)["order_fixed_discount_kop"] == 0
    assert service.recalculate(oid) == totals
    totals=service.recalculate(oid, "percent", Decimal("12.345"))
    assert service.recalculate(oid) == totals
    conn.close()
