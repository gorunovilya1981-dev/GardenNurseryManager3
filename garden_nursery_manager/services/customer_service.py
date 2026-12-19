"""Сервис покупателей и адресов доставки."""
import csv
import sqlite3
from pathlib import Path
from .phone_service import normalize_phone


def _safe_csv_cell(value):
    """Защищает текстовые ячейки CSV от выполнения формул в табличных редакторах."""
    if isinstance(value, str) and value.lstrip(" \t\r\n").startswith(("=", "+", "-", "@")):
        return "'" + value
    return value

class CustomerService:
    """CRUD покупателей с архивированием вместо физического удаления."""
    def __init__(self, conn: sqlite3.Connection): self.conn = conn
    def save(self, data: dict, customer_id: int | None = None) -> int:
        with self.conn:
            result = self._save(data, customer_id)
            if "addresses" in data:
                self._replace_addresses(result, data["addresses"])
        return result

    def _save(self, data: dict, customer_id: int | None = None) -> int:
        name, phone = data.get("full_name", "").strip(), data.get("phone", "").strip()
        if not name or not phone: raise ValueError("Укажите ФИО и телефон покупателя")
        kind = data.get("client_type", "individual")
        if kind not in ("individual", "company"): raise ValueError("Некорректный тип клиента")
        if kind == "company" and not data.get("inn", "").strip(): raise ValueError("Для организации укажите ИНН")
        norm = normalize_phone(phone)
        values = (name, phone, norm, data.get("email"), kind, data.get("inn"), data.get("comment"), float(data.get("personal_discount_pct", 0)))
        if not 0 <= values[-1] <= 100: raise ValueError("Персональная скидка должна быть от 0 до 100%")
        if customer_id:
            self.conn.execute("""UPDATE customers SET full_name=?,phone=?,phone_norm=?,email=?,client_type=?,inn=?,comment=?,personal_discount_pct=?,updated_at=CURRENT_TIMESTAMP WHERE id=?""", values+(customer_id,))
            result = customer_id
        else:
            cur = self.conn.execute("""INSERT INTO customers(full_name,phone,phone_norm,email,client_type,inn,comment,personal_discount_pct) VALUES(?,?,?,?,?,?,?,?)""", values)
            result = int(cur.lastrowid)
        return result
    def find_duplicates(self, phone: str, exclude_id: int | None = None) -> list[sqlite3.Row]:
        norm = normalize_phone(phone)
        if not norm: return []
        sql = "SELECT * FROM customers WHERE phone_norm=?"
        args: list[object] = [norm]
        if exclude_id is not None: sql += " AND id<>?"; args.append(exclude_id)
        return self.conn.execute(sql, args).fetchall()
    def add_address(self, customer_id: int, address: str, primary: bool = False) -> int:
        if not address.strip(): raise ValueError("Адрес не может быть пустым")
        with self.conn:
            if primary: self.conn.execute("UPDATE customer_addresses SET is_primary=0 WHERE customer_id=?", (customer_id,))
            cur = self.conn.execute("INSERT INTO customer_addresses(customer_id,address,is_primary) VALUES(?,?,?)", (customer_id,address.strip(),int(primary)))
        return int(cur.lastrowid)
    def replace_addresses(self, customer_id: int, addresses: list[dict]) -> None:
        """Сохраняет набор адресов, принадлежащих выбранному покупателю."""
        with self.conn:
            self._replace_addresses(customer_id, addresses)

    def _replace_addresses(self, customer_id: int, addresses: list[dict]) -> None:
        cleaned = []
        seen = set()
        for item in addresses:
            address = str(item.get("address", "")).strip()
            if not address or address.casefold() in seen:
                continue
            seen.add(address.casefold())
            cleaned.append((address, bool(item.get("is_primary"))))
        if cleaned and not any(is_primary for _, is_primary in cleaned):
            cleaned[0] = (cleaned[0][0], True)
        primary_seen = False
        normalized = []
        for address, is_primary in cleaned:
            is_primary = is_primary and not primary_seen
            primary_seen = primary_seen or is_primary
            normalized.append((address, int(is_primary)))
        exists = self.conn.execute(
            "SELECT 1 FROM customers WHERE id=?", (customer_id,)
        ).fetchone()
        if not exists:
            raise ValueError("Покупатель не найден")
        self.conn.execute(
            "DELETE FROM customer_addresses WHERE customer_id=?", (customer_id,)
        )
        self.conn.executemany(
            "INSERT INTO customer_addresses(customer_id,address,is_primary) VALUES(?,?,?)",
            [(customer_id, address, is_primary) for address, is_primary in normalized],
        )

    def archive(self, customer_id: int) -> None:
        self.conn.execute("UPDATE customers SET is_archived=1,updated_at=CURRENT_TIMESTAMP WHERE id=?", (customer_id,)); self.conn.commit()
    def search(self, query: str = "", include_archived: bool = False, client_type: str | None = None) -> list[sqlite3.Row]:
        sql = """SELECT DISTINCT c.*,
            COALESCE((SELECT address FROM customer_addresses
                WHERE customer_id=c.id ORDER BY is_primary DESC,id LIMIT 1),'') AS primary_address
            FROM customers c LEFT JOIN customer_addresses a ON a.customer_id=c.id WHERE (c.full_name LIKE ? OR c.phone LIKE ? OR COALESCE(c.email,'') LIKE ? OR COALESCE(a.address,'') LIKE ?)"""
        term = f"%{query}%"; args: list[object] = [term]*4
        if not include_archived: sql += " AND c.is_archived=0"
        if client_type: sql += " AND c.client_type=?"; args.append(client_type)
        return self.conn.execute(sql+" ORDER BY c.full_name", args).fetchall()
    def export_csv(self, path: str | Path) -> None:
        """Экспортирует клиентов с разделителем «;» и BOM UTF-8."""
        with open(path, "w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.writer(stream, delimiter=";")
            writer.writerow(["ФИО","Телефон","Email","Тип","ИНН","Скидка, %","Архив"])
            for row in self.search(include_archived=True):
                writer.writerow([_safe_csv_cell(row["full_name"]),_safe_csv_cell(row["phone"]),_safe_csv_cell(row["email"]),_safe_csv_cell(row["client_type"]),_safe_csv_cell(row["inn"]),row["personal_discount_pct"],row["is_archived"]])
