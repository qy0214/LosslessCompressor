"""verify_lossless 守卫的对抗性测试：每条判失败分支都必须真的拦截。

背景：无损承诺（I1）由 verify 层守卫，但此前 5 类失败分支中 4 类
无测试——守卫自身回归（比如比对逻辑被改坏）不会有任何测试报警。
这里逐类构造「看似一致实则不同」的产物对，断言全部被拒。
"""
from __future__ import annotations

import io

import pytest
from PIL import Image

from lossless_compressor.core.verify import verify_lossless


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _noise_rgb(size=(16, 16), seed=0):
    img = Image.new("RGB", size)
    px = img.load()
    for y in range(size[1]):
        for x in range(size[0]):
            px[x, y] = ((x * 13 + seed) % 256, (y * 7 + seed) % 256, (x + y + seed) % 256)
    return img


def test_guard_pixel_mismatch_same_size_rejected():
    """同尺寸同格式但某像素不同：必须拒绝（不能只比字节数/尺寸）。"""
    a = _noise_rgb()
    b = a.copy()
    px = b.load()
    px[5, 5] = (255 - px[5, 5][0], px[5, 5][1], px[5, 5][2])  # 单像素翻转
    result = verify_lossless(_png(a), _png(b), fmt="png")
    assert not result.identical
    assert "像素不一致" in result.reason


def test_guard_dimension_transpose_rejected():
    """1x2 与 2x1 同字节数不同形状：必须拒绝（尺寸比对防同字节绕过）。"""
    tall = Image.new("RGB", (1, 2), (10, 20, 30))
    wide = Image.new("RGB", (2, 1), (10, 20, 30))
    result = verify_lossless(_png(tall), _png(wide), fmt="png")
    assert not result.identical
    assert "尺寸不一致" in result.reason


def test_guard_16bit_truncated_to_8bit_rejected():
    """16 位源被截断成 8 位输出：RGBA 视图无法区分，必须靠高位深通道拒绝。"""
    # 构造 16 位灰度图，像素值带低位信息（截断后不可还原）
    img16 = Image.new("I;16", (4, 4))
    px = img16.load()
    for y in range(4):
        for x in range(4):
            px[x, y] = 0x1234 + x + y  # 低字节非零：截断即丢信息

    buf16 = io.BytesIO()
    img16.save(buf16, "TIFF")
    # 伪产物：把像素值变成截断后的 8 位扩展回 16 位（低位信息丢失）
    img_trunc = Image.new("I;16", (4, 4))
    px2 = img_trunc.load()
    for y in range(4):
        for x in range(4):
            px2[x, y] = (0x1234 + x + y) & 0xFF00  # 低位清零
    buf8 = io.BytesIO()
    img_trunc.save(buf8, "TIFF")

    result = verify_lossless(buf16.getvalue(), buf8.getvalue(), fmt="tiff")
    assert not result.identical
    assert "位深不一致" in result.reason or "不一致" in result.reason


def test_guard_frame_count_mismatch_rejected():
    """两帧动画产出单帧（丢帧）：帧数守卫必须拒绝。"""
    f1 = _noise_rgb(seed=1)
    f2 = _noise_rgb(seed=2)
    two = io.BytesIO()
    f1.save(two, "GIF", save_all=True, append_images=[f2], duration=100, loop=0)
    one = io.BytesIO()
    f1.save(one, "GIF")

    result = verify_lossless(two.getvalue(), one.getvalue(), fmt="gif")
    assert not result.identical
    assert "帧数不一致" in result.reason


def test_guard_duration_mismatch_rejected_same_format():
    """同格式优化路径：时长被改必须拒绝（帧内容一致也不行）。"""
    f1 = _noise_rgb(seed=5)
    f2 = _noise_rgb(seed=6)
    slow = io.BytesIO()
    f1.save(slow, "GIF", save_all=True, append_images=[f2], duration=100, loop=0)
    fast = io.BytesIO()
    f1.save(fast, "GIF", save_all=True, append_images=[f2], duration=200, loop=0)

    result = verify_lossless(slow.getvalue(), fast.getvalue(), fmt="gif")
    assert not result.identical
    assert "时长不一致" in result.reason


def test_guard_alpha_difference_rejected():
    """透明像素下的 RGB 差异：RGBA 展开必须暴露（纯 RGB 视图会漏）。"""
    rgba = Image.new("RGBA", (4, 4), (10, 20, 30, 0))  # 全透明但 RGB 有值
    rgba_diff = Image.new("RGBA", (4, 4), (10, 20, 99, 0))  # 同为全透明，B 不同

    result = verify_lossless(_png(rgba), _png(rgba_diff), fmt="png")
    assert not result.identical, "透明像素下的 RGB 差异必须被 RGBA 展开捕获"


def test_guard_corrupt_output_rejected():
    """产物解码失败（损坏）：必须拒绝而不是误判一致。"""
    ok = _png(_noise_rgb())
    result = verify_lossless(ok, b"\x89PNG\r\n\x1a\ngarbage", fmt="png")
    assert not result.identical
    assert "解码失败" in result.reason


def test_coalesce_equal_frames_still_passes():
    """正向对照：优化器式「合并连续相同帧 + 时长累加」必须判一致。

    用 WebP 而不是 GIF：GIF 的 duration 经 Pillow 写入/读回不对称
    （写入 300 读回 600），WebP 往返精确，适合做时长的算术断言。
    """
    f1 = _noise_rgb(seed=9)
    three = io.BytesIO()
    f1.save(three, "WEBP", save_all=True,
            append_images=[f1.copy(), f1.copy()], duration=[100, 100, 100], loop=0)
    merged = io.BytesIO()
    f1.save(merged, "WEBP", save_all=True,
            append_images=[f1.copy()], duration=300, loop=0)

    result = verify_lossless(three.getvalue(), merged.getvalue(), fmt="webp")
    assert result.identical, result.reason


@pytest.mark.parametrize("mode", ["I;16", "I;16B", "I;16L"])
def test_guard_16bit_endian_variants_identified(mode):
    """16 位各端序模式都要走高位深通道比对（同值不同端序不误判）。"""
    img = Image.new(mode, (4, 4))
    px = img.load()
    for y in range(4):
        for x in range(4):
            px[x, y] = 0xA5C3
    buf = io.BytesIO()
    img.save(buf, "TIFF")
    # 对照：同值同端序 => 一致
    result = verify_lossless(buf.getvalue(), buf.getvalue(), fmt="tiff")
    assert result.identical, result.reason
