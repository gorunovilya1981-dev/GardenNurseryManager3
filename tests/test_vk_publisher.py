import pytest
import requests
from garden_nursery_manager.services.publisher import PublishError
from garden_nursery_manager.services.vk_publisher import API_VERSION, VkPublisher

TOKEN = "vk1.a.secret-token"


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def json(self):
        if isinstance(self.payload, ValueError):
            raise self.payload
        return self.payload


class FakeSession:
    """Скриптованные ответы: ключ — имя метода VK или «upload»; исключение в списке будет брошено."""
    def __init__(self, routes):
        self.routes, self.calls = {k: list(v) for k, v in routes.items()}, []

    def post(self, url, data=None, files=None, timeout=None, allow_redirects=True):
        key = "upload" if files is not None else url.rsplit("/", 1)[-1]
        assert allow_redirects is False
        self.calls.append({"key": key, "url": url, "data": data, "files": files, "timeout": timeout})
        item = self.routes[key].pop(0)
        if isinstance(item, Exception) and not isinstance(item, ValueError):
            raise item
        return item if isinstance(item, FakeResponse) else FakeResponse(item)

    def keys(self):
        return [c["key"] for c in self.calls]


def test_server_error_during_wall_post_is_unknown_and_errors_hide_token():
    session = FakeSession({"wall.post": [FakeResponse({"error": {"error_code": 1}}, 503),
                                         {"error": {"error_code": 5, "error_msg": TOKEN}}]})
    publisher = VkPublisher(TOKEN, "123", session)
    with pytest.raises(PublishError) as exc:
        publisher.publish("текст", [], "g")
    assert exc.value.unknown
    with pytest.raises(PublishError) as exc:
        publisher.publish("текст", [], "g")
    assert TOKEN not in str(exc.value)

def photo_file(tmp_path, name="mint.jpg"):
    path = tmp_path / name
    path.write_bytes(b"jpeg-bytes")
    return str(path)


def upload_routes(count):
    return {
        "photos.getWallUploadServer": [{"response": {"upload_url": "https://upload.vk.example/u"}}] * count,
        "upload": [{"server": 1, "photo": "[{}]", "hash": "h"}] * count,
        "photos.saveWallPhoto": [{"response": [{"owner_id": 5, "id": 10 + n}]} for n in range(count)],
    }


def test_text_only_publication_uses_group_wall_and_guid(tmp_path):
    session = FakeSession({"wall.post": [{"response": {"post_id": 77}}]})
    result = VkPublisher(TOKEN, "163525039", session).publish("Всем привет!", [], "guid-1")
    assert (result.external_id, result.url) == ("77", "https://vk.ru/wall-163525039_77")
    call = session.calls[0]
    assert call["url"] == "https://api.vk.com/method/wall.post" and TOKEN not in call["url"]
    assert call["data"] == {"owner_id": "-163525039", "from_group": 1, "message": "Всем привет!", "guid": "guid-1",
                            "access_token": TOKEN, "v": API_VERSION}
    assert "attachments" not in call["data"]


def test_photos_are_uploaded_saved_and_attached_in_order(tmp_path):
    routes = {"wall.post": [{"response": {"post_id": 5}}]} | upload_routes(2)
    session = FakeSession(routes)
    result = VkPublisher(TOKEN, "-163525039", session).publish("Текст", [photo_file(tmp_path, "a.jpg"), photo_file(tmp_path, "b.jpg")], "g")
    assert session.keys() == ["photos.getWallUploadServer", "upload", "photos.saveWallPhoto"] * 2 + ["wall.post"]
    assert session.calls[1]["files"]["photo"][0] == "a.jpg" and session.calls[1]["url"] == "https://upload.vk.example/u"
    assert session.calls[2]["data"]["group_id"] == "163525039" and session.calls[2]["data"]["hash"] == "h"
    assert session.calls[-1]["data"]["attachments"] == "photo5_10,photo5_11" and result.external_id == "5"


@pytest.mark.parametrize("code, fragment", [(15, "нет прав wall"), (5, "Токен недействителен"), (14, "капчу"), (9999, "Ошибка VK API 9999")])
def test_api_errors_are_translated_and_mean_not_published(code, fragment):
    session = FakeSession({"wall.post": [{"error": {"error_code": code, "error_msg": "msg"}}]})
    with pytest.raises(PublishError, match=fragment) as caught:
        VkPublisher(TOKEN, "1", session).publish("Текст", [], "g")
    assert caught.value.unknown is False and f"код {code}" in str(caught.value)


def test_network_problems_before_posting_are_not_unknown(tmp_path):
    session = FakeSession({"photos.getWallUploadServer": [requests.ConnectionError("нет сети")]})
    with pytest.raises(PublishError, match="Нет связи") as caught:
        VkPublisher(TOKEN, "1", session).publish("Текст", [photo_file(tmp_path)], "g")
    assert caught.value.unknown is False and "wall.post" not in session.keys()
    session = FakeSession(upload_routes(1) | {"upload": [requests.ReadTimeout("долго")]})
    with pytest.raises(PublishError, match="загрузить фото") as caught:
        VkPublisher(TOKEN, "1", session).publish("Текст", [photo_file(tmp_path)], "g")
    assert caught.value.unknown is False and "wall.post" not in session.keys()


def test_failures_during_wall_post_distinguish_unsent_from_unknown():
    unsent = FakeSession({"wall.post": [requests.ConnectTimeout("не подключились")]})
    with pytest.raises(PublishError) as caught:
        VkPublisher(TOKEN, "1", unsent).publish("Текст", [], "g")
    assert caught.value.unknown is False
    for failure in (requests.ReadTimeout("нет ответа"), requests.ConnectionError("сброс"), ValueError("не json"),
                    {"response": {}}):
        session = FakeSession({"wall.post": [failure]})
        with pytest.raises(PublishError) as caught:
            VkPublisher(TOKEN, "1", session).publish("Текст", [], "g")
        assert caught.value.unknown is True, failure


def test_missing_photo_file_and_rejected_upload_stop_before_wall_post(tmp_path):
    session = FakeSession({})
    with pytest.raises(PublishError, match="Файл фото не найден"):
        VkPublisher(TOKEN, "1", session).publish("Текст", [str(tmp_path / "нет.jpg")], "g")
    assert session.calls == []
    bad = upload_routes(1) | {"upload": [{"error": "bad"}]}
    session = FakeSession(bad)
    with pytest.raises(PublishError, match="не принял фото"):
        VkPublisher(TOKEN, "1", session).publish("Текст", [photo_file(tmp_path)], "g")
    assert "wall.post" not in session.keys()


def test_constructor_and_text_validation():
    with pytest.raises(ValueError, match="токен"):
        VkPublisher(" ", "1", FakeSession({}))
    with pytest.raises(ValueError, match="числом"):
        VkPublisher(TOKEN, "club1", FakeSession({}))
    with pytest.raises(PublishError, match="Пустой текст"):
        VkPublisher(TOKEN, "1", FakeSession({})).publish("  ", [], "g")


def test_check_reports_user_and_group_in_both_response_formats():
    for groups in ({"groups": [{"name": "Сад Оксаны"}]}, [{"name": "Сад Оксаны"}]):
        session = FakeSession({"users.get": [{"response": [{"first_name": "Оксана", "last_name": "Г"}]}],
                               "groups.getById": [{"response": groups}],
                               "photos.getWallUploadServer": [{"response": {"upload_url": "u"}}]})
        assert VkPublisher(TOKEN, "1", session).check() == {"user": "Оксана Г", "group": "Сад Оксаны"}
    broken = FakeSession({"users.get": [{"error": {"error_code": 5, "error_msg": "bad"}}]})
    with pytest.raises(PublishError, match="Токен недействителен"):
        VkPublisher(TOKEN, "1", broken).check()
