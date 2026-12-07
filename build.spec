# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：--onedir + --noconsole 的绿色版。

产物：dist/LosslessCompressor/LosslessCompressor.exe
"""

from pathlib import Path

# SPECPATH 是本 spec 文件所在目录
ROOT = Path(SPECPATH).resolve()
VENDOR_ENGINES = ROOT / "vendor" / "engines"

# vendor/engines 下的外部引擎。整体落到 bundle 的 vendor/engines 下，与
# core.paths.vendor_dir() 在冻结运行时返回的 _MEIPASS/vendor/engines 对齐。
# jpeg62.dll 必须与 jpegtran.exe 同目录，Windows 才能在 exe 目录里加载到它。
#
# 发布包只带真正会被调用的引擎；oxipng/cwebp 已由 pyoxipng/Pillow 取代，
# 不再随包分发，减少许可证义务与攻击面。
_REQUIRED_ENGINES = (
    "jpegtran.exe",
    "jpeg62.dll",
    "gifsicle.exe",
    "avifenc.exe",
    "cjxl.exe",
    "djxl.exe",
)
if not VENDOR_ENGINES.is_dir():
    # 缺目录时必须直接失败：否则会「静默产出一个没有引擎的包」，
    # 构建不报错、打包产物却压不了任何 JPEG/GIF，属于最难发现的坏包。
    raise SystemExit(
        "构建失败：找不到外部引擎目录 vendor/engines。\n"
        "请先运行 scripts/fetch_vendor.py 或 scripts/collect_vendor.py 补齐后再构建。"
    )

_missing_engines = [
    name for name in _REQUIRED_ENGINES if not (VENDOR_ENGINES / name).is_file()
]
if _missing_engines:
    raise SystemExit(
        "构建失败：vendor/engines 缺少以下必需文件：\n  "
        + "\n  ".join(_missing_engines)
        + "\n请先运行 scripts/fetch_vendor.py 或 scripts/collect_vendor.py 补齐后再构建。"
    )

datas = [(str(VENDOR_ENGINES), "vendor/engines")]

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=datas,
    hiddenimports=[
        "PIL._webp",
        "pillow_heif",
        # mozjpeg-lossless-optimization（JPEG 无损优化的回退路径）依赖 cffi。
        # PyInstaller 6.22 自带的 hooks 里没有 hook-cffi，cffi 的 C 扩展
        # _cffi_backend 不会被自动收集，必须显式声明，
        # 否则 exe 启动时 import mozjpeg_lossless_optimization 直接
        # ModuleNotFoundError: No module named '_cffi_backend'。
        "cffi",
        "_cffi_backend",
        "mozjpeg_lossless_optimization",
        "mozjpeg_lossless_optimization._mozjpeg_opti",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # 体积裁剪：只保留本程序真正用到的 Qt 模块与第三方包。
    # PySide6.QtNetwork / QtSvg 全仓零引用（图片解码由 Pillow 负责，
    # 预览是手动构造 QImage，不走 Qt 的图片插件），排除后省约 3.2MB。
    excludes=[
        "tkinter",
        "matplotlib",
        "pytest",
        "numpy",
        "PIL.ImageQt",
        "PySide6.QtNetwork",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.QtQuickWidgets",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebChannel",
        "PySide6.QtSvg",
        "PySide6.QtSvgWidgets",
        "PySide6.Qt3DCore",
        "PySide6.QtMultimedia",
        "PySide6.QtCharts",
        "PySide6.QtDataVisualization",
        "PySide6.QtTest",
        "PySide6.QtPrintSupport",
        "PySide6.QtDesigner",
    ],
    noarchive=False,
    optimize=1,
)

pyz = PYZ(a.pure)


# ---------------------------------------------------------------------------
# 二进制硬过滤：PyInstaller 的模块 excludes 拦不住依赖分析拉进来的 Qt DLL，
# 必须在 binaries 上按名字剔除。
#
# - opengl32sw.dll（约 19.7MB）：软件 OpenGL 渲染器（Mesa 软渲染兑底）。本程序是
#   纯 QWidgets + QSS 界面，Qt6 Widgets 默认 raster 渲染，完全不初始化 OpenGL；
#   无显卡/远程桌面环境下走 raster，不用软件 GL。
# - Qt6Network.dll：QtNetwork 模块 pyd 已 exclude，其 DLL 无引用者。
# - libcrypto / libssl / _ssl.pyd：无网络功能（ssl/urllib 已 exclude）。
# - 根目录下重复的 jpeg62.dll：vendor/engines/jpegtran.exe 同目录已有一份
#   （DLL 搜索先于 exe 所在目录），根目录这份是依赖分析重复收集的。
#
# 每条剔除都以打包后自检（自检模式跑 JPEG/PNG/AVIF/JXL 真实压缩链路）验证。
_EXCLUDE_BINARIES = (
    "opengl32sw.dll",
    "qt6network.dll",
)


def _prune_binaries(toc) -> list:
    """按名字前缀剔除 binaries TOC 条目（大小写不敏感）。"""
    kept: list = []
    dropped: list[str] = []
    for entry in toc:
        name = entry[0].replace("\\", "/").split("/")[-1].lower()
        if any(name.startswith(prefix) for prefix in _EXCLUDE_BINARIES):
            dropped.append(name)
            continue
        # 根目录（非 vendor）的 jpeg62.dll 与 vendor/engines 内那份重复
        if name == "jpeg62.dll" and "vendor" not in entry[0].replace("\\", "/").lower():
            dropped.append(name + " (dup root)")
            continue
        kept.append(entry)
    if dropped:
        print("[prune] dropped binaries:", ", ".join(sorted(set(dropped))))
    return kept


a.binaries = _prune_binaries(a.binaries)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="LosslessCompressor",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="LosslessCompressor",
)


# ---------------------------------------------------------------------------
# 构建后裁剪：删掉运行时用不到的资源，直接减小分发目录体积。
# ---------------------------------------------------------------------------
def _prune_dist() -> None:
    """删除分发目录里用不到的 Qt 资源。

    - translations：99 份 Qt 界面翻译，本程序界面文案全部硬编码中文，
      只保留简体中文与英文，其余 ~6.7MB 全部删除；
    - imageformats：Qt 的图片格式插件，本程序所有图片解码都走 Pillow，
      Qt 只接收我们手工构造的 QImage，这 2.3MB 全部用不到；
    - tls / networkinformation：与被排除的 QtNetwork 配套的 TLS 插件。

    opengl32sw.dll（19.7MB 软件 OpenGL 兜底）与 platforms 目录**保留**：
    它们是无显卡 / 远程桌面环境下程序能启动的保障，体积换不来可用性。
    """
    import shutil

    # 用 PyInstaller 注入的 DISTPATH，兼容 --distpath 自定义输出目录
    dist_root = Path(globals().get("DISTPATH") or (Path(SPECPATH) / "dist"))
    internal = dist_root / "LosslessCompressor" / "_internal"
    pyside = internal / "PySide6"
    if not pyside.is_dir():
        raise SystemExit("构建失败：找不到 dist/_internal/PySide6 目录，无法执行裁剪")

    # 只保留中英文翻译
    translations = pyside / "translations"
    if translations.is_dir():
        keep = {"zh_CN.qm", "zh_TW.qm", "en.qm"}
        for item in translations.glob("*.qm"):
            if item.name not in keep:
                item.unlink()

    # Qt 图片插件：解码全部由 Pillow 负责
    imageformats = pyside / "plugins" / "imageformats"
    if imageformats.is_dir():
        shutil.rmtree(imageformats)

    # TLS 插件：QtNetwork 已排除
    for name in ("tls", "networkinformation"):
        target = pyside / "plugins" / name
        if target.is_dir():
            shutil.rmtree(target)

    engines = internal / "vendor" / "engines"
    for name in ("oxipng.exe", "cwebp.exe"):
        stale = engines / name
        if stale.is_file():
            stale.unlink()
            print(f"[prune] dropped unused engine: {name}")

    _copy_compliance_files()


def _copy_compliance_files() -> None:
    """把许可证、第三方清单、源码提供说明与 GPL/LGPL 源码复制到发布包根目录。

    许可证文件缺失时直接中止构建：不允许产出一个「看起来能发、实际不合规」
    的发布包。源码归档是 GPL/LGPL 分发义务的一部分，缺失同样中止。
    """
    import shutil

    dist_root = Path(globals().get("DISTPATH") or (Path(SPECPATH) / "dist"))
    bundle = dist_root / "LosslessCompressor"
    required = (
        "LICENSE",
        "NOTICE",
        "THIRD_PARTY_NOTICES.md",
        "SOURCE_OFFER.md",
        "README.md",
    )
    missing = [name for name in required if not (ROOT / name).is_file()]
    if missing:
        raise SystemExit(
            "构建失败：缺少许可证/第三方声明文件：\n  " + "\n  ".join(missing)
        )

    for name in required:
        shutil.copy2(ROOT / name, bundle / name)

    licenses_src = ROOT / "licenses"
    if not licenses_src.is_dir():
        raise SystemExit("构建失败：缺少 licenses/ 目录（第三方许可证全文）")
    shutil.copytree(licenses_src, bundle / "licenses", dirs_exist_ok=True)

    references = ROOT / "docs" / "REFERENCES.md"
    benchmark = ROOT / "docs" / "BENCHMARK.md"
    optimization = ROOT / "docs" / "OPTIMIZATION_PLAN.md"
    docs_dir = bundle / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)
    if references.is_file():
        shutil.copy2(references, docs_dir / "REFERENCES.md")
    if benchmark.is_file():
        shutil.copy2(benchmark, docs_dir / "BENCHMARK.md")
    if optimization.is_file():
        shutil.copy2(optimization, docs_dir / "OPTIMIZATION_PLAN.md")

    source_src = ROOT / "vendor" / "source"
    source_files = (
        "gifsicle-1.93.tar.gz",
        "x265-4.3.tar.gz",
        "libheif-1.23.7.tar.gz",
        "libde265-1.1.3.tar.gz",
        "SHA256SUMS",
    )
    missing_sources = [
        name for name in source_files if not (source_src / name).is_file()
    ]
    if missing_sources:
        raise SystemExit(
            "构建失败：缺少 GPL/LGPL 对应源码，拒绝生成不合规发布包：\n  "
            + "\n  ".join(missing_sources)
            + "\n请先运行 scripts/fetch_sources.py 补齐 vendor/source/。"
        )
    shutil.copytree(source_src, bundle / "source", dirs_exist_ok=True)
    print("[compliance] LICENSE / NOTICE / notices / licenses / source 已复制到发布包")


def _pack_dist() -> None:
    """用 7z 高压缩把分发目录打成单个发布包。

    PyInstaller 产出的 DLL/EXE 有大量冗余，7z -mx9 实测压缩率约 76%
    （128MB 目录 -> 30MB 发布包），与 caesium/Krokiet 的压缩发布包同一量级。
    找不到 7z 时静默跳过（构建本身仍成功，只是不产出发布包）。
    """
    import subprocess
    from datetime import datetime

    candidates = (
        Path(r"C:/Program Files/7-Zip-Zstandard/7z.exe"),
        Path(r"C:/Program Files/7-Zip/7z.exe"),
        Path(r"C:/Program Files (x86)/7-Zip/7z.exe"),
    )
    sevenzip = next((c for c in candidates if c.is_file()), None)
    if sevenzip is None:
        print("[pack] 未找到 7z.exe，跳过发布包打包（不影响 dist 目录）")
        return

    dist_root = Path(globals().get("DISTPATH") or (Path(SPECPATH) / "dist"))
    bundle = dist_root / "LosslessCompressor"
    if not bundle.is_dir():
        return
    stamp = datetime.now().strftime("%Y%m%d")
    out = dist_root / f"LosslessCompressor_{stamp}.7z"
    if out.exists():
        out.unlink()
    result = subprocess.run(
        [str(sevenzip), "a", "-y", "-mx=9", str(out), str(bundle / "*")],
        capture_output=True,
    )
    if result.returncode != 0 or not out.is_file():
        detail = (result.stderr or result.stdout or b"").decode("utf-8", "replace")
        print("[pack] 7z 打包失败：", detail[-300:])
        return
    size_mb = out.stat().st_size / 1024 / 1024
    print(f"[pack] 发布包: {out}  ({size_mb:.1f} MB)")


_prune_dist()
_pack_dist()
