"""Shared Qt text roles, independent of graph fonts and stored values."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontMetricsF
from PySide6.QtWidgets import (
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from materials_data_studio.ui.theme import apply_application_theme, current_theme
from materials_data_studio.ui.typography import TYPOGRAPHY, apply_typography, result_cell


def test_typography_roles_and_theme_switch(qapp, qtbot):
    original = current_theme()
    pane = QWidget()
    qtbot.addWidget(pane)
    form = QFormLayout(pane)
    label, value = QLabel("Wavelength (Å)"), QDoubleSpinBox()
    form.addRow(label, value)
    edit, search, table = QLineEdit(), QLineEdit(), QTableWidget()
    apply_typography(edit, "numericValue")
    for widget in (edit, search, table):
        form.addRow(widget)
    tag = QFont.Tag.fromString("tnum")
    assert tag is not None
    try:
        for mode in ("light", "dark", "light"):
            apply_application_theme(qapp, mode)
            pane.show()
            qapp.processEvents()
            assert label.property("textRole") == "fieldLabel"
            assert label.font().pointSizeF() == TYPOGRAPHY["fieldLabel"].size_pt
            assert not search.font().isFeatureSet(tag)
            for control in (value, edit, table):
                assert control.font().isFeatureSet(tag)
                metrics = QFontMetricsF(control.font())
                assert abs(metrics.horizontalAdvance("111") - metrics.horizontalAdvance("888")) < .1
            assert value.alignment() & Qt.AlignmentFlag.AlignRight
            assert edit.alignment() & Qt.AlignmentFlag.AlignRight
    finally:
        apply_application_theme(qapp, original)


def test_result_cell_retains_full_precision_text():
    text = "-1.001230000056789e-12"
    item = QTableWidgetItem(text)
    result_cell(item)
    assert item.text() == item.toolTip() == text
    assert item.textAlignment() & Qt.AlignmentFlag.AlignRight.value
