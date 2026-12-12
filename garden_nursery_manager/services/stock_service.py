"""Складские операции, резервы и движения заказа."""
import sqlite3
from contextlib import contextmanager
from itertools import count

class StockService:
    """Атомарно управляет остатками и резервами."""
    def __init__(self, conn: sqlite3.Connection): self.conn = conn
    def reserve(self, order_id: int, allow_negative: bool = False) -> None:
        with self._transaction():
            items = self.conn.execute("SELECT plant_id, SUM(qty) qty FROM order_items WHERE order_id=? AND plant_id IS NOT NULL GROUP BY plant_id", (order_id,)).fetchall()
            for item in items:
                plant = self.conn.execute("SELECT qty,qty_reserved FROM plants WHERE id=?", (item["plant_id"],)).fetchone()
                if plant is None: raise ValueError("Растение из заказа больше не существует")
                available = int(plant["qty"] or 0)-int(plant["qty_reserved"] or 0)
                needed = int(item["qty"])
                if needed > available and not allow_negative: raise ValueError(f"Недостаточно остатка: доступно {available}, требуется {needed}")
                self.conn.execute("UPDATE plants SET qty_reserved=qty_reserved+? WHERE id=?", (needed,item["plant_id"]))
    def release(self, order_id: int) -> None:
        """Снимает резерв по строкам заказа, не допуская отрицательного резерва."""
        with self.conn:
            items = self.conn.execute("SELECT plant_id,SUM(qty) qty FROM order_items WHERE order_id=? AND plant_id IS NOT NULL GROUP BY plant_id", (order_id,)).fetchall()
            for item in items:
                self.conn.execute("UPDATE plants SET qty_reserved=MAX(0,qty_reserved-?) WHERE id=?", (int(item["qty"]),item["plant_id"]))
    def ship(self, order_id: int) -> None:
        """Списывает зарезервированный товар и записывает закупочную цену-снапшот."""
        with self.conn:
            items = self.conn.execute("SELECT * FROM order_items WHERE order_id=? AND plant_id IS NOT NULL", (order_id,)).fetchall()
            for item in items:
                plant = self.conn.execute("SELECT qty,qty_reserved,cost FROM plants WHERE id=?", (item["plant_id"],)).fetchone()
                qty = int(item["qty"])
                if plant is None or int(plant["qty_reserved"] or 0) < qty or int(plant["qty"] or 0) < qty:
                    raise ValueError("Нарушен резерв или недостаточно физического остатка")
                cost = int(item["unit_cost_kop"])
                price = int(item["unit_price_kop"])
                self.conn.execute("UPDATE plants SET qty=qty-?,qty_reserved=qty_reserved-? WHERE id=?", (qty,qty,item["plant_id"]))
                self.conn.execute("INSERT INTO moves(plant_id,kind,qty,cost,price,note,order_id,order_item_id) VALUES(?,'SALE',?,?,?,?,?,?)", (item["plant_id"],qty,cost/100,price/100,f"Заказ {order_id}",order_id,item["id"]))
    def return_shipped(self, order_id: int) -> None:
        """Возвращает отгруженные позиции на склад с движением RETURN."""
        with self.conn:
            moves = self.conn.execute("SELECT plant_id,order_item_id,qty,cost,price FROM moves WHERE order_id=? AND kind='SALE'", (order_id,)).fetchall()
            for move in moves:
                self.conn.execute("UPDATE plants SET qty=qty+? WHERE id=?", (move["qty"],move["plant_id"]))
                self.conn.execute("INSERT INTO moves(plant_id,kind,qty,cost,price,note,order_id,order_item_id) VALUES(?,'RETURN',?,?,?,?,?,?)", (move["plant_id"],move["qty"],move["cost"],move["price"],f"Возврат заказа {order_id}",order_id,move["order_item_id"]))
