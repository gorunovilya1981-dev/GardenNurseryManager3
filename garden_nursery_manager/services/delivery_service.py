"""Отправка утверждённых публикаций на площадки и учёт результата.

Защита от дублей: на пару «публикация + площадка» одна запись с постоянным guid; уже опубликованное
повторно не отправляется, а неопределённый результат требует явного решения владельца.
"""
from __future__ import annotations
import sqlite3
import uuid
from ..domain import PLATFORMS
from .content_service import ContentService
from .publisher import PublishError, Publisher, redact_secret


class DeliveryService:
    def __init__(self, conn: sqlite3.Connection, publishers: dict[str, Publisher] | None = None):
        self.conn = conn
        self.publishers = publishers or {}
        self.content = ContentService(conn)

    # --- чтение ---
    def get(self, post_id: int, platform: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM post_deliveries WHERE post_id=? AND platform=?", (post_id, platform)).fetchone()
        return dict(row) if row else None

    def list(self, post_id: int) -> list[dict]:
        """Строка на каждую известную площадку; для неотправленных status=None."""
        result = []
        for platform in PLATFORMS:
            delivery = self.get(post_id, platform) or {"post_id": post_id, "platform": platform, "status": None, "mode": None,
                                                       "url": None, "error": None, "attempts": 0}
            delivery["api_available"] = platform in self.publishers
            result.append(delivery)
        return result

    def recover_interrupted(self) -> int:
        """Отправки, прерванные закрытием программы, становятся «результат неизвестен»."""
        with self.conn:
            return self.conn.execute(
                "UPDATE post_deliveries SET status='unknown',error='Программа закрылась во время отправки: проверьте площадку',"
                "updated_at=CURRENT_TIMESTAMP WHERE status='sending'").rowcount

    def has_deliveries(self, post_id: int) -> bool:
        return self.conn.execute("SELECT 1 FROM post_deliveries WHERE post_id=? AND status<>'failed'", (post_id,)).fetchone() is not None

    # --- отправка ---
    def _approved(self, post_id: int) -> dict:
        post = self.content.get(post_id)
        if post["status"] != "approved":
            raise ValueError("Отправлять можно только утверждённую публикацию")
        return post

    @staticmethod
    def _check_platform(platform: str) -> None:
        if platform not in PLATFORMS:
            raise ValueError("Неизвестная площадка")

    def publish(self, post_id: int, platform: str, confirm_unknown: bool = False) -> dict:
        """Автоматическая отправка через API площадки. Возвращает запись отправки."""
        self._check_platform(platform)
        publisher = self.publishers.get(platform)
        if publisher is None:
            raise ValueError(f"Для площадки {PLATFORMS[platform]} автоматическая публикация не настроена")
        with self.conn:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            post = self._approved(post_id)
            existing = self.get(post_id, platform)
            if existing:
                if existing["status"] == "published":
                    raise ValueError(f"Уже опубликовано в {PLATFORMS[platform]}" + (f": {existing['url']}" if existing["url"] else ""))
                if existing["status"] == "sending":
                    raise ValueError("Отправка уже идёт")
                if existing["status"] == "unknown" and not confirm_unknown:
                    raise ValueError("Результат прошлой отправки неизвестен: проверьте площадку и отметьте публикацию вручную, "
                                     "либо повторите отправку с подтверждением")
            self.content.validate_publication(post)
            guid = existing["guid"] if existing else uuid.uuid4().hex
            attempt = existing["attempts"] + 1 if existing else 1
            self.conn.execute(
                "INSERT INTO post_deliveries(post_id,platform,status,mode,guid,attempts) VALUES(?,?,'sending','api',?,1) "
                "ON CONFLICT(post_id,platform) DO UPDATE SET status='sending',mode='api',error=NULL,"
                "attempts=attempts+1,updated_at=CURRENT_TIMESTAMP", (post_id, platform, guid))
        try:
            result = publisher.publish(self.content.version_text(post, platform), post["photos"], guid)
        except PublishError as exc:
            self._finish(post_id, platform, attempt, "unknown" if exc.unknown else "failed",
                         error=redact_secret(exc, getattr(publisher, "token", None)))
        except Exception as exc:  # непредвиденная ошибка клиента: запись могла уйти
            self._finish(post_id, platform, attempt, "unknown",
                         error=f"Непредвиденная ошибка: {redact_secret(exc, getattr(publisher, 'token', None))}")
        else:
            self._finish(post_id, platform, attempt, "published", external_id=result.external_id, url=result.url)
        return self.get(post_id, platform)

    def publish_all(self, post_id: int) -> dict[str, dict | str]:
        """Отправляет на все площадки с настроенным API, кроме уже опубликованных. Ошибка одной не мешает другим."""
        results: dict[str, dict | str] = {}
        for platform in self.publishers:
            current = self.get(post_id, platform)
            if current and current["status"] in ("published", "sending", "unknown"):
                results[platform] = f"пропущено: {current['status']}"
                continue
            try:
                results[platform] = self.publish(post_id, platform)
            except ValueError as exc:
                results[platform] = str(exc)
        return results

    def mark_manual(self, post_id: int, platform: str, url: str = "") -> dict:
        """Фиксирует, что владелец опубликовал вручную."""
        self._check_platform(platform)
        url = (url or "").strip()
        if url and not url.startswith(("http://", "https://")):
            raise ValueError("Ссылка должна начинаться с http:// или https://")
        with self.conn:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            self._approved(post_id)
            existing = self.get(post_id, platform)
            if existing and existing["status"] == "published" and existing["mode"] == "api":
                raise ValueError("Публикация уже отправлена автоматически")
            if existing and existing["status"] == "sending":
                raise ValueError("Идёт автоматическая отправка")
            self.conn.execute(
                "INSERT INTO post_deliveries(post_id,platform,status,mode,guid,url,attempts,published_at) "
                "VALUES(?,?,'published','manual',?,?,0,CURRENT_TIMESTAMP) "
                "ON CONFLICT(post_id,platform) DO UPDATE SET status='published',mode='manual',url=excluded.url,error=NULL,"
                "published_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP",
                (post_id, platform, uuid.uuid4().hex, url or None))
        return self.get(post_id, platform)

    def _finish(self, post_id, platform, attempt, status, error=None, external_id=None, url=None):
        with self.conn:
            self.conn.execute(
                "UPDATE post_deliveries SET status=?,error=?,external_id=COALESCE(?,external_id),url=COALESCE(?,url),"
                "published_at=CASE WHEN ?='published' THEN CURRENT_TIMESTAMP ELSE published_at END,"
                "updated_at=CURRENT_TIMESTAMP WHERE post_id=? AND platform=? AND status='sending' AND attempts=?",
                (status, error, external_id, url, status, post_id, platform, attempt))
