"""Shared interactive controls and export data for the crystal analysis panels."""

from typing import Any

import numpy as np
from PySide6.QtCore import QEvent, QObject, QTimer

from materials_data_studio.core.models import PlotStyle
from materials_data_studio.plotting.plot_spec import CurveSpec, PlotSpec
from materials_data_studio.plotting.pyqtgraph_backend import apply_plot_theme, create_plot_widget
from materials_data_studio.ui.theme import current_theme


def graph():
    widget: Any = create_plot_widget(cursor=False)
    widget.setMinimumWidth(80)
    for side in ("left", "bottom"):
        widget.getAxis(side).enableAutoSIPrefix(False)
    return widget


def clear_plot(widget):
    widget.clear()
    widget._materials_plot_spec = None


def publish(widget, series, *, points=False, legend=False):
    """Keep original coordinates for data export, excluding draggable overlays."""
    spec = PlotSpec(
        widget.getAxis("bottom").labelText, widget.getAxis("left").labelText, legend_enabled=legend
    )
    for name, x, y, color in series:
        if len(x):
            style = PlotStyle(
                color=color, line_style="none" if points else "-", marker="o" if points else "none"
            )
            spec.curves.append(CurveSpec(np.asarray(x, float), np.asarray(y, float), name, style))
    widget._materials_plot_spec = spec if spec.curves else None
    apply_plot_theme(widget, current_theme())


class ThemeSync(QObject):
    def __init__(self, page):
        super().__init__(page)
        self.plots = (page.plot, page.lab.atoms.g, page.lab.waves.plot)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.apply)
        page.installEventFilter(self)
        self.apply()

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.StyleChange, QEvent.Type.PaletteChange, QEvent.Type.Show):
            self.timer.start(0)
        return False

    def apply(self):
        for plot in self.plots:
            apply_plot_theme(plot, current_theme())
