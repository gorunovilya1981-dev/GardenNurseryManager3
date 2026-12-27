import sqlite3

import pytest

from garden_nursery_manager.services.plant_library import Library


@pytest.fixture
def library(tmp_path):
    db = sqlite3.connect(":memory:")
    db.executescript("""
        CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE species(id INTEGER PRIMARY KEY, name TEXT);
        INSERT INTO species VALUES(1,'Пион Alba (1990)');
    """)
    for section in ("Фото", "Видео", "Тексты"):
        (tmp_path / "01_Растения/Пион/Пион Alba" / section).mkdir(parents=True)
    (tmp_path / "Реестр.csv").write_text(
        "Растение;Путь\n" + "Пион ALBA (1990);01_Растения/Пион/Пион Alba\n" * 2, encoding="utf-8-sig")
    lib = Library(db)
    lib.connect(tmp_path)
    yield lib
    db.close()


def test_link(library, tmp_path):
    assert Library(library.db).folder(1) == tmp_path / "01_Растения/Пион/Пион Alba"
    with (tmp_path / "Реестр.csv").open("a", encoding="utf8") as f:
        f.write("Пион Alba (1990);01_Растения/Пион/../../../outside\n")
    with pytest.raises(ValueError):
        library.connect(tmp_path)
    assert library.folder(1).name == "Пион Alba"


def test_files(library, tmp_path):
    from garden_nursery_manager.services.plant_library import import_file, write_text

    folder = library.folder(1)
    source = tmp_path / "куст.mp4"
    source.write_bytes(b"first")
    first = import_file(folder, source)
    source.write_bytes(b"second")
    second = import_file(folder, source)
    assert first.read_bytes() == b"first"
    assert second.read_bytes() == source.read_bytes()
    text = folder / "Тексты/Описание.txt"
    write_text(text, "Описание", None)
    old = text.read_bytes()
    text.write_bytes(b"external")
    with pytest.raises(ValueError):
        write_text(text, "Правка", old)
    assert text.read_bytes() == b"external"


def test_card(library, tmp_path, qapp):
    from PySide6.QtGui import QImage
    from garden_nursery_manager.ui.widgets.plant_library import PlantCard

    photo = tmp_path / "пион.png"
    img = QImage(30, 30, QImage.Format.Format_RGB32)
    img.fill(123)
    assert img.save(str(photo))
    card = PlantCard(library, 1)
    card.add_files([photo])
    assert card.photos.count() == 1
    card.photos.setCurrentRow(0)
    card.make_main()
    card.editor.setPlainText("Мой пион")
    card.reject()
    other = PlantCard(library, 1)
    assert other.editor.toPlainText() == "Мой пион"
    assert other.photos.item(0).text().startswith("★")
    assert photo.exists()
    other.reject()


def test_catalog_cover_and_external_edit(library, tmp_path, qapp):
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QTableWidget, QTableWidgetItem
    from garden_nursery_manager.ui.widgets.plant_library import PlantCard, catalog_covers

    card = PlantCard(library, 1)
    directory = library.folder(1)
    img = QImage(20, 20, QImage.Format.Format_RGB32)
    img.fill(42)
    assert img.save(str(directory / "Фото/Куст.jpg"))
    card.refresh()
    card.photos.setCurrentRow(0)
    card.make_main()
    table = QTableWidget(2, 2)
    for i in range(2):
        table.setItem(i, 1, QTableWidgetItem("Пион"))
    catalog_covers(library.db, table, [{"species_id": 1}] * 2)
    assert all(not table.item(i, 1).icon().isNull() for i in range(2))
    card.tabs.setCurrentIndex(2)
    card.editor.setPlainText("Первый текст")
    card.switch(1)
    card.editor.setPlainText("Второй текст")
    card.switch(0)
    path = directory / "Тексты/Описание.txt"
    path.write_text("Из Проводника", encoding="utf8")
    card.refresh()
    assert card.editor.toPlainText() == "Из Проводника"
    assert (directory / "Тексты/Продажа.txt").read_text(encoding="utf8") == "Второй текст"
    card.reject()


def test_video_and_archive(library, qapp, monkeypatch):
    from PySide6.QtWidgets import QInputDialog, QMessageBox
    from garden_nursery_manager.ui.widgets.plant_library import PlantCard

    video = library.folder(1) / "Видео/1.mp4"
    video.write_bytes(b"sample")
    card = PlantCard(library, 1)
    card.videos.setCurrentRow(0)
    monkeypatch.setattr(QInputDialog, "getMultiLineText", lambda *args: ("Рост", True))
    card.comment()
    card.videos.setCurrentRow(0)
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kw: ("Сад", True))
    card.rename_video()
    assert card.videos.item(0).toolTip() == "Рост"
    card.videos.setCurrentRow(0)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    card.archive(card.videos)
    assert (library.root / "05_Архив/Пион/Пион Alba/Видео/Сад.mp4").read_bytes() == b"sample"
    card.reject()
