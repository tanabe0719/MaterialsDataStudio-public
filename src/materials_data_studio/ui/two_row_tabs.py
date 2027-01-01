"""Compact two-tier page selector. Page indices never change when rows swap."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)


class TwoRowTabs(QWidget):
    currentChanged = Signal(int)

    def __init__(self, first_row_count: int, parent=None):
        super().__init__(parent)
        self.split = first_row_count
        self.buttons = QButtonGroup(self)
        self.buttons.idClicked.connect(self.setCurrentIndex)
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(0)
        self.rows = (QWidget(), QWidget())
        self.strips = []
        for row in self.rows:
            strip = QHBoxLayout(row)
            strip.setSpacing(0)
            strip.setContentsMargins(0, 0, 0, 0)
            self.strips.append(strip)
            self.column.addWidget(row)
        self.stack = QStackedWidget()
        self.column.addWidget(self.stack, 1)
        self.stack.currentChanged.connect(self._activate)

    def addTab(self, page: QWidget, title: str, *, first_row: bool = False) -> int:
        index = self.stack.count()
        button = QPushButton(title)
        button.setProperty("twoRowTab", True)
        button.setCheckable(True)
        button.setAutoDefault(False)
        button.setAccessibleName(title)
        button.setToolTip(title)
        button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.buttons.addButton(button, index)
        row_index = int(index >= self.split and not first_row)
        button.setProperty("tabRow", row_index)
        self.strips[row_index].addWidget(
            button, max(1, button.fontMetrics().horizontalAdvance(title) + 14)
        )
        return self.stack.addWidget(page)

    def _activate(self, index):
        if index < 0:
            return
        self.buttons.button(index).setChecked(True)
        row = self.rows[self.buttons.button(index).property("tabRow")]
        self.column.removeWidget(row)
        self.column.insertWidget(1, row)
        self.currentChanged.emit(index)

    def setCurrentIndex(self, index: int):
        self.stack.setCurrentIndex(index)

    def currentIndex(self):
        return self.stack.currentIndex()

    def keyPressEvent(self, event):
        if (
            event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab)
            and event.modifiers() & Qt.KeyboardModifier.ControlModifier
            and self.stack.count()
        ):
            step = -1 if event.key() == Qt.Key.Key_Backtab else 1
            self.setCurrentIndex((self.currentIndex() + step) % self.stack.count())
            self.buttons.button(self.currentIndex()).setFocus()
            return
        super().keyPressEvent(event)
