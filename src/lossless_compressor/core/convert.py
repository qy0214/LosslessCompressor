"""格式转换内核：解码 -> 按目标格式重新编码。

无损口径：目标为 png / webp / avif 时，转换结果必须与原图解码后逐字节一致，
否则拒绝产出（抛 VerificationFailedError）。jpeg 目标本身有损，跳过像素校验。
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

# Pillow 能直接写入 PNG 的模式；P 模式另作处理（调色板 + 透明度不 round-trip 安全）。
_PNG_MODES = ("1", "L", "LA", "RGB", "RGBA", "I;16")


def _find_avifenc() -> str | None:
    """在 vendor 目录与 PATH 中查找 avifenc。"""
    return find_tool("avifenc")


def avif_available() -> bool:
    """libavif 原生库（avifenc）是否可用。"""
    return _find_avifenc() is not None


def available_targets() -> list[str]:
    """当前可用的转换目标。AVIF 仅在 libavif 原生库可用时包含。"""
    targets: list[str] = []
    for name in CONVERT_TARGETS:
        if name == "avif" and not avif_available():
            continue
        targets.append(name)
    return targets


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
    """PNG 目标下保留原始色彩模式（P 模式转 RGBA，避免调色板/透明度丢失）。"""
    if img.mode in _PNG_MODES:
        return img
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
    exe = _find_avifenc()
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

    if target == "avif" and not avif_available():
        raise UnsupportedFormatError(
            "AVIF 真无损需要 libavif 原生库（avifenc），当前未安装。"
            "已禁用该格式，以免产出有损文件冒充无损。"
        )

    frames, durations = _decode_frames(data, src_fmt)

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
        check = verify_lossless(data, produced, fmt=target)
        if not check.identical:
            raise VerificationFailedError(f"{target} 转换未通过像素校验: {check.reason}")

    return produced
