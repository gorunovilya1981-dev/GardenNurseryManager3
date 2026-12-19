from garden_nursery_manager.printing.order_print import amount_in_words

def test_amount_in_words_russian_rubles_and_kopecks():
    assert amount_in_words(123456) == "одна тысяча двести тридцать четыре рубля 56 копеек"
    assert amount_in_words(100) == "один рубль 00 копеек"
    assert amount_in_words(200) == "два рубля 00 копеек"
    assert amount_in_words(1100) == "одиннадцать рублей 00 копеек"
    assert amount_in_words(0) == "ноль рублей 00 копеек"

def test_amount_in_words_rejects_negative_values():
    import pytest
    with pytest.raises(ValueError):
        amount_in_words(-1)


def test_print_uses_historical_customer_and_final_line_amount(tmp_path):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QPageSize
    from garden_nursery_manager.printing.order_print import OrderPrintService
    from garden_nursery_manager.services.customer_service import CustomerService
    from garden_nursery_manager.services.order_service import OrderService
    from tests.helpers import full_database

    app = QApplication.instance() or QApplication([])
    conn = full_database(tmp_path)
    customers = CustomerService(conn)
    cid = customers.save({"full_name": "Первый покупатель", "phone": "+70000000000"})
    orders = OrderService(conn)
    oid = orders.create(cid)
    orders.add_item(oid, {"plant_id": 1, "name": "Пион с длинным названием", "pot": "корень 3–5 почек",
                          "qty": 1, "unit_price_kop": 20000, "unit_cost_kop": 5000})
    orders.update_header(oid, cid, {}, discount_type="percent", discount_value=10)
    customers.save({"full_name": "Другой покупатель", "phone": "+71111111111"}, cid)
    printer = OrderPrintService(conn)
    assert printer.page_layout().pageSize().id() == QPageSize.PageSizeId.A4
    for internal in (False, True):
        document = printer.document(oid, internal)
        content = document.toPlainText()
        assert "Первый покупатель" in content and "Другой покупатель" not in content
        assert "Форма поставки" in content and "корень 3–5 почек" in content
        assert "180.00 ₽" in content and "20.00 ₽" in content
        assert document.pageCount() == 1
        path = tmp_path / f"order-{internal}.pdf"
        printer.save_pdf(oid, str(path), internal)
        assert path.read_bytes().startswith(b"%PDF")
    conn.close()


def test_long_order_document_spans_multiple_a4_pages(tmp_path):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from garden_nursery_manager.printing.order_print import OrderPrintService
    from garden_nursery_manager.services.order_service import OrderService
    from tests.helpers import full_database

    app = QApplication.instance() or QApplication([])
    conn = full_database(tmp_path)
    orders = OrderService(conn)
    oid = orders.create()
    for number in range(80):
        orders.add_item(oid, {"name": f"Позиция {number} с длинным названием растения и сорта", "pot": "корень 3–5 почек",
                              "qty": 1, "unit_price_kop": 12345})
    printer = OrderPrintService(conn)
    document = printer.document(oid)
    assert document.pageCount() > 1
    assert "Позиция 79" in document.toPlainText()
    output = tmp_path / "long.pdf"
    printer.save_pdf(oid, str(output))
    assert output.read_bytes().startswith(b"%PDF")
    conn.close()
