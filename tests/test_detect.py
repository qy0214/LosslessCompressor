from pathlib import Path

import pytest

from lossless_compressor.core.detect import detect_format
from tests.fixtures import encode, make_image


@pytest.mark.parametrize(
    "fmt,expected",
    [
        ("PNG", "png"),
        ("JPEG", "jpeg"),
        ("GIF", "gif"),
        ("BMP", "bmp"),
        ("TIFF", "tiff"),
        ("WEBP", "webp"),
        ("AVIF", "avif"),
    ],
)
def test_detects_real_image_formats(tmp_path: Path, fmt: str, expected: str):
    path = tmp_path / f"sample.{fmt.lower()}"
    path.write_bytes(encode(make_image(), fmt))
    assert detect_format(path) == expected


def test_rejects_text_file_named_png(tmp_path: Path):
    path = tmp_path / "fake.png"
    path.write_bytes(b"this is plain text pretending to be a png" * 20)
    assert detect_format(path) is None


def test_detects_by_magic_not_extension(tmp_path: Path):
    """扩展名是 .jpg 但内容是 PNG —— 必须识别为 png。"""
    path = tmp_path / "actually_png.jpg"
    path.write_bytes(encode(make_image(), "PNG"))
    assert detect_format(path) == "png"


@pytest.mark.parametrize("name,payload", [
    ("doc.txt", b"hello world"),
    ("archive.zip", b"PK\x03\x04" + b"\x00" * 200),
    ("script.exe", b"MZ" + b"\x00" * 300),
])
def test_rejects_non_images(tmp_path: Path, name: str, payload: bytes):
    path = tmp_path / name
    path.write_bytes(payload)
    assert detect_format(path) is None


def test_empty_file_is_not_an_image(tmp_path: Path):
    path = tmp_path / "empty.png"
    path.write_bytes(b"")
    assert detect_format(path) is None