import pytest
from garden_nursery_manager.services.content_service import ContentService
from garden_nursery_manager.services.delivery_service import DeliveryService
from garden_nursery_manager.services.platform_settings import load_vk_settings, save_vk_settings, vk_token, VK_TOKEN
from garden_nursery_manager.services.publisher import PublishError, PublishResult
from garden_nursery_manager.services.secret_store import KeyringSecretStore, MemorySecretStore, SecretStoreError
from tests.helpers import full_database as database


class FakePublisher:
    def __init__(self, platform="vk", outcomes=None):
        self.platform, self.outcomes, self.calls = platform, list(outcomes or []), []

    def publish(self, text, photos, guid):
        self.calls.append((text, photos, guid))
        outcome = self.outcomes.pop(0) if self.outcomes else PublishResult("1", f"https://{self.platform}.example/1")
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def approved_post(conn, body="Текст", photos=("a.jpg",)):
    content = ContentService(conn)
    post_id = content.create("personal", body=body, photos=list(photos))
    content.approve(post_id)
    return post_id


def test_publish_success_records_url_and_attempt(tmp_path):
    conn = database(tmp_path)
    post_id = approved_post(conn)
    publisher = FakePublisher(outcomes=[PublishResult("42", "https://vk.ru/wall-1_42")])
    delivery = DeliveryService(conn, {"vk": publisher}).publish(post_id, "vk")
    assert (delivery["status"], delivery["mode"], delivery["url"], delivery["external_id"], delivery["attempts"]) == (
        "published", "api", "https://vk.ru/wall-1_42", "42", 1)
    assert delivery["published_at"] and delivery["error"] is None
    assert publisher.calls[0][:2] == ("Текст", ["a.jpg"])
    assert ContentService(conn).get(post_id)["status"] == "approved"
    conn.close()


def test_only_approved_posts_with_configured_platform_are_sent(tmp_path):
    conn = database(tmp_path)
    draft = ContentService(conn).create("personal", body="Черновик")
    service = DeliveryService(conn, {"vk": FakePublisher()})
    with pytest.raises(ValueError, match="только утверждённую"):
        service.publish(draft, "vk")
    post_id = approved_post(conn)
    with pytest.raises(ValueError, match="не настроена"):
        service.publish(post_id, "telegram")
    with pytest.raises(ValueError, match="Неизвестная площадка"):
        service.publish(post_id, "ok")
    assert conn.execute("SELECT COUNT(*) FROM post_deliveries").fetchone()[0] == 0
    conn.close()


def test_failure_then_retry_reuses_guid_and_counts_attempts(tmp_path):
    conn = database(tmp_path)
    post_id = approved_post(conn)
    publisher = FakePublisher(outcomes=[PublishError("нет прав"), PublishResult("7", "https://vk.ru/wall-1_7")])
    service = DeliveryService(conn, {"vk": publisher})
    failed = service.publish(post_id, "vk")
    assert (failed["status"], failed["error"], failed["attempts"]) == ("failed", "нет прав", 1)
    done = service.publish(post_id, "vk")
    assert (done["status"], done["error"], done["attempts"]) == ("published", None, 2)
    assert publisher.calls[0][2] == publisher.calls[1][2] == done["guid"]
    conn.close()


def test_published_post_is_never_sent_twice(tmp_path):
    conn = database(tmp_path)
    post_id = approved_post(conn)
    publisher = FakePublisher()
    service = DeliveryService(conn, {"vk": publisher})
    service.publish(post_id, "vk")
    with pytest.raises(ValueError, match="Уже опубликовано"):
        service.publish(post_id, "vk")
    assert len(publisher.calls) == 1
    conn.close()


def test_unknown_result_needs_explicit_confirmation_and_keeps_guid(tmp_path):
    conn = database(tmp_path)
    post_id = approved_post(conn)
    publisher = FakePublisher(outcomes=[PublishError("оборвалась связь", unknown=True)])
    service = DeliveryService(conn, {"vk": publisher})
    unknown = service.publish(post_id, "vk")
    assert unknown["status"] == "unknown" and "оборвалась" in unknown["error"]
    with pytest.raises(ValueError, match="неизвестен"):
        service.publish(post_id, "vk")
    assert len(publisher.calls) == 1
    again = service.publish(post_id, "vk", confirm_unknown=True)
    assert again["status"] == "published" and publisher.calls[1][2] == publisher.calls[0][2] and again["attempts"] == 2
    conn.close()


def test_unexpected_client_error_is_treated_as_unknown(tmp_path):
    conn = database(tmp_path)
    post_id = approved_post(conn)
    delivery = DeliveryService(conn, {"vk": FakePublisher(outcomes=[RuntimeError("сбой")])}).publish(post_id, "vk")
    assert delivery["status"] == "unknown" and "сбой" in delivery["error"]
    conn.close()


def test_interrupted_sending_becomes_unknown_on_recovery(tmp_path):
    conn = database(tmp_path)
    post_id = approved_post(conn)
    conn.execute("INSERT INTO post_deliveries(post_id,platform,status,mode,guid,attempts) VALUES(?,?,'sending','api','g',1)", (post_id, "vk"))
    conn.commit()
    service = DeliveryService(conn, {"vk": FakePublisher()})
    with pytest.raises(ValueError, match="уже идёт"):
        service.publish(post_id, "vk")
    assert service.recover_interrupted() == 1
    assert service.get(post_id, "vk")["status"] == "unknown"
    conn.close()


def test_publish_all_isolates_failures_and_skips_done(tmp_path):
    conn = database(tmp_path)
    post_id = approved_post(conn)
    vk, other = FakePublisher("vk"), FakePublisher("telegram", [PublishError("бот не админ")])
    service = DeliveryService(conn, {"vk": vk, "telegram": other})
    results = service.publish_all(post_id)
    assert results["vk"]["status"] == "published" and results["telegram"]["status"] == "failed"
    again = service.publish_all(post_id)
    assert again["vk"].startswith("пропущено") and again["telegram"]["status"] == "published"
    assert len(vk.calls) == 1 and len(other.calls) == 2
    conn.close()


def test_manual_mark_validates_and_does_not_override_api_publication(tmp_path):
    conn = database(tmp_path)
    post_id = approved_post(conn)
    service = DeliveryService(conn, {"vk": FakePublisher()})
    manual = service.mark_manual(post_id, "max", "https://max.ru/p/1")
    assert (manual["status"], manual["mode"], manual["url"], manual["attempts"]) == ("published", "manual", "https://max.ru/p/1", 0)
    with pytest.raises(ValueError, match="http"):
        service.mark_manual(post_id, "telegram", "t.me/x")
    assert service.mark_manual(post_id, "telegram")["url"] is None
    service.publish(post_id, "vk")
    with pytest.raises(ValueError, match="автоматически"):
        service.mark_manual(post_id, "vk")
    draft = ContentService(conn).create("personal", body="x")
    with pytest.raises(ValueError, match="только утверждённую"):
        service.mark_manual(draft, "vk")
    rows = {r["platform"]: r for r in service.list(post_id)}
    assert [r for r in rows] == ["vk", "telegram", "max"] and rows["vk"]["api_available"] and not rows["max"]["api_available"]
    conn.close()


def test_manual_mark_replaces_failed_attempt(tmp_path):
    conn = database(tmp_path)
    post_id = approved_post(conn)
    service = DeliveryService(conn, {"vk": FakePublisher(outcomes=[PublishError("капча")])})
    assert service.publish(post_id, "vk")["status"] == "failed"
    marked = service.mark_manual(post_id, "vk", "https://vk.ru/wall-1_9")
    assert (marked["status"], marked["mode"], marked["error"]) == ("published", "manual", None)
    conn.close()


def test_reopen_is_blocked_after_real_delivery_but_not_after_failure(tmp_path):
    conn = database(tmp_path)
    content = ContentService(conn)
    failed_post, sent_post = approved_post(conn), approved_post(conn)
    service = DeliveryService(conn, {"vk": FakePublisher(outcomes=[PublishError("ошибка"), PublishResult("1", "u")])})
    service.publish(failed_post, "vk")
    service.publish(sent_post, "vk")
    content.reopen(failed_post)
    assert content.get(failed_post)["status"] == "draft"
    with pytest.raises(ValueError, match="уже отправлена"):
        content.reopen(sent_post)
    assert service.has_deliveries(sent_post) and not service.has_deliveries(failed_post)
    conn.close()


def test_vk_settings_defaults_validation_and_token_storage(tmp_path):
    conn = database(tmp_path)
    assert load_vk_settings(conn) == {"group_id": "163525039", "api_base": "https://api.vk.com/method"}
    save_vk_settings(conn, "-12345", "https://api.vk.ru/method")
    assert load_vk_settings(conn) == {"group_id": "12345", "api_base": "https://api.vk.ru/method"}
    with pytest.raises(ValueError, match="число"):
        save_vk_settings(conn, "club123")
    with pytest.raises(ValueError, match="https"):
        save_vk_settings(conn, "1", "http://x")
    secrets = MemorySecretStore()
    assert vk_token(secrets) is None
    secrets.set(VK_TOKEN, "  tok  ")
    assert vk_token(secrets) == "tok"
    assert conn.execute("SELECT COUNT(*) FROM settings WHERE value LIKE '%tok%'").fetchone()[0] == 0
    conn.close()


def test_keyring_store_wraps_failures_and_round_trips(monkeypatch):
    import keyring
    stored = {}
    monkeypatch.setattr(keyring, "set_password", lambda s, n, v: stored.__setitem__((s, n), v))
    monkeypatch.setattr(keyring, "get_password", lambda s, n: stored.get((s, n)))
    store = KeyringSecretStore()
    store.set("vk_token", "abc")
    assert store.get("vk_token") == "abc"

    def broken(*args):
        raise RuntimeError("нет бэкенда")
    monkeypatch.setattr(keyring, "get_password", broken)
    with pytest.raises(SecretStoreError, match="недоступно"):
        store.get("vk_token")
