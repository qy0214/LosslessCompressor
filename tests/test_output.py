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