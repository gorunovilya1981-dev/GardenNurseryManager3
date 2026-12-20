import json
import pytest
import requests
from PySide6.QtGui import QImage
from garden_nursery_manager.services.platform_settings import normalize_chat
from garden_nursery_manager.services.publisher import PublishError
from garden_nursery_manager.services.telegram_publisher import TelegramPublisher

TOKEN = "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def json(self):
        if isinstance(self.payload, ValueError):
            raise self.payload
        return self.payload


class FakeSession:
    def __init__(self, routes):
        self.routes, self.calls, self.proxies = {k: list(v) for k, v in routes.items()}, [], {}

    def post(self, url, data=None, files=None, timeout=None, allow_redirects=True):
        method = url.rsplit("/", 1)[-1]
        assert allow_redirects is False
        self.calls.append({"method": method, "url": url, "data": data, "files": files, "timeout": timeout})
        item = self.routes[method].pop(0)
        if isinstance(item, Exception) and not isinstance(item, ValueError):
            raise item
        return item if isinstance(item, FakeResponse) else FakeResponse(item)

    def methods(self):
        return [c["method"] for c in self.calls]


def test_server_error_during_send_is_unknown():
    session = FakeSession({"sendMessage": [FakeResponse({"ok": False, "error_code": 500}, 500)]})
    with pytest.raises(PublishError) as exc:
        TelegramPublisher(TOKEN, "@garden_channel", session).publish("текст", [], "g")
    assert exc.value.unknown

def ok(result):
    return {"ok": True, "result": result}


def error(code, description, **parameters):
    return {"ok": False, "error_code": code, "description": description, **({"parameters": parameters} if parameters else {})}


def photo(tmp_path, name="a.jpg"):
    image = QImage(300, 200, QImage.Format.Format_RGB32)
    image.fill(0x336699)
    path = tmp_path / name
    assert image.save(str(path), "JPEG")
    return str(path)


def publisher(routes, chat="@garden_channel"):
    session = FakeSession(routes)
    return TelegramPublisher(TOKEN, chat, session), session


def test_text_only_uses_send_message_and_builds_public_link():
    pub, session = publisher({"sendMessage": [ok({"message_id": 15})]})
    result = pub.publish("Всем привет!", [], "g")
    assert (result.external_id, result.url) == ("15", "https://t.me/garden_channel/15")
    call = session.calls[0]
    assert call["url"] == f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    assert call["data"] == {"chat_id": "@garden_channel", "text": "Всем привет!"} and call["files"] is None


def test_single_photo_with_short_text_uses_caption(tmp_path):
    pub, session = publisher({"sendPhoto": [ok({"message_id": 7})]})
    result = pub.publish("Подпись", [photo(tmp_path)], "g")
    assert session.methods() == ["sendPhoto"] and result.external_id == "7"
    assert session.calls[0]["data"] == {"chat_id": "@garden_channel", "caption": "Подпись"}
    assert session.calls[0]["files"]["photo"][0] == "a.jpg"


def test_single_photo_with_long_text_sends_text_as_second_message(tmp_path):
    long_text = "я" * 1025
    pub, session = publisher({"sendPhoto": [ok({"message_id": 7})], "sendMessage": [ok({"message_id": 8})]})
    result = pub.publish(long_text, [photo(tmp_path)], "g")
    assert session.methods() == ["sendPhoto", "sendMessage"] and "caption" not in session.calls[0]["data"]
    assert session.calls[1]["data"]["text"] == long_text and result.external_id == "7"
    assert len(("я" * 1024)) == 1024
    pub, session = publisher({"sendPhoto": [ok({"message_id": 1})]})
    pub.publish("я" * 1024, [photo(tmp_path)], "g")
    assert session.methods() == ["sendPhoto"]  # ровно 1024 знака помещаются в подпись


def test_several_photos_form_an_album_with_caption_on_the_first(tmp_path):
    pub, session = publisher({"sendMediaGroup": [ok([{"message_id": 20}, {"message_id": 21}, {"message_id": 22}])]})
    result = pub.publish("Подпись альбома", [photo(tmp_path, "a.jpg"), photo(tmp_path, "b.jpg"), photo(tmp_path, "c.jpg")], "g")
    call = session.calls[0]
    media = json.loads(call["data"]["media"])
    assert [m["media"] for m in media] == ["attach://photo0", "attach://photo1", "attach://photo2"]
    assert media[0]["caption"] == "Подпись альбома" and all("caption" not in m for m in media[1:])
    assert list(call["files"]) == ["photo0", "photo1", "photo2"] and result.external_id == "20"
    pub, session = publisher({"sendMediaGroup": [ok([{"message_id": 30}, {"message_id": 31}])], "sendMessage": [ok({"message_id": 32})]})
    pub.publish("я" * 2000, [photo(tmp_path), photo(tmp_path, "b.jpg")], "g")
    assert session.methods() == ["sendMediaGroup", "sendMessage"]
    assert all("caption" not in m for m in json.loads(session.calls[0]["data"]["media"]))


def test_failed_follow_up_text_is_reported_as_unknown_with_clear_advice(tmp_path):
    pub, session = publisher({"sendPhoto": [ok({"message_id": 7})], "sendMessage": [requests.ReadTimeout("долго")]})
    with pytest.raises(PublishError, match="Фото уже опубликованы") as caught:
        pub.publish("я" * 1100, [photo(tmp_path)], "g")
    assert caught.value.unknown is True and "отметьте публикацию вручную" in str(caught.value)


def test_links_for_numeric_channels():
    pub, _ = publisher({"sendMessage": [ok({"message_id": 5}), ok({"message_id": 6})]}, "-1001234567890")
    assert pub.publish("Текст", [], "g").url == "https://t.me/c/1234567890/5"
    pub, _ = publisher({"sendMessage": [ok({"message_id": 6})]}, "-4567890")
    assert pub.publish("Текст", [], "g").url == ""


@pytest.mark.parametrize("payload, fragment", [
    (error(401, "Unauthorized"), "Токен бота недействителен"),
    (error(403, "Forbidden: bot is not a member of the channel chat"), "Боту запрещено писать"),
    (error(429, "Too Many Requests: retry after 12", retry_after=12), "подождать 12 с"),
    (error(400, "Bad Request: chat not found"), "Канал не найден"),
    (error(400, "Bad Request: message is too long"), "длиннее лимита"),
    (error(500, "Internal"), "Ошибка Telegram 500"),
])
def test_api_errors_are_translated_and_mean_nothing_was_sent(payload, fragment):
    pub, _ = publisher({"sendMessage": [payload]})
    with pytest.raises(PublishError, match=fragment) as caught:
        pub.publish("Текст", [], "g")
    assert caught.value.unknown is False


def test_token_never_appears_in_error_messages():
    leaking = requests.ConnectionError(f"HTTPSConnectionPool: url /bot{TOKEN}/sendMessage failed")
    pub, _ = publisher({"sendMessage": [leaking]})
    with pytest.raises(PublishError) as caught:
        pub.publish("Текст", [], "g")
    assert TOKEN not in str(caught.value) and "***" in str(caught.value) and caught.value.__cause__ is None
    pub, _ = publisher({"sendMessage": [error(400, f"weird {TOKEN} description")]})
    with pytest.raises(PublishError) as caught:
        pub.publish("Текст", [], "g")
    assert TOKEN not in str(caught.value)


def test_network_failures_distinguish_unsent_from_unknown():
    pub, _ = publisher({"sendMessage": [requests.ConnectTimeout("не подключились")]})
    with pytest.raises(PublishError) as caught:
        pub.publish("Текст", [], "g")
    assert caught.value.unknown is False
    for failure in (requests.ReadTimeout("нет ответа"), requests.ConnectionError("сброс"), ValueError("не json")):
        pub, _ = publisher({"sendMessage": [failure]})
        with pytest.raises(PublishError) as caught:
            pub.publish("Текст", [], "g")
        assert caught.value.unknown is True, failure
    pub, _ = publisher({"getMe": [requests.ReadTimeout("нет ответа")]})
    with pytest.raises(PublishError) as caught:
        pub.check()
    assert caught.value.unknown is False  # проверка ничего не публикует


def test_validation_before_any_request(tmp_path):
    for bad in ("123", "abc:def", ""):
        with pytest.raises(ValueError, match="Токен бота"):
            TelegramPublisher(bad, "@garden_channel", FakeSession({}))
    with pytest.raises(ValueError, match="Канал укажите"):
        TelegramPublisher(TOKEN, "не канал!", FakeSession({}))
    pub, session = publisher({})
    for text, photos, fragment in (("  ", [], "Пустой текст"), ("я" * 4097, [], "длиннее 4096"),
                                   ("Текст", ["x"] * 11, "Не больше 10"), ("Текст", [str(tmp_path / "нет.jpg")], "не найден")):
        with pytest.raises(PublishError, match=fragment):
            pub.publish(text, photos, "g")
    assert session.calls == []


def test_chat_normalization_and_proxy():
    assert normalize_chat("garden_channel") == "@garden_channel"
    assert normalize_chat("https://t.me/garden_channel") == "@garden_channel"
    assert normalize_chat(" @garden_channel ") == "@garden_channel" and normalize_chat("-1001234567890") == "-1001234567890"
    real = TelegramPublisher(TOKEN, "@garden_channel", proxy="socks5://127.0.0.1:1080")
    assert real.session.proxies == {"http": "socks5://127.0.0.1:1080", "https": "socks5://127.0.0.1:1080"}
    assert TelegramPublisher(TOKEN, "@garden_channel", FakeSession({}), api_base="https://tg.example/").api_base == "https://tg.example"


def test_check_requires_admin_with_posting_right():
    me, chat = ok({"id": 99, "username": "garden_bot"}), ok({"title": "Сад Оксаны", "type": "channel"})
    pub, session = publisher({"getMe": [me], "getChat": [chat], "getChatMember": [ok({"status": "administrator", "can_post_messages": True})]})
    assert pub.check() == {"bot": "garden_bot", "chat": "Сад Оксаны"}
    assert session.calls[2]["data"] == {"chat_id": "@garden_channel", "user_id": 99}
    pub, _ = publisher({"getMe": [me], "getChat": [chat], "getChatMember": [ok({"status": "creator"})]})
    assert pub.check()["chat"] == "Сад Оксаны"
    pub, _ = publisher({"getMe": [me], "getChat": [chat], "getChatMember": [ok({"status": "member"})]})
    with pytest.raises(PublishError, match="не администратор"):
        pub.check()
    pub, _ = publisher({"getMe": [me], "getChat": [chat], "getChatMember": [ok({"status": "administrator", "can_post_messages": False})]})
    with pytest.raises(PublishError, match="нет права публиковать"):
        pub.check()
    pub, _ = publisher({"getMe": [error(401, "Unauthorized")]})
    with pytest.raises(PublishError, match="Токен бота недействителен"):
        pub.check()
