import io

import pytest
from PIL import Image

from lossless_compressor.core.convert import (
    CONVERT_TARGETS,
    LOSSY_TARGETS,
    available_targets,
    convert_bytes,
)
from lossless_compressor.core.errors import (
    LosslessCompressorError,
    UnsupportedFormatError,
)
from lossless_compressor.core.output import OutputMode, plan_output
from lossless_compressor.core.paths import find_tool
from lossless_compressor.core.verify import verify_lossless
from tests.fixtures import encode, make_image


def _png_bytes(mode: str = "RGB", size: tuple[int, int] = (32, 32), **kwargs) -> bytes:
    return encode(make_image(mode, size), "PNG", **kwargs)


def _alpha_png_bytes() -> bytes:
    """半透明的 RGBA 图：透明区域下的 RGB 非零，用于锁住 WebP 的 exact=True。"""
    img = Image.new("RGBA", (8, 8))
    px = img.load()
    for y in range(8):
        for x in range(8):
            px[x, y] = (200, 100, 50, 0 if x < 4 else 255)
    return encode(img, "PNG")


def _make_16bit_gray_png() -> bytes:
    """16 位深灰度 PNG，像素值超出 8 位范围（300 / 1000 / 50000）。"""
    img = Image.new("I;16", (4, 1))
    for index, value in enumerate([0, 300, 1000, 50000]):
        img.putpixel((index, 0), value)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _make_16bit_rgb_png() -> bytes:
    """16 位深 RGB PNG。Pillow 解码时会把它截断成 8 位（精度在解码阶段就丢了）。"""
    import struct
    import zlib

    def chunk(kind: bytes, payload: bytes) -> bytes:
        body = kind + payload
        return (
            struct.pack(">I", len(payload))
            + body
            + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
        )

    width, height = 2, 1
    raw = b""
    for x in range(width):
        raw += b"\x00" + struct.pack(">HHH", 1000 * x, 2000 * x, 3000 * x)
    ihdr = struct.pack(">IIBBBBB", width, height, 16, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _single_frame_gif_with_duration() -> bytes:
    """单帧、带时长的 GIF（静态 GIF 也带 duration，极常见）。"""
    buf = io.BytesIO()
    make_image("RGB", (16, 16)).save(buf, "GIF", duration=120)
    return buf.getvalue()


def test_convert_targets_and_lossy_markers():
    assert CONVERT_TARGETS == ("png", "webp", "jpeg", "avif")
    assert LOSSY_TARGETS == ("jpeg",)


def test_png_to_png_stays_png_and_is_lossless():
    src = _png_bytes("RGBA")
    out = convert_bytes(src, "png", "png")
    assert out[:8] == b"\x89PNG\r\n\x1a\n"
    check = verify_lossless(src, out, fmt="png")
    assert check.identical, check.reason


def test_png_to_webp_is_lossless_and_has_webp_magic():
    src = _png_bytes("RGBA")
    out = convert_bytes(src, "png", "webp")
    assert out[:4] == b"RIFF"
    assert out[8:12] == b"WEBP"
    check = verify_lossless(src, out, fmt="webp")
    assert check.identical, check.reason


def test_png_to_webp_keeps_rgb_under_transparency():
    """没有 exact=True 时 libwebp 会清零透明像素下的 RGB，像素校验必须失败。"""
    src = _alpha_png_bytes()
    out = convert_bytes(src, "png", "webp")
    check = verify_lossless(src, out, fmt="webp")
    assert check.identical, check.reason
    decoded = Image.open(io.BytesIO(out)).convert("RGBA")
    assert decoded.getpixel((0, 0)) == (200, 100, 50, 0)


def test_png_to_jpeg_is_lossy_path_but_decodable():
    src = _png_bytes("RGB")
    out = convert_bytes(src, "png", "jpeg", quality=90)
    decoded = Image.open(io.BytesIO(out))
    assert decoded.format == "JPEG"
    assert decoded.size == (32, 32)
    # JPEG 确实有损：解码后的像素与源图不相同
    source_rgb = Image.open(io.BytesIO(src)).convert("RGB")
    assert decoded.convert("RGB").tobytes() != source_rgb.tobytes()


def test_jpeg_quality_parameter_takes_effect():
    src = _png_bytes("RGB")
    high = convert_bytes(src, "png", "jpeg", quality=95)
    low = convert_bytes(src, "png", "jpeg", quality=10)
    assert len(high) > len(low)


def test_jpeg_conversion_flattens_alpha_to_white():
    src = _alpha_png_bytes()
    out = convert_bytes(src, "png", "jpeg")
    decoded = Image.open(io.BytesIO(out)).convert("RGB")
    # 完全透明的像素被合成到白底
    r, g, b = decoded.getpixel((0, 0))
    assert r > 240 and g > 240 and b > 240


def test_available_targets_contains_core_targets():
    targets = available_targets()
    assert "png" in targets
    assert "webp" in targets
    assert "jpeg" in targets
    if find_tool("avifenc") is not None:
        assert "avif" in targets
    else:
        assert "avif" not in targets


def test_convert_to_avif_raises_when_native_library_missing():
    if find_tool("avifenc") is not None:
        pytest.skip("libavif 可用，跳过缺失分支断言")
    with pytest.raises(UnsupportedFormatError) as excinfo:
        convert_bytes(_png_bytes(), "png", "avif")
    assert "libavif" in str(excinfo.value)


def test_unknown_target_raises_unsupported():
    with pytest.raises(UnsupportedFormatError):
        convert_bytes(_png_bytes(), "png", "tiff")


def test_convert_16bit_png_to_webp_is_rejected():
    """16 位源图转 8 位 WebP 会饱和截断，必须显式拒绝而不是产出损坏文件。"""
    src = _make_16bit_gray_png()
    with pytest.raises(UnsupportedFormatError) as excinfo:
        convert_bytes(src, "png", "webp")
    message = str(excinfo.value)
    assert "位深" in message or "精度" in message


def test_convert_16bit_png_to_jpeg_is_rejected():
    src = _make_16bit_gray_png()
    with pytest.raises(UnsupportedFormatError) as excinfo:
        convert_bytes(src, "png", "jpeg")
    assert "位深" in str(excinfo.value) or "精度" in str(excinfo.value)


def test_convert_16bit_png_to_png_keeps_16bit_values():
    """PNG 目标可以承载 16 位，必须原样保留而不是截断。"""
    src = _make_16bit_gray_png()
    out = convert_bytes(src, "png", "png")
    assert out[24] == 16  # IHDR 中的位深仍是 16
    decoded = Image.open(io.BytesIO(out))
    assert decoded.mode == "I;16"
    assert [decoded.getpixel((i, 0)) for i in range(4)] == [0, 300, 1000, 50000]


def test_convert_16bit_rgb_png_is_rejected_for_every_target():
    """解码阶段已截断精度的源图，不能被谎报成「像素级无损」。"""
    src = _make_16bit_rgb_png()
    for target in ("png", "webp", "jpeg"):
        with pytest.raises(UnsupportedFormatError) as excinfo:
            convert_bytes(src, "png", target)
        message = str(excinfo.value)
        assert "位深" in message or "精度" in message


def test_single_frame_gif_to_png_succeeds_and_keeps_pixels():
    """帧时长是元数据不是像素：跨格式转换不应因时长判失败。"""
    src = _single_frame_gif_with_duration()
    out = convert_bytes(src, "gif", "png")
    assert out[:8] == b"\x89PNG\r\n\x1a\n"
    check = verify_lossless(src, out, fmt="png", check_duration=False)
    assert check.identical, check.reason


def test_verify_lossless_still_checks_duration_by_default():
    """默认行为不变：时长不一致仍然判失败（保护同格式优化路径）。"""
    src = _single_frame_gif_with_duration()
    out = convert_bytes(src, "gif", "png")
    result = verify_lossless(src, out, fmt="png")
    assert not result.identical
    assert "时长" in result.reason


def test_plan_output_swaps_extension_for_target_format(tmp_path):
    src = tmp_path / "photo.png"
    target = plan_output(src, tmp_path / "out", OutputMode.TO_DIRECTORY, target_fmt="webp")
    assert target.name == "photo.webp"
    target = plan_output(src, tmp_path / "out", OutputMode.TO_DIRECTORY, target_fmt="jpeg")
    assert target.name == "photo.jpg"
    target = plan_output(src, tmp_path / "out", OutputMode.TO_DIRECTORY, target_fmt="avif")
    assert target.name == "photo.avif"


def test_plan_output_without_target_format_is_unchanged(tmp_path):
    src = tmp_path / "photo.png"
    target = plan_output(src, tmp_path / "out", OutputMode.TO_DIRECTORY)
    assert target.name == "photo.png"


def test_plan_output_overwrite_cross_format_raises(tmp_path):
    """覆盖类模式 + 跨格式必须报错，不能静默生成兄弟文件。"""
    src = tmp_path / "photo.png"
    src.write_bytes(_png_bytes())
    with pytest.raises(LosslessCompressorError) as excinfo:
        plan_output(src, None, OutputMode.OVERWRITE, target_fmt="webp")
    assert "不能覆盖原文件" in str(excinfo.value)
    assert not (tmp_path / "photo.webp").exists()


def test_plan_output_overwrite_same_format_overwrites_in_place(tmp_path):
    """同格式（或空）时行为与原来一致：原地覆盖，不改名。"""
    src = tmp_path / "photo.jpeg"
    src.write_bytes(_png_bytes())
    target = plan_output(src, None, OutputMode.OVERWRITE, target_fmt="png")
    assert target == src
    target = plan_output(src, None, OutputMode.OVERWRITE)
    assert target == src
