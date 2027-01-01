"""Synthetic data only; no instrument files or application preferences."""

import numpy as np
import pytest
from tests.xrd.test_crystal_viewer import CIF, SIMPLE

from materials_data_studio.modules.xrd.crystal.comparison import compare
from materials_data_studio.modules.xrd.crystal.diffraction import axis, calculate, candidates
from materials_data_studio.modules.xrd.crystal.explore import derivative, p1, sensitivity
from materials_data_studio.modules.xrd.crystal.geometry import environment, geometry, metrics, model
from materials_data_studio.modules.xrd.crystal.scattering import factor, powder, spots, terms
from materials_data_studio.modules.xrd.crystal.series import with_cell

OPT = dict(
    method=0,
    cutoff=2.2,
    nearest=6,
    oxid={"Ti": 4, "O": -2},
    rules=[],
    include={},
    low=0,
    high=10,
    group=True,
)
SALT = (
    CIF.replace("P m -3 m", "F m -3 m").replace("221", "225").replace("3.9", "5.64").split("Sr1")[0]
    + "Na1 Na 0 0 0 1\nCl1 Cl .5 .5 .5 1\n"
)


def test_resolve_doublet():
    text = with_cell(SIMPLE, [4.75371, 4.77964, 18.8825, 90, 90, 90])
    rows, _, _ = calculate(text, 0.413390, (9.8, 10.1), 0.01)
    x = {h: a for a, h, _, _ in rows}
    a, b = x[2, 0, 0], x[0, 2, 0]
    assert (a, b, a - b) == pytest.approx((9.97766, 9.92340, 0.05427), abs=5e-6)
    for index in range(3):
        for pos in [a, b]:
            found, _ = candidates(
                rows, axis(pos, 0.413390, index), 0.0001, 0.413390, index, 0.01, 0.001
            )
            assert [r[0] for r in found] == [pos]
    assert len(candidates(rows, a, 0.02, 0.413390, 0, 0.01, 0.001)[0]) > 1


def test_periodic_geometry():
    env = environment(CIF, 1, OPT)
    m, _ = metrics(env)
    assert m["CN"] == 6 and m["QE"] == pytest.approx(1)
    assert m["BVS"] == pytest.approx(6 * np.exp((1.819 - 1.95) / 0.342))
    assert any(any(e["image"]) for e in env)
    env[0]["use"] = False
    assert metrics(env)[0]["QE"] is None
    assert geometry(CIF, OPT, 1)[1][0][0][3] == 6
    assert geometry(CIF, dict(OPT, group=False), 1)[1]
    assert not any(e["use"] for e in environment(CIF, 1, dict(OPT, method=5)))
    assert metrics(environment(CIF, 1, dict(OPT, method=1, rules=[("O–Ti", 1.9, 2)])))[0]["CN"] == 6


def test_mapping():
    shifted = derivative(SIMPLE, {"1:x": 0.01})
    _, match, deltas, *_ = compare(
        SIMPLE, shifted, OPT, np.eye(3), [-0.01, 0, 0], {}, False, False, 0.2
    )
    assert match[0] == 0 and np.linalg.norm(deltas[0]) < 1e-8
    assert not compare(CIF, SIMPLE, OPT, np.eye(3), [0, 0, 0], {}, True, True, 0.2)[1]
    assert compare(CIF, SIMPLE, OPT, np.eye(3), [0, 0, 0], {1: 1}, True, True, 0.2)[1] == {1: 1}


def test_extinction_and_factors():
    h, g, power, absent = spots(SALT, (-2, -2, -2, 2, 2, 2), (0, 0, 1), 0, 0)
    assert not h[:, 2].any()
    assert absent[(h == [1, 0, 0]).all(1)].all()
    assert not absent[(h == [2, 0, 0]).all(1)].any()
    assert max(power[absent]) < 1e-15
    assert min(np.linalg.norm(g, axis=1)) == pytest.approx(1 / 5.64)
    for group in range(4):
        _, v, _ = factor(CIF, (1, 1, 0), 1.54, group, {"Sr1": "A"})
        assert sum(v) == pytest.approx(terms(CIF, [1, 1, 0]).sum())
        cross = 2 * (v[:, None] * v.conjugate()).real
        assert abs(sum(v)) ** 2 == pytest.approx(sum(abs(v) ** 2) + np.triu(cross, 1).sum())


def test_symmetry_and_disorder():
    with pytest.raises(ValueError):
        derivative(CIF, {"2:x": 0.51})
    mixed = CIF.replace("Sr1 Sr 0 0 0 1", "Sr1 Sr 0 0 0 .4\nCa1 Ca 0 0 0 .5")
    with pytest.raises(ValueError):
        derivative(mixed, {"1:occ": 0.8})
    assert model(derivative(CIF, {"a": 4})).cell.b == pytest.approx(4)
    assert abs(terms(p1(mixed), [1, 2, 0]).sum()) == pytest.approx(
        abs(terms(mixed, [1, 2, 0]).sum())
    )
    assert model(derivative(CIF, {"1:occ": 0})).formula == "Ti1 O3"
    assert sensitivity(CIF, (1, 0, 0))[1]
    assert max(powder(CIF, 1.54, (10, 90), 0.1)[3]) > 0


def test_origin_and_basis():
    h = [2, 1, 3]
    a = terms(SIMPLE, h).sum()
    b = derivative(
        SIMPLE, {k + ":x": x + 0.125 for k, x in zip("123", [0, 0.5, 0.5], strict=False)}
    )
    assert abs(a) == pytest.approx(abs(terms(b, h).sum()))
    swap = SIMPLE.replace("O1 O .5 .5 0", "O1 O 0 .5 .5")
    assert abs(a) == pytest.approx(abs(terms(swap, h[::-1]).sum()))


def test_ui_state(qtbot, tmp_path):
    from materials_data_studio.modules.xrd.crystal.viewer import Viewer

    v = Viewer()
    qtbot.addWidget(v)
    v.show()
    p = v.open_text("A", CIF)
    b = v.open_text("B", SIMPLE)
    v.pages.setCurrentWidget(p)
    lab = p.lab
    lab.target_id = b.uid
    lab.mode.setCurrentIndex(3)
    qtbot.waitUntil(lambda: lab.comparison is not None, timeout=10000)
    lab.mode.setCurrentIndex(2)
    lab.pick((2, 0, 0), False)
    qtbot.waitUntil(lambda: lab.rec.data is not None)
    v.session.checkpoint()
    lab.value.setValue(4)
    qtbot.waitUntil(lambda: p.c.cell.a == 4)
    v.session.checkpoint()
    dest = tmp_path / "test.mdsc"
    assert v.session.save(dest)
    v.session.step()
    assert v.page(0).c.cell.a == pytest.approx(3.9)
    v.session.step(True)
    assert v.page(0).c.cell.a == pytest.approx(4)
    w = Viewer()
    qtbot.addWidget(w)
    assert w.session.open(dest, quiet=True)
    lab = w.page(0).lab
    assert lab.target_id == w.page(1).uid and lab.baseline == CIF
    assert lab.mode.currentIndex() == 2 and lab.changes == {"a": 4}
    for window in [v, w]:
        window.session.reset()


def test_geometry_selection_and_exports(qtbot, tmp_path):
    from zipfile import ZipFile

    from PySide6.QtCore import Qt

    from materials_data_studio.modules.xrd.crystal.output import save
    from materials_data_studio.modules.xrd.crystal.results import excel
    from materials_data_studio.modules.xrd.crystal.viewer import Viewer

    v = Viewer()
    qtbot.addWidget(v)
    v.show()
    p = v.open_text("Crystal", CIF)
    panel = p.lab
    p.right.setCurrentIndex(3)
    panel.show(2)
    p.canvas.picks = [int(np.flatnonzero(p.c.indices == 1)[0])]
    p.canvas.changed.emit()
    panel.cut.setValue(2.1)
    qtbot.waitUntil(lambda: len(panel.neighbours.data) == 6)
    table = panel.neighbours
    assert table.proxy.setData(table.proxy.index(0, 0), Qt.Unchecked, Qt.CheckStateRole)
    assert panel.local is not None
    assert metrics(panel.local[1])[0]["CN"] == 5
    panel.show(4)
    qtbot.waitUntil(lambda: len(panel.geo.data) == 5)
    panel.geo.search.setText("Ti1")
    assert len(panel.geo.rows()) == 2
    panel.geo.q.selectRow(0)
    assert panel.highlights == {1}
    excel(tmp_path / "table.xlsx", panel.geo.rows())
    with ZipFile(tmp_path / "table.xlsx") as z:
        assert b"Ti1" in z.read("xl/worksheets/sheet1.xml")
    panel.mode.setCurrentIndex(2)
    qtbot.waitUntil(lambda: panel.rec.data is not None)
    for ext in ("svg", "pdf", "png"):
        out = tmp_path / ("split." + ext)
        save(panel.dual, out)
        assert out.stat().st_size > 1000
    v.session.reset()


def test_scattering_scale():
    modified = derivative(SIMPLE, {"1:occ": 0.5, "2:occ": 0.5, "3:occ": 0.5})
    a = powder(SIMPLE, 1.54, (10, 90), 0.1)
    b = powder(modified, 1.54, (10, 90), 0.1)
    np.testing.assert_allclose(b[3], a[3] * 0.25, atol=1e-8)
    np.testing.assert_allclose(
        terms(derivative(SIMPLE, {"1:B": 1}), [1, 0, 0]),
        terms(derivative(SIMPLE, {"1:U": 1 / (8 * np.pi**2)}), [1, 0, 0]),
    )
    assert not np.allclose(powder(SIMPLE, 1.54, (10, 90), 0.1, ("Sr1",))[3], a[3])


@pytest.mark.parametrize("method", [2, 3, 4])
def test_neighbour_methods(method):
    env = environment(CIF, 1, dict(OPT, method=method))
    assert metrics(env)[0]["CN"] == 6


@pytest.mark.parametrize(
    ("group", "corners", "mult"),
    [("P 1", 8, 1), ("I m -3 m", 14, 2), ("F m -3 m", 24, 4), ("R -3 m:H", None, 3)],
)
def test_zone_centering(group, corners, mult):
    import gemmi
    from scipy.spatial import ConvexHull

    from materials_data_studio.modules.xrd.crystal.brillouin import reciprocal_basis, zone_faces

    cell = np.diag([4.0, 4.0, 4.0])
    centers = np.array(gemmi.find_spacegroup_by_name(group).operations().cen_ops) / gemmi.Op.DEN
    b = reciprocal_basis(cell, centers)
    hull = ConvexHull(np.vstack(zone_faces(b)))
    assert hull.volume == pytest.approx(mult / 64)
    if corners:
        assert len(hull.vertices) == corners


@pytest.mark.parametrize(
    ("species", "charge"),
    [("N", -3), ("P", -3), ("H", -1), ("S", -2), ("As", -3), ("Se", -2), ("Te", -2), ("Sb", -3)],
)
def test_nonoxide_bvs(species, charge):
    from pymatgen.core import Lattice, Structure
    from pymatgen.core.bond_valence import calculate_bv_sum

    from materials_data_studio.modules.xrd.crystal.geometry import estimated_parameters, valence

    crystal = Structure(Lattice.cubic(8), ["Ca", species], [[0, 0, 0], [0.3, 0, 0]])
    expected = abs(calculate_bv_sum(crystal[0], crystal.get_neighbors(crystal[0], 2.5)))
    params = estimated_parameters("Ca", species)
    assert params is not None
    r, b = params
    assert np.exp((r - 2.4) / b) == pytest.approx(expected)
    c = model(CIF.replace("O1 O ", f"{species}1 {species} "))
    value = valence(c, 1, 2, 2.4, {"Ti": 4, species: charge})[0]
    assert value is not None and value > 0
    assert valence(c, 1, 2, 2.4, {"Ti": 4})[0] is None


def test_zone_ui_and_edit_shortcuts(qtbot, monkeypatch):
    from PySide6.QtCore import Qt

    from materials_data_studio.modules.xrd.crystal.viewer import Viewer

    v = Viewer()
    qtbot.addWidget(v)
    v.show()
    p = v.open_text("triclinic", with_cell(SIMPLE, [4, 5, 6, 75, 82, 105]))
    other = v.open_text("other", SIMPLE)
    v.pages.setCurrentWidget(p)
    lab = p.lab
    lab.mode.setCurrentIndex(1)
    p.rotation.setCurrentIndex(1)
    normal = np.linalg.inv(p.c.matrix).T[0]
    np.testing.assert_allclose(lab.rec.rotation[2], normal / np.linalg.norm(normal), atol=1e-10)
    for mode in (2, 7):
        lab.mode.setCurrentIndex(mode)
        p.rotation.setCurrentIndex(2)
        np.testing.assert_allclose(lab.rec.rotation, p.canvas.rotation)
    qtbot.waitUntil(lambda: lab.rec.zone_faces is not None)
    assert not lab.rec.grab().isNull()
    lab.mode.setCurrentIndex(3)
    assert lab.target.itemData(1) == other.uid
    for _ in range(3):
        lab.target.showPopup()
        qtbot.wait(20)
        lab.target.hidePopup()
    lab.target.activated.emit(1)
    assert lab.target_id == other.uid
    lab.basis_type.setCurrentIndex(1)
    assert lab.basis.text() == "0 1 0 1 0 0 0 0 1"
    lab.mode.setCurrentIndex(2)
    lab.show(5)
    lab.factor_hkl.setText("2 0 0")
    lab.factor_hkl.editingFinished.emit()
    assert lab.hkl.text() == "2 0 0" and (2, 0, 0) in p.canvas.planes
    qtbot.waitUntil(lambda: lab.diagram.values is not None)
    assert not lab.diagram.grab().isNull()
    p.canvas.picks = [0]
    v.activateWindow()
    p.canvas.setFocus()
    qtbot.wait(50)
    qtbot.keyClick(p.canvas, Qt.Key_Escape)
    assert not p.canvas.picks
    edits = []
    monkeypatch.setattr(v, "edit_structure", edits.append)
    qtbot.keyClick(p.canvas, Qt.Key_K, Qt.ControlModifier)
    assert edits == [p]
    assert v.edit_cif_action in v.datasets.actions()
    v.session.reset()


def test_view_controls_and_split_output(qtbot, tmp_path, monkeypatch):
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QApplication, QMenu

    from materials_data_studio.modules.xrd.crystal.output import save
    from materials_data_studio.modules.xrd.crystal.viewer import Viewer

    v = Viewer()
    qtbot.addWidget(v)
    monkeypatch.setattr(v.session, "confirm", lambda: True)
    v.resize(1290, 830)
    v.show()
    p = v.open_text("A", CIF)
    v.open_text("B", with_cell(CIF, [4, 4, 4, 90, 90, 90]))
    v.pages.setCurrentWidget(p)
    lab = p.lab
    for idx in [4, 1, 6, 2]:
        p.right.buttons.button(idx).click()
        qtbot.wait(10)
        assert p.right.currentIndex() == idx
        assert p.right.column.indexOf(p.right.rows[int(idx >= 3)]) == 1
    assert p.projection.isVisible() and not p.header.isAncestorOf(p.projection)
    p.projection.setCurrentIndex(1)
    assert p.canvas.perspective
    p.canvas.customContextMenuRequested.emit(QPoint(8, 8))
    menu = p.canvas.findChild(QMenu)
    assert menu is not None
    assert v.copy_action in menu.actions() and v.export_action in menu.actions()
    assert v.reset_action in menu.actions()
    menu.close()
    for mode in (2, 7, 3):
        lab.mode.setCurrentIndex(mode)
        if mode == 3:
            lab.choose_target(1)
            qtbot.waitUntil(lambda: lab.other.isVisible())
        elif mode == 7:
            qtbot.waitUntil(lambda: lab.rec.zone_faces is not None)
        else:
            qtbot.waitUntil(lambda: lab.rec.data is not None)
        qtbot.wait(20)
        assert v.figure_canvas() is lab.dual
        sizes = [width for width in lab.dual.sizes() if width]
        assert len(sizes) == 2 and abs(sizes[0] - sizes[1]) <= 1
        out = tmp_path / f"view{mode}.svg"
        save(v.figure_canvas(), out)
        assert out.stat().st_size > 1500
        v.copy()
        image = QApplication.clipboard().image()
        assert image.size() == lab.dual.size() * 3
        if mode == 3:
            continue
        for enabled in (False, True):
            lab.split_flags["zoom"].setChecked(enabled)
            before = p.canvas.zoom
            lab.rec.zoom = before + 0.15
            lab.rec.camera_changed.emit("zoom")
            assert p.canvas.zoom == (lab.rec.zoom if enabled else before)
            lab.split_flags["pan"].setChecked(enabled)
            before_pan = lab.rec.pan.copy()
            p.canvas.pan += 4
            p.canvas.camera_changed.emit("pan")
            np.testing.assert_allclose(lab.rec.pan, p.canvas.pan if enabled else before_pan)
        lab.zone_alpha.setValue(56)
        lab.spot_scale.setValue(1.4)
        state = lab.state()
        lab.zone_alpha.setValue(10)
        lab.restore(state)
        assert lab.rec.face_opacity == pytest.approx(0.56) and lab.rec.point_scale == 1.4
    v.session.reset()


@pytest.mark.parametrize("language", ["ja", "en"])
def test_crystal_manual(qtbot, language):
    from PySide6.QtCore import QUrl

    from materials_data_studio.modules.xrd.crystal.viewer import Viewer

    v = Viewer()
    qtbot.addWidget(v)
    v.show()
    v._menus[-1].actions()[int(language == "ja")].trigger()
    dialog = v.manual_dialogs[language]
    assert dialog.isVisible() and not dialog.isModal()
    assert dialog.browser.document().toHtml().count("<img ") == 7
    assert f"crystal_{language}_saed.png" in dialog.browser.document().toHtml()
    assert "BVS" in dialog.browser.toPlainText()
    assert all(f"section-{n}" in dialog._section_positions for n in range(1, 11))
    dialog._open_manual_link(QUrl("manual:section-5"))
    qtbot.wait(25)
    assert dialog.browser.textCursor().block().text().startswith("5.")
    dialog.close()
    v.show_manual(language)
    assert v.manual_dialogs[language] is dialog
    dialog.close()
