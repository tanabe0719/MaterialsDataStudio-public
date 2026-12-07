"""Color buttons use a single centered caption and open the themed picker."""

import pytest
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QColorDialog, QDialogButtonBox, QLineEdit, QPushButton, QWidget

from materials_data_studio.ui.style_inputs import ColorEdit
from materials_data_studio.ui.theme import DARK, LIGHT, apply_application_theme


@pytest.mark.parametrize("theme,tokens", [("light", LIGHT), ("dark", DARK)])
def test_color_button_opens_picker_and_retains_marker_fill_modes(qapp, qtbot, monkeypatch, theme, tokens):
    dialog_calls = []

    def select(dialog):
        dialog_calls.append(dialog)
        assert dialog.testOption(QColorDialog.ColorDialogOption.DontUseNativeDialog)
        assert tokens.background in dialog.styleSheet()
        assert dialog.currentColor() == QColor("#ffffff")
        footer = dialog.findChild(QDialogButtonBox)
        next(button for button in footer.buttons() if button.text() == "No fill").click()
        return QColorDialog.DialogCode.Accepted

    initial = qapp.styleSheet()
    palette = qapp.palette()
    previous = qapp.property("materialsTheme")
    try:
        apply_application_theme(qapp, theme)
        parent = QWidget()
        qtbot.addWidget(parent)
        picker = ColorEdit("#ffffff", parent, allow_none=True)
        assert not picker.findChildren(QLineEdit)
        assert QPushButton.text(picker) == "#FFFFFF"
        assert "#ffffff" in picker.styleSheet().lower()
        monkeypatch.setattr(QColorDialog, "exec", select)
        with qtbot.waitSignal(picker.editingFinished):
            picker.click()
        assert len(dialog_calls) == 1
        assert picker.text() == "none"
        assert QPushButton.text(picker) == "No fill"
    finally:
        qapp.setPalette(palette)
        qapp.setProperty("materialsTheme", previous)
        qapp.setStyleSheet(initial)


def test_cancelling_a_color_selection_keeps_the_code(qtbot, monkeypatch):
    picker = ColorEdit("#123456")
    qtbot.addWidget(picker)
    monkeypatch.setattr(QColorDialog, "exec", lambda _dialog: QColorDialog.DialogCode.Rejected)
    picker.click()
    assert picker.text() == "#123456"
