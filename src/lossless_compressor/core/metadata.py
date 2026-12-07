# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""元数据提取与携带：EXIF / ICC / XMP。

像素级无损不等于元数据无损：JPEG/WebP/AVIF 重编码若丢掉 EXIF，
照片方向（Orientation）会改变、ICC 丢失会让颜色看起来不同。这里统一
提取这些载荷，供各编码器原样携带。

规范依据（出处汇总见 docs/REFERENCES.md）：
- PNG 3rd Edition：iTXt / eXIf / iCCP 块；
- Adobe XMP Specification：PNG 使用 ``XML:com.adobe.xmp`` iTXt 关键字；
- TIFF 6.0：XMP 标签 700、分辨率标签 282/283/296；
- ICC.1：ICC 配置文件。
"""
from __future__ import annotations

import io
import struct
import zlib
from pathlib import Path

from PIL import Image

# 需要保留的元数据键。Pillow 的 info 里都是原始 bytes。
METADATA_KEYS = ("exif", "icc_profile", "xmp")

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# Adobe 约定的 PNG XMP iTXt 关键字（Pillow 的 PNG 写器不接受 xmp= 参数）。
PNG_XMP_KEYWORD = b"XML:com.adobe.xmp"


def _tiff_xmp(img: Image.Image) -> bytes | None:
    """TIFF 的 XMP 存在标签 700，Pillow 不会放进 info。"""
    try:
        value = img.tag_v2.get(700)
    except (AttributeError, KeyError, TypeError):
        return None
    return bytes(value) if isinstance(value, (bytes, bytearray)) and value else None


def extract(img: Image.Image) -> dict[str, bytes]:
    """从已打开的图片对象提取元数据（只保留非空 bytes）。"""
    result: dict[str, bytes] = {}
    for key in METADATA_KEYS:
        value = img.info.get(key)
        if isinstance(value, (bytes, bytearray)) and value:
            result[key] = bytes(value)
    if "xmp" not in result:
        xmp = _tiff_xmp(img)
        if xmp:
            result["xmp"] = xmp
    return result


def png_xmp(data: bytes) -> bytes:
    """读取 PNG 中 iTXt 承载的 XMP；没有则返回空 bytes。"""
    if not data.startswith(_PNG_SIGNATURE):
        return b""
    offset = len(_PNG_SIGNATURE)
    while offset + 12 <= len(data):
        length = int.from_bytes(data[offset : offset + 4], "big")
        chunk_type = data[offset + 4 : offset + 8]
        payload_end = offset + 8 + length
        if payload_end + 4 > len(data):
            break
        if chunk_type == b"iTXt":
            payload = data[offset + 8 : payload_end]
            keyword, sep, rest = payload.partition(b"\x00")
            if sep and keyword == PNG_XMP_KEYWORD and len(rest) >= 2:
                compression_flag = rest[0]
                rest = rest[2:]  # flag + method
                _, sep, rest = rest.partition(b"\x00")  # language tag
                if not sep:
                    break
                _, sep, text = rest.partition(b"\x00")  # translated keyword
                if not sep:
                    break
                if compression_flag == 0:
                    return text
                try:
                    return zlib.decompress(text)
                except zlib.error:
                    return b""
        if chunk_type == b"IEND":
            break
        offset = payload_end + 4
    return b""


def embed_png_xmp(data: bytes, xmp: bytes) -> bytes:
    """把 XMP 写成 iTXt 块插到 IEND 之前（PNG 的官方 XMP 载体）。"""
    if not xmp or not data.startswith(_PNG_SIGNATURE):
        return data
    if png_xmp(data) == xmp:
        return data
    payload = (
        PNG_XMP_KEYWORD
        + b"\x00"          # 关键字结束
        + b"\x00"          # compression flag = 0（未压缩）
        + b"\x00"          # compression method
        + b"\x00"          # language tag 结束
        + b"\x00"          # translated keyword 结束
        + xmp
    )
    chunk = (
        struct.pack(">I", len(payload))
        + b"iTXt"
        + payload
        + struct.pack(">I", zlib.crc32(b"iTXt" + payload) & 0xFFFFFFFF)
    )
    offset = len(_PNG_SIGNATURE)
    while offset + 12 <= len(data):
        length = int.from_bytes(data[offset : offset + 4], "big")
        chunk_type = data[offset + 4 : offset + 8]
        if chunk_type == b"IEND":
            return data[:offset] + chunk + data[offset:]
        offset += 12 + length
    return data


def read(data: bytes) -> dict[str, bytes]:
    """从图片字节提取元数据；解码失败时返回空字典。"""
    try:
        with Image.open(io.BytesIO(data)) as img:
            result = extract(img)
    except Exception:
        return {}
    if "xmp" not in result:
        xmp = png_xmp(data)
        if xmp:
            result["xmp"] = xmp
    return result


def lost_keys(original: dict[str, bytes], produced: dict[str, bytes]) -> list[str]:
    """返回原始有、产出缺失或变了的元数据键。"""
    return [key for key, value in original.items() if produced.get(key) != value]


def pillow_kwargs(meta: dict[str, bytes], *, include_xmp: bool = True) -> dict[str, bytes]:
    """Pillow 保存时可直接透传的元数据参数。

    JPEG/WebP 支持 ``xmp=``；PNG 写器不支持，调用方需用
    :func:`embed_png_xmp` 自行写入 iTXt，故传 ``include_xmp=False``。
    """
    kwargs: dict[str, bytes] = {}
    if meta.get("exif"):
        kwargs["exif"] = meta["exif"]
    if meta.get("icc_profile"):
        kwargs["icc_profile"] = meta["icc_profile"]
    if include_xmp and meta.get("xmp"):
        kwargs["xmp"] = meta["xmp"]
    return kwargs


# avifenc 的元数据开关：把原始载荷写成临时文件再以参数传入。
_AVIF_FLAGS = (
    ("exif", "--exif"),
    ("xmp", "--xmp"),
    ("icc_profile", "--icc"),
)


def avif_encoder_args(meta: dict[str, bytes], directory: str | Path) -> list[str]:
    """生成 avifenc 的 EXIF/XMP/ICC 参数（无对应元数据时返回空列表）。"""
    args: list[str] = []
    for key, flag in _AVIF_FLAGS:
        value = meta.get(key)
        if not value:
            continue
        path = Path(directory) / f"{key}.bin"
        path.write_bytes(value)
        args += [flag, str(path)]
    return args
