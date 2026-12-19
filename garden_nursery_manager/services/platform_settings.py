"""Несекретные настройки площадок; токены лежат в хранилище секретов."""
import re
import sqlite3
from urllib.parse import urlsplit
from ..domain import DEFAULT_VK_API_BASE, DEFAULT_VK_GROUP_ID
from .secret_store import SecretStore
from .settings_service import SettingsService

VK_TOKEN = "vk_token"


def normalize_api_base(value: str, default: str = "") -> str:
    """Разрешает HTTPS-адрес API без учётных данных, запроса и фрагмента."""
    address = (value or default).strip().rstrip("/")
    if not address:
        return ""
    try:
        url = urlsplit(address)
    except ValueError:
        raise ValueError("Укажите корректный HTTPS-адрес API") from None
    if url.scheme != "https" or not url.hostname:
        raise ValueError("Адрес API должен начинаться с https://")
    if url.username or url.password or url.query or url.fragment:
        raise ValueError("Адрес API не должен содержать учётные данные, параметры или фрагмент")
    return address


def load_vk_settings(conn: sqlite3.Connection) -> dict:
    service = SettingsService(conn)
    return {"group_id": (service.get("vk_group_id", "") or "").strip() or DEFAULT_VK_GROUP_ID,
            "api_base": (service.get("vk_api_base", "") or "").strip() or DEFAULT_VK_API_BASE}


def save_vk_settings(conn: sqlite3.Connection, group_id: str, api_base: str = "") -> None:
    group_id = (group_id or "").strip().lstrip("-")
    if not re.fullmatch(r"\d{1,12}", group_id):
        raise ValueError("Идентификатор сообщества — это число без «club» и «-», например 163525039")
    api_base = normalize_api_base(api_base)
    service = SettingsService(conn)
    service.set("vk_group_id", group_id)
    service.set("vk_api_base", api_base)


def vk_token(secrets: SecretStore) -> str | None:
    return (secrets.get(VK_TOKEN) or "").strip() or None

TELEGRAM_TOKEN = "telegram_token"
_CHAT = re.compile(r"@?[A-Za-z][A-Za-z0-9_]{3,31}|-?\d{5,}")


def normalize_chat(chat: str) -> str:
    """@имя или числовой номер канала; имя без «@» дополняется."""
    chat = (chat or "").strip()
    if chat.startswith(("https://t.me/", "http://t.me/")):
        chat = chat.rsplit("/", 1)[-1]
    if not _CHAT.fullmatch(chat):
        raise ValueError("Канал укажите как @имя_канала или числовой номер (например -1001234567890)")
    return chat if chat.lstrip("-").isdigit() or chat.startswith("@") else "@" + chat


def load_telegram_settings(conn: sqlite3.Connection) -> dict:
    from ..domain import DEFAULT_TELEGRAM_API_BASE
    service = SettingsService(conn)
    return {"chat": (service.get("telegram_chat", "") or "").strip(),
            "api_base": (service.get("telegram_api_base", "") or "").strip() or DEFAULT_TELEGRAM_API_BASE,
            "proxy": (service.get("telegram_proxy", "") or "").strip()}


def save_telegram_settings(conn: sqlite3.Connection, chat: str, api_base: str = "", proxy: str = "") -> None:
    chat = normalize_chat(chat)
    api_base = normalize_api_base(api_base)
    proxy = (proxy or "").strip()
    if proxy and not proxy.startswith(("http://", "https://", "socks5://", "socks5h://")):
        raise ValueError("Прокси укажите как http://хост:порт или socks5://хост:порт")
    service = SettingsService(conn)
    service.set("telegram_chat", chat)
    service.set("telegram_api_base", api_base)
    service.set("telegram_proxy", proxy)


def telegram_token(secrets: SecretStore) -> str | None:
    return (secrets.get(TELEGRAM_TOKEN) or "").strip() or None

MAX_TOKEN = "max_token"


def normalize_max_chat(chat: str) -> str:
    """Числовой номер канала Max (может быть отрицательным)."""
    chat = (chat or "").strip()
    if not re.fullmatch(r"-?\d{3,}", chat):
        raise ValueError("Номер канала Max — это число (например -72012345678901); узнать его можно кнопкой «Найти канал»")
    return str(int(chat))


def load_max_settings(conn: sqlite3.Connection) -> dict:
    from ..domain import DEFAULT_MAX_API_BASE
    service = SettingsService(conn)
    return {"chat_id": (service.get("max_chat_id", "") or "").strip(),
            "api_base": (service.get("max_api_base", "") or "").strip() or DEFAULT_MAX_API_BASE,
            "ca_bundle": (service.get("max_ca_bundle", "") or "").strip()}


def save_max_settings(conn: sqlite3.Connection, chat_id: str, api_base: str = "", ca_bundle: str = "") -> None:
    chat_id = normalize_max_chat(chat_id)
    api_base = normalize_api_base(api_base)
    ca_bundle = (ca_bundle or "").strip()
    if ca_bundle:
        from pathlib import Path
        if not Path(ca_bundle).is_file():
            raise ValueError("Файл сертификатов не найден: укажите путь к файлу .pem или оставьте поле пустым")
    service = SettingsService(conn)
    service.set("max_chat_id", chat_id)
    service.set("max_api_base", api_base)
    service.set("max_ca_bundle", ca_bundle)


def max_token(secrets: SecretStore) -> str | None:
    return (secrets.get(MAX_TOKEN) or "").strip() or None
