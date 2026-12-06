import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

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
    assert model.headerData(0, 1) == "文件名"


def test_model_add_and_update_row(qapp):
    model = FileTableModel()
    model.add_row(ItemRow(path=Path("a.png"), fmt="png", original_size=1000, new_size=1000))
    assert model.rowCount() == 1
    model.update_row(0, ItemRow(path=Path("a.png"), fmt="png", original_size=1000, new_size=400, saved=600))
    assert model.data(model.index(0, COL_SAVED)) == "600 B  (60.0%)"
