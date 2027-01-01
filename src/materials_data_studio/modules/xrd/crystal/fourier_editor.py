"""Site harmonics. Keep a compact JSON representation for pasting and sessions."""

import json

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QComboBox, QFormLayout

from .modulation import coefficients
from .viewer import btn, row, section, spin, t


class Harmonics:
    def __init__(self, waves, parent):
        self.w = waves
        self.raw = waves.raw
        form = section(parent, "Edit harmonics|高調波を編集", False)
        self.term = QComboBox()
        self.term.currentIndexChanged.connect(self.select)
        form.addWidget(self.term)
        box = QFormLayout()
        box.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.addLayout(box)
        self.site = QComboBox()
        box.addRow(t("Site|サイト"), self.site)
        self.controls = {}
        for key, title in [
            ("n", "n"),
            ("offset", "Phase|位相"),
            ("A", "A · sin xyz"),
            ("B", "B · cos xyz"),
            ("C", "C · sin occ"),
            ("D", "D · cos occ"),
        ]:
            fields = (
                [spin(1, 1, 1000, 1)]
                if key == "n"
                else [spin(0, -1000, 1000, 0.001) for _ in range(3 if key in ("A", "B") else 1)]
            )
            if key == "n":
                fields[0].setDecimals(0)
            for field in fields:
                field.setKeyboardTracking(False)
                field.setMinimumWidth(45)

            self.controls[key] = fields
            if len(fields) > 1:
                for axis, x in zip("xyz", fields, strict=True):
                    box.addRow(title[:-3] + axis, x)
            else:
                box.addRow(t(title), fields[0])
        form.addWidget(row(btn("Apply|反映", self.apply), btn("Remove|削除", self.remove)))
        self.data = []
        self.text = None
        self.refresh()

    def refresh(self):
        new = self.raw.text(), self.w.p.c.text
        if self.text == new:
            return
        self.data = coefficients(self.w.p.c, new[0])
        self.text = new
        self.site.clear()
        self.site.addItems(sorted({s.split(" · ")[0] for s in self.w.p.c.styles}))
        with QSignalBlocker(self.term):
            old = self.term.currentIndex()
            self.term.clear()
            self.term.addItems(
                [f"{i + 1} · {a['site']} · n={a.get('n', 1)}" for i, a in enumerate(self.data)]
            )
            self.term.setCurrentIndex(max(0, min(old, len(self.data) - 1)))
        self.select(self.term.currentIndex())

    def select(self, i):
        if 0 <= i < len(self.data):
            a = self.data[i]
            self.site.setCurrentText(a["site"])
            for k, fields in self.controls.items():
                for x, v in zip(fields, a[k] if len(fields) > 1 else [a.get(k, 1)], strict=True):
                    x.setRange(min(x.minimum(), v), max(x.maximum(), v))
                    x.setValue(v)

    def write(self):
        self.raw.setText(json.dumps(self.data, separators=(",", ":")))
        self.refresh()
        self.w.lab.changed()

    def remove(self):
        i = self.term.currentIndex()
        if 0 <= i < len(self.data):
            self.data.pop(i)
            self.write()

    def apply(self):
        i = self.term.currentIndex()
        a: dict = {"site": self.site.currentText()}
        for k, fields in self.controls.items():
            a[k] = [f.value() for f in fields] if len(fields) > 1 else fields[0].value()
        a["n"] = int(a["n"])
        if i < 0:
            self.data.append(a)
        else:
            self.data[i] = a
        self.write()
