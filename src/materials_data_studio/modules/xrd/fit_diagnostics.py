"""On-demand review and residual search, shared by both refinement workspaces."""

from __future__ import annotations

import hashlib

import numpy as np
import pyqtgraph as pg
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from materials_data_studio.ui.localization import tr

from .fit_quality import assess, residual_peaks


def number(value):
    return f"{value:.6g}" if value is not None and np.isfinite(value) else "N/A"


def fill(table, headers, rows):
    table.clear()
    table.setColumnCount(len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setRowCount(len(rows))
    for i, row in enumerate(rows):
        for j, val in enumerate(row):
            table.setItem(i, j, QTableWidgetItem(str(val)))
    table.resizeColumnsToContents()


class Diagnostics(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.fit = None
        self.baseline = {}
        self.context = None
        self.rows = []
        self.review = []
        root = QVBoxLayout(self)
        self.caption = QLabel()
        self.caption.setWordWrap(True)
        root.addWidget(self.caption)
        self.pages = QTabWidget()
        root.addWidget(self.pages)
        self.summary = QTableWidget()
        self.errors = QTableWidget()
        self.matrix = QTableWidget()
        self.peaks = QTableWidget()
        for t in (self.summary, self.errors, self.matrix, self.peaks):
            t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.pages.addTab(self.summary, tr("Quality"))
        self.pages.addTab(self.errors, tr("Parameters"))
        self.pages.addTab(self.matrix, tr("Correlations"))
        page = QWidget()
        layout = QHBoxLayout(page)
        layout.addWidget(self.peaks)
        self.plot = pg.PlotWidget(background=self.palette().base().color().name())
        self.plot.setMinimumSize(130, 95)
        layout.addWidget(self.plot, 2)
        self.pages.addTab(page, tr("Unexplained peaks"))
        self.peaks.cellClicked.connect(self.zoom)
        self.search = QPushButton(tr("Search residual peaks"))
        self.search.clicked.connect(self.open_search)
        layout.addWidget(self.search)
        self.pages.currentChanged.connect(self.render_page)

    def bind(self, fit, key, review=()):
        if self.fit is fit and getattr(self, "key", None) == key and self.review == list(review):
            return
        self.fit = fit
        self.key = key
        self.review = list(review)
        self.context = None
        if self.isVisible():
            self.update_data()

    def showEvent(self, event):
        super().showEvent(event)
        if self.context is not self.fit or not self.fit:
            self.update_data()

    def update_data(self):
        f = self.fit
        self.context = f
        self.pages.setVisible(f is not None)
        if f is None:
            self.caption.setText(tr("No fit result"))
            return
        self.rows, rho = residual_peaks(f)
        stats = f.statistics
        issues = [tr(i) for i in dict.fromkeys(self.review or assess(f))]
        if f.warnings:
            issues.extend(
                tr(w)
                for w in f.warnings
                if w not in self.review and ("singular" in w or "correlation" in w.lower())
            )
        if stats.le_bail_converged is False:
            issues.append(tr("Check the starting cell and increase intensity cycles."))
        if stats.r_wp > 0.25:
            issues.append(tr("Check the background, instrument profile and missing phases."))
        if any("bound" in i for i in (*self.review, *assess(f))):
            issues.append(tr("Verify parameter units and bounds before retrying."))
        matrix = f.correlation_matrix
        if matrix is not None and np.any(abs(np.triu(matrix, 1)) > 0.95):
            issues.append(tr("Strong correlation. Fix redundant parameters and refine in stages."))
        if stats.nonlinear_parameters + stats.linear_parameters >= stats.data_points / 2:
            issues.append(tr("Too few observations per parameter. Reduce the model."))
        if self.rows:
            issues.append(
                tr(
                    "Check systematic shifts before adding a phase. Lower Rwp alone is not evidence of a phase."
                )
            )
        self.caption.setText(" · ".join(issues[:3]) or tr("No quality flags"))
        self.caption.setToolTip("\n".join(issues))
        current = [
            stats.r_wp,
            stats.r_p,
            stats.net_rwp,
            stats.rexp,
            stats.r_wp / stats.rexp if stats.rexp else None,
            rho,
            stats.max_standardized,
            len(self.rows),
            stats.rms_residual,
        ]
        labels = [
            "Rwp",
            "Rp",
            tr("Net Rwp"),
            "Rexp",
            "GoF",
            tr("Lag-1 residual correlation"),
            tr("Maximum |residual / σ|"),
            tr("Unexplained peaks"),
            "RMS",
        ]
        # A lower score is not comparable after a range, mask or input change.
        signature = hashlib.sha256()
        for array in (f.x, f.observed, f.fit_mask):
            signature.update(np.ascontiguousarray(array).view(np.uint8))
        self.current = (signature.digest(), current)
        prior = self.baseline.get(self.key)
        before = prior[1] if prior and prior[0] == self.current[0] else None
        if before:
            self.caption.setText(
                tr(
                    "Phase addition needs independent confirmation. Compare residuals and parameter correlations."
                )
                + " "
                + self.caption.text()
            )
        elif prior:
            self.caption.setText(
                tr("Input or fit range changed. Comparison unavailable.")
                + " "
                + self.caption.text()
            )
        rows = [
            (label, number(v), number(before[i]) if before else "—")
            for i, (label, v) in enumerate(zip(labels, current, strict=True))
        ]
        rows.extend(
            [
                (tr("Optimizer"), tr("Succeeded") if stats.success else tr("Not converged"), ""),
                (
                    tr("Intensity extraction"),
                    "N/A"
                    if stats.le_bail_converged is None
                    else tr("Converged")
                    if stats.le_bail_converged
                    else tr("Not converged"),
                    "",
                ),
            ]
        )
        headers = [tr("Metric"), tr("Value"), tr("Before phase addition")]
        if hasattr(self.owner, "sequence"):
            seq = self.owner.sequence
            ids = [row.dataset_id for row in seq.patterns]
            if self.key[1] in ids:
                index = ids.index(self.key[1])
                for offset, title in ((-1, "Previous"), (1, "Next")):
                    neighbor = index + offset
                    other = seq.results.get(ids[neighbor], {}) if 0 <= neighbor < len(ids) else {}
                    stats_ = other.get("fit", {}).get("statistics", {}) if other.get("fit") else {}
                    cols = [
                        "r_wp",
                        "r_p",
                        "net_rwp",
                        "rexp",
                        None,
                        None,
                        "max_standardized",
                        None,
                        "rms_residual",
                    ]
                    headers.append(tr(title))
                    peaks = stats_.get("residual_candidates")
                    if peaks is not None:
                        stats_ = {**stats_, "peak_count": len(peaks)}
                    cols[5] = "lag_one"
                    cols[7] = "peak_count"
                    rows = [
                        (*row, number(stats_.get(cols[i])) if i < len(cols) and cols[i] else "—")
                        for i, row in enumerate(rows)
                    ]
        fill(self.summary, headers, rows)
        self.render_page()

    def render_page(self, *_):
        f = self.fit
        if not f or self.context is not f:
            return
        page = self.pages.currentIndex()
        if page == 1:
            fill(
                self.errors,
                [tr("Parameter"), tr("Value"), tr("Std. error"), tr("State"), tr("Unit")],
                [
                    (
                        key,
                        number(p.value),
                        number(p.standard_error) if p.refine else "—",
                        tr(p.status),
                        p.unit,
                    )
                    for key, p in f.parameters.items()
                ],
            )
        elif page == 2:
            names = f.correlation_names
            m = f.correlation_matrix
            if m is None or not names:
                fill(self.matrix, [tr("Correlations")], [("N/A",)])
                return
            fill(self.matrix, names, [[number(v) for v in row] for row in m])
            self.matrix.setVerticalHeaderLabels(names)
            for i, row in enumerate(m):
                for j, value in enumerate(row):
                    if not np.isfinite(value):
                        continue
                    item = self.matrix.item(i, j)
                    if item is None:
                        continue
                    color = QColor("#2563eb" if value > 0 else "#c2410c")
                    color.setAlphaF(0.62 * min(1.0, abs(value)))
                    item.setBackground(color)
                    item.setToolTip(f"{names[i]} × {names[j]}: {value:.5g}")
        elif page == 3:
            fill(
                self.peaks,
                ["2θ (°)", tr("Residual"), "FWHM (°)"],
                [tuple(map(number, row)) for row in self.rows],
            )
            self.plot.clear()
            self.plot.plot(
                f.x, np.where(f.fit_mask, f.residual, np.nan), connect="finite", pen="#6085bf"
            )
            if self.rows:
                x, y, _ = zip(*self.rows, strict=True)
                self.plot.plot(x, y, pen=None, symbol="o", symbolSize=8, symbolBrush="#dd7834")
            self.plot.enableAutoRange()
            self.search.setEnabled(bool(self.rows))

    def zoom(self, i, _):
        x, _, width = self.rows[i]
        self.plot.setXRange(x - 4 * width, x + 4 * width)
        self.plot.getViewBox().setAutoVisible(y=True)

    def open_search(self):
        from materials_data_studio.core.models import Dataset, ModuleType
        from materials_data_studio.core.project_state import ProjectState

        from .le_bail_phases import from_dataset
        from .phase_overlays import phase_label
        from .phase_window import PhaseSearchWindow

        f = self.fit
        if f is None or not self.rows:
            return
        dialog = None
        try:
            wave = f.parameters["wavelength"].value
            mask = f.fit_mask
            dataset = Dataset(
                "Residual",
                ModuleType.XRD,
                {"x": f.x[mask], "intensity": f.residual[mask]},
                metadata={"wavelength_a": wave},
            )
            dialog = PhaseSearchWindow(
                ProjectState(datasets=[dataset]), self, selected_dataset_id=dataset.dataset_id
            )
            dialog.form.radiation.setCurrentText(self.owner.radiation.currentText())
            dialog.form.numeric["wavelength"].setValue(wave)
            dialog.analysis = {}
            dialog._peaks_ready(
                [
                    dict(position=x, intensity=y, width=w, included=True, origin="fitted")
                    for x, y, w in self.rows
                ]
            )
            dialog.residual_transfer = True
            dialog.markers_button.hide()
            dialog.ticks_button.hide()
            dialog.add_button.setText(tr("Add phases to fit"))
            dialog.add_button.clicked.disconnect()
            dialog.add_button.clicked.connect(dialog.accept)
            if dialog.exec() and self.fit is f and dialog.current_results():
                additions = []
                for hit in dialog.selected_results():
                    ds = Dataset(
                        phase_label(hit),
                        ModuleType.XRD,
                        {},
                        metadata={"edited_cif": hit["cif"], "is_simulated_phase": True},
                    )
                    additions.append(from_dataset(ds))
                if additions:
                    old_key = self.key
                    before = self.current
                    self.owner.add_search_models(additions)
                    self.baseline[old_key] = before
        except (ValueError, KeyError, RuntimeError, IndexError, OSError) as exc:
            QMessageBox.warning(self, tr("Search residual peaks"), str(exc))
        finally:
            if dialog is not None:
                dialog.deleteLater()
