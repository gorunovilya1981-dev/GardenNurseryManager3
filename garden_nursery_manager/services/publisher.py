"""Общий интерфейс отправки публикации на площадку."""
from dataclasses import dataclass
from typing import Protocol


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
