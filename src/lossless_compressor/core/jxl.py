# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""JXL 无损转换：JPEG 字节级可逆转码与位图像素级无损编码。

两条路径，校验强度不同：
- JPEG → JXL：cjxl 直接转码 JPEG 字节（jbrd 框保留原始 JPEG 数据），
  校验用 djxl 还原并与原 JPEG **逐字节**比对 —— 元数据（EXIF/ICC/XMP）
  本就是 JPEG 字节的一部分，还原一致即全部保留，比像素校验更强。
  因此该路径绝不走「解码→重编码」：那会丢掉字节级可逆性。
- 其它格式 → JXL：先经 PNG 中转（Pillow 无损保存 + XMP iTXt），cjxl 编码，
  校验用 djxl 解回 PNG 再与中转 PNG 做像素级与元数据比对。cjxl 0.13 不会
  从 PNG 搬运 EXIF/XMP，因此输出使用容器模式，由本模块把二者写入标准
  ``Exif`` / ``xml `` 盒；ICC 由 cjxl 保留并通过 djxl --icc_out 回读校验。

JXL 容器盒格式依据 ISO/IEC 18181-2；规范出处汇总见 docs/REFERENCES.md。
cjxl/djxl 任一缺失时整体禁用（与 AVIF 的「禁用而非降级」哲学一致）：
绝不产出有损 JXL 冒充无损。
"""
from __future__ import annotations

import struct
import subprocess
import tempfile
from pathlib import Path

from ..core.errors import EngineError, VerificationFailedError
from . import metadata
from .paths import find_tool, run_hidden
from .verify import verify_lossless

# effort 7 是收益/耗时平衡点：实测 effort 10 只多省约 1 个百分点但慢 9 倍
# （20 张存量样本：14.81% @ 2.1MB/s vs 15.78% @ 0.2MB/s）。
_CJXL_ARGS = ("-d", "0", "-e", "7")

_TIMEOUT = 300

_EXIF_PREFIX = b"Exif\x00\x00"


def _tiff_payload(exif: bytes) -> bytes:
    """Exif 盒里存的是 TIFF 头，不含 JPEG 的 ``Exif\\0\\0`` 前缀。"""
    return exif[len(_EXIF_PREFIX):] if exif.startswith(_EXIF_PREFIX) else exif


def _iter_boxes(data: bytes):
    """遍历 JXL 容器的顶层盒，产出 (类型, 负载)；不是容器时返回空。"""
    offset = 0
    while offset + 8 <= len(data):
        length = int.from_bytes(data[offset : offset + 4], "big")
        box_type = data[offset + 4 : offset + 8]
        if length < 8 or offset + length > len(data):
            return
        yield box_type, data[offset + 8 : offset + length]
        offset += length


def read_container_metadata(data: bytes) -> dict[str, bytes]:
    """读取 JXL 容器里的 EXIF/XMP 盒（返回口径与 metadata.read 一致）。"""
    result: dict[str, bytes] = {}
    for box_type, payload in _iter_boxes(data):
        if box_type == b"Exif" and len(payload) >= 4:
            header_offset = int.from_bytes(payload[:4], "big")
            tiff = payload[4 + header_offset :]
            if tiff:
                result["exif"] = _EXIF_PREFIX + tiff
        elif box_type == b"xml " and payload:
            result["xmp"] = payload
    return result


def _make_box(box_type: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload) + 8) + box_type + payload


def _inject_metadata_boxes(data: bytes, boxes: list[bytes]) -> bytes:
    """去掉同名旧盒后，把元数据盒插到 ftyp 之后（容器模式）。"""
    if not boxes:
        return data
    types = {box[4:8] for box in boxes}
    segments: list[bytes] = []
    offset = 0
    while offset + 8 <= len(data):
        length = int.from_bytes(data[offset : offset + 4], "big")
        if length < 8 or offset + length > len(data):
            break
        box_type = data[offset + 4 : offset + 8]
        if box_type not in types:
            segments.append(data[offset : offset + length])
        offset += length
    if offset < len(data):
        segments.append(data[offset:])
    ftyp_index = next(
        (i for i, segment in enumerate(segments) if segment[4:8] == b"ftyp"),
        None,
    )
    if ftyp_index is None:
        return b"".join(boxes) + b"".join(segments)
    return (
        b"".join(segments[: ftyp_index + 1])
        + b"".join(boxes)
        + b"".join(segments[ftyp_index + 1 :])
    )


def find_cjxl() -> str | None:
    """定位 cjxl 可执行文件。"""
    return find_tool("cjxl")


def find_djxl() -> str | None:
    """定位 djxl 可执行文件。"""
    return find_tool("djxl")


def is_jxl_available() -> bool:
    """JXL 转换可用性：编码与校验工具必须同时存在。

    校验是硬依赖：没有 djxl 就无法证明产物无损，宁可禁用也不盲信编码器。
    """
    return find_cjxl() is not None and find_djxl() is not None


def _run_tool(cmd: list[str], what: str) -> None:
    """执行外部工具；非 0 退出码或超时都抛 EngineError。"""
    try:
        result = run_hidden(cmd, timeout=_TIMEOUT)
    except subprocess.TimeoutExpired as exc:
        raise EngineError(f"{what} 超时") from exc
    except OSError as exc:
        raise EngineError(f"{what} 失败: {exc}") from exc
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace")[:300]
        raise EngineError(f"{what} 失败: {detail}")


def transcode_jpeg(data: bytes) -> bytes:
    """JPEG → JXL 无损转码：保留 jbrd，djxl 可逐字节还原原始 JPEG。

    校验就是还原比对：还原结果与输入 JPEG 逐字节一致才返回产物，
    否则抛 VerificationFailedError（绝不产出不可逆的 JXL）。
    """
    cjxl = find_cjxl()
    djxl = find_djxl()
    if cjxl is None or djxl is None:
        raise EngineError("JXL 转换需要 cjxl 与 djxl，当前不可用")

    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in.jpg"
        out = Path(tmp) / "out.jxl"
        back = Path(tmp) / "back.jpg"
        src.write_bytes(data)

        # JPEG 输入：cjxl 自动启用无损 JPEG 转码并保留 jbrd/元数据，
        # 不需要显式注入 EXIF/ICC（它们本就是 JPEG 字节的一部分）。
        _run_tool(
            [cjxl, *_CJXL_ARGS, str(src), str(out)],
            "JXL 编码（JPEG 转码）",
        )
        if not out.is_file() or out.stat().st_size == 0:
            raise EngineError("JXL 编码失败: 未产出有效文件")
        produced = out.read_bytes()

        # 决定性校验：djxl 还原必须与原 JPEG 逐字节一致。
        _run_tool([djxl, str(out), str(back)], "JXL 还原校验")
        if not back.is_file() or back.stat().st_size == 0:
            raise VerificationFailedError("JXL 还原校验失败: 未产出还原文件")
        restored = back.read_bytes()
        if restored != data:
            raise VerificationFailedError(
                "JXL 转码未通过字节级还原校验（产物不可逆），已拒绝"
            )
    return produced


def encode_png(png_bytes: bytes) -> bytes:
    """把 PNG 字节无损编码为 JXL，djxl 解回后像素级比对校验。

    png_bytes 是上游的 PNG 中转产物（Pillow 无损保存的解码结果，含 EXIF/ICC，
    XMP 由 ``metadata.embed_png_xmp`` 写成 iTXt）。cjxl 0.13 不会从 PNG 搬运
    EXIF/XMP，因此输出用容器模式，由本函数把二者注入标准 Exif/xml 盒；
    ICC 由 cjxl 从 PNG 保留。像素或元数据任一项对不上都抛 VerificationFailedError。
    """
    cjxl = find_cjxl()
    djxl = find_djxl()
    if cjxl is None or djxl is None:
        raise EngineError("JXL 转换需要 cjxl 与 djxl，当前不可用")

    src_meta = metadata.read(png_bytes)

    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in.png"
        out = Path(tmp) / "out.jxl"
        back = Path(tmp) / "back.png"
        icc_out = Path(tmp) / "out.icc"
        src.write_bytes(png_bytes)

        # 必须用容器模式：EXIF/XMP 是容器级元数据盒，raw codestream 没有位置放。
        # compress_boxes=0 让我们能直接解析注入的盒做往返校验。
        cmd = [
            cjxl, *_CJXL_ARGS,
            "--container=1", "--compress_boxes=0",
            str(src), str(out),
        ]
        _run_tool(cmd, "JXL 编码")
        if not out.is_file() or out.stat().st_size == 0:
            raise EngineError("JXL 编码失败: 未产出有效文件")

        # cjxl 0.13 不会从 PNG 搬运 EXIF/XMP（实测直接丢弃），由我们注入标准盒。
        boxes: list[bytes] = []
        exif = src_meta.get("exif")
        if exif:
            boxes.append(_make_box(b"Exif", b"\x00\x00\x00\x00" + _tiff_payload(exif)))
        xmp = src_meta.get("xmp")
        if xmp:
            boxes.append(_make_box(b"xml ", xmp))
        produced = _inject_metadata_boxes(out.read_bytes(), boxes)
        out.write_bytes(produced)

        _run_tool(
            [djxl, str(out), str(back), f"--icc_out={icc_out}"],
            "JXL 解码校验",
        )
        if not back.is_file() or back.stat().st_size == 0:
            raise VerificationFailedError("JXL 校验失败: 未产出解码文件")
        restored = back.read_bytes()
        restored_icc = icc_out.read_bytes() if icc_out.is_file() else b""

    # 与 PNG 中转产物像素级比对（跨格式，不比时长）。
    check = verify_lossless(png_bytes, restored, fmt="png", check_duration=False)
    if not check.identical:
        raise VerificationFailedError(f"JXL 编码未通过像素校验: {check.reason}")

    # 元数据同样必须经得起往返：EXIF/ICC/XMP 丢了就不是「无损」。
    container_meta = read_container_metadata(produced)
    lost: list[str] = []
    for key in ("exif", "xmp"):
        if src_meta.get(key) and container_meta.get(key) != src_meta[key]:
            lost.append(key)
    if src_meta.get("icc_profile") and restored_icc != src_meta["icc_profile"]:
        lost.append("icc_profile")
    if lost:
        raise VerificationFailedError(
            f"JXL 编码未通过元数据校验，往返丢失: {', '.join(lost)}"
        )
    return produced
