"""Lazy entry points. Do not import the renderer when constructing the XRD panel."""

from typing import Any

from PySide6.QtWidgets import QInputDialog, QMessageBox

from materials_data_studio.core.models import AxisType, ModuleType

from ..display_cache import DisplayDataCache
from ..peak_fitting.configuration import phase_document


def owner(widget) -> Any:
    while widget.parentWidget() and not hasattr(widget, "open_native_graph"):
        widget = widget.parentWidget()
    return widget


def launch(widget, dataset=None, *, text="", name="", observed=None, wave=None, key="", live=False):
    from .viewer import Viewer, t

    host = owner(widget)
    viewer = getattr(host, "crystal_viewer", None)
    if viewer is None:
        if live:
            return
        from materials_data_studio.ui.workspace_controller import workspace_controller

        manager = workspace_controller()
        if manager and host in manager.windows:
            viewer = manager.open_workspace("crystal", new=True)
            viewer.analysis_host = host
        else:
            viewer = Viewer(host)
        host.crystal_viewer = viewer
        viewer.restore_pages(
            getattr(getattr(host, "state", None), "window_state", {}).get("crystal_views", [])
        )
    try:
        if dataset is not None:
            text = phase_document(dataset).edited_text
            name = dataset.display_name
            key = dataset.dataset_id
            wave = wave or dataset.metadata.get("wavelength_a")
        if text:
            old = next(
                (
                    viewer.page(i)
                    for i in range(viewer.pages.count())
                    if key and getattr(viewer.page(i), "key", None) == key
                ),
                None,
            )
            if live and not old:
                return
            if observed is None and not live and hasattr(host, "state"):
                observed = next(
                    (
                        d
                        for d in host.state.visible_datasets(ModuleType.XRD)
                        if not any(
                            d.metadata.get(k) for k in ("is_simulated_phase", "phase_annotation")
                        )
                        and "intensity" in d.raw_data
                    ),
                    None,
                )
            xy = None
            if observed is not None:
                wave = observed.metadata.get("wavelength_a") or wave
                xy = DisplayDataCache().get(observed, AxisType.TWO_THETA)
            if old:
                page = old
                if not live:
                    page.observed = xy
                    viewer.pages.setCurrentWidget(page)
                page.replace_text(text, wave)
                viewer.refresh_rows()
            else:
                page = viewer.open_text(name, text, wave=float(wave or 1.540598), observed=xy)
                page.key = key
            if not live:
                page.lab.observe(xy, wave, observed.metadata.get("fwhm_deg") if observed else None)
            if not live:
                viewer.statusBar().showMessage(
                    t("Average structure|平均構造")
                    + (
                        " · "
                        + t("Observed (grey) · candidate peaks only|実測（灰色） · 反射は候補のみ")
                        + " · "
                        + observed.display_name
                        if observed is not None
                        else ""
                    )
                )
        else:
            page = None
        if not live:
            viewer.show()
            viewer.raise_()
            viewer.activateWindow()
        return page
    except Exception as e:
        if live:
            viewer.statusBar().showMessage(str(e))
        else:
            QMessageBox.warning(widget, "Crystal Structure Viewer", str(e))


def phase_view(w, sequence=False):
    from .viewer import t

    if sequence:
        w.validate_saved()
    models = w.sequence.strategy.models if sequence else w.models
    ids = [m["id"] for m in models] or [(w.phase if sequence else w.phase_combo).currentData()]
    if len(ids) > 1:
        items = [f"{i + 1}. {m['name']}" for i, m in enumerate(models)]
        chosen, ok = QInputDialog.getItem(
            w, "Crystal Structure Viewer", t("Phase|相"), items, 0, False
        )
        if not ok:
            return
        index = items.index(chosen)
    else:
        index = 0
    ds = next((d for d in w.state.datasets if d.dataset_id == ids[index]), None)
    if ds is None or ds.metadata.get("geometry_only"):
        QMessageBox.information(
            w, "CIF", t("This phase needs a CIF with atom sites.|原子座標を含むCIFが必要です。")
        )
        return
    if sequence:
        from .series import attach

        attach(w, ds)
    else:
        launch(w, ds, observed=w._dataset())


def preview(editor):
    from dataclasses import replace

    from PySide6.QtCore import QTimer

    from ..cif_backend import update_cif_tables
    from .viewer import Viewer

    def sync():
        try:
            doc = replace(editor.document)
            cell, sites = editor._read_tables()
            update_cif_tables(doc, cell, sites, editor.symmetry)
            if editor.preview.pages.count():
                editor.preview.page(0).replace_text(doc.edited_text, editor.wavelength.value())
            else:
                editor.preview.open_text(
                    doc.source_path.name, doc.edited_text, wave=editor.wavelength.value()
                )
            editor.preview.statusBar().showMessage("CIF · Preview")
        except Exception as e:
            editor.preview.statusBar().showMessage(str(e))

    if not hasattr(editor, "preview"):
        # A modal editor needs its own child window to keep the preview interactive.
        editor.preview = Viewer(editor)
        editor.preview.setAcceptDrops(False)
        for action in (
            editor.preview.new_session_action,
            editor.preview.open_session_action,
            editor.preview.undo_action,
            editor.preview.redo_action,
        ):
            action.setVisible(False)
        editor.preview.open_action.setVisible(False)
        editor.preview.add_button.hide()
        editor.preview.close_action.setVisible(False)
        editor.preview.remove_button.hide()
        editor.preview_delay = QTimer(editor.preview)
        editor.preview_delay.setSingleShot(True)
        editor.preview_delay.timeout.connect(sync)
        for field in [*editor._cell_fields.values(), editor.wavelength]:
            field.valueChanged.connect(lambda *_: editor.preview_delay.start(450))
        editor.site_table.itemChanged.connect(lambda *_: editor.preview_delay.start(450))
    sync()
    editor.preview.show()
    editor.preview.raise_()


def thumbnail(label, cell, sites, symmetry):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QColor, QPainter, QPixmap

    pix = QPixmap(136, 112)
    pix.fill(Qt.GlobalColor.transparent)
    with QPainter(pix) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor("#8595aa"))

        def xy(x, y, z):
            return QPointF(8 + x * 86 + y * 32, 78 + y * 24 - z * 68)

        for i in range(8):
            for bit in (1, 2, 4):

                def corner(j):
                    return xy(j & 1, (j >> 1) & 1, j >> 2)

                if not i & bit:
                    painter.drawLine(corner(i), corner(i | bit))
        for s in sites[:80]:
            painter.setBrush(QColor("#5288d8" if s.species != "O" else "#dc6254"))
            painter.drawEllipse(xy(s.fract_x % 1, s.fract_y % 1, s.fract_z % 1), 5, 5)
    pix.setDevicePixelRatio(2)
    label.setPixmap(pix)
    label.setToolTip("Fractional sites · asymmetric unit")
