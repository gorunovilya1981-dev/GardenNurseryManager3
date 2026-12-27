"""Внешняя библиотека сортов. Пути сохраняются в штатных настройках SQLite."""
import csv
import os
import shutil
from tempfile import NamedTemporaryFile
import json
import sqlite3
from pathlib import Path

from .position_service import position_key, species_name
from .settings_service import SettingsService

SECTIONS = ("Фото", "Видео", "Тексты")


def inside(root: Path, path: Path) -> Path:
    resolved = path.resolve()
    if not path.absolute().is_relative_to(root.absolute()) or resolved != path.absolute():
        raise ValueError(f"Недопустимый путь или ссылка: {path}")
    return path


class Library:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.settings = SettingsService(db)
        self.index = json.loads(self.settings.get("library_index", "{}") or "{}")
        self.root = Path(self.index.get("root", Path.home() / "Documents/GardenNurseryContent"))

    def connect(self, root: Path) -> str:
        root = root.resolve(strict=True)
        paths = {}
        owners = {}
        with (root / "Реестр.csv").open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream, delimiter=";"):
                name = position_key(row.get("Растение"), None)[0]
                rel = Path((row.get("Путь") or "").replace("\\", "/"))
                if (not name or len(rel.parts) != 3 or rel.parts[0] != "01_Растения"
                        or ".." in rel.parts or ":" in str(rel)):
                    raise ValueError(f"Проверьте строку реестра: {name}")
                folder = inside(root, root / rel)
                if paths.setdefault(name, str(rel)) != str(rel) or owners.setdefault(folder, name) != name:
                    raise ValueError(f"Неоднозначная запись: {name}")
                for section in SECTIONS:
                    if not inside(root, folder / section).is_dir():
                        raise ValueError(f"Нет папки: {folder / section}")
        links = {}
        missing = []
        seen = set()
        for sid, title in self.db.execute("SELECT id,name FROM species"):
            key = position_key(title, None)[0]
            if key not in paths:
                missing.append(title)
                continue
            if key in seen:
                raise ValueError(f"Повтор растения в базе: {title}")
            seen.add(key)
            links[str(sid)] = [key, paths[key]]
        if not paths or (missing and not links):
            raise ValueError("Нет совпадений с реестром. Проверьте папку библиотеки.")
        index = {"root": str(root), "links": links}
        self.settings.set("library_index", json.dumps(index, ensure_ascii=False))
        self.index, self.root = index, root
        return (f"Папок: {len(paths)}. Привязано растений: {len(links)}. "
                f"Без привязки: {len(missing)}.\n" + "\n".join(missing[:10]))

    def folder(self, sid: int, *, reconnect: bool = True) -> Path:
        name = position_key(species_name(self.db, sid), None)[0]
        link = self.index.get("links", {}).get(str(sid))
        if not link or link[0] != name:
            if not reconnect:
                raise ValueError("Обновите связи в настройках библиотеки.")
            self.connect(self.root)
            link = self.index["links"].get(str(sid))
        if not link:
            raise ValueError("Растение не найдено в Реестре.csv. Проверьте название и обновите библиотеку.")
        path = inside(self.root, self.root / link[1])
        for section in SECTIONS:
            if not inside(self.root, path / section).is_dir():
                raise ValueError(f"Не найдена папка: {path / section}")
        return path


PHOTO = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
VIDEO = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v"}
TEXTS = ["Описание", "Продажа", "Уход", "Наблюдения", "Дополнительные материалы"]


def child(folder: Path, name: str) -> Path:
    if (not name or name.startswith(".") or name.rstrip(" .") != name
            or any(c in name for c in '<>:"/\\|?*') or (os.path.isreserved(name) if hasattr(os.path, "isreserved") else Path(name).is_reserved())):
        raise ValueError("Недопустимое имя файла")
    return inside(folder, folder / name)


def import_file(folder: Path, source: Path) -> Path:
    ext = source.suffix.lower()
    if ext not in PHOTO | VIDEO or not source.is_file():
        raise ValueError(f"Формат не поддерживается: {source.name}")
    directory = folder / ("Фото" if ext in PHOTO else "Видео")
    target = child(directory, source.name)
    if source.resolve() == target:
        return target
    number = 1
    while target.exists():
        number += 1
        target = child(directory, f"{source.stem} ({number}){source.suffix}")
    with source.open("rb") as src:
        with target.open("xb") as dst:
            try:
                shutil.copyfileobj(src, dst)
            except OSError:
                dst.close()
                target.unlink(missing_ok=True)
                raise
    return target


def write_text(path: Path, text: str, original: bytes | None) -> bytes:
    child(path.parent, path.name)
    data = text.encode("utf-8")
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
    try:
        temp.write_bytes(data)
        if (path.read_bytes() if path.exists() else None) != original:
            raise ValueError("Файл изменён извне. Сохраните копию или перечитайте текст.")
        if original is None:
            try:
                if os.name == "nt":
                    temp.rename(path)
                else:
                    os.link(temp, path)
            except FileExistsError:
                raise ValueError("Файл уже создан другим редактором. Сохраните копию.") from None
        else:
            temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return data
