"""像素一致性校验：确保输出与输入解码后逐字节相同。"""
from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image, ImageSequence

from .errors import VerificationFailedError


@dataclass(frozen=True)
class VerifyResult:
    identical: bool
    reason: str = ""
    frame_count: int = 1


def _load_frames(data: bytes) -> list[tuple[bytes, int]]:
    """把图片解码成逐帧的 (像素字节, 帧时长) 序列。"""
    img = Image.open(io.BytesIO(data))
    frames: list[tuple[bytes, int]] = []
    for frame in ImageSequence.Iterator(img):
        frames.append((frame.convert("RGBA").tobytes(), frame.info.get("duration", 0)))
    if not frames:
        frames.append((img.convert("RGBA").tobytes(), 0))
    return frames


def _coalesce(frames: list[tuple[bytes, int]]) -> list[tuple[bytes, int]]:
    """合并连续像素完全相同的帧，时长相加。

    GIF 优化器（如 gifsicle）会把连续相同的帧合并成一帧并累加时长，
    这在视觉与播放速度上完全等价。合并后再比较才不会误判为有损。
    """
    result: list[tuple[bytes, int]] = []
    for pixels, duration in frames:
        if result and result[-1][0] == pixels:
            result[-1] = (pixels, result[-1][1] + duration)
        else:
            result.append((pixels, duration))
    return result


def pixels_of(data: bytes, fmt: str | None = None) -> tuple[bytes, int]:
    """返回 (首帧像素字节, 帧数)。"""
    frames = _load_frames(data)
    return frames[0][0], len(frames)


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
        src = _load_frames(original)
    except Exception as exc:
        return VerifyResult(False, f"原始文件解码失败: {exc}", 0)
    try:
        dst = _load_frames(produced)
    except Exception as exc:
        return VerifyResult(False, f"输出文件解码失败: {exc}", 0)

    # 合并连续相同帧后再比较，使帧合并类的等价优化不被误判
    src_cmp = _coalesce(src)
    dst_cmp = _coalesce(dst)

    if len(src_cmp) != len(dst_cmp):
        return VerifyResult(
            False,
            f"有效帧数不一致: 原始 {len(src_cmp)} 帧, 输出 {len(dst_cmp)} 帧",
            len(dst_cmp),
        )

    for index, (a, b) in enumerate(zip(src_cmp, dst_cmp)):
        if len(a[0]) != len(b[0]):
            return VerifyResult(
                False,
                f"第 {index} 帧尺寸不一致",
                len(dst_cmp),
            )
        if a[0] != b[0]:
            return VerifyResult(
                False,
                f"第 {index} 帧像素不一致",
                len(dst_cmp),
            )
        if check_duration and a[1] != b[1]:
            return VerifyResult(
                False,
                f"第 {index} 帧时长不一致: 原始 {a[1]}ms, 输出 {b[1]}ms",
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