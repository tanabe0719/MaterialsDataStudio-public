"""Named viewer lighting setups shared across CIF documents."""

import json

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import (
    QComboBox,
    QInputDialog,
    QMessageBox,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


class Presets(QWidget):
    def __init__(self, page):
        from .viewer import btn, row, t

        super().__init__()
        self.page = page
        self.storage = QSettings("MaterialsDataStudio", "CrystalLighting")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.combo = QComboBox()
        self.combo.setAccessibleName(t("Preset|プリセット"))
        self.combo.setPlaceholderText(t("Preset|プリセット"))
        self.combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.load_button = btn("Load|読込", self.load)
        self.overwrite = btn("Overwrite|上書き", lambda: self.modify(False))
        self.delete = btn("Delete|削除", lambda: self.modify(True))
        layout.addWidget(row(self.combo, self.load_button))
        layout.addWidget(row(btn("Save as…|別名保存…", self.save_as), self.overwrite, self.delete))
        self.refresh()

    def read(self):
        try:
            data = json.loads(str(self.storage.value("presets", "{}")))
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def refresh(self, name=None):
        current = name or self.combo.currentText()
        self.combo.clear()
        self.combo.addItems(sorted(self.read()))
        self.combo.setCurrentText(current)
        for button in (self.load_button, self.overwrite, self.delete):
            button.setEnabled(bool(self.combo.count()))

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def load(self):
        data = self.read().get(self.combo.currentText())
        if not isinstance(data, dict):
            self.refresh()
            return
        for key, ctrl in self.page.lights.items():
            value = data.get(key)
            if isinstance(value, (float, int)) and ctrl.minimum() <= value <= ctrl.maximum():
                ctrl.setValue(value)
        self.page.shading.setChecked(bool(data.get("shading", True)))

    def save_as(self):
        from .viewer import t

        name, ok = QInputDialog.getText(self, t("Save as…|別名保存…"), t("Preset|プリセット"))
        name = name.strip()
        if not ok or not name:
            return
        if name in self.read():
            self.refresh(name)
            self.modify(False)
        else:
            self.store(name, False)

    def modify(self, delete):
        from .viewer import t

        name = self.combo.currentText()
        title = t("Delete|削除" if delete else "Overwrite|上書き")
        if name and QMessageBox.question(self, title, name + "?") == QMessageBox.StandardButton.Yes:
            self.store(name, delete)

    def store(self, name, delete):
        items = self.read()
        if delete:
            items.pop(name, None)
        else:
            items[name] = dict(self.page.canvas.light, shading=self.page.canvas.shading)
        self.storage.setValue("presets", json.dumps(items))
        self.refresh(name)
