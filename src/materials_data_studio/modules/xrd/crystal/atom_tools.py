"""Image-aware interaction and local coordination workspace."""

from typing import Any

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QFileDialog, QSplitter

from .analysis_plots import clear_plot, graph, publish
from .geometry import title
from .local_analysis import (
    brief,
    chain,
    compare_methods,
    identity,
    overrides,
    resolve,
    shape_measure,
    site_sums,
)
from .model import measure
from .results import Table, fmt
from .viewer import btn, label, row, section, t


def export_plot(plot):
    from pyqtgraph.exporters import ImageExporter, SVGExporter

    path, _ = QFileDialog.getSaveFileName(plot, "Export", "", "SVG (*.svg);;PNG (*.png)")
    if path:
        (SVGExporter if path.lower().endswith(".svg") else ImageExporter)(
            plot.getPlotItem()
        ).export(path)


class AtomTools:
    def __init__(self, lab):
        self.lab = lab
        self.p = p = lab.page
        self.cv = p.canvas
        self.cv.tools = self
        self.pins = []
        self.watch = []
        box = lab.panels["measure"]
        self.note = label("Select a site|原子を選択")
        self.note.setWordWrap(True)
        self.note.setToolTip(
            t(
                "DI = mean absolute bond deviation / mean length. Geometry: RMS pair-angle error (°); ? above 15°. Average structure, not a local disorder model.|DI は平均絶対偏差 / 平均距離。形状は角度 RMS 誤差、15°超は ?。平均構造上の配位です。"
            )
        )
        box.insertWidget(0, self.note)
        b = section(box, "Measurements && BVS|測定とBVS", False)
        self.minimum = lab.field(
            b, "minimum", "", ["Selected images|選択した周期像", "Minimum image|最短像"]
        )
        self.minimum.currentIndexChanged.connect(lambda *_: (self.p.inspect(), self.cv.update()))
        b.addWidget(row(btn("Pin|固定", self.pin), btn("Clear pins|固定解除", self.unpin)))
        self.second = lab.field(b, "second", "Shell II Å|第二圏 Å", (0, 0, 40, 0.1))
        self.secondary = lab.field(b, "secondary", "Include secondary BVS|第二圏を加算", True)
        self.weight = lab.field(b, "weight", "Weight by occupancy|占有率加重", True)
        self.est = lab.field(b, "est", "Allow estimates (OB91)|推定値を許可", False)
        self.source = lab.field(
            b,
            "source_set",
            "",
            [
                "Custom → published → allowed estimates|指定値優先",
                "Published only|文献のみ",
                "Custom only|指定値のみ",
            ],
        )
        self.custom = lab.field(b, "custom_bv", "R₀ B (Å)", "")
        self.custom.setPlaceholderText("Ti-O=1.819 0.342; …")
        self.map = lab.field(b, "map_bv", "", ["Original colors|元の色", "BVS", "BVS − abs(z)"])
        self.view = lab.field(
            b,
            "local_view",
            "",
            [
                "Shell|配位圏",
                "Methods|手法比較",
                "Contributions|結合寄与",
                "BVS vs r",
                "Sites / models|サイト・モデル",
                "Watch list|監視リスト",
            ],
        )
        box.insertWidget(
            1,
            row(
                btn("Shell plot|配位グラフ", lambda: self.open(0)),
                btn("BVS", lambda: self.open(2)),
                btn("Compare|手法比較", lambda: self.open(1)),
            ),
        )
        b.addWidget(btn("Open analysis|解析を開く", lambda: lab.show(8)))
        self.split = QSplitter()
        self.g: Any = graph()
        self.chart_rows = []
        self.g.scene().sigMouseClicked.connect(self.bar_select)
        self.table = Table(self.select)
        self.split.addWidget(self.g)
        self.split.addWidget(self.table)
        self.split.setSizes([440, 520])
        layout = self.table.layout()
        assert layout is not None
        layout.addWidget(btn("Plot SVG / PNG", lambda: export_plot(self.g)))
        p.review.addTab(self.split, t("Local|局所解析"))
        self.line = pg.InfiniteLine(movable=True, pen="#ed9137", bounds=[0.01, 40])
        self.line.sigPositionChanged.connect(self.move)
        self.drag = False
        self.mode = -1

    def move(self):
        if self.drag:
            self.lab.method.setCurrentIndex(0)
            self.lab.cut.setValue(self.line.value())

    def open(self, i):
        self.p.right.setCurrentIndex(3)
        self.view.setCurrentIndex(i)
        self.lab.show(8)

    def options(self):
        return dict(
            estimated=self.est.isChecked(),
            weighted=self.weight.isChecked(),
            custom=overrides(self.custom.text()),
            parameter_set=self.source.currentIndex(),
            second=self.second.value(),
            secondary_bvs=self.secondary.isChecked(),
            scan=max(self.lab.cut.value(), self.second.value()) + 1.8
            if self.p.review.currentIndex() == 8
            else 0,
        )

    def key(self, i):
        return identity(self.p.c, self.p.uid, i)

    def pin(self):
        if len(self.cv.picks) > 1:
            item = ([self.key(i) for i in self.cv.picks], self.minimum.currentIndex())
            if item not in self.pins:
                self.pins.append(item)
            self.cv.edited.emit()
            self.cv.update()

    def unpin(self):
        self.pins.clear()
        self.cv.edited.emit()
        self.cv.update()

    def escape(self):
        self.cv.isolated = None
        self.lab.local = None
        self.cv.invalidate()

    def readout(self, ids):
        return (
            self.minimum.currentText()
            + " · "
            + measure(chain(self.p.c, ids, self.minimum.currentIndex()))
        )

    def focus(self):
        v = self.cv
        if v.picks and hasattr(v, "project"):
            mid = np.array([v.width(), v.height()]) / 2
            target_xyz = self.p.c.xyz[v.picks]
            if self.lab.waves.shifts is not None:
                target_xyz = (
                    target_xyz + self.lab.waves.shifts[v.picks] * self.lab.waves.gain.value()
                )
            target = v.project(target_xyz)[0].mean(0)
            prev = v.zoom
            v.zoom = min(50, prev * 1.6)
            v.pan = (mid + v.pan - target) * v.zoom / prev
            for k in ("zoom", "pan"):
                v.camera_changed.emit(k)
            v.invalidate()
            v.edited.emit()

    def menu(self, m, pos):
        v = self.cv
        i = v.atom_at(QPointF(pos))
        if i is not None and i not in v.picks:
            v.picks = [i]
            v.changed.emit()
            v.invalidate()
        if not v.picks:
            return
        c = self.p.c
        i = v.picks[0]

        def isolate(kind):
            mask = np.linalg.norm(c.xyz - c.xyz[i], axis=1) <= self.lab.cut.value() + 1e-8
            if kind == 1:
                mask = np.array([title(c, j) == title(c, c.indices[i]) for j in c.indices])
            v.isolated = set(np.flatnonzero(mask))
            v.invalidate()

        def watch():
            if self.key(i) not in self.watch:
                self.watch.append(self.key(i))
            self.open(5)

        m.addSeparator()
        for name, fn in [
            ("Inspect coordination|配位解析", lambda: self.open(0)),
            ("Focus on atom|原子を中心に", self.focus),
            ("Show surrounding atoms|周囲を表示", lambda: self.lab.show(2)),
            ("Isolate local structure|局所のみ", lambda: isolate(0)),
            ("Show equivalent sites|等価サイト", lambda: isolate(1)),
            ("Show all|全表示", self.escape),
            ("Calculate bond valence|結合原子価", lambda: self.open(2)),
            ("Diffraction contribution|反射への寄与", lambda: self.lab.show(5)),
            ("Edit site parameters|サイトを編集", self.lab.viewer.edit_current),
            ("Watch|監視に追加", watch),
            ("Pin measurement|測定を固定", self.pin),
        ]:
            m.addAction(t(name), fn)
        for name, values in [
            ("Copy fractional|分率座標をコピー", c.frac[i]),
            ("Copy Cartesian Å|直交座標をコピー", c.xyz[i]),
        ]:
            m.addAction(
                t(name),
                lambda checked=False, a=values: QApplication.clipboard().setText(
                    " ".join(f"{x:.9g}" for x in a)
                ),
            )

    def draw(self, p, project):
        c = self.p.c
        p.save()
        p.setPen(QPen(QColor("#ed9137"), 2))
        for keys, minimum in [*self.pins, (None, self.minimum.currentIndex())]:
            ids = self.cv.picks if keys is None else [resolve(c, self.p.uid, k) for k in keys]
            if not ids or None in ids or max(int(i) for i in ids if i is not None) >= len(c.xyz):
                continue
            x = chain(c, ids, minimum)
            xy = project(x)[0]
            for n, a in enumerate(xy):
                p.drawText(QPointF(*(a + np.array([8, -10]))), str(n + 1))
            if len(x) < 2:
                continue
            p.drawPolyline(QPolygonF([QPointF(*a) for a in xy]))
            p.drawText(
                QPointF(*(xy.mean(0) + np.array([4, 15]))), ("MI " if minimum else "") + measure(x)
            )
            if len(x) == 3:
                u = x[[0, 2]] - x[1]
                r = np.linalg.norm(u, axis=1)
                u = u / np.maximum(r[:, None], 1e-9)
                arc = np.linspace(u[0], u[1], 32)
                arc = x[1] + 0.32 * min(r) * arc / np.maximum(
                    np.linalg.norm(arc, axis=1)[:, None], 1e-9
                )
                p.drawPolyline(QPolygonF([QPointF(*a) for a in project(arc)[0]]))
        p.restore()

    def select(self, indices):
        if not indices:
            return
        a = self.table.data[indices[0]]
        if self.mode == 1:
            self.lab.method.setCurrentIndex(a[1][0])
            self.open(0)
        elif self.mode == 4:
            for n in range(self.lab.viewer.pages.count()):
                p = self.lab.viewer.page(n)
                if p.uid == a[0][-1]:
                    self.lab.viewer.pages.setCurrentIndex(n)
                    p.lab.atoms.pick(a[1][0])
                    break
        elif self.mode == 5:
            self.pick(a[1][0], True)
        else:
            self.lab.mark([a[1][0]])

    def select_site(self, item):
        c = self.p.c
        key = self.p.atom_list.keys[self.p.atom_list.row(item)]
        for i in c.indices:
            if key in [k for k, _, _ in c.parts[i]]:
                self.pick(i)
                break

    def pick(self, j, direct=False):
        hits = [j] if direct else np.flatnonzero(self.p.c.indices == j)
        if len(hits):
            self.cv.picks = [int(hits[0])]
            self.cv.changed.emit()
            self.cv.invalidate()

    def summary(self, env, m):
        lab = self.lab
        c = self.p.c
        if not self.cv.picks:
            return
        j = int(c.indices[self.cv.picks[0]])
        n, comp, _mean, shape, total, part, gap = brief(c, env)
        two = sum(1 for e in env if e["secondary"] and e["use"])
        value = fmt(total) if total is not None else f"Incomplete (Σ {part:.4g})"
        fit = shape_measure([e["xyz"] for e in env if e["use"]])
        if fit:
            shape += f" · {fit[1]} CSM {fit[0]:.3g}"
        if any(
            len(c.parts[k]) > 1 or sum(x[1] for x in c.parts[k]) < 0.999999
            for k in [j] + [e["index"] for e in env if e["use"]]
        ):
            shape += t(" · Average sites| · 平均構造")
        self.note.setText(
            f"{title(c, j)} · CN {n - two}"
            + (f"+{two}" if two else "")
            + f"  {comp}\n{shape} · BVS {value}\n"
            + "  ".join(
                k + " " + fmt(m.get(k)) for k in ("Min Å", "Mean Å", "Max Å", "Volume Å³", "DI")
            )
            + f"  Δr {fmt(gap)} Å"
        )
        if self.p.review.currentIndex() != 8:
            return
        g = self.g
        self.drag = False
        clear_plot(g)
        g.getPlotItem().enableAutoRange()
        self.chart_rows = []
        self.mode = mode = self.view.currentIndex()
        self.table.fill([], [])
        g.setVisible(mode not in (1, 5))
        if mode == 1:
            lab.background("methods", compare_methods, self.methods, c.text, j, lab.opts())
        elif mode == 4:
            v = lab.viewer
            models = [
                (v.page(k).uid, v.page(k).name, v.page(k).c.text) for k in range(v.pages.count())
            ]
            lab.background("sites", site_sums, self.sums, models, lab.opts())
        elif mode == 5:
            self.table.fill(
                ["Site", "x", "y", "z"],
                [
                    ([title(c, c.indices[i]), *c.frac[i]], [i])
                    for key in self.watch
                    if (i := resolve(c, self.p.uid, key)) is not None
                ],
            )
        elif mode in (2, 3):
            rows = [
                (
                    [
                        title(c, j),
                        s["pair"],
                        a["d"],
                        s["r"],
                        s["b"],
                        s["weight"],
                        s["s"],
                        s["status"],
                        s["ref"],
                        a["count_bv"],
                        lab.cut.value(),
                        self.p.uid,
                    ],
                    [k],
                )
                for k, a in enumerate(env)
                if a["use"]
                for s in a["details"]
            ]
            self.table.fill(
                [
                    "Center",
                    "Pair / charge",
                    "d Å",
                    "R₀ Å",
                    "B Å",
                    "Weight",
                    "s × w",
                    "Status",
                    "Source",
                    "Included",
                    "Cut Å",
                    "Model",
                ],
                rows,
                value,
            )
            data = [r for r, _ in rows if r[6] is not None and r[9]]
            ids = [i for i, (r, _) in enumerate(rows) if r[6] is not None and r[9]]
            self.chart_rows = [
                (j + 1 if mode == 2 else rows[i][0][2], i) for j, i in enumerate(ids)
            ]
            y = [r[6] for r in data]
            g.setLabel("left", "s × w" if mode == 2 else "Σ (available)")
            g.setLabel("bottom", "#" if mode == 2 else "d Å")
            if y and mode == 2:
                g.setXRange(0, len(y) + 1, padding=0)
                g.addItem(
                    pg.BarGraphItem(x=np.arange(len(y)) + 1, height=y, width=0.75, brush="#4286da")
                )
                publish(g, [("s × w", np.arange(len(y)) + 1, y, "#4286da")], points=True)
            if y and mode == 3:
                distances = [r[2] for r in data]
                publish(g, [("BVS", distances, np.cumsum(y), "#4286da")])
                g.plot(
                    [0, *distances, distances[-1] + 0.1],
                    [0, *np.cumsum(y), sum(y)],
                    stepMode="right",
                    pen="#4286da",
                )
        else:
            self.table.fill(
                ["Site", "d Å", "CN ≤ r", "Shell", "Image", "Model"],
                [
                    (
                        [
                            title(c, a["index"]),
                            a["d"],
                            k + 1,
                            2 if a["secondary"] else int(a["use"]),
                            str(a["image"]),
                            self.p.uid,
                        ],
                        [k],
                    )
                    for k, a in enumerate(env)
                ],
            )
            x = [a["d"] for a in env]
            g.setLabel("bottom", "d Å")
            g.setLabel("left", "CN ≤ r")
            if x:
                y = np.arange(1, len(x) + 1)
                g.plot([0, *x, x[-1] + 0.1], [0, *y, y[-1]], stepMode="right", pen="#4286da")
                publish(g, [("CN", x, y, "#4286da")])
                dots = pg.ScatterPlotItem(hoverable=True)
                dots.addPoints(
                    [
                        dict(
                            x=a["d"],
                            y=k + 1,
                            data=k,
                            brush=c.styles[c.parts[a["index"]][0][0]]["color"],
                            pen="#ed9137"
                            if a["secondary"]
                            else "#4286da"
                            if a["use"]
                            else "#909090",
                        )
                        for k, a in enumerate(env)
                    ]
                )
                dots.sigHovered.connect(
                    lambda _, points, *args: lab.mark([p.data() for p in points])
                )
                dots.sigClicked.connect(
                    lambda _, points, *args: self.toggle(points[0].data()) if points else None
                )
                g.addItem(dots)
            self.line.setValue(lab.cut.value())
            if not getattr(self.line, "moving", False):
                g.setXRange(0, max([*x, lab.cut.value()]) + 0.25)
            g.addItem(self.line)
            self.drag = True

    def bar_select(self, event):
        if self.mode not in (2, 3, 4) or not self.chart_rows:
            return
        pos = self.g.getPlotItem().vb.mapSceneToView(event.scenePos())
        _, row = min(self.chart_rows, key=lambda pair: abs(pair[0] - pos.x()))
        self.select([row])

    def toggle(self, k):
        if self.lab.local:
            self.lab.include_row(k, not self.lab.local[1][k]["use"])
            self.lab.changed()

    def methods(self, rows):
        self.table.fill(
            ["Method", "CN", "Atoms", "Mean Å", "Shape RMS", "BVS", "Partial", "Gap Å"],
            rows,
            "Method dependent" if len({a[1] for a, _ in rows if a[1] is not None}) > 1 else "",
        )

    def sums(self, rows):
        self.table.fill(
            ["Model", "#", "Site", "CN", "d Å", "BVS", "Partial", "Δ", "Status", "ID"], rows
        )
        col = 7 if self.map.currentIndex() == 2 else 5
        valid = [(i, r[col]) for i, (r, _) in enumerate(rows) if r[col] is not None]
        self.g.setLabel("bottom", "#")
        self.g.setLabel("left", "BVS" if col == 5 else "Δ")
        self.chart_rows = [(i, i) for i, v in valid]
        self.cv.atom_colors.clear()
        self.cv.invalidate()
        if valid:
            self.g.plot(*zip(*valid, strict=True), pen=None, symbol="o", symbolBrush="#4286da")
            vals = [v for _, v in valid]
            publish(
                self.g,
                [("BVS" if col == 5 else "Δ", [i for i, _ in valid], vals, "#4286da")],
                points=True,
            )
            if self.map.currentIndex():
                self.cv.atom_colors = {
                    rows[i][1][0]: QColor.fromHsvF(
                        0.65 * (max(vals) - v) / max(1e-9, max(vals) - min(vals)), 0.8, 0.9
                    ).name()
                    for i, v in valid
                    if rows[i][0][-1] == self.p.uid
                }
                self.cv.invalidate()
