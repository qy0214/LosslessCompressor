import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6.QtCore import Qt

from lossless_compressor.core.output import OutputMode
from lossless_compressor.core.pipeline import FileResult, status
from lossless_compressor.ui.table import COL_NAME, COL_SAVED, FileTableModel, ItemRow, human_size
from lossless_compressor.ui.worker import CompressWorker, png_semaphore, worker_threads


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    return app


def test_human_size():
    assert human_size(512) == "512 B"
    assert human_size(2048) == "2.0 KB"


def test_model_reports_headers(qapp):
    model = FileTableModel()
    assert model.columnCount() == 6
    assert model.headerData(0, Qt.Horizontal) == "文件名"
    assert model.headerData(0, Qt.Vertical) is None


def test_model_add_and_update_row(qapp):
    model = FileTableModel()
    model.add_row(ItemRow(path=Path("a.png"), fmt="png", original_size=1000, new_size=1000))
    assert model.rowCount() == 1
    model.update_row(0, ItemRow(path=Path("a.png"), fmt="png", original_size=1000, new_size=400, saved=600))
    assert model.data(model.index(0, COL_SAVED)) == "600 B  (60.0%)"


def test_model_remove_rows(qapp):
    model = FileTableModel()
    model.add_row(ItemRow(path=Path("a.png"), fmt="png", original_size=1000, new_size=400, saved=600))
    model.add_row(ItemRow(path=Path("b.png"), fmt="png", original_size=2000, new_size=1000, saved=1000))
    assert model.rowCount() == 2
    assert model.removeRows(0, 1) is True
    assert model.rowCount() == 1
    assert model.row_at(0) is not None
    assert model.row_at(0).path == Path("b.png")
    assert model.row_at(1) is None


def test_model_remove_rows_rejects_invalid_arguments(qapp):
    model = FileTableModel()
    model.add_row(ItemRow(path=Path("a.png"), fmt="png", original_size=1000, new_size=400, saved=600))
    assert model.removeRows(0, 0) is False
    assert model.removeRows(0, 2) is False
    assert model.removeRows(-1, 1) is False
    assert model.rowCount() == 1


def test_model_tooltip_role(qapp):
    model = FileTableModel()
    model.add_row(ItemRow(path=Path("a.png"), fmt="png", original_size=1000, new_size=400, saved=600, message="已跳过（非图片）"))
    assert model.data(model.index(0, COL_NAME), Qt.ToolTipRole) == "已跳过（非图片）"
    assert model.data(model.index(0, COL_NAME)) == "a.png"

    model.update_row(0, ItemRow(path=Path("a.png"), fmt="png", original_size=1000, new_size=400, saved=600))
    assert model.data(model.index(0, COL_NAME), Qt.ToolTipRole) == "a.png"


# ---------------------------------------------------------------------------
# 第 14 任务：后台任务执行器
# ---------------------------------------------------------------------------

def _write_png(path: Path, size=(32, 32)) -> Path:
    """写真实的小 PNG 文件（魔数合法，能被 oxipng 处理）。"""
    from tests.fixtures import encode, make_image

    path.write_bytes(encode(make_image("RGB", size), "PNG"))
    return path


def _spy(signal):
    from PySide6.QtTest import QSignalSpy

    return QSignalSpy(signal)


def _wait_for(spy, timeout_ms: int = 10000) -> bool:
    """等待 spy 收到至少一个信号，超时返回 False。

    信号由工作线程发出，跨线程连接是队列连接，必须由主线程的事件循环投递；
    PySide6 的 QSignalSpy.wait() 不会投递这种跨线程信号，
    因此这里手动驱动事件循环，并保留有限超时以免测试挂死。
    """
    import time

    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    deadline = time.monotonic() + timeout_ms / 1000.0
    while spy.count() == 0:
        if app is not None:
            app.processEvents()
        if time.monotonic() >= deadline:
            return spy.count() > 0
        time.sleep(0.005)
    return True


def _wait_rows(win, expected: int, timeout_ms: int = 10000) -> bool:
    """等待后台目录扫描把行数补到 expected（扫描在 QThread 里跑）。"""
    import time

    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    deadline = time.monotonic() + timeout_ms / 1000.0
    while win.model.rowCount() != expected:
        if app is not None:
            app.processEvents()
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.005)
    return True


def test_worker_thread_counts_are_sane():
    assert worker_threads() >= 1
    assert png_semaphore() >= 1
    assert png_semaphore() <= worker_threads()


def test_worker_empty_batch_emits_finished_once(qapp):
    worker = CompressWorker()
    fin = _spy(worker.finished)

    worker.start([], OutputMode.OVERWRITE)

    assert fin.count() == 1


def test_worker_runs_real_png_task(qapp, tmp_path):
    src = _write_png(tmp_path / "a.png")
    worker = CompressWorker()
    done = _spy(worker.file_done)
    prog = _spy(worker.progress)
    fin = _spy(worker.finished)

    worker.start([(0, src)], OutputMode.OVERWRITE)

    # 必须设置有限超时，避免测试挂死
    assert _wait_for(fin, 10000), "finished 未在超时内发出"
    assert fin.count() == 1

    assert done.count() == 1
    args = done.at(0)
    assert args[0] == 0
    result = args[1]
    assert isinstance(result, FileResult)
    assert result.path == src
    # 必须是真正的成功：引擎缺失或压缩抛错都不算通过
    assert result.status == status.OK, result.message
    # 输出文件存在且非空
    assert src.exists()
    assert src.stat().st_size > 0
    assert src.stat().st_size == result.new_size

    assert prog.count() == 1
    pargs = prog.at(0)
    assert pargs[0] == 1
    assert pargs[1] == 1


def test_worker_cancel_still_emits_finished_once(qapp, tmp_path):
    files = [_write_png(tmp_path / f"p{i}.png") for i in range(8)]
    worker = CompressWorker()
    prog = _spy(worker.progress)
    fin = _spy(worker.finished)

    items = [(i, p) for i, p in enumerate(files)]
    worker.start(items, OutputMode.OVERWRITE)
    worker.cancel()

    assert _wait_for(fin, 10000), "取消后 finished 未发出"

    # 取消后 finished 仍然要发，且只发一次
    assert fin.count() == 1, "取消后 finished 重复发出"

    # 被取消的任务计入完成数，进度最终到达总数
    assert prog.count() >= 1
    last = prog.at(prog.count() - 1)
    assert last[0] == len(items)
    assert last[1] == len(items)


def test_worker_task_exception_does_not_stall_batch(qapp):
    """单个任务抛异常时，整批仍要正常收尾（否则界面永久卡死）。"""
    worker = CompressWorker()
    done = _spy(worker.file_done)
    prog = _spy(worker.progress)
    fin = _spy(worker.finished)

    # 路径含 NUL：open() 抛 ValueError，且不会被 detect_format 的 OSError 捕获
    bad = Path("bad\x00name.png")
    worker.start([(0, bad)], OutputMode.OVERWRITE)

    assert _wait_for(fin, 10000), "任务异常导致整批卡死，finished 未发出"
    assert fin.count() == 1
    assert done.count() == 1
    assert prog.count() == 1

    result = done.at(0)[1]
    assert isinstance(result, FileResult)
    assert result.status == status.FAILED


def test_worker_cancel_then_restart_does_not_revive_canceled_tasks(qapp, tmp_path, monkeypatch):
    """取消后立刻重启，已取消批次的任务不得复活（数据安全红线）。

    用一批阻塞任务占满线程池，保证 A 批在 cancel() 时还排在队列里；
    若取消标志是全局共享的，start() 会把它重置，A 批任务就会复活并改写用户文件。
    """
    import threading

    from lossless_compressor.ui import worker as worker_mod

    batch_a = [_write_png(tmp_path / f"a{i}.png") for i in range(4)]
    batch_b = [_write_png(tmp_path / f"b{i}.png") for i in range(2)]
    blockers = [
        _write_png(tmp_path / f"blocker{i}.png")
        for i in range(worker_mod.worker_threads())
    ]

    calls = []
    real_process_file = worker_mod.process_file
    gate = threading.Event()

    def fake_process_file(
        path, mode, dst_dir=None, backup_dir=None, level=2, write=True,
        target_fmt=None, root=None, quality=90, fmt=None,
    ):
        calls.append(Path(path))
        if Path(path).name.startswith("blocker"):
            # 占住工作线程，让后续批次的任务只能排队
            gate.wait(20)
            return FileResult(
                path=Path(path),
                fmt="png",
                original_size=0,
                new_size=0,
                saved=0,
                status=status.OK,
                message="blocker",
            )
        return real_process_file(
            path,
            mode,
            dst_dir=dst_dir,
            backup_dir=backup_dir,
            level=level,
            write=write,
            target_fmt=target_fmt,
            root=root,
            quality=quality,
            fmt=fmt,
        )

    monkeypatch.setattr(worker_mod, "process_file", fake_process_file)

    worker = CompressWorker()
    done = _spy(worker.file_done)
    fin = _spy(worker.finished)

    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in batch_a}

    # 1) 占满线程池
    worker.start([(i, p) for i, p in enumerate(blockers)], OutputMode.OVERWRITE)
    # 2) 提交 A 批后立即取消
    worker.start([(i, p) for i, p in enumerate(batch_a)], OutputMode.OVERWRITE)
    worker.cancel()
    # 3) 立刻重启 B 批
    worker.start([(i, p) for i, p in enumerate(batch_b)], OutputMode.OVERWRITE)

    gate.set()

    assert _wait_for(fin, 20000), "重启后的批次未在超时内结束"
    # 只有当前批次发出 finished：被取代的 A 批 drain 时静默结算
    assert fin.count() == 1, "finished 应恰好一次"

    # A 批文件内容与 mtime 都没被改动
    for p in batch_a:
        assert p.read_bytes() == before[p][0], f"{p.name} 内容被改动"
        assert p.stat().st_mtime_ns == before[p][1], f"{p.name} 的 mtime 被改动"
    # A 批任务从未进入处理流程
    assert [c for c in calls if c in batch_a] == []

    # B 批正常完成
    assert done.count() == len(batch_b)
    for i in range(len(batch_b)):
        result = done.at(i)[1]
        assert isinstance(result, FileResult)
        assert result.status == status.OK, result.message
    for p in batch_b:
        assert p.exists()
        assert p.stat().st_size > 0


# ---------------------------------------------------------------------------
# 第 15 任务：主窗口与前后对比预览
# ---------------------------------------------------------------------------

def _pump(ms: int = 400, until=None) -> None:
    """继续驱动事件循环。

    QSignalSpy 在信号发出的线程里就记下了信号，而窗口槽函数是队列连接，
    必须在主线程里再泵一遍事件，队列中的槽才会真正执行完。

    until 不为 None 时泵到条件成立为止（最多 ms 毫秒），
    避免固定时长在慢机上产生假阴性。
    """
    import time

    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    deadline = time.monotonic() + ms / 1000.0
    while True:
        if app is not None:
            app.processEvents()
        if until is not None and until():
            return
        if time.monotonic() >= deadline:
            return
        time.sleep(0.005)


def _pump_row(win, index: int, ms: int = 4000) -> None:
    """泵事件直到该行不再是「待处理」。"""
    def done() -> bool:
        row = win.model.row_at(index)
        return row is not None and row.status != "待处理"

    _pump(ms, until=done)


def _write_png_bytes(path: Path, variant: int = 0, size=(64, 64)) -> bytes:
    from tests.fixtures import encode, make_image

    data = encode(make_image("RGB", size, variant=variant), "PNG")
    path.write_bytes(data)
    return data


def test_main_window_adds_paths_and_scans_folders_recursively(qapp, tmp_path):
    from lossless_compressor.ui.main_window import MainWindow

    src = tmp_path / "a.png"
    _write_png_bytes(src)
    nested_dir = tmp_path / "sub" / "deep"
    nested_dir.mkdir(parents=True)
    nested = nested_dir / "b.png"
    _write_png_bytes(nested, variant=1)
    note = tmp_path / "note.txt"
    note.write_text("not an image", encoding="utf-8")

    win = MainWindow()
    win.add_paths([src, tmp_path])

    # 同一个文件不重复入表；文件夹里的非图片不进入列表
    assert _wait_rows(win, 2), win.model.rowCount()
    names = {win.model.row_at(i).path.name for i in range(win.model.rowCount())}
    assert names == {"a.png", "b.png"}
    assert all(
        win.model.row_at(i).status == "待处理" for i in range(win.model.rowCount())
    )

    win.close()


def test_folder_scan_batches_large_directory_and_ignores_non_images(qapp, tmp_path):
    """超过单批上限的目录也只显示图片，且批量入表不丢行。"""
    from lossless_compressor.ui.main_window import MainWindow
    from lossless_compressor.ui.scanner import BATCH_SIZE
    from tests.fixtures import encode, make_image

    data = encode(make_image("RGB", (16, 16)), "PNG")
    total = BATCH_SIZE + 20
    for index in range(total):
        (tmp_path / f"{index:04d}.png").write_bytes(data)
    for index in range(10):
        (tmp_path / f"note{index}.txt").write_text("not an image", encoding="utf-8")

    win = MainWindow()
    win.add_paths([tmp_path])

    assert _wait_rows(win, total), win.model.rowCount()
    assert all(win.model.row_at(i).fmt == "png" for i in range(total))

    win.close()


def test_main_window_marks_non_image_and_never_touches_it(qapp, tmp_path):
    from lossless_compressor.ui.main_window import MainWindow

    note = tmp_path / "note.txt"
    note.write_text("not an image", encoding="utf-8")
    before_hash = note.read_bytes()
    before_mtime = note.stat().st_mtime_ns

    png = tmp_path / "ok.png"
    _write_png_bytes(png)

    win = MainWindow()
    win.add_paths([note])

    row = win.model.row_at(0)
    assert row is not None
    assert row.status == status.SKIPPED_NOT_IMAGE
    assert "非图片" in row.message

    # 非图片不进入压缩流程，内容与 mtime 都不变
    win.add_paths([png])
    fin = _spy(win.worker.finished)
    win.start()
    assert _wait_for(fin, 10000), "finished 未在超时内发出"
    _pump_row(win, 1)
    assert note.read_bytes() == before_hash
    assert note.stat().st_mtime_ns == before_mtime
    assert win.model.row_at(0).status == status.SKIPPED_NOT_IMAGE

    win.close()


def test_main_window_backup_mode_end_to_end(qapp, tmp_path):
    from lossless_compressor.ui.main_window import MainWindow

    src = tmp_path / "a.png"
    original = _write_png_bytes(src, size=(128, 128))

    win = MainWindow()
    win.add_paths([src])

    # 默认就是最安全的「自动备份」
    assert win._output_mode() is OutputMode.OVERWRITE_WITH_BACKUP

    fin = _spy(win.worker.finished)
    win.start()
    assert _wait_for(fin, 20000), "finished 未在超时内发出"
    _pump_row(win, 0)

    row = win.model.row_at(0)
    assert row.status == status.OK, row.message

    # 成功判定：输出文件存在且非空
    assert src.exists()
    assert src.stat().st_size > 0

    # 备份目录里有原图
    backup = tmp_path / "_backup" / "a.png"
    assert backup.is_file()
    assert backup.stat().st_size > 0
    assert backup.read_bytes() == original

    # 统计：已处理数、成功数、总节省字节与百分比
    stats = win.stats_label.text()
    assert "已处理 1" in stats
    assert "成功 1" in stats
    assert "节省" in stats

    # finished 之后「开始压缩」才重新可用
    assert win.act_start.isEnabled()
    assert not win.act_cancel.isEnabled()

    win.close()


def test_main_window_converts_to_webp_into_output_directory(qapp, tmp_path):
    from lossless_compressor.core.verify import verify_lossless
    from lossless_compressor.ui.main_window import MainWindow

    src = tmp_path / "a.png"
    original = _write_png_bytes(src)
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    win = MainWindow()
    win.add_paths([src])

    # 选 WebP：必须自动切到「输出到新目录」
    win.fmt_combo.setCurrentIndex(2)
    assert win._target_fmt() == "webp"
    assert win._output_mode() is OutputMode.TO_DIRECTORY
    win.set_output_dir(out_dir)

    fin = _spy(win.worker.finished)
    win.start()
    assert _wait_for(fin, 20000), "finished 未在超时内发出"
    _pump_row(win, 0)

    row = win.model.row_at(0)
    assert row.status == status.OK, row.message

    produced = out_dir / "a.webp"
    assert produced.is_file()
    assert produced.stat().st_size > 0

    # 像素必须与源图完全一致
    check = verify_lossless(original, produced.read_bytes())
    assert check.identical, check.reason

    # 跨格式转换不得改动原文件
    assert src.read_bytes() == original

    win.close()


def test_main_window_preview_shows_real_original_and_result(qapp, tmp_path):
    """对比预览必须给出真实的“原图 vs 结果图”（澄清 6）。"""
    from lossless_compressor.ui.main_window import MainWindow

    src = tmp_path / "a.png"
    _write_png_bytes(src, size=(128, 128))

    win = MainWindow()
    win.add_paths([src])
    fin = _spy(win.worker.finished)
    win.start()
    assert _wait_for(fin, 20000), "finished 未在超时内发出"
    _pump_row(win, 0)

    row = win.model.row_at(0)
    assert row.status == status.OK, row.message

    dialog, widget = win._build_preview_dialog(0, row)
    try:
        # 备份模式：原图取自 _backup，结果图取自当前文件
        assert widget.caption.text() == "像素完全一致"
        pixmap = widget.canvas.pixmap()
        assert pixmap is not None and not pixmap.isNull()
    finally:
        dialog.close()

    win.close()


def test_comparison_widget_reports_identical_pixels(qapp):
    from tests.fixtures import encode, make_image

    from lossless_compressor.ui.preview import ComparisonWidget

    data = encode(make_image("RGB", (32, 32)), "PNG")
    widget = ComparisonWidget()
    widget.set_images(data, data)

    assert widget.caption.text() == "像素完全一致"
    pixmap = widget.canvas.pixmap()
    assert pixmap is not None
    assert not pixmap.isNull()


def test_comparison_widget_reports_pixel_difference(qapp):
    from tests.fixtures import encode, make_image

    from lossless_compressor.ui.preview import ComparisonWidget

    left = encode(make_image("RGB", (32, 32), variant=0), "PNG")
    right = encode(make_image("RGB", (32, 32), variant=7), "PNG")
    widget = ComparisonWidget()
    widget.set_images(left, right)

    assert widget.caption.text() == "存在像素差异"
    pixmap = widget.canvas.pixmap()
    assert pixmap is not None
    assert not pixmap.isNull()


def test_main_window_warns_when_output_directory_missing(qapp, tmp_path):
    from lossless_compressor.ui.main_window import MainWindow

    src = tmp_path / "a.png"
    _write_png_bytes(src)

    win = MainWindow()
    win.add_paths([src])
    win.mode_combo.setCurrentIndex(1)  # 输出到新目录
    assert win._output_mode() is OutputMode.TO_DIRECTORY

    warnings = []
    win._warn = lambda text: warnings.append(text)

    win.start()

    assert warnings, "未指定输出目录时必须给出明确提示"
    assert "输出目录" in warnings[0]
    # 没有开始处理，状态仍是待处理
    assert win.model.row_at(0).status == "待处理"

    win.close()


def test_main_window_refuses_conversion_with_overwrite_mode(qapp, tmp_path):
    from lossless_compressor.ui.main_window import MainWindow

    src = tmp_path / "a.png"
    _write_png_bytes(src)

    win = MainWindow()
    win.add_paths([src])
    win.fmt_combo.setCurrentIndex(2)  # WebP，自动切到输出到新目录
    win.mode_combo.setCurrentIndex(0)  # 手动切回覆盖原文件

    warnings = []
    win._warn = lambda text: warnings.append(text)

    win.start()

    assert warnings, "跨格式转换覆盖原文件时必须给出明确提示"
    assert "不能覆盖原文件" in warnings[0]
    assert win.model.row_at(0).status == "待处理"

    win.close()


def test_main_window_cancel_keeps_start_disabled_until_finished(qapp, tmp_path):
    from lossless_compressor.ui.main_window import MainWindow

    files = [tmp_path / f"p{i}.png" for i in range(6)]
    for f in files:
        _write_png_bytes(f, size=(128, 128))

    win = MainWindow()
    win.add_paths(files)

    fin = _spy(win.worker.finished)
    win.start()
    assert not win.act_start.isEnabled()

    win.cancel()

    # 取消后立刻不能重新开始，必须等 finished
    assert not win.act_start.isEnabled()
    assert not win.act_cancel.isEnabled()

    assert _wait_for(fin, 20000), "取消后 finished 未发出"
    _pump()
    assert win.act_start.isEnabled()

    win.close()


def test_app_main_is_callable(qapp, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from lossless_compressor import app as app_mod

    monkeypatch.setattr(QApplication, "exec", lambda self: 0)
    assert app_mod.main() == 0


# ---------------------------------------------------------------------------
# 修复轮次 1：评审问题回归测试
# ---------------------------------------------------------------------------

def test_main_window_output_directory_keeps_relative_structure(qapp, tmp_path):
    """Critical-1 回归：输出到新目录必须保留原目录结构。

    不同子目录下的同名文件不能写到同一个目标（会互相覆盖，导致数据丢失），
    也不能因为共用同一个 .tmp 名而并发互撞。
    """
    from lossless_compressor.core.verify import verify_lossless
    from lossless_compressor.ui.main_window import MainWindow

    root = tmp_path / "root"
    (root / "a").mkdir(parents=True)
    (root / "b").mkdir(parents=True)
    src_a = root / "a" / "same.png"
    src_b = root / "b" / "same.png"
    data_a = _write_png_bytes(src_a, variant=0, size=(128, 128))
    data_b = _write_png_bytes(src_b, variant=3, size=(128, 128))

    out_dir = tmp_path / "out"
    out_dir.mkdir()

    win = MainWindow()
    win.add_paths([root])
    assert _wait_rows(win, 2), win.model.rowCount()
    win.mode_combo.setCurrentIndex(1)  # 输出到新目录
    win.set_output_dir(out_dir)

    fin = _spy(win.worker.finished)
    win.start()
    assert _wait_for(fin, 20000), "finished 未在超时内发出"
    _pump_row(win, 0)

    for i in range(2):
        row = win.model.row_at(i)
        assert row.status == status.OK, row.message

    # 两个输出各在各的子目录里，没有被压平到同一个文件
    out_a = out_dir / "a" / "same.png"
    out_b = out_dir / "b" / "same.png"
    assert out_a.is_file(), "缺少 out/a/same.png"
    assert out_b.is_file(), "缺少 out/b/same.png"
    assert out_a.stat().st_size > 0
    assert out_b.stat().st_size > 0

    check_a = verify_lossless(data_a, out_a.read_bytes())
    assert check_a.identical, check_a.reason
    check_b = verify_lossless(data_b, out_b.read_bytes())
    assert check_b.identical, check_b.reason

    # 源文件本身未被改动
    assert src_a.read_bytes() == data_a
    assert src_b.read_bytes() == data_b

    # 预览路径必须与实际写盘路径一致
    row_a = win.model.row_at(0)
    row_b = win.model.row_at(1)
    assert win._output_path(0, row_a) == out_a
    assert win._output_path(1, row_b) == out_b

    win.close()


def test_main_window_preview_keeps_original_when_row_not_written(qapp, tmp_path):
    """Important-1 回归：备份模式下处理失败/不支持的行，原图仍在源路径。"""
    from lossless_compressor.ui.main_window import MainWindow

    svg = tmp_path / "vector.svg"
    svg.write_bytes(
        b'<?xml version="1.0"?>\n<svg xmlns="http://www.w3.org/2000/svg" '
        b'width="4" height="4"></svg>\n'
    )
    before = svg.read_bytes()

    win = MainWindow()
    win.add_paths([svg])
    fin = _spy(win.worker.finished)
    win.start()
    assert _wait_for(fin, 10000), "finished 未在超时内发出"
    _pump_row(win, 0)

    row = win.model.row_at(0)
    assert row.status in (status.UNSUPPORTED, status.FAILED), row.status
    assert svg.read_bytes() == before, "未写盘的行不应改动源文件"

    produced, original, note = win._preview_data(0, row)
    assert original == before, "未写盘的行应能取到原图"
    assert note == "", note

    win.close()


def test_main_window_preview_keeps_original_in_to_directory_mode(qapp, tmp_path):
    """Important-1 回归：输出到新目录时源文件未被改写，仍是原图。"""
    from lossless_compressor.ui.main_window import MainWindow

    src = tmp_path / "a.png"
    original_bytes = _write_png_bytes(src, size=(128, 128))
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    win = MainWindow()
    win.add_paths([src])
    win.mode_combo.setCurrentIndex(1)  # 输出到新目录
    win.set_output_dir(out_dir)

    fin = _spy(win.worker.finished)
    win.start()
    assert _wait_for(fin, 20000), "finished 未在超时内发出"
    _pump_row(win, 0)

    row = win.model.row_at(0)
    assert row.status == status.OK, row.message

    produced, original, note = win._preview_data(0, row)
    assert original == original_bytes
    assert note == "", note
    assert produced == (out_dir / "a.png").read_bytes()

    win.close()


def test_main_window_preview_reports_overwritten_in_overwrite_mode(qapp, tmp_path):
    """Important-1 回归：覆盖模式且真的写了盘时，才提示原图已被覆盖。"""
    from lossless_compressor.ui.main_window import MainWindow

    src = tmp_path / "a.png"
    _write_png_bytes(src, size=(128, 128))

    win = MainWindow()
    win.add_paths([src])
    win.mode_combo.setCurrentIndex(0)  # 覆盖原文件

    fin = _spy(win.worker.finished)
    win.start()
    assert _wait_for(fin, 20000), "finished 未在超时内发出"
    _pump_row(win, 0)

    row = win.model.row_at(0)
    assert row.status == status.OK, row.message
    assert row.saved > 0, "该样本应可压缩，才能触发覆盖写盘"

    produced, original, note = win._preview_data(0, row)
    assert original is None
    assert "原图已被覆盖" in note

    win.close()


def test_main_window_skips_backup_directories_on_reimport(qapp, tmp_path):
    """Important-2 回归：递归导入不得把 _backup 里的备份副本当成新输入。"""
    from lossless_compressor.ui.main_window import MainWindow

    root = tmp_path / "root"
    root.mkdir()
    src = root / "p.png"
    _write_png_bytes(src, size=(128, 128))

    win = MainWindow()
    win.add_paths([root])
    assert _wait_rows(win, 1), win.model.rowCount()
    fin = _spy(win.worker.finished)
    win.start()
    assert _wait_for(fin, 20000), "finished 未在超时内发出"
    _pump_row(win, 0)
    assert (root / "_backup" / "p.png").is_file(), "备份文件未生成"

    win2 = MainWindow()
    win2.add_paths([root])
    assert _wait_rows(win2, 1), win2.model.rowCount()
    paths = [win2.model.row_at(i).path for i in range(win2.model.rowCount())]
    assert win2.model.rowCount() == 1, [str(p) for p in paths]
    assert all("_backup" not in p.parts for p in paths), [str(p) for p in paths]

    win.close()
    win2.close()


def test_main_window_reports_no_pending_before_missing_directory(qapp, tmp_path):
    """M1 回归：空列表时应先提示「没有待处理的文件」，而不是输出目录问题。"""
    from lossless_compressor.ui.main_window import MainWindow

    win = MainWindow()
    warnings = []
    win._warn = lambda text: warnings.append(text)
    win.mode_combo.setCurrentIndex(1)  # 输出到新目录，但未指定目录

    win.start()

    assert warnings == ["没有待处理的文件"]

    win.close()


def test_main_window_export_report_after_batch(qapp, tmp_path, monkeypatch):
    """批次结束后「导出报告」可用，导出的 Markdown 含全部行与汇总。"""
    from lossless_compressor.ui.main_window import MainWindow

    src_ok = tmp_path / "ok.png"
    _write_png_bytes(src_ok, size=(96, 96))
    src_bad = tmp_path / "broken.txt"
    src_bad.write_bytes(b"not an image")

    win = MainWindow()
    win.add_paths([src_ok, src_bad])

    # 批次开始前不可导出
    assert win.act_export.isEnabled() is False

    fin = _spy(win.worker.finished)
    win.start()
    assert _wait_for(fin, 20000), "finished 未在超时内发出"
    _pump_row(win, 0)

    # 批次结束后有结果行即可导出（含失败/跳过行）
    assert win.act_export.isEnabled() is True

    target = tmp_path / "report.md"
    monkeypatch.setattr(
        "lossless_compressor.ui.main_window.QFileDialog.getSaveFileName",
        lambda *a, **k: (str(target), "Markdown (*.md)"),
    )
    win._on_export_report()

    text = target.read_text(encoding="utf-8")
    assert "# 无损压缩批次报告" in text
    assert "ok.png" in text and "broken.txt" in text
    assert "## 汇总" in text and "## 逐文件明细" in text
    # 非图片跳过行在报告中有标注
    assert "非图片" in text

    # 清空列表后导出不可用
    win.clear_list()
    assert win.act_export.isEnabled() is False


def test_main_window_export_report_after_batch(qapp, tmp_path, monkeypatch):
    """批次结束后「导出报告」可用，导出的 Markdown 含全部行与汇总。"""
    from lossless_compressor.ui.main_window import MainWindow

    src_ok = tmp_path / "ok.png"
    _write_png_bytes(src_ok, size=(96, 96))
    src_bad = tmp_path / "broken.txt"
    src_bad.write_bytes(b"not an image")

    win = MainWindow()
    win.add_paths([src_ok, src_bad])

    # 批次开始前不可导出
    assert win.act_export.isEnabled() is False

    fin = _spy(win.worker.finished)
    win.start()
    assert _wait_for(fin, 20000), "finished 未在超时内发出"
    _pump_row(win, 0)

    # 批次结束后有结果行即可导出（含失败/跳过行）
    assert win.act_export.isEnabled() is True

    target = tmp_path / "report.md"
    monkeypatch.setattr(
        "lossless_compressor.ui.main_window.QFileDialog.getSaveFileName",
        lambda *a, **k: (str(target), "Markdown (*.md)"),
    )
    win._on_export_report()

    text = target.read_text(encoding="utf-8")
    assert "# 无损压缩批次报告" in text
    assert "ok.png" in text and "broken.txt" in text
    assert "## 汇总" in text and "## 逐文件明细" in text
    # 非图片跳过行在报告中有标注
    assert "非图片" in text

    # 清空列表后导出不可用
    win.clear_list()
    assert win.act_export.isEnabled() is False


def test_debug_rows_after_batch(qapp, tmp_path):
    """临时调试：批次后行的状态。"""
    src_ok = tmp_path / "ok.png"
    _write_png_bytes(src_ok)
    src_bad = tmp_path / "broken.txt"
    src_bad.write_bytes(b"not an image")

    from lossless_compressor.ui.main_window import MainWindow

    win = MainWindow()
    win.add_paths([src_ok, src_bad])
    print("\nAFTER ADD:", win.model.rowCount(), flush=True)
    for i in range(win.model.rowCount()):
        r = win.model.row_at(i)
        print("  row", i, r.path.name, repr(r.status), flush=True)

    fin = _spy(win.worker.finished)
    fd = _spy(win.worker.file_done)
    pg = _spy(win.worker.progress)
    win.start()
    assert _wait_for(fin, 20000), "timeout"

    import time as _t
    deadline = _t.monotonic() + 3
    from PySide6.QtWidgets import QApplication
    while _t.monotonic() < deadline:
        QApplication.instance().processEvents()
        _t.sleep(0.01)
    print("SPY file_done:", fd.count(), "progress:", pg.count(), "finished:", fin.count(), flush=True)
    print("AFTER BATCH:", win.model.rowCount(), flush=True)
    for i in range(win.model.rowCount()):
        r = win.model.row_at(i)
        print("  row", i, r.path.name, repr(r.status), flush=True)
    print("COLLECT:", [(str(r.path), r.status) for r in win._collect_report_rows()], flush=True)


def test_main_window_shows_running_status_mid_batch(qapp, tmp_path, monkeypatch):
    """实时进度：任务开始时行状态变「压缩中…」，完成后被结果覆盖。"""
    import time as _time

    from lossless_compressor.ui import worker as worker_module
    from lossless_compressor.ui.main_window import MainWindow

    src = tmp_path / "a.png"
    _write_png_bytes(src, size=(96, 96))

    def slow_process_file(path, *args, **kwargs):
        _time.sleep(0.4)  # 人为放慢：给主线程抓瞬态留窗口
        return worker_module.process_file.__wrapped__(path, *args, **kwargs) if hasattr(
            worker_module.process_file, "__wrapped__"
        ) else _real_process_file(path, *args, **kwargs)

    _real_process_file = worker_module.process_file
    monkeypatch.setattr(worker_module, "process_file", slow_process_file)

    win = MainWindow()
    win.add_paths([src])
    fin = _spy(win.worker.finished)
    win.start()

    # 批次进行中：泵事件并抓行状态
    saw_running = False
    from PySide6.QtWidgets import QApplication
    deadline = _time.monotonic() + 5
    while _time.monotonic() < deadline:
        QApplication.instance().processEvents()
        row = win.model.row_at(0)
        if row is not None and row.status == "压缩中…":
            saw_running = True
            break
        if fin.count():
            break
        _time.sleep(0.02)

    assert saw_running, "批次进行中应该能看到「压缩中…」实时状态"

    assert _wait_for(fin, 20000)
    _pump_row(win, 0)
    assert win.model.row_at(0).status == status.OK


def test_main_window_settings_persist(qapp, tmp_path, monkeypatch):
    """设置持久化：修改配置 -> 关窗保存 -> 新窗口恢复。"""
    from PySide6.QtCore import QSettings

    from lossless_compressor.ui.main_window import MainWindow

    # conftest 已把 LOSSLESS_COMPRESSOR_SETTINGS 指到本测试的 tmp_path，
    # 天然隔离；再清一次保证从零开始
    QSettings().clear()

    win = MainWindow()
    win.mode_combo.setCurrentIndex(0)  # 覆盖原文件
    win.set_output_dir(str(tmp_path / "custom_out"))
    win.skip_done_check.setChecked(False)
    win._save_settings()

    # 新窗口应恢复
    win2 = MainWindow()
    try:
        assert win2.mode_combo.currentIndex() == 0
        assert win2._dst_dir == tmp_path / "custom_out"
        assert win2.skip_done_check.isChecked() is False
    finally:
        # 清理本测试的设置文件（ini 已由 conftest 隔离到 tmp_path）
        QSettings().clear()
