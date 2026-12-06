r"""从本机已安装的工具链复制引擎二进制到 vendor/engines/ 并登记 SHA-256。

本脚本不联网：直接复用本机已有的 npm 工具链与 libjpeg-turbo，
避免 GitHub Release 直连超时。复制后刷新 vendor/SHA256SUMS。

用法:
    .\.venv\Scripts\python.exe scripts\collect_vendor.py            # 复制并登记
    .\.venv\Scripts\python.exe scripts\collect_vendor.py --verify   # 只校验不复制
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor"
ENGINES = VENDOR / "engines"
SUMS_FILE = VENDOR / "SHA256SUMS"

# 本机已有的工具链（ImageAssistant 附带的 16k.club 目录）
SOURCE_ROOT = Path(
    r"D:\Edge浏览器下载\图片助手(ImageAssistant)_批量图片下载器\16k.club\16k"
)

# 引擎名 -> 本机源文件
SOURCES: dict[str, Path] = {
    "jpegtran.exe": SOURCE_ROOT / "jpturbo" / "bin" / "jpegtran.exe",
    "oxipng.exe": SOURCE_ROOT / "node_modules" / "oxipng-bin" / "vendor" / "oxipng.exe",
    "gifsicle.exe": SOURCE_ROOT / "node_modules" / "gifsicle" / "vendor" / "gifsicle.exe",
    "cwebp.exe": SOURCE_ROOT / "node_modules" / "cwebp-bin" / "vendor" / "cwebp.exe",
}

# 运行时 DLL：必须与 exe 放在同一目录，否则 exe 会因缺少依赖而无法启动
# （jpegtran.exe 依赖 jpeg62.dll，缺少时报 0xC0000135 DLL_NOT_FOUND）
RUNTIME_DLLS: dict[str, Path] = {
    "jpeg62.dll": SOURCE_ROOT / "jpturbo" / "bin" / "jpeg62.dll",
}


def sha256(path: Path) -> str:
    """计算文件的 SHA-256。"""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_sums() -> dict[str, str]:
    """读取 SHA256SUMS，返回 文件名 -> 期望哈希。"""
    entries: dict[str, str] = {}
    if not SUMS_FILE.is_file():
        return entries
    for line in SUMS_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) == 2:
            entries[parts[1]] = parts[0].lower()
    return entries


def write_sums(entries: dict[str, str]) -> None:
    """写入 SHA256SUMS（sha256sum -c 风格：<hash>  <name>）。"""
    body = "".join(f"{entries[name]}  {name}\n" for name in sorted(entries))
    SUMS_FILE.write_text(body, encoding="utf-8", newline="\n")


def collect() -> int:
    """复制引擎二进制与运行时 DLL，并刷新 SHA256SUMS。"""
    ENGINES.mkdir(parents=True, exist_ok=True)
    entries = read_sums()
    missing: list[str] = []

    for name, source in {**SOURCES, **RUNTIME_DLLS}.items():
        if not source.is_file():
            print(f"缺少来源文件: {name}  {source}")
            missing.append(name)
            continue
        target = ENGINES / name
        shutil.copy2(source, target)
        digest = sha256(target)
        entries[name] = digest
        print(
            f"已复制 {name} -> {target.relative_to(ROOT)}  "
            f"{target.stat().st_size} 字节  SHA256={digest}"
        )

    # 保留由 fetch_vendor.py 安装的其他引擎（如 avifenc.exe 及其 DLL）的登记项
    for extra in sorted(list(ENGINES.glob("*.exe")) + list(ENGINES.glob("*.dll"))):
        if extra.is_file() and extra.name not in entries:
            entries[extra.name] = sha256(extra)
            print(
                f"已登记 {extra.name} -> {extra.relative_to(ROOT)}  "
                f"SHA256={entries[extra.name]}"
            )

    write_sums(entries)
    print(f"已写入 {SUMS_FILE.relative_to(ROOT)}（{len(entries)} 项）")

    if missing:
        print(f"未找到 {len(missing)} 个来源: {', '.join(missing)}")
        return 1
    print("全部完成")
    return 0


def verify() -> int:
    """按 SHA256SUMS 校验 vendor/engines 下的二进制与 DLL。"""
    entries = read_sums()
    if not entries:
        print(f"错误: {SUMS_FILE.relative_to(ROOT)} 不存在或为空")
        return 1
    failed = 0
    for name, want in sorted(entries.items()):
        target = ENGINES / name
        if not target.is_file():
            print(f"缺失: {name}")
            failed += 1
            continue
        actual = sha256(target)
        if actual != want:
            print(f"不匹配: {name}\n  期望 {want}\n  实际 {actual}")
            failed += 1
        else:
            print(f"校验通过: {name}  {actual}")
    if failed:
        print(f"{failed} 项校验失败")
        return 1
    print("全部完成")
    return 0


def main(argv: list[str] | None = None) -> int:
    """命令行入口。"""
    parser = argparse.ArgumentParser(
        description="复制本机引擎二进制到 vendor/engines/ 并登记 SHA-256"
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="只校验 vendor/engines 与 vendor/SHA256SUMS 是否一致",
    )
    args = parser.parse_args(argv)
    return verify() if args.verify else collect()


if __name__ == "__main__":
    raise SystemExit(main())
