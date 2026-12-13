"""Страница покупателей с поиском, архивированием и адресами."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLineEdit,QPushButton,QTableView,QMessageBox,QFileDialog,QCheckBox,QHeaderView,QAbstractItemView
from ...services.customer_service import CustomerService
from ..widgets.customer_form import CustomerForm
from ..widgets.table_model import RecordsModel
class CustomersPage(QWidget):
    orders_requested = Signal(int)

    def __init__(self,conn,parent=None):
        super().__init__(parent); self.service=CustomerService(conn); self.conn=conn
        root=QVBoxLayout(self); title=QLabelProxy("Покупатели"); root.addWidget(title)
        bar=QHBoxLayout(); self.search=QLineEdit(); self.search.setPlaceholderText("Поиск по ФИО, телефону, email или адресу…"); self.search.textChanged.connect(self.refresh); bar.addWidget(self.search,1)
        self.archived=QCheckBox("Показывать архив"); self.archived.stateChanged.connect(self.refresh); bar.addWidget(self.archived)
        for label,slot in [("＋ Добавить",self.add),("Редактировать",self.edit),("Заказы покупателя",self.open_orders),("В архив",self.archive),("Экспорт CSV",self.export)]:
            b=QPushButton(label); b.clicked.connect(slot); bar.addWidget(b)
        root.addLayout(bar); self.model=RecordsModel([("full_name","Покупатель"),("phone","Телефон"),("primary_address","Основной адрес"),("email","Email"),("client_type_label","Тип"),("personal_discount_pct","Скидка, %"),("archive_label","Архив")]); self.table=QTableView(); self.table.setModel(self.model); self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection); self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive);self.table.horizontalHeader().setStretchLastSection(False); self.table.horizontalHeader().setMinimumSectionSize(70); root.addWidget(self.table,1); self.refresh()
    def selected(self):
        idx=self.table.currentIndex(); return self.model.rows[idx.row()] if idx.isValid() and idx.row()<len(self.model.rows) else None
    def refresh(self,*_):
        rows=self.service.search(self.search.text().strip(),self.archived.isChecked())
        labels={"individual":"Физлицо","company":"Юрлицо"}
        self.model.set_rows([dict(row)|{"client_type_label":labels.get(row["client_type"],row["client_type"]),
            "archive_label":"Да" if row["is_archived"] else "Нет"} for row in rows])
    def add(self):
        dlg=CustomerForm(self, conn=self.conn)
        if dlg.exec():
            try:
                data=dlg.data(); duplicates=self.service.find_duplicates(data["phone"])
                if duplicates and QMessageBox.question(self,"Возможный дубль",f"Найдено совпадений по телефону: {len(duplicates)}. Всё равно сохранить?")!=QMessageBox.StandardButton.Yes:return
                addresses=data.pop("addresses")
                customer_id=self.service.save(data)
                self.service.replace_addresses(customer_id, addresses)
                self.refresh()
            except Exception as exc: QMessageBox.warning(self,"Ошибка",str(exc))
    def edit(self):
        row=self.selected()
        if not row:return
        dlg=CustomerForm(self,row,self.conn)
        if dlg.exec():
            try:
                data=dlg.data()
                addresses=data.pop("addresses")
                self.service.save(data,row["id"])
                self.service.replace_addresses(row["id"], addresses)
                self.refresh()
            except Exception as exc: QMessageBox.warning(self,"Ошибка",str(exc))
    def open_orders(self):
        row = self.selected()
        if row:
            self.orders_requested.emit(int(row["id"]))
    def archive(self):
        row=self.selected()
        if row and QMessageBox.question(self,"Архив","Переместить покупателя в архив?")==QMessageBox.StandardButton.Yes:self.service.archive(row["id"]); self.refresh()
    def export(self):
        path,_=QFileDialog.getSaveFileName(self,"Экспорт покупателей","customers.csv","CSV (*.csv)")
        if path:
            try:self.service.export_csv(path); QMessageBox.information(self,"Экспорт","Список покупателей сохранён.")
            except Exception as exc: QMessageBox.warning(self,"Ошибка",str(exc))
class QLabelProxy(QWidget):
    def __init__(self,text):
        super().__init__(); from PySide6.QtWidgets import QHBoxLayout,QLabel; l=QHBoxLayout(self); l.setContentsMargins(0,0,0,4); x=QLabel(text); x.setStyleSheet("font-size:20pt;font-weight:bold;color:#234b2b"); l.addWidget(x)
