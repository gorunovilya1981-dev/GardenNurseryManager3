"""Публикации (черновики): создание, правка, утверждение, архив."""
import sqlite3
from datetime import date
from ..domain import MAX_POST_LENGTH, MAX_POST_PHOTOS, POST_KINDS, PLATFORMS


def _check_date(value):
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError:
        raise ValueError("Дата должна быть в формате ГГГГ-ММ-ДД") from None


class ContentService:
    """Жизненный цикл публикации: черновик → утверждён; архив. Отправка на площадки — отдельный этап."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def _row(self, post_id: int):
        row = self.conn.execute("SELECT * FROM posts WHERE id=?", (post_id,)).fetchone()
        if row is None:
            raise ValueError("Публикация не найдена")
        return row

    def _check_plants(self, plant_ids) -> list[int]:
        ids = list(dict.fromkeys(int(i) for i in plant_ids))
        for plant_id in ids:
            if self.conn.execute("SELECT 1 FROM plants WHERE id=?", (plant_id,)).fetchone() is None:
                raise ValueError("Позиция не найдена")
        return ids

    @staticmethod
    def _check_photos(photos) -> list[str]:
        paths = [str(p).strip() for p in photos if str(p).strip()]
        if len(paths) > MAX_POST_PHOTOS:
            raise ValueError(f"Не больше {MAX_POST_PHOTOS} фото в публикации")
        return paths

    def _store_links(self, post_id: int, plant_ids, photos) -> None:
        if plant_ids is not None:
            self.conn.execute("DELETE FROM post_plants WHERE post_id=?", (post_id,))
            self.conn.executemany("INSERT INTO post_plants(post_id,plant_id) VALUES(?,?)", [(post_id, i) for i in plant_ids])
        if photos is not None:
            self.conn.execute("DELETE FROM post_photos WHERE post_id=?", (post_id,))
            self.conn.executemany("INSERT INTO post_photos(post_id,path,sort_order) VALUES(?,?,?)",
                                  [(post_id, p, n) for n, p in enumerate(photos)])

    def create(self, kind: str, plan_date=None, plant_ids=(), photos=(), body: str = "", topic: str = "") -> int:
        if kind not in POST_KINDS:
            raise ValueError("Неизвестный тип публикации")
        if len(body or "") > MAX_POST_LENGTH:
            raise ValueError(f"Текст длиннее {MAX_POST_LENGTH} знаков")
        plan_date, ids, paths = _check_date(plan_date), self._check_plants(plant_ids), self._check_photos(photos)
        with self.conn:
            post_id = int(self.conn.execute(
                "INSERT INTO posts(kind,plan_date,topic,body) VALUES(?,?,?,?)",
                (kind, plan_date, (topic or "").strip(), body or "")).lastrowid)
            self._store_links(post_id, ids, paths)
        return post_id

    def update(self, post_id: int, body=None, plan_date="", plant_ids=None, photos=None, topic=None, versions=None) -> None:
        """Меняет черновик. plan_date="" означает «не менять», None — «убрать дату»."""
        with self.conn:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            row = self._row(post_id)
            if row["status"] != "draft":
                raise ValueError("Менять можно только черновик: сначала верните публикацию в черновик")
            ids = self._check_plants(plant_ids) if plant_ids is not None else None
            paths = self._check_photos(photos) if photos is not None else None
            if body is not None:
                if len(body) > MAX_POST_LENGTH:
                    raise ValueError(f"Текст длиннее {MAX_POST_LENGTH} знаков")
                self.conn.execute("UPDATE posts SET body=? WHERE id=?", (body, post_id))
            if plan_date != "":
                self.conn.execute("UPDATE posts SET plan_date=? WHERE id=?", (_check_date(plan_date), post_id))
            if topic is not None:
                self.conn.execute("UPDATE posts SET topic=? WHERE id=?", (topic.strip(), post_id))
            if versions is not None:
                for platform, text in versions.items():
                    if platform not in PLATFORMS:
                        raise ValueError("Неизвестная площадка")
                    if len(text) > MAX_POST_LENGTH:
                        raise ValueError(f"{PLATFORMS[platform]}: текст длиннее {MAX_POST_LENGTH} знаков")
                    if text.strip():
                        self.conn.execute("INSERT INTO post_versions(post_id,platform,body) VALUES(?,?,?) "
                                          "ON CONFLICT(post_id,platform) DO UPDATE SET body=excluded.body", (post_id,platform,text))
                    else:
                        self.conn.execute("DELETE FROM post_versions WHERE post_id=? AND platform=?", (post_id,platform))
            self._store_links(post_id, ids, paths)
            self.conn.execute("UPDATE posts SET updated_at=CURRENT_TIMESTAMP WHERE id=?", (post_id,))

    def get(self, post_id: int) -> dict:
        data = dict(self._row(post_id))
        data["plant_ids"] = [r[0] for r in self.conn.execute("SELECT plant_id FROM post_plants WHERE post_id=? ORDER BY rowid", (post_id,))]
        data["photos"] = [r[0] for r in self.conn.execute("SELECT path FROM post_photos WHERE post_id=? ORDER BY sort_order,id", (post_id,))]
        data["versions"] = dict(self.conn.execute("SELECT platform,body FROM post_versions WHERE post_id=?", (post_id,)))
        return data

    @staticmethod
    def version_text(post: dict, platform: str) -> str:
        return post.get("versions", {}).get(platform, post["body"])

    def list_posts(self, status: str | None = None, date_from=None, date_to=None, include_archived: bool = False) -> list[dict]:
        sql, args = "SELECT * FROM posts WHERE 1=1", []
        if status:
            sql += " AND status=?"; args.append(status)
        elif not include_archived:
            sql += " AND status<>'archived'"
        if date_from:
            sql += " AND plan_date>=?"; args.append(str(date_from))
        if date_to:
            sql += " AND plan_date<=?"; args.append(str(date_to))
        return [dict(r) for r in self.conn.execute(sql + " ORDER BY COALESCE(plan_date,'9999-12-31'),id", args)]

    def approve(self, post_id: int) -> None:
        """Утверждает черновик. Проверяет текст, утраченные позиции и фото для продажной публикации."""
        with self.conn:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            data = self.get(post_id)
            if data["status"] != "draft":
                raise ValueError("Утвердить можно только черновик")
            self.validate_publication(data)
            self.conn.execute("UPDATE posts SET status='approved',approved_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP WHERE id=?", (post_id,))

    def validate_publication(self, data: dict) -> None:
        """Проверяет текст и актуальное состояние связанных позиций перед утверждением и отправкой."""
        if not (data["body"] or "").strip():
            raise ValueError("Текст публикации пуст")
        if len(data["body"]) > MAX_POST_LENGTH:
            raise ValueError(f"Текст длиннее {MAX_POST_LENGTH} знаков")
        for platform in PLATFORMS:
            text = self.version_text(data, platform)
            if not text.strip() or len(text) > MAX_POST_LENGTH:
                raise ValueError(f"{PLATFORMS[platform]}: недопустимый текст публикации")
        lost = [r[0] for r in self.conn.execute(
            "SELECT p.name FROM plants p JOIN post_plants l ON l.plant_id=p.id WHERE l.post_id=? AND p.status='утрачена'", (data["id"],))]
        if lost:
            raise ValueError("В публикации есть утраченная позиция: " + ", ".join(lost))
        archived = [r[0] for r in self.conn.execute(
            "SELECT p.name FROM plants p JOIN post_plants l ON l.plant_id=p.id WHERE l.post_id=? AND p.is_archived=1", (data["id"],))]
        if archived:
            raise ValueError("В публикации есть архивная позиция: " + ", ".join(archived))
        if data["kind"] == "sales" and not data["plant_ids"]:
            raise ValueError("Продажная публикация без позиций не утверждается")
        if data["kind"] == "sales" and not data["photos"]:
            raise ValueError("Для продажной публикации добавьте хотя бы одно фото")
        if data["kind"] == "useful" and not self.conn.execute(
            "SELECT 1 FROM post_plants l JOIN plants p ON p.id=l.plant_id JOIN species s ON s.id=p.species_id "
            "WHERE l.post_id=? AND s.passport_verified=1", (data["id"],)).fetchone():
            raise ValueError("Для полезной публикации нужен проверенный паспорт сорта")

    def reopen(self, post_id: int) -> None:
        with self.conn:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            if self._row(post_id)["status"] != "approved":
                raise ValueError("В черновик можно вернуть только утверждённую публикацию")
            if self.conn.execute("SELECT 1 FROM post_deliveries WHERE post_id=? AND status<>'failed'", (post_id,)).fetchone():
                raise ValueError("Публикация уже отправлена на площадку: вернуть её в черновик нельзя")
            self.conn.execute("UPDATE posts SET status='draft',approved_at=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?", (post_id,))

    def archive(self, post_id: int) -> None:
        with self.conn:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            self._row(post_id)
            if self.conn.execute("SELECT 1 FROM post_deliveries WHERE post_id=? AND status='sending'", (post_id,)).fetchone():
                raise ValueError("Дождитесь окончания отправки публикации")
            self.conn.execute("UPDATE posts SET status='archived',updated_at=CURRENT_TIMESTAMP WHERE id=?", (post_id,))

    def delete_draft(self, post_id: int) -> None:
        with self.conn:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            if self._row(post_id)["status"] != "draft":
                raise ValueError("Удалить можно только черновик; остальное отправьте в архив")
            self.conn.execute("DELETE FROM posts WHERE id=?", (post_id,))
