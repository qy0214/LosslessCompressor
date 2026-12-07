# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""像素一致性校验：确保输出与输入解码后逐字节相同。

比对分两层：
- 8 位视图：统一转成 RGBA 逐字节比较，覆盖 alpha 与透明像素下的 RGB；
- 高位深视图：源/输出任一侧是 16/32 位模式时，额外比较原始通道字节，
  防止「16 位被截断成 8 位」仍被判定为一致。
尺寸也必须一致：只比较像素字节长度会漏掉 1x2 与 2x1 这种同字节数的差异。
"""
from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image, ImageSequence

from .errors import VerificationFailedError

_16BIT_MODES = ("I;16", "I;16B", "I;16L", "I;16N")
_32BIT_MODES = ("I", "F")


@dataclass(frozen=True)
class VerifyResult:
    identical: bool
    reason: str = ""
    frame_count: int = 1


@dataclass(frozen=True)
class _Frame:
    size: tuple[int, int]
    pixels: bytes
    duration: int
    raw: tuple[str, bytes] | None

    def same_image(self, other: "_Frame") -> bool:
        return (
            self.size == other.size
            and self.pixels == other.pixels
            and self.raw == other.raw
        )


def _register_heif_opener() -> None:
    """注册 HEIC/HEIF 解码器（缺失时忽略，交给 Pillow 原生能力）。"""
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
    except Exception:
        pass


def _raw_channels(frame: Image.Image) -> tuple[str, bytes] | None:
    """高位深图的原始通道字节；8 位图返回 None。"""
    if frame.mode in _16BIT_MODES:
        # 归一到大端/小端都能表示的 I;16，避免同值不同端序被误判
        return ("16", frame.convert("I;16").tobytes())
    if frame.mode in _32BIT_MODES:
        return (frame.mode, frame.tobytes())
    return None


def _frame_of(frame: Image.Image, mode: str = "RGBA") -> _Frame:
    try:
        duration = int(frame.info.get("duration", 0) or 0)
    except (TypeError, ValueError):
        duration = 0
    return _Frame(
        size=frame.size,
        pixels=frame.convert(mode).tobytes(),
        duration=duration,
        raw=_raw_channels(frame),
    )


def _load_frames(data: bytes, mode: str = "RGBA") -> list[_Frame]:
    """把图片解码成逐帧的尺寸 / 像素 / 原始高位深字节 / 时长。

    mode 默认 ``RGBA``：统一带 alpha 比较，覆盖透明像素下的 RGB。
    JPEG 没有 alpha，调用方可传 ``RGB`` 走快路径，避免 24MP 图多做一次
    RGBA 转换与 4/3 倍的字节比较。
    """
    _register_heif_opener()
    img = Image.open(io.BytesIO(data))
    frames: list[_Frame] = []
    for frame in ImageSequence.Iterator(img):
        frames.append(_frame_of(frame, mode))
    if not frames:
        frames.append(_frame_of(img, mode))
    return frames


def _coalesce(frames: list[_Frame]) -> list[_Frame]:
    """合并连续像素完全相同的帧，时长相加。

    GIF 优化器（如 gifsicle）会把连续相同的帧合并成一帧并累加时长，
    这在视觉与播放速度上完全等价。合并后再比较才不会误判为有损。
    """
    result: list[_Frame] = []
    for frame in frames:
        if result and result[-1].same_image(frame):
            previous = result[-1]
            result[-1] = _Frame(
                size=previous.size,
                pixels=previous.pixels,
                duration=previous.duration + frame.duration,
                raw=previous.raw,
            )
        else:
            result.append(frame)
    return result


def pixels_of(data: bytes, fmt: str | None = None) -> tuple[bytes, int]:
    """返回 (首帧 RGBA 像素字节, 帧数)。"""
    frames = _load_frames(data)
    return frames[0].pixels, len(frames)


def frame_count(data: bytes) -> int:
    """解码后的帧数；解码失败时返回 0。"""
    try:
        return len(_load_frames(data))
    except Exception:
        return 0


def _pixel_mode(fmt: str | None) -> str:
    """按格式选择比较用的像素模式。

    JPEG 没有 alpha 通道，统一转 RGBA 只是白白多做一次转换和多比较 1/3 字节。
    其他格式（含 fmt 未知）仍用 RGBA，保留透明像素下的 RGB 比较。
    """
    return "RGB" if fmt == "jpeg" else "RGBA"


def verify_lossless(
    original: bytes,
    produced: bytes,
    fmt: str | None = None,
    check_duration: bool = True,
) -> VerifyResult:
    """比对原始与产出的像素。

    check_duration=True（默认）时同时比对逐帧时长，用于同格式优化路径。
    跨格式转换时帧时长属于元数据而非像素（静态目标格式承载不了动画时长），
    可以传 check_duration=False 跳过时长比对，但帧数仍然必须一致。
    """
    try:
        src = _load_frames(original, _pixel_mode(fmt))
    except Exception as exc:
        return VerifyResult(False, f"原始文件解码失败: {exc}", 0)
    try:
        dst = _load_frames(produced, _pixel_mode(fmt))
    except Exception as exc:
        return VerifyResult(False, f"输出文件解码失败: {exc}", 0)

    src_cmp = _coalesce(src)
    dst_cmp = _coalesce(dst)

    if len(src_cmp) != len(dst_cmp):
        return VerifyResult(
            False,
            f"有效帧数不一致: 原始 {len(src_cmp)} 帧, 输出 {len(dst_cmp)} 帧",
            len(dst_cmp),
        )

    for index, (a, b) in enumerate(zip(src_cmp, dst_cmp)):
        if a.size != b.size:
            return VerifyResult(
                False,
                f"第 {index} 帧尺寸不一致: 原始 {a.size}, 输出 {b.size}",
                len(dst_cmp),
            )
        if (a.raw is None) != (b.raw is None):
            return VerifyResult(
                False,
                f"第 {index} 帧位深不一致（原始 {a.raw[0] if a.raw else '8'} 位，"
                f"输出 {b.raw[0] if b.raw else '8'} 位）",
                len(dst_cmp),
            )
        if a.pixels != b.pixels:
            return VerifyResult(
                False,
                f"第 {index} 帧像素不一致",
                len(dst_cmp),
            )
        if a.raw is not None and b.raw is not None and a.raw != b.raw:
            return VerifyResult(
                False,
                f"第 {index} 帧高位深像素不一致",
                len(dst_cmp),
            )
        if check_duration and a.duration != b.duration:
            return VerifyResult(
                False,
                f"第 {index} 帧时长不一致: 原始 {a.duration}ms, 输出 {b.duration}ms",
                len(dst_cmp),
            )

    return VerifyResult(True, "", len(dst_cmp))


def assert_lossless(
    original: bytes,
    produced: bytes,
    fmt: str | None = None,
    check_duration: bool = True,
) -> VerifyResult:
    """校验失败时抛异常，便于引擎内部快速失败。"""
    result = verify_lossless(original, produced, fmt, check_duration)
    if not result.identical:
        raise VerificationFailedError(result.reason)
    return result
