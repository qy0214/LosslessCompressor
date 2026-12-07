r"""下载并校验 vendor 外部二进制（libavif 的 avifenc）。

流程:
  1. 优先使用 vendor/cache/ 中已下载的归档；
  2. 否则按多个来源顺序重试下载 —— 单次 socket 超时、总时间预算与体积上限都是有界的；
  3. 必须通过 SHA-256 校验，校验不通过绝不解压，并自动改用下一个来源；
  4. 校验通过后把 avifenc.exe 及其运行时 DLL 释放到 vendor/engines/，并登记 vendor/SHA256SUMS。

期望哈希的来源（重要，勿误读）:
  下方 ASSETS 中 windows-artifacts.zip 的 sha256 取自 **GitHub Release 官方 API** 返回的
  asset "digest" 字段（asset id 430583873，libavif v1.4.2）：
      GET https://api.github.com/repos/AOMediaCodec/libavif/releases/assets/430583873
      -> "name": "windows-artifacts.zip"
         "digest": "sha256:cb2d9fea43dcbab1d0707e3b37eb7b08070ad2fb60a2c188c39ec12382c0484a"
         "size": 15810507
  这不是本机下载后自行计算的哈希：**本机网络不通，该归档从未在本机成功下载或校验过**。
  首次在本机成功下载时，脚本会用下载到的字节复核这个哈希；不一致则拒绝解压。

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
LIBJXL_VERSION = "v0.13.0"

# 清单条目统一使用相对 vendor/ 的路径（engines/xxx），便于 sha256sum -c 直接使用
ENGINE_PREFIX = "engines/"

# 每个归档：下载地址列表、期望 SHA-256、期望字节数、需释放出的文件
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
        # 期望 SHA-256：来自 GitHub Release 官方 API 的 asset digest 字段
        #   GET https://api.github.com/repos/AOMediaCodec/libavif/releases/assets/430583873
        #   -> "digest": "sha256:cb2d9fea43dcbab1d0707e3b37eb7b08070ad2fb60a2c188c39ec12382c0484a"
        # 本机网络不通，从未在本机成功下载该归档，因此该哈希未在本机复算过。
        "sha256": (
            "cb2d9fea43dcbab1d0707e3b37eb7b08070ad2fb60a2c188c39ec12382c0484a"
        ),
        # 同一 API 给出的资产字节数，用于校验下载完整性
        "size": 15810507,
        "members": ("avifenc.exe",),
        # 归档内的 DLL 一并释放：avifenc.exe 依赖同目录的 avif.dll，缺 DLL 无法启动
        "with_dlls": True,
    },
    # libjxl 官方 Windows 静态构建：提供 cjxl.exe（JPEG→JXL 无损转码）
    # 与 djxl.exe（转换校验的硬依赖，没有 djxl 就无法证明产物无损）。
    "jxl-x64-windows-static.zip": {
        "urls": [
            (
                "https://github.com/libjxl/libjxl/releases/download/"
                f"{LIBJXL_VERSION}/jxl-x64-windows-static.zip"
            ),
        ],
        # 期望 SHA-256：来自 GitHub Release 官方 API 的 asset digest 字段
        #   GET https://api.github.com/repos/libjxl/libjxl/releases/tags/v0.13.0
        #   -> "name": "jxl-x64-windows-static.zip"
        #      "digest": "sha256:e394519c05ea9e5b83947f89b40afbf1ea7c631a608406c5de945a4c5bdcdcb7"
        #      "size": 40648942
        # 本机首次部署时下载并复核过该哈希（体积 40648942 字节一致）。
        "sha256": (
            "e394519c05ea9e5b83947f89b40afbf1ea7c631a608406c5de945a4c5bdcdcb7"
        ),
        "size": 40648942,
        # 归档结构 x64-windows-static/bin/…，extract 按文件名匹配，
        # 只释放 cjxl/djxl 两个 exe；其余（benchmark/exr 工具、lib/include）
        # 是开发资料，不进 vendor。
        "members": ("cjxl.exe", "djxl.exe"),
        "with_dlls": False,
    },
}

SOCKET_TIMEOUT = 30    # 单次 socket 操作超时（秒）
TOTAL_BUDGET = 300.0   # 整体截止时间（秒）：超过即中止剩余尝试
MAX_ATTEMPTS = 3       # 每个来源的重试次数
RETRY_DELAY = 5        # 重试间隔（秒）
MAX_BYTES = 64 * 1024 * 1024          # 体积上限：64 MB
CHUNK = 256 * 1024                    # 读取块大小
PROGRESS_STEP = 4 * 1024 * 1024       # 每下载 4 MB 打印一次进度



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
    """读取 SHA256SUMS，返回 相对路径 -> 哈希。"""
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


def download_to(url: str, dest: Path, start: float, expect_size: int | None) -> int:
    """把 url 下载到 dest。

    三重保护: 单次 socket 超时、总时间预算、体积上限。任一触发即抛异常。
    """
    request = urllib.request.Request(
        url, headers={"User-Agent": "lossless-compressor-vendor/1.0"}
    )
    with urllib.request.urlopen(request, timeout=SOCKET_TIMEOUT) as resp:
        header = resp.headers.get("Content-Length")
        total = int(header) if header and header.isdigit() else None
        written = 0
        reported = 0
        with open(dest, "wb") as fh:
            while True:
                if time.monotonic() - start > TOTAL_BUDGET:
                    raise TimeoutError(f"超过总时间预算 {TOTAL_BUDGET:.0f} 秒")
                chunk = resp.read(CHUNK)
                if not chunk:
                    break
                written += len(chunk)
                if written > MAX_BYTES:
                    raise ValueError(
                        f"超出体积上限 {MAX_BYTES // (1024 * 1024)} MB"
                    )
                fh.write(chunk)
                if written - reported >= PROGRESS_STEP:
                    reported = written
                    suffix = f" / {total / 1048576:.1f} MB" if total else ""
                    print(f"    已下载 {written / 1048576:.1f} MB{suffix}")
    if expect_size and written != expect_size:
        raise ValueError(
            f"大小不符: 期望 {expect_size} 字节，实际 {written} 字节"
        )
    return written


def acquire(archive: str, spec: dict, start: float) -> Path | None:
    """取得一个通过哈希校验的归档，返回其路径；所有来源都失败时返回 None。"""
    expected = str(spec.get("sha256") or "").strip().lower()
    cached = CACHE / archive
    part = CACHE / (archive + ".part")

    if cached.is_file():
        actual = sha256(cached)
        if actual == expected:
            print(f"使用缓存 {rel(cached)}（哈希校验通过）")
            return cached
        print("警告: 缓存文件哈希不匹配，将重新下载。")
        print(f"  文件 {rel(cached)}")
        print(f"  期望 {expected}")
        print(f"  实际 {actual}")

    for url in spec["urls"]:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            if time.monotonic() - start > TOTAL_BUDGET:
                print(
                    f"错误: 已超过总时间预算 {TOTAL_BUDGET:.0f} 秒，"
                    "中止剩余尝试。"
                )
                return None
            print(f"  尝试 {attempt}/{MAX_ATTEMPTS}: {url}")
            try:
                download_to(url, part, start, spec.get("size"))
            except Exception as exc:  # 网络错误种类繁多，一律重试
                print(f"    失败: {exc}")
                if part.exists():
                    part.unlink()
                if attempt < MAX_ATTEMPTS:
                    time.sleep(RETRY_DELAY)
                continue
            actual = sha256(part)
            if actual != expected:
                print("    哈希不匹配，丢弃本次下载并改用下一个来源：")
                print(f"      期望 {expected}")
                print(f"      实际 {actual}")
                if part.exists():
                    part.unlink()
                break  # 同一来源重试无意义，直接换下一个来源
            part.replace(cached)
            print(
                f"    完成，哈希校验通过 {actual} -> {rel(cached)}"
            )
            return cached
    return None


def extract(archive: Path, members: tuple[str, ...], with_dlls: bool) -> list[Path]:
    """从归档中释放指定文件（及可选的 DLL）到 vendor/engines/。"""

    def base(entry: str) -> str:
        """取归档条目的文件名（忽略其中的路径）。"""
        return entry.replace("\\", "/").split("/")[-1]

    released: list[Path] = []
    with zipfile.ZipFile(archive) as zf:
        names = [n for n in zf.namelist() if not n.endswith("/")]
        wanted: list[str] = []
        for member in members:
            matches = [n for n in names if base(n).lower() == member.lower()]
            if not matches:
                print(f"错误: 归档内找不到 {member}")
                return []
            wanted.append(matches[0])
        if with_dlls:
            seen: dict[str, str] = {}
            for entry in names:
                name = base(entry)
                if not name.lower().endswith(".dll"):
                    continue
                key = name.lower()
                if key in seen:
                    print(f"警告: 归档内存在同名 DLL，保留先出现的那个: {name}")
                    print(f"  保留 {seen[key]}")
                    print(f"  跳过 {entry}")
                    continue
                seen[key] = entry
                wanted.append(entry)

        for entry in dict.fromkeys(wanted):
            # 只取文件名，避免归档内的路径穿越
            target = ENGINES / base(entry)
            with zf.open(entry) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            print(
                f"  已释放 {rel(target)}  {target.stat().st_size} 字节"
            )
            released.append(target)
    return released


def main() -> int:
    """主入口。"""
    start = time.monotonic()
    VENDOR.mkdir(parents=True, exist_ok=True)
    CACHE.mkdir(parents=True, exist_ok=True)
    ENGINES.mkdir(parents=True, exist_ok=True)
    entries = read_sums()

    for archive, spec in ASSETS.items():
        expected = str(spec.get("sha256") or "").strip().lower()
        cached = CACHE / archive
        if not expected:
            print(f"错误: 归档 {archive} 尚未登记期望的 SHA-256，拒绝使用。")
            if cached.is_file():
                print(
                    f"  当前缓存文件 {rel(cached)} 的 SHA-256 为: "
                    f"{sha256(cached)}"
                )
                print("  用以下命令复核后填入本脚本 ASSETS 的 sha256 字段：")
                print(
                    f"    Get-FileHash {rel(cached)} -Algorithm SHA256"
                )
            else:
                print(
                    f"  请手动下载 {archive} 并放入 {rel(CACHE)}，"
                    "下载地址："
                )
                for url in spec["urls"]:
                    print(f"    {url}")
                print("  下载后用以下命令生成哈希，填入本脚本 ASSETS 的 sha256 字段：")
                print(
                    "    Get-FileHash "
                    f"{rel(CACHE / archive)} -Algorithm SHA256"
                )
            return 2

        print(f"获取 {archive} ...")
        path = acquire(archive, spec, start)
        if path is None:
            print(
                f"错误: {archive} 获取失败 —— 网络不可达，或来源返回的内容与期望哈希不符。"
            )
            print(
                f"  可手动下载后放入 {rel(CACHE)} 再运行本脚本。下载地址："
            )
            for url in spec["urls"]:
                print(f"    {url}")
            return 1

        released = extract(
            path, tuple(spec["members"]), bool(spec.get("with_dlls"))
        )
        if not released:
            return 1
        for item in released:
            entries[ENGINE_PREFIX + item.name] = sha256(item)

    write_sums(entries)
    print(f"已写入 {rel(SUMS_FILE)}（{len(entries)} 项）")
    print("全部完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
