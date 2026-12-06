"""主窗口：文件列表、输出策略、进度统计与压缩前后对比。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableView,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from ..core.convert import available_targets
from ..core.detect import FORMAT_EXTENSIONS, detect_format
from ..core.output import OutputMode
from ..core.pipeline import status
from .preview import ComparisonWidget
from .table import FileTableModel, ItemRow, human_size
from .worker import CompressWorker

# 待处理行的状态文字。
STATUS_PENDING = "待处理"

# 输出模式选项：(显示文字, 模式)
OUTPUT_MODE_ITEMS = (
    ("覆盖原文件", OutputMode.OVERWRITE),
    ("输出到新目录", OutputMode.TO_DIRECTORY),
    ("自动备份（原文件存入 _backup/）", OutputMode.OVERWRITE_WITH_BACKUP),
)

# 输出格式选项：(显示文字, 目标格式)。None 表示保持原格式。
TARGET_FMT_ITEMS = (
    ("保持原格式", None),
    ("PNG", "png"),
    ("WebP", "webp"),
    ("AVIF（需 libavif，未安装时禁用）", "avif"),
    ("JPEG（有损）", "jpeg"),
)

BACKUP_DIR_NAME = "_backup"


class MainWindow(QMainWindow):
    """主窗口。"""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("无损图片压缩大师")
        self.resize(960, 640)

        self.model = FileTableModel(self)
        self.view = QTableView()
        self.view.setModel(self.model)
        self.view.setSelectionBehavior(QTableView.SelectRows)
        self.view.doubleClicked.connect(self._on_double_click)

        self._dst_dir: Path | None = None
        self._known_paths: set[str] = set()
        # 行号 -> 该行实际使用的输出上下文（模式/目录/目标格式）。
        # 记录下来，预览时才能反映“当时是怎么处理的”，而不是当前界面上的设置。
        self._jobs: dict[int, tuple[OutputMode, Path | None, str | None]] = {}

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress_label = QLabel("已处理 0 / 0")
        self.stats_label = QLabel("已处理 0 | 成功 0 | 节省 0 B (0.0%)")

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.addWidget(self.view)
        layout.addWidget(self._build_options())
        layout.addWidget(self.progress)
        bottom = QHBoxLayout()
        bottom.addWidget(self.progress_label)
        bottom.addStretch(1)
        bottom.addWidget(self.stats_label)
        layout.addLayout(bottom)
        self.setCentralWidget(central)

        self._build_toolbar()

        self.worker = CompressWorker(self)
        self.worker.file_done.connect(self._on_file_done)
        self.worker.progress.connect(self._on_progress)
        self.worker.finished.connect(self._on_finished)

        self.setAcceptDrops(True)
        self.statusBar().showMessage("就绪")

    # -- 界面构建 ---------------------------------------------------------
    def _build_toolbar(self) -> None:
        bar = QToolBar("主工具栏")
        self.addToolBar(bar)

        act_add = QAction("添加文件", self)
        act_add.triggered.connect(self._on_add_files)
        bar.addAction(act_add)

        act_dir = QAction("添加文件夹", self)
        act_dir.triggered.connect(self._on_add_folder)
        bar.addAction(act_dir)

        bar.addSeparator()

        self.act_start = QAction("开始压缩", self)
        self.act_start.triggered.connect(self.start)
        bar.addAction(self.act_start)

        self.act_cancel = QAction("停止", self)
        self.act_cancel.triggered.connect(self.cancel)
        self.act_cancel.setEnabled(False)
        bar.addAction(self.act_cancel)

        act_clear = QAction("清空列表", self)
        act_clear.triggered.connect(self.clear_list)
        bar.addAction(act_clear)

    def _build_options(self) -> QWidget:
        """输出模式 / 输出目录 / 输出格式。"""
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)

        row.addWidget(QLabel("输出模式"))
        self.mode_combo = QComboBox()
        for text, mode in OUTPUT_MODE_ITEMS:
            self.mode_combo.addItem(text, mode)
        self.mode_combo.setCurrentIndex(
            [m for _, m in OUTPUT_MODE_ITEMS].index(OutputMode.OVERWRITE_WITH_BACKUP)
        )
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        row.addWidget(self.mode_combo)

        row.addWidget(QLabel("目标目录"))
        self.dst_button = QPushButton("选择目录…")
        self.dst_button.clicked.connect(self._on_choose_dst_dir)
        row.addWidget(self.dst_button)
        self.dst_label = QLabel("（未指定）")
        row.addWidget(self.dst_label)

        row.addWidget(QLabel("输出格式"))
        self.fmt_combo = QComboBox()
        available = available_targets()
        for text, target in TARGET_FMT_ITEMS:
            self.fmt_combo.addItem(text, target)
            index = self.fmt_combo.count() - 1
            if target is not None and target not in available:
                item = self.fmt_combo.model().item(index)
                item.setEnabled(False)
                item.setToolTip(
                    f"{text}：当前环境不可用（缺少 {target} 原生支持），已禁用"
                )
        self.fmt_combo.currentIndexChanged.connect(self._on_target_changed)
        row.addWidget(self.fmt_combo)

        row.addStretch(1)
        self._on_mode_changed(self.mode_combo.currentIndex())
        return box

    # -- 提示（可被测试覆写） ---------------------------------------------
    def _warn(self, text: str) -> None:
        """阻塞式提示。测试里替换本方法以避免弹窗。"""
        QMessageBox.warning(self, "提示", text)

    def _info(self, text: str) -> None:
        """非阻塞提示，落在状态栏。"""
        self.statusBar().showMessage(text)

    # -- 文件导入 ---------------------------------------------------------
    def add_paths(self, paths) -> None:
        """导入文件与目录（目录递归扫描）。非图片会被标记为跳过。"""
        for path in paths:
            path = Path(path)
            if path.is_dir():
                for child in sorted(path.rglob("*")):
                    if child.is_file():
                        self._add_one(child)
            elif path.is_file():
                self._add_one(path)

    def _add_one(self, path: Path) -> None:
        # 同一个文件不重复入表（重复处理会二次改写同一文件）
        try:
            key = str(path.resolve())
        except OSError:
            key = str(path)
        if key in self._known_paths:
            return
        self._known_paths.add(key)

        fmt = detect_format(path)
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        if fmt is None:
            # 非图片绝不进入压缩流程，只标记跳过
            self.model.add_row(ItemRow(
                path=path, fmt="", original_size=size, new_size=size, saved=0,
                status=status.SKIPPED_NOT_IMAGE, message="已跳过（非图片）",
            ))
        else:
            self.model.add_row(ItemRow(
                path=path, fmt=fmt, original_size=size, new_size=size, saved=0,
                status=STATUS_PENDING, message="",
            ))

    def clear_list(self) -> None:
        self.model.removeRows(0, self.model.rowCount())
        self._known_paths.clear()
        self._jobs.clear()
        self.progress.setRange(0, 0)
        self.progress.setValue(0)
        self.progress_label.setText("已处理 0 / 0")
        self._update_stats()
        self._info("列表已清空")

    # -- 输出选项 ---------------------------------------------------------
    def _output_mode(self) -> OutputMode:
        mode = self.mode_combo.currentData()
        return mode if mode is not None else OutputMode.OVERWRITE_WITH_BACKUP

    def _target_fmt(self) -> str | None:
        target = self.fmt_combo.currentData()
        if target is None:
            return None
        return str(target).strip().lower()

    def _dst_dir_path(self) -> Path | None:
        return self._dst_dir

    def _on_mode_changed(self, _index: int) -> None:
        enabled = self._output_mode() is OutputMode.TO_DIRECTORY
        self.dst_button.setEnabled(enabled)
        self.dst_label.setEnabled(enabled)

    def _on_target_changed(self, _index: int) -> None:
        """选了具体目标格式：跨格式不得覆盖原文件，自动切到输出到新目录。"""
        if self._target_fmt() is None:
            return
        if self._output_mode() is not OutputMode.TO_DIRECTORY:
            index = [m for _, m in OUTPUT_MODE_ITEMS].index(OutputMode.TO_DIRECTORY)
            self.mode_combo.setCurrentIndex(index)
            self._info(
                "已自动切换到「输出到新目录」：格式转换不能覆盖原文件，请选择目标目录"
            )

    def set_output_dir(self, path) -> None:
        """设置输出目录。等价于界面上的「选择目录…」按钮。"""
        self._dst_dir = Path(path) if path else None
        self.dst_label.setText(str(self._dst_dir) if self._dst_dir else "（未指定）")

    def _on_choose_dst_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择输出目录")
        if folder:
            self.set_output_dir(folder)

    # -- 处理 -------------------------------------------------------------
    def start(self) -> None:
        """开始处理所有待处理项。"""
        items = []
        for index in range(self.model.rowCount()):
            row = self.model.row_at(index)
            if row is None or row.status != STATUS_PENDING:
                continue
            items.append((index, row.path))

        mode = self._output_mode()
        target = self._target_fmt()
        dst_dir = self._dst_dir_path()

        if target is not None and mode is not OutputMode.TO_DIRECTORY:
            self._warn("格式转换不能覆盖原文件，请选择输出到新目录")
            return
        if mode is OutputMode.TO_DIRECTORY and dst_dir is None:
            self._warn("请先选择输出目录")
            return
        if not items:
            self._info("没有待处理的文件")
            return

        for index, _path in items:
            self._jobs[index] = (mode, dst_dir, target)

        self.act_start.setEnabled(False)
        self.act_cancel.setEnabled(True)
        self.progress.setRange(0, len(items))
        self.progress.setValue(0)
        self.progress_label.setText(f"已处理 0 / {len(items)}")
        self.worker.start(items, mode, dst_dir=dst_dir, target_fmt=target)

    def cancel(self) -> None:
        """请求停止。

        正在处理中的那一个文件无法中断（外部 oxipng/jpegtran 调用不可中断，
        强杀有产出半截文件的风险），它会跑完并落盘。
        「开始压缩」按钮必须等 finished 信号到达才重新启用，
        否则旧批次尚未 drain 就开新批次会交错。
        """
        self.worker.cancel()
        self.act_cancel.setEnabled(False)
        self._info(
            "已请求停止：正在处理中的那一个文件无法中断（外部压缩工具调用不可中断），"
            "它会跑完并落盘；本批次结束后即可重新开始。"
        )

    # -- worker 信号 ------------------------------------------------------
    def _on_file_done(self, index: int, result) -> None:
        self.model.update_row(index, ItemRow(
            path=result.path,
            fmt=result.fmt,
            original_size=result.original_size,
            new_size=result.new_size,
            saved=result.saved,
            status=result.status,
            message=result.message,
        ))
        self._update_stats()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.setValue(done)
        self.progress_label.setText(f"已处理 {done} / {total}")

    def _on_finished(self) -> None:
        self.act_start.setEnabled(True)
        self.act_cancel.setEnabled(False)
        self._update_stats()
        self._info("处理结束")

    def _update_stats(self) -> None:
        processed = 0
        success = 0
        total_saved = 0
        total_original = 0
        for index in range(self.model.rowCount()):
            row = self.model.row_at(index)
            if row is None:
                continue
            if row.status in ("", STATUS_PENDING):
                continue
            if row.status == status.SKIPPED_NOT_IMAGE:
                # 非图片从未进入处理流程，不计入已处理数
                continue
            processed += 1
            total_original += row.original_size
            total_saved += row.saved
            if row.status == status.OK:
                success += 1
        percent = (total_saved / total_original * 100.0) if total_original else 0.0
        self.stats_label.setText(
            f"已处理 {processed} | 成功 {success} | "
            f"节省 {human_size(total_saved)} ({percent:.1f}%)"
        )

    # -- 对比预览 ---------------------------------------------------------
    def _output_path(self, index: int, row: ItemRow) -> Path:
        """结果文件应该落在哪里（按处理时使用的上下文判断）。"""
        mode, dst_dir, target_fmt = self._jobs.get(
            index, (self._output_mode(), self._dst_dir_path(), self._target_fmt())
        )
        if mode is OutputMode.TO_DIRECTORY and dst_dir is not None:
            target = dst_dir / row.path.name
            if target_fmt:
                ext = FORMAT_EXTENSIONS.get(target_fmt)
                if ext:
                    target = target.with_suffix(ext)
            return target
        return row.path

    def _preview_data(self, index: int, row: ItemRow) -> tuple[bytes | None, bytes | None, str]:
        """返回 (结果图字节, 原图字节, 提示文字)。"""
        processed = row.status not in ("", STATUS_PENDING)

        if not processed:
            original = row.path.read_bytes() if row.path.is_file() else None
            return None, original, ""

        mode = self._jobs.get(index, (self._output_mode(), None, None))[0]

        produced = None
        out_path = self._output_path(index, row)
        if out_path.is_file():
            produced = out_path.read_bytes()
        elif row.path.is_file():
            produced = row.path.read_bytes()

        backup = row.path.parent / BACKUP_DIR_NAME / row.path.name
        if backup.is_file() and backup.stat().st_size > 0:
            original = backup.read_bytes()
            return produced, original, ""
        if mode is OutputMode.TO_DIRECTORY and row.path.is_file():
            # 输出到新目录：源文件未被改动，仍是原图
            return produced, row.path.read_bytes(), ""
        return produced, None, "原图已被覆盖，无备份可对比"

    def _build_preview_dialog(self, index: int, row: ItemRow) -> tuple[QDialog, ComparisonWidget]:
        """构造对比窗（不进入事件循环，便于测试）。"""
        dialog = QDialog(self)
        dialog.setWindowTitle("压缩前后对比")
        layout = QVBoxLayout(dialog)
        widget = ComparisonWidget()
        produced, original, note = self._preview_data(index, row)
        widget.set_images(original, produced)
        layout.addWidget(widget)
        if note:
            layout.addWidget(QLabel(note))
        return dialog, widget

    def _open_preview(self, index: int, row: ItemRow) -> QDialog:
        dialog, _widget = self._build_preview_dialog(index, row)
        dialog.exec()
        return dialog

    def _on_double_click(self, index) -> None:
        row = self.model.row_at(index.row())
        if row is None:
            return
        self._open_preview(index.row(), row)

    # -- 文件对话框与拖拽 -------------------------------------------------
    def _on_add_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "选择图片", "", "所有文件 (*.*)")
        if files:
            self.add_paths([Path(f) for f in files])

    def _on_add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择文件夹")
        if folder:
            self.add_paths([Path(folder)])

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        paths = [
            Path(u.toLocalFile())
            for u in event.mimeData().urls()
            if u.toLocalFile()
        ]
        self.add_paths(paths)
        event.acceptProposedAction()
