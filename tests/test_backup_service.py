import sqlite3

import pytest

from garden_nursery_manager.services.backup_service import (
    create_backup,
    restore_backup,
    validate_backup,
)


def _database(path, value):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE IF NOT EXISTS sample(value TEXT)")
    conn.execute("DELETE FROM sample")
    conn.execute("INSERT INTO sample(value) VALUES(?)", (value,))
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
    assert conn.execute("SELECT value FROM sample").fetchone()[0] == "original"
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
    assert conn.execute("SELECT value FROM sample").fetchone()[0] == "legacy"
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
