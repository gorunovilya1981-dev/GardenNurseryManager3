"""Календарь недели: цели по числу публикаций и контроль набора типов."""
import sqlite3
from datetime import date, timedelta
from ..domain import POST_KINDS

PEAK_MONTHS = (4, 5, 6)
# Недельный шаблон: продажные про мяту/базилик, полезные из паспорта, личные не больше трети ленты.
MIX = {3: {"sales": 1, "useful": 1, "personal": 1}, 5: {"sales": 2, "useful": 2, "personal": 1}}


def week_start(day: date) -> date:
    """Понедельник недели, в которую входит day."""
    return day - timedelta(days=day.weekday())


def weekly_target(day: date) -> int:
    """5 публикаций в неделю в апреле–июне, иначе 3."""
    return 5 if day.month in PEAK_MONTHS else 3


def week_overview(conn: sqlite3.Connection, day: date) -> dict:
    """Публикации по дням недели, цель и предупреждения (архивные не считаются)."""
    start = week_start(day)
    days = [{"date": (start + timedelta(days=n)).isoformat(), "posts": []} for n in range(7)]
    by_date = {d["date"]: d for d in days}
    counts = {kind: 0 for kind in POST_KINDS}
    for row in conn.execute("SELECT * FROM posts WHERE plan_date BETWEEN ? AND ? AND status<>'archived' ORDER BY id",
                            (days[0]["date"], days[-1]["date"])):
        by_date[row["plan_date"]]["posts"].append(dict(row))
        counts[row["kind"]] += 1
    target = weekly_target(start)
    planned = sum(counts.values())
    wanted = MIX[target]
    warnings = []
    if planned < target:
        warnings.append(f"Запланировано {planned} из {target}: добавьте ещё {target - planned}")
    for kind, need in wanted.items():
        if kind != "personal" and counts[kind] < need:
            warnings.append(f"Не хватает публикаций «{POST_KINDS[kind].lower()}»: {counts[kind]} из {need}")
    personal_limit = max(1, target // 3)
    if counts["personal"] > personal_limit:
        warnings.append(f"Личных публикаций {counts['personal']}: не больше трети ленты (до {personal_limit})")
    return {"start": start.isoformat(), "end": days[-1]["date"], "days": days, "target": target,
            "planned": planned, "counts": counts, "warnings": warnings}
