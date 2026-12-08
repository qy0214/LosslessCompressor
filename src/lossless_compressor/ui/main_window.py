# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""主窗口：文件列表、输出策略、进度统计与压缩前后对比。"""
from __future__ import annotations

import os
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTableView,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from ..core.convert import available_targets
from ..core.detect import detect_format
from ..core.output import OutputMode, plan_output
from ..core.pipeline import status
from ..core.report import ReportRow, build_markdown_report
from .preview import ComparisonWidget
from .scanner import DirectoryScanner
from .table import FileTableModel, ItemRow, human_size
from .worker import CompressWorker

# 待处理行的状态文字。
STATUS_PENDING = "待处理"
# 正在压缩的行的状态文字（由 file_started 信号实时置入）。
STATUS_RUNNING = "压缩中…"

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
    ("JPEG XL（无损转码，需 cjxl，未安装时禁用）", "jxl"),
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
        # 布局：列宽按内容适配，末列（状态）拉伸填满窗口，避免右侧留白；
        # 行高随 QSS 的 item padding 增大，行与行之间有呼吸感。
        header = self.view.horizontalHeader()
        # 固定初始列宽，不用 ResizeToContents：后者每次插入行都会重新测量
        # 全表内容，几万行时是 O(n²) 的界面卡顿来源。用户仍可拖动调整列宽。
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setStretchLastSection(True)
        header.setSectionsClickable(True)
        for column, width in enumerate((360, 70, 100, 110, 150)):
            self.view.setColumnWidth(column, width)
        self.view.verticalHeader().setVisible(False)
        self.view.setAlternatingRowColors(True)
        self.view.setShowGrid(False)
        self.view.setStyleSheet("QTableView::item { min-height: 26px; }")

        self._dst_dir: Path | None = None
        self._known_paths: set[str] = set()
        # 行号 -> 该行实际使用的输出上下文（模式/目录/目标格式）。
        # 记录下来，预览时才能反映“当时是怎么处理的”，而不是当前界面上的设置。
        self._jobs: dict[int, tuple[OutputMode, Path | None, str | None]] = {}

        # 处理中禁止清空/追加，否则结果按行号回填会写错行。
        self._running = False
        # 目录扫描代次：清空或重新导入后，旧扫描的迟到结果会被丢弃。
        self._scan_token = 0
        self._scanners: set[DirectoryScanner] = set()
        # 增量统计，避免每完成一个文件就全表重算。
        self._processed = 0
        self._success = 0
        self._saved = 0
        self._original = 0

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
        self.worker.file_started.connect(self._on_file_started)
        self.worker.file_done.connect(self._on_file_done)
        self.worker.progress.connect(self._on_progress)
        self.worker.finished.connect(self._on_finished)

        self.setAcceptDrops(True)
        self._restore_settings()
        self.statusBar().showMessage("就绪")

    # -- 界面构建 ---------------------------------------------------------
    def _build_toolbar(self) -> None:
        bar = QToolBar("主工具栏")
        self.addToolBar(bar)

        self.act_add = QAction("添加文件", self)
        self.act_add.triggered.connect(self._on_add_files)
        bar.addAction(self.act_add)

        self.act_dir = QAction("添加文件夹", self)
        self.act_dir.triggered.connect(self._on_add_folder)
        bar.addAction(self.act_dir)

        bar.addSeparator()

        self.act_start = QAction("开始压缩", self)
        self.act_start.triggered.connect(self.start)
        bar.addAction(self.act_start)

        self.act_cancel = QAction("停止", self)
        self.act_cancel.triggered.connect(self.cancel)
        self.act_cancel.setEnabled(False)
        bar.addAction(self.act_cancel)

        self.act_clear = QAction("清空列表", self)
        self.act_clear.triggered.connect(self.clear_list)
        bar.addAction(self.act_clear)

        self.act_export = QAction("导出报告", self)
        self.act_export.triggered.connect(self._on_export_report)
        # 只有批次产出过结果才可导出，避免导出一份空报告
        self.act_export.setEnabled(False)
        bar.addAction(self.act_export)

    # -- 批次报告 ---------------------------------------------------------
    def _collect_report_rows(self) -> list[ReportRow]:
        """把表格里所有行（含失败/跳过）转成报告行。"""
        rows: list[ReportRow] = []
        for index in range(self.model.rowCount()):
            row = self.model.row_at(index)
            if row is None or not row.status:
                continue
            rows.append(
                ReportRow(
                    path=str(row.path),
                    fmt=row.fmt,
                    original_size=row.original_size,
                    new_size=row.new_size,
                    saved=row.saved,
                    status=row.status,
                    message=row.message,
                )
            )
        return rows

    def _on_export_report(self) -> None:
        """把当前批次结果导出为 Markdown 报告。"""
        rows = self._collect_report_rows()
        if not rows:
            self._warn("没有可导出的处理结果")
            return
        default_name = f"压缩报告_{self._batch_started:%Y%m%d_%H%M%S}.md"
        filename, _ = QFileDialog.getSaveFileName(
            self, "导出批次报告", default_name, "Markdown (*.md);;所有文件 (*)"
        )
        if not filename:
            return
        report = build_markdown_report(
            rows,
            started=getattr(self, "_batch_started", None),
            finished=datetime.now(),
        )
        try:
            Path(filename).write_text(report, encoding="utf-8")
        except OSError as exc:
            self._warn(f"报告写入失败: {exc}")
            return
        self._info(f"报告已导出: {filename}")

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

        self.quality_label = QLabel("JPEG 质量")
        self.quality_spin = QSpinBox()
        self.quality_spin.setRange(1, 100)
        self.quality_spin.setValue(90)
        self.quality_spin.setToolTip("仅转换为 JPEG 时生效；JPEG 本身有损，质量越高文件越大")
        self.quality_label.setVisible(False)
        self.quality_spin.setVisible(False)
        row.addWidget(self.quality_label)
        row.addWidget(self.quality_spin)

        self.skip_done_check = QCheckBox("跳过已处理（断点续跑）")
        self.skip_done_check.setChecked(True)
        self.skip_done_check.setToolTip(
            "按「内容指纹 + 压缩配置」记录已成功处理的文件，重复批量时自动跳过，"
            "中断后可续跑；文件被修改或换用其它压缩配置时仍会正常处理。\n"
            "账本文件：%LOCALAPPDATA%\\LosslessCompressor\\processed_ledger.jsonl，"
            "删除该文件即可重置。"
        )
        row.addWidget(self.skip_done_check)

        row.addStretch(1)
        self._on_mode_changed(self.mode_combo.currentIndex())
        return box

    # -- 提示（可被测试覆写） ---------------------------------------------
    def _warn(self, text: str) -> None:
        """给出明确提示。

        刻意不阻塞：模态对话框会把事件循环和自动化脚本一起挂死。
        这里用非模态消息框，用户看得见提示，程序也不会卡住。
        测试里可以直接替换本方法来断言提示内容。
        """
        box = QMessageBox(QMessageBox.Icon.Warning, "提示", text, QMessageBox.StandardButton.Ok, self)
        box.setAttribute(Qt.WA_DeleteOnClose, True)
        box.open()

    def _info(self, text: str) -> None:
        """非阻塞提示，落在状态栏。"""
        self.statusBar().showMessage(text)

    # -- 文件导入 ---------------------------------------------------------
    def add_paths(self, paths) -> None:
        """导入文件与目录（目录在后台递归扫描）。非图片会被标记为跳过。"""
        if self._running:
            self._warn("正在处理中，暂时不能添加文件")
            return
        for path in paths:
            path = Path(path)
            if path.is_dir():
                self._start_scan(path)
            elif path.is_file():
                # 用户直接添加的单个文件没有根目录，输出到新目录时保持平铺
                self._add_one(path, None)

    def _start_scan(self, root: Path) -> None:
        """在后台线程扫描目录，避免大目录把界面卡死。"""
        if root.name.startswith(BACKUP_DIR_NAME):
            self._info(f"已跳过备份目录：{root}")
            return
        scanner = DirectoryScanner(root, self)
        scanner.token = self._scan_token
        self._scanners.add(scanner)
        # 连接到绑定方法：跨线程信号会排队回主线程，绝不在工作线程里改 model。
        # 扫描结果按批回传，避免几万条单文件信号淹没主线程事件队列。
        scanner.found_batch.connect(self._on_scanned_batch)
        scanner.progress.connect(self._on_scan_progress)
        scanner.finished.connect(self._on_scan_finished)
        scanner.start()

    def _on_scan_finished(self) -> None:
        scanner = self.sender()
        if not isinstance(scanner, DirectoryScanner):
            return
        self._scanners.discard(scanner)
        if scanner.token == self._scan_token and not self._running:
            message = f"已添加 {scanner.found_count} 张图片"
            if scanner.ignored_count:
                message += f"，已忽略 {scanner.ignored_count} 个非图片文件"
            self._info(message)
        scanner.deleteLater()

    def _on_scanned_batch(self, batch) -> None:
        """后台扫描结果回到主线程：批量去重与入表，不再逐文件读磁盘。"""
        scanner = self.sender()
        if not isinstance(scanner, DirectoryScanner):
            return
        if scanner.token != self._scan_token or self._running:
            return
        self._add_scanned_batch(batch, scanner.root)

    def _on_scan_progress(self, seen: int, found: int) -> None:
        """扫描进度：大目录（尤其大量非图片）也能看到界面仍在工作。"""
        scanner = self.sender()
        if not isinstance(scanner, DirectoryScanner):
            return
        if scanner.token != self._scan_token or self._running:
            return
        self._info(
            f"正在扫描 {scanner.root}：已检查 {seen} 个文件，找到 {found} 张图片"
        )

    def _path_key(self, path: Path) -> str:
        # 不用 path.resolve()：它会对每个文件做一次磁盘访问，几万张时仅去重
        # 就足以让界面卡住。abspath + normcase 只做字符串规范化，无需 IO。
        try:
            return os.path.normcase(os.path.abspath(os.fspath(path)))
        except (OSError, ValueError):
            return str(path)

    def _root_for(self, row: ItemRow) -> Path | None:
        """该文件当初是从哪个根目录导入的（输出到新目录时保留相对结构）。"""
        return row.root

    def _add_one(self, path: Path, root: Path | None) -> None:
        fmt = detect_format(path)
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        self._add_scanned(path, root, fmt or "", size)

    def _add_scanned(self, path: Path, root: Path | None, fmt: str, size: int) -> None:
        self._add_scanned_batch([(path, fmt, size)], root)

    def _add_scanned_batch(
        self, batch, root: Path | None
    ) -> None:
        """把一批扫描结果并入列表：整批只发一次插入信号。"""
        rows: list[ItemRow] = []
        for path, fmt, size in batch:
            # 同一个文件不重复入表（重复处理会二次改写同一文件）
            key = self._path_key(path)
            if key in self._known_paths:
                continue
            self._known_paths.add(key)

            if not fmt:
                # 直接添加的单个非图片：不进入压缩流程，只标记跳过。
                # 文件夹扫描已在后台过滤掉非图片，不会走到这里。
                rows.append(ItemRow(
                    path=path, fmt="", original_size=size, new_size=size, saved=0,
                    status=status.SKIPPED_NOT_IMAGE, message="已跳过（非图片）",
                    root=root,
                ))
            else:
                rows.append(ItemRow(
                    path=path, fmt=fmt, original_size=size, new_size=size, saved=0,
                    status=STATUS_PENDING, message="", root=root,
                ))
        self.model.add_rows(rows)

    def clear_list(self) -> None:
        if self._running:
            self._warn("正在处理中，不能清空列表")
            return
        # 让仍在跑的扫描结果失效，并请求停止
        self._scan_token += 1
        for scanner in list(self._scanners):
            scanner.cancel()
        self._scanners.clear()

        self.model.removeRows(0, self.model.rowCount())
        # 列表清空后旧报告无行可导
        self.act_export.setEnabled(False)
        self._known_paths.clear()
        self._jobs.clear()
        self.progress.setRange(0, 0)
        self.progress.setValue(0)
        self.progress_label.setText("已处理 0 / 0")
        self._reset_stats()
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

    def _quality(self) -> int:
        return int(self.quality_spin.value())

    def _on_mode_changed(self, _index: int) -> None:
        enabled = self._output_mode() is OutputMode.TO_DIRECTORY
        self.dst_button.setEnabled(enabled)
        self.dst_label.setEnabled(enabled)

    def _on_target_changed(self, _index: int) -> None:
        """选了具体目标格式：跨格式不得覆盖原文件，自动切到输出到新目录。"""
        is_jpeg = self._target_fmt() == "jpeg"
        self.quality_label.setVisible(is_jpeg)
        self.quality_spin.setVisible(is_jpeg)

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
            # root 与 fmt 逐条带上：不同文件可能来自不同根目录，格式已探测过
            items.append((index, row.path, self._root_for(row), row.fmt))

        mode = self._output_mode()
        target = self._target_fmt()
        dst_dir = self._dst_dir_path()
        quality = self._quality()

        # 先看有没有活可干，再看参数是否合法
        if not items:
            self._warn("没有待处理的文件")
            return
        if target is not None and mode is not OutputMode.TO_DIRECTORY:
            self._warn("格式转换不能覆盖原文件，请选择输出到新目录")
            return
        if mode is OutputMode.TO_DIRECTORY and dst_dir is None:
            self._warn("请先选择输出目录")
            return

        for index, _path, _root, _fmt in items:
            self._jobs[index] = (mode, dst_dir, target)

        self._running = True
        self._batch_started = datetime.now()
        self._set_editing_enabled(False)
        self.act_start.setEnabled(False)
        self.act_cancel.setEnabled(True)
        # 新批次开始：旧报告不可再导出（行状态即将被覆写）
        self.act_export.setEnabled(False)
        self.progress.setRange(0, len(items))
        self.progress.setValue(0)
        self.progress_label.setText(f"已处理 0 / {len(items)}")
        self.worker.start(
            items, mode, dst_dir=dst_dir, target_fmt=target, quality=quality,
            use_ledger=self.skip_done_check.isChecked(),
        )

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
    def _on_file_started(self, index: int) -> None:
        """实时状态：任务开始处理时把行标成「压缩中…」，用户能看到当前并发集合。"""
        row = self.model.row_at(index)
        if row is None or row.status != STATUS_PENDING:
            return
        # replace 保留 root 等未显式覆盖的字段（root 决定输出目录结构）
        self.model.update_row(index, replace(row, status=STATUS_RUNNING, message=""))

    def _on_file_done(self, index: int, result) -> None:
        row = self.model.row_at(index)
        if row is None:
            return
        self.model.update_row(index, replace(
            row,
            path=result.path,
            fmt=result.fmt,
            original_size=result.original_size,
            new_size=result.new_size,
            saved=result.saved,
            status=result.status,
            message=result.message,
        ))
        self._accumulate_stats(result)

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.setValue(done)
        self.progress_label.setText(f"已处理 {done} / {total}")

    def _on_finished(self) -> None:
        self._running = False
        self._set_editing_enabled(True)
        self.act_start.setEnabled(True)
        self.act_cancel.setEnabled(False)
        # 取消时未完成的任务不发 file_done，行会停在「压缩中…」；
        # 重置为待处理，保证再次开始时能重新收集这些行。
        for index in range(self.model.rowCount()):
            row = self.model.row_at(index)
            if row is not None and row.status == STATUS_RUNNING:
                self.model.update_row(index, replace(
                    row, status=STATUS_PENDING, message=""
                ))
        # 只要批次产出过结果行（含失败/跳过），就允许导出报告
        self.act_export.setEnabled(bool(self._collect_report_rows()))
        self._info("处理结束")

    def _set_editing_enabled(self, enabled: bool) -> None:
        """处理期间禁止增删列表，避免行号被复用后结果写错行。"""
        self.act_add.setEnabled(enabled)
        self.act_dir.setEnabled(enabled)
        self.act_clear.setEnabled(enabled)

    # -- 统计 -------------------------------------------------------------
    def _reset_stats(self) -> None:
        self._processed = 0
        self._success = 0
        self._saved = 0
        self._original = 0
        self._render_stats()

    @staticmethod
    def _counts(result) -> bool:
        return (
            result.status not in ("", STATUS_PENDING)
            and result.status != status.SKIPPED_NOT_IMAGE
        )

    def _accumulate_stats(self, result) -> None:
        """增量累计单个结果，避免每完成一个文件就全表扫描。"""
        if self._counts(result):
            self._processed += 1
            self._original += result.original_size
            self._saved += result.saved
            if result.status == status.OK:
                self._success += 1
        self._render_stats()

    def _update_stats(self) -> None:
        """全量重算（清空、恢复等场景使用）。"""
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
        self._processed = processed
        self._success = success
        self._saved = total_saved
        self._original = total_original
        self._render_stats()

    def _render_stats(self) -> None:
        percent = (self._saved / self._original * 100.0) if self._original else 0.0
        self.stats_label.setText(
            f"已处理 {self._processed} | 成功 {self._success} | "
            f"节省 {human_size(self._saved)} ({percent:.1f}%)"
        )

    # -- 对比预览 ---------------------------------------------------------
    def _job_context(self, index: int) -> tuple[OutputMode, Path | None, str | None]:
        """该行处理时使用的 (模式, 输出目录, 目标格式)。"""
        return self._jobs.get(
            index, (self._output_mode(), self._dst_dir_path(), self._target_fmt())
        )

    def _output_path(self, index: int, row: ItemRow) -> Path:
        """结果文件应该落在哪里。

        直接复用 core.output.plan_output，保证预览路径与实际写盘路径完全一致
        （包含保留相对目录结构与目标格式扩展名替换）。
        """
        mode, dst_dir, target_fmt = self._job_context(index)
        try:
            return plan_output(
                row.path, dst_dir, mode,
                backup_dir=None,
                root=self._root_for(row),
                target_fmt=target_fmt,
            )
        except Exception:
            return row.path

    @staticmethod
    def _source_was_overwritten(row: ItemRow, mode: OutputMode, target_fmt: str | None) -> bool:
        """这一行是否真的把结果写回了源文件（可测判据）。

        - 输出到新目录：源文件一定没被改写；
        - 状态不是 ok：没有走到写盘，原图完好；
        - 同格式优化：只有结果严格小于原文件才会写盘（saved > 0），
          否则「无压缩空间」直接返回，不落盘；
        - 格式转换：跨格式时管道强制走「输出到目录」，源文件不会被改写；
          只有同格式的显式转换才会原地写盘。
        """
        if mode is OutputMode.TO_DIRECTORY:
            return False
        if row.status != status.OK:
            return False
        if target_fmt:
            return target_fmt == (row.fmt or "").strip().lower()
        return row.saved > 0

    def _preview_data(self, index: int, row: ItemRow) -> tuple[bytes | None, bytes | None, str]:
        """返回 (结果图字节, 原图字节, 提示文字)。"""
        mode, _dst_dir, target_fmt = self._job_context(index)
        processed = row.status not in ("", STATUS_PENDING)

        if not processed:
            original = row.path.read_bytes() if row.path.is_file() else None
            return None, original, ""

        produced = None
        out_path = self._output_path(index, row)
        if out_path.is_file():
            produced = out_path.read_bytes()
        elif row.path.is_file():
            produced = row.path.read_bytes()

        backup = row.path.parent / BACKUP_DIR_NAME / row.path.name
        if backup.is_file() and backup.stat().st_size > 0:
            # 备份模式：备份文件就是原图
            return produced, backup.read_bytes(), ""

        if not self._source_was_overwritten(row, mode, target_fmt):
            # 源文件没有被改写（处理失败 / 不支持 / 无压缩空间 / 输出到新目录），
            # 它仍然是原图，可以拿来对比
            original = row.path.read_bytes() if row.path.is_file() else None
            return produced, original, ""

        # 确实覆盖了原图且没有备份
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

    def closeEvent(self, event) -> None:
        """关闭窗口前停掉后台扫描与压缩任务，并保存设置。"""
        self._scan_token += 1
        for scanner in list(self._scanners):
            scanner.cancel()
            scanner.wait(5000)
        self._scanners.clear()
        if self._running:
            # 正在处理：先问用户是否等待当前文件写盘完成。
            # 外部压缩工具调用不可中断，强行关进程会留下半截输出。
            answer = QMessageBox.question(
                self,
                "仍在处理中",
                "还有文件正在处理。立即退出会中断正在写入的那个文件，"
                "可能留下不完整的输出。\n\n是否等待当前文件写完后再退出？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer == QMessageBox.StandardButton.No:
                event.ignore()
                return
            self.worker.cancel()
            self._set_editing_enabled(False)
            self.act_cancel.setEnabled(False)
            self.statusBar().showMessage("正在等待当前文件写入完成…")
            self.worker.shutdown(-1)
            self._running = False
        self._save_settings()
        super().closeEvent(event)

    # -- 设置持久化 ---------------------------------------------------------
    _SETTINGS_KEY = "ui/settings"

    @staticmethod
    def _new_settings():
        """QSettings 实例。

        显式 ini 文件路径（可用 LOSSLESS_COMPRESSOR_SETTINGS 环境变量重定向）：
        组织名/应用名不再影响落盘位置——便携部署与测试隔离都靠它。
        与账本的 LOSSLESS_COMPRESSOR_LEDGER 同一套哲学。
        """
        import os

        from PySide6.QtCore import QSettings

        override = os.getenv("LOSSLESS_COMPRESSOR_SETTINGS")
        if override:
            return QSettings(override, QSettings.Format.IniFormat)
        base = os.getenv("LOCALAPPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Local"
        ini = root / "LosslessCompressor" / "settings.ini"
        ini.parent.mkdir(parents=True, exist_ok=True)
        return QSettings(str(ini), QSettings.Format.IniFormat)

    def _save_settings(self) -> None:
        """记住上次的输出模式/目录/目标格式/档位/账本开关，下次启动免重配。"""
        settings = self._new_settings()
        settings.beginGroup(self._SETTINGS_KEY)
        settings.setValue("mode_index", self.mode_combo.currentIndex())
        settings.setValue("dst_dir", str(self._dst_dir) if self._dst_dir else "")
        settings.setValue("fmt_index", self.fmt_combo.currentIndex())
        settings.setValue("jpeg_quality", self.quality_spin.value())
        settings.setValue("skip_done", self.skip_done_check.isChecked())
        settings.endGroup()

    def _restore_settings(self) -> None:
        """启动时恢复上次设置；无历史记录时保持默认值。"""
        settings = self._new_settings()
        settings.beginGroup(self._SETTINGS_KEY)
        mode_index = settings.value("mode_index", -1, type=int)
        if 0 <= mode_index < self.mode_combo.count():
            self.mode_combo.setCurrentIndex(mode_index)
        dst = settings.value("dst_dir", "", type=str)
        if dst:
            self.set_output_dir(dst)
        fmt_index = settings.value("fmt_index", -1, type=int)
        if 0 <= fmt_index < self.fmt_combo.count():
            self.fmt_combo.setCurrentIndex(fmt_index)
        quality = settings.value("jpeg_quality", -1, type=int)
        if 1 <= quality <= 100:
            self.quality_spin.setValue(quality)
        skip_done = settings.value("skip_done", None)
        if skip_done is not None:
            self.skip_done_check.setChecked(skip_done in (True, "true", "1"))
        settings.endGroup()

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
