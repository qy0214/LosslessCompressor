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
datas = [(str(VENDOR_ENGINES), "vendor/engines")] if VENDOR_ENGINES.is_dir() else []

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=datas,
    hiddenimports=["PIL._webp", "pillow_heif"],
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
