"""格式转换内核：解码 -> 按目标格式重新编码。

无损口径：目标为 png / webp / avif 时，转换结果必须与原图解码后逐字节一致，
否则拒绝产出（抛 VerificationFailedError）。jpeg 目标本身有损，跳过像素校验。

位深口径：**显式解析源文件的真实位深**（PNG IHDR / TIFF BitsPerSample /
PSD 头 / JP2 ihdr / ISOBMFF 的 pixi、av1C、hvcC），不依赖 Pillow 解码后的模式。
位深未知、位深超过 8 位目标格式的容量、或解码阶段已经截断精度时，一律显式拒绝，
绝不允许静默饱和截断后仍报告「像素级无损」。
"""
from __future__ import annotations

import io
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageSequence

from .errors import EngineError, UnsupportedFormatError, VerificationFailedError
from .paths import find_tool
from .verify import verify_lossless

# 支持的转换目标格式。
CONVERT_TARGETS = ("png", "webp", "jpeg", "avif")

# 目标格式本身即有损，无法做像素级一致性校验。
LOSSY_TARGETS = ("jpeg",)

# 这些目标格式最多只能保存 8 位/通道：源图位深超过 8 位时必须显式拒绝。
_EIGHT_BIT_TARGETS = ("webp", "avif", "jpeg")

# 确定不超过 8 位深度的源格式。
_EIGHT_BIT_ONLY_FORMATS = frozenset({"jpeg", "gif", "bmp", "webp", "ico", "svg"})

# Pillow 能直接写入 PNG 且不损失精度的模式。
_PNG_MODES = ("1", "L", "LA", "RGB", "RGBA", "I;16", "I;16B")

# 16 位深模式。
_16BIT_MODES = ("I;16", "I;16B", "I;16L", "I;16N")

# 32 位深模式。
_32BIT_MODES = ("I", "F")


def available_targets() -> list[str]:
    """当前可用的转换目标。AVIF 仅在 libavif 原生库可用时包含。"""
    targets: list[str] = []
    for name in CONVERT_TARGETS:
        if name == "avif" and find_tool("avifenc") is None:
            continue
        targets.append(name)
    return targets


# --------------------------------------------------------------------------
# 位深解析：只认文件头，不依赖 Pillow 的解码行为
# --------------------------------------------------------------------------


def _png_bit_depth(data: bytes) -> int | None:
    """从 PNG 的 IHDR 读取位深（权威来源，不依赖 Pillow 的解码行为）。"""
    if len(data) < 26 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    depth = data[24]
    return depth if depth in (1, 2, 4, 8, 16) else None


def _tiff_bit_depth(data: bytes) -> int | None:
    """解析 TIFF 的 BitsPerSample（标签 258），返回各通道中的最大位深。

    Pillow 读 16 位 RGB 的 TIFF 时会降成 8 位 RGB，模式判断看不出精度丢失，
    必须自己读 IFD。
    """
    if len(data) < 8:
        return None
    if data[:2] == b"II":
        endian = "little"
    elif data[:2] == b"MM":
        endian = "big"
    else:
        return None
    if int.from_bytes(data[2:4], endian) != 42:
        return None  # BigTIFF（43）暂不支持

    depth = 0
    offset = int.from_bytes(data[4:8], endian)
    for _ in range(8):  # 最多查看 8 个 IFD
        if offset <= 0 or offset + 2 > len(data):
            break
        count = int.from_bytes(data[offset : offset + 2], endian)
        for index in range(count):
            entry = offset + 2 + index * 12
            if entry + 12 > len(data):
                break
            tag = int.from_bytes(data[entry : entry + 2], endian)
            if tag != 258:
                continue
            ftype = int.from_bytes(data[entry + 2 : entry + 4], endian)
            samples = int.from_bytes(data[entry + 4 : entry + 8], endian)
            if ftype == 3 and samples == 1:
                depth = max(depth, int.from_bytes(data[entry + 8 : entry + 10], endian))
            elif ftype == 3:
                array = int.from_bytes(data[entry + 8 : entry + 12], endian)
                if array + 2 * samples <= len(data):
                    for k in range(samples):
                        depth = max(
                            depth,
                            int.from_bytes(data[array + 2 * k : array + 2 * k + 2], endian),
                        )
            elif ftype == 4 and samples == 1:
                depth = max(depth, int.from_bytes(data[entry + 8 : entry + 12], endian))
            break
        next_offset = offset + 2 + count * 12
        if next_offset + 4 > len(data):
            break
        offset = int.from_bytes(data[next_offset : next_offset + 4], endian)
    return depth or None


def _psd_bit_depth(data: bytes) -> int | None:
    """读 PSD 头部的 depth 字段（偏移 22，2 字节大端；取值 1/8/16/32）。"""
    if len(data) < 24 or data[:4] != b"8BPS":
        return None
    depth = int.from_bytes(data[22:24], "big")
    return depth if depth in (1, 8, 16, 32) else None


def _iter_boxes(data: bytes, start: int = 0, end: int | None = None):
    """遍历 ISOBMFF / JP2 盒子，产出 (类型, 负载)。"""
    if end is None:
        end = len(data)
    offset = start
    while offset + 8 <= end:
        length = int.from_bytes(data[offset : offset + 4], "big")
        btype = data[offset + 4 : offset + 8]
        header = 8
        if length == 1:
            if offset + 16 > end:
                return
            length = int.from_bytes(data[offset + 8 : offset + 16], "big")
            header = 16
        elif length == 0:
            length = end - offset
        if length < header or offset + length > end:
            return
        yield btype, data[offset + header : offset + length]
        offset += length


def _jp2_bit_depth(data: bytes) -> int | None:
    """解析 JP2 头盒 jp2h 里的 ihdr（Bpc 字段），必要时读 bpcc 盒。

    ihdr 负载：height(4) width(4) nc(2) bpc(1) c(1) UnkC(1) IPR(1)。
    bpc == 7 表示 8 位无符号；bpc == 255 表示逐通道位深写在 bpcc 盒里。
    """
    for btype, payload in _iter_boxes(data):
        if btype != b"jp2h":
            continue
        ihdr = None
        bpcc = None
        for sub_type, sub_payload in _iter_boxes(payload):
            if sub_type == b"ihdr":
                ihdr = sub_payload
            elif sub_type == b"bpcc":
                bpcc = sub_payload
        if ihdr is None or len(ihdr) < 12:
            return None
        bpc = ihdr[10]
        if bpc == 255:
            # bpcc 盒里存的是「位深 - 1」，需要 +1 还原。
            return max(bpcc) + 1 if bpcc else None
        return bpc + 1
    return None


def _plausible_box(data: bytes, type_offset: int) -> bool:
    """粗略校验某处 4 字节类型名是否真的位于盒子头中（避免在数据区误匹配）。"""
    if type_offset < 4:
        return False
    length = int.from_bytes(data[type_offset - 4 : type_offset], "big")
    if length == 0:
        # length == 0 表示盒子延伸到文件尾，无法据此证明 4 字节类型名在盒头上，
        # 收紧为不接受，避免在 mdat 数据区误匹配。
        return False
    if length == 1:
        return type_offset + 12 <= len(data)
    return 8 <= length and type_offset - 4 + length <= len(data)


def _av1c_bit_depth(payload: bytes) -> int | None:
    """从 av1C 盒负载解析 AV1 的位深。

    标志字节固定在 payload[2]，但存在两种布局：

    - 规范布局（真实 av1C 盒）：payload[1] 恒为 version=0x01，
      payload[2] 的 bit3 = high_bitdepth(0x08)、bit2 = twelve_bit(0x04)；
    - 序列头布局：payload[1] = seq_profile|seq_level_idx_0，
      payload[2] 的 bit6 = high_bitdepth(0x40)、bit5 = twelve_bit(0x20)。

    两种都解析并取更大的深度（宁可拒绝也不放过精度损失），
    payload[1] 只用于判断盒子更像哪种布局，**不参与位深推算**。
    """
    if len(payload) < 3 or payload[0] != 0x81:
        return None
    byte2 = payload[2]

    def to_depth(high: int, twelve: int) -> int:
        if twelve:
            return 12
        if high:
            return 10
        return 8

    spec_depth = to_depth(byte2 & 0x08, byte2 & 0x04)
    alt_depth = to_depth(byte2 & 0x40, byte2 & 0x20)
    if payload[1] == 0x01:
        # 真实 av1C：version 恒为 1，规范读法优先；两种读法不一致时取更大的。
        return max(spec_depth, alt_depth)
    return alt_depth


def _isobmff_bit_depth(data: bytes) -> int | None:
    """从 ISOBMFF 容器（HEIF/HEIC/AVIF）嗅探位深：pixi / av1C / hvcC。

    多条路径都能给出深度时取更大的那个（宁可拒绝也不放过精度损失）。
    """
    depths: list[int] = []

    # pixi：FullBox，num_channels + 每个通道的位深
    index = data.find(b"pixi")
    if index != -1 and _plausible_box(data, index):
        payload = index + 4
        if payload + 5 <= len(data):
            count = data[payload + 4]
            bits = data[payload + 5 : payload + 5 + count]
            if count and len(bits) == count and all(b in (1, 2, 4, 8, 10, 12, 16) for b in bits):
                depths.append(max(bits))

    # av1C：AV1CodecConfigurationRecord
    index = data.find(b"av1C")
    if index != -1 and _plausible_box(data, index):
        payload = index + 4
        depth = _av1c_bit_depth(data[payload : payload + 16])
        if depth is not None:
            depths.append(depth)

    # hvcC：HEVCDecoderConfigurationRecord，bitDepthLumaMinus8 在负载偏移 17
    index = data.find(b"hvcC")
    if index != -1 and _plausible_box(data, index):
        payload = index + 4
        if payload + 18 <= len(data) and data[payload] == 0x01:
            depth = data[payload + 17] + 8
            if depth in (8, 10, 12):
                depths.append(depth)

    return max(depths) if depths else None


def _mode_bit_depth(img: Image.Image) -> int:
    """按 Pillow 模式判断位深（只能反映解码之后的精度）。"""
    if img.mode in _16BIT_MODES:
        return 16
    if img.mode in _32BIT_MODES:
        return 32
    return 8


def _source_bit_depth(data: bytes, src_fmt: str) -> int | None:
    """源文件的真实位深；确证不了时返回 None（位深未知）。

    只认文件头：Pillow 会把 16 位 RGB 的 TIFF/PNG、16 位 PSD 悄悄降成 8 位，
    靠解码后的模式判断会漏掉精度丢失。
    """
    if src_fmt == "png":
        return _png_bit_depth(data)
    if src_fmt == "tiff":
        return _tiff_bit_depth(data)
    if src_fmt == "psd":
        return _psd_bit_depth(data)
    if src_fmt == "jp2":
        return _jp2_bit_depth(data)
    if src_fmt in ("heic", "heif", "avif"):
        return _isobmff_bit_depth(data)
    if src_fmt in _EIGHT_BIT_ONLY_FORMATS:
        return 8
    return None


def _register_heif() -> None:
    """注册 HEIC/HEIF 解码器（缺失时忽略）。"""
    try:
        import pillow_heif
    except ImportError:
        return
    try:
        pillow_heif.register_heif_opener()
    except Exception:  # pragma: no cover - 不同版本 API 略有差异
        pass


def _decode_frames(data: bytes, src_fmt: str) -> tuple[list[Image.Image], list[int]]:
    """把源数据解码成逐帧图片与逐帧时长。"""
    if src_fmt in ("heic", "heif"):
        _register_heif()
    try:
        img = Image.open(io.BytesIO(data))
    except Exception as exc:
        raise EngineError(f"{src_fmt} 解码失败: {exc}") from exc

    frames: list[Image.Image] = []
    durations: list[int] = []
    try:
        for frame in ImageSequence.Iterator(img):
            frames.append(frame.copy())
            durations.append(int(frame.info.get("duration", 0) or 0))
    except Exception as exc:
        raise EngineError(f"{src_fmt} 解码失败: {exc}") from exc

    if not frames:
        frames = [img.copy()]
        durations = [0]
    return frames, durations


def _to_rgba(img: Image.Image) -> Image.Image:
    """转成 RGBA，保证 alpha 与透明像素下的 RGB 都能保留。"""
    if img.mode == "RGBA":
        return img
    return img.convert("RGBA")


def _to_png_mode(img: Image.Image) -> Image.Image:
    """PNG 目标下保留原始位深与色彩模式，避免精度损失。"""
    if img.mode in _PNG_MODES:
        return img
    if img.mode == "I;16L":
        # Pillow 不支持把 I;16L 直接写成 PNG，先归一到 I;16（小端，数值不变）。
        return img.convert("I;16")
    if img.mode in _32BIT_MODES:
        raise UnsupportedFormatError(
            f"源图为 {img.mode} 模式（32 位深），无法无损保存为 PNG，已拒绝"
        )
    return _to_rgba(img)


def _flatten_white(img: Image.Image) -> Image.Image:
    """把带 alpha 的图合成到白底（Pillow 存 JPEG 不支持 alpha）。"""
    rgba = _to_rgba(img)
    background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    return Image.alpha_composite(background, rgba).convert("RGB")


def _encode_png(frames: list[Image.Image], durations: list[int]) -> bytes:
    """编码为 PNG（PNG 本身无损）。"""
    prepared = [_to_png_mode(frame) for frame in frames]
    buf = io.BytesIO()
    try:
        if len(prepared) == 1:
            prepared[0].save(buf, format="PNG")
        else:
            prepared[0].save(
                buf,
                format="PNG",
                save_all=True,
                append_images=prepared[1:],
                duration=durations,
            )
    except Exception as exc:
        raise EngineError(f"PNG 编码失败: {exc}") from exc
    return buf.getvalue()


def _encode_webp(frames: list[Image.Image], durations: list[int]) -> bytes:
    """编码为 WebP。必须 lossless=True + exact=True，否则像素会不一致。"""
    prepared = [_to_rgba(frame) for frame in frames]
    buf = io.BytesIO()
    try:
        if len(prepared) == 1:
            prepared[0].save(
                buf,
                format="WEBP",
                lossless=True,
                exact=True,
                quality=100,
                method=4,
            )
        else:
            prepared[0].save(
                buf,
                format="WEBP",
                save_all=True,
                append_images=prepared[1:],
                duration=durations,
                lossless=True,
                exact=True,
                quality=100,
                method=4,
            )
    except Exception as exc:
        raise EngineError(f"WebP 编码失败: {exc}") from exc
    return buf.getvalue()


def _encode_jpeg(frames: list[Image.Image], quality: int) -> bytes:
    """编码为 JPEG。JPEG 一定有损，且不支持 alpha。"""
    frame = _flatten_white(frames[0])
    buf = io.BytesIO()
    try:
        frame.save(buf, format="JPEG", quality=int(quality))
    except Exception as exc:
        raise EngineError(f"JPEG 编码失败: {exc}") from exc
    return buf.getvalue()


def _encode_avif(frames: list[Image.Image]) -> bytes:
    """编码为 AVIF。必须走 libavif 原生库 avifenc --lossless。"""
    exe = find_tool("avifenc")
    if exe is None:
        raise UnsupportedFormatError(
            "AVIF 真无损需要 libavif 原生库（avifenc），当前未安装。"
            "已禁用该格式，以免产出有损文件冒充无损。"
        )

    with tempfile.TemporaryDirectory() as tmp:
        src_path = Path(tmp) / "in.png"
        out_path = Path(tmp) / "out.avif"
        src_path.write_bytes(_encode_png([_to_rgba(frames[0])], [0]))
        cmd = [exe, "--lossless", str(src_path), str(out_path)]
        try:
            result = subprocess.run(cmd, capture_output=True, timeout=120, check=False)
        except subprocess.TimeoutExpired as exc:
            raise EngineError("AVIF 编码超时") from exc
        except OSError as exc:
            raise EngineError(f"AVIF 编码失败: {exc}") from exc
        if result.returncode != 0:
            detail = result.stderr.decode("utf-8", "replace")[:300]
            raise EngineError(f"AVIF 编码失败: {detail}")
        # 必须以「输出存在且非空」判定成功，不能只看退出码。
        if not out_path.is_file() or out_path.stat().st_size == 0:
            raise EngineError("AVIF 编码失败: 未产出有效文件")
        out = out_path.read_bytes()
    return out


def convert_bytes(data: bytes, src_fmt: str, target_fmt: str, quality: int = 90) -> bytes:
    """把图片字节转换成目标格式。

    无损目标（png / webp / avif）必须通过像素级一致性校验，不通过则抛错，
    绝不产出有损文件冒充无损。jpeg 目标为有损路径，跳过校验。
    """
    target = (target_fmt or "").strip().lower()
    if target not in CONVERT_TARGETS:
        raise UnsupportedFormatError(f"不支持的转换目标格式: {target_fmt}")

    if target == "avif" and find_tool("avifenc") is None:
        raise UnsupportedFormatError(
            "AVIF 真无损需要 libavif 原生库（avifenc），当前未安装。"
            "已禁用该格式，以免产出有损文件冒充无损。"
        )

    # 位深闸门（先于解码）：显式解析源文件位深，确证不了就不敢声称无损。
    depth = _source_bit_depth(data, src_fmt)
    if depth is None:
        raise UnsupportedFormatError(
            f"无法确认源图（{src_fmt}）的真实位深，无法保证无损转换，已拒绝"
        )
    if target in _EIGHT_BIT_TARGETS and depth > 8:
        if target in LOSSY_TARGETS:
            raise UnsupportedFormatError(
                f"源图为 {depth} 位深，转换到 8 位目标格式（{target}）会损失精度，已拒绝"
            )
        raise UnsupportedFormatError(
            f"源图为 {depth} 位深，无损转换到 8 位目标格式（{target}）会损失精度，已拒绝"
        )

    frames, durations = _decode_frames(data, src_fmt)

    # 解码阶段已经截断精度（例如 Pillow 把 16 位 RGB 的 TIFF/PNG 解码成 8 位）：
    # 后续无论转什么格式都不可能无损，必须显式拒绝而不是谎报「像素级无损」。
    decoded_depth = _mode_bit_depth(frames[0])
    if decoded_depth < depth:
        raise UnsupportedFormatError(
            f"源图位深为 {depth} 位，解码后只剩 {decoded_depth} 位（解码器已截断精度），"
            "无法保证无损转换，已拒绝"
        )

    if target == "png":
        produced = _encode_png(frames, durations)
    elif target == "webp":
        produced = _encode_webp(frames, durations)
    elif target == "jpeg":
        produced = _encode_jpeg(frames, quality)
    else:
        produced = _encode_avif(frames)

    if not produced:
        raise EngineError(f"{target} 转换未产出有效数据")

    if target not in LOSSY_TARGETS:
        # 跨格式转换时帧时长是元数据而不是像素：静态目标格式承载不了动画时长，
        # 不应因此判失败；但帧数必须一致。同格式转换仍严格比对时长。
        check = verify_lossless(
            data, produced, fmt=target, check_duration=(target == src_fmt)
        )
        if not check.identical:
            raise VerificationFailedError(f"{target} 转换未通过像素校验: {check.reason}")

    return produced
