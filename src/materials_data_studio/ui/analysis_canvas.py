"""Shared Materials Analysis plot controls and optional fit review."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMenu,
    QScrollArea,
    QSplitter,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from materials_data_studio.ui.icons import interface_icon


def action_button(action: QAction | None = None, *, icon_only: bool = False) -> QToolButton:
    button = QToolButton()
    button.setAutoRaise(True)
    button.setProperty("historyObserved", True)
    button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly if icon_only else Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    if action is not None:
        button.setDefaultAction(action)
    return button


class AnalysisCanvas(QWidget):
    def __init__(self, previous: QWidget, focus: QAction) -> None:
        super().__init__()
        self.setProperty("analysisCanvas", True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setProperty("viewActions", previous.property("viewActions"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(7, 4, 7, 5)
        layout.setSpacing(4)
        self.controls = QHBoxLayout()
        heading = QLabel("Interactive Plot")
        heading.setProperty("inspectorHeader", True)
        self.controls.addWidget(heading)
        self.controls.addStretch()
        self.auto_range = QAction(interface_icon("graph"), "Auto range", self)
        self.auto_range.triggered.connect(self._auto_range)
        self.range_button = action_button(self.auto_range)
        self.controls.addWidget(self.range_button)
        self.cursor_button = action_button()
        self.cursor_button.hide()
        self.controls.addWidget(self.cursor_button)
        self.export = action_button()
        self.export.hide()
        self.controls.addWidget(self.export)
        focus.setIcon(interface_icon("focus"))
        self.focus_button = action_button(focus)
        self.controls.addWidget(self.focus_button)
        layout.addLayout(self.controls)
        self.body = QSplitter(Qt.Orientation.Vertical)
        self.body.setChildrenCollapsible(False)
        self.body.addWidget(previous)
        self.body.setStretchFactor(0, 1)
        layout.addWidget(self.body, 1)
        self.plot = None

    def add_results(self, entries: list[tuple[str, QWidget]]) -> None:
        deck = QTabWidget()
        deck.tabBar().setExpanding(False)
        for label, output in entries:
            if isinstance(output, QLabel):
                output.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                scroll = QScrollArea()
                scroll.setWidgetResizable(True)
                scroll.setFrameShape(QScrollArea.Shape.NoFrame)
                output.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
                scroll.setWidget(output)
                deck.addTab(scroll, label)
            else:
                deck.addTab(output, label)
        self.body.addWidget(ResultsDrawer(deck, self.body))
        self.body.setStretchFactor(1, 0)

    def bind_plot(self, plot, export: QAction, export_menu: QMenu) -> None:
        self.plot = plot
        action = getattr(getattr(plot, "_materials_cursor", None), "action", None)
        if action is not None:
            action.setIcon(interface_icon("cursor"))
            self.cursor_button.setDefaultAction(action)
        self.cursor_button.setVisible(action is not None)
        self.export.setDefaultAction(export)
        self.export.setMenu(export_menu)
        self.export.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.export.show()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        style = Qt.ToolButtonStyle.ToolButtonIconOnly if self.width() < 690 else Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        for button in (self.range_button, self.cursor_button, self.export, self.focus_button):
            if button.toolButtonStyle() != style:
                button.setToolButtonStyle(style)

    def _auto_range(self) -> None:
        if self.plot is not None:
            self.plot.getViewBox().enableAutoRange()


class ResultsDrawer(QWidget):
    """Let the user open review details without refitting or disturbing plot state."""

    def __init__(self, content: QWidget, splitter: QSplitter) -> None:
        super().__init__()
        self.setObjectName("AnalysisResultsDrawer")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        row = QHBoxLayout()
        self.toggle = QToolButton()
        self.toggle.setProperty("historyObserved", True)
        self.toggle.setText("Results")
        self.toggle.setCheckable(True)
        self.toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        row.addWidget(self.toggle)
        self.summary = QLabel()
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setProperty("mdsLiteralData", True)
        row.addWidget(self.summary, 1)
        layout.addLayout(row)
        layout.addWidget(content, 1)
        content.hide()
        expanded_height = self.maximumHeight()
        self.setMaximumHeight(self.toggle.sizeHint().height() + 4)

        def toggle_result(visible: bool) -> None:
            self.toggle.setArrowType(Qt.ArrowType.DownArrow if visible else Qt.ArrowType.RightArrow)
            content.setVisible(visible)
            self.setMaximumHeight(expanded_height if visible else self.toggle.sizeHint().height() + 4)
            if visible:
                splitter.setSizes([max(300, splitter.height() - 220), 220])

        self.toggle.toggled.connect(toggle_result)
