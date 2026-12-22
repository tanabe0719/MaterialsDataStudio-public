"""Shared native controls. The application theme owns their visual states."""
from collections.abc import Callable, Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QWidget,
)

from materials_data_studio.ui.localization import tr


def search_field(field: QLineEdit) -> None:
    from materials_data_studio.ui.icons import interface_icon

    field.setClearButtonEnabled(True)
    if not field.property("searchIcon"):
        field.setProperty("searchIcon", True)
        icon = field.addAction(interface_icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        icon.setEnabled(False)


def input_error(field: QWidget, message: str = "") -> None:
    field.setAccessibleDescription(message)
    if bool(field.property("inputError")) != bool(message):
        field.setProperty("inputError", bool(message))
        field.style().unpolish(field)
        field.style().polish(field)
        field.update()


def range_chip(text: str) -> QPushButton:
    chip = QPushButton(f"{text}  ×")
    chip.setProperty("rangeChip", True)
    chip.setAccessibleName(f"{tr('Remove')} {text}")
    return chip


def segments(names: Sequence[str], select: Callable[[int], None]) -> tuple[QWidget, list[QPushButton]]:
    buttons = []
    host = QWidget()
    host.setProperty("segmented", True)
    host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
    layout = QHBoxLayout(host)
    layout.setContentsMargins(3, 3, 3, 3)
    layout.setSpacing(3)
    for index, name in enumerate(names):
        button = QPushButton(tr(name))
        button.setProperty("segment", True)
        button.setCheckable(True)
        button.setAutoExclusive(True)
        button.clicked.connect(lambda checked=False, i=index: select(i))
        button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        button.setToolTip(button.text())
        layout.addWidget(button, 1)
        buttons.append(button)
    return host, buttons


def split_action(title: str, run: Callable[[], None], choices: Sequence[tuple[str, Callable[[], None]]]) -> QToolButton:
    button = QToolButton()
    button.setText(title)
    button.setAccessibleName(title)
    button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
    button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
    button.setProperty("splitAction", True)
    button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    menu = QMenu(button)
    for label, handler in choices:
        menu.addAction(label, handler)
    button.setMenu(menu)
    button.clicked.connect(run)
    return button
