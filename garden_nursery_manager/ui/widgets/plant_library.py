"""Карточка общей библиотеки растения."""
import csv
import sqlite3
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QSize, QUrl, QFileSystemWatcher
from PySide6.QtGui import QDesktopServices, QIcon, QImageReader, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFileDialog, QHBoxLayout, QInputDialog,
    QLabel, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
    QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from ...services.plant_library import (
    Library, PHOTO, VIDEO, TEXTS, child, import_file, write_text, inside, species_name,
)

ERRORS = (OSError, ValueError, sqlite3.Error, csv.Error, RuntimeError)
ROLE = Qt.ItemDataRole.UserRole
KEEP = Qt.AspectRatioMode.KeepAspectRatio


def button(layout, label, action):
    b = QPushButton(label)
    b.setAutoDefault(False)
    b.clicked.connect(lambda: action())
    layout.addWidget(b)
    return b


def line(layout):
    bar = QHBoxLayout()
    layout.addLayout(bar)
    return bar


def launch(path):
    if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
        raise ValueError(f"Не удалось открыть {path.name}")


def attempt(parent, action):
    try:
        action()
    except ERRORS as error:
        QMessageBox.warning(parent, "Библиотека растений", str(error))


def configure(parent, db):
    lib = Library(db)
    dialog = QDialog(parent)
    dialog.setWindowTitle("Библиотека контента")
    layout = QVBoxLayout(dialog)
    label = QLabel(str(lib.root))
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    layout.addWidget(label)
    status = QLabel("Выберите папку с файлом Реестр.csv. При проверке обновятся связи с растениями.")
    status.setWordWrap(True)
    layout.addWidget(status)
    dialog.resize(540, 180)

    def update(change=False):
        name = QFileDialog.getExistingDirectory(dialog, "Библиотека", str(lib.root)) if change else str(lib.root)
        if name:
            status.setText(lib.connect(Path(name)))
            label.setText(str(lib.root))

    bar = line(layout)
    button(bar, "Изменить…", lambda: attempt(dialog, lambda: update(True)))
    button(bar, "Проверить и обновить", lambda: attempt(dialog, update))
    button(bar, "Открыть папку", lambda: attempt(dialog, lambda: launch(lib.root)))
    layout.addWidget(QLabel("Внешние файлы нужно резервировать отдельно от базы приложения."))
    dialog.exec()


def open_card(parent, db, sid, content=None, preferred=None):
    if not sid:
        QMessageBox.information(parent, "Материалы", "Выберите позицию, связанную с растением.")
        return

    def show():
        card = PlantCard(Library(db), sid)
        try:
            from .library_content import CardContent
            bridge = CardContent(card, content, preferred) if content else None
            card.exec()
            if bridge and bridge.post_id:
                content.show_library_post(bridge.post_id)
                if parent is not content:
                    parent.navigate("Контент")
        finally:
            card.deleteLater()

    attempt(parent, show)


def image(path, size):
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    if reader.size().isValid():
        reader.setScaledSize(reader.size().scaled(size, KEEP))
    return QPixmap.fromImage(reader.read())


def catalog_covers(db, table, rows):
    from PySide6.QtGui import QPixmapCache

    covers = dict(db.execute("SELECT key,value FROM settings WHERE key LIKE 'library_main:%' AND value<>''"))
    if not covers:
        return
    lib = Library(db)
    for i, plant in enumerate(rows):
        sid = plant["species_id"]
        name = covers.get(f"library_main:{sid}")
        link = lib.index.get("links", {}).get(str(sid))
        if not name or not link:
            continue
        try:
            path = child(lib.root / link[1] / "Фото", name)
            if not path.is_relative_to(lib.root) or path.suffix.lower() not in PHOTO:
                continue
            key = f"cover:{path}:{path.stat().st_mtime_ns}"
            pix = QPixmapCache.find(key)
            if not pix:
                pix = image(path, QSize(48, 48))
                QPixmapCache.insert(key, pix)
            table.item(i, 1).setIcon(QIcon(pix))
        except (OSError, ValueError):
            continue  # Отключённый диск не должен мешать работе каталога.


class VideoPreview(QWidget):
    """Декодируем по одному кадру без звука, только на вкладке видео."""
    def __init__(self, card):
        super().__init__(card)
        self.hide()
        self.card = card
        self.player = None
        self.timeout = QTimer(self, singleShot=True, interval=5000)
        self.timeout.timeout.connect(self.advance)

    def start(self):
        self.stop()
        self.row = -1
        self.advance()

    def stop(self):
        self.timeout.stop()
        if self.player:
            player, self.player = self.player, None
            player.stop()
            player.setSource(QUrl())
            player.deleteLater()

    def advance(self):
        self.stop()
        self.row += 1
        grid = self.card.videos
        if self.row >= grid.count() or self.card.tabs.currentIndex() != 1:
            return
        from PySide6.QtMultimedia import QMediaPlayer, QVideoSink
        item = grid.item(self.row)
        player = self.player = QMediaPlayer(self)
        sink = QVideoSink(player)
        player.setVideoSink(sink)

        def frame_ready(frame):
            if self.player is not player or not frame.isValid() or not self.timeout.isActive():
                return
            pix = QPixmap.fromImage(frame.toImage().scaled(grid.iconSize(), KEEP))
            if pix.isNull():
                return
            item.setIcon(QIcon(pix))
            seconds = player.duration() // 1000
            item.setText(f"{seconds // 60}:{seconds % 60:02}  {item.data(ROLE)}")
            self.timeout.start(1)

        sink.videoFrameChanged.connect(frame_ready)
        player.errorOccurred.connect(lambda *_: self.timeout.start(1) if self.player is player else None)
        self.timeout.start(5000)
        player.setSource(QUrl.fromLocalFile(str(self.card.folder / "Видео" / item.data(ROLE))))
        player.play()


class Viewer(QDialog):
    def __init__(self, parent, paths, index):
        super().__init__(parent)
        self.paths, self.index = paths, index
        self.label = QLabel()
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet("background:#131819;color:white")
        layout = QVBoxLayout(self)
        layout.addWidget(self.label, 1)
        self.caption = QLabel()
        layout.addWidget(self.caption)
        for key, step in (("Left", -1), ("Right", 1)):
            QShortcut(key, self).activated.connect(lambda n=step: self.display(n))
        QTimer.singleShot(0, self.display)

    def display(self, step=0):
        self.index = (self.index + step) % len(self.paths)
        path = self.paths[self.index]
        self.label.setPixmap(image(path, self.size() - QSize(60, 110)))
        self.caption.setText(f"{path.name}    •    ← →  перелистывание    •    Esc  закрыть")


class PlantCard(QDialog):
    def __init__(self, lib: Library, sid: int):
        super().__init__()
        self.lib, self.sid = lib, sid
        self.folder = lib.folder(sid)
        self.key = f"library_main:{sid}"
        title = species_name(lib.db, sid)
        self.setWindowTitle("Материалы растения • " + title)
        self.resize(930, 650)
        self.setAcceptDrops(True)
        layout = QVBoxLayout(self)
        head = line(layout)
        self.cover = QLabel()
        self.cover.setFixedSize(146, 104)
        head.addWidget(self.cover)
        info = QVBoxLayout()
        head.addLayout(info, 1)
        name = QLabel(title)
        name.setWordWrap(True)
        name.setStyleSheet("font-size:18px;font-weight:bold;color:#245a41")
        info.addWidget(name)
        self.summary = QLabel()
        info.addWidget(self.summary)
        button(head, "Открыть папку", lambda: attempt(self, lambda: launch(self.folder)))
        button(head, "Обновить", lambda: attempt(self, self.refresh))
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.photos = self.gallery("Фото")
        self.videos = self.gallery("Видео")
        self.text_tab()
        self.preview = VideoPreview(self)
        self.tabs.currentChanged.connect(lambda *_: self.preview.start())
        self.reload = QTimer(self, singleShot=True, interval=400)
        self.reload.timeout.connect(lambda: attempt(self, self.refresh))
        self.watcher = QFileSystemWatcher([str(self.folder / s) for s in ("Фото", "Видео", "Тексты")], self)
        self.watcher.directoryChanged.connect(lambda *_: self.reload.start())
        self.watcher.fileChanged.connect(lambda *_: self.reload.start())
        self.refresh()
        self.load_text()

    def gallery(self, section):
        page = QWidget()
        self.tabs.addTab(page, section)
        layout = QVBoxLayout(page)
        bar = line(layout)
        grid = QListWidget()
        grid.setViewMode(QListWidget.ViewMode.IconMode)
        grid.setMovement(QListWidget.Movement.Static)
        grid.setResizeMode(QListWidget.ResizeMode.Adjust)
        grid.setIconSize(QSize(168, 122))
        grid.setGridSize(QSize(195, 175))
        grid.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        grid.setAcceptDrops(False)
        button(bar, "Добавить…", lambda: self.choose(section))
        button(bar, "Просмотр", lambda: attempt(self, lambda: self.view(grid)))
        if section == "Фото":
            button(bar, "Сделать главным", lambda: attempt(self, self.make_main))
        else:
            button(bar, "Переименовать", lambda: attempt(self, self.rename_video))
            button(bar, "Комментарий", lambda: attempt(self, self.comment))
        button(bar, "В архив", lambda: attempt(self, lambda: self.archive(grid)))
        layout.addWidget(grid, 1)
        layout.addWidget(QLabel("Перетащите файлы сюда или дважды щёлкните для просмотра."))
        grid.itemDoubleClicked.connect(lambda *_: attempt(self, lambda: self.view(grid)))
        return grid

    def refresh(self):
        self.preview.stop()
        main = self.lib.settings.get(self.key) or ""
        self.cover.setText("Нет главного фото")
        for i, (grid, section, formats) in enumerate(((self.photos, "Фото", PHOTO), (self.videos, "Видео", VIDEO))):
            selected_names = {item.data(ROLE) for item in grid.selectedItems()}
            grid.clear()
            for path in sorted((self.folder / section).iterdir()):
                if path.suffix.lower() not in formats or not path.is_file():
                    continue
                inside(self.folder, path)
                item = QListWidgetItem(path.name)
                item.setData(ROLE, path.name)
                item.setToolTip(path.name)
                if i == 0:
                    pix = image(path, grid.iconSize())
                    item.setIcon(QIcon(pix))
                    if main == path.name:
                        item.setText("★ " + path.name)
                        self.cover.setPixmap(pix.scaled(self.cover.size(), KEEP))
                else:
                    item.setText("▶ " + path.name)
                    item.setToolTip(self.lib.settings.get(self.video_key(path)) or path.name)
                grid.addItem(item)
                if path.name in selected_names:
                    item.setSelected(True)
            self.tabs.setTabText(i, f"{section} ({grid.count()})")
        self.preview.start()
        texts = [p.stem for p in (self.folder / "Тексты").iterdir()
                 if p.suffix.lower() == ".txt" and p.is_file()]
        for text in texts:
            if self.names.findText(text, Qt.MatchFlag.MatchFixedString) < 0:
                self.names.addItem(text)
        self.summary.setText(f"Фото: {self.photos.count()}   •   Видео: {self.videos.count()}   •   Тексты: {len(texts)}")
        if self.path and self.path.exists() and not self.watcher.files():
            self.watcher.addPath(str(self.path))
        if not self.dirty and self.path and self.read() != self.original:
            self.load_text()

    def selected(self, grid):
        if not grid.currentItem():
            raise ValueError("Сначала выберите файл.")
        return child(self.folder / ("Фото" if grid is self.photos else "Видео"), grid.currentItem().data(ROLE))

    def make_main(self):
        path = self.selected(self.photos)
        if image(path, self.cover.size()).isNull():
            raise ValueError("Не удалось прочитать изображение.")
        self.lib.settings.set(self.key, path.name)
        self.refresh()

    def view(self, grid):
        path = self.selected(grid)
        if grid is self.videos:
            launch(path)
        else:
            viewer = Viewer(self, [path.parent / grid.item(i).data(ROLE) for i in range(grid.count())], grid.currentRow())
            viewer.showFullScreen()
            viewer.exec()
            viewer.deleteLater()

    def video_key(self, path):
        return f"library_video:{self.sid}:{path.name}"

    def comment(self):
        key = self.video_key(self.selected(self.videos))
        value, ok = QInputDialog.getMultiLineText(self, "Видео", "Комментарий", self.lib.settings.get(key) or "")
        if ok:
            self.lib.settings.set(key, value)
            self.refresh()

    def rename_video(self):
        self.preview.stop()
        path = self.selected(self.videos)
        value, ok = QInputDialog.getText(self, "Видео", "Название без расширения", text=path.stem)
        if ok and value.strip() and value != path.stem:
            new = child(path.parent, value.strip() + path.suffix)
            if new.exists():
                raise ValueError("Такое имя уже занято.")
            path.rename(new)
            self.lib.settings.set(self.video_key(new), self.lib.settings.get(self.video_key(path)) or "")
            self.lib.settings.set(self.video_key(path), "")
            self.refresh()

    def archive(self, grid):
        self.preview.stop()
        files = grid.selectedItems()
        if not files or QMessageBox.question(self, "Архив", f"Переместить в архив файлов: {len(files)}?") != QMessageBox.StandardButton.Yes:
            return
        section = "Фото" if grid is self.photos else "Видео"
        target = inside(self.lib.root, self.lib.root / "05_Архив" / self.folder.parent.name / self.folder.name / section)
        target.mkdir(parents=True, exist_ok=True)
        for item in files:
            path = child(self.folder / section, item.data(ROLE))
            dest = child(target, path.name)
            if dest.exists():
                raise ValueError(f"В архиве уже есть {path.name}")
            path.rename(dest)
            if grid is self.photos and path.name == self.lib.settings.get(self.key):
                self.lib.settings.set(self.key, "")
        self.refresh()

    def choose(self, section):
        formats = PHOTO if section == "Фото" else VIDEO
        mask = " ".join("*" + x for x in sorted(formats))
        files, _ = QFileDialog.getOpenFileNames(self, section, "", f"{section} ({mask})")
        if files:
            self.add_files([Path(f) for f in files])

    def add_files(self, files):
        for path in files:
            attempt(self, lambda: import_file(self.folder, path))
        attempt(self, self.refresh)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self.add_files([Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()])

    def text_tab(self):
        page = QWidget()
        self.tabs.addTab(page, "Тексты")
        layout = QVBoxLayout(page)
        bar = line(layout)
        self.names = QComboBox()
        self.names.addItems(TEXTS)
        bar.addWidget(self.names, 1)
        self.names.activated.connect(lambda i: attempt(self, lambda: self.switch(i)))
        button(bar, "Новый текст", lambda: attempt(self, self.new_text))
        button(bar, "Сохранить копию", lambda: attempt(self, lambda: self.new_text(True)))
        button(bar, "Перечитать", self.revert)
        self.editor = QPlainTextEdit()
        self.editor.setAcceptDrops(False)
        self.editor.setPlaceholderText("Введите текст. Изменения сохраняются автоматически.")
        layout.addWidget(self.editor)
        foot = line(layout)
        self.status = QLabel()
        foot.addWidget(self.status, 1)
        button(foot, "Копировать", lambda: QApplication.clipboard().setText(self.editor.toPlainText()))
        button(foot, "Сохранить", self.save)
        self.timer = QTimer(self, singleShot=True, interval=1000)
        self.timer.timeout.connect(self.save)
        self.editor.textChanged.connect(self.changed)
        self.path = self.original = None
        self.dirty = False
        self.current = 0

    def changed(self):
        self.dirty = True
        self.status.setText(f"{len(self.editor.toPlainText())} символов • Изменено")
        self.timer.start()

    def read(self):
        child(self.path.parent, self.path.name)
        return self.path.read_bytes() if self.path.exists() else None

    def load_text(self):
        path = child(self.folder / "Тексты", self.names.currentText() + ".txt")
        raw = path.read_bytes() if path.exists() else None
        value = (raw or b"").decode("utf-8-sig")
        if self.watcher.files():
            self.watcher.removePaths(self.watcher.files())
        if raw is not None:
            self.watcher.addPath(str(path))
        self.path, self.original = path, raw
        self.current = self.names.currentIndex()
        self.editor.setPlainText(value)
        self.timer.stop()
        self.dirty = False
        self.status.setText(f"{len(value)} символов • " + ("Сохранено" if raw is not None else "Новый текст"))

    def switch(self, index):
        self.names.setCurrentIndex(self.current)
        if self.save():
            self.names.setCurrentIndex(index)
            try:
                self.load_text()
            finally:
                self.names.setCurrentIndex(self.current)

    def new_text(self, copy=False):
        if not copy and not self.save():
            return
        value, ok = QInputDialog.getText(self, "Тексты", "Название без расширения")
        if ok and value.strip():
            value = value.strip()
            path = child(self.folder / "Тексты", value + ".txt")
            if path.exists() or self.names.findText(value, Qt.MatchFlag.MatchFixedString) >= 0:
                raise ValueError("Это название уже занято.")
            write_text(path, self.editor.toPlainText() if copy else "", None)
            self.names.addItem(value)
            self.names.setCurrentIndex(self.names.count() - 1)
            self.load_text()

    def revert(self):
        if not self.dirty or QMessageBox.question(self, "Перечитать", "Отменить свои изменения?") == QMessageBox.StandardButton.Yes:
            attempt(self, self.load_text)

    def save(self):
        self.timer.stop()
        if self.dirty:
            value = self.editor.toPlainText()
            try:
                self.original = write_text(self.path, value, self.original)
            except ERRORS as error:
                self.tabs.setCurrentIndex(2)
                QMessageBox.warning(self, "Текст не сохранён", str(error))
                return False
            self.dirty = False
            self.status.setText(f"{len(value)} символов • Сохранено")
        return True

    def reject(self):
        if self.save():
            self.preview.stop()
            super().reject()
