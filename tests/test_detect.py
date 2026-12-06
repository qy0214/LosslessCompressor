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

def test_detects_ico_by_magic(tmp_path: Path):
    """ICONDIR 魔数是 00 00 01 00（旧实现写成 00 00 00 00，匹配不到任何真实 ICO）。"""
    path = tmp_path / "icon.ico"
    path.write_bytes(b"\x00\x00\x01\x00\x01\x00" + b"\x00" * 32)
    assert detect_format(path) == "ico"


def test_detects_cur_by_magic(tmp_path: Path):
    """CUR（光标）魔数是 00 00 02 00，同样按图标容器处理。"""
    path = tmp_path / "cursor.cur"
    path.write_bytes(b"\x00\x00\x02\x00\x01\x00" + b"\x00" * 32)
    assert detect_format(path) == "ico"


def test_detects_jp2_container_by_magic(tmp_path: Path):
    """JP2 容器签名盒是 00 00 00 0C 'jP  '（旧实现拿 4 字节比 8 字节，永远不匹配）。"""
    path = tmp_path / "photo.jp2"
    path.write_bytes(b"\x00\x00\x00\x0cjP  \x0d\x0a\x87\x0a" + b"\x00" * 32)
    assert detect_format(path) == "jp2"


def test_rejects_random_binary(tmp_path: Path):
    """随机二进制不能被误判成任何格式。"""
    path = tmp_path / "blob.bin"
    path.write_bytes(bytes(range(256)) * 4)
    assert detect_format(path) is None
