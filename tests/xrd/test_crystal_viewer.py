"""Synthetic CIF tests for the read-only structure viewer."""

import json

import gemmi
import numpy as np
import pytest

from materials_data_studio.modules.xrd.crystal.model import (
    Crystal,
    coordination,
    measure,
    polygon,
    polyhedron,
)
from materials_data_studio.modules.xrd.crystal.series import frames, with_cell

CIF = """data_test
_cell_length_a 3.9
_cell_length_b 3.9
_cell_length_c 3.9
_cell_angle_alpha 90
_cell_angle_beta 90
_cell_angle_gamma 90
_space_group_name_H-M_alt 'P m -3 m'
_space_group_IT_number 221
loop_
_atom_site_label
_atom_site_type_symbol
_atom_site_fract_x
_atom_site_fract_y
_atom_site_fract_z
_atom_site_occupancy
Sr1 Sr 0 0 0 1
Ti1 Ti .5 .5 .5 1
O1 O .5 .5 0 1
"""
SIMPLE = CIF.replace("P m -3 m", "P 1").replace("221", "1")


@pytest.mark.parametrize(
    "cell",
    [
        (4, 4, 4, 90, 90, 90),
        (4, 4, 6, 90, 90, 90),
        (4, 5, 6, 90, 90, 90),
        (4, 4, 7, 90, 90, 120),
        (4, 5, 6, 90, 99, 90),
        (4, 5, 6, 80, 99, 110),
    ],
)
def test_metric_and_planes(cell):
    c = Crystal(with_cell(SIMPLE, cell))
    for h in [(2, 0, 0), (0, 2, 0), (1, -2, 3)]:
        g, d, x = c.reflection(h, 1.54)
        assert d == pytest.approx(gemmi.UnitCell(*cell).calculate_d(h))
        assert np.ptp(polygon(c, h) @ g) < 1e-7
        assert x is not None
        assert 2 * d * np.sin(np.radians(x / 2)) == pytest.approx(1.54)
    assert np.isclose(c.reflection([2, 0, 0], 1.54)[1], c.reflection([0, 2, 0], 1.54)[1]) == (
        cell[0] == cell[1]
    )
    assert c.reflection([99, 99, 99], 1.54)[2] is None


def test_periodic():
    c = Crystal(CIF)
    assert len(c.coords) == 5
    c.crop([0] * 3, [0.9] * 3)
    i = np.argmin(np.linalg.norm(c.frac, axis=1))
    assert len(coordination(c, i, 2.8)) == 12
    i = np.argmin(np.linalg.norm(c.frac - 0.5, axis=1))
    pts = coordination(c, i, 2.1)
    assert len(pts) == 6
    assert polyhedron(np.array([p[2] for p in pts]) @ c.matrix)[1] == pytest.approx(4 / 3 * 1.95**3)
    with pytest.raises(ValueError):
        c.crop([0] * 3, [100] * 3)
    assert measure(np.array([[1.0, 0, 0], [0.0, 0, 0], [0.0, 1, 0]])) == "90.0000°"


def test_disorder_and_modulation():
    mixed = CIF.replace("Sr1 Sr 0 0 0 1", "Sr1 Sr 0 0 0 .4\nCa1 Ca 0 0 0 .5")
    c = Crystal(mixed)
    assert any(len(v) == 2 and sum(a[1] for a in v) == pytest.approx(0.9) for v in c.parts)
    with pytest.raises(ValueError, match="Modulation"):
        Crystal(CIF + "\n_cell_modulation_dimension 1\n")


def test_series_phase_identity():
    from materials_data_studio.modules.xrd.sequential import CELL, Pattern, Sequence

    seq = Sequence(patterns=[Pattern("a"), Pattern("b")])
    rec = {
        "status": "Accepted",
        "strategy": {"models": [{"id": "left"}, {"id": "right"}]},
        "values": {"P2." + k: x for k, x in zip(CELL, [4, 5, 6, 90, 90, 90], strict=True)},
    }
    seq.results = {"a": rec, "b": dict(rec, status="Stale")}
    assert [x[2][0] for x in frames(seq, "right")] == [4]
    assert not list(frames(seq, "left"))


def test_viewer_session_and_exports(qtbot, tmp_path):
    from materials_data_studio.core.project_state import ProjectState
    from materials_data_studio.core.session import load_session, save_session
    from materials_data_studio.modules.xrd.crystal.output import graph, image, save
    from materials_data_studio.modules.xrd.crystal.viewer import Viewer

    v = Viewer()
    qtbot.addWidget(v)
    p = v.open_text("cell", CIF)
    v.show()
    p.future.result(timeout=60)
    p.receive()
    assert p.table.rowCount()
    p.toggle((2, 0, 0))
    p.toggle((0, 2, 0))
    assert len(p.canvas.planes) == 2
    p.canvas.look([1, 1, 1])
    p.canvas.picks = [0, 1]
    p.pair(False)
    path = tmp_path / "sample.mdss"
    state = ProjectState(window_state={"crystal_views": v.snapshot()})
    save_session(state, path)
    pages = load_session(path).window_state["crystal_views"]
    v2 = Viewer()
    qtbot.addWidget(v2)
    v2.restore_pages(json.loads(json.dumps(pages)))
    q = v2.pages.currentWidget()
    np.testing.assert_allclose(q.canvas.rotation, p.canvas.rotation)
    assert len(q.canvas.planes) == 2
    assert q.manual == {(0, 1): False}
    for ext in ("svg", "png", "pdf"):
        f = tmp_path / f"test.{ext}"
        save(p.canvas, str(f), True)
        assert f.stat().st_size > 1000
    assert "<image" not in (tmp_path / "test.svg").read_text("utf8")
    assert image(p.canvas, True).pixelColor(0, 0).alpha() == 0
    assert any(x.kind == "DrawOval" for x in graph(p.canvas).current.graphs[0].drawings)


def test_tools_and_cif_edit_preview(qtbot):
    from pathlib import Path

    from materials_data_studio.modules.xrd.cif_backend import CifDocument
    from materials_data_studio.modules.xrd.cif_editor import CifEditorDialog
    from materials_data_studio.modules.xrd.crystal.links import preview
    from materials_data_studio.ui.main_window import MainWindow

    host = MainWindow()
    qtbot.addWidget(host)
    host.show_crystal()
    viewer = host.crystal_viewer
    assert viewer.pages.count() == 0
    assert viewer.isVisible() and not viewer.isModal()
    p = viewer.open_text("example", CIF)
    host._collect_ui_state()
    assert "crystal_views" not in host.state.window_state
    viewer.session.reset()
    doc = CifDocument(Path("example.cif"), CIF, CIF)
    editor = CifEditorDialog(doc, host)
    qtbot.addWidget(editor)
    preview(editor)
    assert editor.preview.pages.count() == 1, editor.preview.statusBar().currentMessage()
    editor._cell_fields["a"].setValue(4.2)
    qtbot.waitUntil(lambda: abs(editor.preview.page(0).c.cell.a - 4.2) < 1.0e-5, timeout=5000)
    assert doc.edited_text == CIF and p.c.cell.a == pytest.approx(3.9)
    editor.preview.close()
    viewer.close()


def test_linked_diffraction_and_series(qtbot):
    from PySide6.QtWidgets import QSlider, QWidget

    from materials_data_studio.core.models import Dataset, ModuleType
    from materials_data_studio.modules.xrd.crystal.series import attach
    from materials_data_studio.modules.xrd.sequential import CELL, Pattern, Sequence

    host = QWidget()
    qtbot.addWidget(host)
    host.selected = lambda: "b"
    host.datasets = {}
    seq = host.sequence = Sequence(
        name="Synthetic", patterns=[Pattern("a", 0.0), Pattern("b", 1.0)]
    )
    ds = Dataset(
        "Synthetic", ModuleType.XRD, {}, metadata={"edited_cif": CIF, "is_simulated_phase": True}
    )
    for k, a in [("a", 3.9), ("b", 3.87)]:
        seq.results[k] = dict(
            status="Accepted",
            phase_id=ds.dataset_id,
            values=dict(zip(CELL, [a, a, a, 90.0, 90.0, 90.0], strict=True)),
        )
    attach(host, ds)
    v = host.crystal_viewer
    p = v.pages.currentWidget()
    assert abs(p.c.cell.a - 3.87) < 1e-5
    p.toggle((1, 1, 0))
    p.future.result(timeout=60)
    p.receive()
    x = next(r[0] for r in p.rows if r[1] == (1, 1, 0))
    p.series.findChild(QSlider).setValue(0)
    qtbot.waitUntil(lambda: abs(p.c.cell.a - 3.9) < 1e-5, timeout=5000)
    p.future.result(timeout=60)
    p.receive()
    assert next(r[0] for r in p.rows if r[1] == (1, 1, 0)) < x
    assert ds.metadata["edited_cif"] == CIF
    v.close()


def test_dataset_workspace_and_clear_planes(qtbot):
    from materials_data_studio.modules.xrd.crystal.viewer import Viewer

    window = Viewer()
    qtbot.addWidget(window)
    window.show()
    first = window.open_text("First.cif", CIF)
    second = window.open_text("Second.cif", SIMPLE)
    assert window.datasets.currentRow() == 1
    window.datasets.setCurrentRow(0)
    assert window.pages.currentWidget() is first
    assert window.settings.currentWidget() is first.right
    first.toggle((2, 0, 0))
    first.toggle((0, 2, 0))
    first.review.setCurrentIndex(3)
    window.move_current(1)
    assert window.page(1) is first
    assert window.settings.currentWidget() is first.right
    assert first.clear_all.isEnabled()
    first.clear_all.click()
    assert not first.canvas.planes
    assert not first.clear_all.isEnabled()
    window.search.setText("Second")
    assert window.datasets.item(1).isHidden()
    window.search.clear()
    window.split.focus_action.setChecked(True)
    assert first.right.parentWidget().isHidden() and window.left.isHidden()
    assert not first.diffraction_header.isChecked()
    window.split.focus_action.setChecked(False)
    window.close_current()
    assert window.pages.currentWidget() is second
    assert window.settings.currentWidget() is second.right
    window.close_current()
    assert not window.transfer_action.isEnabled()
    assert window.open_action.isEnabled()


def test_pair_bounds_and_periodic_neighbours():
    from materials_data_studio.modules.xrd.crystal import bonds

    c = Crystal(CIF)
    assert not bonds.configure(c)[0]
    rules, centers = bonds.configure(c, cutoff=2.5)
    i = int(np.argmin(np.linalg.norm(c.frac - 0.5, axis=1)))
    rule = rules["O–Ti"]
    rule["ranges"] = [[1.95, 2.1], [1.9, 1.95]]
    assert len(bonds.edges(c, rules, {})) == 6
    rule["visible"] = False
    assert len(bonds.neighbors(c, i, rules, {})) == 6
    rule["ranges"] = [[1.96, 2.1]]
    assert not bonds.edges(c, rules, {})
    assert not bonds.neighbors(c, i, rules, {})
    rules["O–Sr"]["ranges"] = [[2.7, 2.8]]
    assert {keys for _, _, keys in bonds.edges(c, rules, {})} == {("O–Sr",)}
    rule["ranges"] = [[3, 1]]
    with pytest.raises(ValueError):
        bonds.configure(c, rules, centers)


def test_style_rows_and_export(qtbot, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage

    from materials_data_studio.modules.xrd.crystal.output import export_dialog, image, save
    from materials_data_studio.modules.xrd.crystal.viewer import Viewer

    viewer = Viewer()
    qtbot.addWidget(viewer)
    viewer.show()
    p = viewer.open_text("Partial", CIF.replace("Sr1 Sr 0 0 0 1", "Sr1 Sr 0 0 0 .6"))
    cv = p.canvas
    p.right.setCurrentIndex(1)
    assert not cv.rules and not cv.edges
    p.pair_a.setCurrentText("Ti")
    p.pair_b.setCurrentText("O")
    p.add_rule.click()
    p.pair_a.setCurrentText("O")
    p.pair_b.setCurrentText("Ti")
    p.add_rule.click()
    assert list(cv.rules) == ["O–Ti", "O–Ti #2"]
    assert len(cv.edges) == 6 and len(cv.edges[0][2]) == 2
    p.bond_list.intervals["O–Ti #2"][0][0].setValue(2.1)
    assert cv.edges[0][2] == ("O–Ti",)
    assert cv.rules["O–Ti"]["ranges"] == [[0.0, 2.5]]
    assert list(json.loads(json.dumps(p.state()))["rules"]) == ["O–Ti", "O–Ti #2"]
    p.remove_rule.click()
    assert list(cv.rules) == ["O–Ti"]
    low, high, minus = p.bond_list.intervals["O–Ti"][0]
    low.setValue(2)
    assert not cv.edges
    low.setValue(1.9)
    high.setValue(2)
    assert len(cv.edges) == 6
    assert cv.rules["O–Ti"]["ranges"] == [[1.9, 2.0]]
    minus.click()
    assert not cv.edges
    p.bond_list.add_ranges["O–Ti"].click()
    low, high, _ = p.bond_list.intervals["O–Ti"][0]
    low.setValue(1.9)
    high.setValue(2)
    p.bond_list.add_ranges["O–Ti"].click()
    assert len(p.bond_list.intervals["O–Ti"]) == 2
    p.bond_list.intervals["O–Ti"][1][2].click()
    assert cv.rules["O–Ti"]["ranges"] == [[1.9, 2.0]]
    p.poly_list.rows["Ti1 · Ti"][0].click()
    assert len(cv.faces) == 8
    p.atom_list.rows["Ti1 · Ti"][0].click()
    assert len(cv.faces) == 8
    p.lights["fade"].setValue(0.42)
    assert p.sliders["fade"].value() == 42
    p.sliders["azimuth"].setValue(161)
    assert cv.light["azimuth"] == 161
    p.bond_list.rows["O–Ti"][3].setValue(3.5)
    cv.picks = [0, 1]
    qtbot.mouseDClick(cv, Qt.MouseButton.LeftButton)
    assert not cv.picks
    before = image(cv, True, 1)
    p.sectors.setChecked(False)
    assert before != image(cv, True, 1)
    state = json.loads(json.dumps(p.state()))
    second = viewer.open_text("Restored", state["text"])
    second.restore(state)
    assert second.canvas.rules == cv.rules
    assert second.canvas.centers == cv.centers
    assert second.canvas.light == cv.light
    assert not second.canvas.sectors
    second.remove_rule.click()
    assert not second.canvas.edges and not second.canvas.rules
    second.restore(json.loads(json.dumps(second.state())))
    assert not second.canvas.rules
    dialog = export_dialog(viewer, cv)
    assert dialog.selected_format() == "png"
    assert dialog.tabs.count() == 2
    for ext in ("png", "pdf", "svg"):
        file = tmp_path / ("custom." + ext)
        save(cv, str(file), True, cm=(5.08, 2.54), dpi=150)
        assert file.stat().st_size > 500
    img = QImage(str(tmp_path / "custom.png"))
    assert (img.width(), img.height()) == (300, 150)
    assert img.pixelColor(0, 0).alpha() == 0


def test_lighting_presets(qtbot, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QInputDialog, QMessageBox

    from materials_data_studio.modules.xrd.crystal.viewer import Viewer

    viewer = Viewer()
    qtbot.addWidget(viewer)
    p = viewer.open_text("Lighting", CIF)
    editor = p.presets
    editor.storage = QSettings(str(tmp_path / "lights.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(QInputDialog, "getText", lambda *_: ("Studio", True))
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    p.sliders["fade"].setValue(24)
    editor.save_as()
    p.sliders["fade"].setValue(0)
    editor.load()
    assert p.lights["fade"].value() == 0.24
    p.lights["fade"].setValue(0.51)
    editor.overwrite.click()
    p.lights["fade"].setValue(0)
    editor.load()
    assert p.sliders["fade"].value() == 51
    editor.delete.click()
    assert not editor.read() and not editor.load_button.isEnabled()


def test_half_occupancy_left(qtbot):
    from materials_data_studio.modules.xrd.crystal.styles import thumbnail

    icon = thumbnail("atom", dict(color="#77aa99", occ=0.5))
    img = icon.pixmap(24, 24).toImage()
    x = img.width() // 4
    y = img.height() // 2
    assert img.pixelColor(x, y).alpha() > 0
    assert 0 < img.pixelColor(3 * x, y).alpha() < 70


def test_edit_structure_both_entries(qtbot, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from materials_data_studio.modules.xrd.cif_editor import CifEditorDialog
    from materials_data_studio.modules.xrd.crystal.viewer import Viewer

    w = Viewer()
    qtbot.addWidget(w)
    p = w.open_text("Test.cif", CIF)
    calls = []

    def simulate(dialog):
        calls.append(dialog.document.edited_text)
        if len(calls) == 1:
            return 0
        dialog._cell_fields["a"].setValue(4.2)
        dialog._apply_tables()
        return 1

    monkeypatch.setattr(QMessageBox, "warning", lambda *args: pytest.fail(str(args[-1])))
    monkeypatch.setattr(CifEditorDialog, "exec", simulate)
    w.datasets.itemDoubleClicked.emit(w.datasets.item(0))
    assert p.c.cell.a == pytest.approx(3.9)
    p.edit_button.click()
    assert len(calls) == 2
    assert p.c.cell.a == pytest.approx(4.2)
    assert p.original_text == CIF


def test_live_bounds_unit_cell_and_shift_selection(qtbot):
    from PySide6.QtCore import QPointF, Qt

    from materials_data_studio.modules.xrd.crystal.output import GraphRecorder
    from materials_data_studio.modules.xrd.crystal.viewer import Viewer

    w = Viewer()
    qtbot.addWidget(w)
    w.show()
    p = w.open_text("Test.cif", CIF)
    cv = p.canvas
    p.hi.selectAll()
    qtbot.keyClicks(p.hi, "2 1 1")
    qtbot.waitUntil(lambda: p.c.bounds[1, 0] == 2)
    p.hi.selectAll()
    qtbot.keyClicks(p.hi, "0 1 1")
    qtbot.keyClick(p.hi, Qt.Key.Key_Return)
    assert p.c.bounds[1, 0] == 2
    cv.axes = False
    cv.look([0, 0, 1])
    rec = GraphRecorder(cv)
    cv.draw(rec, True)
    lines = [obj for obj in rec.items if obj.kind == "DrawLine"]
    assert len(lines) == 12
    # The origin cell ends at the centre of a 2 x 1 x 1 crop.
    assert max(max(line.coordinates[::2]) for line in lines) == pytest.approx(0.5)
    p.checks[0].setChecked(False)
    rec = GraphRecorder(cv)
    cv.draw(rec, True)
    assert not any(obj.kind == "DrawLine" for obj in rec.items)
    for i, shift, expected in [(0, False, [0]), (1, False, [1]), (0, True, [1, 0]), (1, True, [0])]:
        pt = QPointF(40 + i * 50, 40)
        cv.hit = [(i, pt, 8)]
        qtbot.mouseClick(
            cv,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.ShiftModifier if shift else Qt.KeyboardModifier.NoModifier,
            pt.toPoint(),
        )
        assert cv.picks == expected


def test_crystal_file_history_and_drop(qtbot, tmp_path, monkeypatch):
    from PySide6.QtCore import QMimeData, QPoint, Qt, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDropEvent
    from PySide6.QtWidgets import QApplication, QMessageBox

    from materials_data_studio.modules.xrd.crystal.viewer import Viewer

    monkeypatch.setenv("MDS_SETTINGS_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: pytest.fail(str(args[-1])))
    v = Viewer()
    qtbot.addWidget(v)
    v.show()
    a = tmp_path / "合成.CIF"
    a.write_text(CIF)
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(a)), QUrl.fromLocalFile(str(tmp_path / "ignore.txt"))])
    args = (
        QPoint(6, 6),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    for cls in (QDragEnterEvent, QDropEvent):
        event = cls(*args)
        QApplication.sendEvent(v.datasets.viewport(), event)
        assert event.isAccepted()
    qtbot.waitUntil(lambda: v.pages.count() == 1)
    v.undo_action.trigger()
    assert v.pages.count() == 0
    v.redo_action.trigger()
    assert v.pages.count() == 1
    page = v.page(0)
    page.toggle((1, 0, 0))
    v.undo_action.trigger()
    assert not v.page(0).canvas.planes
    v.redo_action.trigger()
    assert v.page(0).canvas.planes
    xy = (np.arange(3.0), np.array([0.3, np.nan, 0.5]))
    p = v.open_text("Another", SIMPLE, observed=xy)
    p.lights["fade"].setValue(0.42)
    dest = tmp_path / "結晶 test.mdsc"
    assert v.session.save(dest) and not v.session.dirty()
    p.lights["fade"].setValue(0.2)
    assert v.session.dirty()
    v.undo_action.trigger()
    assert v.page(1).canvas.light["fade"] == 0.42 and not v.session.dirty()
    v.session.new()
    assert v.pages.count() == 0
    a.unlink()
    assert v.session.open(dest)
    assert v.pages.count() == 2 and v.pages.currentIndex() == 1
    assert v.page(0).canvas.planes
    observed = v.page(1).observed
    assert observed is not None
    np.testing.assert_equal(observed[1], xy[1])
    assert not v.session.dirty()
    bad = tmp_path / "broken.mdsc"
    bad.write_bytes(b"broken")
    assert not v.session.open(bad, quiet=True)
    assert v.session.path == dest and v.pages.count() == 2
