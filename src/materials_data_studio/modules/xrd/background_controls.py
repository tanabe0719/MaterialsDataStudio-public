"""Shared background editor for both external-engine workspaces."""

import itertools
from math import isfinite

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from materials_data_studio.ui.localization import tr

from .external_background import DEFAULT, FP_MODELS, MODELS, free_indices


class BackgroundEditor(QWidget):
    def __init__(self, options, fp):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.model = QComboBox()
        for key, label in (MODELS | (FP_MODELS if fp else {})).items():
            self.model.addItem(tr(label), key)
        layout.addWidget(self.model)
        self.bkpos = QLineEdit("35")
        self.bkpos.setToolTip("Bkpos (°)")
        self.bkpos.setAccessibleName("Bkpos (°)")
        layout.addWidget(self.bkpos)
        row = QHBoxLayout()
        self.title = QLabel()
        row.addWidget(self.title)
        self.degree = QSpinBox()
        self.degree.setRange(0, 63)
        row.addWidget(self.degree)
        for label, state in (("Refine all", True), ("Fix all", False)):
            button = QPushButton(tr(label))
            button.setAutoDefault(False)
            button.clicked.connect(lambda checked=False, value=state: self.check_all(value))
            row.addWidget(button)
        layout.addLayout(row)
        self.seed = QCheckBox(tr("Estimate zero starting values"))
        layout.addWidget(self.seed)
        self.robust = QCheckBox(tr("Limit outlier influence (FullProf)"))
        self.robust.setVisible(fp)
        layout.addWidget(self.robust)
        self.filter_window = QSpinBox()
        self.filter_window.setRange(3, 99999)
        self.filter_window.setSingleStep(2)
        self.filter_window.setPrefix(tr("Window (points)") + " ")
        layout.addWidget(self.filter_window)
        self.extra = QLineEdit()
        layout.addWidget(self.extra)
        table_row = QHBoxLayout()
        load = QPushButton(tr("Import background…"))
        load.setAutoDefault(False)
        load.clicked.connect(self.import_table)
        table_row.addWidget(load)
        self.clear = QPushButton()
        self.clear.setAutoDefault(False)
        self.clear.clicked.connect(lambda: self.set_table(None))
        table_row.addWidget(self.clear)
        layout.addLayout(table_row)
        self.rows = []
        self.fields = QVBoxLayout()
        layout.addLayout(self.fields)
        self.model.currentIndexChanged.connect(self.reset_model)
        self.degree.valueChanged.connect(self.resize_rows)
        self.load(options)

    def set_table(self, table):
        self.table = table
        self.clear.setText(tr("Clear") + (f" ({len(table[0])})" if table else ""))
        self.clear.setEnabled(bool(table))

    def import_table(self):
        from pathlib import Path

        from .external_background import read_table

        path, _ = QFileDialog.getOpenFileName(
            self, tr("Import background…"), "", "*.bac *.xy *.dat *.txt *.csv"
        )
        if path:
            try:
                self.set_table(read_table(Path(path).read_text(encoding="utf-8-sig")))
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, tr("Background"), str(exc))

    def check_all(self, checked):
        for _, _, check in self.rows:
            check.setChecked(checked)

    def reset_model(self):
        mode = self.model.currentData()
        points = mode.endswith("interpolate") or mode in ("spline", "points")
        self.title.setText(tr("Points" if points else "Degree"))
        self.bkpos.setVisible(mode == "pcr")
        self.filter_window.setVisible(mode == "filter")
        self.extra.setVisible(mode in ("debye", "spline", "points"))
        self.extra.clear()
        self.extra.setPlaceholderText(
            tr("Debye distances (Å)") if mode == "debye" else tr("2θ positions (°)")
        )
        self.degree.setRange(2 if points else 0, 64 if points else 63)
        self.resize_rows()
        for _, entry, check in self.rows:
            entry.setText("0")
            check.setChecked(False)

    def resize_rows(self):
        mode = self.model.currentData()
        points = mode.endswith("interpolate") or mode in ("spline", "points")
        n = self.degree.value() + int(not points)
        while len(self.rows) > n:
            widget, _, _ = self.rows.pop()
            self.fields.removeWidget(widget)
            widget.hide()
            widget.deleteLater()
        while len(self.rows) < n:
            widget = QWidget()
            row = QHBoxLayout(widget)
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(QLabel(f"B{len(self.rows)}"))
            entry = QLineEdit("0")
            check = QCheckBox(tr("Refine"))
            row.addWidget(entry, 1)
            row.addWidget(check)
            self.fields.addWidget(widget)
            self.rows.append((widget, entry, check))

    def load(self, options):
        mode = options.get("background_type", DEFAULT)
        self.bkpos.setText(str(options.get("bkpos",35)))
        self.set_table(options.get("background_table"))
        self.model.setCurrentIndex(self.model.findData(mode))
        self.reset_model()
        self.degree.setValue(len(options["Background"]) - int(self.degree.minimum() == 0))
        self.filter_window.setValue(options.get("filter_window", 201))
        self.robust.setChecked(options.get("robust_profile", False))
        self.seed.setChecked(options.get("background_seed", True))
        self.extra.setText(
            ", ".join(
                map(
                    str,
                    options.get("background_radii" if mode == "debye" else "background_nodes", []),
                )
            )
        )
        free = free_indices(options)
        for i, (_, entry, check) in enumerate(self.rows):
            entry.setText(str(options["Background"][i] or 0))
            check.setChecked(i in free)

    def collect(self, options):
        mode = self.model.currentData()
        values = [float(entry.text()) for _, entry, _ in self.rows]
        extra = [float(s) for s in self.extra.text().split(",") if s.strip()]
        if not mode or not all(map(isfinite, values + extra)):
            raise ValueError(tr("Background"))
        if mode == "debye":
            if not 0 < len(extra) < len(values) or min(extra) <= 0:
                raise ValueError(tr("Debye distances (Å)"))
            options["background_radii"] = extra
        if mode == "points" or (mode == "spline" and extra):
            if len(extra) != len(values) or any(a >= b for a, b in itertools.pairwise(extra)):
                raise ValueError(tr("2θ positions (°)"))
            options["background_nodes"] = extra
        if mode=="pcr":
            options["bkpos"]=float(self.bkpos.text())
            if not 0 < options["bkpos"] <= 180:
                raise ValueError("Check Bkpos")
        if mode == "filter":
            options["filter_window"] = self.filter_window.value()
        if self.robust.isChecked():
            options["robust_profile"] = True
        if self.table:
            options["background_table"] = self.table
        options.update(
            Background=values, background_type=mode, background_seed=self.seed.isChecked()
        )
        free = [
            f"Background[{i}]" for i, (_, _, check) in enumerate(self.rows) if check.isChecked()
        ]
        options["refine"].extend(["Background"] if len(free) == len(values) else free)
