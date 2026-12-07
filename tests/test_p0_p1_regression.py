"""P0 / P1 缺陷的回归测试。

这些用例逐条对应逐文件审查报告里实测复现过的缺陷，
每一条都必须能在旧实现上失败、在当前实现上通过。
"""
from pathlib import Path

from PIL import Image

from lossless_compressor.core import metadata
from lossless_compressor.core.detect import detect_format
from lossless_compressor.core.output import OutputMode, write_atomic
from lossless_compressor.core.pipeline import process_file, status
from lossless_compressor.core.verify import frame_count, verify_lossless
from lossless_compressor.engines import get_engine
from lossless_compressor.engines.jpeg import optimize_jpeg
from lossless_compressor.engines.raster import optimize_raster
from lossless_compressor.engines.webp import optimize_webp
from tests.fixtures import encode, make_image


# --- P0-4：未知 ftyp 品牌不能兜底成 heif -------------------------------

def _isobmff(brand: bytes) -> bytes:
    return b"\x00\x00\x00\x18ftyp" + brand + b"\x00\x00\x00\x00"


def test_mp4_brand_is_not_detected_as_image(tmp_path: Path):
    """MP4/MOV 的 ftyp 品牌不是图片，绝不能进入压缩流程。"""
    path = tmp_path / "movie.mp4"
    path.write_bytes(_isobmff(b"isom"))
    assert detect_format(path) is None


def test_quicktime_brand_is_not_detected_as_image(tmp_path: Path):
    path = tmp_path / "movie.mov"
    path.write_bytes(_isobmff(b"qt  "))
    assert detect_format(path) is None


def test_mp4_file_is_skipped_and_untouched(tmp_path: Path):
    src = tmp_path / "movie.mp4"
    src.write_bytes(_isobmff(b"isom"))
    before = src.read_bytes()

    result = process_file(src, OutputMode.OVERWRITE)

    assert result.status == status.SKIPPED_NOT_IMAGE
    assert src.read_bytes() == before


def test_known_heif_brands_are_still_detected(tmp_path: Path):
    """收紧白名单不能误伤真正的 HEIF/AVIF。"""
    heic = tmp_path / "a.heic"
    heic.write_bytes(_isobmff(b"heic"))
    assert detect_format(heic) == "heic"

    mif1 = tmp_path / "b.heif"
    mif1.write_bytes(_isobmff(b"mif1"))
    assert detect_format(mif1) == "heif"

    avif = tmp_path / "c.avif"
    avif.write_bytes(_isobmff(b"avif"))
    assert detect_format(avif) == "avif"


# --- P0-1：HEIC/HEIF 不能被「优化」成 PNG 内容 -------------------------

def test_heic_has_no_lossless_optimize_engine():
    """HEIC 没有无损重写路径，必须显式降级而不是拿 PNG 冒充。"""
    assert get_engine("heic") is None
    assert get_engine("heif") is None


def test_heic_is_reported_unsupported_and_untouched(tmp_path: Path):
    src = tmp_path / "a.heic"
    src.write_bytes(_isobmff(b"heic") + b"\x00" * 64)
    before = src.read_bytes()

    result = process_file(src, OutputMode.OVERWRITE)

    assert result.status == status.UNSUPPORTED
    # 文件内容必须是原来的 HEIC，不能变成 PNG
    assert src.read_bytes() == before
    assert not src.read_bytes().startswith(b"\x89PNG")


# --- P0-3：PSD 不能声称支持无损优化 -----------------------------------

def test_psd_has_no_lossless_optimize_engine():
    assert get_engine("psd") is None


def test_psd_is_reported_unsupported_and_untouched(tmp_path: Path):
    src = tmp_path / "a.psd"
    src.write_bytes(b"8BPS" + b"\x00" * 64)
    before = src.read_bytes()

    result = process_file(src, OutputMode.OVERWRITE)

    assert result.status == status.UNSUPPORTED
    assert src.read_bytes() == before


# --- P0-6：多尺寸 ICO 不能静默丢图 -------------------------------------

def test_ico_has_no_lossless_optimize_engine():
    assert get_engine("ico") is None


def test_ico_is_reported_unsupported_and_untouched(tmp_path: Path):
    src = tmp_path / "a.ico"
    Image.new("RGBA", (32, 32), (10, 20, 30, 255)).save(src, "ICO")
    before = src.read_bytes()

    result = process_file(src, OutputMode.OVERWRITE)

    assert result.status == status.UNSUPPORTED
    assert src.read_bytes() == before


# --- P0-2：JPEG / WebP 优化必须保留 EXIF -------------------------------

def _jpeg_with_orientation(orientation: int = 6) -> bytes:
    exif = Image.Exif()
    exif[274] = orientation
    return encode(make_image("RGB", (64, 64)), "JPEG", quality=95, exif=exif.tobytes())


def test_jpeg_optimization_keeps_exif_orientation():
    """像素一致但丢了 Orientation，用户看到的是「压坏了」。"""
    src = _jpeg_with_orientation()
    out = optimize_jpeg(src)

    original_meta = metadata.read(src)
    assert original_meta.get("exif")
    assert metadata.read(out).get("exif") == original_meta.get("exif")


def test_webp_optimization_keeps_exif():
    exif = Image.Exif()
    exif[274] = 6
    src = encode(
        make_image("RGB", (64, 64)), "WEBP", lossless=True, exact=True,
        exif=exif.tobytes(),
    )
    out = optimize_webp(src)

    original_meta = metadata.read(src)
    assert original_meta.get("exif")
    assert metadata.read(out).get("exif") == original_meta.get("exif")


# --- P1：动画 WebP 必须逐帧保留 ----------------------------------------

def _animated_webp(frames: int = 3) -> bytes:
    imgs = [make_image("RGB", (32, 32), variant=i) for i in range(frames)]
    return encode(
        imgs[0], "WEBP", save_all=True, append_images=imgs[1:],
        duration=100, loop=0, lossless=True, exact=True,
    )


def test_animated_webp_optimization_keeps_all_frames():
    src = _animated_webp()
    out = optimize_webp(src)
    assert frame_count(src) == 3
    assert frame_count(out) == 3
    assert verify_lossless(src, out).identical is True


# --- P1：多页 TIFF 必须保留全部页 --------------------------------------

def _multipage_tiff(pages: int = 3) -> bytes:
    imgs = [make_image("RGB", (16, 16), variant=i) for i in range(pages)]
    return encode(
        imgs[0], "TIFF", save_all=True, append_images=imgs[1:],
        compression="tiff_deflate",
    )


def test_multipage_tiff_optimization_keeps_all_pages():
    src = _multipage_tiff()
    out = optimize_raster(src, "tiff")
    assert frame_count(src) == 3
    assert frame_count(out) == 3
    assert verify_lossless(src, out).identical is True


# --- P1：校验器必须比较位深与尺寸 --------------------------------------

def test_verify_rejects_16bit_truncated_to_8bit():
    """16 位被截断成 8 位，字节数不同但必须判为不一致。"""
    src = encode(Image.new("I;16", (4, 4), 1000), "PNG")
    truncated = encode(Image.new("I;16", (4, 4), 1000).convert("L"), "PNG")
    result = verify_lossless(src, truncated)
    assert result.identical is False
    assert "位深" in result.reason


def test_verify_rejects_different_dimensions_with_same_byte_count():
    """1x2 与 2x1 字节数相同，只比像素长度会漏判。"""
    a = encode(Image.new("RGB", (1, 2), (1, 2, 3)), "PNG")
    b = encode(Image.new("RGB", (2, 1), (1, 2, 3)), "PNG")
    result = verify_lossless(a, b)
    assert result.identical is False
    assert "尺寸" in result.reason


# --- P0-5：并发写同名文件不能互相破坏 ----------------------------------

def test_concurrent_writes_to_same_target_do_not_collide(tmp_path: Path):
    """同名文件并发输出到同一目录：临时名唯一 + 原子替换重试。"""
    import threading

    target = tmp_path / "out" / "same.png"
    errors: list[BaseException] = []

    def write(index: int) -> None:
        try:
            write_atomic(target, b"payload" * 32 + bytes([index]))
        except BaseException as exc:  # noqa: BLE001 - 测试要看到任何失败
            errors.append(exc)

    threads = [threading.Thread(target=write, args=(i,)) for i in range(24)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not errors, errors
    assert target.is_file()
    # 不能留下临时文件残留
    assert not list(target.parent.glob("*.tmp"))


# --- P1：动画转 JPEG 必须明确提示丢帧 ----------------------------------

def test_animated_source_to_jpeg_warns_about_frame_loss(tmp_path: Path):
    imgs = [make_image("RGB", (32, 32), variant=i) for i in range(3)]
    src = tmp_path / "a.webp"
    src.write_bytes(encode(
        imgs[0], "WEBP", save_all=True, append_images=imgs[1:],
        duration=100, loop=0, lossless=True, exact=True,
    ))

    result = process_file(src, OutputMode.TO_DIRECTORY, dst_dir=tmp_path / "out", target_fmt="jpeg")

    assert result.status == status.OK
    assert "第一帧" in result.message
