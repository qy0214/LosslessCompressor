import io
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


def _make_16bit_gray_png() -> bytes:
    """16 位深灰度 PNG，像素值超出 8 位范围。"""
    img = Image.new("I;16", (4, 1))
    for index, value in enumerate([0, 300, 1000, 50000]):
        img.putpixel((index, 0), value)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _single_frame_gif_with_duration() -> bytes:
    """单帧、带时长的 GIF。"""
    buf = io.BytesIO()
    make_image("RGB", (16, 16)).save(buf, "GIF", duration=120)
    return buf.getvalue()


def _animated_gif_with_duration(duration: int) -> bytes:
    """两帧、逐帧时长相同的动画 GIF。"""
    rgb_frames = [make_image("RGB", (16, 16), variant=i) for i in range(2)]
    palette = rgb_frames[0].quantize(colors=256)
    indexed = [
        f.quantize(palette=palette, dither=Image.Dither.NONE) for f in rgb_frames
    ]
    buf = io.BytesIO()
    indexed[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=indexed[1:],
        duration=[duration] * 2,
        loop=0,
        optimize=True,
        disposal=2,
    )
    return buf.getvalue()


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


def test_convert_same_format_still_writes_even_if_result_is_larger(tmp_path: Path):
    """显式指定目标格式就必须写出结果，不能按「不比原文件小」静默丢弃。"""
    src = tmp_path / "a.png"
    src.write_bytes(encode(make_image("RGBA", (64, 64)), "PNG", compress_level=9))
    src_size = src.stat().st_size
    dst = tmp_path / "out"

    result = process_file(src, OutputMode.TO_DIRECTORY, dst_dir=dst, target_fmt="png")

    assert result.status == status.OK
    out_file = dst / "a.png"
    assert out_file.is_file() and out_file.stat().st_size > 0
    # 重编码结果不比原文件小，也照样产出
    assert out_file.stat().st_size >= src_size
    assert verify_lossless(src.read_bytes(), out_file.read_bytes()).identical


def test_convert_16bit_png_to_webp_is_rejected(tmp_path: Path):
    """16 位源图转 8 位 WebP 会损坏，必须失败且不产出文件。"""
    src = tmp_path / "a.png"
    src.write_bytes(_make_16bit_gray_png())
    before = src.read_bytes()
    dst = tmp_path / "out"

    result = process_file(src, OutputMode.TO_DIRECTORY, dst_dir=dst, target_fmt="webp")

    assert result.status == status.FAILED
    assert "位深" in result.message or "精度" in result.message
    assert not (dst / "a.webp").exists()
    assert src.read_bytes() == before


def test_convert_single_frame_gif_to_png_succeeds(tmp_path: Path):
    """单帧带时长的 GIF 转 PNG 必须成功（时长是元数据，不是像素）。"""
    src = tmp_path / "a.gif"
    src.write_bytes(_single_frame_gif_with_duration())
    dst = tmp_path / "out"

    result = process_file(src, OutputMode.TO_DIRECTORY, dst_dir=dst, target_fmt="png")

    assert result.status == status.OK
    out_file = dst / "a.png"
    assert out_file.is_file() and out_file.stat().st_size > 0
    assert verify_lossless(
        src.read_bytes(), out_file.read_bytes(), check_duration=False
    ).identical


def test_same_format_lossy_conversion_still_writes(tmp_path: Path):
    """同格式有损转换（jpeg -> jpeg）与同格式无损转换语义一致：都写出结果。"""
    src = tmp_path / "a.jpg"
    src.write_bytes(encode(make_image("RGB", (32, 32)), "JPEG"))
    dst = tmp_path / "out"

    result = process_file(src, OutputMode.TO_DIRECTORY, dst_dir=dst, target_fmt="jpeg")

    assert result.status == status.OK
    assert "有损转换" in result.message
    assert (dst / "a.jpg").is_file()


def test_gif_optimization_path_still_checks_duration(tmp_path: Path):
    """同格式优化路径仍然严格比对帧时长（防止把时长开关打开后忘了关）。"""
    src = tmp_path / "a.gif"
    src.write_bytes(_animated_gif_with_duration(100))
    dst = tmp_path / "out"

    result = process_file(src, OutputMode.TO_DIRECTORY, dst_dir=dst)

    assert result.status == status.OK
    # 默认行为：像素相同但时长不同必须判失败
    mismatched = verify_lossless(
        _animated_gif_with_duration(100), _animated_gif_with_duration(300)
    )
    assert not mismatched.identical
    assert "时长" in mismatched.reason
