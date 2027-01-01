"""Single-q controls, phase plots and observation notebook."""

import json
from pathlib import Path
from typing import Any

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import QFileDialog, QSlider, QSplitter

from . import modulation as mod
from .analysis_plots import clear_plot, graph, publish
from .atom_tools import export_plot
from .results import Table
from .saed import vector
from .viewer import btn, label, row, section, t


class Waves:
    def __init__(self, lab):
        self.lab = lab
        self.p = lab.page
        self.cv = self.p.canvas
        self.timer = QTimer(lab)
        self.timer.timeout.connect(self.advance)
        self.timer.setInterval(50)
        self.obs = []
        self.q_result = None
        self.last = None
        self.key = None
        self.data = None
        self.terms = []
        self.active = False
        self.q = np.zeros(3)
        self.order = 0
        self.shifts = None
        self.occ = None
        self.plot: Any = graph()
        self.legend = self.plot.addLegend(offset=(8, 8), brush=self.p.palette().base())
        self.table = Table(self.selected)
        layout = self.table.layout()
        assert layout is not None
        layout.addWidget(btn("Plot SVG / PNG", lambda: export_plot(self.plot)))
        panel = QSplitter()
        panel.addWidget(self.plot)
        panel.addWidget(self.table)
        self.p.review.addTab(panel, t("Phase t|内部位相"))
        self.cursor = pg.InfiniteLine(movable=True, bounds=[0, 1], pen="#ed9137")
        self.cursor.sigPositionChanged.connect(self.line)
        self.plot.scene().sigMouseClicked.connect(self.jump)

        def field(box, key, title, value):
            return lab.field(box, "wave_" + key, title, value)

        b = section(lab.panels["live"], "Modulation · (3+1)D|変調 · (3+1)次元", True)
        self.display = field(
            b,
            "display",
            "",
            [
                "Average|平均構造",
                "Modulated|変調構造",
                "Average + modulated|平均＋変調",
                "Vectors|変位ベクトル",
                "Occupancy|占有率",
                "Rational q|整合近似",
            ],
        )
        self.wave = field(b, "q", "q", "0 0 0")
        self.units = field(
            b, "units", "", ["Fractional A, B|分率変位 A, B", "Cartesian Å|直交変位 Å"]
        )
        self.raw = field(b, "terms", "Fourier", "[]")
        self.raw.setToolTip(
            'JSON · [{"site":"Ti1","n":1,"A":[0.01,0,0],"B":[0,0,0],"C":0,"D":0,"offset":0}]'
        )
        b.addWidget(
            row(btn("Add selected site|選択サイトを追加", self.add), btn("JSON…", self.save))
        )
        from .fourier_editor import Harmonics

        self.editor = Harmonics(self, b)
        self.time = field(b, "t", "t", (0, 0, 1, 0.001))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.valueChanged.connect(lambda v: self.time.setValue(v / 1000))
        self.time.valueChanged.disconnect()
        self.time.valueChanged.connect(self.frame)
        b.addWidget(self.slider)
        self.speed = field(b, "speed", "Hz", (0.2, 0.01, 4, 0.05))
        b.addWidget(
            row(
                btn("Play / Pause|再生・一時停止", self.play),
                btn("Plot t|位相解析", lambda: lab.show(10)),
            )
        )
        self.quantity = field(
            b,
            "quantity",
            "",
            [
                "Displacement Å|変位 Å",
                "Occupancy|占有率",
                "Distance Å|距離 Å",
                "∠123 °",
                "CN",
                "DI",
                "BVS",
            ],
        )
        self.gain = field(b, "gain", "Display ×|表示倍率", (1, 0, 100, 0.5))
        self.den = field(b, "den", "Max denominator|最大分母", (12, 1, 1000, 1))
        self.den.setDecimals(0)
        self.note = label("")
        self.note.setWordWrap(True)
        b.addWidget(self.note)
        self.show = field(b, "sat", "Show satellites|衛星反射を表示", False)
        self.maximum = field(b, "max", "Max m|最大次数", (1, 1, 100, 1))
        self.maximum.setDecimals(0)
        self.thick = field(b, "thick", "± g⊥ Å⁻¹", (0.005, 0, 2, 0.001))
        self.labels = field(b, "labels", "hklm", True)
        panel = lab.panels["live"]
        for i in range(2):
            panel.insertItem(i, panel.takeAt(panel.count() - 2 + i))
        sa = lab.saed
        b = section(sa.box.layout(), "q · spot pair|q · スポット対", False)
        self.m = field(b, "m", "m", (1, -100, 100, 1))
        self.m.setDecimals(0)
        self.pair = field(b, "pair", "Main, satellite #|主・衛星番号", "1 2")
        b.addWidget(
            row(btn("Add pair|対を追加", self.add_obs), btn("Clear q fit|消去", self.clear))
        )
        b.addWidget(btn("Transfer q|q を転送", self.transfer))
        self.constraint = field(b, "constraint", "Missing q·uvw|未定の q·uvw", "")
        self.constraint.setPlaceholderText(t("Optional constraint|任意の拘束条件"))
        self.solution = label("")
        self.solution.setWordWrap(True)
        b.addWidget(self.solution)

    def add(self):
        try:
            a = json.loads(self.raw.text())
            if not self.cv.picks or not isinstance(a, list):
                raise ValueError("Select an atom")
            k = self.p.c.parts[self.p.c.indices[self.cv.picks[0]]][0][0].split(" · ")[0]
            a.append(dict(site=k, n=1, A=[0, 0, 0], B=[0, 0, 0], C=0, D=0, offset=0))
            self.raw.setText(json.dumps(a, separators=(",", ":")))
            self.editor.refresh()
            self.editor.term.setCurrentIndex(len(a) - 1)
            self.raw.setFocus()
            self.lab.changed()
        except ValueError as exc:
            self.lab.warn(exc)

    def export(self):
        return dict(
            model=self.p.uid,
            q=vector(self.wave.text()),
            t=self.time.value(),
            coordinates="Cartesian Å" if self.units.currentIndex() else "fractional",
            terms=mod.coefficients(self.p.c, self.raw.text()),
            phase="t + q·r_avg + offset (cycles)",
            display_multiplier=self.gain.value(),
            display=self.display.currentText(),
        )

    def save(self):
        try:
            data = self.export()
            path, _ = QFileDialog.getSaveFileName(self.p, "Modulation", "", "JSON (*.json)")
            if path:
                Path(path).write_text(json.dumps(data, indent=2), encoding="utf8")
        except Exception as exc:
            self.lab.warn(exc)

    def selected(self, ids):
        if ids:
            self.time.setValue(self.table.data[ids[0]][0][0])

    def play(self):
        if self.timer.isActive():
            self.timer.stop()
            self.cv.edited.emit()
        else:
            self.timer.start()

    def advance(self):
        if not self.cv.isVisible():
            self.timer.stop()
            return
        self.time.setValue((self.time.value() + 0.05 * self.speed.value()) % 1)

    def jump(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.time.setValue(self.plot.getPlotItem().vb.mapSceneToView(event.scenePos()).x())

    def line(self):
        self.time.setValue(self.cursor.value())

    def frame(self, *_):
        if self.lab.busy:
            return
        with QSignalBlocker(self.slider):
            self.slider.setValue(round(self.time.value() * 1000))
        with QSignalBlocker(self.cursor):
            self.cursor.setValue(self.time.value())
        self.shifts = self.occ = None
        if self.active:
            c = self.p.c
            try:
                self.shifts, self.occ = mod.evaluate(
                    c,
                    c.indices,
                    c.frac,
                    self.q,
                    self.time.value(),
                    self.terms,
                    bool(self.units.currentIndex()),
                )
                self.lab.warn(
                    t(
                        "Fourier display · XRD and static geometry use average coordinates|変調表示 · XRD・静的計測は平均構造"
                    )
                )
            except ValueError as exc:
                self.timer.stop()
                self.lab.warn(str(exc) + " · average")
        self.cv.invalidate()
        if not self.timer.isActive() and not getattr(self, "loading", False):
            self.cv.edited.emit()

    def refresh(self):
        sa = self.lab.saed
        self.active = False
        self.shifts = self.occ = None
        self.order = sa.order = 0
        self.q = np.array(vector(self.wave.text()))
        approx, err, period = mod.approximate(self.q, int(self.den.value()))
        self.note.setText(f"q ≈ {approx.round(6)} · Δ {err:.3g} · period {period}")
        if self.display.currentIndex() == 5:
            self.q = approx
        self.editor.refresh()
        self.terms = self.editor.data
        self.active = bool(self.display.currentIndex())
        if self.show.isChecked() and np.any(self.q):
            self.order = sa.order = int(self.maximum.value())
        sa.q = tuple(self.q)
        sa.thickness = self.thick.value()
        self.loading = True
        try:
            if self.active or self.last or self.time.value():
                self.frame()
        finally:
            self.loading = False
        self.last = self.active
        self.lab.rec.update()
        if self.p.review.currentIndex() == 10:
            ids = self.cv.picks
            if not ids:
                self.table.fill([], [], t("Select atoms|原子を選択"))
                clear_plot(self.plot)
                return
            c = self.p.c
            opt = self.lab.opts()
            args = (
                c.text,
                c.indices[ids].tolist(),
                c.frac[ids].tolist(),
                self.q.tolist(),
                self.terms,
                bool(self.units.currentIndex()),
                opt,
            )
            if self.key == args:
                self.render(self.data)
            else:
                self.table.fill([], [])
                clear_plot(self.plot)
                self.lab.background(
                    "phase", mod.series, lambda data: self.accept(args, data), *args
                )

    def accept(self, key, data):
        self.key = key
        self.data = data
        self.render(data)

    def render(self, data):
        assert self.key is not None
        head, rows = data
        self.table.fill(
            [*head, "Model", "q", "Cut Å", "Sites", "Terms", "Coordinates"],
            [
                (
                    [
                        *r,
                        self.p.uid,
                        str(self.q),
                        self.lab.cut.value(),
                        str(self.key[2]),
                        self.raw.text(),
                        self.units.currentText(),
                    ],
                    [],
                )
                for r in rows
            ],
        )
        clear_plot(self.plot)
        self.plot.getPlotItem().enableAutoRange()
        self.plot.setLabel("bottom", "t")
        self.plot.setLabel("left", self.quantity.currentText())
        prefix = ["|u", "occ", "d1", "∠", "CN", "DI", "BVS"][self.quantity.currentIndex()]
        series = []
        for i, k in enumerate(head):
            if k.startswith(prefix):
                x = np.array([r[0] for r in rows])
                y = np.array([r[i] for r in rows], float)
                color = ["#4286da", "#e88a37", "#2eab86", "#b37cda"][i % 4]
                series.append((k, x, y, color))
                self.plot.plot(x, y, pen=pg.mkPen(color, width=2), name=k)
        publish(self.plot, series, legend=True)
        self.plot.addItem(self.cursor)
        with QSignalBlocker(self.cursor):
            self.cursor.setValue(self.time.value())

    def add_obs(self):
        s = self.lab.saed
        try:
            i, j = map(int, self.pair.text().replace(",", " ").split())
            if not self.m.value() or min(i, j) < 1 or i == j:
                raise ValueError("Check pair & m")
            uvw = vector(s.zone.text(), int)
            pair = [s.points[i - 1], s.points[j - 1]]
            obs = mod.observation(
                self.p.c.matrix, uvw, s.angle.value(), s.scale.value(), pair, int(self.m.value())
            )
            self.obs.append([*obs, list(uvw), pair])
            s.tab.setCurrentIndex(6)
            s.update()
        except (IndexError, ValueError) as exc:
            self.lab.warn(exc)

    def clear(self):
        self.obs = []
        self.solution.clear()
        self.q_result = None
        self.lab.changed()

    def fit(self):
        if not self.obs:
            return ["q"], []
        q, se, err, projection = mod.estimate([a[:3] for a in self.obs])
        self.q_result = q, projection
        self.solution.setText(
            "q = "
            + "  ".join("?" if v is None else f"{v:.6g}" for v in q)
            + f" · RMS {np.sqrt(np.mean(err**2)):.4g} Å⁻¹"
        )
        return [
            "α",
            "β",
            "γ",
            "σα",
            "σβ",
            "σγ",
            "Δ Å⁻¹",
            "uvw",
            "m",
            "Δgx",
            "Δgy",
            "Pair px",
            "Model",
        ], [
            ([*q, *se, d, str(z), m, *xy, str(pair), self.p.uid], [])
            for d, (_, m, xy, z, pair) in zip(err, self.obs, strict=True)
        ]

    def transfer(self):
        if not self.obs:
            return
        self.fit()
        assert self.q_result is not None
        q, proj = self.q_result
        if None in q:
            try:
                axis = np.array(self.obs[0][3])
                v = np.linalg.svd(self.obs[0][0])[0][:, -1]
                q = proj + v * (float(self.constraint.text()) - axis @ proj) / (axis @ v)
                if not np.isfinite(q).all():
                    raise ValueError
            except ValueError:
                self.lab.warn(
                    t(
                        "Undetermined out-of-plane component. Supply q·uvw or another zone.|面外成分が未決定です。q·uvw または別晶帯の観測が必要です。"
                    )
                )
                return
        if any(v is None for v in q):
            return
        self.wave.setText(
            " ".join(f"{v:.12g}" if v is not None and abs(v) > 1e-14 else "0" for v in q)
        )
        self.show.setChecked(True)
        self.p.right.setCurrentIndex(5)
        self.lab.changed()
