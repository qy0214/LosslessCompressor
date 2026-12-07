# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""BMP / TIFF 的无损重编码。

只保留真正能安全重写的格式：
- PSD：Pillow 没有写入器，且重写会压平图层，不能声称无损；
- ICO：Pillow 只暴露最大的一帧，重写会改变 ICONDIR 里的尺寸集合。
  两者都交给「暂无无损优化路径」处理，避免悄悄丢数据。

TIFF 标签编号与语义依据 TIFF 6.0 Specification；
规范出处汇总见 docs/REFERENCES.md。
"""
from __future__ import annotations

import io

from PIL import Image, ImageSequence

from ..core.errors import EngineError
from ..core.verify import assert_lossless
from .base import Engine, EngineResult

# 各格式的输出编码参数，统一选无损压缩方式。
_SAVE_KWARGS: dict[str, dict[str, object]] = {
    "bmp": {"format": "BMP"},
    "tiff": {"format": "TIFF", "compression": "tiff_deflate"},
}

# TIFF 中属于「描述性元数据」、重编码时必须原样带走的标签。
# 不含 StripOffsets / RowsPerStrip / Compression 等结构标签：那些由编码器重建。
# 也不含 274=Orientation：Pillow 解码 TIFF 时已经把方向烘焙进像素（会转置尺寸），
# 再写回 Orientation 会让查看器二次旋转。像素本身已经保持了正确朝向。
_TIFF_METADATA_TAGS = (
    269,    # DocumentName
    270,    # ImageDescription
    271,    # Make
    272,    # Model
    282,    # XResolution
    283,    # YResolution
    296,    # ResolutionUnit
    305,    # Software
    306,    # DateTime
    315,    # Artist
    316,    # HostComputer
    33432,  # Copyright
    700,    # XMP
    33723,  # IPTC/NAA
    34675,  # ICC Profile
)


def _tiff_metadata_kwargs(src: Image.Image) -> dict[str, object]:
    """复制 TIFF 的描述性标签与 ICC；读不到标签时返回空字典。"""
    kwargs: dict[str, object] = {}
    try:
        tags = src.tag_v2
    except (AttributeError, TypeError):
        tags = {}
    tiffinfo = {tag: tags[tag] for tag in _TIFF_METADATA_TAGS if tag in tags}
    if tiffinfo:
        kwargs["tiffinfo"] = tiffinfo
    icc = src.info.get("icc_profile")
    if isinstance(icc, (bytes, bytearray)) and icc:
        kwargs["icc_profile"] = bytes(icc)
    return kwargs


def _frames_of(src: Image.Image) -> list[Image.Image]:
    """逐帧复制；多页 TIFF 不能只保存第一页。"""
    frames = [frame.copy() for frame in ImageSequence.Iterator(src)]
    return frames or [src.copy()]


def optimize_raster(data: bytes, fmt: str, level: int = 2) -> bytes:
    """对光栅格式做无损重编码。"""
    if fmt not in _SAVE_KWARGS:
        raise EngineError(f"不支持的光栅格式: {fmt}")

    try:
        src = Image.open(io.BytesIO(data))
        # 必须在 load() 之前取标签：Pillow 解码 TIFF 后会把 Orientation 等标签
        # 从 tag_v2 里移除，之后再读就永远拿不到。
        tiff_meta = _tiff_metadata_kwargs(src) if fmt == "tiff" else {}
        src.load()
        frames = _frames_of(src)
    except Exception as exc:
        raise EngineError(f"{fmt} 解析失败: {exc}") from exc

    kwargs = dict(_SAVE_KWARGS[fmt])
    kwargs.update(tiff_meta)
    buf = io.BytesIO()
    try:
        if len(frames) == 1:
            frames[0].save(buf, **kwargs)
        else:
            frames[0].save(
                buf,
                save_all=True,
                append_images=frames[1:],
                **kwargs,
            )
    except Exception as exc:
        raise EngineError(f"{fmt} 编码失败: {exc}") from exc

    out = buf.getvalue()
    if len(out) >= len(data):
        return data

    assert_lossless(data, out)
    return out


class RasterEngine(Engine):
    """BMP / TIFF 无损引擎。"""

    formats = ("bmp", "tiff")

    def optimize(self, data: bytes, fmt: str, level: int = 2) -> EngineResult:
        out = optimize_raster(data, fmt, level=level)
        return EngineResult(data=out, saved=len(data) - len(out))
