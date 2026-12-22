"""Shared native actions and indicators, without application-wide style changes."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit, QToolButton

from materials_data_studio.ui.controls import (
    input_error,
    range_chip,
    search_field,
    segments,
    split_action,
)
from materials_data_studio.ui.theme import DARK, LIGHT, theme_style_sheet


def test_selection_and_split_actions(qtbot):
    selected = []
    group, buttons = segments(("Pattern", "Results"), selected.append)
    qtbot.addWidget(group)
    group.show()
    buttons[0].setChecked(True)
    qtbot.keyClick(buttons[1], Qt.Key.Key_Space)
    assert selected == [1] and not buttons[0].isChecked()
    run = split_action("Apply", lambda: selected.append(2), [("More", lambda: selected.append(3))])
    qtbot.addWidget(run)
    assert run.popupMode() == QToolButton.ToolButtonPopupMode.MenuButtonPopup
    run.click()
    run.menu().actions()[0].trigger()
    assert selected == [1, 2, 3]


def test_search_error_and_chip(qtbot):
    field = QLineEdit()
    qtbot.addWidget(field)
    search_field(field)
    search_field(field)
    assert field.isClearButtonEnabled() and len(field.actions()) == 1
    field.setText("test")
    input_error(field, "Invalid")
    assert field.accessibleDescription() == "Invalid" and field.property("inputError")
    input_error(field)
    assert field.text() == "test" and not field.property("inputError")
    chip = range_chip("1–2°")
    qtbot.addWidget(chip)
    assert "1–2°" in chip.accessibleName()
    chip.clicked.connect(chip.hide)
    chip.show()
    qtbot.keyClick(chip, Qt.Key.Key_Space)
    assert chip.isHidden()


def test_component_tokens():
    for tokens in (LIGHT, DARK):
        for density in ("standard", "compact"):
            style = theme_style_sheet(tokens, density)
            assert tokens.radius == 5 and tokens.combo_arrow_width == 32 and tokens.focus_width == 2
            assert 'QPushButton[segment="true"]:checked' in style
            assert 'QToolButton[splitAction="true"]::menu-button' in style
