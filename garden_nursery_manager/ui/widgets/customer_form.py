"""Диалог создания и редактирования покупателя."""
from PySide6.QtWidgets import QDialog,QVBoxLayout,QFormLayout,QLineEdit,QComboBox,QDoubleSpinBox,QTextEdit,QDialogButtonBox,QMessageBox
class CustomerForm(QDialog):
    def __init__(self,parent=None,customer=None):
        super().__init__(parent); self.setWindowTitle("Покупатель"); self.resize(460,500); self.customer=customer
        root=QVBoxLayout(self); form=QFormLayout(); root.addLayout(form)
        self.name=QLineEdit(customer["full_name"] if customer else ""); self.phone=QLineEdit(customer["phone"] if customer else "")
        self.email=QLineEdit(customer["email"] or "" if customer else "")
        self.kind=QComboBox(); self.kind.addItem("Физическое лицо","individual"); self.kind.addItem("Юридическое лицо","company")
        self.inn=QLineEdit(customer["inn"] or "" if customer else "")
        self.discount=QDoubleSpinBox(); self.discount.setRange(0,50); self.discount.setSuffix(" %"); self.discount.setDecimals(2); self.discount.setValue(float(customer["personal_discount_pct"] or 0) if customer else 0)
        self.comment=QTextEdit(); self.comment.setMaximumHeight(90); self.comment.setPlainText(customer["comment"] or "" if customer else "")
        form.addRow("ФИО / организация *",self.name); form.addRow("Телефон *",self.phone); form.addRow("Email",self.email); form.addRow("Тип",self.kind); form.addRow("ИНН",self.inn); form.addRow("Персональная скидка",self.discount); form.addRow("Комментарий",self.comment)
        if customer: self.kind.setCurrentIndex(max(0,self.kind.findData(customer["client_type"])))
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel); buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); root.addWidget(buttons)
    def accept(self):
        if not self.name.text().strip() or not self.phone.text().strip(): QMessageBox.warning(self,"Проверка","Укажите ФИО и телефон."); return
        if self.kind.currentData()=="company" and not self.inn.text().strip(): QMessageBox.warning(self,"Проверка","Для организации укажите ИНН."); return
        super().accept()
    def data(self):
        return {"full_name":self.name.text().strip(),"phone":self.phone.text().strip(),"email":self.email.text().strip(),"client_type":self.kind.currentData(),"inn":self.inn.text().strip(),"personal_discount_pct":self.discount.value(),"comment":self.comment.toPlainText().strip()}
