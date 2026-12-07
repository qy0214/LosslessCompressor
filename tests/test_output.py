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


def test_backup_second_run_does_not_overwrite_first_backup(tmp_path: Path):
    """重跑「覆盖并备份」时，第一次的原始副本必须保留，不能被已优化文件顶掉。"""
    src = tmp_path / "a.png"
    src.write_bytes(b"original")
    backup = tmp_path / "_backup"

    apply_output(src, b"optimized-1", None, OutputMode.OVERWRITE_WITH_BACKUP, backup)
    src.write_bytes(b"optimized-1")  # 模拟上一轮已经覆盖过源文件
    apply_output(src, b"optimized-2", None, OutputMode.OVERWRITE_WITH_BACKUP, backup)

    assert (backup / "a.png").read_bytes() == b"original"
    assert (backup / "a-1.png").read_bytes() == b"optimized-1"
    assert src.read_bytes() == b"optimized-2"


def test_backup_does_not_duplicate_identical_content(tmp_path: Path):
    """同一份内容已经备份过时不再生成 a-1、a-2 之类的冗余副本。"""
    src = tmp_path / "a.png"
    src.write_bytes(b"original")
    backup = tmp_path / "_backup"

    apply_output(src, b"optimized-1", None, OutputMode.OVERWRITE_WITH_BACKUP, backup)
    src.write_bytes(b"original")  # 用户还原了原文件，再跑一次
    apply_output(src, b"optimized-2", None, OutputMode.OVERWRITE_WITH_BACKUP, backup)

    assert (backup / "a.png").read_bytes() == b"original"
    assert not (backup / "a-1.png").exists()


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


def test_flat_output_same_name_different_content_auto_renames(tmp_path: Path):
    """平铺输出：不同目录的同名文件内容不同，绝不能互相覆盖。"""
    a = tmp_path / "d1" / "photo.png"
    b = tmp_path / "d2" / "photo.png"
    a.parent.mkdir(parents=True)
    b.parent.mkdir(parents=True)
    a.write_bytes(b"source-a")
    b.write_bytes(b"source-b")
    dst = tmp_path / "out"

    first = apply_output(a, b"prod-a", dst, OutputMode.TO_DIRECTORY)
    second = apply_output(b, b"prod-b", dst, OutputMode.TO_DIRECTORY)

    assert first != second
    assert first.read_bytes() == b"prod-a"
    assert second.read_bytes() == b"prod-b"
    assert first.name == "photo.png"
    assert second.name == "photo-1.png"


def test_flat_output_same_name_same_content_overwrites_in_place(tmp_path: Path):
    """重跑同一文件时产物相同，直接覆盖原目标，不产生 -1 副本。"""
    src = tmp_path / "photo.png"
    src.write_bytes(b"source")
    dst = tmp_path / "out"

    first = apply_output(src, b"same", dst, OutputMode.TO_DIRECTORY)
    second = apply_output(src, b"same", dst, OutputMode.TO_DIRECTORY)

    assert first == second
    assert not (dst / "photo-1.png").exists()


def test_flat_output_concurrent_same_name_never_loses_data(tmp_path: Path):
    """并发同名产物：每个产物都必须独立存在，内容不丢。"""
    import threading

    src = tmp_path / "photo.png"
    src.write_bytes(b"source")
    dst = tmp_path / "out"
    payloads = [b"payload-%02d" % i for i in range(16)]
    results: list[Path] = []
    errors: list[BaseException] = []

    def run(payload: bytes) -> None:
        try:
            results.append(apply_output(src, payload, dst, OutputMode.TO_DIRECTORY))
        except BaseException as exc:  # noqa: BLE001 - 测试要看到任何失败
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(p,)) for p in payloads]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not errors, errors
    assert len(set(results)) == len(payloads)
    assert sorted(p.read_bytes() for p in results) == sorted(payloads)


def test_apply_output_to_directory_creates_nested_dirs(tmp_path: Path):
    src = tmp_path / "sub" / "deep" / "a.png"
    src.parent.mkdir(parents=True)
    src.write_bytes(b"old")
    dst = tmp_path / "out"
    result = apply_output(src, b"new", dst, OutputMode.TO_DIRECTORY, root=tmp_path)
    assert result == dst / "sub" / "deep" / "a.png"
    assert result.read_bytes() == b"new"
    assert src.read_bytes() == b"old"