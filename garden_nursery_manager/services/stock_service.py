"""Складские операции, резервы и движения заказа."""
import sqlite3
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from ..db.connection import savepoint
from .money_service import weighted_average_cost


def _whole_quantity(value: object) -> int:
    """Проверяет положительное целое количество без усечения дробной части."""
    try:
        quantity = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("Количество должно быть целым положительным числом") from None
    if not quantity.is_finite() or quantity <= 0 or quantity != quantity.to_integral_value():
        raise ValueError("Количество должно быть целым положительным числом")
    return int(quantity)


class StockService:
    """Атомарно управляет остатками и резервами через вложенные savepoint."""
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def reserve(self, order_id: int, allow_negative: bool = False) -> None:
        """Резервирует позиции заказа в пределах доступного остатка."""
        with savepoint(self.conn):
            items = self.conn.execute(
                "SELECT plant_id,SUM(qty) qty FROM order_items "
                "WHERE order_id=? AND plant_id IS NOT NULL GROUP BY plant_id",
                (order_id,),
            ).fetchall()
            for row in self.conn.execute("SELECT qty FROM order_items WHERE order_id=? AND plant_id IS NOT NULL", (order_id,)):
                _whole_quantity(row["qty"])
            for item in items:
                needed = _whole_quantity(item["qty"])
                plant = self.conn.execute(
                    "SELECT qty,qty_reserved FROM plants WHERE id=?", (item["plant_id"],)
                ).fetchone()
                if plant is None:
                    raise ValueError("Растение из заказа больше не существует")
                available = int(plant["qty"] or 0) - int(plant["qty_reserved"] or 0)
                if needed > available:
                    raise ValueError(
                        f"Недостаточно остатка: доступно {available}, требуется {needed}"
                    )
                self.conn.execute(
                    "UPDATE plants SET qty_reserved=qty_reserved+? WHERE id=?",
                    (needed, item["plant_id"]),
                )

    def release(self, order_id: int) -> None:
        """Снимает резерв по строкам заказа."""
        with savepoint(self.conn):
            items = self.conn.execute(
                "SELECT plant_id,SUM(qty) qty FROM order_items "
                "WHERE order_id=? AND plant_id IS NOT NULL GROUP BY plant_id",
                (order_id,),
            ).fetchall()
            for item in items:
                quantity = _whole_quantity(item["qty"])
                updated = self.conn.execute(
                    "UPDATE plants SET qty_reserved=qty_reserved-? WHERE id=? AND qty_reserved>=?",
                    (quantity, item["plant_id"], quantity),
                )
                if updated.rowcount != 1:
                    raise ValueError("Нарушена бронь заказа")

    def ship(self, order_id: int) -> None:
        """Списывает резерв и фиксирует снимок закупочной цены в движении."""
        with savepoint(self.conn):
            items = self.conn.execute(
                "SELECT * FROM order_items WHERE order_id=? AND plant_id IS NOT NULL",
                (order_id,),
            ).fetchall()
            if self.conn.execute("SELECT 1 FROM moves WHERE order_id=? AND kind='SALE'", (order_id,)).fetchone():
                raise ValueError("Заказ уже отгружен")
            for item in items:
                quantity = _whole_quantity(item["qty"])
                plant = self.conn.execute(
                    "SELECT qty,qty_reserved FROM plants WHERE id=?", (item["plant_id"],)
                ).fetchone()
                if (
                    plant is None
                    or int(plant["qty_reserved"] or 0) < quantity
                    or int(plant["qty"] or 0) < quantity
                ):
                    raise ValueError("Нарушен резерв или недостаточно физического остатка")
                self.conn.execute(
                    "UPDATE plants SET qty=qty-?,qty_reserved=qty_reserved-? WHERE id=?",
                    (quantity, quantity, item["plant_id"]),
                )
                self.conn.execute(
                    """INSERT INTO moves(plant_id,kind,qty,cost,price,cost_kop,price_kop,note,order_id,order_item_id,created_at_utc)
                       VALUES(?,'SALE',?,?,?,?,?,?,?,?,?)""",
                    (
                        item["plant_id"], quantity, item["unit_cost_kop"] / 100,
                        item["unit_price_kop"] / 100, item["unit_cost_kop"], item["unit_price_kop"],
                        f"Заказ {order_id}", order_id, item["id"],
                        datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    ),
                )

    def return_shipped(self, order_id: int) -> None:
        """Возвращает ранее отгруженные позиции и записывает движения RETURN."""
        with savepoint(self.conn):
            if self.conn.execute("SELECT 1 FROM moves WHERE order_id=? AND kind='RETURN'", (order_id,)).fetchone():
                raise ValueError("Возврат заказа уже оформлен")
            moves = self.conn.execute(
                "SELECT plant_id,order_item_id,qty,cost,price,cost_kop,price_kop FROM moves "
                "WHERE order_id=? AND kind='SALE'",
                (order_id,),
            ).fetchall()
            # Суммируем историческую стоимость строк одной позиции до округления.
            totals = {}
            for move in moves:
                quantity = _whole_quantity(move["qty"])
                plant_id = move["plant_id"]
                qty_before, cost_before = totals.get(plant_id, (0, 0))
                totals[plant_id] = (qty_before + quantity, cost_before + quantity * move["cost_kop"])
            for plant_id, (quantity, total_cost) in totals.items():
                plant = self.conn.execute("SELECT qty,cost_kop FROM plants WHERE id=?", (plant_id,)).fetchone()
                if plant is None:
                    raise ValueError("Позиция для возврата не найдена")
                average = weighted_average_cost(plant["qty"] or 0, plant["cost_kop"] or 0, quantity, total_cost)
                self.conn.execute("UPDATE plants SET qty=qty+?,cost_kop=?,cost=?,is_archived=0 WHERE id=?",
                                  (quantity, average, average / 100, plant_id))
            for move in moves:
                quantity = _whole_quantity(move["qty"])
                self.conn.execute(
                    """INSERT INTO moves(plant_id,kind,qty,cost,price,cost_kop,price_kop,note,order_id,order_item_id,created_at_utc)
                       VALUES(?,'RETURN',?,?,?,?,?,?,?,?,?)""",
                    (
                        move["plant_id"], quantity, move["cost"], move["price"],
                        move["cost_kop"], move["price_kop"], f"Возврат заказа {order_id}",
                        order_id, move["order_item_id"], datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    ),
                )
