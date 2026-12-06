"""格式转换内核：解码 -> 按目标格式重新编码。

无损口径：目标为 png / webp / avif 时，转换结果必须与原图解码后逐字节一致，
否则拒绝产出（抛 VerificationFailedError）。jpeg 目标本身有损，跳过像素校验。

位深口径：8 位目标格式（webp / avif / jpeg）无法承载 16 位及以上的源图，
必须显式拒绝，绝不允许静默饱和截断后仍报告「像素级无损」。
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


def _png_bit_depth(data: bytes) -> int | None:
    """从 PNG 的 IHDR 读取位深（权威来源，不依赖 Pillow 的解码行为）。"""
    if len(data) < 26 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    depth = data[24]
    return depth if depth in (1, 2, 4, 8, 16) else None


def _mode_bit_depth(img: Image.Image) -> int:
    """按 Pillow 模式判断位深。"""
    if img.mode in _16BIT_MODES:
        return 16
    if img.mode in _32BIT_MODES:
        return 32
    return 8


def _source_bit_depth(data: bytes, img: Image.Image, src_fmt: str) -> int:
    """源图位深。

    PNG 以 IHDR 中的位深为准（16 位 RGB 会被 Pillow 解码成 8 位，
    只有读原始头才能发现精度已经被截断），其余格式按 Pillow 模式判断。
    """
    if src_fmt == "png":
        depth = _png_bit_depth(data)
        if depth is not None:
            return depth
    return _mode_bit_depth(img)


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

    frames, durations = _decode_frames(data, src_fmt)

    # 显式位深检查：8 位目标格式装不下 16 位及以上的源图，必须显式拒绝，
    # 不能依赖 Pillow 的 convert 行为（会把 16 位静默饱和成 8 位）。
    depth = _source_bit_depth(data, frames[0], src_fmt)
    decoded_depth = _mode_bit_depth(frames[0])
    if decoded_depth < depth:
        # 解码阶段已经截断了精度（例如 Pillow 把 16 位 RGB PNG 解码成 8 位 RGB），
        # 后续无论转什么格式都不可能无损，必须显式拒绝而不是谎报「像素级无损」。
        raise UnsupportedFormatError(
            f"源图位深为 {depth} 位，解码后只剩 {decoded_depth} 位（解码器已截断精度），"
            "无法保证无损转换，已拒绝"
        )
    if target in _EIGHT_BIT_TARGETS and depth > 8:
        if target in LOSSY_TARGETS:
            raise UnsupportedFormatError(
                f"源图为 {depth} 位深，转换到 8 位目标格式（{target}）会损失精度，已拒绝"
            )
        raise UnsupportedFormatError(
            f"源图为 {depth} 位深，无损转换到 8 位目标格式（{target}）会损失精度，已拒绝"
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
