"""Telegram в разделе «Контент»: настройки, автоматическая отправка, ручной режим."""
import os
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("LOCALAPPDATA", tempfile.mkdtemp(prefix="gnm_ui_"))

import pytest
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QMessageBox

import main
from tests.helpers import wait_for_delivery
from garden_nursery_manager.services.platform_settings import TELEGRAM_TOKEN, load_telegram_settings
from garden_nursery_manager.services.publisher import PublishError, PublishResult
from garden_nursery_manager.services.secret_store import MemorySecretStore
from garden_nursery_manager.ui.pages import content_page
from garden_nursery_manager.ui.pages.content_page import TelegramSettingsDialog

TOKEN = "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"


class FakeTelegram:
    outcomes: list = []
    calls: list = []
    created: list = []

    def __init__(self, token, chat, session=None, api_base="", proxy=""):
        FakeTelegram.created.append((token, chat, api_base, proxy))
        self.token, self.chat = token, chat

    def publish(self, text, photos, guid):
        FakeTelegram.calls.append((text, photos, guid))
        outcome = FakeTelegram.outcomes.pop(0) if FakeTelegram.outcomes else PublishResult("15", "https://t.me/garden_channel/15")
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def check(self):
        return {"bot": "garden_bot", "chat": "Сад Оксаны"}


@pytest.fixture
def window(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(main, "DB", tmp_path / "data" / "nursery.sqlite3")
    messages = []
    for name in ("information", "warning"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *a, _n=name, **k: messages.append((_n, a[1], a[2])) or QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
    monkeypatch.setattr(content_page, "TelegramPublisher", FakeTelegram)
    FakeTelegram.outcomes, FakeTelegram.calls, FakeTelegram.created = [], [], []
    w = main.Main()
    w.messages = messages
    w.pages["Контент"].secrets = MemorySecretStore()
    yield w
    w.close()


def approved_post(window, body="Всем привет!"):
    page = window.pages["Контент"]
    post_id = page.content.create("personal", "2026-12-15", body=body, topic="Сад")
    page.content.approve(post_id)
    page.refresh()
    page.posts_table.selectRow(next(i for i, r in enumerate(page.posts_model.rows) if r["id"] == post_id))
    return page, post_id


def select_platform(page, platform):
    page.deliveries_table.selectRow([r["platform"] for r in page.deliveries_model.rows].index(platform))


def configure(window, page):
    dialog = TelegramSettingsDialog(window.db.c, page.secrets)
    dialog.chat.setText("garden_channel")
    dialog.proxy.setText("socks5://127.0.0.1:1080")
    dialog.token.setText(TOKEN)
    dialog.save()


def test_settings_dialog_saves_channel_proxy_and_keeps_token_out_of_the_database(window):
    page = window.pages["Контент"]
    dialog = TelegramSettingsDialog(window.db.c, page.secrets)
    assert dialog.chat.text() == "" and dialog.api_base.text() == "https://api.telegram.org" and "не задан" in dialog.token_state.text()
    dialog.check()
    assert "введите токен" in window.messages[-1][2]
    dialog.chat.setText("garden_channel")
    dialog.token.setText(TOKEN)
    dialog.check()
    assert window.messages[-1][0] == "information" and "@garden_bot" in window.messages[-1][2] and "Сад Оксаны" in window.messages[-1][2]
    dialog.proxy.setText("ftp://x")
    dialog.save()
    assert "socks5" in window.messages[-1][2] and page.secrets.get(TELEGRAM_TOKEN) is None
    dialog.proxy.setText("socks5://127.0.0.1:1080")
    dialog.save()
    assert load_telegram_settings(window.db.c) == {"chat": "@garden_channel", "api_base": "https://api.telegram.org", "proxy": "socks5://127.0.0.1:1080"}
    assert page.secrets.get(TELEGRAM_TOKEN) == TOKEN
    assert window.db.c.execute("SELECT COUNT(*) FROM settings WHERE value LIKE '%AAHdq%'").fetchone()[0] == 0
    again = TelegramSettingsDialog(window.db.c, page.secrets)
    assert "сохранён" in again.token_state.text()
    again.delete_token()
    assert page.secrets.get(TELEGRAM_TOKEN) is None
    again.chat.setText("не канал!")
    again.save()
    assert "Канал укажите" in window.messages[-1][2]


def test_telegram_is_automatic_only_when_token_and_channel_are_set(window):
    page, post_id = approved_post(window)
    assert next(r for r in page.deliveries_model.rows if r["platform"] == "telegram")["mode_label"] == "вручную"
    page.secrets.set(TELEGRAM_TOKEN, TOKEN)
    page.refresh_deliveries()
    assert next(r for r in page.deliveries_model.rows if r["platform"] == "telegram")["mode_label"] == "вручную"  # канал ещё не задан
    configure(window, page)
    page.refresh_deliveries()
    assert next(r for r in page.deliveries_model.rows if r["platform"] == "telegram")["mode_label"] == "автоматически"


def test_automatic_publication_to_telegram_and_no_double_send(window):
    page, post_id = approved_post(window, "Продажа мяты")
    configure(window, page)
    select_platform(page, "telegram")
    page.publish_selected()
    wait_for_delivery(page)
    assert FakeTelegram.created[-1] == (TOKEN, "@garden_channel", "https://api.telegram.org", "socks5://127.0.0.1:1080")
    assert FakeTelegram.calls[0][0] == "Продажа мяты"
    row = next(r for r in page.deliveries_model.rows if r["platform"] == "telegram")
    assert (row["status_label"], row["detail"]) == ("Опубликовано", "https://t.me/garden_channel/15")
    assert "Telegram" in page.posts_model.rows[0]["status_label"]
    select_platform(page, "telegram")
    page.publish_selected()
    wait_for_delivery(page)
    assert len(FakeTelegram.calls) == 1 and "Уже опубликовано" in window.messages[-1][2]


def test_unknown_telegram_result_is_not_retried_without_confirmation_and_error_hides_token(window):
    page, post_id = approved_post(window)
    configure(window, page)
    FakeTelegram.outcomes = [PublishError("Связь оборвалась во время отправки", unknown=True)]
    select_platform(page, "telegram")
    page.publish_selected()
    wait_for_delivery(page)
    row = next(r for r in page.deliveries_model.rows if r["platform"] == "telegram")
    assert row["status_label"] == "Результат неизвестен"
    assert TOKEN not in str(window.db.c.execute("SELECT * FROM post_deliveries").fetchall()[0][:])
    service = page._delivery_service()
    with pytest.raises(ValueError, match="неизвестен"):
        service.publish(post_id, "telegram")


def test_publish_everywhere_runs_vk_and_telegram_independently(window):
    from garden_nursery_manager.services.platform_settings import VK_TOKEN

    class FakeVk:
        def __init__(self, token, group_id, session=None, api_base=""):
            pass

        def publish(self, text, photos, guid):
            raise PublishError("нет прав wall")

    content_page.VkPublisher = FakeVk
    try:
        page, post_id = approved_post(window)
        configure(window, page)
        page.secrets.set(VK_TOKEN, "vk-token")
        page.publish_everywhere()
        wait_for_delivery(page)
        text = window.messages[-1][2]
        assert "Telegram: опубликовано" in text and "VK: ошибка — нет прав wall" in text
        assert len(FakeTelegram.calls) == 1
    finally:
        from garden_nursery_manager.services.vk_publisher import VkPublisher
        content_page.VkPublisher = VkPublisher


def test_manual_preparation_opens_the_channel_page(window, monkeypatch):
    page, _ = approved_post(window, "Текст")
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", staticmethod(lambda url: opened.append(url.toString()) or True))
    select_platform(page, "telegram")
    page.prepare_manual()
    assert not any("t.me" in u for u in opened)  # канал ещё не задан
    configure(window, page)
    select_platform(page, "telegram")
    page.prepare_manual()
    assert "https://t.me/garden_channel" in opened
