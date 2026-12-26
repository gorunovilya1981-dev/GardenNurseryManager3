"""Интерфейс этапа 1: форма позиции, быстрая продажа с источником, редактор заказа, импорт, отчёт."""


import pytest
from openpyxl import Workbook
from PySide6.QtWidgets import QApplication, QComboBox, QFileDialog, QMessageBox

import main
from tests.helpers import isolate_main_data, wait_for_file_operation
from garden_nursery_manager.domain import FORMS, POSITION_STATUSES
from garden_nursery_manager.services.order_service import OrderService
from garden_nursery_manager.services.quick_sale import quick_sale
from garden_nursery_manager.ui.pages.orders_page import OrderEditor

PLANT = ("", "Мята Мама", "", "", "Мята", "", "", "р9", 5, 50.0, 600.0, "", "")


@pytest.fixture
def window(tmp_path, monkeypatch, qapp):
    isolate_main_data(main, tmp_path, monkeypatch)
    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    w = main.Main()
    yield w
    from tests.helpers import dispose_window
    dispose_window(w, qapp)


def test_numeric_position_fields_and_inventory_totals(window):
    empty = window.db.summary()
    assert (empty["cost"], empty["value"]) == (0, 0)
    data = ("", 123, *PLANT[2:7], 2, *PLANT[8:])
    window.db.save(data)
    plant = window.db.plants()[0]
    assert (plant["name"], plant["pot"]) == ("123", "2")
    window.db.save((*data[:7], 2.5, *data[8:]), plant["id"])
    assert window.db.get(plant["id"])["pot"] == "2.5"
    totals = window.db.summary()
    assert (totals["cost"], totals["value"]) == (250, 3000)


def test_save_numeric_sku_as_text(window):
    window.db.save((0, *PLANT[1:]))
    plant = window.db.plants()[0]
    assert plant["sku"] == "0"

    window.db.save((12.5, *PLANT[1:]), plant["id"])
    assert window.db.get(plant["id"])["sku"] == "12.5"

    window.db.save((" 0012 ", *PLANT[1:]), plant["id"])
    assert window.db.get(plant["id"])["sku"] == "0012"

    window.db.save(("  ", *PLANT[1:]), plant["id"])
    assert window.db.get(plant["id"])["sku"] is None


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
    wait_for_file_operation(window)
    window.import_positions_xlsx()  # повторный импорт ничего не дублирует
    wait_for_file_operation(window)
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
    wait_for_file_operation(window)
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


def test_order_dialog_adds_catalog_position_and_free_line(window, monkeypatch):
    from garden_nursery_manager.ui.pages.orders_page import AddItemDialog
    empty = AddItemDialog(window.db.c, window)
    assert empty.plant.count() == 1
    window.db.save(PLANT)
    plant = window.db.plants()[0]
    service = OrderService(window.db.c)
    oid = service.create()
    editor = OrderEditor(window.db.c, service, oid, window)

    def select_catalog(dialog):
        dialog.plant.setCurrentIndex(1)
        assert "доступно 5" in dialog.plant.currentText()
        assert dialog.name.text() == plant["name"] and dialog.pot.text() == plant["pot"]
        assert dialog.price.value() == 600 and dialog.cost.value() == 50
        return True

    monkeypatch.setattr(AddItemDialog, "exec", select_catalog)
    editor.add_item()
    assert service.get_items(oid)[0]["plant_id"] == plant["id"]

    def select_free(dialog):
        dialog.name.setText("Услуга")
        dialog.price.setValue(20)
        return True

    monkeypatch.setattr(AddItemDialog, "exec", select_free)
    editor.add_item()
    assert service.get_items(oid)[1]["plant_id"] is None


@pytest.mark.parametrize("purchase", [False, True])
def test_shipment_archive_and_return_reactivates_position_and_cost(window, purchase):
    plant_data = list(PLANT)
    plant_data[8:11] = [1, 100, 200]
    window.db.save(tuple(plant_data))
    pid = window.db.plants()[0]["id"]
    service = OrderService(window.db.c)
    oid = service.create()
    service.add_item(oid, {"plant_id": pid, "name": "Мята", "qty": 1,
                           "unit_price_kop": 20000, "unit_cost_kop": 10000})
    for status in ("confirmed", "assembled", "shipped"):
        service.transition(oid, status)
    if purchase:
        window.db.move(pid, "PURCHASE", 1, 300, 0, "Поступление")
    else:
        window.db.archive(pid)
        assert not window.db.plants()
    service.transition(oid, "cancelled")
    plant = window.db.plants()[0]
    assert (plant["qty"], plant["cost_kop"], plant["is_archived"]) == ((2, 20000, 0) if purchase else (1, 10000, 0))
    assert window.db.summary()["cost"] == (400 if purchase else 100)
    with pytest.raises(ValueError):
        service.stock.return_shipped(oid)
    assert [row["cost_kop"] for row in window.db.c.execute("SELECT cost_kop FROM moves WHERE order_id=? ORDER BY id", (oid,))] == [10000,10000]


def test_status_transition_refreshes_stock_and_reports(window, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    window.db.save(PLANT)
    pid = window.db.plants()[0]["id"]
    page = window.pages["Заказы"]
    service = page.service
    oid = service.create()
    service.add_item(oid, {"plant_id": pid, "name": "Мята", "qty": 1, "unit_price_kop": 60000, "unit_cost_kop": 5000})
    service.set_source(oid, "VK")
    page.refresh()
    for label in ("Подтверждён", "Собран", "Отгружен"):
        page.table.selectRow(0)
        monkeypatch.setattr(QInputDialog, "getItem", staticmethod(lambda *a, value=label, **k: (value, True)))
        page.transition()
    assert service.get_order(oid)["status"] == "shipped"
    window.navigate("Склад")
    assert window.st.item(0, 3).text() == "4"
    window.navigate("Главная")
    assert window.metrics[1].text() == "1"
    window.navigate("Отчёты")
    assert any(window.sources_table.item(i,0).text() == "VK" and window.sources_table.item(i,1).text() == "1" for i in range(window.sources_table.rowCount()))


@pytest.mark.parametrize("internal", [False, True])
def test_print_actions_pass_chosen_invoice_variant(window, monkeypatch, internal):
    from PySide6.QtWidgets import QInputDialog
    from garden_nursery_manager.printing.order_print import OrderPrintService
    page = window.pages["Заказы"]
    oid = page.service.create()
    page.refresh()
    page.table.selectRow(0)
    monkeypatch.setattr(QInputDialog, "getItem", staticmethod(lambda *a, **k: (("Внутренняя" if internal else "Клиентская"), True)))
    calls=[]
    for method in ("preview", "print_dialog", "choose_and_save_pdf"):
        monkeypatch.setattr(OrderPrintService, method, lambda self, order_id, parent, internal=False, method=method: calls.append((method, order_id, internal)))
    page.preview_order(); page.print_order(); page.export_pdf()
    assert calls == [(method, oid, internal) for method in ("preview", "print_dialog", "choose_and_save_pdf")]


def test_backup_worker_processes_events_and_prevents_overlapping_operations(window, monkeypatch):
    from threading import Event
    from PySide6.QtCore import QTimer
    from PySide6.QtTest import QTest
    ready, release = Event(), Event()
    calls=[]
    def slow_backup(*args):
        calls.append(1)
        ready.set()
        assert release.wait(5)
        raise ValueError("test failure")
    original_backup = main.create_backup
    monkeypatch.setattr(main, "create_backup", slow_backup)
    messages=[]
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a: messages.append(a[2])))
    window.make_backup()
    try:
        assert ready.wait(2)
        fired=[]
        QTimer.singleShot(0, lambda: fired.append(True))
        QTest.qWait(20)
        assert fired and window.statusBar().currentMessage() and not window.centralWidget().isEnabled()
        window.make_backup()
        assert len(calls) == 1
        assert not window.close()
    finally:
        release.set()
        wait_for_file_operation(window)
    assert window.centralWidget().isEnabled() and "test failure" in messages
    monkeypatch.setattr(main, "create_backup", original_backup)
