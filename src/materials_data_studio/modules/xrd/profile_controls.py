"""Native Qt controls shared by Peak Fitting and Sequential Le Bail."""

import math
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from materials_data_studio.ui.localization import tr

from .profile_options import AXES, FP_KEYS, MIX, PROFILES, STEPS, read_resolution


def combo(items):
    widget = QComboBox()
    for item in items:
        widget.addItem(item)
    return widget


def row(*widgets):
    layout = QHBoxLayout()
    for widget in widgets:
        layout.addWidget(widget)
    return layout


def number():
    field = QSpinBox()
    field.setRange(1, 99)
    field.setPrefix("P")
    return field


class ProfileControls(QWidget):
    def __init__(self, dialog, options):
        super().__init__()
        self.fp = dialog.fp
        self.dialog = dialog
        layout = QVBoxLayout(self)
        self.instrument = QLabel()
        load = QPushButton(tr("Load instrument…"))
        load.clicked.connect(self.load_file)
        clear = QPushButton(tr("Clear"))
        clear.clicked.connect(self.clear_file)
        layout.addLayout(row(load, self.instrument, clear))
        form = QFormLayout()
        layout.addLayout(form)
        if self.fp:
            self.profile = QComboBox()
            for code, name in PROFILES.items():
                self.profile.addItem(f"{code} · {name}", code)
            form.addRow(tr("Profile function"), self.profile)
            self.limit = QDoubleSpinBox()
            self.limit.setRange(0, 180)
            self.limit.setSuffix("°")
            self.fcj = QCheckBox(tr("Separate S_L and D_L"))
            form.addRow(tr("Asymmetry limit"), row(self.limit, self.fcj))
        label = QLabel(
            tr(
                "Phase numbers follow the phase list. Override only the terms you want to change. Blank values inherit the model."
            )
        )
        label.setWordWrap(True)
        layout.addWidget(label)
        self.phase = number()
        self.size_model = combo(["—", "isotropic", "uniaxial", "ellipsoidal"])
        self.strain = combo(["—", "isotropic", "uniaxial", "generalized"])
        self.size_values = QLineEdit()
        self.strain_values = QLineEdit()
        self.size_axis = QLineEdit()
        self.strain_axis = QLineEdit()
        self.phase_form = QFormLayout()
        layout.addLayout(self.phase_form)
        self.phase_form.addRow(tr("Phase"), self.phase)
        for title, model, values, axis in (
            ("Size (µm)", self.size_model, self.size_values, self.size_axis),
            ("Mustrain", self.strain, self.strain_values, self.strain_axis),
        ):
            values.setPlaceholderText(tr("Components"))
            axis.setPlaceholderText("h, k, l")
            self.phase_form.addRow(tr(title), row(model, values, axis))
            model.currentTextChanged.connect(
                lambda t, v=values, a=axis: (v.setEnabled(t != "—"), a.setEnabled(t == "uniaxial"))
            )
        if self.fp:
            self.stephens = QCheckBox(tr("Native Stephens strain"))
            self.shift = combo(["Off", "cos φ", "sin φ"])
            self.axis = QLineEdit()
            self.phase_form.addRow(self.stephens)
            self.phase_form.addRow(tr("Shift axis"), row(self.shift, self.axis))
        self.phase.valueChanged.connect(self.switch)
        self.scope = combo([tr("Phase"), tr("Instrument")])
        self.param = QComboBox()
        self.scope.currentIndexChanged.connect(self.update_terms)
        self.update_terms()
        add = QPushButton(tr("Add parameter"))
        add.clicked.connect(self.add)
        remove = QPushButton(tr("Remove"))
        remove.clicked.connect(self.remove)
        layout.addLayout(row(self.scope, self.param, add, remove))
        self.table: Any = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            [
                tr(t)
                for t in (
                    "Parameter",
                    "Value",
                    "Refine",
                    "Minimum",
                    "Maximum",
                    "Link",
                    "Factor",
                    "Offset",
                )
            ]
        )
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.setMinimumHeight(180)
        self.table.verticalHeader().setVisible(False)
        self.table.setColumnWidth(0, 150)
        self.table.setColumnWidth(2, 68)
        layout.addWidget(self.table, 1)
        note = QLabel(
            tr(
                "Linked value = factor × source + offset. Choose an independent row as source. Indices start at 0."
            )
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        if self.fp:
            self.profile.currentIndexChanged.connect(self.update_terms)
            self.fcj.toggled.connect(self.update_terms)
            self.stephens.toggled.connect(self.update_terms)
            self.shift.currentIndexChanged.connect(self.update_terms)
        self.load(options)

    def update_terms(self):
        self.param.clear()
        code = self.profile.currentData() if self.fp else 7
        if self.scope.currentIndex():
            self.param.addItems(
                [
                    "BF mult",
                    "Zero",
                    "Lam",
                    "I(L2)/I(L1)",
                    "U",
                    "V",
                    "W",
                    "X",
                    "Y",
                    "Z",
                    "SH/L",
                    "Shift",
                    "Transparency",
                    "DisplaceX",
                    "DisplaceY",
                ]
            )
        else:
            self.param.addItems([*AXES, *(MIX if code == 7 else ())])
            for name, n in (("Size", 6), ("Mustrain", 15), ("HStrain", 6)):
                if code == 7 or name == "HStrain":
                    self.param.addItems([f"{name}[{i}]" for i in range(n)])
            if self.fp:
                self.param.addItems(list(FP_KEYS[:4]))
                if code == 7:
                    self.param.addItem("IG")
                    if self.fcj.isChecked():
                        self.param.addItems(["S_L", "D_L"])
                if code in (5, 6, 11):
                    self.param.addItems(["Eta0", "Eta slope"])
                if code == 11:
                    self.param.addItems(["Ur", "Vr", "Wr", "EtaR", "SlopeR"])
                if self.shift.currentIndex():
                    self.param.addItem("SHF1")
                if not self.stephens.isChecked() or code != 7:
                    return
                self.param.addItem("Xi")
                self.param.addItems(
                    sorted({"S" + s for _, terms in STEPS.values() for s in terms.split()})
                )

    def clear_file(self):
        self.irf = None
        self.instrument.setText("—")

    def load_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Load instrument…"), "", "*.irf" if self.fp else "*.instprm"
        )
        if not path:
            return
        try:
            data = read_resolution(Path(path).read_text(encoding="utf-8-sig"), self.fp)
            if self.fp:
                self.irf = data
                self.instrument.setText(f"IRF · Res {data['mode']}")
            else:
                for k, v in data.items():
                    if k in self.dialog.entries:
                        self.dialog.entries[k].setText(str(v))
                        self.dialog.checks[k].setChecked(False)
                self.instrument.setText(tr("Profile imported · use scan wavelength and zero"))
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, tr("Instrument"), str(exc))

    def save_phase(self):
        d = {}
        for key, model, values, axis in (
            ("Size", self.size_model, self.size_values, self.size_axis),
            ("Mustrain", self.strain, self.strain_values, self.strain_axis),
        ):
            if model.currentIndex() > 0:
                d[key + " model"] = model.currentText()
                d[key] = values.text()
                if model.currentIndex() == 2:
                    d[key + " axis"] = axis.text()
        if self.fp:
            if self.stephens.isChecked():
                d["stephens"] = True
            if self.shift.currentIndex():
                d.update(
                    shift_mode=1 if self.shift.currentIndex() == 1 else -1,
                    shift_axis=self.axis.text(),
                )
        if d:
            self.phases[self.current] = d
        else:
            self.phases.pop(self.current, None)

    def switch(self):
        self.save_phase()
        self.show_phase()

    def show_phase(self):
        self.current = f"P{self.phase.value()}"
        d = self.phases.get(self.current, {})

        def text(key, default=""):
            raw = d.get(key, default)
            return raw if isinstance(raw, str) else ", ".join(map(str, raw))

        for key, model, values, axis in (
            ("Size", self.size_model, self.size_values, self.size_axis),
            ("Mustrain", self.strain, self.strain_values, self.strain_axis),
        ):
            model.setCurrentText(d.get(key + " model", "—"))
            values.setText(text(key))
            axis.setText(text(key + " axis", "0, 0, 1"))
            values.setEnabled(model.currentIndex() > 0)
            axis.setEnabled(model.currentIndex() == 2)
        if self.fp:
            self.stephens.setChecked(d.get("stephens", False))
            self.shift.setCurrentIndex({0: 0, 1: 1, -1: 2}[d.get("shift_mode", 0)])
            self.axis.setText(text("shift_axis", "0, 0, 1"))

    def add(self):
        key = ("" if self.scope.currentIndex() else self.current + ".") + self.param.currentText()
        if key in self.keys():
            self.table.selectRow(self.keys().index(key))
            return
        self.insert(key, {})
        self.links()
        self.table.scrollToBottom()

    def keys(self):
        return [self.table.item(i, 0).text() for i in range(self.table.rowCount())]

    def remove(self):
        i = self.table.currentRow()
        if i >= 0:
            if any(
                self.table.cellWidget(j, 5).currentText() == self.keys()[i]
                for j in range(self.table.rowCount())
            ):
                QMessageBox.warning(self, tr("Link"), tr("Remove the link first."))
                return
            self.table.removeRow(i)
            self.links()

    def insert(self, name, rule):
        i = self.table.rowCount()
        self.table.insertRow(i)
        from PySide6.QtCore import Qt

        item = QTableWidgetItem(name)
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.table.setItem(i, 0, item)
        for j, k in ((1, "value"), (3, "min"), (4, "max"), (6, "factor"), (7, "offset")):
            self.table.setItem(
                i, j, QTableWidgetItem(str(rule[k]) if rule.get(k) is not None else "")
            )
        check = QCheckBox()
        check.setChecked(rule.get("refine", False))
        self.table.setCellWidget(i, 2, check)
        link = combo([rule.get("link", "")])
        link.currentTextChanged.connect(lambda t: check.setEnabled(not t))
        self.table.setCellWidget(i, 5, link)

    def links(self):
        keys = self.keys()
        for i, k in enumerate(keys):
            link = self.table.cellWidget(i, 5)
            old = link.currentText()
            link.clear()
            link.addItems([""] + [v for v in keys if v != k])
            link.setCurrentText(old)

    def load(self, options):
        self.phases = dict(options.get("phase_profiles", {}))
        self.show_phase()
        self.clear_file()
        if self.fp:
            self.profile.setCurrentIndex(self.profile.findData(options.get("npr", 7)))
            self.limit.setValue(options.get("asym_limit", 90.0))
            self.fcj.setChecked(options.get("fcj", False))
            self.irf = options.get("irf")
            if self.irf:
                self.instrument.setText(f"IRF · Res {self.irf['mode']}")
        self.table.setRowCount(0)
        for k, r in options.get("rules", {}).items():
            self.insert(k, r)
        self.links()

    def collect(self, options):
        self.save_phase()
        phases = {}
        for k, d in self.phases.items():
            out = dict(d)
            for name, raw in d.items():
                if name in ("Size", "Mustrain") or name.endswith("axis"):
                    v = (
                        [float(t) for t in raw.replace(",", " ").split()]
                        if isinstance(raw, str)
                        else list(raw)
                    )
                    if not v or not all(map(math.isfinite, v)):
                        raise ValueError(k + " · " + name)
                    if name.endswith("axis") and (
                        len(v) != 3 or not any(v) or not all(float(a).is_integer() for a in v)
                    ):
                        raise ValueError(k + " · " + name)
                    if name in ("Size", "Mustrain"):
                        model = d[name + " model"]
                        count = {"isotropic": 1, "uniaxial": 2, "ellipsoidal": 6}.get(model)
                        if (count and len(v) != count) or (
                            self.fp and model == "generalized" and len(v) != 15
                        ):
                            raise ValueError(f"{k} {name} · {count or 15}")
                    out[name] = v
            phases[k] = out
        rules = {}
        for i, k in enumerate(self.keys()):
            link = self.table.cellWidget(i, 5).currentText()
            r = dict(refine=self.table.cellWidget(i, 2).isChecked() and not link, link=link)
            for j, name in ((1, "value"), (3, "min"), (4, "max"), (6, "factor"), (7, "offset")):
                raw = self.table.item(i, j).text().strip()
                if raw:
                    r[name] = float(raw)
                    if not math.isfinite(r[name]):
                        raise ValueError(k)
            rules[k] = r
        if "BF mult" in rules and not options.get("background_table"):
            raise ValueError(tr("Import a background table first."))
        if (
            self.fp
            and self.profile.currentData() != 7
            and (
                self.irf
                or self.fcj.isChecked()
                or any(ph.get("stephens") for ph in phases.values())
            )
        ):
            raise ValueError(tr("Select TCH for IRF, S_L/D_L or Stephens strain."))
        if self.fp and (
            self.profile.currentData() != 7
            or self.irf
            or self.fcj.isChecked()
            or self.limit.value() != 90
            or phases
            or rules
        ):
            options.update(
                npr=self.profile.currentData(),
                fcj=self.fcj.isChecked(),
                asym_limit=self.limit.value(),
                irf=self.irf,
            )
        if phases or rules or "npr" in options:
            options.update(advanced=True, phase_profiles=phases, rules=rules)
