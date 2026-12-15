import pytest
from PySide6.QtGui import QImage
from garden_nursery_manager.services.image_prep import prepare_photo
from garden_nursery_manager.services.publisher import PublishError


def make_image(path, width, height, fmt="JPEG"):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(0x336699)
    assert image.save(str(path), fmt)
    return path


def size_of(data):
    image = QImage()
    assert image.loadFromData(data)
    return image.width(), image.height()


def test_small_jpeg_and_png_are_sent_unchanged(tmp_path):
    jpg = make_image(tmp_path / "small.jpg", 800, 600)
    name, data, mime = prepare_photo(str(jpg))
    assert (name, mime, data) == ("small.jpg", "image/jpeg", jpg.read_bytes())
    png = make_image(tmp_path / "small.png", 400, 400, "PNG")
    name, data, mime = prepare_photo(str(png))
    assert (name, mime, data) == ("small.png", "image/png", png.read_bytes())


def test_large_photo_is_scaled_down_to_jpeg_keeping_proportions(tmp_path):
    big = make_image(tmp_path / "big.jpg", 4000, 3000)
    name, data, mime = prepare_photo(str(big))
    assert (name, mime) == ("big.jpg", "image/jpeg")
    assert size_of(data) == (1600, 1200)
    png = make_image(tmp_path / "big.png", 3000, 3000, "PNG")
    name, data, mime = prepare_photo(str(png))
    assert (name, mime) == ("big.jpg", "image/jpeg") and size_of(data) == (1600, 1600)


def test_unusual_formats_are_converted_even_when_small(tmp_path):
    bmp = make_image(tmp_path / "small.bmp", 300, 200, "BMP")
    name, data, mime = prepare_photo(str(bmp))
    assert (name, mime) == ("small.jpg", "image/jpeg") and size_of(data) == (300, 200)


def test_bad_files_are_reported(tmp_path):
    with pytest.raises(PublishError, match="не найден"):
        prepare_photo(str(tmp_path / "нет.jpg"))
    garbage = tmp_path / "text.jpg"
    garbage.write_bytes("это не картинка".encode())
    with pytest.raises(PublishError, match="не удалось прочитать"):
        prepare_photo(str(garbage))
    strip = make_image(tmp_path / "strip.png", 2200, 100, "PNG")
    with pytest.raises(PublishError, match="вытянутое"):
        prepare_photo(str(strip))
