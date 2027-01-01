"""Read-only snapshots of accepted cells, never refined atom positions."""

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QSlider, QVBoxLayout, QWidget

from materials_data_studio.core.models import AxisType

from ..cif_backend import read_cif_structure
from ..display_cache import DisplayDataCache
from ..peak_fitting.configuration import phase_document
from ..sequential import CELL
from .links import launch
from .viewer import label, t


def frames(seq, phase_id):
    for i, row in enumerate(seq.patterns):
        rec = seq.results.get(row.dataset_id)
        if not rec or rec.get("status") != "Accepted":
            continue
        models = rec.get("strategy", {}).get("models", [])
        ids = [model["id"] for model in models] or [rec.get("phase_id")]
        if ids.count(phase_id) != 1:
            continue
        j = ids.index(phase_id)
        prefix = f"P{j + 1}." if j else ""
        vals = rec["values"]
        if not all(prefix + k in vals for k in CELL):
            continue
        cell = [float(vals[prefix + k]) for k in CELL]
        if not np.isfinite(cell).all() or min(cell) <= 0:
            continue
        yield i, row, cell, vals.get("wavelength") or rec.get("strategy", {}).get("wavelength")


def with_cell(text, values):
    _, block = read_cif_structure(text)
    for i, (key, value) in enumerate(zip(CELL, values, strict=True)):
        block.set_pair("_cell_" + ("length_" if i < 3 else "angle_") + key, format(value, ".14g"))
    return block.as_string()


def attach(w, ds):
    from PySide6.QtWidgets import QMessageBox

    seq = w.sequence
    text = phase_document(ds).edited_text
    points = list(frames(seq, ds.dataset_id))
    if not points:
        QMessageBox.information(
            w,
            "Le Bail",
            t(
                "No accepted cells for this phase. Showing initial CIF.|この相の承認済み結果がないため初期CIFを表示します。"
            ),
        )
        launch(w, ds)
        return
    key = w.selected()
    p = launch(
        w,
        text=text,
        name=ds.display_name + " · " + seq.name,
        key="sequence:" + seq.sequence_id + ":" + ds.dataset_id,
    )
    if not p:
        return
    if hasattr(p, "series"):
        p.series.hide()
        p.series.deleteLater()
    p.series = QWidget()
    layout = QVBoxLayout(p.series)
    caption = label("")
    slider = QSlider(Qt.Orientation.Horizontal)
    slider.setRange(0, len(points) - 1)
    layout.addWidget(caption)
    layout.addWidget(slider)
    layout.addWidget(
        label(
            "Le Bail · fixed initial CIF coordinates · simulated intensities|Le Bail · 初期CIFの分率座標を固定 · 強度は計算値"
        )
    )
    p.middle_layout.insertWidget(1, p.series)
    delay = QTimer(p.series)
    delay.setSingleShot(True)
    datasets = w.datasets

    def move():
        i, row, cell, wave = points[slider.value()]
        try:
            d = datasets.get(row.dataset_id)
            p.observed = DisplayDataCache().get(d, AxisType.TWO_THETA) if d is not None else None
            p.replace_text(
                with_cell(text, cell), wave or (d.metadata.get("wavelength_a") if d else None)
            )
            condition = (
                ""
                if row.condition is None
                else f"{seq.variable} {row.condition:g} {seq.unit} · {row.branch}"
            )
            a, b = cell[:2]
            caption.setText(
                f"#{i + 1}   {condition}   η = (b−a)/(b+a) = {(b - a) / (b + a):.6g}    V = {p.c.cell.volume:.6g} Å³"
            )
        except Exception as e:
            caption.setText(str(e))

    slider.setValue(next((j for j, (_, r, _, _) in enumerate(points) if r.dataset_id == key), 0))
    delay.timeout.connect(move)
    slider.valueChanged.connect(lambda *_: delay.start(110))
    move()
