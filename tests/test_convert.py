import io

import pytest
from PIL import Image

from lossless_compressor.core.convert import (
    CONVERT_TARGETS,
    LOSSY_TARGETS,
    available_targets,
    avif_available,
    convert_bytes,
)
from lossless_compressor.core.errors import UnsupportedFormatError
from lossless_compressor.core.output import OutputMode, plan_output
from lossless_compressor.core.verify import verify_lossless
from tests.fixtures import encode, make_image


def _png_bytes(mode: str = "RGB", size: tuple[int, int] = (32, 32)) -> bytes:
    return encode(make_image(mode, size), "PNG")


def _alpha_png_bytes() -> bytes:
    """半透明的 RGBA 图：透明区域下的 RGB 非零，用于锁住 WebP 的 exact=True。"""
    img = Image.new("RGBA", (8, 8))
    px = img.load()
    for y in range(8):
        for x in range(8):
            px[x, y] = (200, 100, 50, 0 if x < 4 else 255)
    return encode(img, "PNG")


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
    if avif_available():
        assert "avif" in targets
    else:
        assert "avif" not in targets


def test_convert_to_avif_raises_when_native_library_missing():
    if avif_available():
        pytest.skip("libavif 可用，跳过缺失分支断言")
    with pytest.raises(UnsupportedFormatError) as excinfo:
        convert_bytes(_png_bytes(), "png", "avif")
    assert "libavif" in str(excinfo.value)


def test_unknown_target_raises_unsupported():
    with pytest.raises(UnsupportedFormatError):
        convert_bytes(_png_bytes(), "png", "tiff")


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
