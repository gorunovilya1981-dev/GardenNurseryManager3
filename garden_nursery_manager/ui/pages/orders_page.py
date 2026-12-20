"""Страница заказов и редактор документа."""
import json
import sqlite3
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QLineEdit,QComboBox,
    QPushButton,QTableView,QHeaderView,QMessageBox,QDialog,QDialogButtonBox,QDoubleSpinBox,
    QSpinBox,QInputDialog,QLabel,QGroupBox,QAbstractItemView)
from ...services.order_service import OrderService,TRANSITIONS
from ...services.money_service import rub, to_kopecks, from_kopecks
from ...services.settings_service import SettingsService
from ...printing.order_print import OrderPrintService
from ...domain import SOURCES, DEFAULT_SOURCE
from ..widgets.table_model import RecordsModel

STATUS={"draft":"Черновик","confirmed":"Подтверждён","assembled":"Собран","shipped":"Отгружен","delivered":"Доставлен","completed":"Завершён","cancelled":"Отменён"}
PAY={"unpaid":"Не оплачен","prepaid":"Предоплата","paid":"Оплачен"}

class AddItemDialog(QDialog):
    def __init__(self,conn,parent=None):
        super().__init__(parent); self.setWindowTitle("Позиция заказа"); self.resize(430,300); self.conn=conn
        root=QVBoxLayout(self); form=QFormLayout(); root.addLayout(form)
        self.plant=QComboBox(); self.plants=conn.execute("SELECT id,sku,name,pot,qty,qty_reserved,cost_kop,price_kop FROM plants WHERE is_archived=0 ORDER BY name").fetchall()
        self.plant.addItem("Свободная строка / услуга",None)
        for p in self.plants:
            supply_form = p["pot"] or "форма не указана"
            available = (p["qty"] or 0) - (p["qty_reserved"] or 0)
            self.plant.addItem(f'{p["name"]} • {supply_form} • доступно {available}',p["id"])
        self.name=QLineEdit(); self.sku=QLineEdit(); self.pot=QLineEdit()
        self.qty=QSpinBox(); self.qty.setRange(1,100000); self.qty.setValue(1)
        self.price=QDoubleSpinBox(); self.price.setRange(0,100000000); self.price.setDecimals(2)
        self.cost=QDoubleSpinBox(); self.cost.setRange(0,100000000); self.cost.setDecimals(2)
        self.dtype=QComboBox(); self.dtype.addItem("Без скидки",None); self.dtype.addItem("Процент","percent"); self.dtype.addItem("Фиксированная сумма, ₽","fixed")
        self.discount_value=QDoubleSpinBox(); self.discount_value.setRange(0,100000000); self.discount_value.setDecimals(2)
        for label,widget in [("Из каталога",self.plant),("Наименование *",self.name),("Артикул",self.sku),("Форма поставки",self.pot),("Количество",self.qty),("Цена за единицу, ₽",self.price),("Закупка за единицу, ₽",self.cost),("Скидка",self.dtype),("Значение скидки",self.discount_value)]:form.addRow(label,widget)
        self.plant.currentIndexChanged.connect(self.fill_plant)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel); buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); root.addWidget(buttons)
    def fill_plant(self):
        pid=self.plant.currentData()
        p=next((x for x in self.plants if x["id"]==pid),None)
        if p:
            self.name.setText(p["name"]); self.sku.setText(p["sku"] or ""); self.pot.setText(p["pot"] or "")
            self.price.setValue(float(from_kopecks(p["price_kop"] or 0))); self.cost.setValue(float(from_kopecks(p["cost_kop"] or 0)))
    def accept(self):
        if not self.name.text().strip(): QMessageBox.warning(self,"Проверка","Введите наименование позиции."); return
        super().accept()
    def data(self):
        pid = self.plant.currentData()
        return {"plant_id":pid,"name":self.name.text().strip(),"sku":self.sku.text().strip(),
            "pot":self.pot.text().strip(),"qty":self.qty.value(),"unit_price_kop":to_kopecks(self.price.value()),
            "unit_cost_kop":to_kopecks(self.cost.value()),"discount_type":self.dtype.currentData(),
            "discount_value":self.discount_value.value()}

class OrderEditor(QDialog):
    def __init__(self,conn,service,order_id,parent=None):
        super().__init__(parent); self.conn=conn; self.service=service; self.order_id=order_id
        self.setWindowTitle("Заказ"); self.resize(1000,720); root=QVBoxLayout(self)
        order=service.get_order(order_id); self.status=order["status"]
        form=QFormLayout(); root.addLayout(form)
        self.customer=QComboBox(); self.customer.addItem("Без покупателя",None)
        self.original_customer_id=order["customer_id"]
        self.original_snapshot=json.loads(order["customer_snapshot_json"] or "{}")
        self.customers=conn.execute("SELECT * FROM customers WHERE is_archived=0 OR id=? ORDER BY full_name", (self.original_customer_id,)).fetchall()
        for c in self.customers:self.customer.addItem(c["full_name"]+" • "+c["phone"],c["id"])
        self.customer.setCurrentIndex(max(0,self.customer.findData(order["customer_id"])))
        self.address=QComboBox(); self.address.setEditable(True); self.address.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.manager=QLineEdit(order["manager"] or "")
        self.source=QComboBox(); self.source.addItems(SOURCES); current_source=order["source"] or DEFAULT_SOURCE
        if self.source.findText(current_source)<0: self.source.addItem(current_source)
        self.source.setCurrentText(current_source)
        self.contact=QLineEdit(order["contact"] or ""); self.contact.setPlaceholderText("ник или ссылка покупателя")
        self.delivery=QDoubleSpinBox(); self.delivery.setRange(0,100000000); self.delivery.setDecimals(2); self.delivery.setValue((order["delivery_cost_kop"] or 0)/100)
        self.comment=QLineEdit(order["comment"] or ""); self.internal=QLineEdit(order["internal_note"] or "")
        self.dtype=QComboBox(); self.dtype.addItem("Без скидки",None); self.dtype.addItem("Процент","percent"); self.dtype.addItem("Фиксированная сумма, ₽","fixed")
        if order["order_discount_type"]:self.dtype.setCurrentIndex(max(0,self.dtype.findData(order["order_discount_type"])))
        self.discount_value=QDoubleSpinBox(); self.discount_value.setRange(0,100000000); self.discount_value.setDecimals(2); self.discount_value.setValue(float(order["order_discount_value"] or 0))
        self.customer.currentIndexChanged.connect(self.apply_customer_discount)
        self.customer.currentIndexChanged.connect(self.populate_customer_addresses)
        self.populate_customer_addresses(self.customer.currentIndex(), order["address_text"] or "")
        form.addRow("Покупатель",self.customer); form.addRow("Адрес доставки",self.address); form.addRow("Менеджер",self.manager)
        form.addRow("Источник",self.source); form.addRow("Контакт (ник / ссылка)",self.contact)
        form.addRow("Доставка, ₽",self.delivery); form.addRow("Скидка на заказ",self.dtype); form.addRow("Значение скидки",self.discount_value)
        form.addRow("Комментарий клиенту",self.comment); form.addRow("Внутренняя заметка",self.internal)
        group=QGroupBox("Позиции"); gl=QVBoxLayout(group)
        self.model=RecordsModel([("name_snapshot","Наименование"),("qty","Кол-во"),("unit_price_kop","Цена, коп."),("discount_kop","Скидка, коп."),("total_kop","Итого, коп.")])
        self.table=QTableView(); self.table.setModel(self.model); self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive);self.table.horizontalHeader().setStretchLastSection(False); self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); gl.addWidget(self.table)
        actions=QHBoxLayout(); add=QPushButton("Добавить позицию"); remove=QPushButton("Удалить позицию"); actions.addWidget(add); actions.addWidget(remove); actions.addStretch(); gl.addLayout(actions); root.addWidget(group,1)
        add.clicked.connect(self.add_item); remove.clicked.connect(self.remove_item)
        self.total=QLabel(); self.total.setStyleSheet("font-size:15pt;font-weight:bold;color:#234b2b"); root.addWidget(self.total)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel); buttons.accepted.connect(self.save); buttons.rejected.connect(self.reject); root.addWidget(buttons)
        editable=self.status in ("draft","confirmed","assembled"); self.editable=editable
        for w in (self.customer,self.address,self.manager,self.delivery,self.dtype,self.discount_value,self.comment,self.internal):w.setEnabled(editable)
        add.setEnabled(editable); remove.setEnabled(editable); buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(True)  # после отгрузки сохраняются только источник и контакт
        self.refresh_items()
    def populate_customer_addresses(self, _index, initial_address=None):
        current = initial_address if initial_address is not None else ""
        customer_id = self.customer.currentData()
        self.address.clear()
        if customer_id is not None:
            rows = self.conn.execute("SELECT address FROM customer_addresses WHERE customer_id=? ORDER BY is_primary DESC,id", (customer_id,)).fetchall()
            for row in rows:
                self.address.addItem(row["address"])
        if initial_address is not None:
            self.address.setCurrentText(current)
        elif self.address.count():
            self.address.setCurrentIndex(0)
        else:
            self.address.setEditText("")

    def apply_customer_discount(self, _index):
        customer_id = self.customer.currentData()
        customer = next((x for x in self.customers if x["id"] == customer_id), None)
        personal = float(customer["personal_discount_pct"] or 0) if customer else 0
        maximum = float(SettingsService(self.conn).max_discount_percent())
        self.dtype.setCurrentIndex(self.dtype.findData("percent") if personal else 0)
        self.discount_value.setValue(min(personal, maximum))
        self.discount_value.setToolTip(f"Персональная скидка {personal:g}% ограничена настройкой {maximum:g}%"
                                       if personal > maximum else "")

    def refresh_items(self):
        rows=self.service.get_items(self.order_id)
        self.model.set_rows([dict(row) | {
            "discount_kop": row["line_discount_kop"] + row["allocated_order_discount_kop"],
            "total_kop": row["line_net_kop"] - row["allocated_order_discount_kop"],
        } for row in rows])
        order=self.service.get_order(self.order_id); self.total.setText("Итого: "+rub(from_kopecks(order["total_kop"] or 0)))
    def add_item(self):
        dlg=AddItemDialog(self.conn,self)
        if dlg.exec():
            try:self.service.add_item(self.order_id,dlg.data()); self.refresh_items()
            except Exception as exc:QMessageBox.warning(self,"Не удалось добавить позицию",str(exc))
    def remove_item(self):
        idx=self.table.currentIndex()
        if not idx.isValid():return
        row=self.model.rows[idx.row()]
        if QMessageBox.question(self,"Удаление позиции","Удалить выбранную позицию?")!=QMessageBox.StandardButton.Yes:return
        try:self.service.remove_item(self.order_id,row["id"]); self.refresh_items()
        except Exception as exc:QMessageBox.warning(self,"Ошибка",str(exc))
    def save(self):
        try:
            if not self.editable:
                self.service.set_source(self.order_id,self.source.currentText(),self.contact.text()); self.accept(); return
            cid=self.customer.currentData(); c=next((x for x in self.customers if x["id"]==cid),None)
            snapshot={"full_name":c["full_name"],"phone":c["phone"],"email":c["email"],"inn":c["inn"]} if c else {}
            if cid == self.original_customer_id:
                snapshot.update(self.original_snapshot)
            self.service.update_header(self.order_id,cid,snapshot,self.address.currentText().strip(),self.comment.text().strip(),
                self.internal.text().strip(),self.manager.text().strip(),to_kopecks(self.delivery.value()),
                self.dtype.currentData(),self.discount_value.value(),
                source=self.source.currentText(),contact=self.contact.text().strip())
            self.accept()
        except Exception as exc:QMessageBox.warning(self,"Ошибка сохранения",str(exc))

class OrdersPage(QWidget):
    orders_changed = Signal()

    def __init__(self,conn,parent=None):
        super().__init__(parent); self.conn=conn; self.service=OrderService(conn); self.customer_filter_id=None; self.customer_filter_name=""; root=QVBoxLayout(self)
        title=QLabel("Заказы"); title.setStyleSheet("font-size:20pt;font-weight:bold;color:#234b2b"); root.addWidget(title)
        bar=QHBoxLayout(); self.search=QLineEdit(); self.search.setPlaceholderText("Поиск по номеру или покупателю…"); self.search.textChanged.connect(self.refresh); bar.addWidget(self.search,1)
        self.filter=QComboBox(); self.filter.addItem("Все статусы",None)
        for key,label in STATUS.items():self.filter.addItem(label,key)
        self.filter.currentIndexChanged.connect(self.refresh); bar.addWidget(self.filter)
        for label,slot in [("＋ Новый заказ",self.create_order),("Открыть / изменить",self.edit_order),("Действие со статусом",self.transition),("Предпросмотр",self.preview_order),("Печать",self.print_order),("Сохранить PDF",self.export_pdf),("Все заказы",self.clear_customer_filter)]:b=QPushButton(label); b.clicked.connect(slot); bar.addWidget(b)
        root.addLayout(bar)
        self.model=RecordsModel([("number","Номер"),("created_at","Создан"),("customer_name","Покупатель"),("source","Источник"),("status_label","Статус"),("payment_status","Оплата"),("total_label","Итого")])
        self.table=QTableView(); self.table.setModel(self.model); self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection); self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive);self.table.horizontalHeader().setStretchLastSection(False); self.table.horizontalHeader().setMinimumSectionSize(70); root.addWidget(self.table,1); self.refresh()
    def selected(self):
        idx=self.table.currentIndex(); return self.model.rows[idx.row()] if idx.isValid() and idx.row()<len(self.model.rows) else None
    def show_customer_orders(self, customer_id):
        customer = self.conn.execute("SELECT full_name FROM customers WHERE id=?", (customer_id,)).fetchone()
        self.customer_filter_id = int(customer_id)
        self.customer_filter_name = customer["full_name"] if customer else ""
        self.search.clear()
        self.refresh()

    def clear_customer_filter(self):
        self.customer_filter_id = None
        self.customer_filter_name = ""
        self.refresh()

    def refresh(self,*_):
        rows=self.service.list_orders(self.search.text().strip(),self.filter.currentData())
        if self.customer_filter_id is not None:
            rows = [row for row in rows if row["customer_id"] == self.customer_filter_id]
            self.search.setPlaceholderText(f"Заказы покупателя: {self.customer_filter_name}")
        else:
            self.search.setPlaceholderText("Поиск по номеру или покупателю…")
        self.model.set_rows([dict(x)|{"status_label":STATUS.get(x["status"],x["status"]),"payment_status":PAY.get(x["payment_status"],x["payment_status"]),"total_label":rub(from_kopecks(x["total_kop"] or 0))} for x in rows])
    def create_order(self):
        customer=self.conn.execute("SELECT * FROM customers WHERE is_archived=0 AND id=?", (self.customer_filter_id,)).fetchone()
        snapshot={key: customer[key] for key in ("full_name", "phone", "email", "inn")} if customer else {}
        oid=self.service.create(customer["id"] if customer else None,snapshot)
        dlg=OrderEditor(self.conn,self.service,oid,self)
        if customer:
            dlg.apply_customer_discount(dlg.customer.currentIndex())
            dlg.populate_customer_addresses(dlg.customer.currentIndex())
        if dlg.exec()!=QDialog.DialogCode.Accepted:
            try:self.service.delete_draft(oid)
            except (ValueError, sqlite3.Error) as exc:
                QMessageBox.warning(self, "Не удалось удалить черновик", str(exc))
        self.refresh()
        self.orders_changed.emit()
    def edit_order(self):
        row=self.selected()
        if not row:return
        dlg=OrderEditor(self.conn,self.service,row["id"],self); dlg.exec(); self.refresh(); self.orders_changed.emit()

    def invoice_variant(self):
        choice, accepted = QInputDialog.getItem(self, "Вариант накладной", "Накладная:",
                                               ["Клиентская", "Внутренняя"], 0, False)
        return choice == "Внутренняя" if accepted else None

    def preview_order(self):
        row=self.selected()
        if not row:return
        internal = self.invoice_variant()
        if internal is None:return
        try:OrderPrintService(self.conn).preview(row["id"],self,internal=internal)
        except Exception as exc:QMessageBox.warning(self,"Печать заказа",str(exc))

    def print_order(self):
        row=self.selected()
        if not row:return
        internal = self.invoice_variant()
        if internal is None:return
        try:OrderPrintService(self.conn).print_dialog(row["id"],self,internal=internal)
        except Exception as exc:QMessageBox.warning(self,"Печать заказа",str(exc))

    def export_pdf(self):
        row=self.selected()
        if not row:return
        internal = self.invoice_variant()
        if internal is None:return
        try:
            path=OrderPrintService(self.conn).choose_and_save_pdf(row["id"],self,internal=internal)
            if path:QMessageBox.information(self,"PDF",f"Заказ сохранён: {path}")
        except Exception as exc:QMessageBox.warning(self,"Экспорт PDF",str(exc))

    def transition(self):
        row=self.selected()
        if not row:return
        status=row["status"]; options=list(TRANSITIONS.get(status,set()))
        if not options:QMessageBox.information(self,"Статус","Для этого заказа переходы недоступны."); return
        labels=[STATUS[x] for x in options]; choice,ok=QInputDialog.getItem(self,"Изменить статус","Новый статус:",labels,0,False)
        if not ok:return
        target=options[labels.index(choice)]; reason=""
        if target=="cancelled":
            reason,ok=QInputDialog.getText(self,"Отмена заказа","Причина отмены:")
            if not ok:return
        try:self.service.transition(row["id"],target,reason=reason)
        except Exception as exc:QMessageBox.warning(self,"Ошибка перехода",str(exc)); return
        try:
            saved=OrderPrintService(self.conn).autosave(row["id"])
            if saved:QMessageBox.information(self,"Автосохранение PDF",f"PDF сохранён: {saved}")
        except Exception as exc:QMessageBox.warning(self,"Автосохранение PDF",str(exc))
        self.refresh()
        self.orders_changed.emit()
