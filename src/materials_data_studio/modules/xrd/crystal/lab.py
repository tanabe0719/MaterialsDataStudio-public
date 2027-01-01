"""Analysis workspace. Workers consume immutable CIF snapshots, never widgets."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from functools import partial
from pathlib import Path
from threading import Event
from typing import overload

import numpy as np
from PySide6.QtCore import QObject, QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import (
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QInputDialog,
    QLineEdit,
    QMenu,
    QSlider,
    QSplitter,
)

from .analysis_plots import clear_plot
from .atom_tools import AtomTools
from .brillouin import zone
from .comparison import compare
from .explore import derivative, p1, parameters, sensitivity, sites
from .geometry import elem, environment, geometry, metrics, title
from .geometry import model as structure_model
from .results import Table, fmt
from .saed import SAED
from .scattering import factor, spots
from .scientific_canvas import Canvas, Diagram, PairView, Reciprocal, overlay
from .viewer import btn, check, choose, combo, label, row, section, side, spin, t
from .waves import Waves

WORK = ThreadPoolExecutor(2, thread_name_prefix="structure")


def vec(s, kind: Callable = float):
    return tuple(map(kind, s.replace(",", " ").split()))


def pairs(s, key: Callable = str, value: Callable = str):
    return {
        key(a.strip()): value(b.strip())
        for a, b in (item.split("=") for item in s.split(",") if item.strip())
    }


class Lab(QObject):
    def __init__(self, page, viewer):
        super().__init__(page)
        self.page = p = page
        self.viewer = viewer
        self.busy = True
        self.pending = {}
        self.stops = {}
        self.fields = {}
        self.highlights = set()
        self.include = {}
        self.marked = set()
        self.local = self.comparison = self.target_id = None
        self.confirmed = None
        self.baseline = p.c.text
        self.changes = {}
        self.ranges = {}
        self.observed_info = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.receive)
        self.debounce = QTimer(self)
        self.debounce.setSingleShot(True)
        self.debounce.timeout.connect(self.refresh)
        self.slide = QTimer(self)
        self.slide.setSingleShot(True)
        self.slide.timeout.connect(self.preview)
        self.dual = PairView(Qt.Orientation.Horizontal)
        self.dual.setChildrenCollapsible(False)
        p.vertical.replaceWidget(0, self.dual)
        self.dual.addWidget(p.canvas)
        p.canvas.show()
        self.rec = Reciprocal(p.c)
        self.rec.select = self.pick
        self.rec.edited.connect(p.canvas.edited.emit)
        self.other = Canvas(p.c)
        for w in (self.rec, self.other):
            self.dual.addWidget(w)
            w.hide()
        for index in range(self.dual.count()):
            self.dual.setStretchFactor(index, 1)
        self.other.edited.connect(self.reverse)
        p.canvas.overlay = partial(overlay, self)
        p.canvas.edited.connect(self.sync)
        p.canvas.changed.connect(self.picked)
        self.mode = combo(
            [
                "Real space|実空間",
                "Reciprocal|逆格子",
                "Real + reciprocal|実空間＋逆格子",
                "Side by side|左右比較",
                "Overlay|重ね合わせ",
                "Displacement|変位",
                "Brillouin zone|第一ブリルアンゾーン",
                "Real + B.Z.|実空間＋第一 B.Z.",
                "SAED",
                "Real + SAED|実空間＋SAED",
            ],
            self.mode_changed,
        )
        self.fields["mode"] = self.mode
        p.header.layout().insertWidget(0, self.mode)
        self.mode.setMinimumContentsLength(15)
        self.mode.setToolTip(t("Switch projection workspace|表示モードを切り替え"))
        self.colors = dict(
            zip(
                [
                    "Observed",
                    "Original",
                    "Modified",
                    "Difference",
                    "Obs − calc",
                    "Excluded",
                    "Δ site",
                    "Arrow",
                ],
                [
                    "#8896a5",
                    "#da8426",
                    "#427ae2",
                    "#249267",
                    "#a94792",
                    "#8459cc",
                    "#d54a34",
                    "#df5135",
                ],
                strict=False,
            )
        )
        self.lines = {}
        self.panels = {}
        for name, caption in [
            ("measure", "Measure|計測"),
            ("xrd", "XRD"),
            ("live", "Simulation|シミュレーション"),
            ("compare", "Compare|比較"),
        ]:
            widget, layout = side()
            self.panels[name] = layout
            p.right.addTab(widget, t(caption))
        self.make_measure()
        self.make_xrd()
        self.make_live()
        self.make_compare()
        self.atoms = AtomTools(self)
        p.atom_list.itemClicked.connect(self.atoms.select_site)
        self.saed = SAED(self)
        self.waves = Waves(self)
        self.rec.waves = self.waves
        p.canvas.waves = self.waves
        p.review.setTabVisible(9, False)
        for canvas in (p.canvas, self.rec, self.other):
            canvas.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            canvas.customContextMenuRequested.connect(partial(self.context_menu, canvas))
        for canvas in (p.canvas, self.rec):
            canvas.camera_changed.connect(partial(self.link_camera, canvas))
        self.apply_visuals()
        for layout in self.panels.values():
            layout.addStretch()
        self.status = label("")
        self.status.hide()
        self.stop_analysis = btn("Cancel analysis|解析中止", self.cancel_analysis)
        self.stop_analysis.hide()
        p.header.layout().addWidget(self.stop_analysis)
        p.header.parentWidget().layout().insertWidget(
            p.header.parentWidget().layout().indexOf(p.header) + 1, self.status
        )
        self.busy = False
        p.review.currentChanged.connect(self.tab)
        p.right.currentChanged.connect(self.tabs)
        self.tabs()
        if p.observed is not None:
            self.observe(p.observed, p.wave, None)

    def warn(self, s: object = ""):
        self.status.setText(str(s)[:240])
        self.status.setVisible(bool(s))

    def cancel_analysis(self):
        for key in list(self.stops):
            self.cancel(key)
        self.debounce.stop()
        self.stop_analysis.hide()
        self.warn(t("Cancelled|中止しました"))

    def task(self, key, fn, done, *args):
        self.cancel(key)
        self.pending[key] = (WORK.submit(fn, *args), done)
        self.timer.start(55)

    def background(self, key, fn, done, *args):
        flag = Event()
        self.task(key, fn, done, *args, flag)
        self.stops[key] = flag
        QTimer.singleShot(450, self.stop_analysis, self.show_cancel)

    def show_cancel(self):
        self.stop_analysis.setVisible(bool(self.stops))

    def cancel(self, key):
        if key in self.stops:
            self.stops.pop(key).set()
        if key in self.pending:
            self.pending.pop(key)[0].cancel()

    def receive(self):
        for k in list(self.pending):
            if k not in self.pending:
                continue
            job, done = self.pending[k]
            if job.done():
                del self.pending[k]
                self.stops.pop(k, None)
                try:
                    done(job.result())
                except Exception as e:
                    if k == "preview":
                        self.page.canvas.c = self.page.c
                        self.page.canvas.update()
                        self.warn(t("Not applied|未反映") + " · " + str(e))
                    else:
                        self.warn(e)
        if not self.stops:
            self.stop_analysis.hide()
        if not self.pending:
            self.timer.stop()

    @overload
    def field(self, box, key, title_, value: list, fn=None) -> QComboBox: ...
    @overload
    def field(self, box, key, title_, value: bool, fn=None) -> QCheckBox: ...
    @overload
    def field(self, box, key, title_, value: str, fn=None) -> QLineEdit: ...
    @overload
    def field(self, box, key, title_, value: tuple, fn=None) -> QDoubleSpinBox: ...
    def field(self, box, key, title_, value, fn=None):
        handler = fn or self.changed
        if isinstance(value, list):
            w = combo(value, lambda *_: handler())
        elif isinstance(value, bool):
            w = check(title_, value, lambda *_: handler())
            title_ = ""
        elif isinstance(value, str):
            w = QLineEdit(value)
            w.editingFinished.connect(handler)
        else:
            w = spin(*value)
            w.setKeyboardTracking(False)
            w.valueChanged.connect(lambda *_: handler())
        self.fields[key] = w
        box.addWidget(row(label(title_), w) if title_ else w)
        return w

    def make_measure(self):
        p = self.page
        lay = self.panels["measure"]
        b = section(lay, "Coordination|配位環境")
        self.method = self.field(
            b,
            "method",
            "",
            [
                "Cutoff|距離",
                "Bond ranges|元素ペア",
                "Nearest N|近接 N",
                "Voronoi",
                "CrystalNN",
                "Manual|手動",
            ],
            self.new_shell,
        )
        self.cut = self.field(b, "cut", "r (Å)", (3, 0.01, 40, 0.1))
        self.n = self.field(b, "n", "N", (6, 1, 128, 1))
        self.n.setDecimals(0)
        self.oxid = self.field(b, "oxid", "BVS", "O=-2, Ti=4, Sr=2")
        b.addWidget(
            label(
                "Enter oxidation states (e.g. Na=1, S=-2). GH15: oxide pairs. OB91 ≈: estimated non-oxide R₀/B (Å), independent of charge magnitude. Occupancy weighted.|酸化数の仮定を入力（例 Na=1, S=-2）。GH15 は酸化物、OB91 ≈ は酸化数の大きさに依存しない酸素以外の推定値。R₀/B (Å)・占有率加重"
            )
        )
        b.addWidget(btn("Reset neighbours|近接原子をリセット", self.new_shell))
        self.neighbours = Table(self.mark, self.include_row)
        p.coordination.insertWidget(0, self.neighbours, 1)
        self.neighbours.setMinimumHeight(184)
        b.addWidget(btn("Inspect selection|選択原子を解析", lambda: self.show(2)))
        b = section(lay, "Geometry|幾何情報")
        self.kind = self.field(
            b, "kind", "", ["Atoms|原子", "Bonds|結合", "Angles|角度", "Polyhedra|多面体"]
        )
        self.low = self.field(b, "low", "Min Å", (0, 0, 100))
        self.high = self.field(b, "high", "Max Å", (40, 0, 100))
        self.group = self.field(b, "group", "Group equivalent|等価な配置を集約", True)
        self.geo = Table(lambda indices: self.highlight(self.geo, indices))
        p.review.addTab(self.geo, t("Geometry|幾何表"))
        b.addWidget(btn("Geometry table|幾何表を表示", lambda: self.show(4)))

    def make_xrd(self):
        lay = self.panels["xrd"]
        b = section(lay, "Pattern|回折図")
        b.addWidget(
            row(
                btn("Dataset|測定選択", self.dataset),
                btn("XY…", self.import_xy),
                btn("Clear|解除", lambda: self.observe(None, None, None)),
            )
        )
        self.follow = self.field(
            b, "follow", "", ["Follow observed|実測に合わせる", "Independent|独立"], self.followed
        )
        self.lo = self.field(b, "lo", "Min °", (1, 0, 179.99, 0.001), self.calc)
        self.hi = self.field(b, "hi", "Max °", (120, 0.001, 179.999, 0.001), self.calc)
        self.width = self.field(b, "width", "FWHM °", (0.13, 0.0001, 10, 0.001), self.calc)
        self.axis = self.field(b, "axis", "", ["2θ (°)", "d (Å)", "Q (Å⁻¹)"], self.draw)
        self.style = self.field(
            b, "style", "", ["Profile|プロファイル", "Stick|スティック"], self.draw
        )
        self.gain = self.field(b, "gain", "Obs ×", (1, 0, 1e6, 0.01), self.draw)
        b = section(lay, "Curves|曲線", False)
        for key in list(self.colors)[:-1]:
            w = check(key, key != "Obs − calc", self.draw)
            self.fields[key] = w
            self.lines[key] = w
            b.addWidget(row(w, btn("Color|色", partial(self.color, key))))
        b = section(lay, "Reciprocal space|逆格子")
        self.limits = self.field(b, "limits", "hkl min/max", "-4 -4 -4 4 4 4")
        self.zone = self.field(b, "zone", "[uvw]", "0 0 0")
        b.addWidget(
            row(
                *[
                    btn(key, partial(self.plane, value))
                    for key, value in zip(
                        ["hk0", "h0l", "0kl"], ["0 0 1", "0 1 0", "1 0 0"], strict=False
                    )
                ]
            )
        )
        self.offset = self.field(b, "offset", "hu+kv+lw", (0, -100, 100, 1))
        self.thickness = self.field(b, "thickness", "±", (0, 0, 100, 0.1))
        self.labels = self.field(b, "labels", "hkl labels|指数表示", False)
        self.absent = self.field(b, "absent", "Show extinctions|消滅則を表示", False)
        b = section(lay, "Reciprocal display|逆格子の外観", False)
        self.spot_scale = self.field(
            b, "spotScale", "Spot size ×|点の大きさ ×", (1, 0.25, 4, 0.1), self.apply_visuals
        )
        self.cut_intensity = self.field(
            b, "iMin", "Min I/Imax (%)|最小相対強度 (%)", (0, 0, 100, 0.01), self.apply_visuals
        )
        self.rec_axes = self.field(
            b, "recAxes", "Reciprocal axes|逆格子軸", True, self.apply_visuals
        )
        self.rec_legend = self.field(b, "recLegend", "Show key|凡例", True, self.apply_visuals)
        b = section(lay, "Brillouin zone|ブリルアンゾーン", False)
        self.zone_alpha = self.field(
            b, "zoneAlpha", "Face opacity (%)|面の不透明度 (%)", (31, 0, 100, 1), self.apply_visuals
        )
        self.zone_line = self.field(
            b, "zoneLine", "Edge width|稜線の太さ", (1.6, 0.3, 5, 0.1), self.apply_visuals
        )
        self.zone_back = self.field(
            b, "zoneBack", "Rear faces / edges|背面・奥の稜線", True, self.apply_visuals
        )
        self.zone_center = self.field(b, "zoneCenter", "Γ point|Γ 点", True, self.apply_visuals)
        b.addWidget(btn("Face color…|面の色…", self.choose_zone))
        b = section(lay, "Structure factor|構造因子")
        self.hkl = self.field(b, "hkl", "hkl", "1 0 0", self.from_hkl)
        self.grouping = self.field(
            b, "grouping", "", ["Element|元素", "Site|サイト", "Atom|原子", "Groups|グループ"]
        )
        self.groups = self.field(b, "groups", "Group|群", "")
        self.groups.setPlaceholderText("Ti1=A, 2=B")
        self.exclude = self.field(b, "exclude", "Exclude|除外", "", self.calc)
        self.exclude.setPlaceholderText("Ti1, O1")
        self.factors = Table(lambda indices: self.highlight(self.factors, indices))
        self.factor_hkl = QLineEdit(self.hkl.text())
        self.factor_hkl.setPlaceholderText("h k l")
        self.factor_hkl.setMaximumWidth(135)
        self.hkl.textChanged.connect(self.factor_hkl.setText)
        self.factor_hkl.editingFinished.connect(self.factor_index)
        layout = self.factors.layout()
        assert isinstance(layout, QBoxLayout)
        layout.insertWidget(0, row(label("Miller indices (h k l)|面指数 (h k l)"), self.factor_hkl))
        self.diagram = Diagram()
        self.diagram.setToolTip(
            t(
                "Colors and both matrix axes use Group numbers. Red: constructive, blue: destructive. Hover over a cell for its value.|色と行・列の番号は表のグループに対応。赤は強め合い、青は打ち消し合い。各セルにカーソルを置くと値を表示。"
            )
        )
        split = QSplitter()
        split.addWidget(self.factors)
        split.addWidget(self.diagram)
        split.setSizes([420, 240])
        self.page.review.addTab(split, t("Structure factor|構造因子"))
        self.sens = Table(lambda indices: self.highlight(self.sens, indices))
        self.page.review.addTab(self.sens, t("Sensitivity|感度"))
        b.addWidget(
            row(btn("F(hkl)", lambda: self.show(5)), btn("Sensitivity|感度", lambda: self.show(6)))
        )

    def choose_zone(self):
        self.rec.zone_color = choose(self.page, self.rec.zone_color)
        self.apply_visuals()

    def apply_visuals(self):
        r = self.rec
        r.point_scale = self.spot_scale.value()
        r.min_fraction = self.cut_intensity.value() / 100
        r.axes = self.rec_axes.isChecked()
        r.key_visible = self.rec_legend.isChecked()
        r.face_opacity = self.zone_alpha.value() / 100
        r.edge_width = self.zone_line.value()
        r.back = self.zone_back.isChecked()
        r.gamma = self.zone_center.isChecked()
        r.update()
        if not self.busy:
            self.page.canvas.edited.emit()

    def context_menu(self, canvas, pos):
        if (
            getattr(canvas, "right_drag", False)
            and hasattr(canvas, "start")
            and (canvas.start.toPoint() - pos).manhattanLength() > 5
            and pos.x() >= 0
        ):
            canvas.right_drag = False
            return
        menu = QMenu(canvas)
        for selector, caption in (
            (self.mode, "View|表示モード"),
            (self.page.rotation, "Direction|視点方向"),
        ):
            sub = menu.addMenu(t(caption))
            for i in range(selector.count()):
                item = sub.addAction(selector.itemText(i))
                item.setCheckable(True)
                item.setChecked(i == selector.currentIndex())
                item.triggered.connect(
                    lambda checked=False, w=selector, index=i: w.setCurrentIndex(index)
                )
        menu.addAction(self.viewer.reset_action)
        menu.addAction(self.page.split.focus_action)
        menu.addSeparator()
        for index, caption in [
            (0, "Diffraction|回折"),
            (1, "Selection|選択情報"),
            (2, "Coordination|配位環境"),
            (5, "Structure factor|構造因子"),
        ]:
            menu.addAction(t(caption), lambda checked=False, i=index: self.show(i))
        menu.addAction(t("Clear planes|結晶面をクリア"), self.page.clear_planes)
        menu.addAction(self.viewer.deselect_action)
        menu.addSeparator()
        menu.addAction(self.viewer.copy_action)
        menu.addAction(self.viewer.export_action)
        menu.aboutToHide.connect(menu.deleteLater)
        if canvas is self.page.canvas:
            self.atoms.menu(menu, pos)
        menu.popup(canvas.mapToGlobal(pos))

    def link_camera(self, source, key):
        if (
            self.busy
            or self.mode.currentIndex() not in (2, 7)
            or not self.split_flags[key].isChecked()
        ):
            return
        target = self.rec if source is self.page.canvas else self.page.canvas
        value = getattr(source, key)
        setattr(target, key, value.copy() if key != "zoom" else value)
        target.update()

    def align_split(self):
        for key in ("rotation", "pan", "zoom"):
            self.link_camera(self.page.canvas, key)
        self.page.canvas.edited.emit()

    def make_compare(self):
        links = section(self.panels["compare"], "Real + reciprocal / B.Z.|実空間＋逆格子・B.Z.")
        self.split_flags = {
            key: self.field(links, "link_" + key, caption, True, self.align_split)
            for key, caption in (
                ("rotation", "Rotate together|回転を連動"),
                ("zoom", "Zoom together|倍率を連動"),
                ("pan", "Pan together|移動を連動"),
                ("direction", "Link axis presets|軸方向を連動"),
            )
        }
        box = section(self.panels["compare"], "Structure B|構造 B")
        self.target = QComboBox()
        self.target.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.target.setMinimumContentsLength(10)
        self.target.activated.connect(self.choose_target)
        box.addWidget(self.target)
        box.addWidget(label("Align axes of B with A|構造Bの軸を構造Aに合わせる"))
        self.permutations = ["xyz", "yxz", "zyx", "xzy", "yzx", "zxy"]
        self.basis_type = combo(
            [
                "Same axes|同じ軸",
                "Swap a/b|a・bを交換",
                "Swap a/c|a・cを交換",
                "Swap b/c|b・cを交換",
                "b c a",
                "c a b",
                "Custom matrix|行列を指定",
            ],
            self.change_basis,
        )
        box.addWidget(self.basis_type)
        self.basis = QLineEdit("1 0 0 0 1 0 0 0 1")
        self.fields["basis"] = self.basis
        self.basis.editingFinished.connect(self.changed)
        box.addWidget(self.basis)
        self.basis_note = label("")
        box.addWidget(self.basis_note)
        self.refresh_basis()
        self.origin = self.field(box, "origin", "Origin shift|原点移動", "0 0 0")
        self.origin.setToolTip(
            t(
                "Add Δx Δy Δz after alignment, in fractional coordinates of A.|軸変換後に加える Δx Δy Δz（Aの分率座標）"
            )
        )
        self.absolute = self.field(
            box,
            "absolute",
            "",
            ["Normalized cell|共通格子", "Absolute|絶対座標", "Internal displacement|内部変位"],
        )
        self.allow = self.field(box, "allow", "Allow substitution|置換を許可", False)
        self.error = self.field(box, "error", "Δ max Å", (0.6, 0, 10, 0.01))
        self.mapping = self.field(box, "mapping", "A=B", "")
        self.mapping.setPlaceholderText("1=2, 2=1")
        self.scale = self.field(box, "scale", "→ ×", (5, 0, 100))
        box.addWidget(btn("Arrow color|矢印の色", partial(self.color, "Arrow")))
        self.flags = [
            self.field(box, "sync" + str(i), s, True)
            for i, s in enumerate(
                [
                    "Rotation|回転",
                    "Zoom / pan|倍率・移動",
                    "Direction|方向",
                    "Supercell|表示範囲",
                    "Elements|元素",
                    "Bonds / polyhedra|結合・多面体",
                    "Selection|原子選択",
                ]
            )
        ]
        self.diff = Table(lambda indices: self.highlight(self.diff, indices))
        self.page.review.addTab(self.diff, t("Comparison|比較"))

        self.other.changed.connect(self.reverse_pick)

    def changed(self):
        if self.busy:
            return
        for k in set(self.pending) - {"apply", "expand", "preview"}:
            self.cancel(k)
        if not self.atoms.map.currentIndex() and self.page.canvas.atom_colors:
            self.page.canvas.atom_colors.clear()
            self.page.canvas.invalidate()
        self.page.canvas.edited.emit()
        self.debounce.start(120)

    def new_shell(self):
        self.include = {}
        self.changed()

    def tabs(self, *_):
        p = self.page
        idx = p.right.currentIndex()
        for k, visible in enumerate(
            [
                idx == 3,
                True,
                idx in (4, 5),
                self.mode.currentIndex() in (3, 4, 5),
            ],
            4,
        ):
            p.review.setTabVisible(k, visible)

    def tab(self, *_):
        if self.busy:
            return
        self.local = None
        self.highlights = set()
        self.page.canvas.update()
        self.changed()

    def show(self, i):
        p = self.page
        p.diffraction_header.setChecked(True)
        p.review.setTabVisible(i, True)
        p.review.setCurrentIndex(i)
        self.changed()

    def opts(self):
        return dict(
            **self.atoms.options(),
            method=self.method.currentIndex(),
            cutoff=self.cut.value(),
            nearest=self.n.value(),
            rules=[
                (k, lower, u)
                for k, v in self.page.canvas.rules.items()
                if v["visible"]
                for lower, u in v["ranges"]
            ],
            include=self.include.copy(),
            oxid=pairs(self.oxid.text(), str, int),
            low=self.low.value(),
            high=self.high.value(),
            group=self.group.isChecked(),
        )

    def picked(self):
        if self.busy:
            return
        p = self.page
        if p.canvas.picks:
            key = p.c.parts[p.c.indices[p.canvas.picks[0]]][0][0]
            if key in p.atom_list.keys:
                p.atom_list.setCurrentRow(p.atom_list.keys.index(key))
        self.factors.highlight(set(p.c.indices[p.canvas.picks]))
        if p.review.currentIndex() == 4:
            self.geo.highlight(set(p.c.indices[p.canvas.picks]))
            self.highlights.clear()
            p.canvas.update()
            return
        self.changed()

    def highlight(self, table, indices):
        self.highlights = {i for k in indices for i in table.data[k][1]}
        self.page.canvas.update()
        if indices and self.highlights:
            keep = self.highlights.copy()
            self.atoms.pick(min(keep))
            self.highlights = keep

    def mark(self, indices):
        self.marked = set(indices)
        self.page.canvas.update()

    def include_row(self, i, value):
        if self.local:
            a = self.local[1][i]
            self.include[a["tag"]] = value
            a["use"] = value
            try:
                self.summary()
            except ValueError as exc:
                self.warn(exc)
            self.page.canvas.edited.emit()

    def summary(self):
        if self.local is None:
            return
        m, a = metrics(self.local[1])
        self.atoms.summary(self.local[1], m)
        self.neighbours.note.setText(
            "   ·   ".join(f"{k} {fmt(m.get(k))}" for k in ("CN", "Mean Å", "DI", "BVS"))
        )
        self.neighbours.note.show()
        self.page.coord.setText(
            self.method.currentText()
            + f"   r={self.cut.value():g} Å   N={self.n.value():g}   "
            + "   ".join(f"{k} {fmt(v)}" for k, v in m.items())
            + "\n"
            + "   ".join(f"{i + 1}–{j + 1}: {v:.3f}°" for (i, j), v in a.items())
        )
        self.page.canvas.update()

    def nearby(self, center, env):
        self.local = (center, env)
        c = self.page.c
        self.marked.clear()
        self.neighbours.fill(
            ["✓", "Atom", "Element", "d Å", "s", "Occ", "Sym", "R₀ / B"],
            [
                (
                    [
                        a["use"],
                        title(c, j),
                        "/".join(elem(c, j)),
                        a["d"],
                        a["bv"],
                        sum(v[1] for v in c.parts[j]),
                        a["op"],
                        a["params"],
                    ],
                    [j],
                )
                for a in env
                for j in [a["index"]]
            ],
        )
        self.summary()

    def refresh(self):
        if self.busy:
            return
        p = self.page
        c = p.c
        text = c.text
        tab = p.review.currentIndex()
        mode = self.mode.currentIndex()
        self.warn()
        try:
            try:
                self.waves.refresh()
            except Exception as exc:
                self.waves.timer.stop()
                self.waves.table.fill([], [])
                clear_plot(self.waves.plot)
                p.canvas.invalidate()
                self.rec.update()
                self.warn(exc)
            if mode in (8, 9):
                try:
                    self.saed.refresh()
                except Exception as exc:
                    self.saed.rows = []
                    self.saed.table.fill([], [])
                    self.saed.screen.update()
                    self.warn(exc)
            if mode in (6, 7):
                self.task("zone", zone, self.show_zone, text)
            if mode in (1, 2):
                self.rec.labels_on = self.labels.isChecked()
                self.rec.extinct = self.absent.isChecked()
                self.task(
                    "spots",
                    spots,
                    self.spotted,
                    text,
                    vec(self.limits.text(), int),
                    vec(self.zone.text(), int),
                    self.offset.value(),
                    self.thickness.value(),
                )
            if mode in (3, 4, 5):
                target = next(
                    (
                        self.viewer.page(i)
                        for i in range(self.viewer.pages.count())
                        if self.viewer.page(i).uid == self.target_id
                    ),
                    None,
                )
                if target is None:
                    self.comparison = None
                    self.other.hide()
                    self.diff.fill([], [])
                    self.warn(t("Choose structure B|構造 B を選択"))
                    return
                self.target.setToolTip(target.name)
                self.refresh_targets()
                manual = pairs(self.mapping.text(), lambda a: int(a) - 1, lambda a: int(a) - 1)
                if len(set(manual.values())) != len(manual):
                    raise ValueError("Duplicate assignment")
                self.task(
                    "compare",
                    compare,
                    partial(self.compared, target.c.text),
                    text,
                    target.c.text,
                    self.opts(),
                    vec(self.basis.text()),
                    vec(self.origin.text()),
                    manual,
                    self.absolute.currentIndex() == 1,
                    self.allow.isChecked(),
                    self.error.value(),
                )
            if tab in (2, 8) or (
                p.right.currentIndex() == 3 and tab == 1 and p.diffraction_header.isChecked()
            ):
                if len(p.canvas.picks) == 1:
                    idx = p.canvas.picks[0]
                    self.task(
                        "shell",
                        environment,
                        partial(self.nearby, c.xyz[idx]),
                        text,
                        int(c.indices[idx]),
                        self.opts(),
                    )
                else:
                    self.local = None
                    self.neighbours.fill([], [])
                    self.atoms.note.setText(t("Select a site|原子を選択"))
                    self.atoms.table.fill([], [])
                    clear_plot(self.atoms.g)
                    p.canvas.update()
            elif tab == 4:
                self.task(
                    "geometry",
                    geometry,
                    self.fill_geometry,
                    text,
                    self.opts(),
                    self.kind.currentIndex(),
                )
            elif tab in (5, 6):
                h = vec(self.hkl.text(), int)
                if len(h) != 3 or not any(h):
                    raise ValueError("h k l ≠ 0")
                if tab == 5:
                    self.task(
                        "factor",
                        factor,
                        self.factored,
                        text,
                        h,
                        p.wave,
                        self.grouping.currentIndex(),
                        pairs(self.groups.text()),
                    )
                else:
                    self.task("sens", sensitivity, lambda data: self.sens.fill(*data), text, h)
        except Exception as e:
            self.warn(e)

    def fill_geometry(self, data):
        self.geo.fill(*data)
        self.geo.highlight(set(self.page.c.indices[self.page.canvas.picks]))

    def factored(self, result):
        table, v, (d, angle, m, intensity, absent) = result
        self.diagram.names = [str(row[0][0]) for row in table[1][:-1]]
        for i, (values, _) in enumerate(table[1][:-1], 1):
            values[0] = f"{i}  {values[0]}"
        self.diagram.values = v
        self.diagram.update()
        relative = None
        if self.page.result and angle:
            relative = next((r[2] for r in self.page.result[0] if abs(r[0] - angle) < 1e-5), None)
        self.factors.fill(
            *table,
            note=f"{self.hkl.text()} · d {d:.6g} Å · Q {2 * np.pi / d:.6g} Å⁻¹ · 2θ {fmt(angle)}° · m {m} · I(LP × m) {fmt(intensity)} · Powder Σ {fmt(relative)}"
            + (" · extinct" if absent else ""),
        )

        self.factors.highlight(set(self.page.c.indices[self.page.canvas.picks]))

    def show_zone(self, faces):
        self.rec.zone_faces = faces
        self.rec.update()

    def spotted(self, data):
        self.rec.data = data
        self.rec.maximum = data[2].max(initial=0)
        self.rec.planes = self.page.canvas.planes
        self.rec.update()

    def plane(self, s):
        self.zone.setText(s)
        self.offset.setValue(0)
        self.thickness.setValue(0)
        self.rec.look(vec(s))
        if self.split_flags["direction"].isChecked() and self.mode.currentIndex() in (2, 7):
            self.page.canvas.look(vec(s))
        self.changed()

    def pick(self, h, add):
        p = self.page
        if not add:
            p.canvas.planes.clear()
        p.toggle(h)
        self.show(0)

    def factor_index(self):
        if self.hkl.text() != self.factor_hkl.text():
            self.hkl.setText(self.factor_hkl.text())
            self.from_hkl()

    def from_hkl(self):
        try:
            h = vec(self.hkl.text(), int)
            if len(h) != 3 or not any(h) or max(map(abs, h)) > 1000:
                raise ValueError("h k l")
            if h not in self.page.canvas.planes:
                self.page.toggle(h)
            self.changed()
        except ValueError as e:
            self.factors.fill([], [])
            self.diagram.values = None
            self.diagram.update()
            self.warn(e)

    def selected_plane(self):
        p = self.page
        if not p.canvas.planes:
            self.saed.selected = None
            self.saed.screen.update()
        self.rec.planes = p.canvas.planes
        self.rec.update()
        if self.viewer.pages.currentWidget() is p:
            self.viewer.dataset_status(self.viewer.pages.currentIndex())
        if p.canvas.planes and tuple(p.canvas.planes) != getattr(self, "last_planes", ()):
            last = next(reversed(p.canvas.planes))
            self.hkl.setText(" ".join(map(str, last)))
            self.factor_hkl.setText(self.hkl.text())
            self.saed.selected = (*last, 0)
            self.saed.screen.update()
            if p.review.currentIndex() in (5, 6):
                self.changed()
        self.last_planes = tuple(p.canvas.planes)
        self.tabs()

    def mode_changed(self, *_):
        if self.busy:
            return
        mode = self.mode.currentIndex()
        p = self.page
        p.canvas.setVisible(mode not in (1, 6, 8))
        self.rec.setVisible(mode in (1, 2, 6, 7))
        self.rec.zone_mode = mode in (6, 7)
        p.rotation.setMinimumContentsLength(10 if mode in (1, 6) else 4)
        self.rec.hit = []
        self.rec.update()
        labels = (
            ["3D", "a*", "b*", "c*", "a* + b*", "a* + b* + c*"]
            if mode in (1, 6)
            else ["3D", "[100]", "[010]", "[001]", "[110]", "[111]"]
        )
        with QSignalBlocker(p.rotation):
            for i, text in enumerate(labels):
                p.rotation.setItemText(i, text)
        if mode in (2, 7) and not getattr(self, "restoring", False):
            self.align_split()
        if p.rotation.currentIndex() and not getattr(self, "restoring", False):
            self.direction(p.rotation.currentIndex())
        self.other.perspective = p.canvas.perspective
        self.other.setVisible(mode == 3 and self.comparison is not None)
        self.saed.active()
        if mode in (3, 4, 5):
            p.right.setCurrentIndex(6)
            self.show(7)
        elif mode:
            p.right.setCurrentIndex(self.saed.tab_index if mode in (8, 9) else 4)
            self.show(9 if mode in (8, 9) else 0)
        self.tabs()
        p.canvas.update()
        self.changed()

    def refresh_targets(self):
        with QSignalBlocker(self.target):
            self.target.clear()
            self.target.addItem(t("Choose CIF…|比較対象を選択…"), None)
            for i in range(self.viewer.pages.count()):
                page = self.viewer.page(i)
                if page is not self.page:
                    self.target.addItem(f"{i + 1}. {page.name}", page.uid)
            self.target.setCurrentIndex(max(0, self.target.findData(self.target_id)))

    def choose_target(self, index):
        self.target_id = self.target.itemData(index)
        self.mapping.clear()
        self.comparison = None
        if self.mode.currentIndex() not in (3, 4, 5):
            self.mode.setCurrentIndex(3)
        self.changed()

    def refresh_basis(self):
        with QSignalBlocker(self.basis_type):
            try:
                a = np.array(vec(self.basis.text())).reshape(3, 3)
                idx = next(
                    (
                        i
                        for i, order in enumerate(self.permutations)
                        if np.array_equal(a, self.axes_matrix(order))
                    ),
                    6,
                )
            except ValueError:
                idx = 6
            self.basis_type.setCurrentIndex(idx)
        self.change_basis(idx)

    @staticmethod
    def axes_matrix(order):
        return np.eye(3, dtype=int)[:, ["xyz".index(k) for k in order]]

    def change_basis(self, i):
        self.basis.setVisible(i == 6)
        if i < 6:
            order = self.permutations[i]
            self.basis.setText(" ".join(map(str, self.axes_matrix(order).ravel())))
            self.basis_note.setText("A(x,y,z) = B(" + ",".join(order) + ") + Δ")
        else:
            self.basis_note.setText(
                t(
                    "xA = xB M + Δ · enter 3 rows of 3 integers, det ±1|xA = xB M + Δ · 整数3個ずつを行順に入力（行列式±1）"
                )
            )
        self.changed()

    def compared(self, text, data):
        if self.mode.currentIndex() not in (3, 4, 5):
            return
        from . import bonds

        self.comparison = data
        self.diff.fill(
            *data[0],
            note=t(
                "Indices start at 1 · ? requires manual mapping|番号は1から・? は手動対応が必要"
            ),
        )
        o = self.other
        cv = self.page.canvas
        if o.c.text != text or o.c is cv.c:
            from copy import copy

            o.c = copy(structure_model(text))
            o.c.styles = deepcopy(o.c.styles)
            o.picks = []
            o.rules, o.centers = bonds.configure(o.c)
        from pymatgen.core import Lattice

        o.c.matrix = data[-1]
        o.c.cell = Lattice(o.c.matrix)
        o.c.coords = data[-2] % 1
        o.c.crop(*(cv.c.bounds if self.flags[3].isChecked() else ([0] * 3, [1] * 3)))
        o.picks = [i for i in o.picks if i < len(o.c.xyz)]
        o.mode = cv.mode
        o.unit_cell = cv.unit_cell
        if not self.flags[4].isChecked():
            for v in o.c.styles.values():
                v["visible"] = True
        if not self.flags[5].isChecked():
            o.edges = []
            o.faces = []
        if self.flags[4].isChecked():
            for v in o.c.styles.values():
                matches = [s for s in cv.c.styles.values() if s["element"] == v["element"]]
                if matches:
                    v["visible"] = any(s["visible"] for s in matches)
        if self.flags[5].isChecked():
            o.rules, o.centers = bonds.configure(o.c, cv.rules, cv.centers)
            o.edges = bonds.edges(o.c, o.rules, {})
            o.faces = bonds.faces(o.c, o.rules, o.centers, {}, 0)
        first_show = o.isHidden()
        o.setVisible(self.mode.currentIndex() == 3)
        if self.mode.currentIndex() == 3 and (first_show or not o.width()):
            self.dual.setSizes([self.dual.width(), 0, self.dual.width()])
        self.sync()
        cv.update()

    def sync(self):
        if self.busy or self.mode.currentIndex() != 3:
            return
        a = self.page.canvas
        b = self.other
        b.perspective = a.perspective
        if self.flags[0].isChecked():
            b.rotation = a.rotation.copy()
        if self.flags[1].isChecked():
            b.pan = a.pan.copy()
            b.zoom = a.zoom
        if self.flags[6].isChecked() and self.comparison:
            ids = [
                self.comparison[1].get(int(a.c.indices[i])) for i in a.picks if i < len(a.c.indices)
            ]
            b.picks = [int(pos[0]) for i in ids if len(pos := np.flatnonzero(b.c.indices == i))]
        b.update()

    def reverse(self):
        a = self.page.canvas
        b = self.other
        if self.flags[0].isChecked():
            a.rotation = b.rotation.copy()
        if self.flags[1].isChecked():
            a.pan = b.pan.copy()
            a.zoom = b.zoom
        a.update()

    def reverse_pick(self):
        if self.comparison and self.flags[6].isChecked():
            a = self.page.canvas
            b = self.other
            rev = {v: k for k, v in self.comparison[1].items()}
            a.picks = [
                int(pos[0])
                for i in b.picks
                if len(pos := np.flatnonzero(a.c.indices == rev.get(int(b.c.indices[i]))))
            ]
            a.changed.emit()

    def orient(self, uvw):
        mode = self.mode.currentIndex()
        if mode in (1, 6):
            self.rec.look_vector(np.linalg.solve(self.page.c.matrix, uvw))
            return
        self.page.canvas.look(uvw)
        if mode in (2, 7) and self.split_flags["direction"].isChecked():
            self.rec.look(uvw)
        if mode == 3 and self.flags[2].isChecked():
            with QSignalBlocker(self.other):
                self.other.look(uvw)

    def direction(self, i):
        if i:
            self.orient([[1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 1, 0], [1, 1, 1]][i - 1])
        else:
            self.page.canvas.reset()
            if self.mode.currentIndex() not in (2, 7) or self.split_flags["direction"].isChecked():
                self.rec.reset()
            if self.flags[2].isChecked():
                self.other.reset()

    def color(self, k):
        self.colors[k] = choose(self.page, self.colors[k])
        self.draw()

    def calc(self, *_):
        if not self.busy:
            self.page.recalculate()
            self.changed()

    def draw(self, *_):
        if not self.busy:
            self.page.redraw()

    def observed_step(self):
        return self.observed_info[3] if self.observed_info else 0.0

    def dataset(self):
        from .links import AxisType, DisplayDataCache, ModuleType

        host = getattr(self.viewer, "analysis_host", None) or self.viewer.parentWidget()
        data = {
            f"{i + 1}. {d.display_name}": d
            for i, d in enumerate(getattr(getattr(host, "state", None), "datasets", []))
            if d.module_type == ModuleType.XRD
            and "intensity" in d.raw_data
            and not d.metadata.get("is_simulated_phase")
        }
        if not data:
            self.import_xy()
            return
        k, ok = QInputDialog.getItem(self.page, "XRD", "Dataset", list(data), 0, False)
        if ok:
            d = data[k]
            self.observe(
                DisplayDataCache().get(d, AxisType.TWO_THETA),
                d.metadata.get("wavelength_a"),
                d.metadata.get("fwhm_deg"),
            )

    def import_xy(self):
        from ..parser import parse_xrd_text

        path = QFileDialog.getOpenFileName(
            self.page, "Observed 2θ / I", "", "XY (*.xy *.dat *.txt *.csv)"
        )[0]
        if path:
            try:
                result = parse_xrd_text(Path(path))
                wave, ok = QInputDialog.getDouble(
                    self.page, "λ", "λ (Å)", self.page.wave, 0.01, 10, 7
                )
                if ok:
                    self.observe((result.x, result.intensity), wave, None)
            except Exception as e:
                self.warn(e)

    def observe(self, xy, wave, width):
        if xy is not None:
            x = np.asarray(xy[0])
            x = x[np.isfinite(x)]
            if len(x) < 2 or np.ptp(x) <= 0:
                return
            self.observed_info = [
                float(x.min()),
                float(x.max()),
                float(wave or self.page.wave),
                float(np.median(abs(np.diff(x)))),
                float(width or self.width.value()),
            ]
        else:
            self.observed_info = None
        self.page.observed = xy
        self.followed()

    def followed(self):
        if self.busy:
            return
        linked = self.observed_info is not None and not self.follow.currentIndex()
        for w, i in zip(
            (self.lo, self.hi, self.page.wavelength, self.width), (0, 1, 2, 4), strict=False
        ):
            w.setEnabled(not linked)
            if linked and self.observed_info is not None:
                with QSignalBlocker(w):
                    w.setValue(self.observed_info[i])
        self.calc()

    def compatible(self):
        return (
            self.observed_info is not None
            and not self.follow.currentIndex()
            and abs(self.page.wave - self.observed_info[2]) < 1e-6
            and abs(self.width.value() - self.observed_info[4]) < 1e-5
            and abs(self.lo.value() - self.observed_info[0]) < 1e-5
            and abs(self.hi.value() - self.observed_info[1]) < 1e-5
        )

    def args(self):
        exclude = tuple(sorted({v.strip() for v in self.exclude.text().split(",") if v.strip()}))
        return (
            (self.lo.value(), self.hi.value()),
            self.width.value(),
            self.baseline if self.model.currentIndex() == 2 else None,
            exclude,
        )

    def make_live(self):
        b = section(self.panels["live"], "Explore · not refinement|構造探索・精密化ではありません")
        self.model = self.field(
            b,
            "model",
            "",
            ["Original|初期構造", "Modified|変更後", "Compare|差分比較"],
            self.schedule,
        )
        self.param = QComboBox()
        self.param.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.param.setMinimumContentsLength(8)
        b.addWidget(self.param)
        self.param.currentIndexChanged.connect(self.select_param)
        self.value = spin(0, -1e5, 1e5, 0.001)
        self.value.setDecimals(8)
        self.value.setKeyboardTracking(False)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        b.addWidget(self.value)
        b.addWidget(self.slider)
        self.value.valueChanged.connect(self.change)
        self.slider.valueChanged.connect(
            lambda i: self.value.setValue(self.min.value() + i * self.step.value())
        )
        self.slider.sliderReleased.connect(self.preview)
        self.min, self.max, self.step = [
            spin(v, lower, 1e5, 0.001) for v, lower in [(0, -1e5), (1, -1e5), (0.001, 1e-8)]
        ]
        for w, k in zip([self.min, self.max, self.step], ["Min", "Max", "Step"], strict=False):
            w.setDecimals(8)
            w.setKeyboardTracking(False)
            w.valueChanged.connect(self.set_range)
            b.addWidget(row(label(k), w))
        self.link = self.field(b, "links", "Δ ×", "")
        self.link.setPlaceholderText("2:x=-1, 3:y=1")
        self.element = QLineEdit()
        self.element.setPlaceholderText(t("Element|元素"))
        b.addWidget(row(self.element, btn("Replace|置換", self.replace)))
        b.addWidget(btn("Disable / enable site|サイトの無効化・復帰", self.disable))
        b.addWidget(
            row(
                btn("Reset value|値を戻す", lambda: self.reset(False)),
                btn("Reset all|全て戻す", lambda: self.reset(True)),
            )
        )
        b.addWidget(btn("Apply as new model|新規構造として追加", self.apply))
        b.addWidget(btn("Expand to P1 copy|P1 に展開したコピー", self.expand))
        self.params()

    def params(self):
        self.defaults = parameters(self.baseline)
        with QSignalBlocker(self.param):
            self.param.clear()
            for k in self.defaults:
                prefix = (
                    sites(self.baseline)[int(k.split(":")[0]) - 1]["label"] + " · "
                    if ":" in k
                    else ""
                )
                self.param.addItem(prefix + k, k)
        self.select_param()

    def select_param(self, *_):
        k = self.param.currentData()
        if not k:
            return
        x = self.defaults[k]
        v = self.changes.get(k, x)
        if k.endswith((":U", ":B")):
            other = k[:-1] + ("U" if k.endswith("B") else "B")
            if other in self.changes:
                v = self.changes[other] * (8 * np.pi**2) ** (1 if k.endswith("B") else -1)
        limits = (
            (0, 1, 0.01)
            if k.endswith(":occ")
            else (0, max(x * 2, 2), 0.01)
            if k.endswith((":U", ":B"))
            else (x - 0.2, x + 0.2, 0.001)
            if ":" in k
            else (x * 0.8, x * 1.2, 0.001)
        )
        for w, y in zip([self.min, self.max, self.step], self.ranges.get(k, limits), strict=False):
            with QSignalBlocker(w):
                w.setValue(y)
        with QSignalBlocker(self.value):
            self.value.setRange(self.min.value(), self.max.value())
            self.value.setValue(v)
        self.set_range()

    def set_range(self, *_):
        a, b, s = self.min.value(), self.max.value(), self.step.value()
        if a >= b or s <= 0 or (b - a) / s > 2e9:
            return
        self.ranges[self.param.currentData()] = [a, b, s]
        with QSignalBlocker(self.value):
            self.value.setRange(a, b)
            self.value.setSingleStep(s)
        with QSignalBlocker(self.slider):
            self.slider.setRange(0, round((b - a) / s))
            self.slider.setValue(round((self.value.value() - a) / s))

    def change(self, v):
        k = self.param.currentData()
        if self.busy or not k:
            return
        try:
            links = pairs(self.link.text(), str, float)
            for dest, f in links.items():
                if dest != k:
                    self.changes[dest] = self.defaults[dest] + (v - self.defaults[k]) * f
        except (ValueError, KeyError) as e:
            self.warn(e)
            return
        if k.endswith((":U", ":B")):
            self.changes.pop(k[:-1] + ("U" if k.endswith("B") else "B"), None)
        self.changes[k] = v
        self.set_range()
        self.modified()

    def site_key(self):
        k = self.param.currentData()
        if ":" not in k:
            self.warn(t("Select a site parameter|サイトの項目を選択"))
            return None
        return k.split(":")[0] + ":"

    def replace(self):
        if k := self.site_key():
            self.changes[k + "element"] = self.element.text().strip()
            self.modified()

    def disable(self):
        if k := self.site_key():
            if self.changes.get(k + "occ") == 0:
                self.changes.pop(k + "occ")
            else:
                self.changes[k + "occ"] = 0.0
            self.select_param()
            self.modified()

    def reset(self, all_):
        if all_:
            self.changes.clear()
            self.ranges.clear()
        else:
            self.changes.pop(self.param.currentData(), None)
        self.select_param()
        self.modified()

    def modified(self):
        if not self.model.currentIndex():
            self.model.setCurrentIndex(1)
        self.schedule()

    def schedule(self):
        if self.busy:
            return
        self.cancel("preview")
        self.slide.start(140)

    def preview(self):
        self.slide.stop()
        self.page.canvas.c = self.page.c
        if self.model.currentIndex() and self.slider.isSliderDown():
            self.task("preview", derivative, self.quick, self.baseline, self.changes.copy())
        else:
            self.task(
                "preview",
                derivative,
                self.display,
                self.baseline,
                self.changes.copy() if self.model.currentIndex() else {},
            )

    def quick(self, text):
        if not self.slider.isSliderDown():
            return
        from copy import copy

        c = copy(structure_model(text))
        p = self.page
        if list(c.styles) != list(p.c.styles) or len(c.parts) != len(p.c.parts):
            return
        c.crop(*p.c.bounds)
        if len(c.xyz) != len(p.c.xyz):
            return
        c.styles = p.c.styles
        p.canvas.c = c
        p.canvas.update()
        self.warn(t("Preview · release to recalculate|プレビュー・離すと再計算"))

    def display(self, text):
        self.busy = True
        self.page.canvas.c = self.page.c
        try:
            if text != self.page.c.text:
                self.page.replace_text(text)
            else:
                self.page.recalculate()
            self.confirmed = (self.model.currentIndex(), self.changes.copy())
        finally:
            self.busy = False
        self.changed()

    def apply(self):
        self.task(
            "apply",
            derivative,
            lambda s: self.viewer.open_text(self.page.name + " · modified", s, wave=self.page.wave),
            self.baseline,
            self.changes.copy(),
        )

    def expand(self):
        self.task(
            "expand",
            p1,
            lambda s: self.viewer.open_text(self.page.name + " · P1", s, wave=self.page.wave),
            self.page.c.text,
        )

    def replaced(self, text):
        for k in list(self.pending):
            self.cancel(k)
        for table in (self.geo, self.factors, self.neighbours, self.diff, self.sens):
            table.fill([], [])
        self.diagram.values = None
        self.diagram.update()
        self.local = self.comparison = None
        self.highlights.clear()
        self.page.canvas.atom_colors.clear()
        self.page.canvas.isolated = None
        self.waves.obs = []
        self.saed.results = []
        self.rec.c = self.page.c
        self.rec.data = None
        self.rec.zone_faces = None
        if not self.busy:
            self.confirmed = None
            self.slide.stop()
            self.baseline = text
            self.changes.clear()
            self.ranges.clear()
            self.include.clear()
            with QSignalBlocker(self.model):
                self.model.setCurrentIndex(0)
            self.params()
            self.changed()

    def state(self):
        def value(w):
            if isinstance(w, QCheckBox):
                return w.isChecked()
            if isinstance(w, QComboBox):
                return w.currentIndex()
            if isinstance(w, QDoubleSpinBox):
                return w.value()
            return w.text()

        # Persist the last valid preview together with its parameter values.
        saved = self.confirmed or (0, {})
        fields = {k: value(w) for k, w in self.fields.items()}
        fields["model"] = saved[0]
        return deepcopy(
            dict(
                q_obs=self.waves.obs,
                saed=self.saed.state(),
                pins=self.atoms.pins,
                watch=self.atoms.watch,
                fields=fields,
                baseline=self.baseline if self.baseline != self.page.c.text else None,
                changes=saved[1],
                ranges=self.ranges,
                index=self.param.currentIndex(),
                include=self.include,
                colors=self.colors,
                target=self.target_id,
                obs=self.observed_info,
                zone_color=self.rec.zone_color,
                rotation=self.rec.rotation.tolist(),
                zoom=self.rec.zoom,
                pan=self.rec.pan.tolist(),
            )
        )

    def restore(self, state):
        if not state:
            return
        self.slide.stop()
        for key in list(self.pending):
            self.cancel(key)
        self.confirmed = None
        self.busy = True
        try:
            for k, v in state["fields"].items():
                w = self.fields.get(k)
                if w is None:
                    continue
                with QSignalBlocker(w):
                    if isinstance(w, QCheckBox):
                        w.setChecked(v)
                    elif isinstance(w, QComboBox):
                        w.setCurrentIndex(v)
                    elif isinstance(w, QDoubleSpinBox):
                        w.setValue(v)
                    else:
                        w.setText(v)
            self.waves.timer.stop()
            self.waves.obs = state.get("q_obs", [])
            self.saed.restore(state.get("saed", {}))
            if "est" not in state["fields"]:
                self.atoms.est.setChecked(True)
            self.atoms.pins = state.get("pins", [])
            self.atoms.watch = state.get("watch", [])
            self.baseline = state["baseline"] or self.page.c.text
            self.changes = state["changes"]
            self.ranges = state["ranges"]
            self.include = state["include"]
            self.colors.update(state["colors"])
            self.target_id = state["target"]
            self.observed_info = state["obs"]
            self.params()
            self.param.setCurrentIndex(state["index"])
            self.rec.zone_color = state.get("zone_color", "#4691e6")
            self.apply_visuals()
            self.rec.rotation = np.array(state["rotation"], float).reshape(3, 3)
            self.rec.pan = np.array(state["pan"], float).reshape(2)
            self.rec.zoom = float(state["zoom"])
        finally:
            self.busy = False
        self.factor_hkl.setText(self.hkl.text())
        self.refresh_basis()
        self.restoring = True
        try:
            self.mode_changed()
        finally:
            self.restoring = False
        self.followed()
        self.confirmed = (self.model.currentIndex(), self.changes.copy())
