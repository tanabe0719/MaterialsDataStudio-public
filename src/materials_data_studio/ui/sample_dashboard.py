"""Non-modal, session-backed Materials Analysis sample browser."""

from __future__ import annotations

import copy
import csv
import math
from pathlib import Path
from typing import Any
from uuid import uuid4

import numpy as np
from PySide6 import QtWidgets as W
from PySide6.QtCore import QSignalBlocker, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices

from materials_data_studio.core import sample_dashboard as model
from materials_data_studio.core.exceptions import MaterialsDataStudioError
from materials_data_studio.core.models import ModuleType, PlotStyle
from materials_data_studio.core.settings import create_settings
from materials_data_studio.plotting.plot_spec import CurveSpec, PlotSpec
from materials_data_studio.plotting.pyqtgraph_backend import create_plot_widget, render_plot
from materials_data_studio.ui.typography import result_cell

ROLE = Qt.ItemDataRole.UserRole
COLORS = ("#3575d8", "#009985", "#df8130", "#9764c8", "#cd4066", "#608a36")
JA: dict[str, str] = dict(
    zip(
        model.FIELDS
        + model.STEPS
        + (
            "parameter",
            "value",
            "unit",
            "standard_error",
            "origin",
            "conditions",
            "dataset",
            "status",
            "ref",
        ),
        [
            "試料ID",
            "名前",
            "化学式",
            "仕込み組成",
            "実測組成",
            "モル質量(g/mol)",
            "形状",
            "重量(mg)",
            "幅(mm)",
            "厚さ(mm)",
            "端子間距離(mm)",
            "密度(g/cm³)",
            "結晶方位",
            "測定方向",
            "作成日",
            "タグ",
            "バッチ",
            "系列",
            "親試料",
            "メモ",
            "方法",
            "原料",
            "温度(K)",
            "時間(h)",
            "雰囲気",
            "圧力(MPa)",
            "熱処理",
            "物性値",
            "値",
            "単位",
            "標準誤差",
            "由来",
            "条件",
            "データ",
            "状態",
            "参照",
        ],
        strict=True,
    )
)
PROP = (
    "parameter",
    "value",
    "standard_error",
    "unit",
    "origin",
    "conditions",
    "method",
    "dataset",
    "status",
)


def t(text: str) -> str:
    parts = text.split("|")
    return (
        str(JA.get(text, parts[-1]))
        if create_settings().value("appearance/language", "en") == "ja"
        else parts[0].replace("_", " ")
    )


def combo(items):
    box = W.QComboBox()
    for item in items:
        box.addItem(t(item), item)
    box.setSizeAdjustPolicy(W.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(6)
    return box


def table():
    w = W.QTableWidget()
    w.setEditTriggers(W.QAbstractItemView.EditTrigger.NoEditTriggers)
    w.setSelectionBehavior(W.QAbstractItemView.SelectionBehavior.SelectRows)
    w.setSelectionMode(W.QAbstractItemView.SelectionMode.SingleSelection)
    w.horizontalHeader().setStretchLastSection(True)
    return w


def fill(w, headers, rows):
    w.clear()
    w.setColumnCount(len(headers))
    w.setHorizontalHeaderLabels([t(k) for k in headers])
    w.setRowCount(len(rows))
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            item = W.QTableWidgetItem("" if value is None else str(value))
            result_cell(item)
            w.setItem(i, j, item)
    w.resizeColumnsToContents()
    for j in range(len(headers)):
        w.setColumnWidth(j, min(w.columnWidth(j), 300))


def form(parent, title, keys, values, options=None):
    dlg = W.QDialog(parent)
    dlg.setWindowTitle(t(title))
    layout = W.QVBoxLayout(dlg)
    area = W.QScrollArea()
    area.setWidgetResizable(True)
    body = W.QWidget()
    f = W.QFormLayout(body)
    controls = {}
    for k in keys:
        val = str(values.get(k, ""))
        if options and k in options:
            field = W.QComboBox()
            field.addItems(options[k])
            field.setCurrentText(val)
        else:
            field = W.QLineEdit(val)
        f.addRow(t(k), field)
        controls[k] = field
    area.setWidget(body)
    layout.addWidget(area)
    buttons = W.QDialogButtonBox(
        W.QDialogButtonBox.StandardButton.Ok | W.QDialogButtonBox.StandardButton.Cancel
    )
    buttons.accepted.connect(dlg.accept)
    buttons.rejected.connect(dlg.reject)
    layout.addWidget(buttons)
    dlg.resize(470, min(640, 130 + len(keys) * 45))
    if dlg.exec():
        return {
            k: (v.currentText() if isinstance(v, W.QComboBox) else v.text().strip())
            for k, v in controls.items()
        }
    return None


class SampleTree(W.QTreeWidget):
    def dragEnterEvent(self, event):
        if hasattr(event.source(), "parentWidget") and hasattr(
            event.source().parentWidget(), "selected_datasets"
        ):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()

    def dragMoveEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        if item and item.data(0, ROLE):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        if item and item.data(0, ROLE):
            host: Any = self.window()
            host.from_tree(event.source().parentWidget(), item.data(0, ROLE))
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()


class Dashboard(W.QDialog):
    def __init__(self, owner):
        super().__init__(owner, Qt.WindowType.Window)
        self.owner = owner
        self.cache = {}
        self.version = None
        self.setProperty("sidebarPanel", True)
        self.setWindowTitle(t("Sample Dashboard|試料ダッシュボード"))
        self.resize(1150, 730)
        self.settings = create_settings()
        outer = W.QVBoxLayout(self)
        from .workspace_layout import PanelSplitter
        self.split = PanelSplitter()
        outer.addWidget(self.split)
        left = W.QWidget()
        side = W.QVBoxLayout(left)
        self.search = W.QLineEdit()
        self.search.setPlaceholderText(t("Search samples, tags…|試料・タグ検索…"))
        side.addWidget(self.search)
        self.group = combo(["ID", "batch", "series", "parent", "tags", "date"])
        self.filter = combo(["All|すべて", "Linked|測定あり", "Unlinked|測定なし"])
        self.order = combo(["A → Z", "Z → A"])
        self.order.setToolTip(t("Sort by sample ID|試料IDで並べ替え"))
        self.group.setToolTip(t("Group by|グループ表示"))
        self.row(side, self.group, self.filter)
        self.row(side, self.order, ("Refresh|更新", self.refresh))
        self.tree = SampleTree()
        self.tree.setMinimumWidth(130)
        left.setMaximumWidth(340)
        self.tree.setHeaderHidden(True)
        self.tree.setSelectionMode(W.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setAcceptDrops(True)
        self.tree.setDragDropMode(W.QAbstractItemView.DragDropMode.DropOnly)
        side.addWidget(self.tree)
        self.row(
            side,
            ("+", lambda: self.edit("new")),
            ("Edit|編集", lambda: self.edit("edit")),
            ("Copy|複製", lambda: self.edit("copy")),
            ("−", self.remove),
        )
        self.row(
            side, ("Import CSV|CSV読込", self.import_csv), ("Export CSV|CSV保存", self.export_csv)
        )
        self.split.addWidget(left)
        right = W.QWidget()
        self.split.addWidget(right)
        main = W.QVBoxLayout(right)
        self.info = W.QLabel()
        self.info.setProperty("textRole", "sectionTitle")
        self.info.setTextFormat(Qt.TextFormat.PlainText)
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        main.addWidget(self.info)
        self.tabs = W.QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.setSizePolicy(W.QSizePolicy.Policy.Ignored, W.QSizePolicy.Policy.Expanding)
        main.addWidget(self.tabs)
        self.tabs.setProperty("flatTabs", True)
        overview = self.page("Overview|概要")
        self.summary = W.QLabel()
        self.summary.setProperty("textRole", "status")
        self.summary.setWordWrap(True)
        self.summary.setMaximumHeight(100)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        overview.addWidget(self.summary)
        self.columns = combo(["1", "2", "3"])
        self.columns.setCurrentIndex(int(str(self.settings.value("dashboard/layout", 1))))
        self.row(
            overview,
            self.columns,
            ("Representative plots|代表グラフ", self.pick),
            ("Automatic|自動", self.auto),
            ("Files|添付ファイル", self.files),
        )
        scroll = W.QScrollArea()
        scroll.setWidgetResizable(True)
        host = W.QWidget()
        scroll.setFrameShape(W.QFrame.Shape.NoFrame)
        self.grid = W.QGridLayout(host)
        scroll.setWidget(host)
        overview.addWidget(scroll)
        measurements = self.page("Measurements|測定")
        self.row(
            measurements,
            ("Link / move…|登録・移動…", self.link_dialog),
            ("Unlink|解除", self.unlink),
            ("Suggest|候補", self.suggest),
            ("Apply fields…|項目反映…", self.apply_fields),
        )
        self.data = W.QTreeWidget()
        self.data.setHeaderLabels([t(k) for k in ("dataset", "conditions", "method", "status")])
        self.data.setSelectionMode(W.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.data.itemDoubleClicked.connect(lambda *_: self.safe(self.jump))
        measurements.addWidget(self.data)
        structure = self.page("Structure|構造")
        self.row(
            structure,
            ("Peak Fitting|ピークフィット", self.open_fit),
            ("Sequential Le Bail|逐次解析", self.open_sequence),
            ("Diffraction map|回折マップ", self.show_map),
        )
        self.structure = table()
        structure.addWidget(self.structure)
        props = self.page("Properties|物性")
        self.row(
            props,
            ("+", lambda: self.property_dialog(False)),
            ("Edit|編集", lambda: self.property_dialog(True)),
            ("−", self.remove_property),
            ("★", self.choose),
        )
        self.row(
            props,
            ("Convert|換算", self.convert),
            ("±", lambda: self.copy_value(False)),
            ("1.23(4)", lambda: self.copy_value(True)),
            ("CSV ↓", self.export_props),
        )
        self.props = table()
        props.addWidget(self.props)
        synthesis = self.page("Synthesis|合成")
        self.row(
            synthesis,
            ("+", lambda: self.step("new")),
            ("Edit|編集", lambda: self.step("edit")),
            ("Copy|複製", lambda: self.step("copy")),
            ("−", lambda: self.step("delete")),
        )
        self.row(
            synthesis,
            ("↑", lambda: self.move_step(-1)),
            ("↓", lambda: self.move_step(1)),
            ("Inherit|親から継承", self.inherit),
        )
        self.steps = table()
        synthesis.addWidget(self.steps)
        self.log = table()
        self.page("History|履歴").addWidget(self.log)
        compare = self.page("Compare Samples|試料比較")
        self.x_axis, self.y_axis, self.overlay = combo([]), combo([]), combo([])
        self.norm = W.QCheckBox(t("Normalize|規格化"))
        self.stack = W.QCheckBox(t("Stack|積上げ"))
        self.x_axis.setToolTip(t("Horizontal axis|横軸"))
        self.y_axis.setToolTip(t("Vertical axis|縦軸"))
        self.row(compare, self.x_axis, self.y_axis, self.norm, ("Plot|作図", self.scatter))
        self.row(compare, self.overlay, self.stack, ("Overlay|重ねる", self.overlay_curves))
        self.compare = table()
        compare.addWidget(self.compare)
        self.chart = create_plot_widget()
        compare.addWidget(self.chart, 2)
        self.row(compare, ("Graph Editor", self.transfer), ("CSV ↓", self.export_comparison))
        self.split.setSizes([280, 840])
        self.split.setChildrenCollapsible(False)
        if self.settings.contains("dashboard/split"):
            saved: Any = self.settings.value("dashboard/split")
            self.split.restoreState(saved)
        self.tabs.setCurrentIndex(int(str(self.settings.value("dashboard/tab", 0))))
        self.search.textChanged.connect(lambda: self.refresh())
        for box in (self.group, self.order, self.filter):
            box.currentIndexChanged.connect(lambda: self.refresh())
        self.tree.itemSelectionChanged.connect(self.refresh_page)
        self.tree.itemDoubleClicked.connect(lambda *_: self.safe(lambda: self.edit("edit")))
        self.tabs.currentChanged.connect(self.refresh_page)
        self.columns.currentIndexChanged.connect(self.refresh_page)
        self.pending = QTimer(self)
        self.pending.setSingleShot(True)
        self.pending.timeout.connect(self.refresh)
        self.owner.undo_stack.indexChanged.connect(
            lambda *_: self.pending.start(160) if self.isVisible() else None
        )

    @property
    def state(self):
        return self.owner.state

    @property
    def items(self):
        return model.registry(self.state)

    @property
    def sample(self):
        return self.items[self.key]

    def page(self, name):
        w = W.QWidget()
        self.tabs.addTab(w, t(name))
        return W.QVBoxLayout(w)

    def row(self, layout, *entries):
        row = W.QHBoxLayout()
        for entry in entries:
            if isinstance(entry, tuple):
                name, callback = entry
                button = W.QPushButton(t(name))
                button.setAutoDefault(False)
                button.clicked.connect(lambda _, fn=callback: self.safe(fn))
                row.addWidget(button)
            else:
                row.addWidget(entry, 1)
        layout.addLayout(row)

    def safe(self, callback):
        try:
            callback()
        except (
            MaterialsDataStudioError,
            ValueError,
            KeyError,
            IndexError,
            OSError,
            RuntimeError,
            ArithmeticError,
            csv.Error,
        ) as exc:
            W.QMessageBox.warning(self, self.windowTitle(), str(exc))

    def confirm(self, text):
        box = W.QMessageBox(self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(text)
        box.setStandardButtons(
            W.QMessageBox.StandardButton.Ok | W.QMessageBox.StandardButton.Cancel
        )
        box.setDefaultButton(W.QMessageBox.StandardButton.Cancel)
        return box.exec() == W.QMessageBox.StandardButton.Ok

    def closeEvent(self, event):
        self.cache.clear()
        self.settings.setValue("dashboard/split", self.split.saveState())
        self.settings.setValue("dashboard/layout", self.columns.currentIndex())
        self.settings.setValue("dashboard/tab", self.tabs.currentIndex())
        super().closeEvent(event)

    def change(self, fn):
        self.owner.undo_history.checkpoint(force=True)
        focus = fn()
        self.state.modified = True
        self.owner.undo_history.checkpoint(force=True)
        if isinstance(focus, str):
            self.search.clear()
            self.filter.setCurrentIndex(0)
        self.refresh(focus if isinstance(focus, str) else None)

    def refresh(self, focus=None):
        self.pending.stop()
        selected = {focus} if focus else {i.data(0, ROLE) for i in self.tree.selectedItems()}
        self.tree.blockSignals(True)
        self.tree.clear()
        groups = {}
        lookup = {}
        linked = {d.metadata.get("sample_id") for d in self.state.datasets}
        for key in sorted(self.items, key=str.casefold, reverse=bool(self.order.currentIndex())):
            s = self.items[key]
            if self.filter.currentIndex() and (key in linked) != (self.filter.currentIndex() == 1):
                continue
            if (
                self.search.text().casefold()
                not in " ".join([key, *(str(s.get(k, "")) for k in model.FIELDS)]).casefold()
            ):
                continue
            group = str(s.get(self.group.currentData(), ""))
            if group and group not in groups:
                groups[group] = W.QTreeWidgetItem(self.tree, [group])
                groups[group].setFlags(Qt.ItemFlag.ItemIsEnabled)
            item = W.QTreeWidgetItem(groups.get(group, self.tree), [key + "  " + s.get("name", "")])
            item.setData(0, ROLE, key)
            lookup[key] = item
        if self.group.currentData() == "parent":
            for key, item in lookup.items():
                parent = lookup.get(self.items[key].get("parent"))
                if parent and parent is not item and item.parent():
                    group = item.parent()
                    group.removeChild(item)
                    parent.addChild(item)
                    if not group.childCount():
                        self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(group))
        self.tree.expandAll()
        keep = [item for k, item in lookup.items() if k in selected] or list(lookup.values())[:1]
        if keep:
            self.tree.setCurrentItem(keep[0])
            for item in keep:
                item.setSelected(True)
        self.tree.blockSignals(False)
        self.refresh_page()

    def refresh_page(self, *_):
        self.safe(self._render)

    def curve(self, d):
        if d.dataset_id not in self.cache:
            if len(self.cache) >= 64:
                self.cache.pop(next(iter(self.cache)))
            self.cache[d.dataset_id] = model.curve(d)
        return self.cache[d.dataset_id]

    def _render(self):
        revision = (id(self.state), self.state.generation, self.state.change_token)
        if revision != self.version:
            self.version = revision
            self.cache.clear()
        self.keys = [
            i.data(0, ROLE) for i in self.tree.selectedItems() if i.data(0, ROLE) in self.items
        ]
        self.key = self.keys[0] if self.keys else ""
        if len(self.keys) > 1 and self.tabs.currentIndex() != 6 and self.sender() is self.tree:
            with QSignalBlocker(self.tabs):
                self.tabs.setCurrentIndex(6)
        self.tabs.setEnabled(bool(self.keys))
        self.info.setText(t("Select or create a sample|試料を選択または作成してください"))
        if not self.key:
            self.setWindowTitle(t("Sample Dashboard|試料ダッシュボード"))
            self.ds = []
            for i in range(self.tabs.count()):
                if page := self.tabs.widget(i):
                    page.hide()
            return
        self.tabs.currentWidget().show()
        s = self.sample
        self.info.setText(
            " · ".join(
                str(v)
                for v in (
                    self.key,
                    s.get("name"),
                    s.get("formula"),
                    s.get("batch"),
                    s.get("series"),
                    s.get("tags"),
                )
                if v
            )
        )
        self.info.setToolTip(s.get("uuid", ""))
        self.setWindowTitle(t("Sample Dashboard|試料ダッシュボード") + " · " + self.key)
        self.ds = model.members(self.state, {self.key})
        index = self.tabs.currentIndex()
        if index == 0:
            self.overview()
        elif index == 1:
            self.measurements()
        elif index == 2:
            self.structures()
        elif index == 3:
            self.values: list[dict[str, Any]] = list(self.property_rows(s, self.ds))
            fill(self.props, PROP, [self.property_cells(p) for p in self.values])
        elif index == 4:
            fill(
                self.steps,
                model.STEPS,
                [[step.get(k, "") for k in model.STEPS] for step in s.get("steps", [])],
            )
        elif index == 5:
            rows = list(s.get("history", []))
            for d in self.ds:
                for h in d.metadata.get("processing_history", []):
                    rows.append(
                        [h.get("time", h.get("timestamp", "")), d.display_name + " " + str(h)]
                    )
            fill(self.log, ["UTC", "Change|変更"], sorted(rows, reverse=True))
        else:
            self.comparison()

    def edit(self, mode):
        if mode != "new" and not self.key:
            return
        old = self.key if mode == "edit" else None
        values = {} if mode == "new" else dict(self.sample, id=self.key if old else self.key + "-2")
        if mode == "new":
            from datetime import date

            values["date"] = date.today().isoformat()
        fields = form(
            self,
            "Sample|試料",
            model.FIELDS,
            values,
            {"parent": ["", *(k for k in self.items if k != old)]},
        )
        if fields:
            if (
                fields["formula"] != values.get("formula", "")
                and str(values.get("molar_mass_g_mol", "")) == fields["molar_mass_g_mol"]
            ):
                fields["molar_mass_g_mol"] = ""

            def save():
                key = model.update(self.state, old, fields)
                if mode == "copy":
                    self.items[key]["steps"] = copy.deepcopy(self.sample.get("steps", []))
                return key

            changed = [
                k
                for k in ("formula", "molar_mass_g_mol", *model.DIMENSIONS)
                if old and str(values.get(k, "")) != fields[k] and fields[k]
            ]
            linked = model.members(self.state, {old}) if old else []
            self.change(save)
            if (
                changed
                and linked
                and self.key == fields["id"]
                and self.confirm(
                    t(
                        "Review changed fields for linked measurements?|関連測定への反映項目を選びますか？"
                    )
                    + "\n"
                    + ", ".join(changed)
                )
            ):
                self.apply_fields()

    def remove(self):
        if self.keys and self.confirm(
            t("Delete samples and unlink measurements?|試料を削除し測定との紐付けを解除しますか？")
            + "\n"
            + ", ".join(self.keys)
        ):

            self.change(lambda: model.remove_samples(self.state, self.keys))

    def mutate(self, action, fn):
        def save():
            fn()
            model.record(self.sample, action)

        self.change(save)

    def step(self, mode):
        steps = list(self.sample.get("steps", []))
        i = self.steps.currentRow()
        if mode != "new" and i < 0:
            return
        if mode == "delete":
            if not self.confirm(str(steps[i])):
                return
            steps.pop(i)
        else:
            fields = form(self, "Synthesis|合成", model.STEPS, {} if mode == "new" else steps[i])
            if not fields:
                return
            if mode == "edit":
                steps[i] = fields
            else:
                steps.append(fields)
        self.mutate("Synthesis " + mode + " " + str(steps), lambda: self.sample.update(steps=steps))

    def move_step(self, delta):
        i = self.steps.currentRow()
        steps = list(self.sample.get("steps", []))
        if i >= 0 and 0 <= i + delta < len(steps):
            steps[i], steps[i + delta] = steps[i + delta], steps[i]
            self.mutate(
                f"Synthesis {i + 1} → {i + delta + 1}", lambda: self.sample.update(steps=steps)
            )
            self.steps.selectRow(i + delta)

    def inherit(self):
        parent = self.items.get(self.sample.get("parent"))
        if parent and self.confirm(
            t("Replace composition and steps?|組成と合成履歴を置き換えますか？")
        ):
            self.mutate(
                "← " + self.sample["parent"],
                lambda: self.sample.update(
                    {
                        k: copy.deepcopy(parent.get(k, [] if k == "steps" else ""))
                        for k in ("formula", "nominal", "measured", "steps", "molar_mass_g_mol")
                    }
                ),
            )

    def files(self):
        files = list(self.sample.get("files", []))
        add = t("Add files…|ファイル追加…")
        path, ok = W.QInputDialog.getItem(
            self, self.windowTitle(), t("Linked files|関連ファイル"), [add, *files], 0, False
        )
        if not ok:
            return
        if path == add:
            names, _ = W.QFileDialog.getOpenFileNames(self)
            if not names:
                return
            files.extend(names)
        else:
            action, ok = W.QInputDialog.getItem(
                self, path, t("Action|操作"), [t("Open|開く"), t("Unlink|解除")], 0, False
            )
            if not ok:
                return
            if action == t("Open|開く"):
                if Path(path).suffix.lower() in {
                    ".png",
                    ".jpg",
                    ".jpeg",
                    ".bmp",
                    ".pdf",
                    ".txt",
                    ".csv",
                    ".tif",
                    ".tiff",
                } and self.confirm(path):
                    QDesktopServices.openUrl(QUrl.fromLocalFile(path))
                else:
                    W.QApplication.clipboard().setText(path)
                return
            files.remove(path)
        self.mutate("Files", lambda: self.sample.update(files=list(dict.fromkeys(files))))

    def save_csv(self, headers, rows):
        path, _ = W.QFileDialog.getSaveFileName(self, "CSV", "samples.csv", "CSV (*.csv)")
        if path:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(headers)
                writer.writerows(rows)

    def export_csv(self):
        self.save_csv(
            model.FIELDS,
            [[k, *(s.get(f, "") for f in model.FIELDS[1:])] for k, s in self.items.items()],
        )

    def import_csv(self):
        path, _ = W.QFileDialog.getOpenFileName(self, "CSV", "", "CSV (*.csv)")
        if not path:
            return
        with open(path, encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            names = reader.fieldnames or []
            rows = list(reader)
        mapping = form(
            self,
            "CSV columns|CSV列の対応",
            model.FIELDS,
            {k: k for k in model.FIELDS if k in names},
            {k: ["", *names] for k in model.FIELDS},
        )
        if not mapping or not mapping["id"]:
            return
        preview = copy.copy(self.state)
        preview.axis_settings = {"sample_registry": copy.deepcopy(self.items)}
        preview.datasets = []
        seen = set()
        changes = []
        pending = []
        for row in rows:
            values = {k: (row[v] or "").strip() for k, v in mapping.items() if v}
            key = values["id"]
            if not key or key in seen:
                raise ValueError("Duplicate / missing ID: " + key)
            seen.add(key)
            old = self.items.get(key, {})
            changes.append(
                ("↻ " if key in self.items else "+ ")
                + key
                + "  "
                + ", ".join(
                    f"{k}: {old.get(k, '')} → {v}"
                    for k, v in values.items()
                    if k != "id" and str(old.get(k, "")) != v
                )
            )
            pending.append((key, values.pop("parent", None)))
            model.update(preview, key if key in self.items else None, values)
        for key, parent in pending:
            if parent is not None:
                model.update(preview, key, dict(id=key, parent=parent))
        dlg = W.QDialog(self)
        layout = W.QVBoxLayout(dlg)
        text = W.QPlainTextEdit("\n".join(changes))
        text.setReadOnly(True)
        layout.addWidget(text)
        self.row(layout, ("Cancel|取消", dlg.reject), ("Apply|適用", dlg.accept))
        dlg.resize(650, 420)
        if dlg.exec():
            self.change(
                lambda: self.state.axis_settings.update(sample_registry=model.registry(preview))
            )

    def measurements(self):
        self.data.clear()
        nodes = {}
        for d in sorted(self.ds, key=lambda d: bool(d.metadata.get("measurement_parent"))):
            m = d.metadata
            root = nodes.get(model.family_id(d), self.data)
            b = m.get("measurement_branch", {}).get("bridge")
            if b:
                group = (model.family_id(d), b)
                if group not in nodes:
                    nodes[group] = W.QTreeWidgetItem(root, [f"Bridge {b}"])
                root = nodes[group]
            condition = self.conditions(d)
            status = m.get("analysis_status") or ("✓" if d.analysis_results else "—")
            item = W.QTreeWidgetItem(
                root, [d.display_name, condition, ", ".join(d.analysis_results), status]
            )
            item.setData(0, ROLE, d.dataset_id)
            item.setToolTip(1, condition)
            nodes[d.dataset_id] = item
        self.data.expandAll()
        for i in range(3):
            self.data.resizeColumnToContents(i)
            self.data.setColumnWidth(i, min(320, self.data.columnWidth(i)))

    def conditions(self, d):
        m = d.metadata
        values = dict(m.get("measurement_conditions") or {})
        for k in ("wavelength_a", "radiation", "quality_cutoff"):
            if m.get(k) is not None:
                values[k] = m[k]
        for k in ("field_oe", "temperature_k"):
            if k in d.raw_data:
                a = d.raw_data[k]
                finite = a[np.isfinite(a)]
                if finite.size:
                    values[k] = f"{finite.min():g}…{finite.max():g}"
        return ", ".join(f"{k}={v}" for k, v in values.items())

    def jump(self):
        item = self.data.currentItem()
        if not item:
            return
        uid = item.data(0, ROLE)
        d = next((d for d in self.ds if d.dataset_id == uid), None)
        if not d:
            return
        index = list(ModuleType).index(d.module_type)
        mode = {"heat_capacity": 0, "resistivity": 1, "generic": 2}.get(d.metadata.get("ppms_kind"))
        self.owner._select_module(index, mode)
        nav = self.owner.module_tabs.widget(index).dataset_list
        if hasattr(nav, "_items"):
            nav.list_widget.setCurrentItem(nav._items[uid])
        else:
            for i in range(nav.list_widget.count()):
                if nav.list_widget.item(i).data(ROLE) == uid:
                    nav.list_widget.setCurrentRow(i)
        self.owner.raise_()
        self.owner.activateWindow()

    def from_tree(self, tree, key=None):
        roots = {
            model.family_id(d) for d in tree.selected_datasets() if not d.metadata.get("fit_model")
        }
        if not key and self.items:
            options = list(self.items)
            key, ok = W.QInputDialog.getItem(
                self,
                self.windowTitle(),
                t("Link to sample|紐付ける試料"),
                options,
                options.index(self.key) if self.key in options else 0,
                False,
            )
            if not ok:
                return
        if key:
            self.safe(lambda: self.connect_roots(roots, key))
            self.refresh(key)
            self.tabs.setCurrentIndex(1)

    def connect_roots(self, roots, key):
        if roots and (key or key is None) and self.confirm(f"{len(roots)} → {key or '—'}"):
            self.change(lambda: model.link(self.state, roots, key))

    def unlink(self):
        ids = {i.data(0, ROLE) for i in self.data.selectedItems()}
        self.connect_roots({model.family_id(d) for d in self.ds if d.dataset_id in ids}, None)

    def checklist(self, names, checked=()):
        dlg = W.QDialog(self)
        layout = W.QVBoxLayout(dlg)
        view = W.QListWidget()
        layout.addWidget(view)
        for k, name in names.items():
            item = W.QListWidgetItem(name, view)
            item.setData(ROLE, k)
            item.setCheckState(Qt.CheckState.Checked if k in checked else Qt.CheckState.Unchecked)
        self.row(layout, ("Cancel|取消", dlg.reject), ("Apply|適用", dlg.accept))
        dlg.resize(520, 420)
        if dlg.exec():
            return [
                view.item(i).data(ROLE)
                for i in range(view.count())
                if view.item(i).checkState() == Qt.CheckState.Checked
            ]
        return None

    def roots(self):
        return [
            d
            for d in self.state.datasets
            if model.family_id(d) == d.dataset_id and not d.metadata.get("fit_model")
        ]

    def link_dialog(self):
        roots = self.checklist(
            {
                d.dataset_id: f"{d.metadata.get('sample_id') or '—'}  ·  {d.display_name}"
                for d in self.roots()
            }
        )
        self.connect_roots(roots, self.key)

    def suggest(self):
        pairs = {}
        for d in self.roots():
            if d.metadata.get("sample_id") in self.items:
                continue
            for k in model.suggest(d, self.items):
                pairs[(d.dataset_id, k)] = d.display_name + " → " + k
        selected = self.checklist(pairs)
        if selected:
            if len(dict(selected)) != len(selected):
                raise ValueError("Multiple samples per file / 同じファイルに複数の試料があります")
            self.change(lambda: [model.link(self.state, {uid}, k) for uid, k in selected])

    def apply_fields(self):
        fields = self.checklist(
            {
                k: f"{t(k)} = {self.sample[k]}"
                for k in ("formula", "molar_mass_g_mol", *model.DIMENSIONS)
                if k in self.sample
            }
        )
        if fields and self.confirm(
            t(
                "Apply to linked measurements? Affected results will be stale.|関連測定に反映し、影響する結果を再計算待ちにしますか？"
            )
        ):
            affected = []
            self.change(lambda: affected.extend(model.propagate(self.state, self.key, fields)))
            if affected and self.confirm(
                t(
                    "Recalculate recorded fits in Analysis Workbench?|記録済みのフィットをAnalysis Workbenchで再計算しますか？"
                )
            ):
                self.recalculate(affected)
            self.owner.refresh_analysis_modules()

    def recalculate(self, affected):
        from threading import Event

        from materials_data_studio.core.analysis_workflows import capture_recipe, run_recipe
        from materials_data_studio.ui.tasks import blocking_task

        skipped = []
        for d in affected:
            recipe = capture_recipe(d)
            fits = {
                "curie_weiss",
                "arrhenius",
                "mott_vrh",
                "low_temperature",
                "debye_einstein",
                "expression_fit",
            }
            stale = d.metadata.get("stale_analysis", {}).get("results", {})
            operations = {}
            for step in recipe["steps"]:
                op = step["operation"]
                if op in fits:
                    name = str({"curie_weiss": "curie_weiss_fit", "mott_vrh": "vrh"}.get(op, op))
                    if op in ("arrhenius", "mott_vrh"):
                        name += f"_bridge_{step['parameters'].get('bridge')}"
                    if name in stale or "recipe_" + op in stale:
                        operations[op] = step
            recipe["steps"] = list(operations.values())
            if not recipe["steps"]:
                skipped.append(d.display_name)
                continue
            result = blocking_task(
                self,
                d.display_name,
                lambda ds=d, r=recipe: run_recipe(ds, r, Event()),
                allow_cancel=False,
            )
            if result and result.analysis_results:
                self.owner.accept_recipe(d, result)
        if skipped:
            W.QMessageBox.information(
                self,
                "Analysis Workbench",
                t("Manual refit required|手動再解析が必要です") + "\n" + ", ".join(skipped),
            )

    def property_cells(self, p):
        row = [p.get(k, "") for k in PROP]
        if not p.get("eligible", True):
            row[-1] = "⚠ " + str(row[-1])
        elif self.sample.get("preferred", {}).get(p["parameter"]) == p.get("ref"):
            row[0] = "★ " + row[0]
        return row

    def export_props(self):
        self.save_csv(PROP, [self.property_cells(p) for p in self.values])

    def current(self) -> dict[str, Any]:
        i = self.props.currentRow()
        if i < 0:
            raise ValueError(t("Select a property|物性を選択してください"))
        return self.values[i]

    def property_dialog(self, editing):
        old = self.current() if editing else {}
        records = list(self.sample.get("properties", []))
        if editing and old not in records:
            raise ValueError(t("Source result is read-only|解析元の結果は読み取り専用です"))
        data: Any = form(
            self, "Properties|物性", PROP[:6], old, {"origin": ["Manual", "Measured", "Literature"]}
        )
        if data and data["parameter"]:
            for k in ("value", "standard_error"):
                if k == "standard_error" and not data[k]:
                    continue
                data[k] = float(data[k])
                if not math.isfinite(data[k]) or (k == "standard_error" and data[k] < 0):
                    raise ValueError(k)
            data["ref"] = old.get("ref", uuid4().hex)
            if editing:
                records[records.index(old)] = data
            else:
                records.append(data)
            self.mutate(str(data), lambda: self.sample.update(properties=records))

    def remove_property(self):
        p = self.current()
        if p in self.sample.get("properties", []) and self.confirm(str(p)):
            self.mutate("− " + str(p), lambda: self.sample["properties"].remove(p))

    def choose(self):
        p = self.current()
        if p.get("eligible", True):
            self.mutate(
                "★ " + p["ref"],
                lambda: self.sample.setdefault("preferred", {}).update({p["parameter"]: p["ref"]}),
            )

    def convert(self):
        p = self.current()
        units = [
            {"eV": 1, "meV": 0.001},
            {"K": 1, "mK": 0.001},
            {"Å": 1, "nm": 10, "pm": 0.01},
            {"T": 1, "mT": 0.001},
            {"J": 1, "mJ": 0.001},
            {"Pa": 1, "MPa": 1e6, "GPa": 1e9},
        ]
        unit = p.get("unit", "")
        group = next((g for g in units if unit.split(" ")[0] in g), None)
        if not group:
            raise ValueError(t("Unsupported unit|未対応の単位"))
        target, ok = W.QInputDialog.getItem(self, "Unit", unit, list(group), 0, False)
        if ok:
            factor = group[unit.split(" ")[0]] / group[target]
            value = dict(
                p, unit=target + unit[len(unit.split(" ")[0]) :], value=p["value"] * factor
            )
            if p.get("standard_error") not in (None, ""):
                value["standard_error"] *= factor
            i = self.props.currentRow()
            self.values[i] = value
            fill(self.props, PROP, [self.property_cells(v) for v in self.values])
            self.props.selectRow(i)

    def copy_value(self, paper):
        p = self.current()
        v, e = p["value"], p.get("standard_error")
        text = f"{v:g}"
        if e not in ("", None) and math.isfinite(e):
            if paper and e > 0:
                digits = max(0, 1 - math.floor(math.log10(e)))
                text = f"{v:.{digits}f}({round(e * 10**digits)})"
            else:
                text = f"{v:g} ± {e:g}"
        W.QApplication.clipboard().setText(text + " " + p.get("unit", ""))

    def xrd(self):
        return self.owner._ensure_module_widget(0)

    def open_sequence(self):
        self.xrd().open_sequence()

    def open_fit(self):
        self.xrd()._open_peak_fitting()

    def sequences(self, ds=None):
        from materials_data_studio.modules.xrd.sequential import Sequence

        ids = {
            d.dataset_id for d in (self.ds if ds is None else ds) if d.module_type == ModuleType.XRD
        }
        if ids:
            for data in self.xrd().sequence_state().get("sequences", []):
                patterns = [p for p in data["patterns"] if p["dataset_id"] in ids]
                if patterns:
                    yield Sequence.restore(dict(data, patterns=patterns))

    def show_map(self):
        import pyqtgraph as pg

        from materials_data_studio.modules.xrd.sequential_results import diffraction_map
        from materials_data_studio.modules.xrd.sequential_window import SequentialLeBailWindow

        choices = {
            f"{i + 1} · {s.name} · {b}": (s, b)
            for i, s in enumerate(self.sequences())
            for b in dict.fromkeys(r.branch for r in s.patterns)
        }
        if not choices:
            raise ValueError(t("No linked sequence|関連する系列がありません"))
        name, ok = W.QInputDialog.getItem(
            self, "Sequential Le Bail", "Branch", list(choices), 0, False
        )
        if not ok:
            return
        seq, branch = choices[name]
        seq.patterns = [p for p in seq.patterns if p.branch == branch]
        field, ok = W.QInputDialog.getItem(
            self, name, "Map", ["Observed", "Calculated", "Residual"], 0, False
        )
        if not ok:
            return
        x, y, z = diffraction_map(
            seq, {d.dataset_id: d for d in self.ds}, field, branch, measured_conditions=False
        )
        edges = SequentialLeBailWindow.edges
        gx, gy = np.meshgrid(edges(x), edges(y), indexing="ij")
        dlg = W.QDialog(self)
        dlg.setWindowTitle(name + " · " + field)
        chart = create_plot_widget()
        W.QVBoxLayout(dlg).addWidget(chart)
        chart.setLabel("bottom", "2θ (°)")
        chart.setLabel("left", t("Order|順序"))
        chart.addItem(
            pg.PColorMeshItem(
                gx,
                gy,
                z.T,
                colorMap=pg.colormap.get("CET-D1" if field == "Residual" else "viridis"),
            )
        )
        dlg.resize(800, 520)
        dlg.exec()

    def structures(self):
        rows = []
        ids = {d.dataset_id for d in self.ds}
        for d in self.ds:
            if d.module_type == ModuleType.XRD:
                rows.extend(
                    [d.display_name, k, d.metadata[k]]
                    for k in (
                        "space_group_name",
                        "space_group_number",
                        "crystal_system",
                        "wavelength_a",
                        "radiation",
                        "two_theta_range",
                    )
                    if k in d.metadata
                )
        for p in model.properties(self.sample, self.ds):
            if p["origin"] == "CIF":
                rows.append([p["dataset"], p["parameter"], str(p["value"]) + " " + p["unit"]])
        if any(d.module_type == ModuleType.XRD for d in self.ds):
            fit = self.xrd().peak_fitting_state()
            if fit.get("selected_dataset_id") in ids or fit.get("selected_phase_id") in ids:
                rows.extend(
                    ["Peak Fitting", k, fit.get(k)]
                    for k in (
                        "fit_range",
                        "radiation",
                        "weighting",
                        "background_mode",
                        "le_bail_cycles",
                    )
                )
                result = fit.get("last_result") or {}
                rows.extend(["Peak Fitting", k, v] for k, v in result.get("statistics", {}).items())
                rows.append(["Peak Fitting", "Diagnostics", result.get("warnings", [])])
                rows.extend(
                    ["Peak Fitting", k, v.get("value")]
                    for k, v in fit.get("parameters", {}).items()
                )
        for seq in self.sequences():
            for pattern in seq.patterns:
                r = seq.results.get(pattern.dataset_id, {})
                rows.append(
                    [
                        seq.name,
                        f"{pattern.condition} {seq.unit} · " + r.get("status", "—"),
                        str(r.get("values", {})) + " " + str(r.get("warnings", [])),
                    ]
                )
        fill(self.structure, ["dataset", "parameter", "value"], rows)

    def pick(self):
        ids = self.checklist(
            {
                d.dataset_id: d.display_name
                for d in self.ds
                if not d.metadata.get("measurement_container")
            },
            self.sample.get("plots", []),
        )
        if ids is not None:
            self.mutate("Plots", lambda: self.sample.update(plots=ids))

    def auto(self):
        self.mutate("Automatic plots", lambda: self.sample.pop("plots", None))

    def graph(self, name, spec):
        frame = W.QWidget()
        frame.setMinimumSize(260, 230)
        layout = W.QVBoxLayout(frame)
        button = W.QPushButton(name + "  ↗")
        button.setFlat(True)
        button.clicked.connect(lambda: self.enlarge(name, spec))
        layout.addWidget(button)
        chart = create_plot_widget()
        layout.addWidget(chart)
        render_plot(chart, spec)
        n = self.grid.count()
        cols = self.columns.currentIndex() + 1
        self.grid.addWidget(frame, n // cols, n % cols)

    def enlarge(self, name, spec):
        dlg = W.QDialog(self)
        dlg.setWindowTitle(name)
        layout = W.QVBoxLayout(dlg)
        chart = create_plot_widget()
        layout.addWidget(chart)
        render_plot(chart, spec)
        dlg.resize(850, 560)
        dlg.exec()

    def overview(self):
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item and (child := item.widget()):
                child.deleteLater()
        roots = {model.family_id(d) for d in self.ds if not d.metadata.get("fit_model")}
        done = {model.family_id(d) for d in self.ds if d.analysis_results}
        sequences = list(self.sequences())
        for seq in sequences:
            done.update(
                p.dataset_id
                for p in seq.patterns
                if seq.results.get(p.dataset_id, {}).get("status") == "Accepted"
            )
        if any(d.module_type == ModuleType.XRD for d in self.ds):
            fit = self.xrd().peak_fitting_state()
            stats = (fit.get("last_result") or {}).get("statistics", {})
            if stats.get("success") and stats.get("le_bail_converged") is not False:
                done.add(fit.get("selected_dataset_id"))
        warnings = [
            d.display_name
            + " "
            + str(d.metadata.get("analysis_status") or d.plot_warning or d.warnings)
            for d in self.ds
            if d.metadata.get("stale_analysis") or d.plot_warning or d.warnings
        ]
        names = [d.display_name for d in self.ds if d.dataset_id in roots - done]
        metrics = self.metrics(self.key, self.ds)
        warnings.extend(
            w
            for seq in sequences
            for p in seq.patterns
            for w in seq.results.get(p.dataset_id, {}).get("warnings", [])
        )
        self.summary.setText(
            f"{len(roots)} "
            + t("measurements|測定")
            + f" · {len(done & roots)} "
            + t("analysed|解析済み")
            + " · "
            + t("Pending|未解析")
            + " "
            + ", ".join(names[:5])
            + "\n"
            + "   ".join(f"{k} {v[0]:.5g}" for k, v in list(metrics.items())[:6])
            + ("\n⚠ " + " · ".join(warnings[:3]) if warnings else "")
        )
        self.summary.setToolTip(self.summary.text())
        specs = {}
        for d in self.ds:
            if (
                d.metadata.get("measurement_container")
                or d.metadata.get("fit_model")
                or ("plots" in self.sample and d.dataset_id not in self.sample["plots"])
            ):
                continue
            data = self.curve(d)
            if data is None:
                continue
            x, y, a, b = data
            spec = specs.setdefault((x, y), PlotSpec(x, y))
            if "plots" in self.sample or len(spec.curves) < 3:
                spec.curves.append(
                    CurveSpec(
                        a,
                        b,
                        d.display_name,
                        PlotStyle(color=COLORS[len(spec.curves) % len(COLORS)]),
                    )
                )
        for (_x, y), spec in specs.items():
            self.graph(y, spec)
        from materials_data_studio.modules.xrd.sequential_results import trends

        for seq in sequences:
            for metric in ("a", "b", "c", "Volume", "Rwp"):
                spec = trends([seq], {d.dataset_id: d for d in self.ds}, metric, True)
                if spec.curves:
                    self.graph(seq.name + " · " + metric, spec)

    def property_rows(self, s, ds) -> Any:
        yield from model.properties(s, ds)
        if not any(d.module_type == ModuleType.XRD for d in ds):
            return
        from materials_data_studio.modules.xrd.sequential_results import UNITS

        names = {d.dataset_id: d.display_name for d in ds}
        fit = self.xrd().peak_fitting_state()
        uid = fit.get("selected_dataset_id")
        result = fit.get("last_result") or {}
        if uid in names and result:
            stats = result.get("statistics", {})
            valid = (
                stats.get("success")
                and stats.get("le_bail_converged") is not False
                and not result.get("warnings")
            )
            params = dict(result.get("parameters", {}))
            params["Rwp"] = {"value": stats.get("r_wp")}
            for k, v in params.items():
                if v.get("value") is not None and math.isfinite(v["value"]):
                    yield dict(
                        parameter=k,
                        value=v["value"],
                        unit=v.get("unit", ""),
                        standard_error=v.get("standard_error"),
                        origin="Analysis",
                        method="Peak Fitting",
                        dataset=names[uid],
                        conditions=str(fit.get("fit_range", "")),
                        eligible=bool(valid),
                        status="Current" if valid else "Review",
                        ref=uid + "/fit/" + k,
                    )
        for seq in self.sequences(ds):
            for pattern in seq.patterns:
                uid = pattern.dataset_id
                record = seq.results.get(uid, {})
                for k, v in record.get("values", {}).items():
                    if type(v) in (int, float) and math.isfinite(v):
                        yield dict(
                            parameter=k,
                            value=v,
                            unit=UNITS.get(k.split(".")[-1], ""),
                            standard_error=record.get("errors", {}).get(k),
                            origin="Analysis",
                            method=seq.name,
                            dataset=names[uid],
                            conditions=f"{pattern.condition} {seq.unit} {pattern.branch}",
                            eligible=record.get("status") == "Accepted",
                            status=record.get("status"),
                            ref=uid + "/" + seq.sequence_id + "/" + k,
                        )

    def metrics(self, key, ds):
        s = self.items[key]
        output = {}

        def number(k, v):
            try:
                if math.isfinite(float(v)):
                    output[k] = (float(v), None, "")
            except (TypeError, ValueError):
                pass

        for k in (*model.NUMBERS, "nominal", "measured"):
            number(k, s.get(k))
        for i, step in enumerate(s.get("steps", [])):
            for k, v in step.items():
                number(f"{i + 1} {k}", v)
        for k, v in s.get("conditions", {}).items():
            number(k, v)
        grouped = {}
        for p in self.property_rows(s, ds):
            if not p.get("eligible", True):
                continue
            k = p["parameter"] + " " + p.get("unit", "")
            grouped.setdefault(k, []).append(p)
        for k, rows in grouped.items():
            preferred = s.get("preferred", {}).get(rows[0]["parameter"])
            for p in rows:
                name = (
                    k
                    if len(rows) == 1 or p["ref"] == preferred
                    else k + " · " + p.get("dataset", "") + " " + str(p.get("conditions", ""))
                )
                base = name
                index = 1
                while name in output:
                    index += 1
                    name = f"{base} ({index})"
                output[name] = (p["value"], p.get("standard_error"), str(p.get("conditions", "")))
        return output

    def comparison(self):
        self.spec = None
        self.chart.clear()
        self.numbers = {}
        self.curves = {}
        self.compare_rows = []
        fields = [
            "id",
            "formula",
            "nominal",
            "measured",
            "batch",
            "series",
            "Synthesis|合成",
            "Space group|空間群",
        ]
        datasets = {k: [] for k in self.keys}
        for d in self.state.datasets:
            if d.metadata.get("sample_id") in datasets:
                datasets[d.metadata["sample_id"]].append(d)
        for key, ds in datasets.items():
            self.numbers[key] = self.metrics(key, ds)
            for d in ds:
                if d.metadata.get("measurement_container") or d.metadata.get("fit_model"):
                    continue
                data = self.curve(d)
                if data:
                    self.curves.setdefault(data[:2], []).append((key, d, *data[2:]))
        self.numeric = list(dict.fromkeys(k for mapping in self.numbers.values() for k in mapping))
        self.headers = fields + self.numeric
        for key, ds in datasets.items():
            s = self.items[key]
            self.compare_rows.append(
                [
                    key,
                    *(s.get(k, "") for k in fields[1:6]),
                    str(s.get("steps", [])),
                    ", ".join(
                        d.metadata["space_group_name"]
                        for d in ds
                        if d.metadata.get("space_group_name")
                    ),
                    *(self.numbers[key].get(k, ("",))[0] for k in self.numeric),
                ]
            )
        fill(self.compare, self.headers, self.compare_rows)
        for box in (self.x_axis, self.y_axis):
            box.clear()
            box.addItems(self.numeric)
        if len(self.numeric) > 1:
            self.y_axis.setCurrentIndex(1)
        self.overlay.clear()
        self.overlay.addItems([" / ".join(k) for k in self.curves])

    def export_comparison(self):
        self.save_csv(self.headers, self.compare_rows)

    def scatter(self):
        x, y = self.x_axis.currentText(), self.y_axis.currentText()
        pairs = [(k, m[x], m[y]) for k, m in self.numbers.items() if x in m and y in m]
        if not pairs:
            return
        if len({(a[2], b[2]) for _, a, b in pairs}) > 1 and not self.confirm(
            t("Different conditions. Continue?|測定条件が異なります。続行しますか？")
        ):
            return
        groups = {}
        norm = (max(abs(b[0]) for _, _, b in pairs) or 1) if self.norm.isChecked() else 1
        spec = PlotSpec(
            x, y + (" / max |y|" if self.norm.isChecked() else ""), legend_enabled=False
        )
        for key, a, b in pairs:
            group = self.items[key].get("series") or self.items[key].get("batch") or key
            color = groups.setdefault(group, COLORS[len(groups) % len(COLORS)])
            err = None if b[1] in ("", None) else np.array([b[1] / norm])
            label = self.items[key].get("name") or key
            spec.curves.append(
                CurveSpec(
                    np.array([a[0]]),
                    np.array([b[0] / norm]),
                    key,
                    PlotStyle(marker="o", color=color),
                    point_labels=(label,),
                    label_angle=0,
                    error_y=err,
                )
            )
        render_plot(self.chart, spec)
        self.spec = spec

    def overlay_curves(self):
        if not self.curves:
            return
        x, y = list(self.curves)[self.overlay.currentIndex()]
        rows = self.curves[x, y]
        if (
            len({self.conditions(d) for _, d, _, _ in rows}) > 1 or len(self.curves) > 1
        ) and not self.confirm(
            t(
                "Different conditions or units. Only matching axes are shown.|条件または単位が異なります。同じ軸のみ表示します。"
            )
        ):
            return
        spec = PlotSpec(
            x,
            y
            + (" / max" if self.norm.isChecked() else "")
            + (" + offset" if self.stack.isChecked() else ""),
        )
        step = (
            1.1
            if self.norm.isChecked()
            else max(
                (float(np.nanmax(b) - np.nanmin(b)) for _, _, _, b in rows if np.isfinite(b).any()),
                default=1,
            )
            * 1.1
        )
        for i, (k, d, a, b) in enumerate(rows):
            if self.norm.isChecked() and np.isfinite(b).any():
                b = b / (np.nanmax(np.abs(b)) or 1)
            if self.stack.isChecked():
                b = b + step * i
            spec.curves.append(
                CurveSpec(
                    a, b, k + " · " + d.display_name, PlotStyle(color=COLORS[i % len(COLORS)])
                )
            )
        render_plot(self.chart, spec)
        self.spec = spec

    def transfer(self):
        from materials_data_studio.plotting.igor_export import GraphExportWave
        from materials_data_studio.tools.graph_workflows import from_plot_spec
        from materials_data_studio.tools.pxp_model import PxpTable

        waves = []
        for i, k in enumerate(self.headers):
            if k in self.numeric:
                data = np.array(
                    [m.get(k, (np.nan,))[0] for m in self.numbers.values()], dtype=float
                )
            else:
                data = np.array([str(row[i]) for row in self.compare_rows], dtype=str)
            waves.append(GraphExportWave(t(k), data, folder="Samples"))
            if k in self.numeric:
                errors = [m.get(k, (None, None))[1] for m in self.numbers.values()]
                if any(e not in ("", None) for e in errors):
                    waves.append(
                        GraphExportWave(
                            k + "_error",
                            np.array(
                                [np.nan if e in ("", None) else e for e in errors], dtype=float
                            ),
                            folder="Samples",
                        )
                    )
        doc = from_plot_spec(self.spec or PlotSpec("", ""), extra_waves=waves)
        if not doc.current.waves or not waves:
            raise ValueError(t("No comparison data|比較データがありません"))
        doc.current.tables = (
            PxpTable(
                "SampleComparison", tuple(w.igor_path for w in doc.current.waves[-len(waves) :])
            ),
        )
        self.owner.open_native_graph(doc)
