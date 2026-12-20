"""Изолированный smoke-сценарий приложения."""
import os
import pytest
from PySide6.QtWidgets import QDialog
from tests.helpers import isolate_main_data, dispose_window


@pytest.fixture
def smoke_window(tmp_path, monkeypatch, qapp):
    import main
    isolate_main_data(main, tmp_path, monkeypatch)
    window = main.Main()
    yield window
    dispose_window(window, qapp)


def test_smoke_app(smoke_window, tmp_path, monkeypatch):
    import main
    tmp = str(tmp_path)
    m = smoke_window
    # --- 1. Add plant via DBStore (form validation tested separately) ---
    m.db.save(("ROSA-01","Роза чайная","Rosa chinensis","Блэк Бакара","Розы","40 см","3 года","5 л",0,350.0,900.0,"","тест"))
    m.refresh()
    plants = m.db.plants()
    assert len(plants)==1, "plant not saved"
    print("OK add plant")

    # Initial stock is recorded as a separate movement in an isolated test database.
    original_db_path = main.DB
    monkeypatch.setattr(main, "DB", main.DBDIR / "opening_balance.sqlite3")
    opening_db = main.DBStore()
    main.migrate(opening_db.c, main.DB)
    opening_db.save(("OPEN-01","Начальная туя","","","","","","",4,25.0,60.0,"",""))
    opening_plant = opening_db.plants()[0]
    opening_move = opening_db.history()[0]
    assert opening_plant["qty"] == 4
    assert opening_move["kind"] == "OPENING_BALANCE" and opening_move["qty"] == 4
    opening_db.c.close()
    monkeypatch.setattr(main, "DB", original_db_path)
    print("OK opening balance movement")

    # duplicate SKU must raise friendly error
    try:
        m.db.save(("ROSA-01","Дуб","Quercus","","Деревья","","","",0,0,0,"",""))
        pytest.fail("duplicate SKU accepted")
    except ValueError as e:
        print("OK duplicate sku rejected:", e)


    # --- 2. PURCHASE operation via combo currentData ---
    def run_move(k, qty, cost_value=0.0, price_value=0.0):
        o = m.ops[k]
        plant_combo=o["combo"]; plant_combo.setCurrentIndex(0)
        assert plant_combo.currentData() == plants[0]["id"], f"combo data lost: {plant_combo.currentData()}"
        o["qty"].setValue(qty)
        if k=="PURCHASE": o["cost"].setValue(cost_value)
        if k=="SALE": o["price"].setValue(price_value)
        m.do_move_page(k)

    # monkeypatch messageboxes to auto-close
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *_args, **_kwargs: QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))

    run_move("PURCHASE",10, cost_value=400.0)
    p = m.db.get(plants[0]["id"]); assert p["qty"]==10 and p["cost"]==400.0, dict(p)
    run_move("PURCHASE",10, cost_value=500.0)
    p = m.db.get(plants[0]["id"]); assert p["qty"]==20 and p["cost"]==450.0, dict(p)
    print("OK purchases: weighted average cost = 450.00")

    run_move("SALE",3, price_value=1000.0)
    p = m.db.get(plants[0]["id"]); assert p["qty"]==17, dict(p)
    h = m.db.history(); sale=[x for x in h if x["kind"]=="SALE"][0]
    assert sale["price"]==1000.0 and sale["cost"]==450.0, dict(sale)
    print("OK sale: qty=17, revenue/profit recorded")

    # oversell must be blocked
    before = m.db.get(plants[0]["id"])["qty"]
    run_move("SALE",999, price_value=1000.0)
    after = m.db.get(plants[0]["id"])["qty"]
    assert before==after, f"oversell allowed! {before}->{after}"
    print("OK oversell blocked")

    run_move("WRITE_OFF",2)
    assert m.db.get(plants[0]["id"])["qty"]==15
    run_move("WRITE_OFF",15)
    assert m.db.get(plants[0]["id"])["qty"]==0
    print("OK write-off")

    # --- 3. Combo survives filtering by typed text (the old bug) ---
    combo = m.ops["PURCHASE"]["combo"]
    combo.setEditText("Роза")
    assert combo.currentText() == "Роза"
    # select index explicitly then simulate refresh
    combo.setCurrentIndex(0)
    m.refresh()  # rebuilds models
    assert combo.count() == 1 and combo.currentData() == plants[0]["id"]
    print("OK combo model refresh")

    # --- 4. Metrics: 'Всего позиций' shows COUNT of cards ---
    assert m.metrics[0].text()=="1", m.metrics[0].text()
    print("OK metric count =", m.metrics[0].text())

    # --- 5. Search filter + selected() id ---
    m.search.setText("Роза"); assert m.cat.rowCount()==1
    m.search.setText("Несуществующее растение"); assert m.cat.rowCount()==0
    m.search.setText("")
    m.cat.selectRow(0); assert m.selected()==plants[0]["id"]
    print("OK search & selection")

    # --- 6. Archive plant keeps history and hides the card from active catalog ---
    n_moves_before = len(m.db.history())
    m.delete()
    hist_after = m.db.history()
    assert len(hist_after)==n_moves_before, f"history lost on delete: {n_moves_before}->{len(hist_after)}"
    assert hist_after[0]["name"] == "Роза чайная"
    assert len(m.db.plants()) == 0
    m.rows(m.hist, hist_after, lambda mm:[mm["created"], mm["name"] or "—", mm["kind"], mm["qty"], "", "", ""])
    print("OK history preserved after plant archival")

    # --- 7. Summary math sanity ---
    s = m.db.summary()
    assert s["count"] == 0 and s["qty"] is None and s["sold_today"] == 3

    # --- 8. Export CSV ---
    out = os.path.join(tmp,"exp.csv")
    class FakeFD:
        @staticmethod
        def get_save_file_name(*_args, **_kwargs): return out, "CSV (*.csv)"
    monkeypatch.setattr(main.QFileDialog, "getSaveFileName", FakeFD.get_save_file_name)
    m.export()
    assert os.path.exists(out) and ";" in open(out,encoding="utf-8-sig").read()
    print("OK CSV export")

    # --- 9. Backup ---
    f = main.backup(); assert f and os.path.exists(f)
    print("OK backup:", os.path.basename(f))

    # --- 10. Navigate all pages ---
    for t in ["Главная","Каталог растений","Поступления","Продажи","Склад","Списания","Отчёты","Резервные копии"]:
        m.navigate(t); assert m.stack.currentWidget() is m.pages[t]
    print("OK navigation")

    # --- 11. PlantForm validation: empty name blocks accept ---
    from main import PlantForm
    d = PlantForm(m)
    d.accept()  # name empty -> should NOT close
    assert d.result() != QDialog.DialogCode.Accepted
    assert not d.ed["name"].text()
    d.ed["name"].setText("Туя Смарагд")
    d.data_ = d.data()
    assert d.data()[1]=="Туя Смарагд"
    print("OK PlantForm")

    # Selecting a photo does not copy it until the form is accepted and saved.
    photo_source = os.path.join(tmp, "plant-photo.jpg")
    with open(photo_source, "wb") as photo_file:
        photo_file.write(b"test-image")
    monkeypatch.setattr(main.QFileDialog, "getOpenFileName", staticmethod(
        lambda *_args, **_kwargs: (photo_source, "Images (*.jpg)")
    ))
    photo_form = PlantForm(m)
    photo_form.pick()
    assert photo_form.photo_source == main.Path(photo_source)
    assert not list(main.PHOTOS.glob("*plant-photo.jpg"))
    photo_form.reject()
    print("OK cancelled photo selection leaves no copied file")


