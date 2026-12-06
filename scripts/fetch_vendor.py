r"""下载并校验 vendor 外部二进制（libavif 的 avifenc）。

流程:
  1. 优先使用 vendor/cache/ 中已下载的归档；
  2. 否则按多个来源顺序重试下载（单次超时有限，重试次数有限，总耗时有限）；
  3. 必须通过 SHA-256 校验，校验不通过绝不解压；
  4. 校验通过后把 avifenc.exe 及其运行时 DLL 释放到 vendor/engines/，并登记 vendor/SHA256SUMS。

用法:
    .\.venv\Scripts\python.exe scripts\fetch_vendor.py

网络不通时可手动下载后放入 vendor\cache\ 再运行本脚本。
"""

from __future__ import annotations

import hashlib
import shutil
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor"
CACHE = VENDOR / "cache"
ENGINES = VENDOR / "engines"
SUMS_FILE = VENDOR / "SHA256SUMS"

LIBAVIF_VERSION = "v1.4.2"

# 每个归档：下载地址列表、期望 SHA-256、需释放出的文件
ASSETS: dict[str, dict] = {
    "windows-artifacts.zip": {
        "urls": [
            (
                "https://github.com/AOMediaCodec/libavif/releases/download/"
                f"{LIBAVIF_VERSION}/windows-artifacts.zip"
            ),
            (
                "https://sourceforge.net/projects/libavif.mirror/files/"
                f"{LIBAVIF_VERSION}/windows-artifacts.zip/download"
            ),
        ],
        # 期望的 SHA-256：首次成功下载后填入真实值（留空表示「尚未登记」）。
        # 登记前脚本会拒绝使用该归档 —— 宁可失败，也不解压未校验的文件。
        "sha256": "",
        "members": ("avifenc.exe",),
        # 归档内的 DLL 一并释放：avifenc.exe 依赖同目录的 avif.dll，缺 DLL 无法启动
        "with_dlls": True,
    },
}

DOWNLOAD_TIMEOUT = 120  # 单次请求超时（秒）
MAX_ATTEMPTS = 3        # 每个来源的重试次数
RETRY_DELAY = 5         # 重试间隔（秒）


def sha256(path: Path) -> str:
    """计算文件的 SHA-256。"""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_sums() -> dict[str, str]:
    """读取 SHA256SUMS，返回 文件名 -> 哈希。"""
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


def download(urls: list[str], dest: Path) -> bool:
    """依次尝试各下载源并重试。任一来源成功即返回 True。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    for url in urls:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                print(f"  尝试 {attempt}/{MAX_ATTEMPTS}: {url}")
                with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT) as resp:
                    with open(part, "wb") as fh:
                        shutil.copyfileobj(resp, fh)
                part.replace(dest)
                print(f"    完成，{dest.stat().st_size} 字节 -> {dest.relative_to(ROOT)}")
                return True
            except Exception as exc:  # 网络错误种类繁多，一律重试
                print(f"    失败: {exc}")
                if part.exists():
                    part.unlink()
                if attempt < MAX_ATTEMPTS:
                    time.sleep(RETRY_DELAY)
    return False


def extract(archive: Path, members: tuple[str, ...], with_dlls: bool) -> list[Path]:
    """从归档中释放指定文件（及可选的 DLL）到 vendor/engines/。"""
    released: list[Path] = []
    with zipfile.ZipFile(archive) as zf:
        names = [n for n in zf.namelist() if not n.endswith("/")]
        wanted: list[str] = []
        for member in members:
            matches = [n for n in names if n.replace("\\", "/").split("/")[-1].lower() == member.lower()]
            if not matches:
                print(f"错误: 归档内找不到 {member}")
                return []
            wanted.append(matches[0])
        if with_dlls:
            wanted.extend(
                n for n in names if n.replace("\\", "/").split("/")[-1].lower().endswith(".dll")
            )

        for entry in dict.fromkeys(wanted):
            # 只取文件名，避免归档内的路径穿越
            target = ENGINES / Path(entry.replace("\\", "/")).name
            with zf.open(entry) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            print(f"  已释放 {target.relative_to(ROOT)}  {target.stat().st_size} 字节")
            released.append(target)
    return released


def main() -> int:
    """主入口。"""
    VENDOR.mkdir(parents=True, exist_ok=True)
    CACHE.mkdir(parents=True, exist_ok=True)
    ENGINES.mkdir(parents=True, exist_ok=True)
    entries = read_sums()

    for archive, spec in ASSETS.items():
        cached = CACHE / archive
        expected = str(spec.get("sha256") or "").strip().lower()

        if not expected:
            print(f"错误: 归档 {archive} 尚未登记期望的 SHA-256，拒绝使用。")
            if cached.is_file():
                print(f"  当前缓存文件 {cached.relative_to(ROOT)} 的 SHA-256 为: {sha256(cached)}")
            print(
                f"  请手动下载 libavif {LIBAVIF_VERSION} 的 {archive} 并放入 "
                f"{CACHE.relative_to(ROOT)}，"
            )
            print("  然后用以下命令生成哈希，填入本脚本 ASSETS 中该归档的 sha256 字段：")
            print(f"    Get-FileHash {cached.relative_to(ROOT)} -Algorithm SHA256")
            return 2

        if not cached.is_file():
            print(f"下载 {archive} ...")
            if not download(list(spec["urls"]), cached):
                print(
                    f"错误: {archive} 下载失败。"
                    f"可手动下载后放入 {CACHE.relative_to(ROOT)} 再运行本脚本。"
                )
                return 1
        else:
            print(f"使用缓存 {cached.relative_to(ROOT)}")

        actual = sha256(cached)
        if actual != expected:
            print(f"错误: {archive} 哈希不匹配，拒绝解压。")
            print(f"  期望 {expected}")
            print(f"  实际 {actual}")
            return 1
        print(f"  哈希校验通过 {actual}")

        released = extract(
            cached, tuple(spec["members"]), bool(spec.get("with_dlls"))
        )
        if not released:
            return 1
        for path in released:
            entries[path.name] = sha256(path)

    write_sums(entries)
    print(f"已写入 {SUMS_FILE.relative_to(ROOT)}（{len(entries)} 项）")
    print("全部完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
