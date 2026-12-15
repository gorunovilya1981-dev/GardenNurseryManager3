"""Настройки текстов: контакт для заказа, правила стиля, примеры публикаций."""
import sqlite3
from ..domain import DEFAULT_CONTACT, DEFAULT_STYLE
from .settings_service import SettingsService

KEYS = {"contact": "content_contact", "style": "content_style", "examples": "content_examples"}


def load_content_settings(conn: sqlite3.Connection) -> dict:
    """Возвращает contact, style и examples; для пустых значений подставляет умолчания (кроме примеров)."""
    service = SettingsService(conn)
    return {
        "contact": (service.get(KEYS["contact"], "") or "").strip() or DEFAULT_CONTACT,
        "style": (service.get(KEYS["style"], "") or "").strip() or DEFAULT_STYLE,
        "examples": (service.get(KEYS["examples"], "") or "").strip(),
    }


def save_content_settings(conn: sqlite3.Connection, contact: str, style: str, examples: str) -> None:
    service = SettingsService(conn)
    for name, value in (("contact", contact), ("style", style), ("examples", examples)):
        service.set(KEYS[name], (value or "").strip())
