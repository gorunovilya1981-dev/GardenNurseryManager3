"""Связь карточки сорта с паспортом, черновиками и подготовкой запросов."""
from pathlib import Path
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHeaderView, QInputDialog,
    QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from ...domain import MAX_POST_LENGTH, MAX_POST_PHOTOS, PASSPORT_FIELDS, POST_STATUSES, PLATFORMS, POST_KINDS
from ...services.library_content import (
    FILTERS, TASKS, assistant_prompt, create_draft, history, overview, positions, scan,
)
from ...services.passport_service import get_passport
from ...services.plant_library import Library, child, write_text
from .plant_library import ROLE, attempt, button, line, open_card


def table(layout, headers):
    grid = QTableWidget(0, len(headers))
    grid.setHorizontalHeaderLabels(headers)
    grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    grid.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    grid.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    grid.verticalHeader().hide()
    grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    grid.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    layout.addWidget(grid, 1)
    return grid


def fill(grid, index, key, values, hint=""):
    for col, value in enumerate(values):
        item = QTableWidgetItem(str(value))
        item.setData(ROLE, key)
        item.setToolTip(hint or str(value))
        grid.setItem(index, col, item)


def selected(grid):
    if not grid.currentItem():
        raise ValueError("Сначала выберите строку.")
    return grid.currentItem().data(ROLE)


class LibraryPage(QWidget):
    def __init__(self, content):
        super().__init__()
        self.content = content
        layout = QVBoxLayout(self)
        bar = line(layout)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Название растения или категория")
        bar.addWidget(self.search, 1)
        self.filters = QComboBox()
        self.filters.addItems(FILTERS)
        bar.addWidget(self.filters)
        button(bar, "Обновить", self.refresh)
        button(bar, "Открыть карточку", lambda: attempt(self, self.open))
        self.grid = table(layout, ["Растение", "Категория", "Фото", "Главное", "Видео",
                                   "Описание", "Паспорт", "Посты", "В продаже"])
        self.grid.doubleClicked.connect(lambda *_: attempt(self, self.open))
        self.status = QLabel()
        layout.addWidget(self.status)
        self.rows = []
        self.timer = QTimer(self, interval=1)
        self.timer.timeout.connect(self.batch)
        self.search.textChanged.connect(self.render)
        self.filters.currentIndexChanged.connect(self.render)
        self.filters.setToolTip("Готовность: главное фото, описание, проверенный паспорт и доступный остаток в продаже.")

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def refresh(self):
        self.timer.stop()
        self.grid.setRowCount(0)
        self.rows = []
        self.status.setText("Проверьте путь и реестр в настройках библиотеки.")
        attempt(self, self.begin)

    def begin(self):
        self.lib = Library(self.content.conn)
        if not self.lib.index:
            self.lib.connect(self.lib.root)
        self.status.setText("Проверяем библиотеку…")
        self.pending = overview(self.lib.db)
        self.timer.start()

    def batch(self):
        self.timer.stop()
        attempt(self, self.next_rows)

    def next_rows(self):
        for row in self.pending[:12]:
            scan(self.lib, row)
            self.rows.append(row)
        del self.pending[:12]
        if self.pending:
            self.status.setText(f"Проверено растений: {len(self.rows)}")
            self.timer.start()
        else:
            self.render()

    def render(self, *_):
        needle = self.search.text().strip().casefold()
        mode = self.filters.currentText()
        visible = [r for r in self.rows if (mode == FILTERS[0] or mode in r["filters"])
                   and needle in (r["name"] + " " + (r["category"] or "")).casefold()]
        self.grid.setUpdatesEnabled(False)
        self.grid.setRowCount(len(visible))
        for i, r in enumerate(visible):
            def mark(value):
                return "?" if value is None else ("Да" if value else "—")
            fill(self.grid, i, r["id"], [
                r["name"], r["category"] or "", "!" if r["error"] else r["photos"],
                mark(r["cover"]), "!" if r["error"] else r["videos"], mark(r["description"]),
                mark(r["passport_verified"]), r["posts"], mark(r["available"])], r["error"])
        self.grid.setUpdatesEnabled(True)
        self.status.setText(f"Показано {len(visible)} из {len(self.rows)}   •   "
                            f"Ошибок доступа или привязки: {sum(bool(r['error']) for r in self.rows)}")

    def open(self):
        sid = selected(self.grid)
        open_card(self.content, self.content.conn, sid, self.content)
        if self.isVisible():
            self.refresh()


def position_picker(db, sid, preferred):
    combo = QComboBox()
    for p in positions(db, sid):
        label = " • ".join(str(x) for x in (p["pot"] or "Без формы", p["status"], p["sku"] or f"№ {p['id']}") if x)
        combo.addItem(label, p["id"])
        combo.setItemData(combo.count()-1, f"{p['name']} • {label}", Qt.ItemDataRole.ToolTipRole)
    if combo.findData(preferred) >= 0:
        combo.setCurrentIndex(combo.findData(preferred))
    elif combo.count() > 1:
        combo.setPlaceholderText("Выберите форму поставки")
        combo.setCurrentIndex(-1)
    return combo


class CardContent:
    def __init__(self, card, content, preferred=None):
        self.card, self.content = card, content
        self.db, self.sid = content.conn, card.sid
        self.post_id = None
        self.position = position_picker(self.db, self.sid, preferred)
        self.position.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.position.setMinimumContentsLength(18)
        self.position.setEnabled(self.position.count() > 0)
        if not self.position.count():
            self.position.setPlaceholderText("Нет активных позиций")
        bar = line(card.layout())
        bar.addWidget(self.position, 1)
        button(bar, "Помощник ИИ", lambda: attempt(card, self.assistant))
        button(bar, "Создать публикацию", lambda: attempt(card, self.draft))
        passport = QWidget()
        card.tabs.addTab(passport, "Паспорт")
        layout = QVBoxLayout(passport)
        self.info = QPlainTextEdit()
        self.info.setReadOnly(True)
        layout.addWidget(self.info)
        button(layout, "Изменить паспорт", lambda: attempt(card, self.edit_passport))
        posts = QWidget()
        card.tabs.addTab(posts, "Публикации")
        layout = QVBoxLayout(posts)
        self.posts = table(layout, ["Тема или текст", "Дата", "Тип", "Статус", "Опубликовано в"])
        self.posts.doubleClicked.connect(lambda *_: attempt(card, self.open_post))
        actions = line(layout)
        button(actions, "Открыть публикацию", lambda: attempt(card, self.open_post))
        button(actions, "Создать на основе", lambda: attempt(card, self.clone))
        self.refresh()

    def refresh(self):
        p = get_passport(self.db, self.sid)
        state = "Проверен" if p["passport_verified"] else "Не проверен"
        self.card.tabs.setTabText(3, "Паспорт • " + state)
        self.info.setPlainText("\n\n".join(f"{title}\n{p[key] or '—'}" for key, title in PASSPORT_FIELDS))
        rows = history(self.db, self.sid)
        self.card.tabs.setTabText(4, f"Публикации ({len(rows)})")
        self.posts.setRowCount(len(rows))
        for i, row in enumerate(rows):
            channels = ", ".join(PLATFORMS.get(c, c) for c in (row["channels"] or "").split(","))
            fill(self.posts, i, row["id"], [
                row["topic"] or row["body"][:60] or f"№ {row['id']}",
                (row["sent"] or row["plan_date"] or row["updated_at"])[:10], POST_KINDS[row["kind"]],
                POST_STATUSES[row["status"]], channels or "—"])

    def edit_passport(self):
        from ..pages.content_page import PassportDialog
        if PassportDialog(self.db, self.sid, self.card).exec():
            self.refresh()
            self.content.refresh_passports()

    def ready(self):
        if self.content.delivery_in_progress:
            raise ValueError("Подождите завершения отправки.")
        return self.card.save() and self.content.autosave()

    def open_post(self):
        pid = selected(self.posts)
        if self.ready():
            self.post_id = pid
            self.card.accept()

    def clone(self):
        pid = selected(self.posts)
        if self.ready():
            self.draft(previous=self.content.content.get(pid))

    def draft(self, previous=None, response=None):
        from ..pages.content_page import NewDraftDialog
        if previous is None and not self.ready():
            return
        dialog = NewDraftDialog(self.card)
        dialog.setWindowTitle("Подготовить черновик")
        dialog.resize(640, 500)
        layout = dialog.layout()
        body = QPlainTextEdit()
        body.setPlaceholderText("Текст можно добавить позже в редакторе черновика.")
        if previous:
            ids, files = previous["plant_ids"], previous["photos"]
            dialog.kind.setCurrentIndex(dialog.kind.findData(previous["kind"]))
            dialog.topic.setText(previous["topic"])
            body.setPlainText(previous["body"])
            label = f"Из исходной публикации: позиций {len(ids)}, фото {len(files)}. Только общий текст."
        else:
            pid = self.position.currentData()
            if not pid:
                raise ValueError("Выберите доступную позицию внизу карточки.")
            ids = [pid]
            files = [child(self.card.folder / "Фото", i.data(ROLE)) for i in self.card.photos.selectedItems()]
            if len(files) > MAX_POST_PHOTOS:
                raise ValueError("Выберите до трёх фотографий.")
            if not files:
                name = self.card.lib.settings.get(f"library_main:{self.sid}")
                if name:
                    path = child(self.card.folder / "Фото", name)
                    if path.is_file():
                        files.append(path)
            label = self.position.currentData(Qt.ItemDataRole.ToolTipRole)
            dialog.topic.setText(get_passport(self.db, self.sid)["name"])
            source = QComboBox()
            source.addItem("Без текста")
            source.addItems([self.card.names.itemText(i) for i in range(self.card.names.count())])
            if response is not None:
                source.addItem("Ответ ИИ")
                source.setCurrentIndex(source.count()-1)
                body.setPlainText(response)

            def read_source(index):
                if body.document().isModified() and QMessageBox.question(
                        dialog, "Смена текста", "Заменить внесённые правки выбранным текстом?"
                ) != QMessageBox.StandardButton.Yes:
                    source.setCurrentIndex(source.property("lastIndex"))
                    return
                if index == 0:
                    body.clear()
                elif index > self.card.names.count():
                    body.setPlainText(response)
                else:
                    path = child(self.card.folder / "Тексты", source.currentText() + ".txt")
                    body.setPlainText(path.read_text(encoding="utf-8-sig") if path.exists() else "")

                source.setProperty("lastIndex", index)

            source.setProperty("lastIndex", source.currentIndex())
            source.activated.connect(lambda i: attempt(dialog, lambda: read_source(i)))
            layout.insertWidget(1, source)
        summary = QLabel(label)
        summary.setWordWrap(True)
        layout.insertWidget(1, summary)
        photos = QCheckBox(f"Включить фотографии ({len(files)})")
        detail = QLabel(", ".join(Path(f).name for f in files) or "Выберите фотографии на вкладке «Фото».")
        detail.setWordWrap(True)
        layout.insertWidget(layout.count()-1, detail)
        photos.setChecked(bool(files))
        photos.setEnabled(bool(files))
        layout.insertWidget(layout.count()-1, photos)
        layout.insertWidget(layout.count()-1, body)
        counter = QLabel()
        def validate():
            length = len(body.toPlainText())
            counter.setText(f"Символов: {length} из {MAX_POST_LENGTH}")
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).setEnabled(length <= MAX_POST_LENGTH)
        layout.insertWidget(layout.count()-1, counter)
        body.textChanged.connect(validate)
        validate()
        if dialog.exec():
            kind, day, topic = dialog.values()
            self.post_id = create_draft(self.db, self.content.photos_dir, kind, day, ids,
                                        files if photos.isChecked() else [], body.toPlainText(), topic)
            self.card.accept()

    def assistant(self):
        if self.card.save():
            Assistant(self).exec()



class Assistant(QDialog):
    def __init__(self, bridge):
        super().__init__(bridge.card)
        self.bridge = bridge
        self.snapshot = bridge.card.original
        self.setWindowTitle("Помощник ИИ")
        self.resize(760, 580)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("1. Подготовьте запрос и скопируйте его в выбранный ИИ-сервис. Автоотправки нет."))
        bar = line(layout)
        self.task = QComboBox()
        self.task.addItems(list(TASKS))
        bar.addWidget(self.task)
        self.source = QComboBox()
        self.source.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.source.setMinimumContentsLength(16)
        self.source.addItem("Не добавлять текст")
        names = bridge.card.names
        self.source.addItems([names.itemText(i) for i in range(names.count())])
        bar.addWidget(self.source)
        button(bar, "Подготовить", lambda: attempt(self, self.prepare))
        self.prompt = QPlainTextEdit()
        self.prompt.setReadOnly(True)
        self.source.currentIndexChanged.connect(self.prompt.clear)
        self.task.currentIndexChanged.connect(self.prompt.clear)
        layout.addWidget(self.prompt)
        copy_button = button(layout, "Скопировать запрос", self.copy)
        copy_button.setEnabled(False)
        self.prompt.textChanged.connect(lambda: copy_button.setEnabled(bool(self.prompt.toPlainText())))
        layout.addWidget(QLabel("2. Вставьте ответ, проверьте факты и отредактируйте результат."))
        self.answer = QPlainTextEdit()
        self.answer.setPlaceholderText("Здесь можно проверить и исправить ответ перед сохранением.")
        layout.addWidget(self.answer)
        actions = line(layout)
        button(actions, "Вставить ответ", self.answer.paste)
        button(actions, "Сохранить как…", lambda: attempt(self, self.store))
        button(actions, "Заменить текст…", lambda: attempt(self, self.replace_open))
        layout.addWidget(QLabel(f"При замене будет изменён файл «{bridge.card.path.name}». Потребуется подтверждение."))
        button(actions, "В черновик…", lambda: attempt(self, self.draft))

    def prepare(self):
        self.prompt.clear()
        source = ""
        b = self.bridge
        if self.source.currentIndex():
            path = child(b.card.folder / "Тексты", self.source.currentText() + ".txt")
            source = path.read_text(encoding="utf-8-sig") if path.exists() else ""
            if not source.strip():
                raise ValueError("Выбранный текст пока пуст.")
        self.prompt.setPlainText(assistant_prompt(b.db, b.sid, b.position.currentData(),
                                                   self.task.currentText(), source))

    def reject(self):
        if self.answer.toPlainText().strip() and QMessageBox.question(
                self, "Ответ ИИ", "Закрыть без сохранения ответа?"
        ) != QMessageBox.StandardButton.Yes:
            return
        super().reject()

    def copy(self):
        if self.prompt.toPlainText():
            QApplication.clipboard().setText(self.prompt.toPlainText())

    def result_text(self):
        value = self.answer.toPlainText().strip()
        if not value:
            raise ValueError("Сначала вставьте ответ.")
        return value

    def replace_open(self):
        value = self.result_text()
        card = self.bridge.card
        if QMessageBox.question(self, "Подтверждение", f"Заменить текст «{card.names.currentText()}» ответом?"
                                ) != QMessageBox.StandardButton.Yes:
            return
        write_text(card.path, value, self.snapshot)
        card.load_text()
        card.tabs.setCurrentIndex(2)
        self.accept()

    def store(self):
        text = self.result_text()
        card = self.bridge.card
        name, ok = QInputDialog.getText(self, "Сохранить ответ", "Имя текста без расширения",
                                        text=self.task.currentText())
        if ok and name.strip():
            path = child(card.folder / "Тексты", name.strip() + ".txt")
            if path.exists():
                raise ValueError("Этот файл уже существует. Выберите другое имя.")
            write_text(path, text, None)
            card.refresh()
            card.switch(card.names.findText(name.strip(), Qt.MatchFlag.MatchFixedString))
            card.tabs.setCurrentIndex(2)
            self.accept()

    def draft(self):
        self.bridge.draft(response=self.result_text())
        if self.bridge.post_id:
            self.accept()
