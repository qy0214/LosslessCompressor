"""JPEG 大批量优化（P0）的回归测试。

对应 docs/OPTIMIZATION_PLAN.md 的 P0-1 ~ P0-4：
- mozjpeg 候选必须复制 EXIF/ICC/XMP；
- 每个文件只做一次逐像素校验；
- mozjpeg 不可用时回退 jpegtran；
- 流水线不再重复校验引擎已校验的 JPEG；
- JPEG 校验走 RGB 快路径。
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image

from lossless_compressor.core import metadata
from lossless_compressor.core import pipeline as pipeline_module
from lossless_compressor.core import verify as verify_module
from lossless_compressor.core.output import OutputMode
from lossless_compressor.core.pipeline import process_file, status
from lossless_compressor.core.verify import verify_lossless
from lossless_compressor.engines import jpeg as jpeg_engine
from lossless_compressor.engines.jpeg import find_jpegtran
from lossless_compressor.engines.jpeg import optimize_jpeg
from tests.fixtures import encode, make_image

import pytest


def _compressible_jpeg() -> bytes:
    """确定性、可被 Huffman 优化压缩的 JPEG。"""
    return encode(make_image("RGB", (128, 128)), "JPEG", quality=95)


def _jpeg_with_orientation(orientation: int = 6) -> bytes:
    exif = Image.Exif()
    exif[274] = orientation
    exif[0x010F] = "LosslessCompressor Test"
    return encode(
        make_image("RGB", (128, 128)), "JPEG", quality=95, exif=exif.tobytes()
    )


def test_mozjpeg_candidate_keeps_exif():
    """P0-1：mozjpeg 必须用 COPY_MARKERS.ALL，否则 EXIF 会被剥掉。"""
    src = _jpeg_with_orientation()
    out = jpeg_engine._optimize_with_mozjpeg(src)

    assert out is not None
    original_meta = metadata.read(src)
    assert original_meta.get("exif")
    assert metadata.read(out).get("exif") == original_meta.get("exif")


def test_optimize_jpeg_verifies_only_once(monkeypatch):
    """P0-2：选中候选后只校验一次，不再对每个候选分别校验。"""
    src = _compressible_jpeg()
    calls: list[str | None] = []
    real = jpeg_engine.assert_lossless

    def spy(original, produced, fmt=None, *args, **kwargs):
        calls.append(fmt)
        return real(original, produced, fmt, *args, **kwargs)

    monkeypatch.setattr(jpeg_engine, "assert_lossless", spy)

    out = optimize_jpeg(src)

    assert len(calls) == 1, calls
    assert calls[0] == "jpeg"
    assert verify_lossless(src, out, fmt="jpeg").identical is True


def test_optimize_jpeg_falls_back_to_jpegtran(monkeypatch):
    """P0-3：mozjpeg 不可用时仍必须走 jpegtran，且结果无损。"""
    if find_jpegtran() is None:
        pytest.skip("本机没有 jpegtran，无法验证回退路径")

    src = _compressible_jpeg()
    monkeypatch.setattr(jpeg_engine, "_optimize_with_mozjpeg", lambda data: None)

    out = optimize_jpeg(src)

    assert len(out) < len(src)
    assert verify_lossless(src, out).identical is True


def test_pipeline_does_not_reverify_verified_jpeg(tmp_path: Path, monkeypatch):
    """P0-2：引擎已校验时，流水线不得再跑一次逐像素校验。"""
    src = tmp_path / "a.jpg"
    src.write_bytes(_compressible_jpeg())

    calls: list[object] = []
    real = pipeline_module.verify_lossless

    def spy(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(pipeline_module, "verify_lossless", spy)

    result = process_file(src, OutputMode.TO_DIRECTORY, dst_dir=tmp_path / "out")

    assert result.status == status.OK, result.message
    assert calls == []


def test_jpeg_verify_frames_use_rgb_bytes():
    """P0-4：JPEG 无 alpha，校验应使用 RGB 快路径而不是 RGBA。"""
    data = encode(make_image("RGB", (8, 6)), "JPEG")

    frames = verify_module._load_frames(data, mode="RGB")

    assert len(frames[0].pixels) == 8 * 6 * 3


def test_jpeg_verify_fast_path_still_detects_pixel_difference():
    """快路径不能放松判定：不同像素必须判为不一致。"""
    a = encode(make_image("RGB", (32, 32), variant=0), "JPEG")
    b = encode(make_image("RGB", (32, 32), variant=1), "JPEG")

    assert verify_lossless(a, a, fmt="jpeg").identical is True
    assert verify_lossless(a, b, fmt="jpeg").identical is False
