"""Подготовка фото к отправке: уменьшение размера (на медленном соединении важен каждый мегабайт)."""
from __future__ import annotations
from pathlib import Path
from .publisher import PublishError

MAX_SIDE = 1600
KEEP_AS_IS_BYTES = 1_500_000
TELEGRAM_MAX_BYTES = 10 * 1024 * 1024


def prepare_photo(path: str, max_side: int = MAX_SIDE, quality: int = 85) -> tuple[str, bytes, str]:
    """Возвращает (имя файла, содержимое, mime). Небольшие JPEG/PNG уходят как есть, остальные уменьшаются до JPEG."""
    from PySide6.QtCore import QBuffer, QIODevice, Qt
    from PySide6.QtGui import QImage
    file = Path(path)
    if not file.is_file():
        raise PublishError(f"Файл фото не найден: {file.name}")
    data = file.read_bytes()
    image = QImage()
    if not image.loadFromData(data):
        raise PublishError(f"Файл «{file.name}» не удалось прочитать как изображение")
    width, height = image.width(), image.height()
    if max(width, height) / max(1, min(width, height)) > 20:
        raise PublishError(f"Фото «{file.name}» слишком вытянутое: Telegram принимает соотношение сторон не больше 20")
    suffix = file.suffix.lower()
    if max(width, height) <= max_side and len(data) <= KEEP_AS_IS_BYTES and suffix in (".jpg", ".jpeg", ".png"):
        return file.name, data, "image/png" if suffix == ".png" else "image/jpeg"
    if max(width, height) > max_side:
        image = image.scaled(max_side, max_side, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "JPEG", quality):
        raise PublishError(f"Не удалось подготовить фото «{file.name}»")
    result = bytes(buffer.data())
    if len(result) > TELEGRAM_MAX_BYTES:
        raise PublishError(f"Фото «{file.name}» больше 10 МБ даже после уменьшения")
    return file.stem + ".jpg", result, "image/jpeg"
