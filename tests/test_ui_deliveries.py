"""Панель «Отправка на площадки» и настройки VK в разделе «Контент»."""


import pytest
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox

import main
from tests.helpers import isolate_main_data, wait_for_delivery
from garden_nursery_manager.services.platform_settings import VK_TOKEN, load_vk_settings
from garden_nursery_manager.services.publisher import PublishError, PublishResult
from garden_nursery_manager.services.secret_store import MemorySecretStore
from garden_nursery_manager.ui.pages import content_page
from garden_nursery_manager.ui.pages.content_page import VkSettingsDialog


class FakeVk:
    outcomes: list = []
    calls: list = []

    def __init__(self, token, group_id, session=None, api_base=""):
        self.token, self.group_id = token, group_id

    def publish(self, text, photos, guid):
        FakeVk.calls.append((self.token, self.group_id, text, photos, guid))
        outcome = FakeVk.outcomes.pop(0) if FakeVk.outcomes else PublishResult("9", f"https://vk.ru/wall-{self.group_id}_9")
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def check(self):
        return {"user": "Оксана Г", "group": "Сад Оксаны"}


@pytest.fixture
def window(tmp_path, monkeypatch, qapp):
    isolate_main_data(main, tmp_path, monkeypatch)
    messages = []
    for name in ("information", "warning"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *a, _n=name, **k: messages.append((_n, a[1], a[2])) or QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
    monkeypatch.setattr(content_page, "VkPublisher", FakeVk)
    FakeVk.outcomes, FakeVk.calls = [], []
    w = main.Main()
    w.messages = messages
    w.pages["Контент"].secrets = MemorySecretStore()
    yield w
    from tests.helpers import dispose_window
    dispose_window(w, qapp)


def approved_post(window, body="Всем привет!"):
    page = window.pages["Контент"]
    post_id = page.content.create("personal", "2026-12-15", body=body, topic="Сад")
    page.content.approve(post_id)
    page.refresh()
    page.posts_table.selectRow(next(i for i, r in enumerate(page.posts_model.rows) if r["id"] == post_id))
    return page, post_id


def select_platform(page, platform):
    page.deliveries_table.selectRow([r["platform"] for r in page.deliveries_model.rows].index(platform))


def test_panel_is_disabled_for_drafts_and_lists_three_platforms_for_approved(window):
    page = window.pages["Контент"]
    draft = page.content.create("personal", body="x", topic="t")
    page.refresh()
    page.posts_table.selectRow(0)
    assert page.current_id == draft and not any(b.isEnabled() for b in page.delivery_buttons.values()) and page.deliveries_model.rows == []
    page, post_id = approved_post(window)
    assert all(b.isEnabled() for b in page.delivery_buttons.values())
    rows = {r["platform"]: r for r in page.deliveries_model.rows}
    assert [r["platform_label"] for r in rows.values()] == ["VK", "Telegram", "Max"]
    assert {r["status_label"] for r in rows.values()} == {"не отправлено"} and rows["vk"]["mode_label"] == "вручную"


def test_manual_flow_copies_text_opens_folder_and_records_url(window, monkeypatch):
    page, post_id = approved_post(window, "Текст для ручной публикации")
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", staticmethod(lambda url: opened.append(url.toString()) or True))
    select_platform(page, "telegram")
    page.prepare_manual()
    assert QApplication.clipboard().text() == "Текст для ручной публикации" and len(opened) == 1
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("https://t.me/c/1/5", True)))
    page.mark_published()
    row = next(r for r in page.deliveries_model.rows if r["platform"] == "telegram")
    assert (row["status_label"], row["mode_label"], row["detail"]) == ("Опубликовано", "вручную", "https://t.me/c/1/5")
    assert "Telegram" in page.posts_model.rows[0]["status_label"]
    select_platform(page, "vk")
    page.prepare_manual()
    assert any("vk.ru/club163525039" in u for u in opened)
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("", False)))
    page.mark_published()
    assert next(r for r in page.deliveries_model.rows if r["platform"] == "vk")["status_label"] == "не отправлено"


def test_manual_mark_rejects_bad_link(window, monkeypatch):
    page, _ = approved_post(window)
    select_platform(page, "max")
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("max.ru/1", True)))
    page.mark_published()
    assert window.messages[-1][0] == "warning" and "http" in window.messages[-1][2]
    assert next(r for r in page.deliveries_model.rows if r["platform"] == "max")["status_label"] == "не отправлено"


def test_api_publish_to_vk_with_token_and_no_double_send(window):
    page, post_id = approved_post(window, "Продажа мяты")
    select_platform(page, "vk")
    page.publish_selected()
    wait_for_delivery(page)
    assert "не настроена" in window.messages[-1][2] and not FakeVk.calls
    page.secrets.set(VK_TOKEN, "tok")
    page.refresh_deliveries()
    row = next(r for r in page.deliveries_model.rows if r["platform"] == "vk")
    assert row["mode_label"] == "автоматически"
    select_platform(page, "vk")
    page.publish_selected()
    wait_for_delivery(page)
    assert FakeVk.calls[0][:3] == ("tok", "163525039", "Продажа мяты")
    row = next(r for r in page.deliveries_model.rows if r["platform"] == "vk")
    assert (row["status_label"], row["detail"]) == ("Опубликовано", "https://vk.ru/wall-163525039_9")
    assert window.messages[-1][0] == "information" and "опубликовано" in window.messages[-1][2]
    select_platform(page, "vk")
    page.publish_selected()
    wait_for_delivery(page)
    assert len(FakeVk.calls) == 1 and "Уже опубликовано" in window.messages[-1][2]
    assert "VK" in page.posts_model.rows[0]["status_label"]


def test_failure_is_shown_and_unknown_result_needs_a_second_confirmation(window):
    page, post_id = approved_post(window)
    page.secrets.set(VK_TOKEN, "tok")
    page.refresh_deliveries()
    FakeVk.outcomes = [PublishError("нет прав wall"), PublishError("связь оборвалась", unknown=True)]
    select_platform(page, "vk")
    page.publish_selected()
    wait_for_delivery(page)
    assert window.messages[-1][0] == "warning" and "нет прав wall" in window.messages[-1][2]
    assert next(r for r in page.deliveries_model.rows if r["platform"] == "vk")["status_label"] == "Ошибка"
    select_platform(page, "vk")
    page.publish_selected()
    wait_for_delivery(page)
    row = next(r for r in page.deliveries_model.rows if r["platform"] == "vk")
    assert row["status_label"] == "Результат неизвестен" and "оборвалась" in row["detail"]
    select_platform(page, "vk")
    page.publish_selected()  # вопрос о повторе подтверждён: уходит с тем же guid
    wait_for_delivery(page)
    assert FakeVk.calls[2][4] == FakeVk.calls[1][4] == FakeVk.calls[0][4]
    assert next(r for r in page.deliveries_model.rows if r["platform"] == "vk")["status_label"] == "Опубликовано"


def test_publish_everywhere_reports_only_configured_platforms(window):
    page, post_id = approved_post(window)
    page.publish_everywhere()
    wait_for_delivery(page)
    assert "не настроена ни для одной" in window.messages[-1][2]
    page.secrets.set(VK_TOKEN, "tok")
    page.publish_everywhere()
    wait_for_delivery(page)
    assert "VK: опубликовано" in window.messages[-1][2] and "Подготовить вручную" in window.messages[-1][2]
    page.publish_everywhere()
    wait_for_delivery(page)
    assert "пропущено" in window.messages[-1][2] and len(FakeVk.calls) == 1


def test_reopen_is_refused_after_publication(window, monkeypatch):
    page, post_id = approved_post(window)
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("", True)))
    select_platform(page, "max")
    page.mark_published()
    page.reopen()
    assert "уже отправлена" in window.messages[-1][2] and page.content.get(post_id)["status"] == "approved"


def test_slow_publication_runs_in_background_and_disables_repeat(window, monkeypatch):
    from threading import Event
    started, release = Event(), Event()
    original = FakeVk.publish

    def slow_publish(publisher, text, photos, guid):
        started.set()
        assert release.wait(5)
        return original(publisher, text, photos, guid)

    monkeypatch.setattr(FakeVk, "publish", slow_publish)
    page, post_id = approved_post(window)
    page.secrets.set(VK_TOKEN, "tok")
    page.refresh_deliveries()
    select_platform(page, "vk")
    page.publish_selected()
    try:
        assert page.delivery_in_progress and started.wait(5)
        assert not any(button.isEnabled() for button in page.delivery_buttons.values())
        page.publish_selected()
        window.navigate("Склад")
        QApplication.processEvents()
        assert page.delivery_in_progress
        assert not window.close()
    finally:
        release.set()
        wait_for_delivery(page)
    assert len(FakeVk.calls) == 1
    assert "опубликовано" in window.messages[-1][2]


def test_vk_settings_dialog_saves_group_and_token_and_checks_connection(window):
    page = window.pages["Контент"]
    dialog = VkSettingsDialog(window.db.c, page.secrets)
    assert dialog.group.text() == "163525039" and "не задан" in dialog.token_state.text()
    dialog.check()
    assert window.messages[-1][0] == "warning" and "введите токен" in window.messages[-1][2]
    dialog.group.setText("12345")
    dialog.token.setText("secret")
    dialog.check()
    assert window.messages[-1][0] == "information" and "Оксана Г" in window.messages[-1][2] and "Сад Оксаны" in window.messages[-1][2]
    dialog.save()
    assert load_vk_settings(window.db.c)["group_id"] == "12345" and page.secrets.get(VK_TOKEN) == "secret"
    assert window.db.c.execute("SELECT COUNT(*) FROM settings WHERE value LIKE '%secret%'").fetchone()[0] == 0
    again = VkSettingsDialog(window.db.c, page.secrets)
    assert "сохранён" in again.token_state.text() and again.token.text() == ""
    again.delete_token()
    assert page.secrets.get(VK_TOKEN) is None
    again.group.setText("club1")
    again.save()
    assert "число" in window.messages[-1][2]


def test_manual_preparation_copies_selected_platform_version(window, monkeypatch):
    page=window.pages["Контент"]
    post_id=page.content.create("personal", body="Общий")
    page.content.update(post_id, versions={"telegram":"Только Telegram"})
    page.content.approve(post_id)
    page.refresh()
    page.posts_table.selectRow(0)
    monkeypatch.setattr(QDesktopServices, "openUrl", staticmethod(lambda *a: True))
    select_platform(page, "telegram")
    page.prepare_manual()
    assert QApplication.clipboard().text() == "Только Telegram"
    select_platform(page, "max")
    page.prepare_manual()
    assert QApplication.clipboard().text() == "Общий"
