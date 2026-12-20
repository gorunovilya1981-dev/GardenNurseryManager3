import sqlite3

import pytest
from tests.helpers import LEGACY_SCHEMA

from garden_nursery_manager.services.backup_service import (
    create_backup,
    restore_backup,
    validate_backup,
)


def _database(path, value):
    conn = sqlite3.connect(path)
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='plants'").fetchone():
        conn.executescript(LEGACY_SCHEMA)
    conn.execute("UPDATE plants SET name=? WHERE id=1", (value,))
    conn.commit()
    conn.close()


def test_backup_contains_verified_database_manifest_and_photos(tmp_path):
    database = tmp_path / "nursery.sqlite3"
    backups = tmp_path / "backups"
    photos = tmp_path / "photos"
    photos.mkdir()
    (photos / "plant.jpg").write_bytes(b"photo-data")
    _database(database, "before")

    backup_path = create_backup(database, backups, photos)
    manifest = validate_backup(backup_path)

    assert manifest["photo_count"] == 1
    assert manifest["schema_version"] == 0
    assert (backup_path.with_suffix(".photos") / "plant.jpg").read_bytes() == b"photo-data"
    assert backup_path.with_suffix(".manifest.json").is_file()


def test_restore_creates_pre_restore_copy_and_restores_database_and_photos(tmp_path):
    database = tmp_path / "nursery.sqlite3"
    backups = tmp_path / "backups"
    photos = tmp_path / "photos"
    photos.mkdir()
    (photos / "plant.jpg").write_bytes(b"original-photo")
    _database(database, "original")
    backup_path = create_backup(database, backups, photos)

    _database(database, "changed")
    (photos / "plant.jpg").write_bytes(b"changed-photo")
    (photos / "new.jpg").write_bytes(b"new-photo")

    pre_restore = restore_backup(backup_path, database, backups, photos)

    conn = sqlite3.connect(database)
    assert conn.execute("SELECT name FROM plants WHERE id=1").fetchone()[0] == "original"
    conn.close()
    assert (photos / "plant.jpg").read_bytes() == b"original-photo"
    assert not (photos / "new.jpg").exists()
    assert validate_backup(pre_restore)["photo_count"] == 2


def test_backup_validation_detects_manifest_checksum_mismatch(tmp_path):
    database = tmp_path / "nursery.sqlite3"
    backups = tmp_path / "backups"
    photos = tmp_path / "photos"
    _database(database, "safe")
    backup_path = create_backup(database, backups, photos)

    with backup_path.open("ab") as stream:
        stream.write(b"tamper")

    with pytest.raises(ValueError, match="(?i)целостности|контрольная сумма"):
        validate_backup(backup_path)



def test_restoring_legacy_database_only_backup_preserves_current_photos(tmp_path):
    database = tmp_path / "nursery.sqlite3"
    backups = tmp_path / "backups"
    photos = tmp_path / "photos"
    photos.mkdir()
    (photos / "keep.jpg").write_bytes(b"keep")
    _database(database, "current")

    legacy_backup = backups / "backup_legacy.sqlite3"
    backups.mkdir()
    _database(legacy_backup, "legacy")

    restore_backup(legacy_backup, database, backups, photos)

    conn = sqlite3.connect(database)
    assert conn.execute("SELECT name FROM plants WHERE id=1").fetchone()[0] == "legacy"
    conn.close()
    assert (photos / "keep.jpg").read_bytes() == b"keep"



def test_backup_validation_detects_photo_tampering(tmp_path):
    database = tmp_path / "nursery.sqlite3"
    backups = tmp_path / "backups"
    photos = tmp_path / "photos"
    photos.mkdir()
    (photos / "plant.jpg").write_bytes(b"original")
    _database(database, "safe")
    backup_path = create_backup(database, backups, photos)

    (backup_path.with_suffix(".photos") / "plant.jpg").write_bytes(b"changed")

    with pytest.raises(ValueError, match="(?i)фотографий"):
        validate_backup(backup_path)


def test_backup_with_no_photos_rejects_unexpected_files(tmp_path):
    database = tmp_path / "nursery.sqlite3"
    photos = tmp_path / "photos"
    photos.mkdir()
    _database(database, "safe")
    backup_path = create_backup(database, tmp_path / "backups", photos)
    (backup_path.with_suffix(".photos") / "unverified.jpg").write_bytes(b"unexpected")
    with pytest.raises(ValueError, match="(?i)фотографий"):
        validate_backup(backup_path)


@pytest.mark.parametrize("failure", ["move_old_photos", "replace_database"])
def test_restore_failure_preserves_current_database_and_photos(tmp_path, monkeypatch, failure):
    import os
    from pathlib import Path
    database = tmp_path / "nursery.sqlite3"
    photos = tmp_path / "photos"
    backups = tmp_path / "backups"
    photos.mkdir()
    _database(database, "original backup")
    (photos / "plant.jpg").write_bytes(b"old photo")
    backup_path = create_backup(database, backups, photos)
    _database(database, "current data")
    (photos / "plant.jpg").write_bytes(b"current photo")
    real_replace = os.replace

    def fail_replace(source, target):
        if failure == "move_old_photos" and Path(source) == photos:
            raise OSError("photo rename failed")
        if failure == "replace_database" and Path(target) == database:
            raise OSError("database rename failed")
        return real_replace(source, target)

    monkeypatch.setattr(os, "replace", fail_replace)
    with pytest.raises(OSError, match="rename failed"):
        restore_backup(backup_path, database, backups, photos)
    conn = sqlite3.connect(database)
    assert conn.execute("SELECT name FROM plants WHERE id=1").fetchone()[0] == "current data"
    conn.close()
    assert (photos / "plant.jpg").read_bytes() == b"current photo"
    assert len(list(backups.glob("backup_*.sqlite3"))) == 2


@pytest.mark.parametrize("invalid", ["empty", "foreign", "incomplete", "corrupt", "missing_manifest", "future"])
def test_restore_rejects_invalid_backup_before_replacing_data(tmp_path, invalid):
    from garden_nursery_manager.db.migrations import migrate
    database = tmp_path / "nursery.sqlite3"
    photos = tmp_path / "photos"
    backups = tmp_path / "backups"
    photos.mkdir()
    (photos / "keep.jpg").write_bytes(b"keep")
    _database(database, "текущая позиция")
    bad = tmp_path / "bad.sqlite3"
    if invalid == "empty":
        bad.touch()
    elif invalid == "corrupt":
        bad.write_bytes(b"SQLite format 3\x00" + b"garbage")
    elif invalid in ("foreign", "incomplete", "future"):
        with sqlite3.connect(bad) as conn:
            if invalid == "foreign":
                conn.execute("CREATE TABLE foreign_table(id INTEGER)")
            elif invalid == "incomplete":
                conn.execute("CREATE TABLE plants(id INTEGER PRIMARY KEY,name TEXT)")
            else:
                conn.executescript(LEGACY_SCHEMA)
                conn.execute("PRAGMA user_version=999")
    else:
        _database(bad, "современная копия")
        with sqlite3.connect(bad) as conn:
            migrate(conn, bad)
        conn.close()
        bad = create_backup(bad, backups, photos)
        bad.with_suffix(".manifest.json").unlink()
    with pytest.raises(ValueError):
        restore_backup(bad, database, backups, photos)
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT name FROM plants WHERE id=1").fetchone()[0] == "текущая позиция"
        assert conn.execute("SELECT COUNT(*) FROM moves").fetchone()[0] == 0
    assert (photos / "keep.jpg").read_bytes() == b"keep"


def test_modern_backup_restores_application_schema(tmp_path):
    from tests.helpers import full_database
    conn = full_database(tmp_path)
    conn.close()
    database = tmp_path / "full.sqlite3"
    photos = tmp_path / "photos"
    photos.mkdir()
    (photos / "mint.jpg").write_bytes(b"before")
    backups = tmp_path / "backups-modern"
    saved = create_backup(database, backups, photos)
    with sqlite3.connect(database) as conn:
        conn.execute("UPDATE plants SET name='изменено'")
    conn.close()
    pre_restore = restore_backup(saved, database, backups, photos)
    assert validate_backup(pre_restore)["schema_version"] == 7
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT name FROM plants").fetchone()[0] == "Пион"
