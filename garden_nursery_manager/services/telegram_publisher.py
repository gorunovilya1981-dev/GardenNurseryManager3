"""Публикация в канал Telegram через бота-администратора (Bot API).

Telegram не умеет защищаться от повторной отправки, поэтому любой обрыв связи после отправки запроса
считается «результат неизвестен». Токен входит в адрес запроса, поэтому он вырезается из всех сообщений об ошибках.
"""
from __future__ import annotations
import json
import re
from ..domain import DEFAULT_TELEGRAM_API_BASE, TELEGRAM_CAPTION_LIMIT, TELEGRAM_MAX_PHOTOS, TELEGRAM_TEXT_LIMIT
from .image_prep import prepare_photo
from .platform_settings import normalize_chat, normalize_api_base
from .publisher import PublishError, PublishResult, redact_secret

CONNECT_TIMEOUT, READ_TIMEOUT, UPLOAD_TIMEOUT = 10, 60, 180
_TOKEN = re.compile(r"\d{5,}:[A-Za-z0-9_-]{20,}")


class TelegramPublisher:
    platform = "telegram"

    def __init__(self, token: str, chat: str, session=None, api_base: str = DEFAULT_TELEGRAM_API_BASE, proxy: str = ""):
        token = (token or "").strip()
        if not _TOKEN.fullmatch(token):
            raise ValueError("Токен бота должен выглядеть как 123456789:AAH... (его выдаёт @BotFather)")
        self.token, self.chat = token, normalize_chat(chat)
        self.api_base = normalize_api_base(api_base, DEFAULT_TELEGRAM_API_BASE)
        if session is None:
            import requests
            session = requests.Session()
            if proxy:
                session.proxies = {"http": proxy, "https": proxy}
        self.session = session

    # --- вспомогательное ---
    def _clean(self, text: str) -> str:
        return redact_secret(text, self.token)

    def _fail(self, code: int, description: str, parameters: dict | None = None) -> PublishError:
        low = (description or "").lower()
        if code == 401:
            message = "Токен бота недействителен: получите новый у @BotFather"
        elif code == 403:
            message = "Боту запрещено писать в канал: добавьте бота администратором с правом публикации сообщений"
        elif code == 429:
            message = f"Telegram просит подождать {(parameters or {}).get('retry_after', '?')} с и повторить"
        elif code == 400 and "chat not found" in low:
            message = "Канал не найден: проверьте @имя или номер канала и что бот добавлен в канал"
        elif code == 400 and ("too long" in low):
            message = "Текст длиннее лимита Telegram"
        elif code == 400 and ("photo" in low or "file" in low or "image" in low):
            message = "Telegram не принял фото"
        else:
            message = f"Ошибка Telegram {code}"
        return PublishError(f"{message} (код {code}: {self._clean(description)})")

    def _request(self, method: str, data=None, files=None, send: bool = False, timeout=None):
        """Вызов Bot API. send=True: обрыв после отправки запроса означает «результат неизвестен»."""
        import requests
        try:
            response = self.session.post(f"{self.api_base}/bot{self.token}/{method}", data=data, files=files,
                                         timeout=timeout or (CONNECT_TIMEOUT, READ_TIMEOUT), allow_redirects=False)
        except requests.ConnectTimeout as exc:
            raise PublishError(f"Нет связи с Telegram: {self._clean(exc)}") from None
        except requests.RequestException as exc:
            text = self._clean(exc)
            if send:
                raise PublishError(f"Связь с Telegram оборвалась во время отправки: {text}", unknown=True) from None
            raise PublishError(f"Нет связи с Telegram: {text}") from None
        if 300 <= response.status_code < 400:
            raise PublishError("Telegram вернул перенаправление: проверьте адрес API", unknown=send)
        if response.status_code >= 500:
            raise PublishError(f"Ошибка сервера Telegram (код {response.status_code})", unknown=send)
        try:
            payload = response.json()
        except ValueError:
            raise PublishError("Telegram вернул непонятный ответ", unknown=send) from None
        if not payload.get("ok"):
            raise self._fail(int(payload.get("error_code", 0)), payload.get("description", ""), payload.get("parameters"))
        return payload["result"]

    def _url(self, message_id) -> str:
        if self.chat.startswith("@"):
            return f"https://t.me/{self.chat[1:]}/{message_id}"
        if self.chat.startswith("-100"):
            return f"https://t.me/c/{self.chat[4:]}/{message_id}"
        return ""

    # --- публичный интерфейс ---
    def check(self) -> dict:
        """Проверяет токен и права бота без публикации."""
        bot = self._request("getMe")
        chat = self._request("getChat", {"chat_id": self.chat})
        member = self._request("getChatMember", {"chat_id": self.chat, "user_id": bot["id"]})
        status = member.get("status")
        if status not in ("administrator", "creator"):
            raise PublishError("Бот не администратор канала: добавьте его в администраторы с правом публикации сообщений")
        if status == "administrator" and chat.get("type") == "channel" and not member.get("can_post_messages"):
            raise PublishError("У бота нет права публиковать сообщения в канале")
        return {"bot": bot.get("username", "?"), "chat": chat.get("title") or chat.get("username") or str(self.chat)}

    def publish(self, text: str, photos: list[str], guid: str) -> PublishResult:
        text = (text or "").strip()
        if not text:
            raise PublishError("Пустой текст публикации")
        if len(photos) > TELEGRAM_MAX_PHOTOS:
            raise PublishError(f"Не больше {TELEGRAM_MAX_PHOTOS} фото в одной публикации")
        if len(text) > TELEGRAM_TEXT_LIMIT:
            raise PublishError(f"Текст длиннее {TELEGRAM_TEXT_LIMIT} знаков: сократите его")
        prepared = [prepare_photo(path) for path in photos]
        caption = text if prepared and len(text) <= TELEGRAM_CAPTION_LIMIT else None
        if not prepared:
            first = self._request("sendMessage", {"chat_id": self.chat, "text": text}, send=True)
            return PublishResult(str(first["message_id"]), self._url(first["message_id"]))
        if len(prepared) == 1:
            name, content, mime = prepared[0]
            data = {"chat_id": self.chat, **({"caption": caption} if caption else {})}
            sent = self._request("sendPhoto", data, {"photo": (name, content, mime)}, send=True, timeout=(CONNECT_TIMEOUT, UPLOAD_TIMEOUT))
            first = sent
        else:
            media = [{"type": "photo", "media": f"attach://photo{n}", **({"caption": caption} if n == 0 and caption else {})}
                     for n in range(len(prepared))]
            files = {f"photo{n}": item for n, item in enumerate(prepared)}
            sent = self._request("sendMediaGroup", {"chat_id": self.chat, "media": json.dumps(media, ensure_ascii=False)},
                                 files, send=True, timeout=(CONNECT_TIMEOUT, UPLOAD_TIMEOUT))
            first = sent[0]
        if caption is None:  # длинный текст уходит вторым сообщением
            try:
                self._request("sendMessage", {"chat_id": self.chat, "text": text}, send=True)
            except PublishError as exc:
                raise PublishError(f"Фото уже опубликованы, а текст отправить не удалось ({exc}). Проверьте канал и отметьте "
                                   "публикацию вручную", unknown=True) from None
        return PublishResult(str(first["message_id"]), self._url(first["message_id"]))
