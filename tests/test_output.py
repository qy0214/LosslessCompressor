from pathlib import Path

import pytest

from lossless_compressor.core.output import (
    OutputMode,
    apply_output,
    plan_output,
    write_atomic,
)


def test_overwrite_mode_targets_source(tmp_path: Path):
    src = tmp_path / "a.png"
    src.write_bytes(b"x")
    target = plan_output(src, None, OutputMode.OVERWRITE)
    assert target == src


# --------------------------------------------------------------------------
# 时间戳保留：输出 mtime 沿用源文件（归档场景里 mtime 是元数据）
# --------------------------------------------------------------------------


def _with_old_mtime(path: Path) -> Path:
    """给文件设一个固定的历史 mtime，返回它。"""
    import os

    ts = (1_600_000_000, 1_600_000_000)  # 2020-09-13，固定历史时间
    os.utime(path, ts)
    return path


def test_overwrite_preserves_source_mtime(tmp_path: Path):
    src = tmp_path / "a.png"
    src.write_bytes(b"x")
    _with_old_mtime(src)
    before = src.stat().st_mtime_ns

    apply_output(src, b"new-bytes", None, OutputMode.OVERWRITE)

    assert src.read_bytes() == b"new-bytes"
    assert src.stat().st_mtime_ns == before, "覆盖后 mtime 必须保留原值"


def test_to_directory_copies_source_mtime(tmp_path: Path):
    src = tmp_path / "a.png"
    src.write_bytes(b"x")
    _with_old_mtime(src)
    before = src.stat().st_mtime_ns
    dst = tmp_path / "out"

    out = apply_output(src, b"optimized", dst, OutputMode.TO_DIRECTORY)

    assert out.read_bytes() == b"optimized"
    assert out.stat().st_mtime_ns == before, "输出文件必须继承源 mtime"
    assert src.stat().st_mtime_ns == before


def test_backup_copy_keeps_mtime_and_content(tmp_path: Path):
    src = tmp_path / "a.png"
    src.write_bytes(b"original")
    _with_old_mtime(src)
    before = src.stat().st_mtime_ns
    backup_dir = tmp_path / "bak"

    apply_output(
        src, b"new", None, OutputMode.OVERWRITE_WITH_BACKUP, backup_dir=backup_dir
    )

    backup = backup_dir / "a.png"
    assert backup.read_bytes() == b"original"
    assert backup.stat().st_mtime_ns == before, "备份副本必须保留原 mtime"
    assert src.read_bytes() == b"new"
    assert src.stat().st_mtime_ns == before


def test_directory_mode_preserves_relative_structure(tmp_path: Path):
    src = tmp_path / "sub" / "deep" / "a.png"
    src.parent.mkdir(parents=True)
    src.write_bytes(b"x")
    dst = tmp_path / "out"
    target = plan_output(src, dst, OutputMode.TO_DIRECTORY, root=tmp_path)
    assert target == dst / "sub" / "deep" / "a.png"


def test_directory_mode_without_root_flattens(tmp_path: Path):
    src = tmp_path / "sub" / "a.png"
    src.parent.mkdir(parents=True)
    src.write_bytes(b"x")
    dst = tmp_path / "out"
    target = plan_output(src, dst, OutputMode.TO_DIRECTORY)
    assert target == dst / "a.png"


def test_write_atomic_creates_file(tmp_path: Path):
    target = tmp_path / "out.bin"
    write_atomic(target, b"hello")
    assert target.read_bytes() == b"hello"
    assert not list(tmp_path.glob("*.tmp"))


def test_apply_output_overwrite_replaces_content(tmp_path: Path):
    src = tmp_path / "a.png"
    src.write_bytes(b"old")
    apply_output(src, b"new", None, OutputMode.OVERWRITE)
    assert src.read_bytes() == b"new"


def test_apply_output_backup_keeps_original(tmp_path: Path):
    src = tmp_path / "a.png"
    src.write_bytes(b"old")
    backup = tmp_path / "_backup"
    apply_output(src, b"new", None, OutputMode.OVERWRITE_WITH_BACKUP, backup)
    assert src.read_bytes() == b"new"
    assert (backup / "a.png").read_bytes() == b"old"


def test_apply_output_to_directory_keeps_source(tmp_path: Path):
    src = tmp_path / "a.png"
    src.write_bytes(b"old")
    dst = tmp_path / "out"
    result = apply_output(src, b"new", dst, OutputMode.TO_DIRECTORY)
    assert src.read_bytes() == b"old"
    assert result.read_bytes() == b"new"


def test_apply_output_to_directory_creates_nested_dirs(tmp_path: Path):
    src = tmp_path / "sub" / "deep" / "a.png"
    src.parent.mkdir(parents=True)
    src.write_bytes(b"old")
    dst = tmp_path / "out"
    result = apply_output(src, b"new", dst, OutputMode.TO_DIRECTORY, root=tmp_path)
    assert result == dst / "sub" / "deep" / "a.png"
    assert result.read_bytes() == b"new"
    assert src.read_bytes() == b"old"