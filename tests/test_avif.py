"""AVIF 链路测试。

覆盖两条缺陷：
1. PNG -> AVIF 跨格式转换必须成功（帧时长是元数据，不是像素）；
2. 已有 AVIF 的再优化必须走「解码 -> 临时 PNG -> avifenc --lossless」，
   绝不能把 AVIF 字节直接喂给 avifenc。
"""
from __future__ import annotations

import io
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from lossless_compressor.core import pipeline as pipeline_module
from lossless_compressor.core.convert import convert_bytes
from lossless_compressor.core.errors import EngineError
from lossless_compressor.core.output import OutputMode
from lossless_compressor.core.paths import find_tool
from lossless_compressor.core.pipeline import process_file, status
from lossless_compressor.core.verify import verify_lossless
from lossless_compressor.engines import avif as avif_module
from lossless_compressor.engines.avif import (
    is_avif_lossless_available,
    optimize_avif,
)
from tests.fixtures import encode, make_image


def _png_bytes(mode: str = "RGB", size: tuple[int, int] = (32, 32)) -> bytes:
    return encode(make_image(mode, size), "PNG")


def _alpha_png_bytes() -> bytes:
    """半透明的 RGBA 图：用于锁住「保留 alpha」的解码行为。"""
    img = Image.new("RGBA", (8, 8))
    px = img.load()
    for y in range(8):
        for x in range(8):
            px[x, y] = (200, 100, 50, 0 if x < 4 else 255)
    return encode(img, "PNG")


def _animated_gif_with_duration(duration: int) -> bytes:
    """两帧、逐帧时长相同时长的动画 GIF。"""
    frames = [make_image("RGB", (16, 16), variant=i) for i in range(2)]
    palette = frames[0].quantize(colors=256)
    indexed = [f.quantize(palette=palette, dither=Image.Dither.NONE) for f in frames]
    buf = io.BytesIO()
    indexed[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=indexed[1:],
        duration=[duration] * 2,
        loop=0,
        optimize=True,
        disposal=2,
    )
    return buf.getvalue()


requires_avifenc = pytest.mark.skipif(
    find_tool("avifenc") is None, reason="libavif 原生库（avifenc）不可用"
)


# --------------------------------------------------------------------------
# 缺陷 A：跨格式转换的二次校验口径
# --------------------------------------------------------------------------


@requires_avifenc
def test_png_to_avif_conversion_succeeds_at_pipeline_level(tmp_path: Path):
    """PNG -> AVIF 必须成功：像素级无损，且帧时长差异不得判失败。"""
    src = tmp_path / "a.png"
    src.write_bytes(_png_bytes("RGBA"))
    dst = tmp_path / "out"

    result = process_file(src, OutputMode.TO_DIRECTORY, dst_dir=dst, target_fmt="avif")

    # 转换负收益保护（实测：合成内容下 AVIF 无损常比 PNG 大）——
    # 无论走「成功写盘」还是「负收益保留原文件」，链路都必须成功；
    # 帧时长差异（这里是元数据）不得判失败，才是本测试的语义。
    assert result.status == status.OK, result.message
    assert result.message != "", result.message
    out_file = dst / "a.avif"
    if out_file.is_file():
        # 真写盘了则必须是有效 AVIF
        assert out_file.stat().st_size > 0
    else:
        # 负收益保留原文件的分支：消息必须明确说明
        assert "负收益" in result.message, result.message
    # 帧时长口径由 test_cross_format_conversion_does_not_compare_duration 锁定


@requires_avifenc
def test_cross_format_conversion_does_not_compare_duration(tmp_path: Path, monkeypatch):
    """跨格式转换的二次校验必须使用「不比帧时长」的跨格式口径。"""
    calls: list[bool] = []
    real = pipeline_module.verify_lossless

    def spy(original, produced, fmt=None, check_duration=True):
        calls.append(check_duration)
        return real(original, produced, fmt=fmt, check_duration=check_duration)

    monkeypatch.setattr(pipeline_module, "verify_lossless", spy)

    src = tmp_path / "a.png"
    src.write_bytes(_png_bytes("RGB"))
    result = process_file(
        src, OutputMode.TO_DIRECTORY, dst_dir=tmp_path / "out", target_fmt="avif"
    )

    assert result.status == status.OK, result.message
    assert calls == [False]


def test_same_format_optimization_still_compares_duration(tmp_path: Path, monkeypatch):
    """同格式优化路径仍必须严格比对帧时长（GIF 帧合并等价校验依赖它）。"""
    calls: list[bool] = []
    real = pipeline_module.verify_lossless

    def spy(original, produced, fmt=None, check_duration=True):
        calls.append(check_duration)
        return real(original, produced, fmt=fmt, check_duration=check_duration)

    monkeypatch.setattr(pipeline_module, "verify_lossless", spy)

    src = tmp_path / "a.gif"
    src.write_bytes(_animated_gif_with_duration(100))
    result = process_file(src, OutputMode.TO_DIRECTORY, dst_dir=tmp_path / "out")

    assert result.status == status.OK, result.message
    # 同格式优化：仍然严格比对帧时长。
    assert calls and all(calls)


def test_verify_lossless_default_still_rejects_duration_mismatch():
    """默认口径不变：帧时长不一致仍然判失败（保护同格式路径）。"""
    slow = _animated_gif_with_duration(100)
    fast = _animated_gif_with_duration(300)
    result = verify_lossless(slow, fast)
    assert not result.identical
    assert "时长" in result.reason


# --------------------------------------------------------------------------
# 缺陷 B：AVIF 再优化链路
# --------------------------------------------------------------------------


def test_avif_lossless_is_available():
    """avifenc 已就位，AVIF 无损路径必须可用。"""
    assert is_avif_lossless_available() is True
    assert find_tool("avifenc") is not None


@requires_avifenc
def test_optimize_avif_feeds_png_to_avifenc_not_avif(monkeypatch):
    """avifenc 是编码器：喂给它的输入必须是 PNG，不能是 AVIF。"""
    seen: list[tuple[str, bytes]] = []
    real_run = subprocess.run

    def spy(cmd, *args, **kwargs):
        # 临时目录在 optimize_avif 返回后就被清理，必须当场读取输入字节。
        source = Path(cmd[-2])
        seen.append((source.name, source.read_bytes()))
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(avif_module.subprocess, "run", spy)

    avif = convert_bytes(_png_bytes("RGBA"), "png", "avif")
    optimize_avif(avif)

    assert seen, "avifenc 必须被调用"
    for name, payload in seen:
        assert name.lower().endswith(".png"), f"avifenc 输入必须是 PNG：{name}"
        assert payload[:8] == b"\x89PNG\r\n\x1a\n", "avifenc 输入必须是 PNG 文件"


@requires_avifenc
def test_optimize_avif_on_existing_avif_keeps_pixels():
    """已有 AVIF 的再优化：不抛错，可解码，像素与原图一致。"""
    png = _png_bytes("RGBA")
    avif = convert_bytes(png, "png", "avif")

    out = optimize_avif(avif)

    # 结果必须能被 Pillow 解码。
    decoded = Image.open(io.BytesIO(out))
    decoded.load()
    assert decoded.size == (32, 32)
    # 两种合法结果都要有明确断言：产出更小的无损文件，或原样保留原文件。
    if len(out) < len(avif):
        check = verify_lossless(avif, out, fmt="avif", check_duration=False)
        assert check.identical, check.reason
    else:
        assert out == avif, "不比原文件小时必须原样返回原文件"


@requires_avifenc
def test_optimize_avif_keeps_alpha_channel():
    """带 alpha 的 AVIF 再优化后 alpha 必须保留（解码不得转 RGB）。"""
    png = _alpha_png_bytes()
    avif = convert_bytes(png, "png", "avif")

    out = optimize_avif(avif)

    check = verify_lossless(avif, out, fmt="avif", check_duration=False)
    assert check.identical, check.reason
    decoded = Image.open(io.BytesIO(out)).convert("RGBA")
    assert decoded.getpixel((0, 0)) == (200, 100, 50, 0)


@requires_avifenc
def test_pipeline_avif_optimization_no_longer_fails(tmp_path: Path):
    """AVIF 优化路径：不得再报「Unsupported file format AVIF for input file」。"""
    avif = convert_bytes(_png_bytes("RGBA"), "png", "avif")
    src = tmp_path / "a.avif"
    src.write_bytes(avif)

    result = process_file(src, OutputMode.TO_DIRECTORY, dst_dir=tmp_path / "out")

    assert result.status == status.OK, result.message
    assert "Unsupported file format" not in result.message
    # 原文件保持不变（无压缩空间时不该重写）。
    assert src.read_bytes() == avif


@requires_avifenc
def test_optimize_avif_at_high_level_uses_valid_speed_flag():
    """level>=4 走 --speed 加速分支：avifenc 的 --speed 必须带取值，否则直接报错。"""
    avif = convert_bytes(_png_bytes("RGB"), "png", "avif")

    out = optimize_avif(avif, level=4)

    check = verify_lossless(avif, out, fmt="avif", check_duration=False)
    assert check.identical, check.reason


@requires_avifenc
def test_optimize_avif_rejects_high_bit_depth_source(tmp_path: Path):
    """10 位 AVIF 重编码成 8 位会丢精度：必须显式拒绝，不许静默降级。"""
    exe = find_tool("avifenc")
    src_png = tmp_path / "g.png"
    img = Image.new("L", (4, 1))
    for index, value in enumerate([10, 120, 200, 250]):
        img.putpixel((index, 0), value)
    img.save(src_png, format="PNG")

    deep = tmp_path / "deep.avif"
    result = subprocess.run(
        [exe, "--lossless", "--depth", "10", str(src_png), str(deep)],
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")[:200]

    with pytest.raises(EngineError) as excinfo:
        optimize_avif(deep.read_bytes())

    assert "位深" in str(excinfo.value)


@requires_avifenc
def test_avif_output_has_avif_magic(tmp_path: Path):
    """格式判定只认魔数：产出的文件必须真的是 AVIF 容器。"""
    # 直接用 convert_bytes 拿产物（绕过 pipeline 的负收益落盘闸门）：
    # 本测试的语义是「AVIF 产物魔数可识别」，与是否落盘无关
    data = convert_bytes(_png_bytes("RGB"), "png", "avif")
    assert data[4:8] == b"ftyp"
    assert data[8:12] in (b"avif", b"avis")
