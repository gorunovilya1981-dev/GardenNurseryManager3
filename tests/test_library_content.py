from pathlib import Path

import pytest

from tests.helpers import full_database
from garden_nursery_manager.services.plant_library import Library
from garden_nursery_manager.services.library_content import history, create_draft
from garden_nursery_manager.services.content_service import ContentService


@pytest.fixture
def lib(tmp_path):
    db = full_database(tmp_path)
    sid = db.execute("INSERT INTO species(name) VALUES('Пион Alba')").lastrowid
    db.execute("UPDATE plants SET species_id=?,status='в наличии' WHERE id=1", (sid,))
    db.commit()
    for part in ["Фото", "Видео", "Тексты"]:
        (tmp_path / "01_Растения/Пион/Alba" / part).mkdir(parents=True)
    (tmp_path / "Реестр.csv").write_text("Растение;Путь\nПион Alba;01_Растения/Пион/Alba\n", encoding="utf8")
    library = Library(db)
    library.connect(tmp_path)
    yield library, sid
    db.close()


def test_draft_copy_and_history(lib, tmp_path):
    library, sid = lib
    photo = library.folder(sid) / "Фото/1.jpg"
    photo.write_bytes(b"photo")
    pid = create_draft(library.db, tmp_path / "copies", "sales", None, [1], [photo], "Текст", "Тема")
    post = ContentService(library.db).get(pid)
    assert post["status"] == "draft" and post["plant_ids"] == [1]
    photo.unlink()
    assert Path(post["photos"][0]).read_bytes() == b"photo"
    assert [r["id"] for r in history(library.db, sid)] == [pid]
    with pytest.raises(ValueError):
        create_draft(library.db, tmp_path / "copies", "sales", None, [1], [], "x"*4001, "")


def test_filters_and_prompt(lib):
    from garden_nursery_manager.services.library_content import overview, scan, assistant_prompt
    library, sid = lib
    folder = library.folder(sid)
    (folder / "Тексты/Наблюдения.txt").write_text("Секрет", encoding="utf8")
    (folder / "Тексты/Описание.txt").write_text("  ", encoding="utf8")
    row = next(r for r in overview(library.db) if r["id"] == sid)
    scan(library, row)
    assert "В наличии без фото" in row["filters"] and "Без описания" in row["filters"]
    prompt = assistant_prompt(library.db, sid, 1, "Пост для MAX")
    assert "Секрет" not in prompt and "MAX" in prompt and "200 ₽" in prompt
    with pytest.raises(ValueError):
        assistant_prompt(library.db, sid, 1, "Памятка покупателю")
    with pytest.raises(ValueError):
        assistant_prompt(library.db, sid, 1, "Сократить текст")


def test_card_to_editor(lib, tmp_path, qapp, monkeypatch):
    from garden_nursery_manager.ui.pages.content_page import ContentPage, NewDraftDialog
    from garden_nursery_manager.ui.widgets.plant_library import PlantCard
    from garden_nursery_manager.ui.widgets.library_content import CardContent, Assistant
    from garden_nursery_manager.services.passport_service import save_passport
    from PySide6.QtWidgets import QInputDialog

    library, sid = lib
    page = ContentPage(library.db, tmp_path / "copies")
    old = page.content.create("personal", topic="В саду")
    page.show_library_post(old)
    page.body.setPlainText("Мои правки")
    card = PlantCard(library, sid)
    bridge = CardContent(card, page, 1)
    assert bridge.position.currentData() == 1
    save_passport(library.db, sid, {"aroma_taste": "Нежный", "usage": "Срезка"}, True)
    bridge.refresh()
    assert "Срезка" in bridge.info.toPlainText()
    assistant = Assistant(bridge)
    assistant.prepare()
    assert "Срезка" in assistant.prompt.toPlainText()
    assistant.answer.setPlainText("Проверенный ответ")
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Описание", True))
    assistant.store()
    assert card.editor.toPlainText() == "Проверенный ответ"
    monkeypatch.setattr(NewDraftDialog, "exec", lambda self: 1)
    bridge.draft(response="Текст поста")
    assert page.content.get(old)["body"] == "Мои правки"
    page.show_library_post(bridge.post_id)
    assert page.editor_plants == [1]
    assert page.body.toPlainText() == "Текст поста"
    bridge.refresh()
    assert bridge.posts.rowCount() == 1
    bridge.posts.selectRow(0)
    original = bridge.post_id
    bridge.clone()
    assert bridge.post_id != original
    assert page.content.get(bridge.post_id)["body"] == "Текст поста"
    page.close()


def test_dashboard(lib, qapp):
    from garden_nursery_manager.ui.pages.content_page import ContentPage
    from garden_nursery_manager.services.passport_service import save_passport
    library, sid = lib
    folder = library.folder(sid)
    (folder / "Фото/1.jpg").write_bytes(b"photo")
    (folder / "Тексты/Описание.txt").write_text("Описание", encoding="utf8")
    library.settings.set(f"library_main:{sid}", "1.jpg")
    save_passport(library.db, sid, {"aroma_taste": "Нежный", "usage": "Срезка"}, True)
    page = ContentPage(library.db, library.root / "copies")
    tab = page.library_page
    tab.refresh()
    tab.batch()
    tab.filters.setCurrentText("Готовы к публикации")
    assert tab.grid.rowCount() == 1
    tab.search.setText("Мята")
    assert tab.grid.rowCount() == 0
    tab.search.clear()
    library.db.execute("UPDATE plants SET qty_reserved=qty WHERE id=1")
    tab.refresh()
    tab.batch()
    assert tab.grid.rowCount() == 0
    page.close()


def test_publications_count_sent_only(lib):
    from garden_nursery_manager.services.library_content import overview, scan
    library, sid = lib
    db = library.db
    pid = ContentService(db).create("sales", plant_ids=[1], body="Черновик")
    def report():
        row = next(r for r in overview(db) if r["id"] == sid)
        scan(library, row)
        return row
    assert "Без публикаций" in report()["filters"]
    db.executemany("INSERT INTO post_deliveries(post_id,platform,status,mode,guid) VALUES(?,?,'published','manual',?)",
                   [(pid, "telegram", "one"), (pid, "max", "two")])
    assert report()["posts"] == 1
    assert "Без публикаций" not in report()["filters"]
    assert set(history(db, sid)[0]["channels"].split(",")) == {"telegram", "max"}


def test_modal_navigation(lib, tmp_path, qapp, monkeypatch):
    from PySide6.QtWidgets import QDialog
    from garden_nursery_manager.ui.pages.content_page import ContentPage, NewDraftDialog
    from garden_nursery_manager.ui.widgets.plant_library import open_card, PlantCard
    library, sid = lib
    page = ContentPage(library.db, tmp_path / "post_photos")
    page.tabs.setCurrentIndex(2)
    photo = library.folder(sid) / "Фото/1.jpg"
    photo.write_bytes(b"fixture")
    def run(card):
        card.photos.item(0).setSelected(True)
        card.refresh()
        from PySide6.QtWidgets import QPushButton
        next(b for b in card.findChildren(QPushButton) if b.text()=="Создать публикацию").click()
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(PlantCard, "exec", run)
    monkeypatch.setattr(NewDraftDialog, "exec", lambda self: 1)
    open_card(page, library.db, sid, page, 1)
    assert page.tabs.currentIndex() == 0
    assert page.editor_plants == [1]
    assert len(page.editor_photos) == 1
    assert page.body.toPlainText() == ""
    page.close()


def test_no_leftover_after_failure(lib, tmp_path):
    library, sid = lib
    photo = library.folder(sid) / "Фото/1.jpg"
    photo.write_bytes(b"test")
    dest = tmp_path / "copies"
    with pytest.raises(ValueError):
        create_draft(library.db, dest, "sales", None, [1], [photo, tmp_path / "missing.jpg"], "", "")
    assert not list(dest.iterdir())
    assert not history(library.db, sid)


def test_form_visible_and_empty_prompt_disabled(lib, qapp):
    from PySide6.QtWidgets import QPushButton
    from garden_nursery_manager.ui.pages.content_page import ContentPage
    from garden_nursery_manager.ui.widgets.plant_library import PlantCard
    from garden_nursery_manager.ui.widgets.library_content import CardContent, Assistant

    library, sid = lib
    library.db.execute("UPDATE plants SET name=? WHERE id=1", ("Длинное название " * 8,))
    page = ContentPage(library.db, library.root / "copies")
    card = PlantCard(library, sid)
    bridge = CardContent(card, page, 1)
    assert bridge.position.currentText().startswith("корень")
    assistant = Assistant(bridge)
    copy = next(b for b in assistant.findChildren(QPushButton) if b.text() == "Скопировать запрос")
    assert not copy.isEnabled()
    assistant.prepare()
    assert copy.isEnabled()
    assistant.task.setCurrentIndex(1)
    assert not copy.isEnabled()
    assistant.reject()
    card.reject()
    page.close()
