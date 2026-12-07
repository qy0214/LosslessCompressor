import io

import pytest
from PIL import Image

from tests.fixtures import encode, make_animated_gif, make_image


def test_png_optimization_is_lossless():
    from lossless_compressor.core.verify import verify_lossless
    from lossless_compressor.engines.png import optimize_png

    src = encode(make_image("RGBA", (128, 128)), "PNG", compress_level=0)
    out = optimize_png(src, level=4)
    assert out[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(out) < len(src)
    assert verify_lossless(src, out).identical is True


def test_jpeg_optimization_is_lossless():
    from lossless_compressor.core.verify import verify_lossless
    from lossless_compressor.engines.jpeg import optimize_jpeg

    src = encode(make_image("RGB", (256, 256)), "JPEG", quality=85)
    out = optimize_jpeg(src, level=2)
    assert verify_lossless(src, out).identical is True
    assert len(out) < len(src)


def test_gif_optimization_is_lossless():
    from lossless_compressor.core.verify import verify_lossless
    from lossless_compressor.engines.gif import optimize_gif

    src = make_animated_gif(frames=3)
    out = optimize_gif(src, level=2)
    assert verify_lossless(src, out).identical is True
    assert verify_lossless(src, out).frame_count == 3


def test_gif_extreme_level_uses_o3_and_stays_lossless():
    """极致档（level>=5）走 gifsicle -O3：逐帧无损变换，校验兑底必须通过。"""
    from lossless_compressor.core.verify import verify_lossless
    from lossless_compressor.engines.gif import optimize_gif

    src = make_animated_gif(frames=4)
    out = optimize_gif(src, level=5)
    check = verify_lossless(src, out)
    assert check.identical is True
    assert check.frame_count == 4
    assert len(out) <= len(src), "优化产物不得变大"


def test_webp_optimization_is_lossless():
    from lossless_compressor.core.verify import verify_lossless
    from lossless_compressor.engines.webp import optimize_webp

    src = encode(make_image("RGBA", (128, 128)), "WEBP", lossless=True, exact=True)
    out = optimize_webp(src, level=2)
    assert verify_lossless(src, out).identical is True


def test_webp_transparent_pixel_rgb_is_preserved():
    from lossless_compressor.core.verify import verify_lossless
    from lossless_compressor.engines.webp import optimize_webp

    img = make_image("RGBA", (64, 64))
    px = img.load()
    px[0, 0] = (123, 45, 67, 0)
    src = encode(img, "WEBP", lossless=True, exact=True)
    out = optimize_webp(src, level=2)
    assert verify_lossless(src, out).identical is True


@pytest.mark.parametrize("fmt", ["BMP", "TIFF"])
def test_raster_optimization_is_lossless(fmt: str):
    from lossless_compressor.core.verify import verify_lossless
    from lossless_compressor.engines.raster import optimize_raster

    src = encode(make_image("RGB", (64, 64)), fmt)
    out = optimize_raster(src, fmt.lower())
    assert verify_lossless(src, out).identical is True


def test_tiff_optimization_keeps_dpi_and_visual_orientation():
    """TIFF 重编码必须保留 DPI，且方向不能被二次旋转。

    Pillow 解码时会把 Orientation 烘焙进像素（200x100 + 方向 6 -> 100x200）；
    因此重编码不能再写回 Orientation，否则查看器会再转一次。
    """
    from lossless_compressor.core.verify import verify_lossless
    from lossless_compressor.engines.raster import optimize_raster

    img = make_image("RGB", (200, 100))
    exif = Image.Exif()
    exif[274] = 6  # Orientation：顺时针旋转 90°
    src = encode(
        img, "TIFF", compression="tiff_lzw", dpi=(300, 300), exif=exif.tobytes()
    )

    out = optimize_raster(src, "tiff")
    assert len(out) < len(src), "样本必须真的被重写，否则测不到标签丢失"

    # 解码后的像素与尺寸必须一致：方向已被烘焙进像素，不能再靠标签转一次。
    check = verify_lossless(src, out)
    assert check.identical, check.reason

    with Image.open(io.BytesIO(out)) as restored:
        assert restored.info.get("dpi") == pytest.approx((300.0, 300.0))
        assert restored.tag_v2.get(274) in (None, 1), "不得写回会导致二次旋转的 Orientation"


def test_avif_engine_reports_availability():
    from lossless_compressor.engines.avif import is_avif_lossless_available

    assert isinstance(is_avif_lossless_available(), bool)


def test_avif_without_native_lib_raises_unsupported():
    from lossless_compressor.core.errors import UnsupportedFormatError
    from lossless_compressor.engines.avif import is_avif_lossless_available, optimize_avif

    if is_avif_lossless_available():
        pytest.skip("本机已安装 libavif 原生库")
    with pytest.raises(UnsupportedFormatError):
        optimize_avif(b"\x00\x00\x00\x20ftypavif", level=2)