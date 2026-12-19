"""Диалог создания и редактирования покупателя вместе с адресами."""
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QFormLayout, QLineEdit, QComboBox,
    QDoubleSpinBox, QTextEdit, QDialogButtonBox, QMessageBox,
    QGroupBox, QHBoxLayout, QListWidget, QPushButton, QInputDialog,
)


class CustomerForm(QDialog):
    def __init__(self, parent=None, customer=None, conn=None):
        super().__init__(parent)
        self.setWindowTitle("Покупатель")
        self.resize(500, 620)
        self.customer = customer
        self.conn = conn
        self.addresses = []
        if customer and conn is not None:
            rows = conn.execute(
                "SELECT id, address, is_primary FROM customer_addresses "
                "WHERE customer_id=? ORDER BY is_primary DESC, id",
                (customer["id"],),
            ).fetchall()
            self.addresses = [
                {"id": row["id"], "address": row["address"],
                 "is_primary": bool(row["is_primary"])}
                for row in rows
            ]

        root = QVBoxLayout(self)
        form = QFormLayout()
        root.addLayout(form)
        self.name = QLineEdit(customer["full_name"] if customer else "")
        self.phone = QLineEdit(customer["phone"] if customer else "")
        self.email = QLineEdit((customer["email"] or "") if customer else "")
        self.kind = QComboBox()
        self.kind.addItem("Физическое лицо", "individual")
        self.kind.addItem("Юридическое лицо", "company")
        self.inn = QLineEdit((customer["inn"] or "") if customer else "")
        self.discount = QDoubleSpinBox()
        self.discount.setRange(0, 100)
        self.discount.setToolTip("При оформлении заказа применяется максимальная процентная скидка из настроек")
        self.discount.setSuffix(" %")
        self.discount.setDecimals(2)
        self.discount.setValue(float(customer["personal_discount_pct"] or 0) if customer else 0)
        self.comment = QTextEdit()
        self.comment.setMaximumHeight(75)
        self.comment.setPlainText((customer["comment"] or "") if customer else "")
        form.addRow("ФИО / организация *", self.name)
        form.addRow("Телефон *", self.phone)
        form.addRow("Email", self.email)
        form.addRow("Тип", self.kind)
        form.addRow("ИНН", self.inn)
        form.addRow("Персональная скидка", self.discount)
        form.addRow("Комментарий", self.comment)
        if customer:
            self.kind.setCurrentIndex(max(0, self.kind.findData(customer["client_type"])))

        address_group = QGroupBox("Адреса покупателя")
        address_layout = QVBoxLayout(address_group)
        self.address_list = QListWidget()
        address_layout.addWidget(self.address_list)
        address_actions = QHBoxLayout()
        add_address = QPushButton("Добавить")
        remove_address = QPushButton("Удалить")
        primary_address = QPushButton("Сделать основным")
        address_actions.addWidget(add_address)
        address_actions.addWidget(remove_address)
        address_actions.addWidget(primary_address)
        address_layout.addLayout(address_actions)
        root.addWidget(address_group)
        add_address.clicked.connect(self.add_address)
        remove_address.clicked.connect(self.remove_address)
        primary_address.clicked.connect(self.set_primary_address)
        self.refresh_addresses()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def refresh_addresses(self):
        self.address_list.clear()
        for address in self.addresses:
            prefix = "★ " if address["is_primary"] else ""
            self.address_list.addItem(prefix + address["address"])

    def add_address(self):
        value, ok = QInputDialog.getText(self, "Адрес покупателя", "Введите адрес:")
        value = value.strip()
        if ok and value:
            self.addresses.append({
                "id": None, "address": value,
                "is_primary": not any(item["is_primary"] for item in self.addresses),
            })
            self.refresh_addresses()

    def remove_address(self):
        index = self.address_list.currentRow()
        if index < 0:
            return
        was_primary = self.addresses[index]["is_primary"]
        self.addresses.pop(index)
        if was_primary and self.addresses:
            self.addresses[0]["is_primary"] = True
        self.refresh_addresses()

    def set_primary_address(self):
        index = self.address_list.currentRow()
        if index < 0:
            return
        for address_index, address in enumerate(self.addresses):
            address["is_primary"] = address_index == index
        self.refresh_addresses()
        self.address_list.setCurrentRow(index)

    def accept(self):
        if not self.name.text().strip() or not self.phone.text().strip():
            QMessageBox.warning(self, "Проверка", "Укажите ФИО и телефон.")
            return
        if self.kind.currentData() == "company" and not self.inn.text().strip():
            QMessageBox.warning(self, "Проверка", "Для организации укажите ИНН.")
            return
        super().accept()

    def data(self):
        return {
            "full_name": self.name.text().strip(),
            "phone": self.phone.text().strip(),
            "email": self.email.text().strip(),
            "client_type": self.kind.currentData(),
            "inn": self.inn.text().strip(),
            "personal_discount_pct": self.discount.value(),
            "comment": self.comment.toPlainText().strip(),
            "addresses": [dict(address) for address in self.addresses],
        }
