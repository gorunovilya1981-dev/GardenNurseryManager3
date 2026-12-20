"""Публикация на стену сообщества VK от имени сообщества.

wall.post доступен только с ключом доступа ПОЛЬЗОВАТЕЛЯ (администратора сообщества) с правами wall и photos;
токен сообщества этот метод отклоняет. Запись защищена параметром guid от повторной отправки.
"""
from __future__ import annotations
import mimetypes
import re
from pathlib import Path
from urllib.parse import urlsplit
from ..domain import DEFAULT_VK_API_BASE
from .platform_settings import normalize_api_base
from .publisher import PublishError, PublishResult, redact_secret

API_VERSION = "5.199"
CONNECT_TIMEOUT, READ_TIMEOUT = 10, 60

ERRORS = {
    5: "Токен недействителен или отозван: получите новый токен пользователя-администратора",
    6: "VK ограничил частоту запросов: повторите через несколько секунд",
    9: "VK считает действие слишком частым: повторите позже",
    14: "VK запросил капчу: опубликуйте запись вручную",
    15: "Нет доступа: у токена нет прав wall и photos, либо пользователь не администратор сообщества",
    214: "VK запретил публикацию (нет прав на запись или исчерпан лимит записей)",
    100: "VK отклонил параметры запроса",
    203: "Нет доступа к сообществу",
}


class VkPublisher:
    platform = "vk"

    def __init__(self, token: str, group_id: str, session=None, api_base: str = "https://api.vk.com/method"):
        token = (token or "").strip()
        group_id = str(group_id or "").strip().lstrip("-")
        if not token:
            raise ValueError("Не задан токен VK")
        if not re.fullmatch(r"\d{1,12}", group_id):
            raise ValueError("Идентификатор сообщества должен быть числом")
        if session is None:
            import requests
            session = requests.Session()
        self.token, self.group_id, self.session = token, group_id, session
        self.api_base = normalize_api_base(api_base, DEFAULT_VK_API_BASE)

    # --- низкоуровневые вызовы ---
    def _timeouts(self):
        return (CONNECT_TIMEOUT, READ_TIMEOUT)

    def _clean(self, text: object) -> str:
        return redact_secret(text, self.token)

    def _call(self, method: str, **params) -> dict | list:
        """Вызов метода API. Любая сетевая ошибка здесь означает, что запись не создавалась (кроме wall.post, см. publish)."""
        import requests
        try:
            response = self.session.post(f"{self.api_base}/{method}", data={**params, "access_token": self.token, "v": API_VERSION},
                                         timeout=self._timeouts(), allow_redirects=False)
            if 300 <= response.status_code < 400:
                raise PublishError("VK вернул перенаправление: проверьте адрес API")
            payload = response.json()
        except requests.RequestException as exc:
            raise PublishError(f"Нет связи с VK: {self._clean(exc)}") from None
        except ValueError as exc:
            raise PublishError("VK вернул ответ, который не удалось прочитать") from exc
        if "error" in payload:
            error = payload["error"]
            code = int(error.get("error_code", 0))
            raise PublishError(f"{ERRORS.get(code, f'Ошибка VK API {code}')} (код {code}: {self._clean(error.get('error_msg', ''))})")
        return payload.get("response")

    def _upload(self, path: str) -> str:
        """Загружает фото на стену сообщества и возвращает вложение вида photo<owner>_<id>."""
        import requests
        file = Path(path)
        if not file.is_file():
            raise PublishError(f"Файл фото не найден: {file.name}")
        server = self._call("photos.getWallUploadServer", group_id=self.group_id)
        upload_url = server["upload_url"]
        parsed = urlsplit(upload_url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise PublishError("VK вернул небезопасный адрес загрузки фото")
        try:
            with file.open("rb") as stream:
                mime = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
                response = self.session.post(upload_url, files={"photo": (file.name, stream, mime)},
                                             timeout=(CONNECT_TIMEOUT, 120), allow_redirects=False)
                if 300 <= response.status_code < 400:
                    raise PublishError("VK вернул перенаправление при загрузке фото")
                uploaded = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise PublishError(f"Не удалось загрузить фото «{file.name}»: {self._clean(exc)}") from None
        if not uploaded.get("photo") or not uploaded.get("server") or not uploaded.get("hash"):
            raise PublishError(f"VK не принял фото «{file.name}»")
        saved = self._call("photos.saveWallPhoto", group_id=self.group_id, photo=uploaded["photo"],
                           server=uploaded["server"], hash=uploaded["hash"])
        if not saved:
            raise PublishError(f"VK не сохранил фото «{file.name}»")
        return f"photo{saved[0]['owner_id']}_{saved[0]['id']}"

    # --- публичный интерфейс ---
    def check(self) -> dict:
        """Проверяет токен и права без публикации: имя пользователя, название сообщества, возможность загрузки фото."""
        user = self._call("users.get")
        group = self._call("groups.getById", group_ids=self.group_id)
        groups = group.get("groups", group) if isinstance(group, dict) else group
        self._call("photos.getWallUploadServer", group_id=self.group_id)
        name = " ".join(filter(None, (user[0].get("first_name"), user[0].get("last_name")))) if user else "?"
        return {"user": name, "group": (groups[0].get("name") if groups else "?")}

    def publish(self, text: str, photos: list[str], guid: str) -> PublishResult:
        import requests
        if not (text or "").strip():
            raise PublishError("Пустой текст публикации")
        attachments = [self._upload(path) for path in photos]
        params = {"owner_id": f"-{self.group_id}", "from_group": 1, "message": text, "guid": guid}
        if attachments:
            params["attachments"] = ",".join(attachments)
        try:
            response = self.session.post(f"{self.api_base}/wall.post", data={**params, "access_token": self.token, "v": API_VERSION},
                                         timeout=self._timeouts(), allow_redirects=False)
        except requests.ConnectTimeout as exc:
            raise PublishError(f"Нет связи с VK: {self._clean(exc)}") from None  # запрос не ушёл: записи нет
        except requests.RequestException as exc:
            raise PublishError(f"Связь с VK оборвалась во время публикации: {self._clean(exc)}", unknown=True) from None
        if 300 <= response.status_code < 400:
            raise PublishError("VK вернул перенаправление при публикации: проверьте стену", unknown=True)
        if response.status_code >= 500:
            raise PublishError(f"Ошибка сервера VK (код {response.status_code})", unknown=True)
        try:
            payload = response.json()
        except ValueError as exc:
            raise PublishError("VK вернул непонятный ответ на публикацию", unknown=True) from exc
        if "error" in payload:
            error = payload["error"]
            code = int(error.get("error_code", 0))
            raise PublishError(f"{ERRORS.get(code, f'Ошибка VK API {code}')} (код {code}: {self._clean(error.get('error_msg', ''))})")
        post_id = (payload.get("response") or {}).get("post_id")
        if not post_id:
            raise PublishError("VK не вернул номер записи: проверьте стену сообщества", unknown=True)
        return PublishResult(str(post_id), f"https://vk.ru/wall-{self.group_id}_{post_id}")
