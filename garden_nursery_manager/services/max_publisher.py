"""Публикация в канал Max через бота-администратора (MAX Bot API).

Особенности: адрес platform-api2.max.ru и сертификат Минцифры, токен в заголовке Authorization без Bearer,
фото загружаются отдельно и могут быть «не готовы» сразу после загрузки (ошибка attachment.not.ready).
Защиты от повторной отправки у API нет, поэтому обрыв после отправки запроса даёт «результат неизвестен».
"""
from __future__ import annotations
import time
from urllib.parse import urlsplit
from ..domain import DEFAULT_MAX_API_BASE, MAX_PHOTOS_LIMIT, MAX_TEXT_LIMIT
from .image_prep import prepare_photo
from .platform_settings import normalize_max_chat, normalize_api_base
from .publisher import PublishError, PublishResult, redact_secret

CONNECT_TIMEOUT, READ_TIMEOUT, UPLOAD_TIMEOUT = 10, 60, 180
NOT_READY_DELAYS = (2, 5, 10, 20)
TRUSTED_UPLOAD_HOSTS = (".max.ru", ".oneme.ru")
CERT_HINT = ("Не удалось проверить сертификат Max: установите сертификат Минцифры в доверенные Windows "
             "либо укажите файл сертификатов в настройках Max")


class _NotReady(PublishError):
    """Вложение ещё обрабатывается: сообщение не создано, можно повторить."""


def make_session(ca_bundle: str = ""):
    """Сессия requests, доверяющая хранилищу сертификатов Windows (там лежит сертификат Минцифры) или указанному файлу."""
    import requests
    session = requests.Session()
    if ca_bundle:
        session.verify = ca_bundle
        return session
    try:
        import ssl
        import truststore
    except ImportError:
        return session

    class SystemTrustAdapter(requests.adapters.HTTPAdapter):
        def init_poolmanager(self, *args, **kwargs):
            kwargs["ssl_context"] = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            super().init_poolmanager(*args, **kwargs)

    session.mount("https://", SystemTrustAdapter())
    return session


class MaxPublisher:
    platform = "max"

    def __init__(self, token: str, chat_id: str, session=None, api_base: str = DEFAULT_MAX_API_BASE,
                 ca_bundle: str = "", sleep=time.sleep):
        token = (token or "").strip()
        if not token:
            raise ValueError("Не задан токен бота Max")
        self.token, self.chat_id = token, normalize_max_chat(chat_id)
        self.api_base = normalize_api_base(api_base, DEFAULT_MAX_API_BASE)
        self.session = session or make_session(ca_bundle)
        self.sleep = sleep

    # --- низкий уровень ---
    def _fail(self, status: int, payload, send: bool) -> PublishError:
        payload = payload if isinstance(payload, dict) else {}
        code = redact_secret(payload.get("code", ""), self.token)
        text = redact_secret(payload.get("message", ""), self.token)
        details = f"код {status}" + (f": {code}" if code else "") + (f", {text}" if text else "")
        if status == 400 and "not.ready" in (code + text):
            return _NotReady(f"Max ещё обрабатывает вложение ({details})")
        if status == 401:
            message = "Токен бота недействителен: скопируйте токен заново на business.max.ru"
        elif status == 403:
            message = "У бота нет доступа к каналу: добавьте бота администратором с правом публиковать посты"
        elif status == 404:
            message = "Канал не найден: проверьте номер канала"
        elif status >= 500:
            return PublishError(f"Ошибка сервера Max ({details}): повторите позже", unknown=send)
        else:
            message = "Max отклонил запрос"
        return PublishError(f"{message} ({details})")

    def _request(self, method: str, path: str, params=None, json_body=None, send: bool = False, timeout=None):
        import requests
        try:
            response = self.session.request(method, f"{self.api_base}{path}", headers={"Authorization": self.token},
                                            params=params, json=json_body, timeout=timeout or (CONNECT_TIMEOUT, READ_TIMEOUT), allow_redirects=False)
        except requests.exceptions.SSLError:
            raise PublishError(CERT_HINT) from None
        except requests.ConnectTimeout as exc:
            raise PublishError(f"Нет связи с Max: {redact_secret(exc, self.token)}") from None
        except requests.RequestException as exc:
            if send:
                raise PublishError(f"Связь с Max оборвалась во время отправки: {redact_secret(exc, self.token)}", unknown=True) from None
            raise PublishError(f"Нет связи с Max: {redact_secret(exc, self.token)}") from None
        if 300 <= response.status_code < 400:
            raise PublishError("Max вернул перенаправление: проверьте адрес API", unknown=send)
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if not 200 <= response.status_code < 300:
            raise self._fail(response.status_code, payload, send)
        if not isinstance(payload, dict):
            raise PublishError("Max вернул непонятный ответ", unknown=send)
        return payload

    def _upload(self, item) -> str:
        import requests
        name, content, mime = item
        url = self._request("POST", "/uploads", params={"type": "image"}).get("url")
        if not url:
            raise PublishError("Max не вернул адрес для загрузки фото")
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise PublishError("Max вернул небезопасный адрес загрузки фото")
        host = parsed.hostname.lower()
        headers = {"Authorization": self.token} if host.endswith(TRUSTED_UPLOAD_HOSTS) else {}
        try:
            response = self.session.request("POST", url, headers=headers, files={"data": (name, content, mime)},
                                            timeout=(CONNECT_TIMEOUT, UPLOAD_TIMEOUT), allow_redirects=False)
            payload = response.json()
        except requests.exceptions.SSLError:
            raise PublishError(CERT_HINT) from None
        except (requests.RequestException, ValueError) as exc:
            raise PublishError(f"Не удалось загрузить фото «{name}»: {redact_secret(exc, self.token)}") from None
        if response.status_code != 200:
            raise PublishError(f"Max не принял фото «{name}» (код {response.status_code})")
        photos = payload.get("photos") if isinstance(payload, dict) else None
        token = next((v.get("token") for v in (photos or {}).values() if isinstance(v, dict) and v.get("token")), None)
        if not token:
            raise PublishError(f"Max не вернул токен фото «{name}»")
        return token

    # --- публичный интерфейс ---
    def check(self) -> dict:
        """Проверяет токен, канал и права бота без публикации."""
        bot = self._request("GET", "/me")
        chat = self._request("GET", f"/chats/{self.chat_id}")
        member = self._request("GET", f"/chats/{self.chat_id}/members/me")
        if not member.get("is_admin") and not member.get("is_owner"):
            raise PublishError("Бот не администратор канала: добавьте его администратором с правом публиковать посты")
        permissions = member.get("permissions")
        if isinstance(permissions, list) and not ({"write", "post_edit_delete_message"} & set(permissions)):
            raise PublishError("У бота нет права писать посты в канале")
        return {"bot": bot.get("username") or bot.get("first_name") or bot.get("name") or "?",
                "chat": chat.get("title") or self.chat_id}

    def publish(self, text: str, photos: list[str], guid: str) -> PublishResult:
        text = (text or "").strip()
        if not text:
            raise PublishError("Пустой текст публикации")
        if len(text) > MAX_TEXT_LIMIT:
            raise PublishError(f"Текст длиннее {MAX_TEXT_LIMIT} знаков: сократите его")
        if len(photos) > MAX_PHOTOS_LIMIT:
            raise PublishError(f"Не больше {MAX_PHOTOS_LIMIT} фото в одной публикации")
        tokens = [self._upload(prepare_photo(path)) for path in photos]
        body = {"text": text}
        if tokens:
            body["attachments"] = [{"type": "image", "payload": {"token": token}} for token in tokens]
        for delay in (*NOT_READY_DELAYS, None):
            try:
                payload = self._request("POST", "/messages", params={"chat_id": self.chat_id}, json_body=body, send=True)
                break
            except _NotReady:
                if delay is None:
                    raise PublishError("Max ещё обрабатывает фото: повторите отправку через минуту") from None
                self.sleep(delay)
        message = payload.get("message") or {}
        mid = (message.get("body") or {}).get("mid")
        if not mid:
            raise PublishError("Max не вернул номер сообщения: проверьте канал", unknown=True)
        return PublishResult(str(mid), message.get("url") or "")


def find_channel(token: str, session=None, api_base: str = DEFAULT_MAX_API_BASE, ca_bundle: str = "",
                 seconds: int = 120, cancelled=lambda: False, now=time.time, poll: int = 25) -> dict | None:
    """Ждёт события «бот добавлен в канал» (или изменены права) и возвращает {"chat_id", "title"}.

    В API Max нет списка каналов бота: номер канала приходит только в событиях. Берутся лишь события,
    случившиеся после запуска поиска.
    """
    import requests
    publisher = MaxPublisher(token, "0000", session, api_base, ca_bundle)
    started = now()
    started_ms = int(started * 1000) - 1000
    marker = None
    while now() - started < seconds and not cancelled():
        wait = max(1, min(poll, int(seconds - (now() - started))))
        params = {"timeout": wait, "limit": 20, "types": "bot_added,bot_admin_permissions_changed"}
        if marker is not None:
            params["marker"] = marker
        try:
            payload = publisher._request("GET", "/updates", params=params, timeout=(CONNECT_TIMEOUT, wait + 15))
        except PublishError:
            raise
        marker = payload.get("marker", marker)
        for update in payload.get("updates") or []:
            if update.get("is_channel") and update.get("chat_id") and int(update.get("timestamp") or 0) >= started_ms:
                chat_id = int(update["chat_id"])
                try:
                    title = publisher._request("GET", f"/chats/{chat_id}").get("title") or ""
                except PublishError:
                    title = ""
                return {"chat_id": chat_id, "title": title}
    return None
