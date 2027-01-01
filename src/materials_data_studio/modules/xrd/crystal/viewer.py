"""Non-modal, multi-document crystal workspace."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

import numpy as np
from PySide6.QtCore import QSignalBlocker, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from materials_data_studio.core.settings import create_settings
from materials_data_studio.ui.action_layout import (
    DATASET_SUBTITLE,
    DatasetRowDelegate,
    dataset_density,
    dataset_toolbar,
    disclosure_heading,
    icon_action,
    install_dataset_import,
)
from materials_data_studio.ui.analysis_canvas import PlotFrame, ResultsDrawer, action_button
from materials_data_studio.ui.icons import interface_icon, toolbar_icon
from materials_data_studio.ui.theme import current_theme
from materials_data_studio.ui.workspace_layout import (
    WorkspaceSplitter,
    install_workspace,
    panel_button,
)

from ..cif_backend import load_cif
from . import bonds
from .canvas import Canvas
from .model import Crystal, measure, polyhedron
from .session import Session
from .styles import StyleList


def spin(v, lo, hi, step=0.1):
    w = QDoubleSpinBox()
    w.setRange(lo, hi)
    w.setDecimals(5 if step < 0.01 else 2)
    w.setSingleStep(step)
    w.setValue(v)
    return w


def choose(parent, initial):
    from materials_data_studio.ui.color_picker import PlotColorDialog

    d = PlotColorDialog(QColor(initial), parent, "Color")
    return d.current_color().name() if d.exec() else initial


def t(s):
    return s.split("|")[-1 if create_settings().value("appearance/language", "en") == "ja" else 0]


def label(s):
    w = QLabel(t(s))
    w.setTextFormat(Qt.TextFormat.PlainText)
    w.setWordWrap(True)
    w.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return w


def btn(s, fn):
    w = QPushButton(t(s))
    w.clicked.connect(lambda: fn())
    return w


def combo(items, fn):
    w = QComboBox()
    w.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    w.setMinimumContentsLength(5)
    w.addItems([t(s) for s in items])
    w.currentIndexChanged.connect(fn)
    return w


def row(*items):
    w = QWidget()
    layout = QHBoxLayout(w)
    layout.setContentsMargins(0, 0, 0, 0)
    for x in items:
        layout.addWidget(x)
    return w


def check(s, v, fn):
    w = QCheckBox(t(s))
    w.setChecked(v)
    w.toggled.connect(fn)
    return w


def section(parent, s, opened=True):
    h = disclosure_heading(t(s))
    parent.addWidget(h)
    w = QWidget()
    layout = QVBoxLayout(w)
    layout.setContentsMargins(4, 0, 4, 4)
    parent.addWidget(w)
    w.setProperty("sectionToggle", h)
    h.toggled.connect(w.setVisible)
    h.setChecked(opened)
    w.setVisible(opened)
    return layout


def side():
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QScrollArea.Shape.NoFrame)
    w = QWidget()
    w.setProperty("sidebarPanel", True)
    layout = QVBoxLayout(w)
    layout.setContentsMargins(8, 8, 8, 8)
    scroll.setWidget(w)
    return scroll, layout


def review_tab(tabs, title):
    area, layout = side()
    area.setProperty("plotReviewPage", True)
    body = area.widget()
    assert body is not None
    body.setProperty("sidebarPanel", False)
    body.setProperty("plotReviewPage", True)
    tabs.addTab(area, t(title))
    return layout


def numbers(w):
    return list(map(float, w.text().replace(",", " ").split()))


POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="crystal")


class Page(QWidget):
    def __init__(self, viewer, name, text, wave=1.540598, observed=None):
        super().__init__()
        self.uid = uuid4().hex
        self.key = ""
        self.name = name
        self.c = Crystal(text)
        self.wave = wave
        self.observed = observed
        self.canvas = Canvas(self.c)
        self.canvas.changed.connect(self.inspect)
        self.split = viewer.split
        from materials_data_studio.ui.two_row_tabs import TwoRowTabs

        self.right = TwoRowTabs(3)
        self.general_scroll, a = side()
        style_scroll, self.style_layout = side()
        light_scroll, self.light_layout = side()
        for scroll, title in [
            (self.general_scroll, "Structure|構造"),
            (style_scroll, "Styles|スタイル"),
            (light_scroll, "Appearance|外観"),
        ]:
            self.right.addTab(scroll, t(title))
        self.review = QTabWidget()
        self.review.setDocumentMode(True)
        b = review_tab(self.review, "Selection|選択情報")
        self.coordination = review_tab(self.review, "Coordination|配位環境")
        reflections = QWidget()
        reflections.setProperty("plotReviewPage", True)
        self.ref = QVBoxLayout(reflections)
        self.ref.setContentsMargins(4, 4, 4, 4)
        self.review.addTab(reflections, t("Reflections|反射"))
        PlotFrame(self)
        self.setProperty("analysisCanvas", True)
        m = QVBoxLayout(self)
        m.setContentsMargins(0, 0, 0, 0)
        m.setSpacing(0)
        self.summary = label("")
        a.addWidget(self.summary)
        self.info = label("")
        cell = section(a, "Unit cell|単位格子")
        cell.addWidget(self.info)
        self.edit_button = btn("Edit structure|構造を編集", lambda: viewer.edit_structure(self))
        cell.addWidget(self.edit_button)
        self.source_path = Path(name)
        self.original_text = text
        self.display = section(a, "Display|表示")
        self.checks = []
        for field, title in [
            ("unit_cell", "Unit cell|単位格子"),
            ("axes", "Axes|結晶軸"),
            ("labels", "Atom labels|原子ラベル"),
        ]:
            control = check(title, getattr(self.canvas, field), lambda v, k=field: self.flag(k, v))
            self.display.addWidget(control)
            self.checks.append(control)
        self.bound = section(a, "Boundary / Supercell|表示範囲 / スーパーセル")
        self.lo, self.hi = QLineEdit("0 0 0"), QLineEdit("1 1 1")
        self.bound.addWidget(label("Fractional min / max|分率座標の下限 / 上限"))
        self.bound.addWidget(row(self.lo, self.hi))
        self.bounds_timer = QTimer(self)
        self.bounds_timer.setSingleShot(True)
        self.bounds_timer.setInterval(180)
        self.bounds_timer.timeout.connect(self.crop)
        self.bounds_error = label("")
        self.bounds_error.hide()
        self.bound.addWidget(self.bounds_error)
        for field in (self.lo, self.hi):
            field.textEdited.connect(lambda _: self.bounds_timer.start())
            field.editingFinished.connect(self.crop)
        self.direction = QLineEdit("1 1 1")
        self.direction.returnPressed.connect(self.look)
        self.bound.addWidget(row(self.direction, btn("[uvw]", self.look)))
        self.rotation = combo(
            ["3D", "[100]", "[010]", "[001]", "[110]", "[111]"],
            lambda i: self.lab.direction(i) if hasattr(self, "lab") else None,
        )
        self.projection = combo(
            ["Orthographic|平行投影", "Perspective|透視投影"],
            lambda i: self.flag("perspective", bool(i)),
        )
        self.projection.setMinimumContentsLength(13)
        self.rotation.setMinimumContentsLength(4)
        self.header = QWidget()
        self.header.setProperty("plotHeader", True)
        self.header.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        controls = QHBoxLayout(self.header)
        controls.setContentsMargins(8, 4, 8, 8)
        controls.setSpacing(4)
        controls.addWidget(self.rotation)
        camera = section(self.light_layout, "Projection · real space|投影方式・実空間")
        camera.addWidget(self.projection)
        controls.addStretch()
        for action in (
            viewer.reset_action,
            viewer.export_action,
            viewer.copy_action,
            self.split.focus_action,
        ):
            button = action_button(action, icon_only=True)
            button.setProperty("plotToolbar", True)
            controls.addWidget(button)
        m.addWidget(self.header)
        self.vertical = QSplitter(Qt.Orientation.Vertical)
        self.vertical.setChildrenCollapsible(False)
        m.addWidget(self.vertical, 1)
        self.vertical.addWidget(self.canvas)
        self.canvas.setToolTip(
            t(
                "Drag to rotate · Shift + drag to pan · Scroll to zoom · Shift + click to select up to 4 atoms · Double-click to clear|ドラッグで回転 · Shift でパン · ホイールで拡大縮小 · Shift + クリックで4原子まで選択 · ダブルクリックで解除"
            )
        )
        self.selection = label("")
        b.addWidget(self.selection)
        b.addWidget(btn("Clear selection|選択解除", self.clear))
        self.refresh()
        self.build_site_controls(a, b, m)
        from .lab import Lab

        self.lab = Lab(self, viewer)
        from .inspector_search import InspectorSearch

        self.search_settings = InspectorSearch(self.right, self.lab.fields)
        from .analysis_plots import ThemeSync

        self.plot_themes = ThemeSync(self)
        a.addStretch()
        b.addStretch()

    def build_site_controls(self, a, b, m):
        self.mode = combo(
            [
                "Ball and stick|球棒",
                "Polyhedra|配位多面体",
                "Space filling|空間充填",
                "Wireframe|ワイヤーフレーム",
            ],
            self.draw_mode,
        )
        self.display.insertWidget(0, self.mode)
        self.sites = section(self.style_layout, "Atom sites|原子サイト")
        self.sites.addWidget(
            label(
                "Average structure · not a vacancy configuration|平均構造 · 欠損配置モデルではありません"
            )
        )
        self.atom_list = StyleList(self, "atom")
        self.sites.addWidget(self.atom_list)
        self.sectors = check(
            "Occupancy sectors|占有率を扇形で表示", True, lambda v: self.flag("sectors", v)
        )
        self.sites.addWidget(self.sectors)
        panel = section(self.style_layout, "Bonds (Å)|結合 (Å)")
        self.bond_list = StyleList(self, "bond")
        self.pair_a = QComboBox()
        self.pair_b = QComboBox()
        for index, ctrl in enumerate((self.pair_a, self.pair_b), 1):
            ctrl.setAccessibleName(t("Element|元素") + f" {index}")
            ctrl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.add_rule = btn("Add|追加", self.register_pair)
        panel.addWidget(row(self.pair_a, self.pair_b))
        self.remove_rule = btn("Remove|削除", self.remove_pair)
        self.remove_rule.setToolTip(t("Remove selected pair|選択ペアを削除"))
        panel.addWidget(row(self.add_rule, self.remove_rule))
        panel.addWidget(self.bond_list)
        self.bond_list.currentRowChanged.connect(
            lambda index: self.remove_rule.setEnabled(index >= 0)
        )
        panel.addWidget(
            row(
                btn("Link picks|選択原子を結合", lambda: self.pair(True)),
                btn("Exclude|除外", lambda: self.pair(False)),
            )
        )
        poly = section(self.style_layout, "Polyhedra|配位多面体")
        self.poly_list = StyleList(self, "poly")
        poly.addWidget(self.poly_list)
        poly.addWidget(
            label(
                "Use registered pairs or nearest N.|登録した結合ペアまたは近接 N 個を使用します。"
            )
        )
        self.nearest = spin(6, 1, 96, 1)
        self.nearest.setDecimals(0)
        self.method = combo(["Pair ranges|ペア別範囲", "Nearest N|近接 N 個"], self.update_faces)
        self.nearest.valueChanged.connect(self.update_faces)
        poly.addWidget(row(self.method, self.nearest))
        self.style_layout.addStretch()
        self.configure_styles()
        self.manual = {}
        self.coord = label("")
        self.coordination.addWidget(self.coord)
        self.coordination.addStretch()
        self.rebuild()
        self.build_diffraction(a, b, m)

    def build_diffraction(self, a, b, m):
        from PySide6.QtWidgets import QHeaderView, QTableWidget

        from materials_data_studio.plotting.pyqtgraph_backend import create_plot_widget

        self.middle_layout = m
        layout = section(a, "Crystal planes|結晶面")
        self.hkl = QLineEdit("1 0 0")
        self.hkl.returnPressed.connect(self.add_plane)
        layout.addWidget(row(self.hkl, btn("± (hkl)", self.add_plane)))
        layout.addWidget(btn("Clear planes|面を消去", self.clear_planes))
        self.clear_all = btn("Clear all planes|結晶面をすべて消去", self.clear_planes)
        self.wavelength = spin(self.wave, 0.01, 10, 0.0001)
        self.wavelength.setDecimals(7)
        self.wavelength.setValue(self.wave)
        self.wavelength.editingFinished.connect(self.recalculate)
        self.clear_all.setEnabled(False)
        options = QHBoxLayout()
        options.addWidget(label("λ (Å)"))
        options.addWidget(self.wavelength)
        options.addStretch()
        options.addWidget(self.clear_all)
        self.ref.addLayout(options)
        self.details = label("")
        info, info_layout = side()
        info_layout.setContentsMargins(0, 0, 4, 0)
        info_layout.addWidget(self.details)
        info_layout.addStretch()
        body = QHBoxLayout()
        body.addWidget(info, 2)
        self.ref.addLayout(body, 1)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["2θ", "hkl", "I Σ", "m"])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.setMinimumHeight(100)
        self.table.cellClicked.connect(lambda i, _: self.toggle(self.rows[i][1]))
        self.table.cellActivated.connect(
            lambda i, _: self.toggle(self.rows[i][1]) if not self.table.underMouse() else None
        )
        body.addWidget(self.table, 3)
        self.table.setToolTip(
            t(
                "I Σ = total peak intensity · m = family multiplicity. Click a candidate to toggle.|I Σ は重畳込みの強度、m は多重度。候補を押すと面を切替。"
            )
        )
        self.plot = create_plot_widget()
        self.plot.setMinimumHeight(134)
        cast(Any, self.plot.scene()).sigMouseClicked.connect(self.clicked)
        self.review.insertTab(0, self.plot, t("Diffraction|回折"))
        self.review.setCurrentIndex(0)
        self.drawer = ResultsDrawer(self.review, self.vertical, expanded_fraction=0.34)
        self.vertical.addWidget(self.drawer)
        self.diffraction_header = self.drawer.toggle
        self.diffraction_header.setText(t("Structure analysis|構造解析"))
        self.diffraction_header.setChecked(not self.split.focus_action.isChecked())
        self.vertical.setSizes([440, 250])
        self.review.currentChanged.connect(self.review_changed)
        self.diffraction_header.toggled.connect(self.review_changed)
        self.review_changed()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.receive)
        self.result = None
        self.future = None
        self.recalculate()
        self.output_controls(a, b, m)

    def review_changed(self, *_):
        self.drawer.summary.setText(
            ""
            if self.diffraction_header.isChecked()
            else self.review.tabText(self.review.currentIndex())
        )

    def replace_text(self, text, wave=None):
        from copy import copy, deepcopy

        from .geometry import model
        from .model import polygon

        c = copy(model(text))
        c.styles = deepcopy(c.styles)
        c.crop(*self.c.bounds)
        for k in c.styles.keys() & self.c.styles.keys():
            c.styles[k].update(self.c.styles[k])
        self.c = self.canvas.c = c
        self.lab.replaced(text)
        self.configure_styles(self.canvas.rules, self.canvas.centers)
        self.canvas.planes = {
            h: (polygon(c, h), color) for h, (_, color) in self.canvas.planes.items()
        }
        self.manual.clear()
        self.canvas.picks = [i for i in self.canvas.picks if i < len(c.xyz)]
        self.refresh()
        self.rebuild()
        if wave:
            self.wavelength.setValue(float(wave))
        self.recalculate()

    def output_controls(self, a, b, m):
        layout = section(self.light_layout, "Publication|出版用設定")
        for key, name in [("shading", "Shading|陰影"), ("outline", "Outline|輪郭")]:
            control = check(name, True, lambda v, k=key: self.flag(k, v))
            if key == "shading":
                self.shading = control
            self.checks.append(control)
            layout.addWidget(control)
        layout.addWidget(
            btn(
                "Background|背景色",
                lambda: self.flag(
                    "background",
                    choose(
                        self, self.canvas.background or self.canvas.palette().base().color().name()
                    ),
                ),
            )
        )
        self.alpha = spin(90, 0, 255, 5)
        self.alpha.setDecimals(0)
        self.alpha.valueChanged.connect(lambda v: self.flag("alpha", int(v)))
        layout.addWidget(row(label("Plane α (0–255)|結晶面 α (0–255)"), self.alpha))
        self.lights = {}
        layout = section(self.light_layout, "Lighting|照明")
        from .lighting import Presets

        layout.setSpacing(3)
        self.presets = Presets(self)
        layout.addWidget(self.presets)
        self.sliders = {}
        for key, name, limit in [
            ("azimuth", "Azimuth (°)|方位角 (°)", 360),
            ("elevation", "Elevation (°)|仰角 (°)", 90),
            ("ambient", "Ambient|環境光", 1),
            ("diffuse", "Diffuse|拡散光", 1),
            ("gloss", "Reflection|鏡面反射", 1),
            ("sharpness", "Shininess|光沢", 1),
            ("fade", "Distance fade|遠方フェード", 1),
        ]:
            ctrl = spin(self.canvas.light[key], 0, limit, 5 if limit > 1 else 0.05)
            ctrl.setFixedWidth(96)
            if limit > 1:
                ctrl.setDecimals(0)
            ctrl.valueChanged.connect(lambda v, k=key: self.adjust_light(k, v))
            self.lights[key] = ctrl
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setAccessibleName(t(name))
            ctrl.setAccessibleName(t(name))
            factor = 1 if limit > 1 else 100
            slider.setRange(0, limit * factor)
            slider.setValue(round(ctrl.value() * factor))
            slider.valueChanged.connect(lambda v, c=ctrl, f=factor: c.setValue(v / f))
            ctrl.valueChanged.connect(lambda v, s=slider, f=factor: s.setValue(round(v * f)))
            self.sliders[key] = slider
            layout.addWidget(row(label(name), ctrl))
            layout.addWidget(slider)
        self.light_layout.addStretch()
        self.layer_controls(a)
        from PySide6.QtWidgets import QSizePolicy

        for ctrl in self.right.findChildren(QDoubleSpinBox):
            if ctrl.minimumWidth() == ctrl.maximumWidth():
                continue
            ctrl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def layer_controls(self, a):
        layout = section(a, "Layer isolation|原子層の抽出", False)
        self.layer_axis = combo(["a", "b", "c"], lambda _: None)
        self.layer_center = spin(0.5, -999, 999, 0.01)
        self.layer_width = spin(0.05, 0.001, 999, 0.01)
        layout.addWidget(label("Axis / centre / half width|軸 / 中心 / 半幅"))
        layout.addWidget(self.layer_axis)
        layout.addWidget(row(self.layer_center, self.layer_width))
        layout.addWidget(btn("Isolate layer|層を抽出", self.isolate))
        layout.addWidget(
            btn("Only selected species|選択元素のみ", lambda: self.isolate_species(True))
        )
        layout.addWidget(btn("Show all sites|全サイト表示", lambda: self.isolate_species(False)))

    def isolate_species(self, only):
        element = self.c.styles[self.atom_list.selected_key()]["element"]
        for v in self.c.styles.values():
            v["visible"] = not only or v["element"] == element
        self.atom_list.populate(self.c.styles)
        self.update_faces()

    def isolate(self):
        i = self.layer_axis.currentIndex()
        lo, hi = self.c.bounds.copy()
        lo[i] = self.layer_center.value() - self.layer_width.value()
        hi[i] = self.layer_center.value() + self.layer_width.value()
        for w, values in zip([self.lo, self.hi], [lo, hi], strict=False):
            w.setText(" ".join(map(str, values)))
        self.crop()

    def state(self):
        cv = self.canvas
        return dict(
            name=self.name,
            uid=self.uid,
            lab=self.lab.state(),
            original=self.original_text if self.original_text != self.c.text else None,
            text=self.c.text,
            key=getattr(self, "key", ""),
            wave=self.wave,
            rotation=cv.rotation.tolist(),
            zoom=cv.zoom,
            pan=cv.pan.tolist(),
            bounds=self.c.bounds.tolist(),
            styles=self.c.styles,
            planes=list(cv.planes),
            plane_colors=[color for _, color in cv.planes.values()],
            picks=[int(i) for i in cv.picks],
            diffraction=self.diffraction_header.isChecked(),
            review=self.review.currentIndex(),
            split=self.split.session_sizes(),
            vertical=self.vertical.sizes(),
            mode=cv.mode,
            perspective=cv.perspective,
            background=cv.background,
            thickness=cv.thickness,
            alpha=cv.alpha,
            flags=[w.isChecked() for w in self.checks],
            rules=cv.rules,
            centers=cv.centers,
            light=cv.light,
            sectors=cv.sectors,
            sidebar=self.right.currentIndex(),
            nearest=self.nearest.value(),
            method=self.method.currentIndex(),
            manual=[[int(i), int(j), v] for (i, j), v in self.manual.items()],
        )

    def restore(self, d):
        self.key = d.get("key", "")
        self.original_text = d.get("original") or self.c.text
        self.canvas.planes.clear()
        self.manual.clear()
        self.canvas.picks = []
        if self.wave != d["wave"]:
            self.wavelength.setValue(d["wave"])
            self.recalculate()
        cv = self.canvas
        for w, values in zip([self.lo, self.hi], d["bounds"], strict=False):
            w.setText(" ".join(map(str, values)))
        self.crop()
        if not np.array_equal(self.c.bounds, d["bounds"]):
            raise ValueError("Invalid display bounds")
        for k, v in d["styles"].items():
            if k in self.c.styles:
                for key, limit in [("opacity", 1), ("radius", 10)]:
                    if not 0 <= float(v[key]) <= limit:
                        raise ValueError(key)
                    self.c.styles[k][key] = float(v[key])
                self.c.styles[k].update(
                    color=QColor(str(v["color"])).name(), visible=bool(v["visible"])
                )
                self.c.styles[k]["style"] = max(0, min(2, int(v.get("style", 0))))
        self.configure_styles(
            d.get("rules"),
            d.get("centers"),
            float(d.get("cut", 2.5)),
            float(d.get("thickness", 2)),
            d["alpha"],
        )
        self.right.setCurrentIndex(d.get("sidebar", 0))
        self.sectors.setChecked(d.get("sectors", True))
        for key, value in d.get("light", {}).items():
            if key in self.lights:
                self.lights[key].setValue(float(value))
        for w, value in zip(self.checks, d["flags"], strict=False):
            w.setChecked(bool(value))
        self.projection.setCurrentIndex(int(d["perspective"]))
        for key in ("alpha", "nearest"):
            getattr(self, key).setValue(d[key])
        for key in ("mode", "method"):
            control = getattr(self, key)
            with QSignalBlocker(control):
                control.setCurrentIndex(d[key])
        cv.mode = self.mode.currentIndex()
        self.manual = {(i, j): v for i, j, v in d["manual"] if 0 <= i < j < len(self.c.xyz)}
        cv.picks = [
            i for i in d.get("picks", [])[:4] if type(i) is int and 0 <= i < len(self.c.xyz)
        ]
        if cv.mode == 1 and cv.picks and "centers" not in d:
            self.draw_mode(1)
        self.lab.restore(d.get("lab"))
        self.review.setCurrentIndex(d.get("review", 0))
        self.diffraction_header.setChecked(bool(d.get("diffraction", True)))
        if d.get("split") and all(d["split"]):
            self.split.restore_session_sizes(d["split"])
        if d.get("vertical") and all(d["vertical"]):
            self.vertical.setSizes(d["vertical"])
        self.rebuild()
        for i, h in enumerate(d["planes"]):
            key = tuple(h)
            self.toggle(key, False)
            colors = d.get("plane_colors", [])
            if i < len(colors) and QColor.isValidColorName(str(colors[i])):
                cv.planes[key] = (cv.planes[key][0], str(colors[i]))
        cv.background = QColor(str(d["background"])).name() if d["background"] else None
        rotation, pan = np.array(d["rotation"], float), np.array(d["pan"], float)
        if (
            rotation.shape != (3, 3)
            or pan.shape != (2,)
            or not np.isfinite(pan).all()
            or not np.allclose(rotation.T @ rotation, np.eye(3))
        ):
            raise ValueError("Camera")
        cv.rotation, cv.pan = rotation, pan
        cv.zoom = max(0.05, min(50, float(d["zoom"])))
        self.redraw()

    def recalculate(self):
        from .diffraction import calculate

        if self.future:
            self.future.cancel()
        self.wave = self.wavelength.value()
        self.result = None
        self.table.setRowCount(0)
        self.plot.clear()
        self.canvas.invalidate()
        self.details.setText(t("Calculating…|計算中…"))
        self.future = (
            POOL.submit(calculate, self.c.text, self.wave, *self.lab.args())
            if hasattr(self, "lab")
            else POOL.submit(calculate, self.c.text, self.wave)
        )
        self.timer.start(60)

    def receive(self):
        if self.future is None or not self.future.done():
            return
        self.timer.stop()
        try:
            self.result = self.future.result()
            self.list_peaks(self.result[0])
            self.redraw()
            if self.review.currentIndex() == 5:
                self.lab.changed()
        except Exception as e:
            self.details.setText(str(e))
            self.result = None

    def list_peaks(self, rows):
        from PySide6.QtWidgets import QTableWidgetItem

        self.rows = rows
        self.table.setRowCount(len(rows))
        for i, (x, h, intensity, m) in enumerate(rows):
            for j, v in enumerate([f"{x:.3f}", " ".join(map(str, h)), f"{intensity:.3g}", str(m)]):
                self.table.setItem(i, j, QTableWidgetItem(v))

    def clicked(self, e):
        if e.button() != Qt.MouseButton.LeftButton or not self.result:
            return
        vb = self.plot.getViewBox()
        x = vb.mapSceneToView(e.scenePos()).x()
        from .diffraction import candidates

        hits, tol = candidates(
            self.result[0],
            x,
            vb.viewPixelSize()[0],
            self.wave,
            self.lab.axis.currentIndex(),
            self.lab.width.value(),
            self.lab.observed_step(),
        )
        self.list_peaks(hits or self.result[0])
        if hits and (self.observed is not None or len(hits) > 1):
            self.review.setCurrentIndex(3)
        if hits and self.observed is None:
            for r in hits:
                if r[1] not in self.canvas.planes:
                    self.toggle(r[1], False)
            self.redraw()
        self.details.setText(
            self.details.text().split(" · Δ2θ")[0]
            + f" · Δ2θ ±{tol:.3g}° · "
            + t("Candidates|候補")
            + f" {len(hits)}"
        )

    def add_plane(self):
        try:
            h = tuple(map(int, self.hkl.text().replace(",", " ").split()))
            if len(h) != 3 or not any(h) or max(map(abs, h)) > 10000:
                raise ValueError
            self.toggle(h)
        except ValueError:
            self.details.setText("h k l ≠ 0 0 0")

    def toggle(self, h, draw=True):
        from .model import polygon

        planes = self.canvas.planes
        if h in planes:
            del planes[h]
        else:
            colors = ["#4285e0", "#df7733", "#2b9e83", "#c34f86", "#a47cd8"]
            color = next(
                (v for v in colors if v not in [x[1] for x in planes.values()]),
                QColor.fromHsv(len(planes) * 137 % 360, 175, 211).name(),
            )
            planes[h] = (polygon(self.c, h), color)
        if draw:
            self.redraw()

    def clear_planes(self):
        self.canvas.planes.clear()
        if self.result:
            self.list_peaks(self.result[0])
        self.redraw()

    def redraw(self):
        from .diffraction import render

        self.canvas.invalidate()
        if hasattr(self, "lab"):
            self.lab.selected_plane()
        self.clear_all.setEnabled(bool(self.canvas.planes))
        lines = [self.name]
        if self.observed is not None:
            lines.append(t("Observed (grey) · candidates only|実測（灰色）・反射は候補のみ"))
        for h in self.canvas.planes:
            _, d, angle = self.c.reflection(h, self.wave)
            lines.append(
                f"{h}   d = {d:.5g} Å   " + (f"{angle:.4f}°" if angle is not None else "—")
            )
            if self.result and angle is not None:
                candidates = [r for r in self.result[0] if abs(angle - r[0]) < 1.0e-5]
                if candidates:
                    lines.append(
                        f"I Σ {candidates[0][2]:.5g} · m Σ {sum(r[3] for r in candidates)}"
                    )
                else:
                    lines.append(t("No calculated peak in range|計算範囲内の反射なし"))
        self.details.setText("\n".join(lines))
        if self.result:
            render(self)

    def adjust_light(self, key, v):
        self.canvas.light[key] = v
        self.canvas.invalidate()

    def configure_styles(self, *args):
        cv = self.canvas
        cv.rules, cv.centers = bonds.configure(self.c, *args)
        self.atom_list.populate(self.c.styles)
        for ctrl in (self.pair_a, self.pair_b):
            prev = ctrl.currentText()
            ctrl.clear()
            ctrl.addItems(sorted({s["element"] for s in self.c.styles.values()}))
            ctrl.setCurrentText(prev)
        self.refresh_pairs()
        self.poly_list.populate(cv.centers)

    def refresh_pairs(self):
        self.bond_list.populate(self.canvas.rules)
        self.bond_list.setVisible(bool(self.canvas.rules))
        self.remove_rule.setEnabled(bool(self.canvas.rules))

    def register_pair(self):
        key = bonds.pair_key(self.pair_a.currentText(), self.pair_b.currentText())
        key = bonds.unique_key(key, self.canvas.rules)
        self.canvas.rules[key] = bonds.new_rule()
        self.refresh_pairs()
        self.rebuild()
        self.bond_list.setCurrentRow(self.bond_list.keys.index(key))
        self.canvas.edit_finished.emit()

    def remove_pair(self):
        if self.bond_list.currentRow() < 0:
            return
        del self.canvas.rules[self.bond_list.selected_key()]
        remaining = {bonds.base_pair(k) for k in self.canvas.rules}
        self.manual = {
            pair: value for pair, value in self.manual.items() if self.pair_keys(pair) & remaining
        }
        self.refresh_pairs()
        self.rebuild()
        self.canvas.edit_finished.emit()

    def pair_keys(self, pair):
        a, b = (
            [
                self.c.styles[k]["element"]
                for k, occ, _ in self.c.parts[self.c.indices[i]]
                if occ > 0
            ]
            for i in pair
        )
        return {bonds.pair_key(x, y) for x in a for y in b}

    def draw_mode(self, i):
        self.canvas.mode = i
        if i == 1 and not self.canvas.picks and len(self.c.xyz):
            self.canvas.picks = [int(np.argmin(np.linalg.norm(self.c.xyz - self.c.center, axis=1)))]
        if (
            i == 1
            and self.canvas.picks
            and not any(v["visible"] for v in self.canvas.centers.values())
        ):
            k = self.c.parts[self.c.indices[self.canvas.picks[0]]][0][0]
            self.canvas.centers[k]["visible"] = True
            self.poly_list.rows[k][-1]()
        self.rebuild()

    def pair(self, v):
        if len(self.canvas.picks) != 2:
            self.selection.setText(t("Select two atoms|原子を2個選択してください"))
            return
        pair = tuple(sorted(self.canvas.picks))
        keys = self.pair_keys(pair)
        if v and keys and not keys & {bonds.base_pair(k) for k in self.canvas.rules}:
            rule = bonds.new_rule()
            rule["ranges"] = []
            self.canvas.rules[sorted(keys)[0]] = rule
            self.refresh_pairs()
        self.manual[pair] = v
        self.rebuild()

    def rebuild(self, *_):
        cv = self.canvas
        cv.edges = []
        self.update_faces()
        if len(self.c.xyz) and cv.mode != 2:
            try:
                cv.edges = bonds.edges(self.c, cv.rules, self.manual)
            except ValueError as exc:
                self.selection.setText(str(exc))

    def update_faces(self, *_):
        cv = self.canvas
        self.nearest.setEnabled(bool(self.method.currentIndex()))
        cv.faces = []
        self.inspect()
        if any(v["visible"] for v in cv.centers.values()):
            try:
                cv.faces = bonds.faces(
                    self.c,
                    cv.rules,
                    cv.centers,
                    self.manual,
                    int(self.nearest.value()) if self.method.currentIndex() else 0,
                )
            except ValueError as exc:
                self.coord.setText(str(exc))
        cv.invalidate()

    def refresh(self):
        c = self.c
        self.summary.setText(f"{c.formula}\n{c.group} · {self.name}")
        self.info.setText(
            "a, b, c  (Å)\n"
            + "   ".join(f"{v:.5g}" for v in c.cell.abc)
            + "\nα, β, γ  (°)\n"
            + "   ".join(f"{v:.5g}" for v in c.cell.angles)
            + f"\nV = {c.cell.volume:.6g} Å³"
        )
        self.clear()

    def reset_view(self):
        self.rotation.setCurrentIndex(0)
        self.canvas.reset()
        self.lab.rec.reset()
        if self.lab.mode.currentIndex() == 3:
            self.lab.other.reset()

    def flag(self, key, value):
        setattr(self.canvas, key, value)
        if key == "sectors":
            for controls in self.atom_list.rows.values():
                controls[-1]()
        self.canvas.invalidate()

    def look(self):
        try:
            self.lab.orient(numbers(self.direction))
        except ValueError:
            self.selection.setText("Invalid [uvw]")

    def crop(self):
        self.bounds_timer.stop()
        self.bounds_error.hide()
        try:
            bounds = [numbers(self.lo), numbers(self.hi)]
            if all(len(v) == 3 for v in bounds) and np.array_equal(bounds, self.c.bounds):
                return
            keys = [self.lab.atoms.key(i) for i in self.canvas.picks]
            self.c.crop(*bounds)
        except ValueError as e:
            self.bounds_error.setText(
                str(e)
                if "Reduce supercell" in str(e)
                else t(
                    "Enter three numbers per field, min < max.|各欄に3つの数値を入力し、下限を上限より小さくしてください。"
                )
            )
            self.bounds_error.show()
            return
        from .model import polygon

        self.canvas.planes = {
            h: (polygon(self.c, h), color) for h, (_, color) in self.canvas.planes.items()
        }
        from .local_analysis import resolve

        self.refresh()
        self.canvas.isolated = None
        self.canvas.picks = [i for k in keys if (i := resolve(self.c, self.uid, k)) is not None]
        self.canvas.changed.emit()
        self.manual.clear()
        self.rebuild()

    def clear(self):
        self.canvas.picks = []
        self.canvas.changed.emit()
        self.canvas.invalidate()

    def inspect(self):
        cv = self.canvas
        ids = cv.picks
        c = self.c
        if hasattr(self, "coord"):
            self.coord.setText(
                t(
                    "Select one atom to inspect its neighbours.|原子を1個選択して配位環境を確認します。"
                )
            )
        if not ids:
            self.selection.setText(self.info.text())
            return
        lines = []
        for i in ids:
            lines.extend(
                f"{k}   occ {occ:g}   Wyckoff {wy}" for k, occ, wy in c.parts[c.indices[i]]
            )
            lines.append("  ".join(f"{v:.5g}" for v in c.frac[i]))
        if len(ids) > 1:
            lines.append(
                measure(c.xyz[ids]) if not hasattr(self, "lab") else self.lab.atoms.readout(ids)
            )
        self.selection.setText("\n".join(lines))
        if self.diffraction_header.isChecked() and self.review.currentIndex() < 2:
            self.review.setCurrentIndex(1)
        if len(ids) != 1:
            return
        i = ids[0]
        n = int(self.nearest.value()) if self.method.currentIndex() else 0
        try:
            near = bonds.neighbors(c, i, cv.rules, self.manual, n)
        except ValueError as e:
            self.coord.setText(str(e))
            return
        desc = (f"N = {n}" if n else t("Pair ranges|ペア別範囲")) + (
            " + manual" if self.manual else ""
        )
        summary = [desc + f" · CN {len(near)}"]
        if near:
            dist = np.array([q[0] for q in near])
            coords = np.array([q[2] for q in near]) @ c.matrix
            _, vol = polyhedron(coords)
            summary.extend(
                [f"⟨d⟩ = {dist.mean():.5g} Å", f"D = {np.mean(abs(dist / dist.mean() - 1)):.5g}"]
            )
            if vol is not None:
                summary.append(f"V = {vol:.5g} Å³")
            summary.extend(f"{c.parts[j][0][0]}   {d:.5g} Å" for d, j, _ in near[:32])
            if 2 <= len(coords) <= 12:
                summary.append(
                    "∠  "
                    + ", ".join(
                        measure([x, c.xyz[i], y]) for k, x in enumerate(coords) for y in coords[:k]
                    )
                )
        self.coord.setText("\n".join(summary))


class Viewer(QMainWindow):
    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle("Crystal Structure Viewer")
        self.resize(1320, 850)
        host = QWidget()
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        self.setCentralWidget(host)
        self.split = WorkspaceSplitter(Qt.Orientation.Horizontal)
        self.left = QWidget()
        self.pages = QStackedWidget()
        self.pages.setMinimumWidth(470)
        self.settings = QStackedWidget()
        self.settings.setMinimumWidth(264)
        for widget in (self.left, self.pages, self.settings):
            self.split.addWidget(widget)
        install_workspace(layout, self.split, "crystal_viewer", canvas_controls=False)
        self.split.focus_action.setIcon(interface_icon("focus"))
        self.split.focus_action.toggled.connect(self.focus_changed)
        self.build_actions()
        self.build_datasets()
        self.pages.currentChanged.connect(self.activate)
        self.activate(-1)
        self.session = Session(self)
        self.setAcceptDrops(True)
        from materials_data_studio.tools.graph_file_drop import install_file_drops

        self.file_drop_filter = install_file_drops(self)

    def build_actions(self):
        self.menuBar().setNativeMenuBar(False)
        files = self.menuBar().addMenu(t("File|ファイル"))
        edit = self.menuBar().addMenu(t("Edit|編集"))
        view = self.menuBar().addMenu(t("View|表示"))

        def command(menu, icon, title, shortcut, fn):
            action = menu.addAction(toolbar_icon(icon, current_theme()), t(title), fn)
            action.setShortcut(shortcut)
            return action

        self.new_session_action = command(
            files, "new", "New session|新規セッション", "Ctrl+N", lambda: self.session.new()
        )
        self.open_session_action = command(
            files, "open", "Open session…|セッションを開く…", "Ctrl+O", lambda: self.session.open()
        )
        self.save_session_action = command(
            files, "save", "Save session|セッションを保存", "Ctrl+S", lambda: self.session.save()
        )
        self.save_as_action = command(
            files,
            "save",
            "Save session as…|名前を付けて保存…",
            "Ctrl+Shift+S",
            lambda: self.session.save(save_as=True),
        )
        self.undo_action = command(
            edit, "undo", "Undo|元に戻す", "Ctrl+Z", lambda: self.session.step()
        )
        self.redo_action = command(
            edit, "redo", "Redo|やり直す", "Ctrl+Y", lambda: self.session.step(True)
        )
        self.redo_action.setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        files.addSeparator()
        self.open_action = files.addAction(
            toolbar_icon("open", current_theme()), t("Open CIF…|CIFを開く…"), self.open_files
        )
        self.open_action.setShortcut("Ctrl+I")
        self.close_action = files.addAction(t("Close dataset|データを閉じる"), self.close_current)
        self.close_action.setShortcut("Ctrl+W")
        files.addSeparator()
        self.export_action = files.addAction(
            toolbar_icon("export_figure", current_theme()),
            t("Export figure…|図を書き出し…"),
            self.export,
        )
        self.copy_action = files.addAction(
            interface_icon("duplicate"), t("Copy figure|図をコピー"), self.copy
        )
        self.transparent = files.addAction(t("Transparent clipboard|コピー時に背景を透明にする"))
        self.transparent.setCheckable(True)
        self.transfer_action = files.addAction(
            toolbar_icon("edit_graph", current_theme()),
            t("Send to Graph Editor|Graph Editorへ送信"),
            self.transfer,
        )
        self.reset_action = view.addAction(
            interface_icon("range_xy"), t("Reset view|視点リセット"), self.reset_view
        )
        view.addActions(self.split.view_actions)
        view.addAction(
            t("Full screen|全画面"),
            lambda: self.showNormal() if self.isFullScreen() else self.showFullScreen(),
        ).setShortcut("F11")
        self.edit_cif_action = edit.addAction(t("Edit CIF…|CIFを編集…"), self.edit_current)
        self.edit_cif_action.setShortcut("Ctrl+K")
        self.focus_atom_action = view.addAction(
            t("Focus on atom|原子にフォーカス"), self.focus_atom
        )
        self.focus_atom_action.setShortcut("F")
        self.deselect_action = edit.addAction(
            t("Clear atom selection|原子の選択解除"), self.deselect
        )
        self.deselect_action.setShortcut("Esc")
        # Actions are shared by multiple pages and must outlive individual menus.
        help_menu = self.menuBar().addMenu(t("Help|ヘルプ"))
        self.manual_dialogs = {}
        for lang, caption in [
            ("en", "Crystal Structure Viewer Manual (English)"),
            ("ja", "Crystal Structure Viewer マニュアル (日本語)"),
        ]:
            help_menu.addAction(caption, lambda checked=False, code=lang: self.show_manual(code))
        self._menus = (files, edit, view, help_menu)
        for menu in self._menus:
            for action in menu.actions():
                if action.parent() is menu and not action.isSeparator():
                    action.setParent(self)
        self.bar = self.addToolBar("Quick Actions")
        self.bar.setObjectName("QuickActionsToolbar")
        self.bar.setMovable(False)
        self.bar.setFloatable(False)
        self.bar.setIconSize(QSize(15, 15))
        self.bar.addWidget(panel_button(self.split.panel_actions[0]))
        self.bar.addAction(self.new_session_action)
        self.bar.addAction(self.open_session_action)
        self.bar.addAction(self.save_session_action)
        self.bar.addAction(self.undo_action)
        self.bar.addAction(self.redo_action)
        self.bar.addSeparator()
        self.bar.addWidget(action_button(self.transfer_action))
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.bar.addWidget(spacer)
        self.bar.addWidget(panel_button(self.split.panel_actions[1]))

    analysis_host = None
    managed_workspace = False

    def detach_analysis(self):
        host = self.analysis_host
        self.analysis_host = None
        if host is not None and getattr(host, "crystal_viewer", None) is self:
            del host.crystal_viewer

    def confirm_update_shutdown(self):
        return self.session.confirm()

    def closeEvent(self, event):
        if self.managed_workspace:
            if not getattr(self, "_update_shutdown_approved", False) and not self.session.confirm():
                event.ignore()
                return
            self.detach_analysis()
        super().closeEvent(event)

    def build_datasets(self):
        layout = QVBoxLayout(self.left)
        layout.setContentsMargins(8, 8, 8, 8)
        self.datasets = QListWidget()
        self.datasets.setProperty("sidebarNavigation", True)
        self.datasets.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.datasets.setAccessibleName(t("Datasets|データセット"))
        self.datasets.setItemDelegate(DatasetRowDelegate(self.datasets))
        self.search = QLineEdit()
        self.search.setPlaceholderText(t("Filter datasets…|データセットを検索…"))
        self.search.setClearButtonEnabled(True)
        self.density = dataset_density(self.left)
        self.tools = dataset_toolbar(self.density, None, self.move_current, self.search)
        self.add_button = btn("Import CIF|CIFを追加", self.open_files)
        install_dataset_import(self.tools, self.add_button)
        layout.addWidget(self.tools)
        layout.addWidget(self.search)
        layout.addWidget(self.datasets, 1)
        self.count_label = label("")
        self.remove_button = icon_action(
            t("Close dataset|データを閉じる"), "remove", self.close_current
        )
        layout.addWidget(row(self.count_label, self.remove_button))
        self.datasets.currentRowChanged.connect(self.select_row)
        self.datasets.itemDoubleClicked.connect(
            lambda item: self.edit_structure(self.page(self.datasets.row(item)))
        )
        self.density.currentIndexChanged.connect(self.refresh_rows)
        self.search.textChanged.connect(self.refresh_rows)
        self.datasets.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        self.datasets.addAction(self.edit_cif_action)
        self.datasets.addAction(self.close_action)

    def edit_current(self):
        i = self.pages.currentIndex()
        if i >= 0:
            self.edit_structure(self.page(i))

    def focus_atom(self):
        if self.pages.count():
            self.page(self.pages.currentIndex()).lab.atoms.focus()

    def deselect(self):
        i = self.pages.currentIndex()
        if i >= 0:
            p = self.page(i)
            p.lab.other.picks.clear()
            p.lab.other.update()
            p.lab.highlights.clear()
            p.lab.atoms.escape()
            p.clear()

    def select_row(self, index):
        if index >= 0:
            self.pages.setCurrentIndex(index)

    def refresh_rows(self, *_):
        query = self.search.text().strip().casefold()
        for i in range(self.datasets.count()):
            item = self.datasets.item(i)
            assert item is not None
            p = self.page(i)
            description = f"{p.c.formula} · {p.c.group}"
            item.setToolTip(p.name + "\n" + description)
            item.setData(
                DATASET_SUBTITLE, (p.c.formula, p.c.group) if self.density.currentIndex() else None
            )
            item.setHidden(query not in item.toolTip().casefold())
        self.count_label.setText(str(self.datasets.count()) + t(" datasets| 件"))

    def activate(self, index):
        from shiboken6 import isValid

        if not isValid(self) or not isValid(self.pages):
            return
        for action in (
            self.edit_cif_action,
            self.deselect_action,
            self.reset_action,
            self.close_action,
            self.export_action,
            self.copy_action,
            self.transfer_action,
            self.remove_button,
        ):
            if isValid(action):
                action.setEnabled(index >= 0)
        if index >= 0:
            self.settings.setCurrentIndex(index)
            self.page(index).lab.refresh_targets()
            if self.page(index).lab.mode.currentIndex() in (3, 4, 5):
                self.page(index).lab.debounce.start(120)
            with QSignalBlocker(self.datasets):
                self.datasets.setCurrentRow(index)
            self.focus_changed(self.split.focus_action.isChecked())
        self.refresh_rows()
        self.dataset_status(index)

    def focus_changed(self, checked):
        if checked and self.pages.count():
            self.page(self.pages.currentIndex()).diffraction_header.setChecked(False)

    def reset_view(self):
        if self.pages.count():
            self.page(self.pages.currentIndex()).reset_view()

    def move_current(self, direction):
        i = self.datasets.currentRow()
        j = i + direction
        if i < 0 or j < 0 or j >= self.pages.count():
            return
        self.session.checkpoint()
        p = self.page(i)
        with QSignalBlocker(self.datasets), QSignalBlocker(self.pages):
            item = self.datasets.takeItem(i)
            assert item is not None
            self.datasets.insertItem(j, item)
            for stack, widget in [(self.pages, p), (self.settings, p.right)]:
                stack.removeWidget(widget)
                stack.insertWidget(j, widget)
                stack.setCurrentWidget(widget)
        self.activate(j)
        self.session.checkpoint()

    def close_current(self):
        i = self.pages.currentIndex()
        if i < 0:
            return
        self.session.checkpoint()
        p = self.page(i)
        with QSignalBlocker(self.datasets), QSignalBlocker(self.pages):
            self.datasets.takeItem(i)
            self.settings.removeWidget(p.right)
            self.pages.removeWidget(p)
        self.dispose_page(p)
        self.activate(self.pages.currentIndex())
        self.session.checkpoint()

    def dispose_page(self, p):
        p.timer.stop()
        p.lab.waves.timer.stop()
        p.lab.timer.stop()
        p.lab.slide.stop()
        p.lab.debounce.stop()
        for key in list(p.lab.pending):
            p.lab.cancel(key)
        p.bounds_timer.stop()
        if p.future:
            p.future.cancel()
        p.right.deleteLater()
        p.deleteLater()

    def dataset_status(self, index):
        if index < 0:
            self.statusBar().showMessage(
                t("Open a CIF to inspect its average structure.|CIFを開いて平均構造を確認します。")
            )
            return
        page = self.page(index)
        self.statusBar().showMessage(
            t("Average structure|平均構造")
            + " · "
            + page.name
            + " · "
            + f"λ {page.wave:g} Å · "
            + (
                t("Stick|スティック")
                if page.lab.style.currentIndex()
                else f"Gaussian FWHM {page.lab.width.value():g}°"
            )
        )

    def page(self, i) -> Page:
        widget = self.pages.widget(i)
        assert isinstance(widget, Page)
        return widget

    def edit_structure(self, page):
        from ..cif_backend import CifDocument
        from ..cif_editor import CifEditorDialog
        from .links import owner

        parent = self.analysis_host or self.parentWidget()
        if isinstance(parent, CifEditorDialog):
            parent.raise_()
            return
        if page.key and not page.key.startswith("sequence:") and parent:
            from ..widget import XrdWidget

            for xrd in owner(parent).findChildren(XrdWidget):
                tree = xrd.dataset_list
                item = tree._items.get(page.key)
                if item is not None:
                    ds = tree._dataset(item)
                    if ds and ds.metadata.get("is_simulated_phase"):
                        tree.list_widget.setCurrentItem(item)
                        if tree.current_dataset() is ds:
                            xrd._edit_selected_cif()
                            return
        try:
            doc = CifDocument(page.source_path, page.original_text, page.c.text)
            dialog = CifEditorDialog(
                doc, self, simulation_settings={"wavelength_a": page.wave}, viewer_only=True
            )
            try:
                if not dialog.exec():
                    return
                if page.key or hasattr(page, "series"):
                    self.open_text(
                        page.name + t(" (edited)| (編集済み)"),
                        doc.edited_text,
                        wave=dialog.wavelength.value(),
                        observed=page.observed,
                    )
                else:
                    page.replace_text(doc.edited_text, dialog.wavelength.value())
                    self.refresh_rows()
            finally:
                dialog.deleteLater()
        except Exception as exc:
            QMessageBox.warning(self, "CIF Editor", str(exc))

    def open_files(self):
        names, _ = QFileDialog.getOpenFileNames(
            self, t("Open CIF|CIFを開く"), "", "CIF (*.cif *.CIF)"
        )
        self.import_files([Path(name) for name in names])

    def import_files(self, paths):
        for path in paths:
            try:
                self.open_text(path.name, load_cif(path).edited_text).source_path = path
            except Exception as e:
                QMessageBox.warning(self, "CIF", str(e))

    def drop_paths(self, event):
        return [
            Path(u.toLocalFile())
            for u in event.mimeData().urls()
            if u.isLocalFile() and Path(u.toLocalFile()).suffix.lower() == ".cif"
        ]

    def dragEnterEvent(self, event):
        if self.acceptDrops() and self.drop_paths(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        paths = self.drop_paths(event)
        if paths:
            event.acceptProposedAction()
            self.file_drop_filter.enqueue(paths)
        else:
            event.ignore()

    def _import_dropped_paths(self, paths):
        self.import_files(paths)

    def open_text(self, name, text, **kwargs):
        from .ms_cif import extract

        text, modulated = extract(text)
        for i in range(self.pages.count()):
            p = self.page(i)
            if p.name == name and p.c.text == text and not kwargs and not modulated:
                self.search.clear()
                self.pages.setCurrentIndex(i)
                return p
        p = Page(self, name, text, **kwargs)
        if modulated:
            w = p.lab.waves
            w.wave.setText(modulated[0])
            w.raw.setText(modulated[1])
            w.display.setCurrentIndex(1)
            p.right.setCurrentIndex(5)
            p.lab.changed()
        self.session.checkpoint()
        self.search.clear()
        self.attach_page(p)
        self.pages.setCurrentWidget(p)
        self.refresh_rows()
        self.session.checkpoint()
        return p

    def attach_page(self, p):
        self.settings.addWidget(p.right)
        with QSignalBlocker(self.datasets):
            self.datasets.addItem(QListWidgetItem(interface_icon("cell"), p.name))
        self.pages.addWidget(p)
        p.lab.refresh_targets()
        if not getattr(p, "history_bound", False):
            p.canvas.edited.connect(self.session.changed)
            p.canvas.edit_finished.connect(self.session.checkpoint)
            p.history_bound = True
            for area in (p, p.right):
                for child in [area, *area.findChildren(QWidget)]:
                    if child.acceptDrops() or child is area:
                        child.setAcceptDrops(True)
                        child.installEventFilter(self.file_drop_filter)

    def show_manual(self, language="en"):
        from materials_data_studio.ui.manual import UserManualDialog, resolve_crystal_manual_path

        dialog = self.manual_dialogs.get(language)
        if dialog is None:
            try:
                dialog = UserManualDialog(resolve_crystal_manual_path(language), self)
            except (OSError, UnicodeError) as exc:
                QMessageBox.warning(self, "Crystal Structure Viewer", str(exc))
                return
            self.manual_dialogs[language] = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def figure_canvas(self):
        page = self.page(self.pages.currentIndex())
        mode = page.lab.mode.currentIndex()
        if mode in (1, 6):
            return page.lab.rec
        if mode == 8:
            return page.lab.saed.screen
        if mode in (2, 7, 9) or (mode == 3 and not page.lab.other.isHidden()):
            return page.lab.dual
        return page.canvas

    def export(self):
        from .output import export_dialog, save

        if not self.pages.count():
            return
        canvas = self.figure_canvas()
        dialog = export_dialog(self, canvas)
        try:
            if not dialog.exec():
                return
            fmt = dialog.selected_format()
            width, height, dpi, transparent = dialog.image_options()
        finally:
            dialog.deleteLater()
        path, _ = QFileDialog.getSaveFileName(
            self, t("Export|出力"), "", f"{fmt.upper()} (*.{fmt})"
        )
        if path:
            try:
                if not path.lower().endswith("." + fmt):
                    path += "." + fmt
                save(canvas, path, transparent, cm=(width, height), dpi=dpi)
            except Exception as e:
                QMessageBox.warning(self, "Export", str(e))

    def copy(self):
        from PySide6.QtWidgets import QApplication

        from .output import image

        if self.pages.count():
            QApplication.clipboard().setImage(
                image(self.figure_canvas(), self.transparent.isChecked())
            )

    def transfer(self):
        from .links import owner
        from .output import graph

        if not self.pages.count():
            return
        try:
            from materials_data_studio.ui.plot_transfer_dialog import send_plot_document

            doc = graph(self.page(self.pages.currentIndex()).canvas)
            host = owner(self)
            if hasattr(host, "send_plot_document"):
                host.send_plot_document(doc)
            else:
                send_plot_document(self, doc)
        except Exception as e:
            QMessageBox.warning(self, "Graph Editor", str(e))

    def snapshot(self):
        return [self.page(i).state() for i in range(self.pages.count())]

    def restore_pages(self, items):
        for d in items:
            try:
                page = self.open_text(d["name"], d["text"], wave=float(d["wave"]))
                page.restore(d)
            except Exception as e:
                self.statusBar().showMessage(str(e))
