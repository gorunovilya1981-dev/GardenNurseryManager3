import pytest
from garden_nursery_manager.services.content_service import ContentService
from tests.helpers import full_database as database


def service(tmp_path):
    conn = database(tmp_path)
    return conn, ContentService(conn)


def test_create_get_and_update_draft(tmp_path):
    conn, content = service(tmp_path)
    pid = content.create("sales", "2026-04-20", [1], ["a.jpg"], "Привет!", "Весенний завоз")
    post = content.get(pid)
    assert (post["kind"], post["status"], post["plan_date"], post["plant_ids"], post["photos"], post["topic"]) == (
        "sales", "draft", "2026-04-20", [1], ["a.jpg"], "Весенний завоз")
    content.update(pid, body="Новый текст", plan_date="2026-04-21", plant_ids=[1], photos=["b.jpg", "c.jpg"], topic="Тема")
    post = content.get(pid)
    assert (post["body"], post["plan_date"], post["photos"], post["topic"]) == ("Новый текст", "2026-04-21", ["b.jpg", "c.jpg"], "Тема")
    content.update(pid, body="Только текст")  # остальное не меняется
    assert content.get(pid)["plan_date"] == "2026-04-21" and content.get(pid)["photos"] == ["b.jpg", "c.jpg"]
    content.update(pid, plan_date=None)
    assert content.get(pid)["plan_date"] is None
    conn.close()


def test_validation_on_create_and_update(tmp_path):
    conn, content = service(tmp_path)
    with pytest.raises(ValueError, match="тип"):
        content.create("ads")
    with pytest.raises(ValueError, match="ГГГГ-ММ-ДД"):
        content.create("sales", "20.04.2026")
    with pytest.raises(ValueError, match="не найдена"):
        content.create("sales", plant_ids=[404])
    with pytest.raises(ValueError, match="Не больше 3 фото"):
        content.create("sales", photos=["1", "2", "3", "4"])
    with pytest.raises(ValueError, match="длиннее"):
        content.create("personal", body="я" * 4001)
    pid = content.create("personal")
    with pytest.raises(ValueError, match="длиннее"):
        content.update(pid, body="я" * 4001)
    with pytest.raises(ValueError, match="не найдена"):
        content.get(999)
    assert conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0] == 1
    conn.close()


def test_approve_rules_and_editing_lock(tmp_path):
    conn, content = service(tmp_path)
    pid = content.create("sales", plant_ids=[1])
    with pytest.raises(ValueError, match="пуст"):
        content.approve(pid)
    content.update(pid, body="Текст")
    with pytest.raises(ValueError, match="хотя бы одно фото"):
        content.approve(pid)
    content.update(pid, photos=["a.jpg"])
    content.approve(pid)
    post = content.get(pid)
    assert post["status"] == "approved" and post["approved_at"]
    with pytest.raises(ValueError, match="только черновик"):
        content.update(pid, body="Правка после утверждения")
    with pytest.raises(ValueError, match="только черновик"):
        content.approve(pid)
    content.reopen(pid)
    assert content.get(pid)["status"] == "draft" and content.get(pid)["approved_at"] is None
    with pytest.raises(ValueError, match="только утверждённую"):
        content.reopen(pid)
    conn.close()


def test_lost_position_blocks_approval_and_personal_needs_no_photo(tmp_path):
    conn, content = service(tmp_path)
    pid = content.create("useful", plant_ids=[1], body="Совет")
    conn.execute("UPDATE plants SET status='утрачена' WHERE id=1"); conn.commit()
    with pytest.raises(ValueError, match="утраченная"):
        content.approve(pid)
    personal = content.create("personal", body="Сушу мяту")
    content.approve(personal)
    assert content.get(personal)["status"] == "approved"
    empty_sales = content.create("sales", body="Текст", photos=["a.jpg"])
    with pytest.raises(ValueError, match="без позиций"):
        content.approve(empty_sales)
    conn.close()


def test_list_filter_archive_and_delete(tmp_path):
    conn, content = service(tmp_path)
    a = content.create("personal", "2026-05-04", body="a")
    b = content.create("personal", "2026-05-05", body="b")
    c = content.create("personal", None, body="c")
    d = content.create("personal", "2026-05-06", body="d")
    content.approve(b); content.archive(d)
    assert [p["id"] for p in content.list_posts()] == [a, b, c]  # без даты — в конце, архив скрыт
    assert [p["id"] for p in content.list_posts(status="approved")] == [b]
    assert [p["id"] for p in content.list_posts(status="archived")] == [d]
    assert [p["id"] for p in content.list_posts(date_from="2026-05-05", date_to="2026-05-05")] == [b]
    assert len(content.list_posts(include_archived=True)) == 4
    with pytest.raises(ValueError, match="только черновик"):
        content.delete_draft(b)
    content.delete_draft(a)
    assert [p["id"] for p in content.list_posts(status="draft")] == [c]
    assert conn.execute("SELECT COUNT(*) FROM post_photos").fetchone()[0] == 0
    conn.close()


def test_archived_position_and_missing_verified_passport_block_approval(tmp_path):
    conn, content = service(tmp_path)
    useful = content.create("useful", plant_ids=[1], body="Совет")
    with pytest.raises(ValueError, match="проверенный паспорт"):
        content.approve(useful)
    species = conn.execute("INSERT INTO species(name,passport_verified) VALUES('Пион',1)").lastrowid
    conn.execute("UPDATE plants SET species_id=? WHERE id=1", (species,))
    conn.commit()
    content.approve(useful)
    sale = content.create("sales", plant_ids=[1], photos=["a.jpg"], body="Продажа")
    conn.execute("UPDATE plants SET is_archived=1 WHERE id=1")
    conn.commit()
    with pytest.raises(ValueError, match="архивная"):
        content.approve(sale)
    conn.close()
