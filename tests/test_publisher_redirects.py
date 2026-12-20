import json
from urllib.parse import urlsplit

import pytest
import requests
from requests.adapters import BaseAdapter
from PySide6.QtGui import QImage

from garden_nursery_manager.services.max_publisher import MaxPublisher
from garden_nursery_manager.services.publisher import PublishError
from garden_nursery_manager.services.telegram_publisher import TelegramPublisher
from garden_nursery_manager.services.vk_publisher import VkPublisher


TOKEN = "123456789:synthetic_test_secret_000000000"


class RedirectAdapter(BaseAdapter):
    def __init__(self, status, target, photo=False):
        self.status, self.target, self.photo = status, target, photo
        self.calls = []

    def send(self, request, **kwargs):
        self.calls.append(request)
        response = requests.Response()
        response.request = request
        response.url = request.url
        response.status_code = self.status
        response.headers["Location"] = self.target
        payload = {}
        if self.photo and request.url.endswith("photos.getWallUploadServer"):
            payload = {"response": {"upload_url": "https://upload.example/photo"}}
            response.status_code = 200
        elif self.photo and urlsplit(request.url).path.endswith("/uploads"):
            payload = {"url": "https://upload.example/photo"}
            response.status_code = 200
        response._content = json.dumps(payload).encode()
        response._content_consumed = True
        return response

    def close(self):
        pass


def make_publisher(platform, session):
    if platform == "vk":
        return VkPublisher(TOKEN, "1", session)
    if platform == "telegram":
        return TelegramPublisher(TOKEN, "@garden_channel", session)
    return MaxPublisher(TOKEN, "-123456789", session)


@pytest.mark.parametrize("platform", ["vk", "telegram", "max"])
@pytest.mark.parametrize("status", [307, 308])
@pytest.mark.parametrize("target", ["http://untrusted.example/redirect", "https://untrusted.example/redirect"])
@pytest.mark.parametrize("action", ["check", "publish", "photo"])
def test_redirect_is_never_followed(tmp_path, platform, status, target, action):
    adapter = RedirectAdapter(status, target, photo=action == "photo")
    with requests.Session() as session:
        session.trust_env = False
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        publisher = make_publisher(platform, session)
        with pytest.raises(PublishError) as caught:
            if action == "check":
                publisher.check()
            else:
                photos = []
                if action == "photo":
                    image = QImage(100, 100, QImage.Format.Format_RGB32)
                    image.fill(0x123456)
                    path = tmp_path / "photo.jpg"
                    assert image.save(str(path), "JPEG")
                    photos = [str(path)]
                publisher.publish("Чувствительный текст", photos, "test-guid")
        assert TOKEN not in str(caught.value)
        assert all(request.url.startswith("https://") and "untrusted.example" not in request.url for request in adapter.calls)
        assert len(adapter.calls) == (2 if action == "photo" and platform != "telegram" else 1)
        assert caught.value.unknown == (action == "publish" or (action == "photo" and platform == "telegram"))
