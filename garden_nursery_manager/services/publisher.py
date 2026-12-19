"""Общий интерфейс отправки публикации на площадку."""
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import quote, quote_plus


def redact_secret(value: object, secret: str | None) -> str:
    """Удаляет токен в исходном и URL-кодированном виде из текста ошибки."""
    text = str(value)
    if secret:
        for variant in {secret, quote(secret, safe=""), quote_plus(secret)}:
            text = text.replace(variant, "***")
    return text


@dataclass(frozen=True)
class PublishResult:
    external_id: str
    url: str


class PublishError(Exception):
    """Отправка не удалась. unknown=True: запрос мог дойти до площадки, результат неизвестен."""

    def __init__(self, message: str, unknown: bool = False):
        super().__init__(message)
        self.unknown = unknown


class Publisher(Protocol):
    platform: str

    def publish(self, text: str, photos: list[str], guid: str) -> PublishResult: ...
