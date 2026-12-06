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

    def fake_process_file(path, mode, dst_dir=None, backup_dir=None, level=2, write=True):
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
