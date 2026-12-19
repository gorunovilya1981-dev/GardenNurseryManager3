"""Интерфейс этапа 1: форма позиции, быстрая продажа с источником, редактор заказа, импорт, отчёт."""
import os
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="gnm_ui_")

import pytest
from openpyxl import Workbook
from PySide6.QtWidgets import QApplication, QComboBox, QFileDialog, QMessageBox

import main
from tests.helpers import isolate_main_data
from garden_nursery_manager.domain import FORMS, POSITION_STATUSES
from garden_nursery_manager.services.order_service import OrderService
from garden_nursery_manager.services.quick_sale import quick_sale
from garden_nursery_manager.ui.pages.orders_page import OrderEditor

PLANT = ("", "Мята Мама", "", "", "Мята", "", "", "р9", 5, 50.0, 600.0, "", "")


@pytest.fixture
def window(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    isolate_main_data(main, tmp_path, monkeypatch)
    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    w = main.Main()
    yield w
    w.close()


def test_plant_form_has_form_combo_status_and_species(window):
    window.db.save(PLANT, status="в наличии", species="Мята Мама")
    plant = window.db.plants()[0]
    form = main.PlantForm(window, plant, window.db.species_of(plant))
    assert isinstance(form.ed["pot"], QComboBox)
    assert [form.ed["pot"].itemText(i) for i in range(form.ed["pot"].count())] == list(FORMS)
    assert (form.field("pot"), form.status(), form.species()) == ("р9", "в наличии", "Мята Мама")
    form.status_box.setCurrentText("утрачена")
    window.db.save(form.data(), plant["id"], status=form.status(), species=form.species())
    assert window.db.get(plant["id"])["status"] == "утрачена"
    assert window.db.c.execute("SELECT COUNT(*) FROM species").fetchone()[0] == 1
    assert set(POSITION_STATUSES) >= {"уточнить", "в наличии"}


def test_catalog_shows_form_and_status_columns(window):
    window.db.save(PLANT, status="восстанавливается")
    window.refresh()
    headers = [window.cat.horizontalHeaderItem(c).text() for c in range(window.cat.columnCount())]
    assert headers[3:5] == ["Форма", "Статус"]
    assert (window.cat.item(0, 3).text(), window.cat.item(0, 4).text()) == ("р9", "восстанавливается")


def test_quick_sale_page_creates_order_with_chosen_source(window):
    window.db.save(PLANT)
    window.refresh()
    ops = window.ops["SALE"]
    ops["combo"].setCurrentIndex(0)
    ops["qty"].setValue(2)
    ops["source"].setCurrentText("VK")
    window.do_move_page("SALE")
    order = window.db.c.execute("SELECT * FROM orders").fetchone()
    assert (order["source"], order["status"], order["payment_status"], order["total_kop"]) == ("VK", "completed", "paid", 120000)
    assert window.db.get(window.db.plants()[0]["id"])["qty"] == 3
    assert window.pages["Заказы"].model.rows[0]["source"] == "VK"
    assert window.sources_table.item(0, 0).text() == "VK" and window.sources_table.item(0, 3).text() == "1"


def test_quick_sale_page_oversell_creates_nothing(window):
    window.db.save(PLANT)
    window.refresh()
    ops = window.ops["SALE"]
    ops["combo"].setCurrentIndex(0)
    ops["qty"].setValue(99)
    window.do_move_page("SALE")
    assert window.db.c.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0
    assert window.db.get(window.db.plants()[0]["id"])["qty"] == 5


def test_order_editor_sets_source_and_contact_even_after_shipment(window):
    window.db.save(PLANT)
    plant_id = window.db.plants()[0]["id"]
    oid = quick_sale(window.db.c, plant_id, 1, source="Другое")
    service = OrderService(window.db.c)
    editor = OrderEditor(window.db.c, service, oid)
    assert editor.editable is False
    editor.source.setCurrentText("Telegram")
    editor.contact.setText("@buyer")
    editor.save()
    row = window.db.c.execute("SELECT source, contact FROM orders WHERE id=?", (oid,)).fetchone()
    assert tuple(row) == ("Telegram", "@buyer")
    draft = service.create()
    draft_editor = OrderEditor(window.db.c, service, draft)
    assert draft_editor.editable is True
    draft_editor.source.setCurrentText("Max")
    draft_editor.contact.setText("max.ru/u/nick")
    draft_editor.save()
    assert tuple(window.db.c.execute("SELECT source, contact FROM orders WHERE id=?", (draft,)).fetchone()) == ("Max", "max.ru/u/nick")


def test_personal_discount_uses_limit_and_does_not_follow_previous_customer(window):
    from garden_nursery_manager.services.customer_service import CustomerService
    from garden_nursery_manager.services.settings_service import SettingsService
    customers = CustomerService(window.db.c)
    cid = customers.save({"full_name": "Покупатель", "phone": "+70000000000", "personal_discount_pct": 70})
    SettingsService(window.db.c).set("max_discount_percent", 60)
    service = OrderService(window.db.c)
    editor = OrderEditor(window.db.c, service, service.create())
    editor.customer.setCurrentIndex(editor.customer.findData(cid))
    assert editor.dtype.currentData() == "percent"
    assert editor.discount_value.value() == 60
    editor.customer.setCurrentIndex(0)
    assert editor.dtype.currentData() is None
    assert editor.discount_value.value() == 0


def test_import_positions_button_adds_cards(window, tmp_path, monkeypatch):
    wb = Workbook()
    ws = wb.active
    ws.title = "Позиции"
    ws.append(["№", "Исходное название", "Растение", "Категория", "Форма поставки", "Цена, ₽", "Статус позиции"])
    ws.append([1, "Мята Аврора", "Мята Аврора", "Мята", "р9", 650, "уточнить"])
    path = tmp_path / "pos.xlsx"
    wb.save(path)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (str(path), "Excel (*.xlsx)")))
    window.import_positions_xlsx()
    window.import_positions_xlsx()  # повторный импорт ничего не дублирует
    plants = window.db.plants()
    assert [(p["name"], p["pot"], p["price_kop"], p["status"]) for p in plants] == [("Мята Аврора", "р9", 65000, "уточнить")]
    assert window.cat.rowCount() == 1


def test_initial_balance_and_position_rollback_together(window, monkeypatch):
    def fail_species(*args):
        raise ValueError("test species failure")

    monkeypatch.setattr(main, "get_or_create_species", fail_species)
    with pytest.raises(ValueError, match="species failure"):
        window.db.save(PLANT, status="в наличии", species="Мята Мама")
    assert window.db.c.execute("SELECT COUNT(*) FROM plants").fetchone()[0] == 0
    assert window.db.c.execute("SELECT COUNT(*) FROM moves").fetchone()[0] == 0


def test_direct_dbstore_sale_still_creates_order_and_historical_name(window):
    window.db.save(PLANT, species="Мята Мама")
    plant = window.db.plants()[0]
    window.db.move(plant["id"], "SALE", 1, 50, 600, "розница")
    assert window.db.c.execute("SELECT status,payment_status FROM orders").fetchone()[:] == ("completed", "paid")
    renamed = list(PLANT)
    renamed[1] = "Новое имя"
    renamed[8] = 4
    window.db.save(tuple(renamed), plant["id"], species="Мята Мама")
    assert next(row for row in window.db.history() if row["kind"] == "SALE")["name"] == "Мята Мама"


def test_excel_import_stops_if_backup_fails(window, tmp_path, monkeypatch):
    path = tmp_path / "positions.xlsx"
    workbook = Workbook()
    workbook.active.title = "Позиции"
    workbook.active.append(["Исходное название", "Растение", "Категория", "Форма поставки", "Цена, ₽", "Статус позиции"])
    workbook.active.append(["Мята А", "Мята А", "Мята", "р9", 100, "уточнить"])
    workbook.save(path)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (str(path), "Excel (*.xlsx)")))
    monkeypatch.setattr(main, "backup", lambda: None)
    window.import_positions_xlsx()
    assert not window.db.plants()


def test_failed_position_save_does_not_leave_copied_photo(window, tmp_path, monkeypatch):
    photos = main.PHOTOS
    window.db.save(PLANT)
    source = tmp_path / "photo.jpg"
    source.write_bytes(b"new image")
    form = main.PlantForm(window)
    form.ed["name"].setText(PLANT[1])
    form.ed["pot"].setCurrentText(PLANT[7])
    form.photo_source = source
    window._save_position_form(form)
    assert source.is_file() and not list(photos.iterdir())
    assert len(window.db.plants()) == 1
