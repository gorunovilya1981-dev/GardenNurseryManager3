from tests.test_orders import database
from garden_nursery_manager.services.order_service import OrderService

def test_reservation_prevents_oversell(tmp_path):
 c=database(tmp_path); s=OrderService(c); oid=s.create()
 s.add_item(oid,{'plant_id':1,'name':'Пион','qty':9,'unit_price_kop':20000,'unit_cost_kop':10000})
 try:
  s.transition(oid,'confirmed')
 except ValueError as exc:
  assert 'Недостаточно' in str(exc)
 else:
  raise AssertionError('Заказ с недостатком остатка подтверждён без разрешения')
 assert c.execute('SELECT qty_reserved FROM plants WHERE id=1').fetchone()[0]==0


def test_legacy_allow_negative_flag_does_not_allow_overselling(tmp_path):
 import pytest
 c=database(tmp_path); s=OrderService(c); oid=s.create()
 s.add_item(oid,{"plant_id":1,"name":"Пион","qty":9,"unit_price_kop":20000})
 with pytest.raises(ValueError, match="Недостаточно"):
  s.transition(oid,"confirmed",allow_negative=True)
 assert s.get_order(oid)["status"]=="draft"
 assert c.execute("SELECT qty_reserved FROM plants WHERE id=1").fetchone()[0]==0
 c.close()


def test_fractional_order_quantity_is_rejected_when_reserving(tmp_path):
 c=database(tmp_path); s=OrderService(c); oid=s.create()
 s.add_item(oid,{'plant_id':1,'name':'Пион','qty':1.5,'unit_price_kop':20000,'unit_cost_kop':10000})
 try:
  s.transition(oid,'confirmed')
 except ValueError as exc:
  assert 'целым положительным' in str(exc)
 else:
  raise AssertionError('Дробное количество было зарезервировано')
 assert c.execute('SELECT qty_reserved FROM plants WHERE id=1').fetchone()[0]==0
 c.close()


def test_fractional_lines_cannot_be_hidden_by_integer_sum(tmp_path):
 import pytest
 c=database(tmp_path); s=OrderService(c); oid=s.create()
 for _ in range(2):
  s.add_item(oid,{"plant_id":1,"name":"Пион","qty":1.5,"unit_price_kop":20000})
 with pytest.raises(ValueError, match="целым положительным"):
  s.transition(oid,"confirmed")
 assert c.execute("SELECT qty_reserved FROM plants WHERE id=1").fetchone()[0]==0
 c.close()


def test_repeated_shipment_and_return_are_rejected(tmp_path):
 import pytest
 c=database(tmp_path); s=OrderService(c); oid=s.create()
 s.add_item(oid,{"plant_id":1,"name":"Пион","qty":2,"unit_price_kop":20000})
 s.transition(oid,"confirmed"); s.transition(oid,"assembled"); s.transition(oid,"shipped")
 with pytest.raises(ValueError, match="уже отгружен"):
  s.stock.ship(oid)
 s.transition(oid,"cancelled")
 with pytest.raises(ValueError, match="уже оформлен"):
  s.stock.return_shipped(oid)
 assert c.execute("SELECT qty FROM plants WHERE id=1").fetchone()[0]==8
 c.close()


def test_release_does_not_hide_insufficient_reservation(tmp_path):
 import pytest
 c=database(tmp_path); s=OrderService(c); oid=s.create()
 s.add_item(oid,{"plant_id":1,"name":"Пион","qty":2,"unit_price_kop":20000})
 s.transition(oid,"confirmed")
 c.execute("UPDATE plants SET qty_reserved=1 WHERE id=1"); c.commit()
 with pytest.raises(ValueError, match="бронь"):
  s.transition(oid,"cancelled")
 assert s.get_order(oid)["status"]=="confirmed"
 assert c.execute("SELECT qty_reserved FROM plants WHERE id=1").fetchone()[0]==1
 c.close()
