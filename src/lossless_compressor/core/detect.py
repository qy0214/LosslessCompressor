# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""通过文件魔数判定图片格式。扩展名不参与判定。

各格式魔数取自对应公开规范（PNG / JPEG / GIF / BMP / TIFF / WebP /
ISO BMFF / JPEG XL 等），出处汇总见 docs/REFERENCES.md。
"""
from __future__ import annotations

from pathlib import Path

FORMAT_EXTENSIONS = {
    "png": ".png",
    "jpeg": ".jpg",
    "gif": ".gif",
    "bmp": ".bmp",
    "tiff": ".tif",
    "webp": ".webp",
    "avif": ".avif",
    "heif": ".heic",
    "heic": ".heic",
    "svg": ".svg",
    "psd": ".psd",
    "jp2": ".jp2",
    "ico": ".ico",
    "jxl": ".jxl",
}

IMAGE_FORMATS = frozenset(FORMAT_EXTENSIONS)

# ftyp 容器品牌 -> 格式名。
# 只认已知的 HEIF/AVIF 品牌：未知品牌（isom/mp42/qt 等）是视频容器，
# 绝不能兜底成 heif，否则 MP4/MOV 会被当成图片进入处理流程。
_FTYP_BRANDS = {
    b"avif": "avif",
    b"avis": "avif",
    b"heic": "heic",
    b"heix": "heic",
    b"hevc": "heic",
    b"hevx": "heic",
    b"heim": "heic",
    b"heis": "heic",
    b"hevm": "heic",
    b"hevs": "heic",
    b"mif1": "heif",
    b"mif2": "heif",
    b"msf1": "heif",
}


# BMP 的 DIB 头大小（BITMAPCOREHEADER / INFOHEADER / V4 / V5 等）。
_BMP_DIB_SIZES = frozenset({12, 40, 52, 56, 64, 108, 124})


def _looks_like_bmp(head: bytes) -> bool:
    """``BM`` 只有两个字节，纯文本也会撞上；补最小结构校验。

    合法 BMP 至少要有 26 字节头：保留字段为 0、DIB 头大小属于已知集合、
    像素偏移 >= 14，且（若文件头声明了大小）不小于像素偏移。
    """
    if len(head) < 26 or head[:2] != b"BM":
        return False
    if head[6:10] != b"\x00\x00\x00\x00":
        return False
    file_size = int.from_bytes(head[2:6], "little")
    off_bits = int.from_bytes(head[10:14], "little")
    dib_size = int.from_bytes(head[14:18], "little")
    if dib_size not in _BMP_DIB_SIZES or off_bits < 14:
        return False
    if file_size and (file_size < 26 or file_size < off_bits):
        return False
    return True


def detect_format(path: Path | str) -> str | None:
    """读取文件头判定格式。非图片或无法判定时返回 None。"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(256)
    except OSError:
        return None

    if len(head) < 12:
        return None

    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    # JPEG XL：raw codestream（FF 0A + 长度 + "JXL " 标记）或 ISOBMFF 容器
    # （00 00 00 0C "JXL " 0D 0A 87 0A）。
    if head[:12] == b"\x00\x00\x00\x0cJXL \r\n\x87\n":
        return "jxl"
    if head[:2] == b"\xff\x0a" and head[6:10] == b"JXL ":
        return "jxl"
    if head[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if _looks_like_bmp(head):
        return "bmp"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    if head[:4] == b"RIFF":
        return "webp" if head[8:12] == b"WEBP" else None
    if head[:4] == b"\x00\x00\x00\x0c" and head[4:8] == b"jP  ":
        return "jp2"
    if head[:2] == b"\xff\x4f":
        return "jp2"
    if head[:4] == b"8BPS":
        return "psd"

    # ftyp 容器：长度字段可变，必须检查 offset 4 处为 ftyp 再读品牌。
    # 必须排在 ICO 判定之前：ISOBMFF 的首盒长度字段恰好是 256 字节时，
    # 文件头 4 字节就是 00 00 01 00，与 ICONDIR 撞车。
    if head[4:8] == b"ftyp":
        # 未知品牌按「不是图片」处理（典型是 MP4/MOV 视频），不做兜底猜测。
        return _FTYP_BRANDS.get(head[8:12])

    # ICONDIR（ICO）是 00 00 01 00；CUR（光标）是 00 00 02 00。
    # ICONDIR 结构为 reserved u16=0、type u16=1/2、count u16>=1，
    # 这里额外要求 count >= 1（head[4:6] 非零），进一步降低误判面。
    if head[:4] in (b"\x00\x00\x01\x00", b"\x00\x00\x02\x00") and head[4:6] != b"\x00\x00":
        return "ico"

    stripped = head.lstrip()
    if stripped.startswith(b"<?xml") and b"<svg" in head:
        return "svg"
    if stripped.startswith(b"<svg"):
        return "svg"
    return None