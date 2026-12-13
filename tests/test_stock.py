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
