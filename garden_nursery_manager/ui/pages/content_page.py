"""Раздел «Контент»: черновики публикаций, календарь недели и паспорта сортов."""
import shutil
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from PySide6.QtCore import QThread, Qt, QDate, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDateEdit, QDialog,
    QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
    QInputDialog, QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QTableView, QTabWidget, QVBoxLayout, QWidget)
from ...domain import DELIVERY_STATUSES, MAX_POST_PHOTOS, PASSPORT_FIELDS, PLATFORMS, POST_KINDS, POST_STATUSES
from ...db.connection import Database
from ...services.calendar_service import week_overview, week_start
from ...services.content_service import ContentService
from ...services.content_settings import load_content_settings, save_content_settings
from ...services.delivery_service import DeliveryService
from ...services.passport_service import get_passport, list_species, save_passport, set_priority
from ...services.max_publisher import MaxPublisher, find_channel
from ...services.platform_settings import (MAX_TOKEN, TELEGRAM_TOKEN, VK_TOKEN, load_max_settings, load_telegram_settings, load_vk_settings,
    max_token, save_max_settings, save_telegram_settings, save_vk_settings, telegram_token, vk_token)
from ...services.prompt_builder import build_prompt
from ...services.publisher import PublishError, redact_secret
from ...services.secret_store import KeyringSecretStore, SecretStoreError
from ...services.telegram_publisher import TelegramPublisher
from ...services.vk_publisher import VkPublisher
from ..widgets.table_model import RecordsModel

DAYS = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")


def _table(model: RecordsModel) -> QTableView:
    table = QTableView()
    table.setModel(model)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    header.setStretchLastSection(True)
    header.setMinimumSectionSize(70)
    return table


def _selected(table: QTableView, model: RecordsModel):
    index = table.currentIndex()
    return model.rows[index.row()] if index.isValid() and index.row() < len(model.rows) else None


def _ru_date(value) -> str:
    return date.fromisoformat(value).strftime("%d.%m.%Y") if value else "—"


class PassportDialog(QDialog):
    """Паспорт сорта: шесть полей и отметка «проверено»."""
    def __init__(self, conn, species_id, parent=None):
        super().__init__(parent)
        self.conn, self.species_id = conn, species_id
        data = get_passport(conn, species_id) or {}
        self.setWindowTitle("Паспорт сорта: " + (data.get("name") or ""))
        self.resize(540, 660)
        root = QVBoxLayout(self)
        form = QFormLayout()
        root.addLayout(form)
        self.edits = {}
        for key, label in PASSPORT_FIELDS:
            edit = QPlainTextEdit(data.get(key) or "")
            edit.setFixedHeight(66)
            self.edits[key] = edit
            form.addRow(label, edit)
        self.verified = QCheckBox("Проверено мной: можно использовать в публикациях")
        self.verified.setChecked(bool(data.get("passport_verified")))
        root.addWidget(self.verified)
        hint = QLabel("Пока паспорт не отмечен проверенным, его сведения не попадают в запросы к ИИ-сервису.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#68776a")
        root.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Сохранить")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def save(self):
        try:
            save_passport(self.conn, self.species_id, {k: e.toPlainText() for k, e in self.edits.items()}, self.verified.isChecked())
        except ValueError as exc:
            QMessageBox.warning(self, "Паспорт не сохранён", str(exc))
            return
        self.accept()


class NewDraftDialog(QDialog):
    """Тип публикации, дата и тема нового черновика."""
    def __init__(self, parent=None, day: date | None = None):
        super().__init__(parent)
        self.setWindowTitle("Новый черновик")
        self.resize(460, 200)
        root = QVBoxLayout(self)
        form = QFormLayout()
        root.addLayout(form)
        self.kind = QComboBox()
        for key, label in POST_KINDS.items():
            self.kind.addItem(label, key)
        self.day = QDateEdit()
        self.day.setCalendarPopup(True)
        self.day.setDisplayFormat("dd.MM.yyyy")
        d = day or date.today()
        self.day.setDate(QDate(d.year, d.month, d.day))
        self.topic = QLineEdit()
        self.topic.setPlaceholderText("о чём написать; для личной публикации обязательно")
        form.addRow("Тип", self.kind)
        form.addRow("Дата", self.day)
        form.addRow("Тема", self.topic)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Создать черновик")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def values(self):
        return self.kind.currentData(), self.day.date().toString("yyyy-MM-dd"), self.topic.text().strip()


class PlantsPickerDialog(QDialog):
    """Выбор позиций для публикации с поиском по названию."""
    def __init__(self, conn, selected_ids, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Позиции публикации")
        self.resize(520, 560)
        root = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Поиск по названию…")
        self.search.textChanged.connect(self.filter)
        root.addWidget(self.search)
        self.list = QListWidget()
        chosen = set(selected_ids)
        for row in conn.execute("SELECT id,name,pot,status FROM plants WHERE is_archived=0 ORDER BY name"):
            item = QListWidgetItem(f"{row['name']} • {row['status']}")
            item.setData(Qt.ItemDataRole.UserRole, row["id"])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if row["id"] in chosen else Qt.CheckState.Unchecked)
            self.list.addItem(item)
        root.addWidget(self.list, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def filter(self, text):
        needle = text.strip().casefold()
        for i in range(self.list.count()):
            item = self.list.item(i)
            item.setHidden(bool(needle) and needle not in item.text().casefold())

    def selected_ids(self):
        return [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.CheckState.Checked]


class PromptDialog(QDialog):
    """Показывает собранный запрос и копирует его в буфер обмена."""
    def __init__(self, text, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Запрос к ИИ-сервису")
        self.resize(720, 640)
        root = QVBoxLayout(self)
        self.view = QPlainTextEdit(text)
        self.view.setReadOnly(True)
        root.addWidget(self.view, 1)
        row = QHBoxLayout()
        copy = QPushButton("Копировать")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(self.view.toPlainText()))
        close = QPushButton("Закрыть")
        close.setObjectName("secondary")
        close.clicked.connect(self.accept)
        row.addWidget(copy)
        row.addWidget(close)
        row.addStretch()
        root.addLayout(row)


class TextSettingsDialog(QDialog):
    """Контакт для заказов, правила стиля и примеры публикаций для запроса к ИИ."""
    def __init__(self, conn, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.setWindowTitle("Настройки текстов")
        self.resize(640, 640)
        current = load_content_settings(conn)
        root = QVBoxLayout(self)
        form = QFormLayout()
        root.addLayout(form)
        self.contact = QLineEdit(current["contact"])
        self.style = QPlainTextEdit(current["style"])
        self.examples = QPlainTextEdit(current["examples"])
        self.examples.setPlaceholderText("Вставьте две-три свои удачные публикации: из них берётся только стиль")
        form.addRow("Контакт для заказов", self.contact)
        form.addRow("Правила стиля", self.style)
        form.addRow("Примеры публикаций", self.examples)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def save(self):
        save_content_settings(self.conn, self.contact.text(), self.style.toPlainText(), self.examples.toPlainText())
        self.accept()


class _ConnectionCheckWorker(QThread):
    def __init__(self, publisher, token, parent):
        super().__init__(parent)
        self.publisher, self.token = publisher, token
        self.result = None
        self.error = ""

    def run(self):
        try:
            self.result = self.publisher.check()
        except (ValueError, PublishError) as exc:
            self.error = redact_secret(exc, self.token)
        except Exception:
            self.error = "Не удалось получить ответ от площадки"


class _ConnectionCheckDialog(QDialog):
    """Показывает ход проверки, пока сетевой запрос выполняется в другом потоке."""

    def __init__(self, publisher, token, parent):
        super().__init__(parent)
        self.setWindowTitle("Проверка подключения")
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Проверяются подключение и права на площадке…"))
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        layout.addWidget(self.progress)
        self.worker = _ConnectionCheckWorker(publisher, token, self)
        self.worker.finished.connect(self._finish_check)

    def _finish_check(self):
        self.progress.setRange(0, 1)
        self.accept()

    def reject(self):
        if not self.worker.isRunning():
            super().reject()

    def check(self):
        self.worker.start()
        self.exec()
        self.worker.wait()
        result, error = self.worker.result, self.worker.error
        self.deleteLater()
        if error:
            raise PublishError(error)
        return result


class VkSettingsDialog(QDialog):
    """Сообщество VK и токен администратора для автоматической публикации."""
    def __init__(self, conn, secrets, parent=None):
        super().__init__(parent)
        self.conn, self.secrets = conn, secrets
        self.setWindowTitle("Настройки VK")
        self.resize(620, 480)
        current = load_vk_settings(conn)
        root = QVBoxLayout(self)
        help_text = QLabel(
            "Публиковать на стену сообщества через API можно только токеном пользователя-администратора с правами wall и photos "
            "(токен самого сообщества VK для этого не принимает). Токен хранится в диспетчере учётных данных Windows, "
            "не в базе и не в резервных копиях; относитесь к нему как к паролю. "
            "Если токен получить не удаётся, используйте ручной режим: кнопки «Подготовить вручную» и «Отметить опубликованным…».")
        help_text.setWordWrap(True)
        help_text.setStyleSheet("color:#68776a")
        root.addWidget(help_text)
        form = QFormLayout()
        root.addLayout(form)
        self.group = QLineEdit(current["group_id"])
        self.api_base = QLineEdit(current["api_base"])
        self.token = QLineEdit()
        self.token.setEchoMode(QLineEdit.EchoMode.Password)
        self.token_state = QLabel()
        form.addRow("Номер сообщества", self.group)
        form.addRow("Адрес API", self.api_base)
        form.addRow("Токен", self.token)
        form.addRow("", self.token_state)
        self.refresh_state()
        row = QHBoxLayout()
        for text, slot, secondary in (("Проверить", self.check, False), ("Сохранить", self.save, False),
                                      ("Удалить токен", self.delete_token, True), ("Закрыть", self.reject, True)):
            button = QPushButton(text)
            if secondary:
                button.setObjectName("secondary")
            button.clicked.connect(lambda _=False, s=slot: s())
            row.addWidget(button)
        row.addStretch()
        root.addLayout(row)

    def refresh_state(self):
        try:
            stored = vk_token(self.secrets)
        except SecretStoreError as exc:
            self.token_state.setText(str(exc))
            return
        self.token_state.setText("Токен сохранён. Поле ниже оставьте пустым, чтобы не менять." if stored else "Токен не задан: автоматическая публикация недоступна.")

    def _token(self):
        entered = self.token.text().strip()
        return entered or vk_token(self.secrets)

    def check(self):
        try:
            token = self._token()
            if not token:
                QMessageBox.warning(self, "Проверка", "Сначала введите токен")
                return
            publisher = VkPublisher(token, self.group.text(), api_base=self.api_base.text().strip() or load_vk_settings(self.conn)["api_base"])
            info = _ConnectionCheckDialog(publisher, token, self).check()
        except (ValueError, PublishError, SecretStoreError) as exc:
            QMessageBox.warning(self, "Проверка не пройдена", str(exc))
            return
        QMessageBox.information(self, "Токен работает", f"Пользователь: {info['user']}\nСообщество: {info['group']}\nЗагрузка фото доступна. "
                                "Права на публикацию записи проверяются первой публикацией.")

    def save(self):
        try:
            save_vk_settings(self.conn, self.group.text(), self.api_base.text())
            if self.token.text().strip():
                self.secrets.set(VK_TOKEN, self.token.text().strip())
        except (ValueError, SecretStoreError) as exc:
            QMessageBox.warning(self, "Не сохранено", str(exc))
            return
        self.token.clear()
        self.accept()

    def delete_token(self):
        try:
            self.secrets.delete(VK_TOKEN)
        except SecretStoreError as exc:
            QMessageBox.warning(self, "Токен не удалён", str(exc))
            return
        self.refresh_state()


class TelegramSettingsDialog(QDialog):
    """Канал Telegram, токен бота и необязательные прокси или зеркало API."""
    def __init__(self, conn, secrets, parent=None):
        super().__init__(parent)
        self.conn, self.secrets = conn, secrets
        self.setWindowTitle("Настройки Telegram")
        self.resize(640, 520)
        current = load_telegram_settings(conn)
        root = QVBoxLayout(self)
        help_text = QLabel(
            "Создайте бота у @BotFather и добавьте его в канал администратором с правом публикации сообщений. "
            "Токен бота хранится в диспетчере учётных данных Windows, не в базе и не в резервных копиях. "
            "Если Telegram у вас работает только через VPN, включите его перед отправкой или укажите прокси либо зеркало API. "
            "Telegram не защищает от повторной отправки, поэтому при обрыве связи результат помечается неизвестным: проверьте канал.")
        help_text.setWordWrap(True)
        help_text.setStyleSheet("color:#68776a")
        root.addWidget(help_text)
        form = QFormLayout()
        root.addLayout(form)
        self.chat = QLineEdit(current["chat"])
        self.chat.setPlaceholderText("@имя_канала или -100…")
        self.api_base = QLineEdit(current["api_base"])
        self.proxy = QLineEdit(current["proxy"])
        self.proxy.setPlaceholderText("необязательно: http://хост:порт или socks5://хост:порт")
        self.token = QLineEdit()
        self.token.setEchoMode(QLineEdit.EchoMode.Password)
        self.token_state = QLabel()
        form.addRow("Канал", self.chat)
        form.addRow("Адрес API", self.api_base)
        form.addRow("Прокси", self.proxy)
        form.addRow("Токен бота", self.token)
        form.addRow("", self.token_state)
        self.refresh_state()
        row = QHBoxLayout()
        for text, slot, secondary in (("Проверить", self.check, False), ("Сохранить", self.save, False),
                                      ("Удалить токен", self.delete_token, True), ("Закрыть", self.reject, True)):
            button = QPushButton(text)
            if secondary:
                button.setObjectName("secondary")
            button.clicked.connect(lambda _=False, s=slot: s())
            row.addWidget(button)
        row.addStretch()
        root.addLayout(row)

    def refresh_state(self):
        try:
            stored = telegram_token(self.secrets)
        except SecretStoreError as exc:
            self.token_state.setText(str(exc))
            return
        self.token_state.setText("Токен сохранён. Поле ниже оставьте пустым, чтобы не менять." if stored else "Токен не задан: автоматическая публикация недоступна.")

    def check(self):
        try:
            token = self.token.text().strip() or telegram_token(self.secrets)
            if not token:
                QMessageBox.warning(self, "Проверка", "Сначала введите токен бота")
                return
            publisher = TelegramPublisher(token, self.chat.text(), api_base=self.api_base.text().strip() or load_telegram_settings(self.conn)["api_base"],
                                          proxy=self.proxy.text().strip())
            info = _ConnectionCheckDialog(publisher, token, self).check()
        except (ValueError, PublishError, SecretStoreError) as exc:
            QMessageBox.warning(self, "Проверка не пройдена", str(exc))
            return
        QMessageBox.information(self, "Бот работает", f"Бот: @{info['bot']}\nКанал: {info['chat']}\nБот может публиковать сообщения.")

    def save(self):
        try:
            save_telegram_settings(self.conn, self.chat.text(), self.api_base.text(), self.proxy.text())
            if self.token.text().strip():
                self.secrets.set(TELEGRAM_TOKEN, self.token.text().strip())
        except (ValueError, SecretStoreError) as exc:
            QMessageBox.warning(self, "Не сохранено", str(exc))
            return
        self.token.clear()
        self.accept()

    def delete_token(self):
        try:
            self.secrets.delete(TELEGRAM_TOKEN)
        except SecretStoreError as exc:
            QMessageBox.warning(self, "Токен не удалён", str(exc))
            return
        self.refresh_state()


class _FinderWorker(QThread):
    done = Signal(object, str)

    def __init__(self, token, api_base, ca_bundle, seconds):
        super().__init__()
        self.args, self.cancel_flag = (token, api_base, ca_bundle, seconds), False

    def run(self):
        token, api_base, ca_bundle, seconds = self.args
        try:
            result = find_channel(token, api_base=api_base, ca_bundle=ca_bundle, seconds=seconds,
                                  cancelled=lambda: self.cancel_flag, poll=4)
        except (PublishError, ValueError) as exc:
            self.done.emit(None, str(exc))
            return
        self.done.emit(result, "")


class ChannelFinderDialog(QDialog):
    """Ждёт, пока бота добавят в канал Max: API не отдаёт список каналов, номер приходит только в событии."""
    def __init__(self, token, api_base, ca_bundle, parent=None, seconds=120):
        super().__init__(parent)
        self.setWindowTitle("Поиск канала Max")
        self.resize(520, 220)
        self.found, self.error, self.thread = None, "", None
        root = QVBoxLayout(self)
        self.label = QLabel(f"Откройте канал в Max и добавьте бота администратором с правом публиковать посты "
                            f"(если бот уже добавлен, измените его права). Приложение ждёт это событие до {seconds} секунд.")
        self.label.setWordWrap(True)
        root.addWidget(self.label)
        cancel = QPushButton("Отмена")
        cancel.setObjectName("secondary")
        cancel.clicked.connect(self.reject)
        root.addWidget(cancel)
        self.worker = _FinderWorker(token, api_base, ca_bundle, seconds)

    def start(self):
        self.thread = self.worker
        self.worker.done.connect(self._finish)
        self.thread.finished.connect(self._finish_cancel)
        self.thread.start()

    def exec(self):
        self.start()
        return super().exec()

    def _finish(self, result, error):
        self.found, self.error = result, error
        if self.thread:
            self.thread.quit()
        if self.worker.cancel_flag:
            self.found, self.error = None, ""
            if not self.thread or not self.thread.isRunning():
                super().reject()
            return
        if result:
            self.accept()
        else:
            self.label.setText(error or "Канал не найден за отведённое время: попробуйте ещё раз.")

    def done_searching(self) -> bool:
        return not (self.thread and self.thread.isRunning())

    def _finish_cancel(self):
        if self.worker.cancel_flag:
            super().reject()

    def reject(self):
        self.worker.cancel_flag = True
        if self.thread and self.thread.isRunning():
            self.label.setText("Завершается текущий запрос…")
            return
        super().reject()

    def accept(self):
        if self.thread:
            self.thread.wait(12000)
        super().accept()


class MaxSettingsDialog(QDialog):
    """Канал Max, токен бота и необязательный файл сертификатов."""
    def __init__(self, conn, secrets, parent=None):
        super().__init__(parent)
        self.conn, self.secrets = conn, secrets
        self.setWindowTitle("Настройки Max")
        self.resize(660, 560)
        current = load_max_settings(conn)
        root = QVBoxLayout(self)
        help_text = QLabel(
            "Бота для канала создаёт организация, ИП или самозанятый на business.max.ru (проверка занимает до двух суток). "
            "Добавьте бота администратором канала с правом публиковать посты и вставьте его токен. Токен хранится в диспетчере "
            "учётных данных Windows. Max использует сертификат Минцифры: он должен быть в доверенных сертификатах Windows, "
            "либо укажите файл сертификатов (.pem). Номер канала кнопка «Найти канал» определит сама.")
        help_text.setWordWrap(True)
        help_text.setStyleSheet("color:#68776a")
        root.addWidget(help_text)
        form = QFormLayout()
        root.addLayout(form)
        self.chat = QLineEdit(current["chat_id"])
        self.chat.setPlaceholderText("номер канала, например -72012345678901")
        self.api_base = QLineEdit(current["api_base"])
        self.ca_bundle = QLineEdit(current["ca_bundle"])
        self.ca_bundle.setPlaceholderText("необязательно: путь к файлу .pem")
        self.token = QLineEdit()
        self.token.setEchoMode(QLineEdit.EchoMode.Password)
        self.token_state = QLabel()
        form.addRow("Номер канала", self.chat)
        form.addRow("Адрес API", self.api_base)
        form.addRow("Сертификаты", self.ca_bundle)
        form.addRow("Токен бота", self.token)
        form.addRow("", self.token_state)
        self.refresh_state()
        row = QHBoxLayout()
        for text, slot, secondary in (("Найти канал…", self.find, False), ("Проверить", self.check, False), ("Сохранить", self.save, False),
                                      ("Удалить токен", self.delete_token, True), ("Закрыть", self.reject, True)):
            button = QPushButton(text)
            if secondary:
                button.setObjectName("secondary")
            button.clicked.connect(lambda _=False, s=slot: s())
            row.addWidget(button)
        row.addStretch()
        root.addLayout(row)

    def refresh_state(self):
        try:
            stored = max_token(self.secrets)
        except SecretStoreError as exc:
            self.token_state.setText(str(exc))
            return
        self.token_state.setText("Токен сохранён. Поле ниже оставьте пустым, чтобы не менять." if stored else "Токен не задан: автоматическая публикация недоступна.")

    def _token(self):
        return self.token.text().strip() or max_token(self.secrets)

    def _api_base(self):
        return self.api_base.text().strip() or load_max_settings(self.conn)["api_base"]

    def find(self):
        try:
            token = self._token()
        except SecretStoreError as exc:
            QMessageBox.warning(self, "Токен", str(exc))
            return
        if not token:
            QMessageBox.warning(self, "Поиск канала", "Сначала введите токен бота")
            return
        finder = ChannelFinderDialog(token, self._api_base(), self.ca_bundle.text().strip(), self)
        if finder.exec() and finder.found:
            self.chat.setText(str(finder.found["chat_id"]))
            QMessageBox.information(self, "Канал найден", f"Канал: {finder.found['title'] or 'без названия'}\nНомер: {finder.found['chat_id']}\n"
                                    "Нажмите «Сохранить».")
        elif finder.error:
            QMessageBox.warning(self, "Поиск канала", finder.error)

    def check(self):
        try:
            token = self._token()
            if not token:
                QMessageBox.warning(self, "Проверка", "Сначала введите токен бота")
                return
            publisher = MaxPublisher(token, self.chat.text(), api_base=self._api_base(), ca_bundle=self.ca_bundle.text().strip())
            info = _ConnectionCheckDialog(publisher, token, self).check()
        except (ValueError, PublishError, SecretStoreError) as exc:
            QMessageBox.warning(self, "Проверка не пройдена", str(exc))
            return
        QMessageBox.information(self, "Бот работает", f"Бот: {info['bot']}\nКанал: {info['chat']}\nБот может публиковать посты.")

    def save(self):
        try:
            save_max_settings(self.conn, self.chat.text(), self.api_base.text(), self.ca_bundle.text())
            if self.token.text().strip():
                self.secrets.set(MAX_TOKEN, self.token.text().strip())
        except (ValueError, SecretStoreError) as exc:
            QMessageBox.warning(self, "Не сохранено", str(exc))
            return
        self.token.clear()
        self.accept()

    def delete_token(self):
        try:
            self.secrets.delete(MAX_TOKEN)
        except SecretStoreError as exc:
            QMessageBox.warning(self, "Токен не удалён", str(exc))
            return
        self.refresh_state()


class _DeliveryWorker(QThread):
    """Выполняет сетевые запросы со своим соединением SQLite вне потока Qt."""

    def __init__(self, path, publishers, post_id, platform, confirm_unknown, parent):
        super().__init__(parent)
        self.path, self.publishers, self.post_id = path, publishers, post_id
        self.platform, self.confirm_unknown = platform, confirm_unknown
        self.result = None
        self.error = ""

    def run(self):
        database = None
        try:
            database = Database(self.path)
            service = DeliveryService(database.connection, self.publishers)
            if self.platform:
                self.result = service.publish(self.post_id, self.platform, self.confirm_unknown)
            else:
                self.result = service.publish_all(self.post_id)
        except ValueError as exc:
            self.error = str(exc)
        except Exception:
            self.error = "Не удалось завершить отправку. Проверьте её статус и площадку перед повтором."
        finally:
            if database is not None:
                database.close()


class ContentPage(QWidget):
    """Черновики → «Копировать запрос» → вставка ответа → утверждение; календарь недели; паспорта сортов."""
    def __init__(self, conn: sqlite3.Connection, photos_dir, parent=None, secrets=None):
        super().__init__(parent)
        self.conn, self.photos_dir = conn, Path(photos_dir)
        self.secrets = secrets or KeyringSecretStore()
        self.delivery_post_id = None
        self._delivery_worker = None
        DeliveryService(conn).recover_interrupted()
        self.content = ContentService(conn)
        self.week_day = date.today()
        self.current_id = None
        self.current_kind = None
        self.editor_plants: list[int] = []
        self.editor_photos: list[str] = []
        root = QVBoxLayout(self)
        head = QHBoxLayout()
        title = QLabel("Контент")
        title.setStyleSheet("font-size:20pt;font-weight:bold;color:#234b2b")
        head.addWidget(title)
        head.addStretch()
        settings = QPushButton("Настройки текстов…")
        settings.setObjectName("secondary")
        settings.clicked.connect(self.open_settings)
        head.addWidget(settings)
        root.addLayout(head)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_drafts(), "Черновики")
        self.tabs.addTab(self._build_calendar(), "Календарь недели")
        self.tabs.addTab(self._build_passports(), "Паспорта сортов")
        from ..widgets.library_content import LibraryPage
        self.library_page = LibraryPage(self)
        self.tabs.addTab(self.library_page, "Библиотека")
        root.addWidget(self.tabs, 1)
        self.refresh()

    # ---------- сборка вкладок ----------
    def _build_drafts(self):
        page = QWidget()
        layout = QHBoxLayout(page)
        left = QVBoxLayout()
        top = QHBoxLayout()
        self.status_filter = QComboBox()
        for label, key in (("Активные", None), ("Черновики", "draft"), ("Утверждённые", "approved"), ("В архиве", "archived")):
            self.status_filter.addItem(label, key)
        self._previous_filter = 0
        self.status_filter.currentIndexChanged.connect(self.change_status_filter)
        new = QPushButton("＋ Новый черновик")
        new.clicked.connect(lambda: self.new_draft())
        top.addWidget(self.status_filter)
        top.addWidget(new)
        left.addLayout(top)
        self.posts_model = RecordsModel([("date_label", "Дата"), ("kind_label", "Тип"), ("status_label", "Статус"), ("preview", "Текст")])
        self.posts_table = _table(self.posts_model)
        self.posts_table.selectionModel().currentRowChanged.connect(self.load_selected)
        left.addWidget(self.posts_table, 1)
        layout.addLayout(left, 2)

        self.editor = QWidget()
        form = QVBoxLayout(self.editor)
        form.setContentsMargins(4, 2, 4, 2)
        form.setSpacing(3)
        self.header_label = QLabel("Выберите черновик или создайте новый")
        self.header_label.setStyleSheet("font-weight:bold;color:#234b2b")
        form.addWidget(self.header_label)
        row = QHBoxLayout()
        self.date_edit = QDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("dd.MM.yyyy")
        self.date_edit.setDate(QDate.currentDate())
        self.no_date = QCheckBox("Без даты")
        row.addWidget(QLabel("Дата"))
        row.addWidget(self.date_edit)
        row.addWidget(self.no_date)
        row.addStretch()
        form.addLayout(row)
        self.topic = QLineEdit()
        self.topic.setPlaceholderText("Тема: о чём написать (для личных обязательно)")
        form.addWidget(self.topic)
        row = QHBoxLayout()
        self.plants_label = QLabel("Позиции: не выбраны")
        self.plants_label.setWordWrap(True)
        self.plants_button = QPushButton("Позиции…")
        self.plants_button.clicked.connect(self.choose_plants)
        row.addWidget(self.plants_label, 1)
        row.addWidget(self.plants_button)
        form.addLayout(row)
        row = QHBoxLayout()
        self.photos_list = QListWidget()
        self.photos_list.setMaximumHeight(78)
        self.photos_add = QPushButton("Фото…")
        self.photos_add.clicked.connect(self.add_photos)
        self.photos_remove = QPushButton("Убрать фото")
        self.photos_remove.setObjectName("secondary")
        self.photos_remove.clicked.connect(self.remove_photo)
        row.addWidget(self.photos_list, 1)
        column = QVBoxLayout()
        column.addWidget(self.photos_add)
        column.addWidget(self.photos_remove)
        row.addLayout(column)
        form.addLayout(row)
        self.body = QPlainTextEdit()
        self.body.setPlaceholderText("Текст публикации. Нажмите «Копировать запрос», вставьте его в ИИ-сервис, а ответ верните сюда.")
        self.body.textChanged.connect(self.update_counter)
        self.text_tabs = QTabWidget()
        self.text_tabs.addTab(self.body, "Общий текст")
        self.version_edits = {}
        for platform, label in PLATFORMS.items():
            editor = QPlainTextEdit()
            editor.setPlaceholderText("Оставьте пустым, чтобы использовать общий текст публикации.")
            editor.textChanged.connect(self.update_counter)
            self.version_edits[platform] = editor
            self.text_tabs.addTab(editor, label)
        self.text_tabs.currentChanged.connect(self.update_counter)
        form.addWidget(self.text_tabs, 1)
        self.counter = QLabel()
        self.counter.setStyleSheet("color:#68776a")
        form.addWidget(self.counter)
        self.buttons = {}
        for rows in ((("copy", "Копировать запрос", self.copy_prompt), ("show", "Показать запрос", self.show_prompt), ("paste", "Вставить ответ из буфера", self.paste_response)),
                     (("save", "Сохранить", self.save_current), ("approve", "Утвердить", self.approve), ("reopen", "Вернуть в черновик", self.reopen)),
                     (("archive", "В архив", self.archive), ("delete", "Удалить черновик", self.delete))):
            line = QHBoxLayout()
            for key, label, slot in rows:
                button = QPushButton(label)
                if key in ("show", "reopen", "archive", "delete"):
                    button.setObjectName("secondary")
                button.clicked.connect(lambda _=False, s=slot: s())
                self.buttons[key] = button
                line.addWidget(button)
            line.addStretch()
            form.addLayout(line)
        title_row = QLabel("Отправка на площадки (для утверждённой публикации)")
        title_row.setStyleSheet("font-weight:bold;color:#234b2b")
        form.addWidget(title_row)
        self.delivery_progress = QLabel()
        self.delivery_progress.setWordWrap(True)
        self.delivery_progress.hide()
        form.addWidget(self.delivery_progress)
        self.deliveries_model = RecordsModel([("platform_label", "Площадка"), ("mode_label", "Режим"), ("status_label", "Статус"), ("detail", "Ссылка / ошибка")])
        self.deliveries_table = _table(self.deliveries_model)
        self.deliveries_table.setMaximumHeight(134)
        self.deliveries_table.setMinimumHeight(98)
        self.deliveries_table.horizontalHeader().setStyleSheet("QHeaderView::section {padding: 4px;}")
        self.deliveries_table.verticalHeader().setDefaultSectionSize(24)
        self.deliveries_table.setColumnWidth(0, 90)
        self.deliveries_table.setColumnWidth(1, 80)
        self.deliveries_table.setColumnWidth(2, 120)
        form.addWidget(self.deliveries_table)
        self.delivery_buttons = {}
        line = QHBoxLayout()
        manual_line = QHBoxLayout()
        for key, label, slot in (("publish", "Опубликовать", self.publish_selected), ("all", "Везде", self.publish_everywhere),
                                 ("manual", "Вручную: подготовить", self.prepare_manual), ("mark", "Вручную: отметить…", self.mark_published)):
            button = QPushButton(label)
            if key in ("manual", "mark"):
                button.setObjectName("secondary")
            button.clicked.connect(lambda _=False, s=slot: s())
            self.delivery_buttons[key] = button
            (manual_line if key in ("manual", "mark") else line).addWidget(button)
        settings_button = QPushButton("Настройки площадок")
        settings_button.setObjectName("secondary")
        menu = QMenu(settings_button)
        menu.addAction("VK…", self.open_vk_settings)
        menu.addAction("Telegram…", self.open_telegram_settings)
        menu.addAction("Max…", self.open_max_settings)
        settings_button.setMenu(menu)
        line.addWidget(settings_button)
        line.addStretch()
        form.addLayout(line)
        manual_line.addStretch()
        form.addLayout(manual_line)
        layout.addWidget(self.editor, 3)
        self.set_editor_state(None)
        return page

    def _build_calendar(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        nav = QHBoxLayout()
        for label, slot in (("◀ Предыдущая", lambda: self.shift_week(-7)), ("Эта неделя", lambda: self.shift_week(0)), ("Следующая ▶", lambda: self.shift_week(7))):
            button = QPushButton(label)
            button.setObjectName("secondary")
            button.clicked.connect(lambda _=False, s=slot: s())
            nav.addWidget(button)
        self.week_label = QLabel()
        self.week_label.setStyleSheet("font-weight:bold;color:#234b2b")
        nav.addWidget(self.week_label)
        nav.addStretch()
        add = QPushButton("＋ Черновик на выбранный день")
        add.clicked.connect(self.new_on_selected_day)
        nav.addWidget(add)
        layout.addLayout(nav)
        self.days_model = RecordsModel([("day_label", "День"), ("posts_label", "Публикации")])
        self.days_table = _table(self.days_model)
        self.days_table.setColumnWidth(0, 120)
        layout.addWidget(self.days_table, 1)
        self.week_summary = QLabel()
        self.week_summary.setStyleSheet("font-weight:bold")
        self.week_warnings = QLabel()
        self.week_warnings.setWordWrap(True)
        layout.addWidget(self.week_summary)
        layout.addWidget(self.week_warnings)
        return page

    def _build_passports(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        bar = QHBoxLayout()
        self.passport_search = QLineEdit()
        self.passport_search.setPlaceholderText("Поиск по названию растения…")
        self.passport_search.textChanged.connect(self.refresh_passports)
        self.only_priority = QCheckBox("Только приоритетные")
        self.only_priority.stateChanged.connect(self.refresh_passports)
        open_button = QPushButton("Открыть паспорт")
        open_button.clicked.connect(self.open_passport)
        priority = QPushButton("Приоритет: вкл / выкл")
        priority.setObjectName("secondary")
        priority.clicked.connect(self.toggle_priority)
        materials = QPushButton("Материалы")
        materials.clicked.connect(self.open_materials)
        for widget in (self.passport_search, self.only_priority, open_button, materials, priority):
            bar.addWidget(widget, 1 if widget is self.passport_search else 0)
        layout.addLayout(bar)
        self.passports_model = RecordsModel([("name", "Растение"), ("category", "Категория"), ("positions", "Позиций"),
                                             ("filled_label", "Заполнено"), ("verified_label", "Проверен"), ("priority_label", "Приоритет")])
        self.passports_table = _table(self.passports_model)
        self.passports_table.setColumnWidth(0, 320)
        self.passports_table.doubleClicked.connect(lambda *_: self.open_passport())
        layout.addWidget(self.passports_table, 1)
        return page

    # ---------- обновление ----------
    def change_status_filter(self, index):
        if not self.autosave():
            self.status_filter.blockSignals(True)
            self.status_filter.setCurrentIndex(self._previous_filter)
            self.status_filter.blockSignals(False)
            return
        self._previous_filter = index
        self.refresh_posts()

    def refresh(self):
        if self.autosave():
            self.refresh_posts()
        self.refresh_calendar()
        self.refresh_passports()

    def refresh_posts(self, *_):
        rows = self.content.list_posts(status=self.status_filter.currentData())
        sent_to: dict[int, list[str]] = {}
        for item in self.conn.execute("SELECT post_id,platform FROM post_deliveries WHERE status='published' ORDER BY id"):
            sent_to.setdefault(item["post_id"], []).append(PLATFORMS.get(item["platform"], item["platform"]))
        for row in rows:
            row["date_label"] = _ru_date(row["plan_date"])
            row["kind_label"] = POST_KINDS[row["kind"]]
            row["status_label"] = POST_STATUSES[row["status"]]
            sent = sent_to.get(row["id"])
            if sent:
                row["status_label"] += " • " + ", ".join(sent)
            row["preview"] = (row["body"] or "").replace("\n", " ")[:70]
        selection = self.posts_table.selectionModel()
        selection.blockSignals(True)
        self.posts_model.set_rows(rows)
        index = next((i for i, row in enumerate(rows) if row["id"] == self.current_id), None)
        if index is None:
            self.current_id = None
            self.set_editor_state(None)
        else:
            self.posts_table.selectRow(index)
        selection.blockSignals(False)
        if index is not None:
            self.load_selected()

    def refresh_calendar(self):
        overview = week_overview(self.conn, self.week_day)
        start, end = date.fromisoformat(overview["start"]), date.fromisoformat(overview["end"])
        self.week_label.setText(f"Неделя {start:%d.%m} – {end:%d.%m.%Y}")
        rows = []
        for n, day in enumerate(overview["days"]):
            rows.append({"date": day["date"], "day_label": f"{DAYS[n]} {date.fromisoformat(day['date']):%d.%m}",
                         "posts_label": "; ".join(f"{POST_KINDS[p['kind']]} ({POST_STATUSES[p['status']].lower()}): {(p['body'] or p['topic'] or 'без текста')[:50]}"
                                                  for p in day["posts"])})
        self.days_model.set_rows(rows)
        self.week_summary.setText(f"Запланировано {overview['planned']} из {overview['target']}")
        self.week_warnings.setStyleSheet("color:#b3261e" if overview["warnings"] else "color:#2e7d32")
        self.week_warnings.setText("\n".join(overview["warnings"]) if overview["warnings"] else "Неделя собрана по шаблону ✓")

    def refresh_passports(self, *_):
        rows = list_species(self.conn, self.passport_search.text(), self.only_priority.isChecked())
        for row in rows:
            row["filled_label"] = f"{row['filled']} из {len(PASSPORT_FIELDS)}"
            row["verified_label"] = "✓" if row["passport_verified"] else "—"
            row["priority_label"] = "★" if row["passport_priority"] else "—"
        self.passports_model.set_rows(rows)

    # ---------- паспорта ----------
    def open_materials(self):
        from ..widgets.plant_library import open_card
        row = _selected(self.passports_table, self.passports_model)
        open_card(self, self.conn, row["id"] if row else None, self)

    def show_library_post(self, post_id):
        post = self.content.get(post_id)
        self.current_id = post_id
        index = self.status_filter.findData("archived") if post["status"] == "archived" else 0
        self.status_filter.blockSignals(True)
        self.status_filter.setCurrentIndex(index)
        self.status_filter.blockSignals(False)
        self._previous_filter = index
        self.tabs.setCurrentIndex(0)
        self.text_tabs.setCurrentIndex(0)
        self.refresh_posts()
        self.refresh_calendar()

    def open_passport(self):
        row = _selected(self.passports_table, self.passports_model)
        if row and PassportDialog(self.conn, row["id"], self).exec():
            self.refresh_passports()

    def toggle_priority(self):
        row = _selected(self.passports_table, self.passports_model)
        if row:
            set_priority(self.conn, row["id"], not row["passport_priority"])
            self.refresh_passports()

    # ---------- черновики ----------
    def set_editor_state(self, post):
        """Включает поля по состоянию публикации: править можно только черновик."""
        has, draft = post is not None, bool(post) and post["status"] == "draft"
        self.set_delivery_state(post["id"] if has and post["status"] == "approved" else None)
        for widget in (self.date_edit, self.no_date, self.topic, self.plants_button, self.photos_add, self.photos_remove):
            widget.setEnabled(draft)
        self.body.setReadOnly(not draft)
        for editor in self.version_edits.values():
            editor.setReadOnly(not draft)
        enabled = {"copy": draft, "show": draft, "paste": draft, "save": draft, "approve": draft,
                   "reopen": has and post["status"] == "approved", "archive": has and post["status"] != "archived",
                   "delete": draft}
        for key, button in self.buttons.items():
            button.setEnabled(enabled[key])
        if not has:
            self.header_label.setText("Выберите черновик или создайте новый")
            self.current_kind = None
            self.editor_plants, self.editor_photos = [], []
            self.body.blockSignals(True)
            self.body.clear()
            self.body.blockSignals(False)
            for editor in self.version_edits.values():
                editor.clear()
            self.topic.clear()
            self.update_plants_label()
            self.update_photos_list()
            self.update_counter()

    def load_selected(self, *_):
        row = _selected(self.posts_table, self.posts_model)
        if row is None:
            return
        if self.current_id not in (None, row["id"]) and not self.autosave():
            index = next(i for i, item in enumerate(self.posts_model.rows) if item["id"] == self.current_id)
            selection = self.posts_table.selectionModel()
            selection.blockSignals(True)
            self.posts_table.selectRow(index)
            selection.blockSignals(False)
            return
        post = self.content.get(row["id"])
        self.current_id, self.current_kind = post["id"], post["kind"]
        self.header_label.setText(f"Публикация №{post['id']} • {POST_KINDS[post['kind']]} • {POST_STATUSES[post['status']]}")
        if post["plan_date"]:
            d = date.fromisoformat(post["plan_date"])
            self.date_edit.setDate(QDate(d.year, d.month, d.day))
        self.no_date.setChecked(post["plan_date"] is None)
        self.topic.setText(post["topic"] or "")
        self.editor_plants, self.editor_photos = list(post["plant_ids"]), list(post["photos"])
        self.body.setPlainText(post["body"] or "")
        for platform, editor in self.version_edits.items():
            editor.setPlainText(post["versions"].get(platform, ""))
        self.update_plants_label()
        self.update_photos_list()
        self.set_editor_state(post)

    def update_counter(self, *_):
        n = len(self.text_tabs.currentWidget().toPlainText()) if hasattr(self, "text_tabs") else 0
        note = " • длиннее 1024: в Telegram уйдёт отдельным сообщением" if n > 1024 else ""
        self.counter.setText(f"{n} знаков{note}")

    def update_plants_label(self):
        names = []
        for plant_id in self.editor_plants:
            row = self.conn.execute("SELECT name FROM plants WHERE id=?", (plant_id,)).fetchone()
            if row:
                names.append(row["name"])
        self.plants_label.setText("Позиции: " + (", ".join(names) if names else "не выбраны"))

    def update_photos_list(self):
        self.photos_list.clear()
        for path in self.editor_photos:
            self.photos_list.addItem(Path(path).name)

    def new_draft(self, day: date | None = None):
        if not self.autosave():
            return
        dialog = NewDraftDialog(self, day)
        if not dialog.exec():
            return
        kind, plan_date, topic = dialog.values()
        try:
            post_id = self.content.create(kind, plan_date, topic=topic)
        except ValueError as exc:
            QMessageBox.warning(self, "Черновик не создан", str(exc))
            return
        self.current_id = post_id
        self.status_filter.blockSignals(True)
        self.status_filter.setCurrentIndex(0)
        self.status_filter.blockSignals(False)
        self._previous_filter = 0
        self.tabs.setCurrentIndex(0)
        self.refresh_posts()
        self.refresh_calendar()

    def choose_plants(self):
        dialog = PlantsPickerDialog(self.conn, self.editor_plants, self)
        if not dialog.exec():
            return
        self.editor_plants = dialog.selected_ids()
        if not self.editor_photos:  # фото позиций подставляются, если своих фото ещё нет
            for plant_id in self.editor_plants:
                row = self.conn.execute("SELECT photo FROM plants WHERE id=?", (plant_id,)).fetchone()
                if row and row["photo"] and Path(row["photo"]).exists() and len(self.editor_photos) < MAX_POST_PHOTOS:
                    self.editor_photos.append(row["photo"])
            self.update_photos_list()
        self.update_plants_label()

    def add_photos(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Выберите фото", "", "Images (*.jpg *.jpeg *.png *.webp)")
        self.photos_dir.mkdir(parents=True, exist_ok=True)
        for source in files:
            if len(self.editor_photos) >= MAX_POST_PHOTOS:
                QMessageBox.warning(self, "Фото", f"Не больше {MAX_POST_PHOTOS} фото в публикации")
                break
            try:
                target = self.photos_dir / (datetime.now().strftime("%Y%m%d_%H%M%S_%f_") + Path(source).name)
                shutil.copy2(source, target)
            except OSError as exc:
                QMessageBox.warning(self, "Фото", f"Не удалось скопировать файл: {exc}")
                continue
            self.editor_photos.append(str(target))
        self.update_photos_list()

    def remove_photo(self):
        row = self.photos_list.currentRow()
        if 0 <= row < len(self.editor_photos):
            del self.editor_photos[row]
            self.update_photos_list()

    def _prompt_text(self):
        try:
            prompt = build_prompt(self.conn, self.current_kind, self.editor_plants, self.topic.text(), load_content_settings(self.conn))
            for platform, editor in self.version_edits.items():
                if editor is self.text_tabs.currentWidget():
                    prompt += f"\nПодготовь версию публикации для площадки {PLATFORMS[platform]}."
                    break
            return prompt
        except ValueError as exc:
            QMessageBox.warning(self, "Запрос не собран", str(exc))
            return None

    def copy_prompt(self):
        text = self._prompt_text()
        if text:
            QApplication.clipboard().setText(text)
            QMessageBox.information(self, "Запрос скопирован",
                                    "Вставьте его в ИИ-сервис, а полученный текст верните сюда кнопкой «Вставить ответ из буфера».")

    def show_prompt(self):
        text = self._prompt_text()
        if text:
            PromptDialog(text, self).exec()

    def paste_response(self):
        text = QApplication.clipboard().text().strip()
        if not text:
            QMessageBox.warning(self, "Буфер обмена", "В буфере обмена нет текста")
            return
        editor = self.text_tabs.currentWidget()
        if editor.toPlainText().strip() and QMessageBox.question(self, "Заменить текст", "Заменить текущий текст публикации?") != QMessageBox.StandardButton.Yes:
            return
        editor.setPlainText(text)

    def _write_editor(self):
        self.content.update(self.current_id, body=self.body.toPlainText(),
                            plan_date=None if self.no_date.isChecked() else self.date_edit.date().toString("yyyy-MM-dd"),
                            plant_ids=self.editor_plants, photos=self.editor_photos, topic=self.topic.text(),
                            versions={platform: editor.toPlainText() for platform, editor in self.version_edits.items()})

    def autosave(self) -> bool:
        """Сохраняет черновик перед сменой редактора; при ошибке оставляет его открытым."""
        if self.current_id is None or not self.buttons["save"].isEnabled():
            return True
        try:
            self._write_editor()
        except (ValueError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "Не сохранено", str(exc))
            return False
        return True

    def save_current(self, *_):
        if self.current_id is None:
            return False
        try:
            self._write_editor()
        except (ValueError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "Не сохранено", str(exc))
            return False
        self.refresh()
        return True

    def _transition(self, action):
        if self.current_id is None:
            return
        try:
            action(self.current_id)
        except ValueError as exc:
            QMessageBox.warning(self, "Действие невозможно", str(exc))
            return
        self.refresh_posts()
        self.refresh_calendar()

    def approve(self):
        if self.save_current():
            self._transition(self.content.approve)

    def reopen(self):
        self._transition(self.content.reopen)

    def archive(self):
        if self.current_id and QMessageBox.question(self, "В архив", "Отправить публикацию в архив?") == QMessageBox.StandardButton.Yes:
            if self.autosave():
                self._transition(self.content.archive)

    def delete(self):
        if self.current_id and QMessageBox.question(self, "Удаление", "Удалить черновик без возможности восстановления?") == QMessageBox.StandardButton.Yes:
            self._transition(self.content.delete_draft)

    # ---------- отправка на площадки ----------
    def _delivery_service(self) -> DeliveryService:
        """Площадки с настроенным API: VK, Telegram и Max при наличии токена (и канала); остальное — ручной режим."""
        publishers = {}
        try:
            token = vk_token(self.secrets)
        except SecretStoreError:
            token = None
        if token:
            settings = load_vk_settings(self.conn)
            try:
                publishers["vk"] = VkPublisher(token, settings["group_id"], api_base=settings["api_base"])
            except ValueError:
                pass
        try:
            bot_token = telegram_token(self.secrets)
        except SecretStoreError:
            bot_token = None
        telegram = load_telegram_settings(self.conn)
        if bot_token and telegram["chat"]:
            try:
                publishers["telegram"] = TelegramPublisher(bot_token, telegram["chat"], api_base=telegram["api_base"], proxy=telegram["proxy"])
            except ValueError:
                pass
        try:
            max_bot_token = max_token(self.secrets)
        except SecretStoreError:
            max_bot_token = None
        max_settings = load_max_settings(self.conn)
        if max_bot_token and max_settings["chat_id"]:
            try:
                publishers["max"] = MaxPublisher(max_bot_token, max_settings["chat_id"], api_base=max_settings["api_base"],
                                                 ca_bundle=max_settings["ca_bundle"])
            except ValueError:
                pass
        return DeliveryService(self.conn, publishers)

    def set_delivery_state(self, post_id):
        self.delivery_post_id = post_id
        for button in self.delivery_buttons.values():
            button.setEnabled(post_id is not None and not self.delivery_in_progress)
        self.refresh_deliveries()

    @property
    def delivery_in_progress(self):
        return self._delivery_worker is not None

    def _start_delivery(self, publishers, platform=None, confirm_unknown=False):
        if self.delivery_in_progress:
            return
        path = self.conn.execute("PRAGMA database_list").fetchone()[2]
        if not path:
            QMessageBox.warning(self, "Не отправлено", "Для фоновой отправки требуется база данных на диске")
            return
        worker = _DeliveryWorker(path, publishers, self.delivery_post_id, platform, confirm_unknown, self)
        self._delivery_worker = worker
        self.delivery_progress.setText("Идёт отправка на площадки. Можно продолжать работу в приложении.")
        self.delivery_progress.show()
        for button in self.delivery_buttons.values():
            button.setEnabled(False)
        worker.finished.connect(self._delivery_finished)
        worker.start()

    def _delivery_finished(self):
        worker = self._delivery_worker
        worker.wait()
        self._delivery_worker = None
        self.delivery_progress.clear()
        self.delivery_progress.hide()
        if self.autosave():
            self.refresh_posts()
        self.set_delivery_state(self.delivery_post_id)
        if worker.error:
            QMessageBox.warning(self, "Не отправлено", worker.error)
        elif worker.platform:
            self._report(worker.result)
        else:
            self._report_everywhere(worker.result)
        worker.deleteLater()

    def refresh_deliveries(self):
        if self.delivery_post_id is None:
            self.deliveries_model.set_rows([])
            return
        rows = []
        for item in self._delivery_service().list(self.delivery_post_id):
            item["platform_label"] = PLATFORMS[item["platform"]]
            item["mode_label"] = {"api": "автоматически", "manual": "вручную"}.get(item["mode"]) or ("автоматически" if item["api_available"] else "вручную")
            item["status_label"] = DELIVERY_STATUSES.get(item["status"], "не отправлено")
            item["detail"] = item["url"] or item["error"] or ""
            rows.append(item)
        self.deliveries_model.set_rows(rows)

    def _selected_platform(self):
        row = _selected(self.deliveries_table, self.deliveries_model)
        if row is None:
            QMessageBox.warning(self, "Площадка", "Выберите площадку в таблице отправки")
            return None
        return row

    def _report(self, delivery):
        label = PLATFORMS[delivery["platform"]]
        if delivery["status"] == "published":
            QMessageBox.information(self, "Опубликовано", f"{label}: опубликовано.\n{delivery['url'] or ''}".strip())
        else:
            QMessageBox.warning(self, "Не опубликовано", f"{label}: {DELIVERY_STATUSES[delivery['status']].lower()}.\n{delivery['error'] or ''}")

    def publish_selected(self):
        if self.delivery_in_progress:
            return
        row = self._selected_platform()
        if row is None or self.delivery_post_id is None:
            return
        service = self._delivery_service()  # настройки читаются заново: таблица могла устареть
        if row["platform"] not in service.publishers:
            QMessageBox.warning(self, "Площадка", f"Для площадки {row['platform_label']} автоматическая публикация не настроена. "
                                "Используйте «Подготовить вручную» и «Отметить опубликованным…».")
            return
        if QMessageBox.question(self, "Публикация", f"Опубликовать в {row['platform_label']}? Отменить отправку из приложения нельзя.") != QMessageBox.StandardButton.Yes:
            return
        confirm_unknown = False
        if row["status"] == "unknown":
            if QMessageBox.question(self, "Результат неизвестен", "Прошлая отправка могла дойти. Проверьте площадку: повтор может создать дубль. "
                                    "Отправить повторно?") != QMessageBox.StandardButton.Yes:
                return
            confirm_unknown = True
        self._start_delivery(service.publishers, row["platform"], confirm_unknown)

    def publish_everywhere(self):
        if self.delivery_post_id is None or self.delivery_in_progress:
            return
        service = self._delivery_service()
        if not service.publishers:
            QMessageBox.warning(self, "Публикация", "Автоматическая публикация не настроена ни для одной площадки. "
                                "Откройте «Настройки площадок» или публикуйте вручную.")
            return
        names = ", ".join(PLATFORMS[p] for p in service.publishers)
        if QMessageBox.question(self, "Публикация", f"Опубликовать на площадках: {names}? Отменить отправку из приложения нельзя.") != QMessageBox.StandardButton.Yes:
            return
        self._start_delivery(service.publishers)

    def _report_everywhere(self, results):
        lines = []
        for platform, result in results.items():
            label = PLATFORMS[platform]
            if isinstance(result, dict):
                lines.append(f"{label}: {DELIVERY_STATUSES[result['status']].lower()}" + (f" — {result['error']}" if result["error"] else f" {result['url'] or ''}"))
            else:
                lines.append(f"{label}: {result}")
        lines.append("Остальные площадки: «Подготовить вручную».")
        QMessageBox.information(self, "Итог публикации", "\n".join(lines))

    def prepare_manual(self):
        if self.delivery_in_progress:
            return
        row = self._selected_platform()
        if row is None or self.delivery_post_id is None:
            return
        post = self.content.get(self.delivery_post_id)
        try:
            if post["status"] != "approved":
                raise ValueError("Отправлять можно только утверждённую публикацию")
            self.content.validate_publication(post)
        except ValueError as exc:
            QMessageBox.warning(self, "Не подготовлено", str(exc))
            return
        QApplication.clipboard().setText(self.content.version_text(post, row["platform"]))
        folder = Path(post["photos"][0]).parent if post["photos"] else self.photos_dir
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
        if row["platform"] == "vk":
            QDesktopServices.openUrl(QUrl(f"https://vk.ru/club{load_vk_settings(self.conn)['group_id']}"))
        elif row["platform"] == "telegram" and load_telegram_settings(self.conn)["chat"].startswith("@"):
            QDesktopServices.openUrl(QUrl(f"https://t.me/{load_telegram_settings(self.conn)['chat'][1:]}"))
        files = "\n".join(Path(p).name for p in post["photos"]) or "без фото"
        QMessageBox.information(self, "Подготовлено", f"Текст скопирован в буфер обмена. Фото лежат в папке {folder}:\n{files}\n\n"
                                "Опубликуйте запись на площадке, затем нажмите «Отметить опубликованным…».")

    def mark_published(self):
        if self.delivery_in_progress:
            return
        row = self._selected_platform()
        if row is None or self.delivery_post_id is None:
            return
        url, accepted = QInputDialog.getText(self, "Опубликовано вручную", f"Ссылка на запись в {row['platform_label']} (необязательно):")
        if not accepted:
            return
        try:
            self._delivery_service().mark_manual(self.delivery_post_id, row["platform"], url)
        except ValueError as exc:
            QMessageBox.warning(self, "Не отмечено", str(exc))
            return
        self.refresh_deliveries()
        self.refresh_posts()

    def open_vk_settings(self):
        VkSettingsDialog(self.conn, self.secrets, self).exec()
        self.refresh_deliveries()

    def open_max_settings(self):
        MaxSettingsDialog(self.conn, self.secrets, self).exec()
        self.refresh_deliveries()

    def open_telegram_settings(self):
        TelegramSettingsDialog(self.conn, self.secrets, self).exec()
        self.refresh_deliveries()

    # ---------- календарь и настройки ----------
    def shift_week(self, days: int):
        self.week_day = date.today() if days == 0 else week_start(self.week_day) + timedelta(days=days)
        self.refresh_calendar()

    def new_on_selected_day(self):
        row = _selected(self.days_table, self.days_model)
        self.new_draft(date.fromisoformat(row["date"]) if row else None)

    def open_settings(self):
        TextSettingsDialog(self.conn, self).exec()
