"""Проверяемые резервные копии SQLite вместе с фотографиями растений."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from ..db.schema import SCHEMA_VERSION, NEW_TABLES


def _digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _photos_digest(directory: Path) -> str | None:
    if not directory.is_dir():
        return None
    hasher = hashlib.sha256()
    for item in sorted(path for path in directory.rglob("*") if path.is_file()):
        relative = item.relative_to(directory).as_posix().encode("utf-8")
        hasher.update(relative)
        hasher.update(b"\\0")
        hasher.update(bytes.fromhex(_digest(item)))
    return hasher.hexdigest()


def _integrity_check(path: Path) -> int:
    if not path.is_file():
        raise ValueError("Файл резервной копии не найден")
    wal = Path(str(path) + "-wal")
    if wal.exists() and wal.stat().st_size:
        raise ValueError("Копия содержит непроверенный журнал WAL")
    with path.open("rb") as stream:
        if stream.read(16) != b"SQLite format 3\x00":
            raise ValueError("Файл не является базой SQLite")
    conn = None
    try:
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        result = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if result == "ok":
            version = _check_schema(conn)
    except sqlite3.Error as exc:
        raise ValueError("Файл не является целой базой SQLite") from exc
    finally:
        if conn is not None:
            conn.close()
    if result != "ok":
        raise ValueError(f"Проверка целостности SQLite не пройдена: {result}")
    return version


def _check_schema(conn: sqlite3.Connection) -> int:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if not 0 <= version <= SCHEMA_VERSION:
        raise ValueError("Версия схемы резервной копии не поддерживается")
    required = {"plants": "id sku name category qty cost price", "moves": "id plant_id kind qty cost price note created"}
    if version >= 1:
        required["plants"] += " qty_reserved"
        required["moves"] += " order_id order_item_id"
        with closing(sqlite3.connect(":memory:")) as reference:
            for statement in NEW_TABLES:
                reference.execute(statement)
            for (table,) in reference.execute("SELECT name FROM sqlite_master WHERE type='table'"):
                required[table] = " ".join(row[1] for row in reference.execute(f"PRAGMA table_info({table})"))
    if version >= 2:
        required["plants"] += " is_archived"
        required["moves"] += " created_at_utc"
    if version >= 3:
        required["plants"] += " cost_kop price_kop"
        required["moves"] += " cost_kop price_kop"
    if version >= 4:
        required["plants"] += " status species_id"
        required["orders"] += " source contact"
        required["species"] = "id name category"
    if version >= 5:
        required["species"] += " aroma_taste usage height hardiness origin care passport_verified passport_priority passport_updated_at"
        required.update(posts="id kind status plan_date topic body created_at updated_at approved_at",
                        post_plants="post_id plant_id", post_photos="id post_id path sort_order")
    if version >= 6:
        required["post_deliveries"] = "id post_id platform status mode guid external_id url error attempts created_at updated_at published_at"
    if version >= 7:
        required["orders"] += " order_fixed_discount_kop"
        required["order_items"] += " line_fixed_discount_kop"
        required["post_versions"] = "post_id platform body"
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if version == 0 and tables - {"plants", "moves", "sqlite_sequence"}:
        raise ValueError("Версия схемы не соответствует таблицам резервной копии")
    for table, columns in required.items():
        actual = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if table not in tables or not set(columns.split()).issubset(actual):
            raise ValueError(f"Несовместимая схема резервной копии: {table}")
    return version


def _photo_path(database_backup: Path) -> Path:
    return database_backup.with_suffix(".photos")


def _manifest_path(database_backup: Path) -> Path:
    return database_backup.with_suffix(".manifest.json")


def validate_backup(database_backup: str | Path) -> dict:
    """Проверяет целостность SQLite и контрольную сумму manifest, если он есть."""
    path = Path(database_backup)
    version = _integrity_check(path)
    manifest_path = _manifest_path(path)
    if not manifest_path.exists():
        # До появления последовательных миграций копии содержали только plants/moves.
        if version != 0 or _photo_path(path).exists():
            raise ValueError("Отсутствует manifest резервной копии")
        return {"legacy": True, "photo_count": 0, "schema_version": version}

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("Не удалось прочитать manifest резервной копии") from exc

    if not isinstance(manifest, dict):
        raise ValueError("Некорректный manifest резервной копии")
    if type(manifest.get("schema_version")) is not int or manifest["schema_version"] != version:
        raise ValueError("Версия схемы не совпадает с manifest")
    if "photo_count" not in manifest or "photos_sha256" not in manifest:
        raise ValueError("Неполный manifest резервной копии")
    if manifest.get("database_sha256") != _digest(path):
        raise ValueError("Контрольная сумма базы данных не совпадает с manifest")
    photo_count = manifest["photo_count"]
    if type(photo_count) is not int or photo_count < 0:
        raise ValueError("Некорректное количество фотографий в manifest")
    photo_dir = _photo_path(path)
    if photo_count and not photo_dir.is_dir():
        raise ValueError("В резервной копии отсутствует каталог фотографий")
    if photo_dir.is_dir() and sum(1 for item in photo_dir.rglob("*") if item.is_file()) != photo_count:
        raise ValueError("Количество фотографий не совпадает с manifest")
    if photo_count and manifest.get("photos_sha256") != _photos_digest(photo_dir):
        raise ValueError("Контрольная сумма фотографий не совпадает с manifest")
    manifest["legacy"] = False
    return manifest


def _cleanup(backups_dir: Path, keep: int) -> None:
    valid = []
    for path in backups_dir.glob("backup_*.sqlite3"):
        try:
            validate_backup(path)
        except (OSError, ValueError, sqlite3.Error):
            continue
        valid.append(path)

    valid.sort(key=lambda item: item.stat().st_mtime, reverse=True)
    for old_path in valid[keep:]:
        for related in (old_path, _manifest_path(old_path), _photo_path(old_path)):
            if related.is_dir():
                shutil.rmtree(related, ignore_errors=True)
            elif related.exists():
                try:
                    related.unlink()
                except OSError:
                    pass


def create_backup(
    database_path: str | Path,
    backups_dir: str | Path,
    photos_dir: str | Path,
    keep: int = 30,
    *,
    pre_migration: bool = False,
) -> Path:
    """Создаёт online-backup, копию фотографий и manifest после проверки."""
    source_path = Path(database_path)
    target_dir = Path(backups_dir)
    source_photos = Path(photos_dir)
    if not source_path.is_file():
        raise FileNotFoundError(f"База данных не найдена: {source_path}")
    target_dir.mkdir(parents=True, exist_ok=True)
    prefix = "pre_migration" if pre_migration else "backup"
    target = target_dir / f"{prefix}_{datetime.now(timezone.utc):%Y%m%d_%H%M%S_%f}.sqlite3"
    target_photos = _photo_path(target)
    target_manifest = _manifest_path(target)
    staged_database = target.with_suffix(".sqlite3.tmp")
    temporary_manifest = target_manifest.with_suffix(".tmp")

    try:
        source = sqlite3.connect(source_path, timeout=30)
        destination = sqlite3.connect(staged_database)
        try:
            source.backup(destination)
            integrity = destination.execute("PRAGMA integrity_check").fetchone()[0]
            schema_version = int(destination.execute("PRAGMA user_version").fetchone()[0])
        finally:
            destination.close()
            source.close()
        if integrity != "ok":
            raise ValueError(f"Созданная копия не прошла integrity_check: {integrity}")

        if source_photos.is_dir():
            shutil.copytree(source_photos, target_photos)
            photo_count = sum(1 for item in target_photos.rglob("*") if item.is_file())
        else:
            photo_count = 0

        manifest = {
            "created_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "database_file": target.name,
            "database_sha256": _digest(staged_database),
            "schema_version": schema_version,
            "photo_count": photo_count,
            "photos_sha256": _photos_digest(target_photos) if photo_count else None,
            "photo_directory": target_photos.name if photo_count else None,
        }
        temporary_manifest.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(temporary_manifest, target_manifest)
        # Копия появляется в списке только после подготовки manifest и фотографий.
        os.replace(staged_database, target)
        validate_backup(target)
        if not pre_migration:
            _cleanup(target_dir, max(1, int(keep)))
        return target
    except Exception:
        for related in (target, target_manifest, target_photos, staged_database, temporary_manifest):
            if related.is_dir():
                shutil.rmtree(related, ignore_errors=True)
            elif related.exists():
                try:
                    related.unlink()
                except OSError:
                    pass
        raise


def restore_backup(
    backup_path: str | Path,
    database_path: str | Path,
    backups_dir: str | Path,
    photos_dir: str | Path,
) -> Path:
    """Проверяет копию, сохраняет текущее состояние и заменяет БД и фотографии с откатом при ошибке."""
    source_backup = Path(backup_path)
    target_database = Path(database_path)
    target_photos = Path(photos_dir)
    backup_directory = Path(backups_dir)
    manifest = validate_backup(source_backup)

    target_database.parent.mkdir(parents=True, exist_ok=True)
    target_photos.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    staged_database = target_database.with_name(target_database.name + ".restore.tmp")
    staged_photos = target_photos.with_name(target_photos.name + ".restore.tmp")
    old_photos = target_photos.with_name(target_photos.name + f".pre_restore_{stamp}")

    for temporary in (staged_database,):
        if temporary.exists():
            temporary.unlink()
    if staged_photos.exists():
        shutil.rmtree(staged_photos)

    # Сначала готовим обе части восстановления. Исходная БД пока не затронута.
    try:
        shutil.copyfile(source_backup, staged_database)
        if _integrity_check(staged_database) != manifest["schema_version"]:
            raise ValueError("Версия схемы восстанавливаемой базы изменилась")
        if not manifest.get("legacy") and _digest(staged_database) != manifest["database_sha256"]:
            raise ValueError("Контрольная сумма подготовленной базы не совпадает с manifest")

        source_photos = _photo_path(source_backup)
        if source_photos.is_dir():
            shutil.copytree(source_photos, staged_photos)
        elif manifest.get("legacy") and target_photos.is_dir():
            # Старые копии не содержали фотоархив; не удаляем текущие фотографии.
            shutil.copytree(target_photos, staged_photos)
        else:
            staged_photos.mkdir(parents=True, exist_ok=True)
        if not manifest.get("legacy"):
            photo_count = sum(1 for item in staged_photos.rglob("*") if item.is_file())
            if photo_count != manifest["photo_count"] or (photo_count and _photos_digest(staged_photos) != manifest["photos_sha256"]):
                raise ValueError("Подготовленные фотографии не совпадают с manifest")

        # Восстановление требует закрытой рабочей БД. Сначала переносим все
        # зафиксированные изменения WAL в основной файл, чтобы сбой замены
        # не лишил исходную БД последних транзакций.
        if not target_database.is_file():
            raise FileNotFoundError(f"База данных не найдена: {target_database}")
        with closing(sqlite3.connect(target_database, timeout=30)) as current:
            busy, _, _ = current.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if busy:
                raise ValueError("Не удалось завершить изменения базы: закройте другие экземпляры приложения")
        wal = Path(str(target_database) + "-wal")
        if wal.exists() and wal.stat().st_size:
            raise ValueError("В журнале WAL остались изменения: закройте другие экземпляры приложения")

        # Сохраняем текущее состояние до замены.
        pre_restore_backup = create_backup(
            target_database, backup_directory, target_photos
        )
    except Exception:
        staged_database.unlink(missing_ok=True)
        if staged_photos.exists():
            shutil.rmtree(staged_photos, ignore_errors=True)
        raise

    moved_old_photos = False
    installed_new_photos = False
    try:
        if target_photos.exists():
            os.replace(target_photos, old_photos)
            moved_old_photos = True
        os.replace(staged_photos, target_photos)
        installed_new_photos = True
        for suffix in ("-wal", "-shm"):
            sidecar = Path(str(target_database) + suffix)
            if sidecar.exists():
                sidecar.unlink()
        os.replace(staged_database, target_database)
    except Exception:
        if installed_new_photos and target_photos.exists():
            shutil.rmtree(target_photos, ignore_errors=True)
        if moved_old_photos and old_photos.exists():
            os.replace(old_photos, target_photos)
        staged_database.unlink(missing_ok=True)
        if staged_photos.exists():
            shutil.rmtree(staged_photos, ignore_errors=True)
        raise
    else:
        if old_photos.exists():
            shutil.rmtree(old_photos, ignore_errors=True)
    return pre_restore_backup
