"""Synthetic local environments and calibrated detector experiments."""

import base64
from io import BytesIO
from threading import Event

import numpy as np
import pytest
from PIL import Image
from tests.xrd.test_crystal_analysis import CIF, OPT, SALT, SIMPLE

from materials_data_studio.modules.xrd.crystal import electron as el
from materials_data_studio.modules.xrd.crystal import modulation as mod
from materials_data_studio.modules.xrd.crystal.geometry import environment, metrics, model
from materials_data_studio.modules.xrd.crystal.local_analysis import (
    chain,
    classify,
    identity,
    resolve,
)
from materials_data_studio.modules.xrd.crystal.model import Crystal, measure
from materials_data_studio.modules.xrd.crystal.ms_cif import extract
from materials_data_studio.modules.xrd.crystal.series import with_cell

DIAMOND = (
    CIF.replace("P m -3 m", "F d -3 m")
    .replace("221", "227")
    .replace("3.9", "3.567")
    .split("Sr1")[0]
    + "C1 C 0 0 0 1\n"
)
BODY = (
    CIF.replace("P m -3 m", "I m -3 m").replace("221", "229").split("Sr1")[0] + "Fe1 Fe 0 0 0 1\n"
)


def test_image_chain():
    c = Crystal(with_cell(SIMPLE, [4, 5, 6, 80, 99, 110]))
    c.crop([-1] * 3, [2] * 3)
    ids = [0, 7, 14, 23]
    x = chain(c, ids, True)
    for i in range(1, 4):
        assert np.linalg.norm(x[i] - x[i - 1]) == pytest.approx(
            c.cell.get_distance_and_image(c.frac[ids[i - 1]], c.frac[ids[i]])[0]
        )
    assert all(resolve(c, "a", identity(c, "a", i)) == i for i in ids)
    assert resolve(c, "b", identity(c, "a", ids[0])) is None
    for n in [2, 3, 4]:
        assert measure(x[:n]) == measure(x[:n] + np.array([5, 3, -2]))
    assert not np.allclose(x, chain(c, ids, False))


@pytest.mark.parametrize(
    "text,r,n,geometry", [(SALT, 3, 6, "Octahedral"), (DIAMOND, 1.7, 4, "Tetrahedral")]
)
def test_local(text, r, n, geometry):
    env = environment(text, 0, dict(OPT, cutoff=r))
    m, _ = metrics(env)
    from materials_data_studio.modules.xrd.crystal.local_analysis import shape_measure

    fit = shape_measure([a["xyz"] for a in env if a["use"]])
    assert fit and fit[0] < 1e-8
    assert m["CN"] == n
    assert m["QE"] == pytest.approx(1.0, abs=1e-7)
    assert m["Angle variance °²"] == pytest.approx(0, abs=1e-8)
    assert m["DI"] == pytest.approx(0, abs=1e-8)
    assert classify([a["xyz"] for a in env if a["use"]]) == geometry + " 0.0°"


def test_valence():
    env = environment(CIF, 1, dict(OPT, estimated=False))
    detail = env[0]["details"][0]
    assert detail["status"] == "Published"
    assert metrics(env)[0]["BVS"] == pytest.approx(6 * np.exp((detail["r"] - 1.95) / detail["b"]))
    env = environment(SALT, 0, dict(OPT, oxid={"Na": 1, "Cl": -1}, cutoff=3, estimated=False))
    assert env[0]["details"][0]["status"] == "Unavailable"
    assert metrics(env)[0]["BVS"] is None
    env = environment(SALT, 0, dict(OPT, oxid={"Na": 1, "Cl": -1}, cutoff=3, estimated=True))
    assert env[0]["details"][0]["status"] == "Estimated"
    split = SIMPLE.replace("Ti1 Ti .5 .5 .5 1", "Ti1 Ti .5 .5 .5 .5\nZr1 Zr .5 .5 .5 .5")
    c = model(split)
    with pytest.raises(ValueError, match="mixed"):
        mod.evaluate(c, c.indices, c.frac, [0, 0, 0], 0, [dict(site="Ti1")])


@pytest.mark.parametrize("zone", [(0, 0, 1), (1, 1, 0), (1, 1, 1)])
def test_detector(zone):
    rows, basis = el.pattern(CIF, zone, 1.2, [0] * 3, 0, 0, Event())
    assert rows and el.wavelength(200) == pytest.approx(0.025079, rel=1e-4)
    assert np.allclose(basis @ basis.T, np.eye(3) / 3.9**2)
    for key, xy, g, power, _, z in rows:
        assert np.dot(key[:3], zone) == 0 and power is not None
        assert np.linalg.norm(xy) == pytest.approx(g)
        assert abs(z) < 1e-9


@pytest.mark.parametrize(
    "text,key", [(SALT, (1, 0, 0, 0)), (BODY, (1, 0, 0, 0)), (DIAMOND, (2, 0, 0, 0))]
)
def test_extinction(text, key):
    rows, _ = el.pattern(text, [0, 0, 1], 1, [0] * 3, 0, 0, Event())
    hit = next(a for a in rows if a[0] == key)
    assert hit[4] or hit[3] < 1e-12


def test_image_indexing():
    rows, _ = el.pattern(CIF, [0, 0, 1], 0.55, [0] * 3, 0, 0, Event())
    xy = np.array([a[1] for a in rows])
    points = np.round(xy @ el.rotation(23) * 360 + [250, 250]).astype(int)
    image = np.zeros((501, 501), dtype=np.uint16)
    for i, (x, y) in enumerate(points):
        image[y, x] = 63000 + i
    buf = BytesIO()
    Image.fromarray(image).save(buf, format="TIFF")
    raw = base64.b64encode(buf.getvalue()).decode()
    assert len(np.unique(el.decode(raw))) == len(points) + 1
    detected = el.detect(raw, 0.2, False, Event())
    scale, angle = el.calibrate(xy[0], points[0] - 250)
    assert angle == pytest.approx(23, abs=0.4)
    assert scale == pytest.approx(360, abs=3)
    m = el.match(rows, (np.array(detected) - 250) @ el.rotation(-angle) / scale, 0.01)
    assert len(m) == len(points) and all(len(a) == 1 for a in m)
    rank = el.rank_zones(CIF, xy, 0.005, Event())
    assert any(r[:3] == [0, 0, 1] and r[4] == len(xy) for r, _ in rank)


def test_satellite():
    q = np.array([0.16, 0.1, 1.0])
    m, g = mod.satellites([[1, 2, 0]], q, 2)[-1]
    assert m == 2 and np.allclose(g, [1.32, 2.2, 2])
    a = model(CIF).matrix

    def obs(axis):
        xy = (q @ np.linalg.inv(a).T @ el.frame(a, axis))[:2] @ el.rotation(34) * 90
        return mod.observation(a, axis, 34, 90, [[0, 0], xy], 1)

    first = obs([0, 0, 1])
    got = mod.estimate([first])
    assert got[0][2] is None and got[1] == [None] * 3
    assert np.allclose(mod.estimate([first, obs([0, 1, 0])])[0], q)
    rows, _ = el.pattern(CIF, [0, 0, 1], 0.7, [0.25, 0, 0.1], 1, 0.01, Event())
    assert not any(r[0][-1] for r in rows)


def test_wave():
    c = model(SIMPLE)
    x = np.arange(5)[:, None] * np.array([1, 0, 0])

    def ev(t, terms):
        return mod.evaluate(c, [0] * 5, x, [0.25, 0, 0], t, terms)

    assert np.allclose(ev(0.2, [])[0], 0)
    terms = [dict(site="Sr1", A=[0.01, 0, 0])]
    assert np.allclose(ev(0, terms)[0][:, 0], [0, 0.039, 0, -0.039, 0])
    assert np.allclose(ev(0.123, terms)[0], ev(1.123, terms)[0])
    with pytest.raises(ValueError):
        ev(0, [dict(site="Sr1", C=0.1)])
    head, rows = mod.series(SIMPLE, [0, 0], x[:2], [0.25, 0, 0], terms, False, OPT, Event())
    assert rows[0][head.index("d1–2 Å")] == pytest.approx(3.939)


def test_cif():
    text = (
        SIMPLE
        + """
_cell_modulation_dimension 1
_cell_wave_vector_x 0.25
_cell_wave_vector_y 0
_cell_wave_vector_z 0
loop_
_atom_site_displace_Fourier_atom_site_label
_atom_site_displace_Fourier_axis
_atom_site_displace_Fourier_param_sin
Sr1 x .01
"""
    )
    avg, modulation = extract(text)
    assert modulation is not None
    q, raw = modulation
    assert q.startswith("0.25") and mod.coefficients(model(avg), raw)[0]["A"][0] == 0.01
    with pytest.raises(ValueError):
        extract(text + "\n_space_group_ssg_symop_algebraic '-x,y,z,t'\n")


def test_gui_session(qtbot, monkeypatch, tmp_path):
    from materials_data_studio.modules.xrd.crystal.viewer import Viewer

    v = Viewer()
    qtbot.addWidget(v)
    monkeypatch.setattr(v.session, "confirm", lambda: True)
    v.show()
    p = v.open_text("A", CIF)
    lab = p.lab
    p.canvas.picks = [0, 1]
    lab.atoms.pin()
    lab.mode.setCurrentIndex(9)
    lab.waves.wave.setText("0.25 0 0")
    lab.saed.points = [[3.0, 4.0]]
    lab.changed()
    qtbot.waitUntil(lambda: len(lab.saed.rows) > 0, timeout=12000)
    path = tmp_path / "test.mdsc"
    v.session.save(path)
    v.session.open(path, quiet=True)
    lab = v.page(0).lab
    assert lab.mode.currentIndex() == 9
    assert lab.atoms.pins and lab.saed.points == [[3.0, 4.0]]
    assert lab.waves.wave.text() == "0.25 0 0"


def test_gui_workflow(qtbot, monkeypatch, tmp_path):
    from materials_data_studio.modules.xrd.crystal.output import save
    from materials_data_studio.modules.xrd.crystal.viewer import Viewer

    v = Viewer()
    qtbot.addWidget(v)
    monkeypatch.setattr(v.session, "confirm", lambda: True)
    v.show()
    p = v.open_text("Synthetic", CIF)
    lab = p.lab
    i = int(np.flatnonzero(p.c.indices == 1)[0])
    p.canvas.picks = [i]
    p.canvas.changed.emit()
    lab.cut.setValue(2.1)
    lab.atoms.open(0)
    qtbot.waitUntil(lambda: len(lab.atoms.table.data) > 6, timeout=10000)
    lab.atoms.line.setValue(1.8)
    assert lab.cut.value() == pytest.approx(1.8)
    lab.cut.setValue(2.1)
    lab.atoms.open(2)
    qtbot.waitUntil(lambda: len(lab.atoms.table.data) == 6)
    assert lab.atoms.table.data[0][0][7] == "Published"
    lab.mode.setCurrentIndex(9)
    s = lab.saed
    qtbot.waitUntil(lambda: len(s.rows) > 0)
    spot = next(i for i, a in enumerate(s.rows) if a[0] == (1, 0, 0, 0))
    s.choose(spot)
    assert (1, 0, 0) in p.canvas.planes
    assert lab.factor_hkl.text() == "1 0 0"
    for ext in ("svg", "png"):
        path = tmp_path / f"detector.{ext}"
        save(v.figure_canvas(), path)
        assert path.stat().st_size > 1024
    w = lab.waves
    w.add()
    w.editor.controls["A"][0].setValue(0.03)
    w.editor.apply()
    w.wave.setText("0.25 0 0")
    w.display.setCurrentIndex(3)
    lab.show(10)
    qtbot.waitUntil(lambda: len(w.table.data) == 101, timeout=10000)
    w.slider.setValue(250)
    assert w.time.value() == pytest.approx(0.25)
    assert w.shifts is not None
    w.gain.setValue(4)
    assert w.shifts[i, 0] == pytest.approx(0.03 * 3.9 * np.sin(2 * np.pi * 0.375))
    w.time.setValue(0.75)
    assert w.shifts[i, 0] < 0


def test_viewer_settings_and_analysis_plots(qtbot, monkeypatch):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication

    from materials_data_studio.modules.xrd.crystal.viewer import Viewer
    from materials_data_studio.plotting import pyqtgraph_backend as backend

    app = QApplication.instance()
    assert app
    old = [app.property(k) for k in ("materialsTheme", "materialsPlotTheme")]
    v = Viewer()
    qtbot.addWidget(v)
    monkeypatch.setattr(v.session, "confirm", lambda: True)
    v.show()
    p = v.open_text("sample", CIF)
    lab = p.lab
    p.right.buttons.button(lab.saed.tab_index).click()
    assert lab.mode.currentIndex() == 8
    lab.mode.setCurrentIndex(9)
    assert p.right.currentIndex() == lab.saed.tab_index
    assert lab.saed.zone.isVisible() and p.right.isAncestorOf(lab.saed.zone)
    search = p.search_settings
    search.input.setText("saed black")
    assert search.hits
    search.jump()
    assert lab.saed.black.isVisible()
    p.canvas.picks = [int(np.flatnonzero(p.c.indices == 1)[0])]
    lab.cut.setValue(2.1)
    lab.atoms.open(0)
    qtbot.waitUntil(lambda: len(lab.atoms.table.data) > 6, timeout=10000)
    lab.show(10)
    qtbot.waitUntil(lambda: len(lab.waves.table.data) == 101, timeout=10000)
    plots = (p.plot, lab.atoms.g, lab.waves.plot)
    exported = []
    monkeypatch.setattr(backend, "export_interactive_plot", lambda w: exported.append(w))
    for plot in plots:
        assert isinstance(plot.getViewBox(), backend.RightDragZoomViewBox)
        action = next(
            a
            for a in plot.scene().contextMenu
            if isinstance(a, QAction) and a.objectName() == "materialsInteractiveExport"
        )
        action.trigger()
        assert plot._materials_plot_spec.curves
    assert exported == list(plots)
    try:
        app.setProperty("materialsPlotTheme", "application")
        for theme in ("dark", "light"):
            app.setProperty("materialsTheme", theme)
            QApplication.sendEvent(p, QEvent(QEvent.Type.StyleChange))
            qtbot.waitUntil(
                lambda expected=theme: all(
                    plot.property("materialsTheme") == expected for plot in plots
                )
            )
            assert len({plot.backgroundBrush().color().name() for plot in plots}) == 1
            assert (p.plot.backgroundBrush().color().lightness() < 128) == (theme == "dark")
    finally:
        for key, value in zip(("materialsTheme", "materialsPlotTheme"), old, strict=True):
            app.setProperty(key, value)
