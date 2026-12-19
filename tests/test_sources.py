import pytest
from garden_nursery_manager.services.order_service import OrderService
from garden_nursery_manager.services.quick_sale import quick_sale
from garden_nursery_manager.services.source_report import sources_report, sales_summary
from tests.helpers import full_database as database


def test_quick_sale_creates_completed_paid_order_with_source(tmp_path):
    conn = database(tmp_path)
    oid = quick_sale(conn, 1, 3, price_kop=25000, source="Telegram", note="самовывоз")
    order = conn.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
    assert (order["status"], order["payment_status"], order["source"], order["internal_note"]) == ("completed", "paid", "Telegram", "самовывоз")
    assert order["total_kop"] == 75000
    assert tuple(conn.execute("SELECT qty, qty_reserved FROM plants WHERE id=1").fetchone()) == (5, 0)
    sale = conn.execute("SELECT kind, qty, cost_kop, price_kop, order_id FROM moves WHERE order_id=?", (oid,)).fetchone()
    assert tuple(sale) == ("SALE", 3, 10000, 25000, oid)
    conn.close()


def test_quick_sale_uses_card_price_by_default(tmp_path):
    conn = database(tmp_path)
    oid = quick_sale(conn, 1, 1)
    assert conn.execute("SELECT total_kop, source FROM orders WHERE id=?", (oid,)).fetchone()[:] == (20000, "Не указан")
    conn.close()


def test_quick_sale_oversell_leaves_no_trace(tmp_path):
    conn = database(tmp_path)
    with pytest.raises(ValueError, match="Недостаточно"):
        quick_sale(conn, 1, 99, source="VK")
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM order_items").fetchone()[0] == 0
    assert tuple(conn.execute("SELECT qty, qty_reserved FROM plants WHERE id=1").fetchone()) == (8, 0)
    assert conn.execute("SELECT COUNT(*) FROM moves").fetchone()[0] == 0
    with pytest.raises(ValueError, match="не найдено"):
        quick_sale(conn, 404, 1)
    conn.close()


def test_set_source_works_in_any_status_and_rejects_blank(tmp_path):
    conn = database(tmp_path)
    service = OrderService(conn)
    oid = service.create()
    service.set_source(oid, "VK", "vk.com/buyer")
    row = conn.execute("SELECT source, contact FROM orders WHERE id=?", (oid,)).fetchone()
    assert tuple(row) == ("VK", "vk.com/buyer")
    service.add_item(oid, {"plant_id": 1, "name": "Пион", "qty": 1, "unit_price_kop": 100, "unit_cost_kop": 50})
    for target in ("confirmed", "assembled", "shipped"):
        service.transition(oid, target)
    service.set_source(oid, "Telegram")  # источник можно уточнить и после отгрузки
    assert conn.execute("SELECT source, contact FROM orders WHERE id=?", (oid,)).fetchone()[:] == ("Telegram", "vk.com/buyer")
    with pytest.raises(ValueError):
        service.set_source(oid, "  ")
    conn.close()


def test_update_header_saves_source_and_contact(tmp_path):
    conn = database(tmp_path)
    service = OrderService(conn)
    oid = service.create()
    service.update_header(oid, None, {}, source="Max", contact="@nick")
    assert conn.execute("SELECT source, contact FROM orders WHERE id=?", (oid,)).fetchone()[:] == ("Max", "@nick")
    service.update_header(oid, None, {})  # без source/contact значения сохраняются
    assert conn.execute("SELECT source, contact FROM orders WHERE id=?", (oid,)).fetchone()[:] == ("Max", "@nick")
    conn.close()


def test_sources_report_counts_only_shipped_orders_by_year_and_legacy_sales(tmp_path):
    conn = database(tmp_path)
    conn.execute("UPDATE plants SET qty=100 WHERE id=1")
    conn.execute("INSERT INTO moves(plant_id,kind,qty,cost,price,cost_kop,price_kop,note,created) VALUES(1,'SALE',2,1,300,100,30000,'старая','2024-05-01 10:00:00')")
    conn.commit()
    quick_sale(conn, 1, 2, 10000, source="Telegram")
    quick_sale(conn, 1, 1, 5000, source="Telegram")
    old = quick_sale(conn, 1, 1, 7000, source="VK")
    conn.execute("UPDATE orders SET shipped_at='2025-05-01 10:00:00' WHERE id=?", (old,))
    service = OrderService(conn)
    draft = service.create(); service.set_source(draft, "VK")  # черновик в отчёт не попадает
    conn.commit()
    rows = {row[0]: row for row in sources_report(conn, 2026)}
    assert rows["Telegram"][1:] == [2, 250.0, 2, 250.0]
    assert rows["VK"][1:] == [0, 0.0, 1, 70.0]
    legacy = rows["Без заказа (прежние продажи)"]
    assert legacy[1:] == [0, 0.0, 1, 600.0]
    assert [r[0] for r in sources_report(conn, 2026)][0] == "Telegram"
    conn.close()


def test_financial_summary_uses_order_totals_and_excludes_cancelled_sales(tmp_path):
    from decimal import Decimal
    from datetime import datetime
    conn = database(tmp_path)
    service = OrderService(conn)
    oid = service.create()
    item = {"plant_id": 1, "name": "Пион", "qty": 1, "unit_price_kop": 20000,
            "unit_cost_kop": 10000, "discount_type": "percent", "discount_value": 10}
    service.add_item(oid, item)
    service.add_item(oid, item)
    service.update_header(oid, None, {}, delivery_cost_kop=1000, discount_type="fixed", discount_value="10.01")
    for target in ("confirmed", "assembled", "shipped"):
        service.transition(oid, target)
    cancelled = service.create()
    service.add_item(cancelled, item)
    for target in ("confirmed", "assembled", "shipped", "cancelled"):
        service.transition(cancelled, target)
    draft = service.create()
    service.add_item(draft, item)
    conn.execute("INSERT INTO moves(plant_id,kind,qty,cost,price,cost_kop,price_kop,created_at_utc) "
                 "VALUES(1,'SALE',1,5,20,500,2000,CURRENT_TIMESTAMP)")
    conn.commit()
    summary = sales_summary(conn)
    assert summary["sold_today"] == 3
    assert summary["revenue_today"] == summary["revenue_month"] == Decimal("379.99")
    assert summary["profit_today"] == summary["profit_month"] == Decimal("174.99")
    rows = {row[0]: row for row in sources_report(conn, datetime.now().year)}
    assert rows["Не указан"][2] == Decimal("359.99")
    conn.close()
