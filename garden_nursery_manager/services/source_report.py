"""Отчёт «заказы и выручка по источникам»."""
import sqlite3
from ..domain import DEFAULT_SOURCE, LEGACY_SALES_LABEL

_DONE = ("shipped", "delivered", "completed")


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
    rows = [[s, *this_year.get(s, (0, 0))[:1], this_year.get(s, (0, 0))[1] / 100, everything[s][0], everything[s][1] / 100]
            for s in everything]
    rows.sort(key=lambda r: -r[4])
    legacy = "SELECT COUNT(*) n,COALESCE(SUM(qty*price_kop),0) kop FROM moves WHERE kind='SALE' AND order_id IS NULL {}"
    all_legacy = conn.execute(legacy.format("")).fetchone()
    if all_legacy["n"]:
        year_legacy = conn.execute(
            legacy.format("AND strftime('%Y',COALESCE(created_at_utc,created))=?"), (str(year),)).fetchone()
        rows.append([LEGACY_SALES_LABEL, year_legacy["n"], year_legacy["kop"] / 100, all_legacy["n"], all_legacy["kop"] / 100])
    return rows
