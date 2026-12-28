"""Shared branch quality and molar-unit controls."""

import numpy as np
from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QLineEdit, QMessageBox

from materials_data_studio.core.quality_filter import channel, set_cutoff


def add_cutoff(widget, form):
    field = widget.quality_cutoff = QLineEdit()
    from .localization import tr

    field.setPlaceholderText(tr("Off"))
    field.setToolTip(
        tr("Keep values strictly above this cutoff. Leave blank to restore all points.")
    )
    field.setClearButtonEnabled(True)
    form.addRow("Cutoff / 下限", field)
    widget.quality_form = form

    def apply():
        dataset = widget.dataset_list.current_dataset()
        if not dataset or not field.isModified():
            return
        try:
            value = float(field.text()) if field.text().strip() else None
            if value != dataset.metadata.get("quality_cutoff"):
                set_cutoff(widget.state, dataset, value)
                widget._load_selected(dataset)
        except ValueError as exc:
            QMessageBox.warning(widget, "Cutoff", str(exc))
        load_cutoff(widget, dataset)

    field.editingFinished.connect(apply)


def load_cutoff(widget, dataset):
    field = widget.quality_cutoff
    key, name = channel(dataset) if dataset else ("", "")
    form = widget.quality_form
    caption = name + " >" if key else ""
    form.labelForField(field).setText(caption)
    field.setAccessibleName(caption)
    form.setRowVisible(field, bool(key))
    field.setEnabled(
        bool(key and key in dataset.raw_data and np.isfinite(dataset.raw_data[key]).any())
    )
    value = dataset.metadata.get("quality_cutoff") if dataset else None
    field.setText("" if value is None else str(value))
    if hasattr(widget, "molar_mass"):
        sync_units(widget)


def sync_units(widget):
    dataset = widget.dataset_list.current_dataset()
    enabled = bool(dataset and float(dataset.metadata.get("molar_mass_g_mol") or 0) > 0)
    pairs = (
        ((widget.mt_mode, 1), (widget.magnetization_unit, 2))
        if hasattr(widget, "mt_mode")
        else ((widget.unit, 1),)
    )
    for combo, start in pairs:
        group = combo.property("plotRadioGroup")
        for index in range(start, combo.count()):
            combo.model().item(index).setEnabled(enabled)
            if group:
                group.button(index).setEnabled(enabled)
        if not enabled and combo.currentIndex() >= start:
            with QSignalBlocker(combo):
                combo.setCurrentIndex(0)
            if group:
                group.button(0).setChecked(True)
