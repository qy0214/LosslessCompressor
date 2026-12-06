from pathlib import Path

from lossless_compressor.core.output import OutputMode
from lossless_compressor.core.pipeline import process_file, status
from tests.fixtures import encode, make_image


def test_process_png_writes_smaller_file(tmp_path: Path):
    src = tmp_path / "a.png"
    src.write_bytes(encode(make_image("RGBA", (128, 128)), "PNG", compress_level=0))
    before = src.stat().st_size
    result = process_file(src, OutputMode.OVERWRITE, level=4)
    assert result.status == status.OK
    assert result.saved > 0
    assert src.stat().st_size == before - result.saved


def test_non_image_is_skipped_and_untouched(tmp_path: Path):
    src = tmp_path / "notes.txt"
    src.write_bytes(b"hello")
    result = process_file(src, OutputMode.OVERWRITE)
    assert result.status == status.SKIPPED_NOT_IMAGE
    assert src.read_bytes() == b"hello"


def test_fake_png_extension_is_skipped(tmp_path: Path):
    src = tmp_path / "fake.png"
    src.write_bytes(b"not an image at all" * 10)
    result = process_file(src, OutputMode.OVERWRITE)
    assert result.status == status.SKIPPED_NOT_IMAGE
    assert src.read_bytes() == b"not an image at all" * 10