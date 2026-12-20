import pytest
import requests
from PySide6.QtGui import QImage
from garden_nursery_manager.services.max_publisher import MaxPublisher, find_channel, make_session
from garden_nursery_manager.services.platform_settings import normalize_max_chat
from garden_nursery_manager.services.publisher import PublishError

TOKEN = "max-secret-token"
API = "https://platform-api2.max.ru"


class FakeResponse:
    def __init__(self, payload=None, status=200):
        self.payload, self.status_code = payload, status

    def json(self):
        if isinstance(self.payload, ValueError):
            raise self.payload
        return self.payload


class FakeSession:
    """Ключ маршрута: «GET /me», «POST /messages» или «UPLOAD» для внешнего адреса загрузки."""
    def __init__(self, routes):
        self.routes, self.calls = {k: list(v) for k, v in routes.items()}, []

    def request(self, method, url, headers=None, params=None, json=None, files=None, timeout=None, allow_redirects=True):
        key = f"{method} {url[len(API):]}" if url.startswith(API) else "UPLOAD"
        assert allow_redirects is False
        self.calls.append({"key": key, "url": url, "headers": headers, "params": params, "json": json, "files": files})
        item = self.routes[key].pop(0)
        if isinstance(item, Exception):
            raise item
        return item if isinstance(item, FakeResponse) else FakeResponse(item)

    def keys(self):
        return [c["key"] for c in self.calls]


def ok(payload):
    return FakeResponse(payload)


def sent(mid="mid.1", url="https://max.ru/c/post/1"):
    return ok({"message": {"body": {"mid": mid}, "url": url}})


def photo(tmp_path, name="a.jpg"):
    image = QImage(300, 200, QImage.Format.Format_RGB32)
    image.fill(0x336699)
    path = tmp_path / name
    assert image.save(str(path), "JPEG")
    return str(path)


def upload_routes(count, upload_url="https://iu.oneme.ru/uploadImage?x=1"):
    return {"POST /uploads": [ok({"url": upload_url})] * count,
            "UPLOAD": [ok({"photos": {"p1": {"token": f"img-token-{n}"}}}) for n in range(count)]}


def publisher(routes, **kwargs):
    session = FakeSession(routes)
    delays = []
    return MaxPublisher(TOKEN, "-72012345678901", session, sleep=delays.append, **kwargs), session, delays


def test_upload_requires_https_and_error_hides_token(tmp_path):
    pub, session, _ = publisher({"POST /uploads": [ok({"url": "http://iu.oneme.ru/upload"})]})
    with pytest.raises(PublishError, match="небезопасный"):
        pub.publish("текст", [photo(tmp_path)], "g")
    assert session.keys() == ["POST /uploads"]
    pub, _, _ = publisher({"POST /messages": [FakeResponse({"message": TOKEN}, 403)]})
    with pytest.raises(PublishError) as exc:
        pub.publish("текст", [], "g")
    assert TOKEN not in str(exc.value)


def test_text_only_post_uses_header_token_and_channel_id():
    pub, session, _ = publisher({"POST /messages": [sent("mid.77", "https://max.ru/c/p/77")]})
    result = pub.publish("Всем привет!", [], "g")
    assert (result.external_id, result.url) == ("mid.77", "https://max.ru/c/p/77")
    call = session.calls[0]
    assert call["url"] == f"{API}/messages" and call["headers"] == {"Authorization": TOKEN}
    assert call["params"] == {"chat_id": "-72012345678901"} and call["json"] == {"text": "Всем привет!"}


def test_photos_are_uploaded_then_attached_by_token(tmp_path):
    routes = {"POST /messages": [sent()]} | upload_routes(2)
    pub, session, _ = publisher(routes)
    pub.publish("Текст", [photo(tmp_path, "a.jpg"), photo(tmp_path, "b.jpg")], "g")
    assert session.keys() == ["POST /uploads", "UPLOAD", "POST /uploads", "UPLOAD", "POST /messages"]
    assert session.calls[0]["params"] == {"type": "image"}
    assert session.calls[1]["files"]["data"][0] == "a.jpg" and session.calls[1]["headers"] == {"Authorization": TOKEN}
    body = session.calls[-1]["json"]
    assert body["attachments"] == [{"type": "image", "payload": {"token": "img-token-0"}}, {"type": "image", "payload": {"token": "img-token-1"}}]


def test_token_is_not_sent_to_foreign_upload_hosts(tmp_path):
    pub, session, _ = publisher({"POST /messages": [sent()]} | upload_routes(1, "https://evil.example/upload"))
    pub.publish("Текст", [photo(tmp_path)], "g")
    assert session.calls[1]["headers"] == {}


def test_not_ready_attachment_is_retried_with_growing_delays_then_succeeds(tmp_path):
    not_ready = FakeResponse({"code": "attachment.not.ready", "message": "Key: errors.process.attachment.file.not.processed"}, 400)
    routes = {"POST /messages": [not_ready, not_ready, sent("mid.9")]} | upload_routes(1)
    pub, session, delays = publisher(routes)
    assert pub.publish("Текст", [photo(tmp_path)], "g").external_id == "mid.9"
    assert delays == [2, 5] and session.keys().count("POST /messages") == 3


def test_not_ready_forever_means_nothing_was_published(tmp_path):
    not_ready = FakeResponse({"code": "attachment.not.ready"}, 400)
    pub, session, delays = publisher({"POST /messages": [not_ready] * 5} | upload_routes(1))
    with pytest.raises(PublishError, match="ещё обрабатывает фото") as caught:
        pub.publish("Текст", [photo(tmp_path)], "g")
    assert caught.value.unknown is False and delays == [2, 5, 10, 20]


@pytest.mark.parametrize("status, payload, fragment", [
    (401, {"code": "verify.token", "message": "Invalid access_token"}, "Токен бота недействителен"),
    (403, {"code": "access.denied"}, "нет доступа к каналу"),
    (404, {}, "Канал не найден"),
    (400, {"code": "proto.payload", "message": "bad"}, "Max отклонил запрос"),
])
def test_http_errors_are_translated_and_mean_nothing_was_sent(status, payload, fragment):
    pub, _, _ = publisher({"POST /messages": [FakeResponse(payload, status)]})
    with pytest.raises(PublishError, match=fragment) as caught:
        pub.publish("Текст", [], "g")
    assert caught.value.unknown is False and f"код {status}" in str(caught.value)


def test_server_error_and_network_failures_on_send_are_unknown():
    for failure in (FakeResponse({}, 500), requests.ReadTimeout("нет ответа"), requests.ConnectionError("сброс"),
                    FakeResponse(ValueError("не json"), 200), ok({"message": {"body": {}}})):
        pub, _, _ = publisher({"POST /messages": [failure]})
        with pytest.raises(PublishError) as caught:
            pub.publish("Текст", [], "g")
        assert caught.value.unknown is True, failure
    pub, _, _ = publisher({"POST /messages": [requests.ConnectTimeout("не подключились")]})
    with pytest.raises(PublishError) as caught:
        pub.publish("Текст", [], "g")
    assert caught.value.unknown is False


def test_certificate_problem_gets_a_clear_hint_and_is_not_unknown():
    pub, _, _ = publisher({"POST /messages": [requests.exceptions.SSLError("certificate verify failed")]})
    with pytest.raises(PublishError, match="сертификат Минцифры") as caught:
        pub.publish("Текст", [], "g")
    assert caught.value.unknown is False


def test_upload_problems_stop_before_the_message_is_sent(tmp_path):
    pub, session, _ = publisher({"POST /uploads": [ok({})]})
    with pytest.raises(PublishError, match="адрес для загрузки"):
        pub.publish("Текст", [photo(tmp_path)], "g")
    routes = {"POST /uploads": [ok({"url": "https://iu.oneme.ru/u"})], "UPLOAD": [FakeResponse({}, 500)]}
    pub, session, _ = publisher(routes)
    with pytest.raises(PublishError, match="не принял фото"):
        pub.publish("Текст", [photo(tmp_path)], "g")
    routes = {"POST /uploads": [ok({"url": "https://iu.oneme.ru/u"})], "UPLOAD": [ok({"photos": {}})]}
    pub, session, _ = publisher(routes)
    with pytest.raises(PublishError, match="токен фото"):
        pub.publish("Текст", [photo(tmp_path)], "g")
    assert "POST /messages" not in session.keys()


def test_validation_before_any_request(tmp_path):
    with pytest.raises(ValueError, match="токен"):
        MaxPublisher(" ", "1234", FakeSession({}))
    with pytest.raises(ValueError, match="число"):
        MaxPublisher(TOKEN, "канал", FakeSession({}))
    pub, session, _ = publisher({})
    for text, photos, fragment in (("  ", [], "Пустой текст"), ("я" * 4001, [], "длиннее 4000"),
                                   ("Текст", ["x"] * 13, "Не больше 12"), ("Текст", [str(tmp_path / "нет.jpg")], "не найден")):
        with pytest.raises(PublishError, match=fragment):
            pub.publish(text, photos, "g")
    assert session.calls == []
    assert normalize_max_chat(" -72012345678901 ") == "-72012345678901" and normalize_max_chat("0012345") == "12345"


def test_check_requires_admin_with_write_permission():
    me, chat = ok({"username": "garden_bot"}), ok({"title": "Сад Оксаны"})
    routes = lambda member: {"GET /me": [me], "GET /chats/-72012345678901": [chat], "GET /chats/-72012345678901/members/me": [ok(member)]}
    pub, session, _ = publisher(routes({"is_admin": True, "permissions": ["write", "edit"]}))
    assert pub.check() == {"bot": "garden_bot", "chat": "Сад Оксаны"}
    pub, _, _ = publisher(routes({"is_admin": True}))
    assert pub.check()["chat"] == "Сад Оксаны"  # права не перечислены: проверит первая публикация
    pub, _, _ = publisher(routes({"is_admin": False}))
    with pytest.raises(PublishError, match="не администратор"):
        pub.check()
    pub, _, _ = publisher(routes({"is_admin": True, "permissions": ["read_all_messages"]}))
    with pytest.raises(PublishError, match="нет права писать посты"):
        pub.check()
    pub, _, _ = publisher({"GET /me": [FakeResponse({"code": "verify.token"}, 401)]})
    with pytest.raises(PublishError, match="Токен бота недействителен"):
        pub.check()


def test_find_channel_waits_for_a_fresh_channel_event_and_ignores_old_or_non_channel_ones():
    clock = {"t": 1000.0}
    now = lambda: clock["t"]
    fresh_ms = 1_000_000 + 500
    updates = [
        ok({"updates": [{"update_type": "bot_added", "is_channel": True, "chat_id": 111, "timestamp": 1}], "marker": 5}),      # старое
        ok({"updates": [{"update_type": "bot_added", "is_channel": False, "chat_id": 222, "timestamp": fresh_ms}], "marker": 6}),  # чат, не канал
        ok({"updates": [{"update_type": "bot_added", "is_channel": True, "chat_id": 333, "timestamp": fresh_ms}], "marker": 7}),
    ]
    session = FakeSession({"GET /updates": updates, "GET /chats/333": [ok({"title": "Сад Оксаны"})]})
    original = session.request

    def ticking(*args, **kwargs):
        clock["t"] += 1
        return original(*args, **kwargs)
    session.request = ticking
    found = find_channel(TOKEN, session, seconds=120, now=now)
    assert found == {"chat_id": 333, "title": "Сад Оксаны"}
    polls = [c for c in session.calls if c["key"] == "GET /updates"]
    assert polls[0]["params"].get("marker") is None and polls[1]["params"]["marker"] == 5 and polls[2]["params"]["marker"] == 6
    assert polls[0]["params"]["types"] == "bot_added,bot_admin_permissions_changed"


def test_find_channel_can_be_cancelled_and_times_out():
    session = FakeSession({"GET /updates": [ok({"updates": [], "marker": 1})] * 3})
    assert find_channel(TOKEN, session, seconds=0) is None and session.calls == []
    clock = {"t": 0.0}

    def tick():
        clock["t"] += 50
        return clock["t"]
    assert find_channel(TOKEN, session, seconds=100, now=tick) is None
    session2 = FakeSession({"GET /updates": [ok({"updates": [], "marker": 1})]})
    assert find_channel(TOKEN, session2, seconds=100, cancelled=lambda: True) is None and session2.calls == []


def test_session_factory_uses_custom_bundle_or_system_trust(tmp_path):
    bundle = tmp_path / "ca.pem"
    bundle.write_text("x")
    assert make_session(str(bundle)).verify == str(bundle)
    session = make_session()
    assert session.get_adapter("https://platform-api2.max.ru").__class__.__name__ == "SystemTrustAdapter"
