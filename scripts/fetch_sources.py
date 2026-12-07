# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""下载 GPL/LGPL 组件的对应源码归档到 vendor/source/。

发布包必须附带以下组件的完整源码（见 SOURCE_OFFER.md）：
- Gifsicle 1.93（GPL-2.0-or-later）
- x265 4.3（GPL-2.0-or-later）
- libheif 1.23.7（LGPL-3.0）
- libde265 1.1.3（LGPL-3.0）

下载后必须通过 SHA-256 校验，否则不写入目标文件。脚本只使用标准库，
可在没有第三方依赖的构建机上运行。
"""
from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "vendor" / "source"

# 文件名 -> (期望 SHA-256, 候选下载地址)
SOURCES = {
    "gifsicle-1.93.tar.gz": (
        "92f67079732bf4c1da087e6ae0905205846e5ac777ba5caa66d12a73aa943447",
        [
            "https://www.lcdf.org/gifsicle/gifsicle-1.93.tar.gz",
            "https://github.com/kohler/gifsicle/archive/refs/tags/v1.93.tar.gz",
        ],
    ),
    "x265-4.3.tar.gz": (
        "fb157f809b74dabbef5002af99489fcaebb4d0073724beffdaaf2be15cbaf7ac",
        ["https://codeload.github.com/Multicorewareinc/x265/tar.gz/refs/tags/4.3"],
    ),
    "libheif-1.23.7.tar.gz": (
        "f7483e818503ea6224c8863e4a56ac02c7089021a98472c811c12aa19faf2475",
        [
            "https://github.com/strukturag/libheif/releases/download/v1.23.7/libheif-1.23.7.tar.gz",
            "https://codeload.github.com/strukturag/libheif/tar.gz/refs/tags/v1.23.7",
        ],
    ),
    "libde265-1.1.3.tar.gz": (
        "189baa08fd6d2dd34db099de411bd6b2e6bd5eb88e81236a3d0fa3826b9715c4",
        [
            "https://codeload.github.com/strukturag/libde265/tar.gz/refs/tags/v1.1.3",
            "https://github.com/strukturag/libde265/archive/refs/tags/v1.1.3.tar.gz",
        ],
    ),
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download(url: str, dest: Path) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(url, timeout=120) as response:
        with tmp.open("wb") as fh:
            while True:
                chunk = response.read(1 << 20)
                if not chunk:
                    break
                fh.write(chunk)
    tmp.replace(dest)


def main() -> int:
    TARGET.mkdir(parents=True, exist_ok=True)
    failed: list[str] = []
    for name, (expected, urls) in SOURCES.items():
        dest = TARGET / name
        if dest.is_file() and _sha256(dest) == expected:
            print(f"[ok] {name} 已存在且校验通过")
            continue
        for url in urls:
            try:
                print(f"[get] {name} <- {url}")
                _download(url, dest)
            except Exception as exc:  # noqa: BLE001 - 逐个来源尝试
                print(f"      失败: {exc}")
                dest.unlink(missing_ok=True)
                continue
            actual = _sha256(dest)
            if actual != expected:
                print(f"      哈希不匹配，丢弃: {actual}")
                dest.unlink(missing_ok=True)
                continue
            print(f"[ok] {name}  {actual}")
            break
        else:
            failed.append(name)

    if failed:
        print("\n以下源码未能获取，构建将无法生成合规发布包：", file=sys.stderr)
        for name in failed:
            print(f"  - {name}", file=sys.stderr)
        return 1

    # 重新生成校验清单，供发布包内 source/SHA256SUMS 使用
    lines = [f"{_sha256(TARGET / name)}  {name}" for name in sorted(SOURCES)]
    (TARGET / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n校验清单已写入 {TARGET / 'SHA256SUMS'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
