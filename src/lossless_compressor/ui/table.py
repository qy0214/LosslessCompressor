"""文件表格模型。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

HEADERS = ("文件名", "格式", "原始大小", "压缩后大小", "节省", "状态")
COL_NAME, COL_FMT, COL_ORIG, COL_NEW, COL_SAVED, COL_STATUS = range(6)


@dataclass
class ItemRow:
    path: Path
    fmt: str = ""
    original_size: int = 0
    new_size: int = 0
    saved: int = 0
    status: str = ""
    message: str = ""


def human_size(num: int) -> str:
    """把字节数格式化成人类可读字符串。"""
    step = 1024.0
    value = float(num)
    for unit in ("B", "KB", "MB", "GB"):
        if value < step or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= step
    return f"{value:.1f} GB"


class FileTableModel(QAbstractTableModel):
    """文件列表模型。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rows: list[ItemRow] = []

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        # PySide6 6.12 中 Qt.Horizontal 是 flag 枚举，与整数 1 直接比较不相等，
        # 因此这里同时接受枚举值与裸整数。
        if role == Qt.DisplayRole and orientation in (Qt.Horizontal, 1):
            return HEADERS[section]
        return None

    def data(self, index: QModelIndex, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self._rows[index.row()]
        if role == Qt.DisplayRole:
            if index.column() == COL_NAME:
                return row.path.name
            if index.column() == COL_FMT:
                return row.fmt.upper()
            if index.column() == COL_ORIG:
                return human_size(row.original_size)
            if index.column() == COL_NEW:
                return human_size(row.new_size)
            if index.column() == COL_SAVED:
                pct = (row.saved / row.original_size * 100) if row.original_size else 0.0
                return f"{human_size(row.saved)}  ({pct:.1f}%)"
            if index.column() == COL_STATUS:
                return row.status
        elif role == Qt.ToolTipRole:
            return row.message or row.path.name
        return None

    def add_row(self, row: ItemRow) -> None:
        self.beginInsertRows(QModelIndex(), len(self._rows), len(self._rows))
        self._rows.append(row)
        self.endInsertRows()

    def update_row(self, index: int, row: ItemRow) -> None:
        if 0 <= index < len(self._rows):
            self._rows[index] = row
            self.dataChanged.emit(
                self.index(index, 0),
                self.index(index, self.columnCount() - 1),
            )

    def row_at(self, index: int) -> ItemRow | None:
        if 0 <= index < len(self._rows):
            return self._rows[index]
        return None

    def removeRows(self, row: int, count: int, parent=QModelIndex()) -> bool:
        """删除若干行。QAbstractTableModel 的默认实现不做任何事，必须重写。"""
        if parent.isValid() or count <= 0 or row < 0 or row + count > len(self._rows):
            return False
        self.beginRemoveRows(QModelIndex(), row, row + count - 1)
        del self._rows[row : row + count]
        self.endRemoveRows()
        return True
