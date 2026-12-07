"""JXL 无损转换：JPEG 字节级可逆转码与位图像素级无损编码。

两条路径，校验强度不同：
- JPEG → JXL：cjxl 直接转码 JPEG 字节（jbrd 框保留原始 JPEG 数据），
  校验用 djxl 还原并与原 JPEG **逐字节**比对 —— 元数据（EXIF/ICC/XMP）
  本就是 JPEG 字节的一部分，还原一致即全部保留，比像素校验更强。
  因此该路径绝不走「解码→重编码」：那会丢掉字节级可逆性。
- 其它格式 → JXL：先经 PNG 中转（Pillow 无损保存），cjxl 编码，
  校验用 djxl 解回 PNG 再与中转 PNG 做像素级比对。EXIF/ICC 由 cjxl
  从 PNG 块自动提取（v0.13 已移除 --exif/--xmp/--icc 参数，实测往返
  EXIF Maker/Model 与 ICC 字节原样保留）。

cjxl/djxl 任一缺失时整体禁用（与 AVIF 的「禁用而非降级」哲学一致）：
绝不产出有损 JXL 冒充无损。
"""
from __future__ import annotations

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

    png_bytes 是上游的 PNG 中转产物（Pillow 无损保存的解码结果）。
    EXIF/ICC 由 cjxl 从 PNG 块自动提取（v0.13 无 --exif 等参数，实测
    往返保留），因此不显式注入。校验失败抛 VerificationFailedError。
    """
    cjxl = find_cjxl()
    djxl = find_djxl()
    if cjxl is None or djxl is None:
        raise EngineError("JXL 转换需要 cjxl 与 djxl，当前不可用")

    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in.png"
        out = Path(tmp) / "out.jxl"
        back = Path(tmp) / "back.png"
        src.write_bytes(png_bytes)

        cmd = [cjxl, *_CJXL_ARGS, str(src), str(out)]
        _run_tool(cmd, "JXL 编码")
        if not out.is_file() or out.stat().st_size == 0:
            raise EngineError("JXL 编码失败: 未产出有效文件")
        produced = out.read_bytes()

        _run_tool([djxl, str(out), str(back)], "JXL 解码校验")
        if not back.is_file() or back.stat().st_size == 0:
            raise VerificationFailedError("JXL 校验失败: 未产出解码文件")
        restored = back.read_bytes()

    # 与 PNG 中转产物像素级比对（跨格式，不比时长）。
    check = verify_lossless(png_bytes, restored, fmt="png", check_duration=False)
    if not check.identical:
        raise VerificationFailedError(f"JXL 编码未通过像素校验: {check.reason}")
    return produced
