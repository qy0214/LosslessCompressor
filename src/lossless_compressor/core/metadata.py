"""元数据提取与携带：EXIF / ICC / XMP。

像素级无损不等于元数据无损：JPEG/WebP/AVIF 重编码若丢掉 EXIF，
照片方向（Orientation）会改变、ICC 丢失会让颜色看起来不同。这里统一
提取这些载荷，供各编码器原样携带。
"""
from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

# 需要保留的元数据键。Pillow 的 info 里都是原始 bytes。
METADATA_KEYS = ("exif", "icc_profile", "xmp")


def extract(img: Image.Image) -> dict[str, bytes]:
    """从已打开的图片对象提取元数据（只保留非空 bytes）。"""
    result: dict[str, bytes] = {}
    for key in METADATA_KEYS:
        value = img.info.get(key)
        if isinstance(value, (bytes, bytearray)) and value:
            result[key] = bytes(value)
    return result


def read(data: bytes) -> dict[str, bytes]:
    """从图片字节提取元数据；解码失败时返回空字典。"""
    try:
        with Image.open(io.BytesIO(data)) as img:
            return extract(img)
    except Exception:
        return {}


def lost_keys(original: dict[str, bytes], produced: dict[str, bytes]) -> list[str]:
    """返回原始有、产出缺失或变了的元数据键。"""
    return [key for key, value in original.items() if produced.get(key) != value]


def pillow_kwargs(meta: dict[str, bytes]) -> dict[str, bytes]:
    """Pillow 保存时可直接透传的元数据参数（PNG/WebP/JPEG 通用）。"""
    kwargs: dict[str, bytes] = {}
    if meta.get("exif"):
        kwargs["exif"] = meta["exif"]
    if meta.get("icc_profile"):
        kwargs["icc_profile"] = meta["icc_profile"]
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
