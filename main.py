# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

r"""PyInstaller 打包入口 + 自检模式。

为什么不用 src/lossless_compressor/app.py：
app.py 用的是相对导入（from .ui.main_window import MainWindow）。
PyInstaller 以 __main__ 运行脚本时 __package__ 为空，相对导入会直接失败。
本脚本改用绝对导入，模块仍由同一个包 lossless_compressor 提供。

自检模式（给打包产物做可判定的验收用）：
    set LOSSLESS_COMPRESSOR_SELFTEST=1
    LosslessCompressor.exe
此时不开窗口，而是：导入全部模块 -> 离屏构造主窗口 -> 用 vendor 里的
jpegtran/oxipng 真的压缩一张图（有 avifenc 时再做一次 PNG -> AVIF 转换与
AVIF 再优化）-> 校验产物存在且非空且像素一致 ->
以**退出码 0** 结束；任何失败都以**非 0 退出码**结束。

判据只认**退出码**：GUI 子系统（console=False）下 sys.stdout / sys.stderr 可能为 None，
stderr 判据在窗口模式下无法失败，因此不可用作判据。为了让失败有可读现场，
自检**总是**把完整输出（含失败时的 traceback）写进一个报告文件。

可选环境变量：
    LOSSLESS_COMPRESSOR_SELFTEST=1              开启自检模式
    LOSSLESS_COMPRESSOR_SELFTEST_REPORT=<路径>  自检输出写到这个文件（默认在临时目录）
    LOSSLESS_COMPRESSOR_SELFTEST_OUT=<目录>    自检压缩产物落到该目录，便于外部核对
"""
from __future__ import annotations

import io
import os
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

# 未安装成包时也能从仓库根直接跑本脚本。
_SRC = Path(__file__).resolve().parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

SELFTEST_ENV = "LOSSLESS_COMPRESSOR_SELFTEST"
REPORT_ENV = "LOSSLESS_COMPRESSOR_SELFTEST_REPORT"
OUT_ENV = "LOSSLESS_COMPRESSOR_SELFTEST_OUT"

DEFAULT_REPORT_NAME = "lossless_compressor_selftest.log"


def _report_path() -> str:
    """自检报告文件路径。

    窗口模式（console=False）下 sys.stdout / sys.stderr 可能是 None，
    失败现场无处可写，所以自检总是把输出写进一个报告文件。
    """
    configured = os.environ.get(REPORT_ENV)
    if configured:
        return configured
    return str(Path(tempfile.gettempdir()) / DEFAULT_REPORT_NAME)


def _write_report(text: str) -> None:
    """追加写入报告文件（失败也不能抛）。"""
    try:
        with open(_report_path(), "a", encoding="utf-8") as fh:
            fh.write(text)
    except OSError:
        pass


def _emit(line: str, stream: str = "stdout") -> None:
    """输出一行到报告文件与指定流。

    报告文件永远写；stdout/stderr 在窗口模式下可能是 None，必须判空。
    """
    text = line + "\n"
    _write_report(text)
    targets = []
    if stream in ("stdout", "both"):
        targets.append(sys.stdout)
    if stream in ("stderr", "both"):
        targets.append(sys.stderr)
    for target in targets:
        if target is None:
            continue
        try:
            target.write(text)
            target.flush()
        except Exception:
            pass


def _fail(reason: str) -> None:
    """报告失败原因：报告文件 + stdout + stderr（能写哪个写哪个）。"""
    _emit(f"[selftest] FAIL: {reason}", stream="both")


def _pixels(data: bytes) -> bytes:
    """解码成 RGBA 像素，用于逐字节一致性比对。"""
    from PIL import Image

    with Image.open(io.BytesIO(data)) as img:
        return img.convert("RGBA").tobytes()


def _sample_image(size: int = 256):
    """构造一张确定性图片（避免整块纯色压缩收益为 0）。"""
    from PIL import Image

    img = Image.new("RGB", (size, size))
    px = img.load()
    for y in range(size):
        for x in range(size):
            px[x, y] = ((x * 7) % 256, (y * 13) % 256, ((x + y) * 3) % 256)
    return img


def _selftest() -> int:
    """自检：导入全部模块 -> 真实压缩 -> 打印结果。全部通过返回 0。"""
    _emit(f"[selftest] report = {_report_path()}")

    # 1) 导入全部模块（含 UI 与全部引擎），确认没有导入期崩溃
    from lossless_compressor.core import paths
    from lossless_compressor.core.output import OutputMode
    from lossless_compressor.core.pipeline import process_file, status
    from lossless_compressor.ui.main_window import MainWindow

    _emit("[selftest] module import OK")

    # 2) 离屏构造主窗口，确认 UI 能起来（自检不依赖显示器）
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    window = MainWindow()
    _emit("[selftest] MainWindow constructed OK")

    # 3) vendor 定位：冻结运行时是 _MEIPASS/vendor/engines
    vendor = paths.vendor_dir()
    _emit(f"[selftest] vendor_dir = {vendor}")
    jpegtran = paths.find_tool("jpegtran")
    _emit(f"[selftest] jpegtran = {jpegtran}")
    if jpegtran is None:
        _fail("vendor 里找不到 jpegtran")
        return 1

    # 4) 真实压缩：JPEG 走 jpegtran，PNG 走 oxipng
    tmp = Path(tempfile.mkdtemp(prefix="lc_selftest_"))
    try:
        img = _sample_image()

        jpeg_buf = io.BytesIO()
        img.save(jpeg_buf, "JPEG", quality=90)
        jpeg_original = jpeg_buf.getvalue()
        jpeg_path = tmp / "selftest.jpg"
        jpeg_path.write_bytes(jpeg_original)

        result = process_file(jpeg_path, OutputMode.OVERWRITE, level=4)
        _emit(f"[selftest] jpeg status={result.status} saved={result.saved}")
        if result.status != status.OK:
            _fail(f"JPEG 压缩失败: {result.status} {result.message}")
            return 1
        produced = jpeg_path.read_bytes()
        if not produced:
            _fail("JPEG 压缩产物为空")
            return 1
        if _pixels(produced) != _pixels(jpeg_original):
            _fail("JPEG 压缩后像素与原图不一致")
            return 1
        _emit(f"[selftest] jpeg output={jpeg_path} size={len(produced)} bytes original={len(jpeg_original)} bytes")

        png_buf = io.BytesIO()
        img.save(png_buf, "PNG", compress_level=0)
        png_original = png_buf.getvalue()
        png_path = tmp / "selftest.png"
        png_path.write_bytes(png_original)

        presult = process_file(png_path, OutputMode.OVERWRITE, level=4)
        _emit(f"[selftest] png status={presult.status} saved={presult.saved}")
        if presult.status != status.OK:
            _fail(f"PNG 压缩失败: {presult.status} {presult.message}")
            return 1
        png_produced = png_path.read_bytes()
        if not png_produced:
            _fail("PNG 压缩产物为空")
            return 1
        if _pixels(png_produced) != _pixels(png_original):
            _fail("PNG 压缩后像素与原图不一致")
            return 1
        _emit(f"[selftest] png output={png_path} size={len(png_produced)} bytes original={len(png_original)} bytes")

        # 4b) AVIF 链路：PNG -> AVIF 转换，再对 AVIF 做无损再优化。
        # 这段覆盖「avifenc 是编码器、不能直接吃 AVIF 字节」的回归点：
        # 打包产物若退回到直接喂 AVIF，这里会以非 0 退出码失败。
        avifenc = paths.find_tool("avifenc")
        _emit(f"[selftest] avifenc = {avifenc}")
        if avifenc is None:
            _emit("[selftest] avif = SKIP (avifenc 不可用)")
        else:
            from lossless_compressor.core.convert import convert_bytes
            from lossless_compressor.engines.avif import optimize_avif

            avif_path = tmp / "selftest.avif"
            try:
                avif_converted = convert_bytes(png_original, "png", "avif")
                avif_optimized = optimize_avif(avif_converted)
            except Exception as exc:
                _fail(f"AVIF 转换/再优化失败: {type(exc).__name__}: {exc}")
                return 1
            if not avif_optimized:
                _fail("AVIF 产物为空")
                return 1
            avif_path.write_bytes(avif_optimized)
            if _pixels(avif_optimized) != _pixels(png_original):
                _fail("AVIF 产物像素与原图不一致")
                return 1
            _emit(
                f"[selftest] avif output={avif_path} size={len(avif_optimized)} bytes "
                f"converted={len(avif_converted)} bytes"
            )

        # 4b-2) JXL 链路：JPEG -> JXL 无损转码（字节级可逆）+ PNG -> JXL 编码。
        # convert_bytes 内部已完成 djxl 强校验（还原不一致会直接失败），
        # 这里再验证产物魔数能被 detect_format 识别，防止探测链路回归。
        cjxl_tool = paths.find_tool("cjxl")
        _emit(f"[selftest] cjxl = {cjxl_tool}")
        if cjxl_tool is None or paths.find_tool("djxl") is None:
            _emit("[selftest] jxl = SKIP (cjxl/djxl 不可用)")
        else:
            from lossless_compressor.core.convert import convert_bytes as _cv
            from lossless_compressor.core.detect import detect_format as _det

            jxl_path = tmp / "selftest.jxl"
            try:
                jxl_from_jpeg = _cv(jpeg_original, "jpeg", "jxl")
                jxl_from_png = _cv(png_original, "png", "jxl")
            except Exception as exc:
                _fail(f"JXL 转换失败: {type(exc).__name__}: {exc}")
                return 1
            if not jxl_from_jpeg or not jxl_from_png:
                _fail("JXL 产物为空")
                return 1
            jxl_path.write_bytes(jxl_from_jpeg)
            if _det(jxl_path) != "jxl":
                _fail("JXL 产物魔数无法被 detect_format 识别")
                return 1
            _emit(
                f"[selftest] jxl output={jxl_path} from_jpeg={len(jxl_from_jpeg)} bytes "
                f"(jpeg {len(jpeg_original)}) from_png={len(jxl_from_png)} bytes "
                f"(png {len(png_original)})"
            )

        # 4c) mozjpeg 隔离子进程：打包产物里必须能拉起，且损坏 JPEG 不能带走主进程
        try:
            from lossless_compressor.engines.mozjpeg_pool import (
                optimize as mozjpeg_optimize,
            )

            mozjpeg_out = mozjpeg_optimize(jpeg_original)
            if mozjpeg_out is None:
                _emit("[selftest] mozjpeg helper = UNAVAILABLE (回退 jpegtran)")
            else:
                _emit(f"[selftest] mozjpeg helper = OK size={len(mozjpeg_out)} bytes")
                # 截断一半：子进程可能被 libjpeg 的 exit() 杀死，主进程必须活着
                bad = jpeg_original[: len(jpeg_original) // 2]
                mozjpeg_optimize(bad)
                if mozjpeg_optimize(jpeg_original) is None:
                    _fail("截断 JPEG 之后 mozjpeg 子进程池没有恢复")
                    return 1
                _emit("[selftest] mozjpeg isolation = OK（截断 JPEG 未带走主进程）")
        except Exception as exc:
            # 非致命：jpegtran 是主路径，mozjpeg 只是提速路径
            _emit(f"[selftest] mozjpeg helper = UNAVAILABLE ({type(exc).__name__}: {exc})")

        # 5) 把 JPEG 产物落到指定目录，便于外部核对产物存在且非空
        out_dir = os.environ.get(OUT_ENV)
        if out_dir:
            out = Path(out_dir)
            out.mkdir(parents=True, exist_ok=True)
            dest = out / "selftest_out.jpg"
            dest.write_bytes(produced)
            _emit(f"[selftest] artifact={dest} size={dest.stat().st_size} bytes")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    window.close()
    _emit("[selftest] PASS")
    return 0


def _attach_parent_console() -> bool:
    """把 console=False 的 GUI 进程附加到父控制台，让 --cli 的输出可见。

    Windows 规则：GUI 子系统 exe 从 cmd 启动时不占控制台，print 到的
    stdout 无处可去。AttachConsole(ATTACH_PARENT_PROCESS) 挂回父控制台后，
    必须重开 stdout/stderr 指向 CONOUT$，Python 的 print 才能落到屏幕。
    双击启动时没有父控制台，返回 False（由调用方用弹窗提示）。
    """
    if sys.platform != "win32":
        return True
    # stdout 已有效（管道重定向 / 继承的控制台 / mintty pty）：直接用，
    # 不要 AttachConsole——对已连接控制台的进程调用会返回 ERROR_ACCESS_DENIED。
    if sys.stdout is not None:
        return True
    import ctypes

    kernel32 = ctypes.windll.kernel32
    # 双击 exe：无 stdout。若 Windows 控制台宿主已给进程分配了 conhost
    # （如从开始菜单的快捷方式带参数），重定向到 CONOUT$ 即可。
    ATTACH_PARENT_PROCESS = -1
    if not kernel32.AttachConsole(ATTACH_PARENT_PROCESS):
        return False
    # 标准句柄需重置，否则已有句柄值指向无效设备
    kernel32.SetStdHandle(-11, None)  # STD_OUTPUT_HANDLE
    kernel32.SetStdHandle(-12, None)  # STD_ERROR_HANDLE
    try:
        sys.stdout = open("CONOUT$", "w", encoding="utf-8", buffering=1, closefd=False)
        sys.stderr = open("CONOUT$", "w", encoding="utf-8", buffering=1, closefd=False)
    except OSError:
        return False
    return True


def main() -> int:
    """启动 GUI（或自检 / CLI），返回进程退出码。"""
    # 隔离的 mozjpeg 子进程入口：必须在 Qt / CLI / 自检之前处理。
    # 由 engines/mozjpeg_pool.py 拉起，参数全部走环境变量。
    if "--mozjpeg-helper" in sys.argv:
        from lossless_compressor.engines.mozjpeg_helper import main as helper_main

        return helper_main()

    from lossless_compressor.core.diagnostics import setup as setup_diagnostics

    setup_diagnostics()

    # 清理长期未使用的输出目录锁文件（持有中的会跳过，失败也不影响启动）
    try:
        from lossless_compressor.core.output import cleanup_stale_locks

        cleanup_stale_locks()
    except Exception:
        pass

    if "--cli" in sys.argv:
        if not _attach_parent_console():
            import ctypes

            ctypes.windll.user32.MessageBoxW(
                None,
                "CLI 模式需要从命令行启动。用法示例：\n\n"
                "LosslessCompressor.exe --cli D:\\photos --mode to-directory "
                "--dst D:\\out --target jxl",
                "无损图片压缩大师",
                0x10,
            )
            return 2
        from lossless_compressor.core.cli import run_cli

        try:
            return run_cli([a for a in sys.argv[1:] if a != "--cli"])
        finally:
            # 离开父控制台：避免打印残留冻结当前 shell 的提示符
            import ctypes

            ctypes.windll.kernel32.FreeConsole()

    if os.environ.get(SELFTEST_ENV) == "1":
        try:
            return _selftest()
        except Exception:
            # 窗口模式下 stderr 可能为 None：traceback 必须写进报告文件
            _emit(traceback.format_exc().rstrip("\n"), stream="both")
            _fail("自检过程抛出异常")
            return 1

    from PySide6.QtWidgets import QApplication

    from lossless_compressor.ui.main_window import MainWindow

    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    app.setApplicationName("无损图片压缩大师")
    window = MainWindow()
    window.show()
    code = int(app.exec())
    # 退出前主动停掉 mozjpeg 子进程，避免留下后台进程
    from lossless_compressor.engines.mozjpeg_pool import shutdown as shutdown_mozjpeg

    shutdown_mozjpeg()
    return code


if __name__ == "__main__":
    raise SystemExit(main())