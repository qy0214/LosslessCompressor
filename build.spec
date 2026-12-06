# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：--onedir + --noconsole 的绿色版。

产物：dist/LosslessCompressor/LosslessCompressor.exe
"""

from pathlib import Path

# SPECPATH 是本 spec 文件所在目录
ROOT = Path(SPECPATH).resolve()
VENDOR_ENGINES = ROOT / "vendor" / "engines"

# vendor/engines 下的外部引擎（jpegtran/oxipng/gifsicle/cwebp + jpeg62.dll）
# 整体落到 bundle 的 vendor/engines 下，与 core.paths.vendor_dir() 在
# 冻结运行时返回的 _MEIPASS/vendor/engines 对齐。
# jpeg62.dll 必须与 jpegtran.exe 同目录，Windows 才能在 exe 目录里加载到它。
if not VENDOR_ENGINES.is_dir():
    # 缺目录时必须直接失败：否则会「静默产出一个没有引擎的包」，
    # 构建不报错、打包产物却压不了任何 JPEG/GIF，属于最难发现的坏包。
    raise SystemExit(
        "构建失败：找不到外部引擎目录 vendor/engines。\n"
        "外部引擎二进制（jpegtran + jpeg62.dll、oxipng、gifsicle、cwebp）必须随包分发，\n"
        "缺失时打出来的包无法压缩任何 JPEG/GIF，属于静默产出坏包，因此这里直接中止构建。\n"
        "请先运行 scripts/fetch_vendor.py 或 scripts/collect_vendor.py 补齐后再构建。"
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
        "cffi.backend",
        "_cffi_backend",
        "mozjpeg_lossless_optimization",
        "mozjpeg_lossless_optimization._mozjpeg_opti",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "pytest", "numpy", "PIL.ImageQt"],
    noarchive=False,
    optimize=1,
)

pyz = PYZ(a.pure)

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