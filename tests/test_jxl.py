"""JXL 链路测试。

覆盖口径：
1. detect_format 必须认两种 JXL 魔数（raw codestream / ISOBMFF 容器）；
2. JPEG → JXL 是**字节级可逆转码**（cjxl jbrd），转换内建 djxl 还原校验，
   还原不一致直接拒绝——绝不产出不可逆的 JXL 冒充无损；
3. PNG → JXL 走 PNG 中转 + djxl 解回像素级比对，EXIF/XMP 写入容器元数据盒、ICC 由 cjxl 保留并校验；
4. 动画图 → JXL 显式拒绝（避免静默只保留第一帧）；
5. JXL 源文件没有无损优化引擎：必须报 UNSUPPORTED 且给出提示，不能失败或假装成功；
6. cjxl/djxl 缺失时目标整体禁用（与 AVIF 的「禁用而非降级」哲学一致）。
"""
from __future__ import annotations

import io
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from lossless_compressor.core.convert import available_targets, convert_bytes
from lossless_compressor.core.detect import detect_format
from lossless_compressor.core.errors import UnsupportedFormatError
from lossless_compressor.core.output import OutputMode
from lossless_compressor.core.paths import find_tool
from lossless_compressor.core.pipeline import process_file, status
from tests.fixtures import encode, make_image

requires_jxl = pytest.mark.skipif(
    find_tool("cjxl") is None or find_tool("djxl") is None,
    reason="libjxl（cjxl/djxl）不可用",
)


def _png_bytes(mode: str = "RGB", size: tuple[int, int] = (32, 32)) -> bytes:
    return encode(make_image(mode, size), "PNG")


def _jpeg_bytes(size: tuple[int, int] = (64, 48)) -> bytes:
    img = make_image("RGB", size)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=92)
    return buf.getvalue()


# --------------------------------------------------------------------------
# 魔数检测
# --------------------------------------------------------------------------


def test_detect_jxl_raw_codestream(tmp_path: Path):
    """raw codestream：FF 0A + … + 'JXL ' 标记。"""
    p = tmp_path / "a.jxl"
    p.write_bytes(b"\xff\x0a" + b"\x40\x00\x00\x00" + b"JXL " + b"\x00" * 16)
    assert detect_format(p) == "jxl"


def test_detect_jxl_isobmff_container(tmp_path: Path):
    """ISOBMFF 容器：00 00 00 0C 'JXL ' 0D 0A 87 0A。"""
    p = tmp_path / "b.jxl"
    p.write_bytes(b"\x00\x00\x00\x0cJXL \r\n\x87\n" + b"\x00" * 16)
    assert detect_format(p) == "jxl"


# --------------------------------------------------------------------------
# JPEG → JXL 字节级可逆转码
# --------------------------------------------------------------------------


@requires_jxl
def test_jpeg_to_jxl_transcode_is_reversible():
    """JPEG→JXL 必须成功且通过内建的 djxl 字节级还原校验。

    转换函数在返回前已经用 djxl 把产物还原并与输入 JPEG 逐字节比对，
    不一致会抛 VerificationFailedError；这里转换不抛错即代表可逆性成立。
    """
    data = _jpeg_bytes()
    produced = convert_bytes(data, "jpeg", "jxl")

    assert produced and len(produced) < len(data)
    # 产物魔数必须能被 detect_format 识别，否则输出命名/再导入链路会断
    probe = Path(__import__("tempfile").mkdtemp()) / "out.jxl"
    probe.write_bytes(produced)
    assert detect_format(probe) == "jxl"


def test_jpeg_to_jxl_rejects_non_reversible_transcode(monkeypatch):
    """djxl 还原字节与输入不一致时必须拒绝：守卫不能只是写着好看。"""
    from lossless_compressor.core import jxl as jxl_module
    from lossless_compressor.core.errors import VerificationFailedError

    monkeypatch.setattr(jxl_module, "find_cjxl", lambda: "cjxl")
    monkeypatch.setattr(jxl_module, "find_djxl", lambda: "djxl")

    def fake_run(cmd, timeout=None):
        # cjxl 产出伪 JXL；djxl 还原出与输入不同的字节。
        Path(cmd[-1]).write_bytes(b"JXL-FAKE" if "cjxl" in str(cmd[0]) else b"DIFFERENT")
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(jxl_module, "run_hidden", fake_run)

    with pytest.raises(VerificationFailedError):
        jxl_module.transcode_jpeg(b"ORIGINAL-JPEG-BYTES")


@requires_jxl
def test_jpeg_to_jxl_pipeline_result(tmp_path: Path):
    """pipeline 层：JPEG→JXL 的 FileResult 文案与输出扩展名。"""
    from lossless_compressor.core.output import plan_output

    src = tmp_path / "in.jpg"
    src.write_bytes(_jpeg_bytes())
    dst = tmp_path / "out"

    result = process_file(src, OutputMode.TO_DIRECTORY, dst_dir=dst, target_fmt="jxl")
    assert result.status == status.OK, result.message
    assert "无损转码" in result.message

    # 输出文件扩展名必须是 .jxl
    planned = plan_output(src, dst, OutputMode.TO_DIRECTORY, target_fmt="jxl")
    assert planned.suffix == ".jxl"
    produced = list(dst.rglob("*.jxl"))
    assert produced, "目录模式下必须产出 .jxl 文件"


# --------------------------------------------------------------------------
# PNG → JXL 像素级无损
# --------------------------------------------------------------------------


@requires_jxl
def test_png_to_jxl_pixel_lossless():
    """PNG→JXL：RGBA/RGB 都要成功（像素级校验内建）。"""
    for mode in ("RGB", "RGBA"):
        produced = convert_bytes(_png_bytes(mode), "png", "jxl")
        assert produced, mode


@requires_jxl
def test_png_to_jxl_preserves_exif_and_xmp():
    """带 EXIF/XMP 的 PNG→JXL：元数据必须真的进到容器里，不能只看转换成功。"""
    from lossless_compressor.core import metadata
    from lossless_compressor.core.jxl import read_container_metadata

    img = make_image("RGB", (48, 32))
    exif = img.getexif()
    exif[0x010F] = "TestMaker"  # Make
    xmp = b"<x:xmpmeta xmlns:x='adobe:ns:meta/'>jxl-audit</x:xmpmeta>"
    buf = io.BytesIO()
    img.save(buf, "PNG", exif=exif.tobytes())
    data = metadata.embed_png_xmp(buf.getvalue(), xmp)

    produced = convert_bytes(data, "png", "jxl")
    restored = read_container_metadata(produced)
    assert restored.get("exif") == metadata.read(data).get("exif")
    assert restored.get("xmp") == xmp


# --------------------------------------------------------------------------
# 显式拒绝路径
# --------------------------------------------------------------------------


@requires_jxl
def test_animated_gif_to_jxl_rejected(tmp_path: Path):
    """动画 GIF → JXL 必须显式拒绝，不能静默只留第一帧。"""
    frames = [make_image("RGB", (16, 16), variant=i) for i in range(2)]
    buf = io.BytesIO()
    frames[0].save(
        buf, "GIF", save_all=True, append_images=frames[1:], duration=100, loop=0
    )
    src = tmp_path / "anim.gif"
    src.write_bytes(buf.getvalue())

    result = process_file(src, OutputMode.TO_DIRECTORY, dst_dir=tmp_path / "o", target_fmt="jxl")
    assert result.status == status.FAILED
    assert "动画" in result.message


def test_jxl_source_has_no_optimization_engine(tmp_path: Path):
    """JXL 源文件的无损优化：UNSUPPORTED + 明确提示，而非失败或假装成功。"""
    # 造一个最小合法 JXL（ISOBMFF 头 + 随意内容足够走完 UNSUPPORTED 分支，
    # 该分支在引擎查找阶段就返回，不会真的解码）
    src = tmp_path / "c.jxl"
    src.write_bytes(b"\x00\x00\x00\x0cJXL \r\n\x87\n" + b"\x00" * 64)

    result = process_file(src, OutputMode.OVERWRITE)
    assert result.status == status.UNSUPPORTED
    assert "JXL" in result.message


# --------------------------------------------------------------------------
# 可用性开关
# --------------------------------------------------------------------------


def test_available_targets_include_jxl_when_tools_present(monkeypatch):
    """cjxl+djxl 都在时 available_targets 必须含 jxl。"""
    from lossless_compressor.core import convert as convert_module

    monkeypatch.setattr(
        convert_module, "find_tool", lambda name: f"C:/fake/{name}.exe"
    )
    assert "jxl" in available_targets()


def test_available_targets_exclude_jxl_without_djxl(monkeypatch):
    """djxl 缺失时必须禁用 jxl：没有 djxl 就无法证明产物无损。"""
    from lossless_compressor.core import convert as convert_module
    from lossless_compressor.core import jxl as jxl_module

    def fake_find_tool(name: str):
        return f"C:/fake/{name}.exe" if name == "cjxl" else None

    monkeypatch.setattr(convert_module, "find_tool", fake_find_tool)
    monkeypatch.setattr(jxl_module, "find_tool", fake_find_tool)
    assert "jxl" not in available_targets()


def test_convert_bytes_jxl_without_tools_raises(monkeypatch):
    """工具缺失时 convert_bytes('jxl') 必须抛 UnsupportedFormatError（禁用而非降级）。"""
    from lossless_compressor.core import convert as convert_module
    from lossless_compressor.core import jxl as jxl_module

    monkeypatch.setattr(convert_module, "find_tool", lambda name: None)
    monkeypatch.setattr(jxl_module, "find_tool", lambda name: None)
    with pytest.raises(UnsupportedFormatError):
        convert_bytes(_jpeg_bytes(), "jpeg", "jxl")
