"""已处理账本：记账、跳过语义与断点续跑的回归测试。

关键语义：
- 覆盖类模式：当前内容 = 账本产物哈希 => 跳过；
- 输出到目录模式：还必须目标产物存在且内容一致 => 才能跳过；
- 同内容重复文件（不同路径）在目录模式下必须各自产出，不能因内容命中而漏产；
- 换配置（档位/目标格式/质量/输出目录）不跳过；文件内容变化不跳过。
"""
import json
from pathlib import Path

import pytest
from PIL import Image

from lossless_compressor.core.ledger import (
    ProcessedLedger,
    config_fp,
    sha256_bytes,
    sha256_file,
    should_skip,
)
from lossless_compressor.core.output import OutputMode
from lossless_compressor.core.pipeline import process_file, status


def _jpeg(tmp_path: Path, name: str = "a.jpg", size: int = 320) -> Path:
    """生成一张有噪声的 JPEG（纯色压不出空间，会走到「无压缩空间」分支）。"""
    img = Image.new("RGB", (size, size))
    px = img.load()
    for x in range(0, size, 4):
        for y in range(0, size, 4):
            px[x, y] = ((x * 7) % 256, (y * 13) % 256, ((x + y) * 3) % 256)
    p = tmp_path / name
    img.save(p, "JPEG", quality=92)
    return p


def _png(tmp_path: Path, name: str = "a.png") -> Path:
    img = Image.new("RGB", (160, 160), (30, 120, 200))
    for x in range(0, 160, 6):
        for y in range(0, 160, 6):
            img.putpixel((x, y), ((x * 3) % 256, y, 90))
    p = tmp_path / name
    img.save(p, "PNG", compress_level=1)
    return p


# ---------------------------------------------------------------------------
# 基础：哈希与指纹
# ---------------------------------------------------------------------------

def test_sha256_file_matches_bytes(tmp_path: Path):
    p = tmp_path / "f.bin"
    p.write_bytes(b"hello world" * 1000)
    assert sha256_file(p) == sha256_bytes(p.read_bytes())


def test_config_fp_changes_with_every_relevant_param(tmp_path: Path):
    base = config_fp(OutputMode.OVERWRITE, 2, None, 90)
    assert config_fp(OutputMode.OVERWRITE, 2, None, 90) == base
    assert config_fp(OutputMode.OVERWRITE, 3, None, 90) != base          # 档位
    assert config_fp(OutputMode.OVERWRITE, 2, "png", 90) != base         # 目标格式
    assert config_fp(OutputMode.OVERWRITE, 2, None, 85) != base          # 质量
    assert config_fp(OutputMode.OVERWRITE_WITH_BACKUP, 2, None, 90) != base  # 模式
    d1 = config_fp(OutputMode.TO_DIRECTORY, 2, None, 90, tmp_path / "out1")
    d2 = config_fp(OutputMode.TO_DIRECTORY, 2, None, 90, tmp_path / "out2")
    assert d1 != d2                                                       # 输出目录
    # Windows 路径大小写/分隔符归一化
    assert config_fp(OutputMode.TO_DIRECTORY, 2, None, 90, str(tmp_path).upper()) == \
        config_fp(OutputMode.TO_DIRECTORY, 2, None, 90, str(tmp_path))


# ---------------------------------------------------------------------------
# 记账与持久化
# ---------------------------------------------------------------------------

def test_record_lookup_roundtrip_and_reload(tmp_path: Path):
    ledger_path = tmp_path / "ledger.jsonl"
    ledger = ProcessedLedger(ledger_path)
    ledger.load()
    cfg = config_fp(OutputMode.OVERWRITE, 2, None, 90)
    ledger.record(cfg, "in-sha", "out-sha", tmp_path / "a.jpg", saved=123)
    ledger.flush()
    ledger.close()

    # 新实例（模拟重启）加载同一文件
    ledger2 = ProcessedLedger(ledger_path)
    ledger2.load()
    entry = ledger2.lookup(cfg, "out-sha")
    assert entry is not None
    assert entry.input_sha == "in-sha"
    assert entry.output_sha == "out-sha"
    assert entry.saved == 123
    # 输入哈希同样能命中（覆盖模式重跑时文件已是处理后形态/或原样）
    assert ledger2.lookup(cfg, "in-sha") is not None


def test_corrupt_lines_are_skipped(tmp_path: Path):
    ledger_path = tmp_path / "ledger.jsonl"
    cfg = "overwrite|2||90"
    good = {"cfg": cfg, "in": "AAA", "out": "BBB", "p": "x.jpg", "saved": 5}
    ledger_path.write_text(
        json.dumps(good) + "\n"
        "{broken json\n"
        + json.dumps({"cfg": cfg}) + "\n"          # 缺关键字段
        + json.dumps(good).replace("AAA", "CCC") + "\n",
        encoding="utf-8",
    )
    ledger = ProcessedLedger(ledger_path)
    ledger.load()
    assert ledger.lookup(cfg, "BBB") is not None
    assert ledger.lookup(cfg, "CCC") is not None
    assert len(ledger) > 0


def test_clear_removes_file_and_index(tmp_path: Path):
    ledger_path = tmp_path / "ledger.jsonl"
    ledger = ProcessedLedger(ledger_path)
    ledger.load()
    ledger.record("cfg", "i", "o", "p", 1)
    ledger.clear()
    assert len(ledger) == 0
    assert not ledger_path.exists()


# ---------------------------------------------------------------------------
# 跳过语义：覆盖类模式
# ---------------------------------------------------------------------------

def test_should_skip_overwrite_by_output_hash(tmp_path: Path):
    ledger = ProcessedLedger(tmp_path / "l.jsonl")
    ledger.load()
    cfg = config_fp(OutputMode.OVERWRITE, 2, None, 90)
    ledger.record(cfg, "in-sha", "out-sha", "a.jpg", saved=10)

    # 当前内容是「处理后形态」=> 跳过
    assert should_skip(ledger, cfg, "out-sha", "a.jpg", OutputMode.OVERWRITE)
    # 当前内容是「处理前形态」（比如用户手动还原了备份）=> 跳过（重压结果必然一致）
    assert should_skip(ledger, cfg, "in-sha", "a.jpg", OutputMode.OVERWRITE)
    # 内容变了 => 不跳过
    assert not should_skip(ledger, cfg, "other-sha", "a.jpg", OutputMode.OVERWRITE)
    # 换了配置 => 不跳过
    assert not should_skip(
        ledger, config_fp(OutputMode.OVERWRITE, 5, None, 90), "out-sha", "a.jpg", OutputMode.OVERWRITE
    )


# ---------------------------------------------------------------------------
# 跳过语义：输出到目录模式（必须验证目标产物）
# ---------------------------------------------------------------------------

def test_should_skip_to_directory_requires_existing_target(tmp_path: Path):
    ledger = ProcessedLedger(tmp_path / "l.jsonl")
    ledger.load()
    src = _jpeg(tmp_path, "src.jpg")
    dst = tmp_path / "out"
    cfg = config_fp(OutputMode.TO_DIRECTORY, 2, None, 90, dst)

    # 记账：输入哈希 -> 产物哈希（产物尚未存在）
    data = src.read_bytes()
    out_sha = sha256_bytes(data[: len(data) // 2])  # 伪造一个「产物哈希」
    ledger.record(cfg, sha256_bytes(data), out_sha, src, saved=10)

    # 产物不存在 => 不能跳过（否则会漏产文件）
    assert not should_skip(ledger, cfg, sha256_bytes(data), src, OutputMode.TO_DIRECTORY, dst, tmp_path)

    # 产物存在但内容不一致 => 不能跳过
    dst.mkdir()
    target = dst / "src.jpg"
    target.write_bytes(b"different content")
    assert not should_skip(ledger, cfg, sha256_bytes(data), src, OutputMode.TO_DIRECTORY, dst, tmp_path)

    # 产物存在且哈希一致 => 跳过
    target.write_bytes(data[: len(data) // 2])
    assert should_skip(ledger, cfg, sha256_bytes(data), src, OutputMode.TO_DIRECTORY, dst, tmp_path)


def test_should_skip_to_directory_without_artifact_when_no_space(tmp_path: Path):
    """「无压缩空间」在目录模式下不写产物：内容未变即应跳过（in==out 记账语义）。"""
    ledger = ProcessedLedger(tmp_path / "l.jsonl")
    ledger.load()
    src = _jpeg(tmp_path, "opt.jpg")
    dst = tmp_path / "out"  # 目录不会被创建，永远没有产物
    cfg = config_fp(OutputMode.TO_DIRECTORY, 2, None, 90, dst)

    data = src.read_bytes()
    sha = sha256_bytes(data)
    ledger.record(cfg, sha, sha, src, saved=0)  # in==out：无压缩空间

    assert should_skip(ledger, cfg, sha, src, OutputMode.TO_DIRECTORY, dst, tmp_path)
    assert not should_skip(ledger, cfg, "changed", src, OutputMode.TO_DIRECTORY, dst, tmp_path)


# ---------------------------------------------------------------------------
# process_file 的 want_hashes
# ---------------------------------------------------------------------------

def test_process_file_want_hashes_populates_hashes(tmp_path: Path):
    src = _jpeg(tmp_path)
    out_dir = tmp_path / "out"
    result = process_file(src, OutputMode.TO_DIRECTORY, dst_dir=out_dir, want_hashes=True)
    assert result.status == status.OK
    assert result.input_sha256 == sha256_bytes(src.read_bytes())
    produced = (out_dir / src.name).read_bytes()
    assert result.output_sha256 == sha256_bytes(produced)


def test_process_file_no_space_hashes_equal(tmp_path: Path):
    # 已优化过的文件再压一遍：无压缩空间，输入/输出哈希相同
    src = _jpeg(tmp_path)
    out_dir = tmp_path / "first"
    first = process_file(src, OutputMode.TO_DIRECTORY, dst_dir=out_dir)
    assert first.status == status.OK
    optimized = out_dir / src.name

    result = process_file(optimized, OutputMode.TO_DIRECTORY, dst_dir=tmp_path / "second")
    assert result.status == status.OK
    assert result.message == "无压缩空间"

    result2 = process_file(optimized, OutputMode.TO_DIRECTORY, dst_dir=tmp_path / "third", want_hashes=True)
    assert result2.status == status.OK
    assert result2.input_sha256 == result2.output_sha256


def test_process_file_hashes_absent_by_default(tmp_path: Path):
    src = _png(tmp_path)
    result = process_file(src, OutputMode.TO_DIRECTORY, dst_dir=tmp_path / "out")
    assert result.status == status.OK
    assert result.input_sha256 is None
    assert result.output_sha256 is None


# ---------------------------------------------------------------------------
# 端到端：两轮批量（目录模式）+ 重复内容文件
# ---------------------------------------------------------------------------

def test_two_run_batch_directory_mode_skips_second_run(tmp_path: Path):
    src_root = tmp_path / "src"
    (src_root / "sub").mkdir(parents=True)
    _jpeg(src_root / "sub", "a.jpg")
    _png(src_root, "b.png")
    dst = tmp_path / "out"

    ledger_path = tmp_path / "ledger.jsonl"
    cfg = config_fp(OutputMode.TO_DIRECTORY, 2, None, 90, dst)

    # 第一轮：正常处理
    ledger = ProcessedLedger(ledger_path)
    ledger.load()
    for f in sorted(src_root.rglob("*")):
        if not f.is_file():
            continue
        r = process_file(f, OutputMode.TO_DIRECTORY, dst_dir=dst, root=src_root, want_hashes=True)
        assert r.status == status.OK, r.message
        ledger.record(cfg, r.input_sha256, r.output_sha256, f, r.saved)
    assert (dst / "sub" / "a.jpg").is_file()
    assert (dst / "b.png").is_file()

    # 第二轮：全部命中账本，且目标产物验证通过
    ledger2 = ProcessedLedger(ledger_path)
    ledger2.load()
    for f in sorted(src_root.rglob("*")):
        if not f.is_file():
            continue
        content_sha = sha256_file(f)
        assert should_skip(ledger2, cfg, content_sha, f, OutputMode.TO_DIRECTORY, dst, src_root)


def test_duplicate_content_files_each_get_output(tmp_path: Path):
    """同内容重复文件在不同子目录：目录模式下必须各自产出，不能因内容命中而漏产。"""
    src_root = tmp_path / "src"
    (src_root / "s1").mkdir(parents=True)
    (src_root / "s2").mkdir(parents=True)
    src_root.joinpath("s1", "same.jpg").write_bytes(_jpeg(tmp_path, "seed.jpg").read_bytes())
    src_root.joinpath("s2", "same.jpg").write_bytes(_jpeg(tmp_path, "seed.jpg").read_bytes())
    dst = tmp_path / "out"
    ledger_path = tmp_path / "ledger.jsonl"
    cfg = config_fp(OutputMode.TO_DIRECTORY, 2, None, 90, dst)

    ledger = ProcessedLedger(ledger_path)
    ledger.load()
    for f in sorted(src_root.rglob("*.jpg")):
        r = process_file(f, OutputMode.TO_DIRECTORY, dst_dir=dst, root=src_root, want_hashes=True)
        assert r.status == status.OK
        ledger.record(cfg, r.input_sha256, r.output_sha256, f, r.saved)

    # 两份产物都在
    assert (dst / "s1" / "same.jpg").is_file()
    assert (dst / "s2" / "same.jpg").is_file()

    # 重跑：两份都命中（各自的目标产物都被验证）
    ledger2 = ProcessedLedger(ledger_path)
    ledger2.load()
    for f in sorted(src_root.rglob("*.jpg")):
        assert should_skip(ledger2, cfg, sha256_file(f), f, OutputMode.TO_DIRECTORY, dst, src_root)


def test_changed_file_is_reprocessed(tmp_path: Path):
    """处理过的文件内容被修改后（比如用户重新导出），账本不得跳过。"""
    src = _jpeg(tmp_path, "photo.jpg")
    dst = tmp_path / "out"
    ledger_path = tmp_path / "ledger.jsonl"
    cfg = config_fp(OutputMode.TO_DIRECTORY, 2, None, 90, dst)

    ledger = ProcessedLedger(ledger_path)
    ledger.load()
    r = process_file(src, OutputMode.TO_DIRECTORY, dst_dir=dst, want_hashes=True)
    assert r.status == status.OK
    ledger.record(cfg, r.input_sha256, r.output_sha256, src, r.saved)

    # 用户改动了文件（换一张不同的图）
    Image.new("RGB", (300, 300), (255, 0, 0)).save(src, "JPEG", quality=95)

    assert not should_skip(ledger, cfg, sha256_file(src), src, OutputMode.TO_DIRECTORY, dst, None)
