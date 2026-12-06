import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6.QtCore import Qt

from lossless_compressor.ui.table import COL_NAME, COL_SAVED, FileTableModel, ItemRow, human_size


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
