"""Быстрая продажа: заказ из одной позиции, проведённый до статуса «Завершён»."""
import sqlite3
from ..domain import DEFAULT_SOURCE
from .order_service import OrderService

_FLOW = ("confirmed", "assembled", "shipped", "delivered", "completed")


def quick_sale(conn: sqlite3.Connection, plant_id: int, qty: int, price_kop: int | None = None,
               source: str = DEFAULT_SOURCE, note: str = "", contact: str = "") -> int:
    """Создаёт, подтверждает и отгружает заказ целиком или не меняет базу вовсе."""
    plant = conn.execute("SELECT * FROM plants WHERE id=? AND is_archived=0", (plant_id,)).fetchone()
    if plant is None:
        raise ValueError("Растение не найдено")
    price = int(plant["price_kop"] or 0) if price_kop is None else int(price_kop)
    conn.execute("SAVEPOINT quick_sale")
    try:
        service = OrderService(conn)
        order_id = service.create()
        columns = plant.keys()
        service.add_item(order_id, {
            "plant_id": plant_id, "name": plant["name"], "sku": plant["sku"] if "sku" in columns else None,
            "latin": plant["latin"] if "latin" in columns else None,
            "variety": plant["variety"] if "variety" in columns else None,
            "pot": plant["pot"] if "pot" in columns else None, "qty": qty, "unit_price_kop": price,
            "unit_cost_kop": int(plant["cost_kop"] or 0),
        })
        service.set_source(order_id, source or DEFAULT_SOURCE, contact)
        for target in _FLOW:
            service.transition(order_id, target)
        conn.execute("UPDATE orders SET payment_status='paid',internal_note=? WHERE id=?", (note.strip() or None, order_id))
    except Exception:
        conn.execute("ROLLBACK TO quick_sale")
        conn.execute("RELEASE quick_sale")
        raise
    conn.execute("RELEASE quick_sale")
    return order_id
