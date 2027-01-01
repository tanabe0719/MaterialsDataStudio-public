"""Dataset-like style rows with a shared thumbnail and swatch editor."""

from PySide6.QtCore import QPointF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF, QRadialGradient
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QRadioButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from materials_data_studio.ui.icons import interface_icon

OPTIONS = {
    "atom": ["Sphere|球", "Flat circle|円", "Outline|輪郭"],
    "bond": ["Solid|実線", "Dashed|破線", "Dotted|点線"],
    "poly": ["Faces and edges|面と稜線", "Faces|面", "Edges|稜線"],
}
STROKES = (Qt.PenStyle.SolidLine, Qt.PenStyle.DashLine, Qt.PenStyle.DotLine)


def thumbnail(kind, s, swatch=False):
    pix = QPixmap(48, 48)
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.GlobalColor.transparent)
    color = QColor(s["color"])
    mode = s.get("style", 0)
    with QPainter(pix) as p:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(color.darker(125), 1))
        p.setBrush(color)
        if swatch:
            p.drawRoundedRect(4, 4, 16, 16, 3, 3)
        elif kind == "atom":
            if mode == 0:
                g = QRadialGradient(9, 8, 14)
                g.setColorAt(0, color.lighter(180))
                g.setColorAt(1, color.darker(145))
                p.setBrush(g)
            elif mode == 2:
                p.setBrush(Qt.BrushStyle.NoBrush)
            if s.get("occ", 1) < 1:
                extent = round(5760 * s["occ"])
                p.drawPie(3, 3, 18, 18, 1440, extent)
                color.setAlphaF(0.4)
                p.setPen(QPen(color, 1))
                color.setAlphaF(0.14)
                p.setBrush(color)
                p.drawPie(3, 3, 18, 18, 1440 + extent, 5760 - extent)
            else:
                p.drawEllipse(3, 3, 18, 18)
        elif kind == "bond":
            p.setPen(QPen(color, 2.4, STROKES[mode]))
            p.drawLine(2, 19, 22, 5)
        else:
            if mode == 2:
                p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolygon(
                QPolygonF([QPointF(x, y) for x, y in [(12, 2), (22, 12), (12, 22), (2, 12)]])
            )
            if mode != 1:
                p.drawLine(2, 12, 22, 12)
                p.drawLine(12, 2, 12, 22)
    return QIcon(pix)


def tool(text, callback):
    button = QToolButton()
    button.setAutoRaise(True)
    button.setProperty("sectionToggle", True)
    button.setToolTip(text)
    button.setAccessibleName(text)
    button.setIconSize(QSize(22, 22))
    button.setFixedSize(26, 28)
    button.clicked.connect(lambda: callback())
    return button


class StyleList(QListWidget):
    def __init__(self, page, kind):
        super().__init__()
        self.page = page
        self.kind = kind
        self.setProperty("sidebarNavigation", True)
        self.setResizeMode(self.ResizeMode.Adjust)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMinimumWidth(0)
        self.setSpacing(1)
        self.setAccessibleName(kind)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.kind == "bond":
            self.adjust_steppers()

    def adjust_steppers(self):
        for entries in getattr(self, "intervals", {}).values():
            for low, high, _ in entries:
                for ctrl in (low, high):
                    symbols = ctrl.ButtonSymbols
                    limit = 2 * ctrl.fontMetrics().horizontalAdvance("20.0000") + 184
                    ctrl.setButtonSymbols(
                        symbols.UpDownArrows
                        if self.viewport().width() >= limit
                        else symbols.NoButtons
                    )

    def populate(self, values):
        previous = self.currentRow()
        self.blockSignals(True)
        self.clear()
        self.keys = list(values)
        self.occupancies = (
            {k: v for site in self.page.c.parts for k, v, _ in site} if self.kind == "atom" else {}
        )
        self.values = values
        self.rows = {}
        self.intervals = {}
        self.add_ranges = {}
        heights = [
            40 + (36 * max(1, len(v["ranges"])) if self.kind == "bond" else 0)
            for v in values.values()
        ]
        self.setFixedHeight(min(308, sum(h + 4 for h in heights)) + 6)
        self.setVerticalScrollMode(self.ScrollMode.ScrollPerPixel)
        for name, s in values.items():
            item = QListWidgetItem(self)
            item.setSizeHint(QSize(0, heights[self.row(item)]))
            widget = QWidget()
            container = QVBoxLayout(widget)
            container.setContentsMargins(0, 0, 2, 0)
            container.setSpacing(2)
            layout = QHBoxLayout()
            container.addLayout(layout)
            layout.setContentsMargins(0, 2, 2, 2)
            layout.setSpacing(2)
            self.build_row(name, s, layout)
            if self.kind == "bond":
                self.build_ranges(name, s, container)
            self.setItemWidget(item, widget)
        self.adjust_steppers()
        self.setCurrentRow(max(0, min(previous, len(values) - 1)))
        self.blockSignals(False)

    def build_row(self, name, s, layout):
        from .viewer import choose, spin, t

        kind = self.kind
        key = "radius" if kind == "atom" else "size"
        size = spin(s[key], 0.01, 10 if kind == "atom" else 20, 0.05)
        size.setFixedWidth(72 if kind == "bond" else 76)
        size.setKeyboardTracking(False)
        size.setToolTip(
            t("Radius (Å)|半径 (Å)" if kind == "atom" else "Stroke width (px)|線幅 (px)")
        )

        def select():
            self.setCurrentRow(self.keys.index(name))

        def sync():
            eye.setIcon(interface_icon("eye" if s["visible"] else "eye_off"))
            preview.setIcon(
                thumbnail(
                    kind,
                    dict(s, occ=self.occupancies.get(name, 1) if self.page.canvas.sectors else 1),
                )
            )
            swatch.setIcon(thumbnail(kind, s, True))
            swatch.setToolTip(name + " · " + s["color"])

        def change_size(v):
            select()
            s[key] = v
            self.page.canvas.invalidate()

        size.valueChanged.connect(change_size)

        def toggle():
            select()
            s["visible"] = not s["visible"]
            sync()
            self.page.update_faces()

        def color():
            select()
            s["color"] = choose(self, s["color"])
            sync()
            self.page.canvas.invalidate()

        def style():
            select()
            dialog = QDialog(self)
            dialog.setWindowTitle(name + " · " + t("Style|スタイル"))
            box = QVBoxLayout(dialog)
            buttons = []
            for i, option in enumerate(OPTIONS[kind]):
                r = QRadioButton(t(option))
                r.setIcon(thumbnail(kind, {**s, "style": i}))
                r.setChecked(i == s.get("style", 0))
                buttons.append(r)
                box.addWidget(r)
            box.addWidget(QLabel(t("Opacity|不透明度")))
            opacity = spin(s["opacity"], 0, 1, 0.05)
            box.addWidget(opacity)
            actions = QDialogButtonBox(
                QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
            )
            actions.accepted.connect(dialog.accept)
            actions.rejected.connect(dialog.reject)
            box.addWidget(actions)
            if dialog.exec():
                s.update(
                    style=next(i for i, b in enumerate(buttons) if b.isChecked()),
                    opacity=opacity.value(),
                )
                sync()
                self.page.canvas.invalidate()
            dialog.deleteLater()

        eye = tool(name + " · " + t("Visibility|表示切替"), toggle)
        preview = tool(name + " · " + t("Style|スタイル"), style)
        swatch = tool(name + " · " + t("Color|色"), color)
        sync()
        title = QLabel(name)
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setToolTip(name + (f" · occ {self.occupancies[name]:g}" if kind == "atom" else ""))
        title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        for w in (eye, preview, title, swatch, size):
            layout.addWidget(w, 1 if w == title else 0)
        self.rows[name] = (eye, preview, swatch, size, sync)

    def selected_key(self):
        return self.keys[self.currentRow()]

    def build_ranges(self, name, style, container):
        from .viewer import spin, t

        ranges = style["ranges"]
        self.intervals[name] = []

        def resize_rows():
            self.setCurrentRow(self.keys.index(name))
            pos = self.verticalScrollBar().value()
            self.page.refresh_pairs()
            self.verticalScrollBar().setValue(pos)
            self.page.rebuild()

        def append():
            ranges.append([0.0, 2.5] if not ranges else list(ranges[-1]))
            resize_rows()

        def remove(i):
            ranges.pop(i)
            resize_rows()

        for i, (lo, hi) in enumerate(ranges or [(0.0, 2.5)]):
            row = QHBoxLayout()
            row.setSpacing(2)
            container.addLayout(row)
            if ranges:
                low, high = spin(lo, 0, 20, 0.05), spin(hi, 0, 20, 0.05)
                for ctrl, caption in [
                    (low, "Minimum (Å)|最小 (Å)"),
                    (high, "Maximum (Å)|最大 (Å)"),
                ]:
                    ctrl.setDecimals(4)
                    ctrl.setValue(lo if ctrl is low else hi)
                    ctrl.setToolTip(name + " · " + t(caption))
                    ctrl.setAccessibleName(ctrl.toolTip())
                    ctrl.setKeyboardTracking(False)
                    ctrl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

                def apply(index=i, a=low, b=high):
                    self.setCurrentRow(self.keys.index(name))
                    if a.value() >= b.value():
                        a.setValue(ranges[index][0])
                        b.setValue(ranges[index][1])
                        return
                    if ranges[index] != [a.value(), b.value()]:
                        ranges[index] = [a.value(), b.value()]
                        self.page.rebuild()

                low.valueChanged.connect(lambda _, fn=apply: fn())
                high.valueChanged.connect(lambda _, fn=apply: fn())
                row.addWidget(low, 1)
                row.addWidget(QLabel("–"))
                row.addWidget(high, 1)
                minus = tool(t("Remove range|範囲を削除"), lambda j=i: remove(j))
                minus.setFixedWidth(20)
                minus.setText("−")
                row.addWidget(minus)
                self.intervals[name].append((low, high, minus))
            else:
                row.addWidget(QLabel(t("No ranges|範囲なし")), 1)
            if i == len(ranges) - 1 or not ranges:
                plus = tool(t("Add range|範囲を追加"), append)
                plus.setFixedWidth(20)
                plus.setText("+")
                self.add_ranges[name] = plus
                row.addWidget(plus)
