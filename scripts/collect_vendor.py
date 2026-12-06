r"""从本机已安装的工具链复制引擎二进制到 vendor/engines/ 并登记 SHA-256。

本脚本不联网：直接复用本机已有的 npm 工具链与 libjpeg-turbo，
避免 GitHub Release 直连超时。复制后刷新 vendor/SHA256SUMS。

vendor/SHA256SUMS 的条目是**相对 vendor/ 目录**的路径（如 engines/cwebp.exe），
因此可以直接在 vendor/ 目录下执行 sha256sum -c SHA256SUMS 校验。

用法:
    .\.venv\Scripts\python.exe scripts\collect_vendor.py            # 复制并登记
    .\.venv\Scripts\python.exe scripts\collect_vendor.py --verify   # 只校验不复制

换机器时用环境变量 LOSSLESS_COMPRESSOR_VENDOR_SOURCE 覆盖源目录，例如:
    $env:LOSSLESS_COMPRESSOR_VENDOR_SOURCE = "D:\tools\16k"
    .\.venv\Scripts\python.exe scripts\collect_vendor.py
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor"
ENGINES = VENDOR / "engines"
SUMS_FILE = VENDOR / "SHA256SUMS"

# 清单条目统一使用相对 vendor/ 的路径（engines/xxx），便于 sha256sum -c 直接使用
ENGINE_PREFIX = "engines/"

# 本机已有的工具链（ImageAssistant 附带的 16k.club 目录）
DEFAULT_SOURCE_ROOT = Path(
    r"D:\Edge浏览器下载\图片助手(ImageAssistant)_批量图片下载器\16k.club\16k"
)
# 换机器时可用环境变量覆盖
SOURCE_ROOT = Path(
    os.environ.get("LOSSLESS_COMPRESSOR_VENDOR_SOURCE") or DEFAULT_SOURCE_ROOT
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



def rel(path: Path) -> str:
    """尽量显示相对项目根的路径；不在项目内时退回绝对路径。"""
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)
def sha256(path: Path) -> str:
    """计算文件的 SHA-256。"""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_sums() -> dict[str, str]:
    """读取 SHA256SUMS，返回 相对路径 -> 期望哈希。"""
    entries: dict[str, str] = {}
    if not SUMS_FILE.is_file():
        return entries
    for line in SUMS_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) == 2:
            key = parts[1].replace("\\", "/")
            # 兼容旧清单里的裸文件名，统一成相对 vendor/ 的路径
            if "/" not in key:
                key = ENGINE_PREFIX + key
            entries[key] = parts[0].lower()
    return entries


def write_sums(entries: dict[str, str]) -> None:
    """写入 SHA256SUMS（sha256sum -c 风格：<hash>  <相对 vendor/ 的路径>）。"""
    body = "".join(f"{entries[key]}  {key}\n" for key in sorted(entries))
    SUMS_FILE.write_text(body, encoding="utf-8", newline="\n")


def collect() -> int:
    """复制引擎二进制与运行时 DLL；全部成功后才刷新 SHA256SUMS。"""
    ENGINES.mkdir(parents=True, exist_ok=True)
    entries = read_sums()
    missing: list[str] = []

    print(f"源目录: {SOURCE_ROOT}")
    for name, source in {**SOURCES, **RUNTIME_DLLS}.items():
        if not source.is_file():
            print(f"缺少来源文件: {name}  {source}")
            missing.append(name)
            continue
        target = ENGINES / name
        shutil.copy2(source, target)
        digest = sha256(target)
        entries[ENGINE_PREFIX + name] = digest
        print(
            f"已复制 {name} -> {rel(target)}  "
            f"{target.stat().st_size} 字节  SHA256={digest}"
        )

    if missing:
        print(f"未找到 {len(missing)} 个来源: {', '.join(missing)}")
        print(f"未更新 {rel(SUMS_FILE)}（保留原清单）")
        return 1

    # 保留由 fetch_vendor.py 安装的其他引擎（如 avifenc.exe 及其 DLL）的登记项
    for extra in sorted(list(ENGINES.glob("*.exe")) + list(ENGINES.glob("*.dll"))):
        key = ENGINE_PREFIX + extra.name
        if extra.is_file() and key not in entries:
            entries[key] = sha256(extra)
            print(
                f"已登记 {extra.name} -> {rel(extra)}  SHA256={entries[key]}"
            )

    write_sums(entries)
    print(f"已写入 {rel(SUMS_FILE)}（{len(entries)} 项）")
    print("全部完成")
    return 0


def verify() -> int:
    """按 SHA256SUMS 校验 vendor/engines 下的二进制与 DLL。"""
    entries = read_sums()
    if not entries:
        print(f"错误: {rel(SUMS_FILE)} 不存在或为空")
        return 1
    failed = 0
    for key, want in sorted(entries.items()):
        target = VENDOR / key
        if not target.is_file():
            print(f"缺失: {key}")
            failed += 1
            continue
        actual = sha256(target)
        if actual != want:
            print(f"不匹配: {key}\n  期望 {want}\n  实际 {actual}")
            failed += 1
        else:
            print(f"校验通过: {key}  {actual}")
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
