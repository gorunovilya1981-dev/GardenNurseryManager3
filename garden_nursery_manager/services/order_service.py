"""Создание заказов, редактирование и управление статусами."""
import json
import sqlite3
from ..db.connection import savepoint
from .number_service import next_order_number
from .discount_service import calculate_order
from .money_service import to_decimal, to_kopecks, from_kopecks
from .stock_service import StockService
from .settings_service import SettingsService

TRANSITIONS = {"draft":{"confirmed","cancelled"},"confirmed":{"assembled","cancelled"},"assembled":{"shipped","cancelled"},"shipped":{"delivered","cancelled"},"delivered":{"completed","cancelled"},"completed":set(),"cancelled":set()}
EDITABLE = {"draft","confirmed","assembled"}


def _discount_input(kind, value):
    if kind in (None, "", "none"):
        return 0, None
    amount = to_decimal(value)
    if not amount.is_finite() or amount < 0:
        raise ValueError("Скидка не может быть отрицательной или бесконечной")
    if kind == "fixed":
        kopecks = to_kopecks(amount)
        return from_kopecks(kopecks), kopecks
    # Проценты сохраняются в совместимом формате REAL. Считаем с той же точностью.
    return float(amount), None


def _stored_discount(row, prefix):
    fixed = row[f"{prefix}_fixed_discount_kop"]
    return from_kopecks(fixed) if row[f"{prefix}_discount_type"] == "fixed" and fixed is not None else row[f"{prefix}_discount_value"]

class OrderService:
    """Оркестратор жизненного цикла заказа и складских транзакций."""
    def __init__(self, conn: sqlite3.Connection): self.conn=conn; self.stock=StockService(conn)
    def create(self, customer_id: int | None = None, customer_snapshot: dict | None = None, manager: str | None = None) -> int:
        with savepoint(self.conn):
            snapshot = self._customer_snapshot(customer_id, customer_snapshot)
            number=next_order_number(self.conn)
            cur=self.conn.execute("INSERT INTO orders(number,status,payment_status,customer_id,customer_snapshot_json,manager) VALUES(?,'draft','unpaid',?,?,?)",(number,customer_id,json.dumps(snapshot,ensure_ascii=False),manager))
            oid=int(cur.lastrowid); self._log(oid,"created",f"Создан заказ {number}")
        return oid

    def _customer_snapshot(self, customer_id: int | None, snapshot: dict | None) -> dict:
        data = {}
        if customer_id is not None:
            customer = self.conn.execute("SELECT full_name,phone,email,inn FROM customers WHERE id=?", (customer_id,)).fetchone()
            if customer is None:
                raise ValueError("Покупатель не найден")
            data.update(dict(customer))
        data.update(snapshot or {})
        return data
    def add_item(self, order_id: int, item: dict) -> int:
        if float(item["qty"])<=0: raise ValueError("Количество должно быть больше нуля")
        with savepoint(self.conn):
            order=self._get(order_id)
            if order["status"] not in EDITABLE: raise ValueError("Состав заказа после отгрузки изменять нельзя")
            plant_id = item.get("plant_id")
            if plant_id is not None:
                plant = self.conn.execute("SELECT is_archived FROM plants WHERE id=?", (plant_id,)).fetchone()
                if plant is None or plant[0]:
                    raise ValueError("Позиция не найдена или находится в архиве")
            reserved = order["status"] in ("confirmed", "assembled")
            if reserved: self.stock.release(order_id)
            discount, fixed_kop = _discount_input(item.get("discount_type"), item.get("discount_value", 0))
            cur=self.conn.execute("""INSERT INTO order_items(order_id,plant_id,sku_snapshot,name_snapshot,latin_snapshot,variety_snapshot,pot_snapshot,qty,unit_price_kop,unit_cost_kop,line_discount_type,line_discount_value,line_fixed_discount_kop,note,sort_order) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",(order_id,item.get("plant_id"),item.get("sku"),item["name"],item.get("latin"),item.get("variety"),item.get("pot"),item["qty"],int(item["unit_price_kop"]),int(item.get("unit_cost_kop",0)),item.get("discount_type"),float(discount),fixed_kop,item.get("note"),int(item.get("sort_order",0))))
            if reserved: self.stock.reserve(order_id)
            self.recalculate(order_id); self._log(order_id,"item_added",f"Добавлена позиция: {item['name']}")
        return int(cur.lastrowid)
    def recalculate(self, order_id: int, discount_type: str | None = None, discount_value: object | None = None, delivery_kop: int | None = None) -> dict:
        with savepoint(self.conn):
            order=self._get(order_id)
            if order["status"] not in EDITABLE:
                raise ValueError("Этот заказ уже нельзя редактировать")
            rows=self.conn.execute("SELECT * FROM order_items WHERE order_id=? ORDER BY sort_order,id",(order_id,)).fetchall()
            if discount_type is None: discount_type=order["order_discount_type"]
            if discount_value is None: discount_value=_stored_discount(order, "order")
            discount_value, fixed_kop = _discount_input(discount_type, discount_value)
            if delivery_kop is None: delivery_kop=order["delivery_cost_kop"]
            data=[{"qty":r["qty"],"unit_price_kop":r["unit_price_kop"],"discount_type":r["line_discount_type"],"discount_value":_stored_discount(r, "line")} for r in rows]
            totals=calculate_order(data,discount_type,discount_value,int(delivery_kop),
                                   max_percent=SettingsService(self.conn).max_discount_percent())
            for row,calc in zip(rows,totals["lines"]):
                self.conn.execute("UPDATE order_items SET line_gross_kop=?,line_discount_kop=?,line_net_kop=?,allocated_order_discount_kop=? WHERE id=?",(calc["line_gross_kop"],calc["line_discount_kop"],calc["line_net_kop"],calc["allocated_order_discount_kop"],row["id"]))
            self.conn.execute("""UPDATE orders SET subtotal_gross_kop=?,line_discount_total_kop=?,order_discount_type=?,order_discount_value=?,order_fixed_discount_kop=?,order_discount_kop=?,delivery_cost_kop=?,total_kop=?,updated_at=CURRENT_TIMESTAMP WHERE id=?""",(totals["subtotal_gross_kop"],totals["line_discount_total_kop"],discount_type,float(discount_value or 0),fixed_kop,totals["order_discount_kop"],delivery_kop,totals["total_kop"],order_id))
        return totals
    def transition(self, order_id: int, target: str, allow_negative: bool = False, reason: str = "") -> None:
        with savepoint(self.conn):
            order=self._get(order_id); current=order["status"]
            if target not in TRANSITIONS.get(current,set()): raise ValueError(f"Недопустимый переход: {current} → {target}")
            if target in ("confirmed", "shipped") and not self.conn.execute("SELECT 1 FROM order_items WHERE order_id=?", (order_id,)).fetchone():
                raise ValueError("Добавьте хотя бы одну позицию заказа")
            if target=="confirmed":
                archived = self.conn.execute("SELECT 1 FROM order_items i JOIN plants p ON p.id=i.plant_id WHERE i.order_id=? AND p.is_archived=1", (order_id,)).fetchone()
                if archived:
                    raise ValueError("Заказ содержит архивную позицию")
                self.stock.reserve(order_id,allow_negative)
            elif target=="shipped": self.stock.ship(order_id)
            elif target=="cancelled":
                if current in ("confirmed","assembled"): self.stock.release(order_id)
                elif current in ("shipped","delivered"): self.stock.return_shipped(order_id)
            timestamp={"confirmed":"confirmed_at","assembled":"assembled_at","shipped":"shipped_at","delivered":"delivered_at","completed":"completed_at","cancelled":"cancelled_at"}.get(target)
            if timestamp: self.conn.execute(f"UPDATE orders SET status=?,{timestamp}=CURRENT_TIMESTAMP,cancel_reason=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",(target,reason,order_id))
            else: self.conn.execute("UPDATE orders SET status=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",(target,order_id))
            self._log(order_id,"status",f"{current} → {target}" + (f": {reason}" if reason else ""))
    def delete_draft(self, order_id: int) -> None:
        with savepoint(self.conn):
            order=self._get(order_id)
            if order["status"]!="draft": raise ValueError("Удалить можно только черновик; проведённый заказ необходимо отменить")
            self.conn.execute("DELETE FROM orders WHERE id=?",(order_id,))
    def _get(self, order_id: int):
        row=self.conn.execute("SELECT * FROM orders WHERE id=?",(order_id,)).fetchone()
        if row is None: raise ValueError("Заказ не найден")
        return row
    def _log(self, order_id: int, action: str, details: str) -> None:
        self.conn.execute("INSERT INTO order_changes(order_id,action,details_json) VALUES(?,?,?)",(order_id,action,json.dumps({"description":details},ensure_ascii=False)))

    def list_orders(self, query: str = "", status: str | None = None):
        """Возвращает заказы с данными покупателя для таблицы."""
        sql = """SELECT o.*, COALESCE(json_extract(o.customer_snapshot_json,'$.full_name'),c.full_name,NULLIF(o.contact,''),'—') AS customer_name
                 FROM orders o LEFT JOIN customers c ON c.id=o.customer_id
                 WHERE (o.number LIKE ? OR COALESCE(c.full_name,'') LIKE ?
                     OR COALESCE(json_extract(o.customer_snapshot_json,'$.full_name'),'') LIKE ?
                     OR COALESCE(o.contact,'') LIKE ?)"""
        args = [f"%{query}%"] * 4
        if status:
            sql += " AND o.status=?"; args.append(status)
        return self.conn.execute(sql + " ORDER BY o.id DESC", args).fetchall()

    def get_order(self, order_id: int):
        """Возвращает заголовок заказа."""
        return self._get(order_id)

    def get_items(self, order_id: int):
        """Возвращает строки заказа."""
        return self.conn.execute("SELECT * FROM order_items WHERE order_id=? ORDER BY sort_order,id", (order_id,)).fetchall()

    def update_header(self, order_id: int, customer_id: int | None, customer_snapshot: dict,
                      address: str = "", comment: str = "", internal_note: str = "",
                      manager: str = "", delivery_cost_kop: int = 0,
                      discount_type: str | None = None, discount_value: float = 0,
                      source: str | None = None, contact: str | None = None):
        """Обновляет редактируемую часть документа и пересчитывает сумму."""
        if delivery_cost_kop < 0:
            raise ValueError("Стоимость доставки не может быть отрицательной")
        with savepoint(self.conn):
            order = self._get(order_id)
            if order["status"] not in EDITABLE:
                raise ValueError("Этот заказ уже нельзя редактировать")
            snapshot = json.loads(order["customer_snapshot_json"] or "{}") if customer_id == order["customer_id"] else {}
            snapshot.update(customer_snapshot)
            snapshot = self._customer_snapshot(customer_id, snapshot)
            discount_value, fixed_kop = _discount_input(discount_type, discount_value)
            self.conn.execute("""UPDATE orders SET customer_id=?,customer_snapshot_json=?,address_text=?,
                comment=?,internal_note=?,manager=?,order_discount_type=?,order_discount_value=?,order_fixed_discount_kop=?,
                updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                (customer_id, json.dumps(snapshot, ensure_ascii=False), address, comment,
                 internal_note, manager, discount_type, float(discount_value), fixed_kop, order_id))
            self.recalculate(order_id, discount_type, discount_value, delivery_cost_kop)
            if source is not None or contact is not None:
                self.set_source(order_id, source, contact)
            self._log(order_id, "header_updated", "Обновлены данные заказа")

    def set_source(self, order_id: int, source: str | None = None, contact: str | None = None) -> None:
        """Задаёт источник заказа и контакт покупателя (ник или ссылка); допустимо в любом статусе."""
        self._get(order_id)
        if source is not None and not source.strip():
            raise ValueError("Источник заказа не может быть пустым")
        with savepoint(self.conn):
            if source is not None:
                self.conn.execute("UPDATE orders SET source=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (source.strip(), order_id))
            if contact is not None:
                self.conn.execute("UPDATE orders SET contact=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (contact.strip(), order_id))
            self._log(order_id, "source", f"Источник: {source or '—'}; контакт: {contact or '—'}")

    def remove_item(self, order_id: int, item_id: int):
        """Удаляет строку только из ещё редактируемого заказа."""
        with savepoint(self.conn):
            order = self._get(order_id)
            if order["status"] not in EDITABLE:
                raise ValueError("Состав заказа после отгрузки изменять нельзя")
            reserved = order["status"] in ("confirmed", "assembled")
            if reserved: self.stock.release(order_id)
            deleted = self.conn.execute("DELETE FROM order_items WHERE id=? AND order_id=?", (item_id, order_id))
            if deleted.rowcount != 1:
                raise ValueError("Позиция заказа не найдена")
            if reserved and not self.conn.execute("SELECT 1 FROM order_items WHERE order_id=?", (order_id,)).fetchone():
                raise ValueError("В подтверждённом заказе должна остаться хотя бы одна позиция")
            if reserved: self.stock.reserve(order_id)
            self.recalculate(order_id)
            self._log(order_id, "item_removed", f"Удалена позиция {item_id}")
