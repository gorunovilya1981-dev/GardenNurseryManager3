"""Хранение секретов (токены площадок) вне базы данных."""
from typing import Protocol

SERVICE = "GardenNurseryManager"


class SecretStoreError(RuntimeError):
    """Хранилище секретов недоступно."""


class SecretStore(Protocol):
    def get(self, name: str) -> str | None: ...
    def set(self, name: str, value: str) -> None: ...
    def delete(self, name: str) -> None: ...


class KeyringSecretStore:
    """Диспетчер учётных данных Windows (через keyring); токены не попадают ни в базу, ни в резервные копии."""

    def get(self, name: str) -> str | None:
        try:
            import keyring
            return keyring.get_password(SERVICE, name)
        except Exception as exc:
            raise SecretStoreError(f"Хранилище паролей недоступно: {exc}") from exc

    def set(self, name: str, value: str) -> None:
        try:
            import keyring
            keyring.set_password(SERVICE, name, value)
        except Exception as exc:
            raise SecretStoreError(f"Не удалось сохранить в хранилище паролей: {exc}") from exc

    def delete(self, name: str) -> None:
        try:
            import keyring
            keyring.delete_password(SERVICE, name)
        except Exception as exc:
            if exc.__class__.__name__ != "PasswordDeleteError":
                raise SecretStoreError(f"Не удалось удалить из хранилища паролей: {exc}") from exc


class MemorySecretStore:
    """Хранилище в памяти для тестов."""

    def __init__(self):
        self.values: dict[str, str] = {}

    def get(self, name):
        return self.values.get(name)

    def set(self, name, value):
        self.values[name] = value

    def delete(self, name):
        self.values.pop(name, None)
