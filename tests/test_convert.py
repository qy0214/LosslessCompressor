import io

import pytest
from PIL import Image

from lossless_compressor.core.convert import (
    CONVERT_TARGETS,
    LOSSY_TARGETS,
    _jp2_bit_depth,
    available_targets,
    convert_bytes,
)
from lossless_compressor.core import metadata
from lossless_compressor.core.isobmff import isobmff_bit_depth
from lossless_compressor.core.errors import (
    LosslessCompressorError,
    UnsupportedFormatError,
)
from lossless_compressor.core.output import OutputMode, plan_output
from lossless_compressor.core.pipeline import process_file, status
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


def _make_tiff(
    bits: tuple[int, ...] = (8, 8, 8),
    samples: int = 3,
    width: int = 2,
    height: int = 1,
    include_bps: bool = True,
) -> bytes:
    """手写 TIFF。bits=(16,16,16) 时 Pillow 会把 16 位 RGB 降成 8 位 RGB。"""
    import struct

    payload = b"".join(
        struct.pack(">HHH", 1000 * x, 2000 * x, 3000 * x) for x in range(width)
    )
    entries = [
        (256, 3, 1, width),        # ImageWidth
        (257, 3, 1, height),       # ImageLength
        (259, 3, 1, 1),            # Compression = none
        (262, 3, 1, 2),            # PhotometricInterpretation = RGB
        (273, 4, 1, 0),            # StripOffsets（稍后回填）
        (277, 3, 1, samples),      # SamplesPerPixel
        (278, 3, 1, height),       # RowsPerStrip
        (279, 4, 1, len(payload)), # StripByteCounts
        (284, 3, 1, 1),            # PlanarConfiguration
    ]
    if include_bps:
        entries.append((258, 3, len(bits), 0))  # BitsPerSample（数组，稍后回填）
    entries.sort(key=lambda item: item[0])

    count = len(entries)
    ifd_offset = 8
    ifd_size = 2 + count * 12 + 4
    bps_offset = ifd_offset + ifd_size
    strip_offset = bps_offset + 2 * len(bits)

    out = bytearray(b"II" + struct.pack("<HI", 42, ifd_offset) + struct.pack("<H", count))
    for tag, ftype, number, value in entries:
        if tag == 258:
            out += struct.pack("<HHII", tag, ftype, number, bps_offset)
        elif tag == 273:
            out += struct.pack("<HHII", tag, ftype, number, strip_offset)
        elif ftype == 3:
            out += struct.pack("<HHI", tag, ftype, number) + struct.pack("<HH", value, 0)
        else:
            out += struct.pack("<HHII", tag, ftype, number, value)
    out += struct.pack("<I", 0)  # 下一个 IFD
    out += b"".join(struct.pack("<H", bit) for bit in bits)
    out += payload
    return bytes(out)


def _make_psd(depth: int = 8, channels: int = 3, width: int = 2, height: int = 1) -> bytes:
    """手写 PSD 头 + 平面像素数据（8 位时 Pillow 可正常解码）。"""
    import struct

    header = b"8BPS" + struct.pack(">H", 1) + b"\x00" * 6 + struct.pack(">H", channels)
    header += struct.pack(">I", height) + struct.pack(">I", width)
    header += struct.pack(">H", depth) + struct.pack(">H", 3)
    planes = b"".join(
        bytes([(channel + 1) * 10 + index for index in range(width * height)])
        for channel in range(channels)
    )
    return (
        header
        + struct.pack(">I", 0)   # Color Mode Data
        + struct.pack(">I", 0)   # Image Resources
        + struct.pack(">I", 0)   # Layer and Mask Info
        + struct.pack(">H", 0)   # 压缩方式 = raw
        + planes
    )


def _make_8bit_jp2() -> bytes:
    """Pillow 写出的 8 位 JP2（码流本身有损，但转换的是解码后的像素）。"""
    buf = io.BytesIO()
    make_image("RGB", (8, 8)).save(buf, "JPEG2000")
    return buf.getvalue()


def _box(kind: bytes, payload: bytes) -> bytes:
    """构造一个 ISOBMFF 盒子。"""
    import struct

    return struct.pack(">I", 8 + len(payload)) + kind + payload


def _av1c_container_from_payload(payload: bytes) -> bytes:
    """最小 ISOBMFF 容器，内含一个给定负载的 av1C 盒。"""
    return _box(b"ftyp", b"avif" + b"\x00" * 8) + _box(b"av1C", payload)


def _av1c_container(byte1: int, byte2: int) -> bytes:
    """最小 ISOBMFF 容器，内含一个 av1C 盒（byte1=seq_profile|seq_level_idx_0，byte2=标志位）。"""
    return _av1c_container_from_payload(bytes([0x81, byte1, byte2]) + b"\x00" * 3)


def _pixi_container(bits: tuple[int, ...], byte1: int = 8, byte2: int = 0x00) -> bytes:
    """同时带 pixi 与 av1C 的容器。"""
    pixi = _box(b"pixi", b"\x00\x00\x00\x00" + bytes([len(bits)]) + bytes(bits))
    av1c = _box(b"av1C", bytes([0x81, byte1, byte2]) + b"\x00" * 3)
    return _box(b"ftyp", b"avif" + b"\x00" * 8) + av1c + pixi


def _jpeg_with_xmp() -> tuple[bytes, bytes]:
    """带 EXIF + XMP 的 JPEG，返回 (字节, XMP)。"""
    exif = Image.Exif()
    exif[274] = 6
    xmp = b"<x:xmpmeta xmlns:x='adobe:ns:meta/'>audit-xmp</x:xmpmeta>"
    img = make_image("RGB", (32, 32))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=92, exif=exif.tobytes(), xmp=xmp)
    return buf.getvalue(), xmp


def test_jpeg_to_png_keeps_xmp():
    """README 承诺 PNG 转换显式透传 XMP：必须写进标准 iTXt 块。"""
    src, xmp = _jpeg_with_xmp()
    assert metadata.read(src).get("xmp") == xmp
    out = convert_bytes(src, "jpeg", "png")
    assert metadata.read(out).get("xmp") == xmp


def test_jpeg_to_webp_keeps_xmp():
    src, xmp = _jpeg_with_xmp()
    out = convert_bytes(src, "jpeg", "webp")
    assert metadata.read(out).get("xmp") == xmp


def test_png_xmp_survives_png_to_png():
    xmp = b"<x:xmpmeta>roundtrip</x:xmpmeta>"
    src = metadata.embed_png_xmp(_png_bytes(), xmp)
    assert metadata.read(src).get("xmp") == xmp
    out = convert_bytes(src, "png", "png")
    assert metadata.read(out).get("xmp") == xmp


def test_convert_targets_and_lossy_markers():
    assert CONVERT_TARGETS == ("png", "webp", "jpeg", "avif", "jxl")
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


def test_convert_16bit_rgb_tiff_to_webp_is_rejected():
    """16 位 RGB TIFF：Pillow 会降成 8 位，必须在编码前就拒绝。"""
    src = _make_tiff(bits=(16, 16, 16))
    with pytest.raises(UnsupportedFormatError) as excinfo:
        convert_bytes(src, "tiff", "webp")
    message = str(excinfo.value)
    assert "位深" in message or "精度" in message


def test_convert_16bit_rgb_tiff_to_png_is_rejected():
    """目标是 PNG 也一样拒绝：解码阶段已经丢了精度，不能标称「像素级无损」。"""
    src = _make_tiff(bits=(16, 16, 16))
    with pytest.raises(UnsupportedFormatError) as excinfo:
        convert_bytes(src, "tiff", "png")
    message = str(excinfo.value)
    assert "位深" in message or "精度" in message


def test_convert_8bit_rgb_tiff_to_png_succeeds():
    """防误伤：8 位 TIFF 必须照常转换且像素一致。"""
    src = _make_tiff(bits=(8, 8, 8))
    out = convert_bytes(src, "tiff", "png")
    assert out[:8] == b"\x89PNG\r\n\x1a\n"
    check = verify_lossless(src, out, fmt="png")
    assert check.identical, check.reason


def test_convert_16bit_gray_tiff_keeps_precision_for_png():
    """16 位灰度 TIFF：PNG 目标能承载 16 位，应保留数值；WebP 目标必须拒绝。"""
    img = Image.new("I;16", (2, 1))
    img.putpixel((0, 0), 1000)
    img.putpixel((1, 0), 50000)
    buf = io.BytesIO()
    img.save(buf, "TIFF")
    src = buf.getvalue()

    out = convert_bytes(src, "tiff", "png")
    decoded = Image.open(io.BytesIO(out))
    assert decoded.mode == "I;16"
    assert [decoded.getpixel((i, 0)) for i in range(2)] == [1000, 50000]

    with pytest.raises(UnsupportedFormatError) as excinfo:
        convert_bytes(src, "tiff", "webp")
    assert "位深" in str(excinfo.value) or "精度" in str(excinfo.value)


def test_convert_tiff_without_bits_per_sample_is_rejected():
    """位深无法确证时必须拒绝，而不是假设 8 位。"""
    src = _make_tiff(bits=(), include_bps=False)
    with pytest.raises(UnsupportedFormatError) as excinfo:
        convert_bytes(src, "tiff", "png")
    assert "位深" in str(excinfo.value)


def test_convert_16bit_psd_to_webp_is_rejected():
    src = _make_psd(depth=16)
    with pytest.raises(UnsupportedFormatError) as excinfo:
        convert_bytes(src, "psd", "webp")
    message = str(excinfo.value)
    assert "位深" in message or "精度" in message


def test_convert_16bit_psd_to_png_does_not_produce_output():
    """16 位 PSD 不允许产出「无损」文件（解码不了就失败，绝不谎报）。"""
    src = _make_psd(depth=16)
    with pytest.raises(LosslessCompressorError):
        convert_bytes(src, "psd", "png")


def test_convert_8bit_psd_to_png_succeeds():
    """防误伤：8 位 PSD 必须照常转换且像素一致。"""
    src = _make_psd(depth=8)
    out = convert_bytes(src, "psd", "png")
    assert out[:8] == b"\x89PNG\r\n\x1a\n"
    check = verify_lossless(src, out, fmt="png")
    assert check.identical, check.reason


def test_convert_8bit_jp2_to_png_succeeds():
    """防误伤：8 位 JP2 必须照常转换（位深从 jp2h/ihdr 解析）。"""
    src = _make_8bit_jp2()
    out = convert_bytes(src, "jp2", "png")
    assert out[:8] == b"\x89PNG\r\n\x1a\n"
    check = verify_lossless(src, out, fmt="png")
    assert check.identical, check.reason


def test_pipeline_rejects_16bit_tiff_without_producing_file(tmp_path):
    """pipeline 层：16 位 TIFF 转 WebP 落 FAILED，且不产出任何文件。"""
    src = tmp_path / "a.tiff"
    src.write_bytes(_make_tiff(bits=(16, 16, 16)))
    before = src.read_bytes()
    dst = tmp_path / "out"

    result = process_file(src, OutputMode.TO_DIRECTORY, dst_dir=dst, target_fmt="webp")

    assert result.status == status.FAILED
    assert "位深" in result.message or "精度" in result.message
    assert not (dst / "a.webp").exists()
    assert src.read_bytes() == before


def test_av1c_10bit_is_parsed_as_10():
    """av1C：byte2 的 bit6 = high_bitdepth -> 10 位。"""
    assert isobmff_bit_depth(_av1c_container(8, 0x40)) == 10


def test_av1c_12bit_is_parsed_as_12():
    """av1C：byte2 的 bit5 = twelve_bit -> 12 位。"""
    assert isobmff_bit_depth(_av1c_container(8, 0x60)) == 12
    assert isobmff_bit_depth(_av1c_container(8, 0x20)) == 12


@pytest.mark.parametrize("level_byte", [8, 13, 15])
def test_av1c_8bit_never_uses_seq_level_idx_as_depth(level_byte):
    """seq_level_idx_0 变化时，8 位 av1C 必须始终解析成 8 位。"""
    assert isobmff_bit_depth(_av1c_container(level_byte, 0x00)) == 8


def test_av1c_real_8bit_payload_is_parsed_as_8():
    """复审员实测的真实 8 位 AVIF 的 av1C 负载。"""
    payload = bytes.fromhex("81000c0000000013")
    assert isobmff_bit_depth(_av1c_container_from_payload(payload)) == 8


def test_av1c_level_1_payload_is_not_misread_as_12bit():
    """seq_level_idx_0=1（level 2.0，小图常见）时 payload[1]==0x01，必须仍解析成 8 位。

    上一轮把 payload[1]==0x01 误当成「另一种布局」并取两种读法的最大值，
    结果这种合法的 8 位 AVIF 被判成 12 位、对所有目标格式全被拒。
    """
    payload = bytes.fromhex("81010c0000000013")
    assert isobmff_bit_depth(_av1c_container_from_payload(payload)) == 8


def test_av1c_high_bitdepth_flags():
    """byte2 的 bit6 = high_bitdepth、bit5 = twelve_bit。"""
    assert isobmff_bit_depth(_av1c_container(8, 0x40)) == 10
    assert isobmff_bit_depth(_av1c_container(8, 0x60)) == 12
    assert isobmff_bit_depth(_av1c_container(8, 0x00)) == 8


def test_av1c_without_marker_is_not_parsed():
    assert isobmff_bit_depth(_av1c_container_from_payload(bytes([0x80, 0x00, 0x0C]))) is None


def test_real_avif_written_by_pillow_is_parsed_as_8bit():
    """用 Pillow 的 libavif 插件生成真实 AVIF，确认判成 8 位且能正常转换。"""
    buf = io.BytesIO()
    try:
        make_image("RGB", (16, 16)).save(buf, "AVIF")
    except Exception:  # pragma: no cover - 取决于 Pillow 是否带 AVIF 支持
        pytest.skip("本机 Pillow 不支持 AVIF 写出")
    data = buf.getvalue()
    assert isobmff_bit_depth(data) == 8
    out = convert_bytes(data, "avif", "png")
    assert out[:8] == b"\x89PNG\r\n\x1a\n"
    # 跨格式：Pillow 解码静态 AVIF 会给出默认时长 1000ms，帧时长是元数据不是像素
    check = verify_lossless(data, out, fmt="png", check_duration=False)
    assert check.identical, check.reason


def test_pixi_and_av1c_inconsistency_takes_the_larger_depth():
    """pixi 说 8 位、av1C 说 10 位时取 10（宁可拒绝也不放过精度损失）。"""
    assert isobmff_bit_depth(_pixi_container((8, 8, 8), byte1=8, byte2=0x40)) == 10


def test_jp2_bpcc_bit_depth_uses_minus_one_conversion():
    """bpcc 盒存的是「位深 - 1」，必须 +1 还原（16 位 -> 16，不是 15）。"""
    import struct

    ihdr = _box(b"ihdr", struct.pack(">IIHBBBB", 2, 1, 3, 255, 7, 0, 0))
    bpcc = _box(b"bpcc", bytes([15, 15, 15]))
    jp2h = _box(b"jp2h", ihdr + bpcc)
    data = _box(b"jP  ", b"\x0d\x0a\x87\x0a") + _box(b"ftyp", b"jp2 " + b"\x00" * 4) + jp2h
    assert _jp2_bit_depth(data) == 16


def test_conversion_negative_savings_keeps_original(tmp_path):
    """转换负收益保护：产物不小于源时不写盘（有损 WebP→JXL 实测膨胀 3 倍）。"""
    from lossless_compressor.core.output import OutputMode
    from lossless_compressor.core.pipeline import process_file
    from tests.fixtures import encode, make_image

    src = tmp_path / "tiny.png"
    data = encode(make_image("RGB", (1, 1), variant=3), "PNG")
    src.write_bytes(data)
    original_size = src.stat().st_size

    result = process_file(
        src, OutputMode.TO_DIRECTORY, dst_dir=tmp_path / "o", target_fmt="avif"
    )
    # 1x1 PNG 仅 ~70B，AVIF 容器 overhead 远大于此 => 必触发负收益保护
    assert result.status == "ok", result.message
    assert "负收益" in result.message, result.message
    assert result.original_size == original_size
    assert result.saved == 0
    assert result.new_size == result.original_size
    assert not (tmp_path / "o").exists() or not list((tmp_path / "o").rglob("*")),         "负收益时不得写盘"
