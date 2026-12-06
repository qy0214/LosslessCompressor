from pathlib import Path

from PIL import Image

from lossless_compressor.core.output import OutputMode
from lossless_compressor.core.pipeline import process_file, status
from lossless_compressor.core.verify import verify_lossless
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


def test_convert_to_webp_writes_new_extension_and_keeps_source(tmp_path: Path):
    src = tmp_path / "a.png"
    src.write_bytes(encode(make_image("RGBA", (64, 64)), "PNG"))
    before = src.read_bytes()
    dst = tmp_path / "out"

    result = process_file(src, OutputMode.OVERWRITE, dst_dir=dst, target_fmt="webp")

    assert result.status == status.OK
    out_file = dst / "a.webp"
    assert out_file.is_file() and out_file.stat().st_size > 0
    # 源文件内容不变（跨格式转换不覆盖原图）
    assert src.read_bytes() == before
    assert verify_lossless(before, out_file.read_bytes()).identical


def test_convert_to_directory_mode_uses_target_extension(tmp_path: Path):
    src = tmp_path / "a.png"
    src.write_bytes(encode(make_image("RGB", (32, 32)), "PNG"))
    dst = tmp_path / "out"

    result = process_file(src, OutputMode.TO_DIRECTORY, dst_dir=dst, target_fmt="webp")

    assert result.status == status.OK
    assert (dst / "a.webp").is_file()


def test_convert_without_dst_dir_fails_for_overwrite_modes(tmp_path: Path):
    src = tmp_path / "a.png"
    src.write_bytes(encode(make_image("RGB", (32, 32)), "PNG"))
    before = src.read_bytes()

    for mode in (OutputMode.OVERWRITE, OutputMode.OVERWRITE_WITH_BACKUP):
        result = process_file(src, mode, target_fmt="webp")
        assert result.status == status.FAILED
        assert "输出目录" in result.message
        # 未产出任何文件，原文件完好
        assert src.read_bytes() == before
        assert not (tmp_path / "a.webp").exists()


def test_convert_to_jpeg_marks_message_as_lossy(tmp_path: Path):
    src = tmp_path / "a.png"
    src.write_bytes(encode(make_image("RGBA", (32, 32)), "PNG"))
    dst = tmp_path / "out"

    result = process_file(src, OutputMode.TO_DIRECTORY, dst_dir=dst, target_fmt="jpeg")

    assert result.status == status.OK
    assert "有损转换" in result.message
    out_file = dst / "a.jpg"
    assert out_file.is_file() and out_file.stat().st_size > 0
    assert Image.open(out_file).format == "JPEG"


def test_convert_skips_non_image_files(tmp_path: Path):
    src = tmp_path / "notes.txt"
    src.write_bytes(b"hello")
    mtime = src.stat().st_mtime_ns

    result = process_file(src, OutputMode.TO_DIRECTORY, dst_dir=tmp_path / "out", target_fmt="webp")

    assert result.status == status.SKIPPED_NOT_IMAGE
    assert src.read_bytes() == b"hello"
    assert src.stat().st_mtime_ns == mtime
    assert not (tmp_path / "out").exists()


def test_default_path_without_target_format_is_unchanged(tmp_path: Path):
    src = tmp_path / "a.png"
    src.write_bytes(encode(make_image("RGBA", (128, 128)), "PNG", compress_level=0))
    before = src.stat().st_size

    result = process_file(src, OutputMode.OVERWRITE, level=4, target_fmt=None)

    assert result.status == status.OK
    assert result.saved > 0
    assert src.stat().st_size == before - result.saved
