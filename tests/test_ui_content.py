"""Раздел «Контент»: черновик от выбора позиции до утверждения, календарь, паспорта, настройки."""
import os
import tempfile
from datetime import date

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("LOCALAPPDATA", tempfile.mkdtemp(prefix="gnm_ui_"))

import pytest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

import main
from garden_nursery_manager.services.passport_service import save_passport
from garden_nursery_manager.ui.pages import content_page
from garden_nursery_manager.ui.pages.content_page import PassportDialog, TextSettingsDialog

PLANT = ("", "Мята Мама", "", "", "Мята", "", "", "р9", 5, 50.0, 650.0, "", "")


@pytest.fixture
def window(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(main, "DB", tmp_path / "data" / "nursery.sqlite3")
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
    w = main.Main()
    yield w
    w.close()


def position(window, verified=True, status="в наличии"):
    window.db.save(PLANT, status=status, species="Мята Мама")
    plant = window.db.plants()[0]
    if verified:
        save_passport(window.db.c, plant["species_id"], {"aroma_taste": "сладкий мятный вкус", "usage": "для чая"}, True)
    return plant["id"]


def select(page, post_id):
    page.refresh()
    row = next(i for i, r in enumerate(page.posts_model.rows) if r["id"] == post_id)
    page.posts_table.selectRow(row)
    assert page.current_id == post_id


def test_content_page_is_in_navigation_with_three_tabs(window):
    window.navigate("Контент")
    page = window.pages["Контент"]
    assert window.stack.currentWidget() is page
    assert [page.tabs.tabText(i) for i in range(3)] == ["Черновики", "Календарь недели", "Паспорта сортов"]


def test_sales_draft_flow_from_prompt_to_approval(window, tmp_path, monkeypatch):
    page = window.pages["Контент"]
    plant_id = position(window)
    post_id = page.content.create("sales", date.today().isoformat(), [plant_id])
    select(page, post_id)
    assert "Мята Мама" in page.plants_label.text()
    photo = tmp_path / "mint.jpg"
    photo.write_bytes(b"jpg")
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", staticmethod(lambda *a, **k: ([str(photo)], "")))
    page.add_photos()
    assert page.photos_list.count() == 1 and len(list(main.PHOTOS.glob("*mint.jpg"))) == 1
    page.copy_prompt()
    prompt = QApplication.clipboard().text()
    assert "Позиция: Мята Мама" in prompt and "Цена: 650 ₽ за штуку." in prompt and "сладкий мятный вкус" in prompt
    QApplication.clipboard().setText("Всем привет! Мята Мама в наличии 😊")
    page.paste_response()
    assert page.body.toPlainText().startswith("Всем привет!")
    page.approve()
    post = page.content.get(post_id)
    assert post["status"] == "approved" and post["body"].startswith("Всем привет!") and len(post["photos"]) == 1
    assert page.body.isReadOnly() and not page.buttons["save"].isEnabled() and page.buttons["reopen"].isEnabled()
    page.reopen()
    assert page.content.get(post_id)["status"] == "draft" and not page.body.isReadOnly()


def test_prompt_refuses_lost_position_and_personal_without_topic(window, monkeypatch):
    page = window.pages["Контент"]
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: warnings.append(a[2])))
    plant_id = position(window, status="утрачена")
    QApplication.clipboard().setText("не менять")
    select(page, page.content.create("sales", None, [plant_id]))
    page.copy_prompt()
    select(page, page.content.create("personal"))
    page.copy_prompt()
    assert len(warnings) == 2 and "утрачена" in warnings[0] and "опишите" in warnings[1]
    assert QApplication.clipboard().text() == "не менять"


def test_approve_is_blocked_without_photo_for_sales(window, monkeypatch):
    page = window.pages["Контент"]
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: warnings.append(a[2])))
    post_id = page.content.create("sales", None, [position(window)], body="Текст")
    select(page, post_id)
    page.approve()
    assert warnings and "фото" in warnings[0] and page.content.get(post_id)["status"] == "draft"


def test_switching_posts_autosaves_unsaved_text(window):
    page = window.pages["Контент"]
    first = page.content.create("personal", "2026-12-14", topic="Сад")
    second = page.content.create("personal", "2026-12-15", topic="Окно")
    select(page, first)
    page.body.setPlainText("Несохранённый текст первого")
    select(page, second)
    assert page.content.get(first)["body"] == "Несохранённый текст первого"
    assert page.body.toPlainText() == ""


def test_new_draft_dialog_creates_post_for_chosen_day(window, monkeypatch):
    page = window.pages["Контент"]
    monkeypatch.setattr(content_page.NewDraftDialog, "exec", lambda self: True)
    monkeypatch.setattr(content_page.NewDraftDialog, "values", lambda self: ("personal", "2026-12-16", "Сушу мяту"))
    page.new_draft()
    post = page.content.list_posts()[0]
    assert (post["kind"], post["plan_date"], post["topic"]) == ("personal", "2026-12-16", "Сушу мяту")
    assert page.current_id == post["id"] and page.topic.text() == "Сушу мяту"


def test_calendar_tab_lists_posts_and_warnings(window):
    page = window.pages["Контент"]
    page.week_day = date(2026, 12, 16)
    page.content.create("sales", "2026-12-14", body="Продажа мяты")
    page.content.create("personal", "2026-12-18", topic="Окно")
    page.refresh_calendar()
    rows = page.days_model.rows
    assert rows[0]["day_label"] == "Пн 14.12" and "Продажная (черновик): Продажа мяты" in rows[0]["posts_label"]
    assert "Личная" in rows[4]["posts_label"] and rows[1]["posts_label"] == ""
    assert page.week_summary.text() == "Запланировано 2 из 3"
    assert "Не хватает публикаций «полезная»" in page.week_warnings.text()
    page.shift_week(7)
    assert page.week_label.text().startswith("Неделя 21.12")
    page.shift_week(0)
    assert page.week_day == date.today()


def test_passports_tab_and_dialog(window):
    page = window.pages["Контент"]
    position(window, verified=False)
    page.refresh()
    row = page.passports_model.rows[0]
    assert (row["name"], row["verified_label"], row["filled_label"]) == ("Мята Мама", "—", "0 из 6")
    dialog = PassportDialog(window.db.c, row["id"])
    dialog.edits["aroma_taste"].setPlainText("сладкий вкус")
    dialog.verified.setChecked(True)
    dialog.save()  # применение не заполнено: паспорт не сохраняется как проверенный
    assert window.db.c.execute("SELECT passport_verified FROM species").fetchone()[0] == 0
    dialog.edits["usage"].setPlainText("для чая")
    dialog.save()
    page.refresh_passports()
    assert page.passports_model.rows[0]["verified_label"] == "✓" and page.passports_model.rows[0]["filled_label"] == "2 из 6"
    page.passports_table.selectRow(0)
    page.toggle_priority()
    assert page.passports_model.rows[0]["priority_label"] == "★"
    page.passport_search.setText("несуществующее")
    assert page.passports_model.rows == []


def test_text_settings_dialog_is_used_by_the_prompt(window):
    page = window.pages["Контент"]
    dialog = TextSettingsDialog(window.db.c)
    dialog.contact.setText("@mine")
    dialog.style.setPlainText("Мой стиль")
    dialog.save()
    select(page, page.content.create("sales", None, [position(window)]))
    page.copy_prompt()
    prompt = QApplication.clipboard().text()
    assert "@mine" in prompt and "Мой стиль" in prompt
