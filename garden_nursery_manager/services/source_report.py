"""Отчёт «заказы и выручка по источникам»."""
import sqlite3
from .money_service import from_kopecks, to_decimal, to_kopecks
from ..domain import DEFAULT_SOURCE, LEGACY_SALES_LABEL

_DONE = ("shipped", "delivered", "completed")


def sales_summary(conn: sqlite3.Connection) -> dict:
    """Выручка и расчётная прибыль за день и месяц по той же выборке, что отчёт по источникам."""
    summary = {"sold_today": 0, "revenue_today": 0, "profit_today": 0,
               "revenue_month": 0, "profit_month": 0}

    def add(today, quantity, revenue, cost):
        summary["revenue_month"] += revenue
        summary["profit_month"] += revenue - cost
        if today:
            summary["sold_today"] += quantity
            summary["revenue_today"] += revenue
            summary["profit_today"] += revenue - cost

    orders = conn.execute("""
        SELECT o.id, o.total_kop, date(COALESCE(o.shipped_at,o.created_at))=date('now') today,
               i.plant_id, i.qty, i.unit_cost_kop
        FROM orders o LEFT JOIN order_items i ON i.order_id=o.id
        WHERE o.status IN (?,?,?)
          AND strftime('%Y-%m',COALESCE(o.shipped_at,o.created_at))=strftime('%Y-%m','now')
        ORDER BY o.id
    """, _DONE)
    previous_id = None
    for row in orders:
        revenue = row["total_kop"] if previous_id != row["id"] else 0
        previous_id = row["id"]
        quantity = to_decimal(row["qty"])
        cost = to_kopecks(quantity * from_kopecks(row["unit_cost_kop"] or 0))
        add(row["today"], int(quantity) if row["plant_id"] is not None else 0, revenue, cost)

    legacy = conn.execute("""
        SELECT qty, price_kop, cost_kop,
               CASE WHEN created_at_utc IS NOT NULL THEN date(created_at_utc)=date('now')
                    ELSE date(created)=date('now','localtime') END today
        FROM moves WHERE kind='SALE' AND order_id IS NULL AND
             ((created_at_utc IS NOT NULL AND strftime('%Y-%m',created_at_utc)=strftime('%Y-%m','now'))
               OR (created_at_utc IS NULL AND strftime('%Y-%m',created)=strftime('%Y-%m','now','localtime')))
    """)
    for row in legacy:
        qty = row["qty"] or 0
        add(row["today"], qty, qty * (row["price_kop"] or 0), qty * (row["cost_kop"] or 0))
    return {key: value if key == "sold_today" else from_kopecks(value) for key, value in summary.items()}


def sources_report(conn: sqlite3.Connection, year: int) -> list[list]:
    """Строки [источник, заказов за год, сумма за год, заказов всего, сумма всего] (сумма в рублях).

    Считаются отгруженные, доставленные и завершённые заказы; сумма — итог заказа с учётом скидок и доставки.
    Продажи без заказа (до введения заказов) выводятся отдельной строкой: в столбцах «заказов» — число операций.
    """
    query = ("SELECT COALESCE(NULLIF(source,''),?) src,COUNT(*) n,COALESCE(SUM(total_kop),0) kop FROM orders "
             "WHERE status IN (?,?,?) {} GROUP BY src")
    everything = {r["src"]: (r["n"], r["kop"]) for r in conn.execute(query.format(""), (DEFAULT_SOURCE, *_DONE))}
    this_year = {r["src"]: (r["n"], r["kop"]) for r in conn.execute(
        query.format("AND strftime('%Y',COALESCE(shipped_at,created_at))=?"), (DEFAULT_SOURCE, *_DONE, str(year)))}
    rows = [[s, *this_year.get(s, (0, 0))[:1], from_kopecks(this_year.get(s, (0, 0))[1]), everything[s][0], from_kopecks(everything[s][1])]
            for s in everything]
    rows.sort(key=lambda r: -r[4])
    legacy = "SELECT COUNT(*) n,COALESCE(SUM(qty*price_kop),0) kop FROM moves WHERE kind='SALE' AND order_id IS NULL {}"
    all_legacy = conn.execute(legacy.format("")).fetchone()
    if all_legacy["n"]:
        year_legacy = conn.execute(
            legacy.format("AND strftime('%Y',COALESCE(created_at_utc,created))=?"), (str(year),)).fetchone()
        rows.append([LEGACY_SALES_LABEL, year_legacy["n"], from_kopecks(year_legacy["kop"]), all_legacy["n"], from_kopecks(all_legacy["kop"])])
    return rows
