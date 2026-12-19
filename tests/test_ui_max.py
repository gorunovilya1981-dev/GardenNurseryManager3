"""Max в разделе «Контент»: настройки, поиск канала, автоматическая отправка."""
import os
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("LOCALAPPDATA", tempfile.mkdtemp(prefix="gnm_ui_"))

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

import main
from tests.helpers import wait_for_delivery
from garden_nursery_manager.services.platform_settings import MAX_TOKEN, load_max_settings
from garden_nursery_manager.services.publisher import PublishError, PublishResult
from garden_nursery_manager.services.secret_store import MemorySecretStore
from garden_nursery_manager.ui.pages import content_page
from garden_nursery_manager.ui.pages.content_page import ChannelFinderDialog, MaxSettingsDialog


class FakeMax:
    outcomes: list = []
    calls: list = []
    created: list = []

    def __init__(self, token, chat_id, session=None, api_base="", ca_bundle="", sleep=None):
        FakeMax.created.append((token, chat_id, api_base, ca_bundle))

    def publish(self, text, photos, guid):
        FakeMax.calls.append((text, photos, guid))
        outcome = FakeMax.outcomes.pop(0) if FakeMax.outcomes else PublishResult("mid.1", "https://max.ru/c/p/1")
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
    monkeypatch.setattr(content_page, "MaxPublisher", FakeMax)
    FakeMax.outcomes, FakeMax.calls, FakeMax.created = [], [], []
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


def configure(window, page, chat="-72012345678901"):
    dialog = MaxSettingsDialog(window.db.c, page.secrets)
    dialog.chat.setText(chat)
    dialog.token.setText("max-token")
    dialog.save()
    page.refresh_deliveries()


def test_settings_dialog_saves_channel_and_keeps_token_out_of_the_database(window, tmp_path):
    page = window.pages["Контент"]
    dialog = MaxSettingsDialog(window.db.c, page.secrets)
    assert dialog.chat.text() == "" and dialog.api_base.text() == "https://platform-api2.max.ru" and "не задан" in dialog.token_state.text()
    dialog.check()
    assert "введите токен" in window.messages[-1][2]
    dialog.find()
    assert "введите токен" in window.messages[-1][2]
    dialog.token.setText("max-token")
    dialog.chat.setText("канал")
    dialog.save()
    assert "число" in window.messages[-1][2] and page.secrets.get(MAX_TOKEN) is None
    dialog.chat.setText("-72012345678901")
    dialog.ca_bundle.setText(str(tmp_path / "нет.pem"))
    dialog.save()
    assert "не найден" in window.messages[-1][2]
    dialog.ca_bundle.setText("")
    dialog.check()
    assert window.messages[-1][0] == "information" and "garden_bot" in window.messages[-1][2] and "Сад Оксаны" in window.messages[-1][2]
    dialog.save()
    assert load_max_settings(window.db.c) == {"chat_id": "-72012345678901", "api_base": "https://platform-api2.max.ru", "ca_bundle": ""}
    assert page.secrets.get(MAX_TOKEN) == "max-token"
    assert window.db.c.execute("SELECT COUNT(*) FROM settings WHERE value LIKE '%max-token%'").fetchone()[0] == 0
    again = MaxSettingsDialog(window.db.c, page.secrets)
    assert "сохранён" in again.token_state.text()
    again.delete_token()
    assert page.secrets.get(MAX_TOKEN) is None


def test_max_is_automatic_only_when_token_and_channel_are_set(window):
    page, post_id = approved_post(window)
    mode = lambda: next(r for r in page.deliveries_model.rows if r["platform"] == "max")["mode_label"]
    assert mode() == "вручную"
    page.secrets.set(MAX_TOKEN, "max-token")
    page.refresh_deliveries()
    assert mode() == "вручную"  # канал не задан
    configure(window, page)
    assert mode() == "автоматически"


def test_automatic_publication_to_max_and_no_double_send(window):
    page, post_id = approved_post(window, "Продажа мяты")
    configure(window, page)
    select_platform(page, "max")
    page.publish_selected()
    wait_for_delivery(page)
    assert FakeMax.created[-1] == ("max-token", "-72012345678901", "https://platform-api2.max.ru", "")
    assert FakeMax.calls[0][0] == "Продажа мяты"
    row = next(r for r in page.deliveries_model.rows if r["platform"] == "max")
    assert (row["status_label"], row["detail"]) == ("Опубликовано", "https://max.ru/c/p/1") and "Max" in page.posts_model.rows[0]["status_label"]
    select_platform(page, "max")
    page.publish_selected()
    wait_for_delivery(page)
    assert len(FakeMax.calls) == 1 and "Уже опубликовано" in window.messages[-1][2]


def test_failed_max_publication_can_be_retried_and_uses_the_same_guid(window):
    page, post_id = approved_post(window)
    configure(window, page)
    FakeMax.outcomes = [PublishError("Max ещё обрабатывает фото: повторите отправку через минуту")]
    select_platform(page, "max")
    page.publish_selected()
    wait_for_delivery(page)
    assert window.messages[-1][0] == "warning" and "обрабатывает фото" in window.messages[-1][2]
    select_platform(page, "max")
    page.publish_selected()
    wait_for_delivery(page)
    assert FakeMax.calls[0][2] == FakeMax.calls[1][2]
    assert next(r for r in page.deliveries_model.rows if r["platform"] == "max")["status_label"] == "Опубликовано"


def test_channel_finder_dialog_reports_result_error_and_cancellation(window, monkeypatch):
    dialog = ChannelFinderDialog("tok", "https://platform-api2.max.ru", "", seconds=5)
    dialog._finish({"chat_id": 333, "title": "Сад Оксаны"}, "")
    assert dialog.found == {"chat_id": 333, "title": "Сад Оксаны"} and dialog.result() == dialog.DialogCode.Accepted
    other = ChannelFinderDialog("tok", "https://platform-api2.max.ru", "", seconds=5)
    other._finish(None, "Токен бота недействителен")
    assert other.found is None and "Токен бота недействителен" in other.label.text()
    other.reject()
    assert other.worker.cancel_flag is True


def test_channel_finder_runs_the_search_in_a_background_thread(window, monkeypatch):
    seen = {}

    def fake_find(token, api_base="", ca_bundle="", seconds=0, cancelled=None, poll=0):
        seen["args"] = (token, api_base, ca_bundle, seconds, poll)
        return {"chat_id": 444, "title": "Канал"}
    monkeypatch.setattr(content_page, "find_channel", fake_find)
    dialog = ChannelFinderDialog("tok", "https://platform-api2.max.ru", "bundle.pem", seconds=7)
    dialog.start()
    deadline = time.time() + 5
    while dialog.found is None and time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert dialog.found == {"chat_id": 444, "title": "Канал"} and seen["args"] == ("tok", "https://platform-api2.max.ru", "bundle.pem", 7, 4)
    dialog.thread.wait(3000)


def test_settings_dialog_fills_the_channel_from_the_finder(window, monkeypatch):
    class FakeFinder:
        found, error = {"chat_id": 555, "title": "Сад Оксаны"}, ""

        def __init__(self, *args, **kwargs):
            pass

        def exec(self):
            return 1
    monkeypatch.setattr(content_page, "ChannelFinderDialog", FakeFinder)
    dialog = MaxSettingsDialog(window.db.c, window.pages["Контент"].secrets)
    dialog.token.setText("max-token")
    dialog.find()
    assert dialog.chat.text() == "555" and "Сад Оксаны" in window.messages[-1][2]


def test_publish_everywhere_includes_max_and_isolates_failures(window):
    page, post_id = approved_post(window)
    configure(window, page)
    FakeMax.outcomes = [PublishError("нет прав")]
    page.publish_everywhere()
    wait_for_delivery(page)
    assert "Max: ошибка — нет прав" in window.messages[-1][2]
