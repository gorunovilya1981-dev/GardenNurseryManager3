"""Раздел «Контент»: черновики публикаций, календарь недели и паспорта сортов."""
import shutil
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from PySide6.QtCore import Qt, QDate
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDateEdit, QDialog,
    QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QTableView, QTabWidget, QVBoxLayout, QWidget)
from ...domain import MAX_POST_PHOTOS, PASSPORT_FIELDS, POST_KINDS, POST_STATUSES
from ...services.calendar_service import week_overview, week_start
from ...services.content_service import ContentService
from ...services.content_settings import load_content_settings, save_content_settings
from ...services.passport_service import get_passport, list_species, save_passport, set_priority
from ...services.prompt_builder import build_prompt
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


class ContentPage(QWidget):
    """Черновики → «Копировать запрос» → вставка ответа → утверждение; календарь недели; паспорта сортов."""
    def __init__(self, conn: sqlite3.Connection, photos_dir, parent=None):
        super().__init__(parent)
        self.conn, self.photos_dir = conn, Path(photos_dir)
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
        self.status_filter.currentIndexChanged.connect(lambda *_: (self._autosave(), self.refresh_posts()))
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
        form.addWidget(self.body, 1)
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
        for widget in (self.passport_search, self.only_priority, open_button, priority):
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
    def refresh(self):
        self._autosave()  # несохранённый текст не должен теряться при обновлении списков
        self.refresh_posts()
        self.refresh_calendar()
        self.refresh_passports()

    def refresh_posts(self, *_):
        rows = self.content.list_posts(status=self.status_filter.currentData())
        for row in rows:
            row["date_label"] = _ru_date(row["plan_date"])
            row["kind_label"] = POST_KINDS[row["kind"]]
            row["status_label"] = POST_STATUSES[row["status"]]
            row["preview"] = (row["body"] or "").replace("\n", " ")[:70]
        self.posts_model.set_rows(rows)
        index = next((i for i, row in enumerate(rows) if row["id"] == self.current_id), None)
        if index is None:
            self.current_id = None
            self.set_editor_state(None)
        else:
            self.posts_table.selectRow(index)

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
        for widget in (self.date_edit, self.no_date, self.topic, self.plants_button, self.photos_add, self.photos_remove):
            widget.setEnabled(draft)
        self.body.setReadOnly(not draft)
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
            self.topic.clear()
            self.update_plants_label()
            self.update_photos_list()
            self.update_counter()

    def load_selected(self, *_):
        row = _selected(self.posts_table, self.posts_model)
        if row is None:
            return
        if self.current_id not in (None, row["id"]):
            self._autosave()  # в редакторе ещё предыдущая публикация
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
        self.update_plants_label()
        self.update_photos_list()
        self.set_editor_state(post)

    def update_counter(self):
        n = len(self.body.toPlainText())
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
        self._autosave()
        dialog = NewDraftDialog(self, day)
        if not dialog.exec():
            return
        kind, plan_date, topic = dialog.values()
        try:
            self.current_id = self.content.create(kind, plan_date, topic=topic)
        except ValueError as exc:
            QMessageBox.warning(self, "Черновик не создан", str(exc))
            return
        self.status_filter.setCurrentIndex(0)
        self.tabs.setCurrentIndex(0)
        self.refresh()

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
            return build_prompt(self.conn, self.current_kind, self.editor_plants, self.topic.text(), load_content_settings(self.conn))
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
        if self.body.toPlainText().strip() and QMessageBox.question(self, "Заменить текст", "Заменить текущий текст публикации?") != QMessageBox.StandardButton.Yes:
            return
        self.body.setPlainText(text)

    def _write_editor(self):
        self.content.update(self.current_id, body=self.body.toPlainText(),
                            plan_date=None if self.no_date.isChecked() else self.date_edit.date().toString("yyyy-MM-dd"),
                            plant_ids=self.editor_plants, photos=self.editor_photos, topic=self.topic.text())

    def _autosave(self):
        """Тихо сохраняет редактируемый черновик; ошибки проверки не мешают переходу."""
        if self.current_id is None or not self.buttons["save"].isEnabled():
            return
        try:
            self._write_editor()
        except ValueError:
            pass

    def save_current(self, *_):
        if self.current_id is None:
            return False
        try:
            self._write_editor()
        except ValueError as exc:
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
        self.refresh()
        self.load_selected()

    def approve(self):
        if self.save_current():
            self._transition(self.content.approve)

    def reopen(self):
        self._transition(self.content.reopen)

    def archive(self):
        if self.current_id and QMessageBox.question(self, "В архив", "Отправить публикацию в архив?") == QMessageBox.StandardButton.Yes:
            self._transition(self.content.archive)

    def delete(self):
        if self.current_id and QMessageBox.question(self, "Удаление", "Удалить черновик без возможности восстановления?") == QMessageBox.StandardButton.Yes:
            self._transition(self.content.delete_draft)

    # ---------- календарь и настройки ----------
    def shift_week(self, days: int):
        self.week_day = date.today() if days == 0 else week_start(self.week_day) + timedelta(days=days)
        self.refresh_calendar()

    def new_on_selected_day(self):
        row = _selected(self.days_table, self.days_model)
        self.new_draft(date.fromisoformat(row["date"]) if row else None)

    def open_settings(self):
        TextSettingsDialog(self.conn, self).exec()
