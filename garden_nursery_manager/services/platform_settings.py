"""Несекретные настройки площадок; токены лежат в хранилище секретов."""
import re
import sqlite3
from ..domain import DEFAULT_VK_API_BASE, DEFAULT_VK_GROUP_ID
from .secret_store import SecretStore
from .settings_service import SettingsService

VK_TOKEN = "vk_token"


def load_vk_settings(conn: sqlite3.Connection) -> dict:
    service = SettingsService(conn)
    return {"group_id": (service.get("vk_group_id", "") or "").strip() or DEFAULT_VK_GROUP_ID,
            "api_base": (service.get("vk_api_base", "") or "").strip() or DEFAULT_VK_API_BASE}


def save_vk_settings(conn: sqlite3.Connection, group_id: str, api_base: str = "") -> None:
    group_id = (group_id or "").strip().lstrip("-")
    if not re.fullmatch(r"\d{1,12}", group_id):
        raise ValueError("Идентификатор сообщества — это число без «club» и «-», например 163525039")
    api_base = (api_base or "").strip()
    if api_base and not api_base.startswith("https://"):
        raise ValueError("Адрес API должен начинаться с https://")
    service = SettingsService(conn)
    service.set("vk_group_id", group_id)
    service.set("vk_api_base", api_base)


def vk_token(secrets: SecretStore) -> str | None:
    return (secrets.get(VK_TOKEN) or "").strip() or None
