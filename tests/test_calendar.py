from datetime import date
from garden_nursery_manager.services.calendar_service import week_overview, week_start, weekly_target
from garden_nursery_manager.services.content_service import ContentService
from tests.helpers import full_database as database


def test_week_start_and_targets():
    assert week_start(date(2026, 12, 16)) == date(2026, 12, 14)  # среда → понедельник
    assert week_start(date(2026, 12, 20)) == date(2026, 12, 14)  # воскресенье → тот же понедельник
    assert weekly_target(date(2026, 12, 14)) == 3 and weekly_target(date(2026, 5, 4)) == 5
    assert weekly_target(date(2026, 4, 1)) == 5 and weekly_target(date(2026, 7, 1)) == 3


def test_empty_week_warns_about_target_and_missing_kinds(tmp_path):
    conn = database(tmp_path)
    overview = week_overview(conn, date(2026, 12, 16))
    assert (overview["start"], overview["end"], overview["target"], overview["planned"]) == ("2026-12-14", "2026-12-20", 3, 0)
    assert [d["date"] for d in overview["days"]][0] == "2026-12-14" and len(overview["days"]) == 7
    assert overview["warnings"][0] == "Запланировано 0 из 3: добавьте ещё 3"
    assert any("продажная" in w for w in overview["warnings"]) and any("полезная" in w for w in overview["warnings"])
    conn.close()


def test_complete_week_has_no_warnings_and_archived_posts_do_not_count(tmp_path):
    conn = database(tmp_path)
    content = ContentService(conn)
    content.create("sales", "2026-12-14"); content.create("useful", "2026-12-16"); content.create("personal", "2026-12-18")
    archived = content.create("personal", "2026-12-19"); content.archive(archived)
    content.create("personal", "2026-12-21")  # следующая неделя
    overview = week_overview(conn, date(2026, 12, 14))
    assert overview["warnings"] == [] and overview["planned"] == 3
    assert overview["counts"] == {"sales": 1, "useful": 1, "personal": 1}
    assert [len(d["posts"]) for d in overview["days"]] == [1, 0, 1, 0, 1, 0, 0]
    conn.close()


def test_peak_week_needs_five_and_personal_share_is_limited(tmp_path):
    conn = database(tmp_path)
    content = ContentService(conn)
    for day, kind in (("2026-05-04", "sales"), ("2026-05-05", "useful"), ("2026-05-06", "personal"), ("2026-05-07", "personal")):
        content.create(kind, day)
    warnings = week_overview(conn, date(2026, 5, 4))["warnings"]
    assert "Запланировано 4 из 5: добавьте ещё 1" in warnings
    assert any("продажные" not in w and "продажная" in w and "1 из 2" in w for w in warnings)
    assert any("Личных публикаций 2" in w for w in warnings)
    content.create("sales", "2026-05-08")
    content.create("useful", "2026-05-09")
    assert week_overview(conn, date(2026, 5, 4))["warnings"] == []  # две из шести — ровно треть
    conn.close()
