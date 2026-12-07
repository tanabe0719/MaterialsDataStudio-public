"""Shared Materials Analysis plot controls and optional fit review."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGridLayout,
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

from materials_data_studio.ui.icons import disclosure_icon, interface_icon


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
        heading = QLabel("Interactive plot")
        heading.setProperty("inspectorHeader", True)
        self.controls.addWidget(heading)
        self.controls.addStretch()
        self.auto_range = QAction(interface_icon("graph"), "Auto range", self)
        self.auto_range.triggered.connect(self._auto_range)
        self.range_button = action_button(self.auto_range)
        self.controls.addWidget(self.range_button)
        self.legend_button = action_button()
        self.legend_button.setProperty("historyObserved", False)
        self.legend_button.hide()
        self.controls.addWidget(self.legend_button)
        self.cursor_button = action_button()
        self.cursor_button.hide()
        self.controls.addWidget(self.cursor_button)
        self.export = action_button()
        self.export.hide()
        self.controls.addWidget(self.export)
        focus.setIcon(interface_icon("focus"))
        self.focus_button = action_button(focus)
        for button in (self.legend_button, self.cursor_button, self.focus_button):
            button.setProperty("plotToggle", True)
        self.controls.addWidget(self.focus_button)
        layout.addLayout(self.controls)
        self.body = QSplitter(Qt.Orientation.Vertical)
        self.body.setChildrenCollapsible(False)
        self.body.addWidget(previous)
        self.body.setStretchFactor(0, 1)
        layout.addWidget(self.body, 1)
        self.plot = None

    def set_plot_mode(self, tabs: QTabWidget) -> None:
        selector = QComboBox()
        selector.setAccessibleName("Plot mode")
        selector.setProperty("mdsTranslateItems", True)
        selector.setProperty("historyObserved", True)
        selector.addItems([tabs.tabText(i).split(" / ")[0] for i in range(tabs.count())])
        selector.setCurrentIndex(tabs.currentIndex())
        selector.currentIndexChanged.connect(tabs.setCurrentIndex)
        tabs.currentChanged.connect(selector.setCurrentIndex)
        tabs.tabBar().hide()
        self.controls.insertWidget(1, selector)

    def add_plot_settings(
        self, *cards: QWidget, visible_when: dict[QWidget, Callable[[], bool]] | None = None,
    ) -> PlotSettingsRow:
        from materials_data_studio.ui.panels import compact_forms

        groups: list[tuple[QWidget, Callable[[], bool] | None]] = []
        for card in cards:
            compact_forms(card)
            form = card.layout()
            assert isinstance(form, QFormLayout)
            while form.rowCount():
                row = form.takeRow(0)
                label = row.labelItem.widget() if row.labelItem else None
                field = row.fieldItem.widget() if row.fieldItem else None
                if field is None:
                    continue
                predicate = (visible_when or {}).get(field)
                if label is not None:
                    item = QWidget()
                    layout = QVBoxLayout(item)
                    layout.setContentsMargins(0, 0, 0, 0)
                    layout.setSpacing(1)
                    layout.addWidget(label)
                    layout.addWidget(field)
                    groups.append((item, predicate))
                else:
                    groups.append((field, predicate))
            card.deleteLater()
        layout = self.layout()
        assert isinstance(layout, QVBoxLayout)
        settings = PlotSettingsRow(groups)
        layout.insertWidget(1, settings)
        return settings

    def set_legend(self, toggle: QCheckBox) -> None:
        action = QAction(interface_icon("legend"), "Show legend", self)
        action.setCheckable(True)
        action.setChecked(toggle.isChecked())
        action.toggled.connect(toggle.setChecked)
        toggle.toggled.connect(action.setChecked)
        self.legend_button.setDefaultAction(action)
        self.legend_button.show()
        toggle.setParent(self)
        toggle.hide()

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
        for button in (self.range_button, self.legend_button, self.cursor_button, self.export, self.focus_button):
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
        self.toggle.setProperty("disclosureHeading", True)
        self.toggle.setProperty("historyObserved", True)
        self.toggle.setText("Results")
        self.toggle.setCheckable(True)
        self.toggle.setIcon(disclosure_icon(False))
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setIconSize(QSize(14, 14))
        row.addWidget(self.toggle)
        self.summary = QLabel()
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setProperty("mdsLiteralData", True)
        row.addWidget(self.summary, 1)
        self.header = row
        self.content = content
        layout.addLayout(row)
        layout.addWidget(content, 1)
        content.hide()
        expanded_height = self.maximumHeight()
        self.setFixedHeight(row.sizeHint().height())

        def toggle_result(visible: bool) -> None:
            self.toggle.setIcon(disclosure_icon(visible))
            content.setVisible(visible)
            if visible:
                self.setMinimumHeight(0)
                self.setMaximumHeight(expanded_height)
            else:
                self.setFixedHeight(row.sizeHint().height())
            splitter.setStretchFactor(0, 1)
            splitter.setStretchFactor(1, 0)
            height = 220 if visible else self.maximumHeight()
            splitter.setSizes([max(0, splitter.height() - height), height])

        self.toggle.toggled.connect(toggle_result)

    def add_header_action(self, action: QWidget) -> None:
        self.header.addWidget(action)
        if not self.toggle.isChecked():
            self.setFixedHeight(self.header.sizeHint().height())


def reveal_results(owner: QWidget, index: int = 0) -> None:
    """Open the appropriate result after a user-triggered analysis completes."""
    drawer = owner.findChild(ResultsDrawer)
    if drawer is not None:
        if isinstance(drawer.content, QTabWidget):
            drawer.content.setCurrentIndex(index)
        drawer.toggle.setChecked(True)


class PlotSettingsRow(QWidget):
    """Keep plot controls together and wrap them within the available canvas width."""

    def __init__(self, fields: list[tuple[QWidget, Callable[[], bool] | None]]) -> None:
        super().__init__()
        self.fields = fields
        self.visible_fields: list[QWidget] = []
        self.columns = 0
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(4)
        for field, _predicate in fields:
            field.setParent(self)
        self.refresh()

    def refresh(self) -> None:
        visible = [field for field, predicate in self.fields if predicate is None or predicate()]
        if self.visible_fields == visible:
            return
        self.visible_fields = visible
        self.columns = 0
        for field, _predicate in self.fields:
            field.setVisible(field in visible)
        self.setVisible(bool(visible))
        self.reflow()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.reflow()

    def reflow(self) -> None:
        fields = self.visible_fields
        if not fields:
            return
        widest = max([125, *(field.minimumSizeHint().width() for field in fields)])
        columns = max(1, min(len(fields), self.width() // (widest + 4)))
        if columns == self.columns:
            return
        self.columns = columns
        for index, field in enumerate(fields):
            row, column = divmod(index, columns)
            self.grid.addWidget(field, row, column)
