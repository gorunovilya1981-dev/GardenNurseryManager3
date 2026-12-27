"""Страница реквизитов организации и параметров печати."""
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QFormLayout,QLineEdit,QTextEdit,QDoubleSpinBox,
    QCheckBox,QPushButton,QFileDialog,QMessageBox,QLabel)
from ...services.settings_service import SettingsService

FIELDS = (
    ("company_name", "Организация / ИП"), ("company_inn", "ИНН / КПП"),
    ("company_address", "Адрес"), ("company_phone", "Телефон"),
    ("company_email", "Email"), ("logo_path", "Путь к логотипу"),
    ("pdf_autosave_dir", "Папка автосохранения PDF"), ("default_manager", "Менеджер по умолчанию"),
)

class SettingsPage(QWidget):
    """Редактирует настройки компании, скидок и печати."""
    def __init__(self, conn, parent=None):
        super().__init__(parent)
        self.service = SettingsService(conn)
        root = QVBoxLayout(self)
        title = QLabel("Настройки")
        title.setStyleSheet("font-size:20pt;font-weight:bold;color:#234b2b")
        from ..widgets.plant_library import configure
        from PySide6.QtWidgets import QHBoxLayout
        header = QHBoxLayout()
        header.addWidget(title, 1)
        library = QPushButton("Библиотека контента…")
        library.clicked.connect(lambda: configure(self, conn))
        header.addWidget(library)
        root.addLayout(header)
        form = QFormLayout()
        root.addLayout(form)
        self.inputs = {}
        for key, label in FIELDS:
            edit = QLineEdit(self.service.get(key, "") or "")
            self.inputs[key] = edit
            form.addRow(label, edit)
        self.logo_button = QPushButton("Выбрать логотип…")
        self.logo_button.clicked.connect(lambda: self._choose_file("logo_path", "Изображения (*.png *.jpg *.jpeg)"))
        form.addRow("", self.logo_button)
        self.dir_button = QPushButton("Выбрать папку…")
        self.dir_button.clicked.connect(self._choose_directory)
        form.addRow("", self.dir_button)
        self.footer = QTextEdit()
        self.footer.setMaximumHeight(80)
        self.footer.setPlainText(self.service.get("print_footer_text", "") or "")
        form.addRow("Текст внизу документа", self.footer)
        self.max_discount = QDoubleSpinBox()
        self.max_discount.setRange(0, 100)
        self.max_discount.setDecimals(2)
        self.max_discount.setValue(float(self.service.max_discount_percent()))
        form.addRow("Максимальная скидка, %", self.max_discount)
        self.autosave = QCheckBox("Автоматически сохранять PDF заказа")
        self.autosave.setChecked(self.service.get("pdf_autosave_enabled", "0") == "1")
        form.addRow("", self.autosave)
        save = QPushButton("Сохранить настройки")
        save.clicked.connect(self.save)
        root.addWidget(save)
        root.addStretch()

    def _choose_file(self, key, file_filter):
        path, _ = QFileDialog.getOpenFileName(self, "Выберите файл", "", file_filter)
        if path:
            self.inputs[key].setText(path)

    def _choose_directory(self):
        path = QFileDialog.getExistingDirectory(self, "Папка автосохранения PDF")
        if path:
            self.inputs["pdf_autosave_dir"].setText(path)

    def save(self):
        try:
            for key, edit in self.inputs.items():
                self.service.set(key, edit.text().strip())
            self.service.set("print_footer_text", self.footer.toPlainText().strip())
            self.service.set("max_discount_percent", self.max_discount.value())
            self.service.set("pdf_autosave_enabled", int(self.autosave.isChecked()))
            QMessageBox.information(self, "Настройки", "Настройки сохранены.")
        except Exception as exc:
            QMessageBox.warning(self, "Ошибка", f"Не удалось сохранить настройки: {exc}")
