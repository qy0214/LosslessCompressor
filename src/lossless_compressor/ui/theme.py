# SPDX-FileCopyrightText: 2026 LosslessCompressor contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""界面主题：一套浅色现代风格的 QSS。

设计原则：
- 单文件纯 QSS，不引入自定义 widget 或图标依赖（体积与维护成本都低）；
- 配色围绕「清晰的状态语义」：成功绿 / 失败红 / 跳过灰 / 进行中蓝；
- 所有控件统一圆角与内边距，工具栏动作 hover 高亮，避免默认 Qt 灰盒子感。
"""
from __future__ import annotations

QSS = """
* {
    font-family: "Segoe UI", "Microsoft YaHei UI", sans-serif;
    font-size: 9pt;
    color: #1f2933;
}

QMainWindow, QDialog {
    background: #f5f7fa;
}

/* ---- 工具栏 ---- */
QToolBar {
    background: #ffffff;
    border: none;
    border-bottom: 1px solid #e3e8ee;
    padding: 6px 10px;
    spacing: 6px;
}
QToolBar::separator {
    background: #e3e8ee;
    width: 1px;
    margin: 6px 4px;
}
QToolButton {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 6px 12px;
}
QToolButton:hover {
    background: #eef4ff;
    border: 1px solid #c7dbff;
}
QToolButton:pressed {
    background: #dfeaff;
}

/* ---- 选项行 ---- */
QLabel {
    background: transparent;
    color: #4b586b;
}
QComboBox, QSpinBox {
    background: #ffffff;
    border: 1px solid #d3dbe4;
    border-radius: 6px;
    padding: 4px 10px;
    min-height: 20px;
}
QComboBox:hover, QSpinBox:hover {
    border: 1px solid #9db8d9;
}
QComboBox:focus, QSpinBox:focus {
    border: 1px solid #2563eb;
}
QComboBox::drop-down {
    border: none;
    width: 22px;
}
QComboBox QAbstractItemView {
    background: #ffffff;
    border: 1px solid #d3dbe4;
    selection-background-color: #eef4ff;
    selection-color: #1f2933;
}

QPushButton {
    background: #ffffff;
    border: 1px solid #d3dbe4;
    border-radius: 6px;
    padding: 5px 14px;
}
QPushButton:hover {
    background: #eef4ff;
    border: 1px solid #9db8d9;
}
QPushButton:pressed {
    background: #dfeaff;
}

/* ---- 表格 ---- */
QTableView {
    background: #ffffff;
    alternate-background-color: #f8fafc;
    border: 1px solid #e3e8ee;
    border-radius: 8px;
    gridline-color: #eef1f5;
    selection-background-color: #dbeafe;
    selection-color: #1f2933;
}
QTableView::item {
    padding: 4px 8px;
    border: none;
}
QHeaderView::section {
    background: #f0f3f7;
    color: #4b586b;
    border: none;
    border-bottom: 1px solid #e3e8ee;
    padding: 6px 8px;
    font-weight: 600;
}

/* ---- 进度条 ---- */
QProgressBar {
    background: #e8edf3;
    border: none;
    border-radius: 7px;
    min-height: 14px;
    max-height: 14px;
    text-align: center;
    color: transparent;
}
QProgressBar::chunk {
    background: #2563eb;
    border-radius: 7px;
}

/* ---- 状态栏 ---- */
QStatusBar {
    background: #ffffff;
    border-top: 1px solid #e3e8ee;
    color: #4b586b;
}
"""


def apply_theme(app) -> None:
    """给 QApplication 设置全局主题。重复调用无害（覆盖式设置）。"""
    app.setStyleSheet(QSS)
