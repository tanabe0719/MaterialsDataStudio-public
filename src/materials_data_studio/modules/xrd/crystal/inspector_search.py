"""Find controls across the viewer's scrollable inspector tabs."""

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractSpinBox,
    QComboBox,
    QLabel,
    QLineEdit,
    QListWidget,
)
from shiboken6 import isValid

from materials_data_studio.ui.panels import matches_ui_text

from .viewer import t


class InspectorSearch(QObject):
    def __init__(self, tabs, fields):
        super().__init__(tabs)
        self.tabs = tabs
        self.fields = fields
        self.input = QLineEdit()
        self.input.setPlaceholderText(t("Search settings…|設定項目を検索…"))
        self.input.setClearButtonEnabled(True)
        self.matches = QListWidget()
        self.matches.setMaximumHeight(150)
        self.matches.hide()
        tabs.column.insertWidget(2, self.input)
        tabs.column.insertWidget(3, self.matches)
        self.hits = []
        self.input.textChanged.connect(self.search)
        self.input.returnPressed.connect(self.jump)
        self.matches.itemClicked.connect(self.jump)
        self.matches.itemActivated.connect(self.jump)
        for key, delta in [("Down", 1), ("Up", -1), ("Esc", 0)]:
            sc = QShortcut(QKeySequence(key), self.input)
            sc.setContext(Qt.ShortcutContext.WidgetShortcut)
            sc.activated.connect(lambda d=delta: self.move(d))

    def move(self, d):
        if d:
            self.matches.setCurrentRow(
                max(0, min(len(self.hits) - 1, self.matches.currentRow() + d))
            )
        else:
            self.input.clear()

    def search(self, query):
        self.matches.clear()
        self.hits.clear()
        self.matches.setVisible(bool(query.strip()))
        if not query.strip():
            return
        names = {w: k.replace("_", " ") for k, w in self.fields.items()}
        for i in range(self.tabs.stack.count()):
            page = self.tabs.stack.widget(i)
            title = self.tabs.buttons.button(i).text()
            for ctrl in page.findChildren(QObject):
                if (
                    not isinstance(ctrl, (QComboBox, QAbstractButton, QLineEdit, QAbstractSpinBox))
                    or not ctrl.isEnabled()
                ):
                    continue
                if isinstance(ctrl.parentWidget(), (QAbstractSpinBox, QComboBox)):
                    continue
                path = []
                parent = ctrl.parentWidget()
                while parent and parent != page:
                    toggle = parent.property("sectionToggle")
                    if toggle is not None:
                        path.insert(0, toggle)
                    parent = parent.parentWidget()
                caption = (
                    ctrl.text() if isinstance(ctrl, QAbstractButton) else ctrl.accessibleName()
                )
                if not caption:
                    owner = ctrl.parentWidget()
                    layout = owner.layout() if owner else None
                    if layout:
                        for j in reversed(range(layout.indexOf(ctrl))):
                            item = layout.itemAt(j)
                            w = item.widget() if item else None
                            if isinstance(w, QLabel) and len(w.text()) < 60:
                                caption = w.text()
                                break
                caption = caption or names.get(ctrl, "") or ctrl.toolTip()
                if not caption:
                    continue
                options = (
                    " ".join(ctrl.itemText(k) for k in range(ctrl.count()))
                    if isinstance(ctrl, QComboBox)
                    else ""
                )
                trail = " › ".join([title, *[w.text() for w in path]])
                if matches_ui_text(query, trail, caption, names.get(ctrl, ""), options):
                    self.hits.append((i, ctrl, path))
                    self.matches.addItem(f"{caption.replace('&&', '&')}\n{trail}")
        if self.hits:
            self.matches.setCurrentRow(0)
        else:
            self.matches.addItem(t("No matching settings|該当する設定はありません"))

    def jump(self, *_):
        row = self.matches.currentRow()
        if not 0 <= row < len(self.hits):
            return
        i, ctrl, path = self.hits[row]
        if not isValid(ctrl):
            self.search(self.input.text())
            return
        self.input.clear()
        self.tabs.setCurrentIndex(i)
        for header in path:
            header.setChecked(True)
        if ctrl.property("disclosureHeading"):
            ctrl.setChecked(True)
        ctrl.setFocus()
        page = self.tabs.stack.widget(i)
        QTimer.singleShot(0, ctrl, lambda: page.ensureWidgetVisible(ctrl, 6, 24))
