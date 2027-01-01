"""SAED view controller. Detector coordinates are pixels; scale is pixels per Å⁻¹."""

import base64
from pathlib import Path

import numpy as np
from PySide6.QtCore import QPointF, QSignalBlocker, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QFileDialog, QVBoxLayout, QWidget

from . import electron as el
from .results import Table, fmt
from .scientific_canvas import arrow
from .viewer import btn, combo, label, row, section, side, t


def vector(s, kind=float):
    a = [kind(v) for v in s.replace(",", " ").split()]
    if len(a) != 3 or max(map(abs, a)) > 10000 or not np.isfinite(a).all():
        raise ValueError("Enter three finite components")
    return tuple(a)


class Detector(QWidget):
    background = "#101824"

    def __init__(self, s):
        super().__init__()
        self.s = s
        self.setMinimumSize(100, 100)
        self.factor = 1.0
        self.origin = np.zeros(2)
        self.hits = []

    def paintEvent(self, event):
        with QPainter(self) as painter:
            self.draw(painter)

    def draw(self, p, transparent=False):
        s = self.s
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not transparent:
            p.fillRect(self.rect(), QColor(self.background))
        self.hits = []
        if s.image is not None:
            w, h = s.image.width(), s.image.height()
        else:
            w = h = 1024
        scale = self.factor = 0.95 * min(self.width() / w, self.height() / h)
        self.origin = (np.array([self.width(), self.height()]) - scale * np.array([w, h])) / 2
        center = self.origin + scale * (s.center() + 0.5)
        if s.image is not None and s.display.currentIndex() != 0:
            p.save()
            p.translate(QPointF(*self.origin))
            p.scale(scale, scale)
            p.drawImage(0, 0, s.image)
            p.restore()
        pen = QColor("#8ecafa")
        p.setPen(pen)
        p.drawText(10, 18, s.caption)
        p.drawLine(QPointF(*(center - [5, 0])), QPointF(*(center + np.array([5, 0]))))
        p.drawLine(QPointF(*(center - [0, 5])), QPointF(*(center + np.array([0, 5]))))
        for i, spot in enumerate(s.points):
            a = self.origin + scale * (np.array(spot) + 0.5)
            p.setPen(QPen(QColor("#ff9756" if i in s.unassigned else "#68dd9a"), 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(*a), 6.0, 6.0)
        if s.display.currentIndex() == 1 or not s.rows:
            return
        p.setOpacity(s.opacity.value())
        mat = el.rotation(s.angle.value()) * scale * s.scale.value()
        peak = max((r[3] or 0 for r in s.rows), default=0)
        if s.basis.isChecked():
            for v, text in zip(s.proj, ["a*", "b*", "c*"], strict=True):
                end = center + v[:2] @ mat
                if np.linalg.norm(end - center) > 3:
                    p.setPen(QPen(QColor("#4ab8bc"), 1.5))
                    arrow(p, center, end)
                    p.drawText(QPointF(*end), text)
            if s.order:
                p.setPen(QPen(QColor("#ffad59"), 2))
                arrow(p, center, center + (np.array(s.q) @ s.proj)[:2] @ mat)
        labels = []
        for i, (key, xy, _, power, absent, _) in enumerate(s.rows):
            a = center + xy @ mat
            if not (0 <= a[0] < self.width() and 0 <= a[1] < self.height()):
                continue
            self.hits.append((i, a))
            color = QColor("#ffc04d" if key[3] else "#d7edf9")
            selected = key == s.selected
            opposite = tuple(-k for k in key) == s.selected
            if selected or opposite:
                color = QColor("#fa796e" if selected else "#64f0ba")
            value = (
                1
                if power is None
                else min(1.0, s.light.value() * (power / max(peak, 1e-15)) ** s.gamma.value())
            )
            radius = s.radius.value()
            p.setPen(
                QPen(color, 1.4) if absent or selected or opposite or key[3] else Qt.PenStyle.NoPen
            )
            color.setAlphaF(value)
            if absent or key[3]:
                p.setBrush(Qt.BrushStyle.NoBrush)
            else:
                p.setBrush(color)
            p.drawEllipse(QPointF(*a), radius, radius)
            if selected or (
                s.labels.value()
                and i % int(s.labels.value()) == 0
                and len(labels) < 150
                and value > 0.001
                and (not key[3] or len(s.rows) < 60)
            ):
                text = "(" + ",".join(map(str, key if key[3] else key[:3])) + ")"
                rect = p.fontMetrics().boundingRect(text).translated(int(a[0] + 5), int(a[1] - 3))
                if selected or (
                    rect.right() < self.width() - 3
                    and not any(rect.adjusted(-15, -7, 15, 7).intersects(b) for b in labels)
                ):
                    p.setPen(QColor("#f7e6d2"))
                    p.drawText(QPointF(*(a + np.array([5, -3]))), text)
                    labels.append(rect)

    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        a = np.array(e.position().toTuple())
        s = self.s
        point = (a - self.origin) / self.factor - 0.5
        mode = s.tool.currentIndex()
        if mode == 0:
            hits = sorted((np.linalg.norm(x - a), i) for i, x in self.hits)
            if hits and hits[0][0] < 12:
                s.choose(hits[0][1])
        elif mode == 1:
            s.setcenter(point)
        elif mode == 2:
            if len(s.points) >= 5000:
                return
            s.points.append(point.tolist())
        elif mode == 3 and s.points:
            s.points.pop(int(np.argmin(np.linalg.norm(np.array(s.points) - point, axis=1))))
        elif mode == 4:
            try:
                calc = next(r[1] for r in s.rows if r[0] == (*vector(s.known.text(), int), 0))
                scale, a = el.calibrate(calc, point - s.center())
                s.scale.setValue(scale)
                s.angle.setValue(a)
            except (StopIteration, ValueError):
                s.lab.warn("Check hkl, zone and range")
                return
        s.update()


class SAED:
    def __init__(self, lab):
        self.lab = lab
        self.p = p = lab.page
        self.raw = ""
        self.image = None
        self.points = []
        self.rows = []
        self.unassigned = set()
        self.selected = None
        self.cache = None
        self.key = None
        self.caption = ""
        self.q = (0.0, 0.0, 0.0)
        self.order = 0
        self.thickness = 0.0
        self.screen = Detector(self)
        lab.dual.addWidget(self.screen)
        self.screen.hide()
        scroll, root = side()
        self.tab_index = p.right.addTab(scroll, "SAED", first_row=True)
        self.selector = combo(["SAED · ZOLZ", "Real + SAED|実空間＋SAED"], self.switch)
        root.addWidget(self.selector)
        self.selector.setAccessibleName("SAED")
        p.right.buttons.idClicked.connect(self.activate_tab)
        b = section(root, "Zone axis|晶帯軸")

        def field(box, k, title, v):
            return lab.field(box, "saed_" + k, title, v)

        b.addWidget(combo(["[uvw]", "100", "010", "001", "110", "111"], self.preset))
        self.zone = field(b, "zone", "[uvw]", "0 0 1")
        self.link = field(b, "link", "Align real view|実空間の向きを同期", True)
        self.kv = field(b, "kv", "kV", (200, 1, 3000, 10))
        self.length = field(b, "length", "L mm", (500, 0.01, 50000, 10))
        self.limit = field(b, "limit", "g Å⁻¹", (1.2, 0.01, 15, 0.1))
        self.extinct = field(b, "extinct", "Show absences|消滅則を表示", False)
        b = section(root, "Detector image|検出器画像")
        self.display = field(b, "show", "", ["Simulation|計算", "Image|実測", "Overlay|重ね表示"])
        b.addWidget(btn("Open image…|画像を開く…", self.load))
        self.tool = field(
            b,
            "tool",
            "",
            [
                "Select hkl|反射を選択",
                "Set center|中心を指定",
                "Add spot|スポット追加",
                "Remove spot|スポット削除",
                "Calibrate hkl|既知反射で校正",
            ],
        )
        a = section(b, "Appearance|表示設定", False)
        self.units = field(a, "units", "", ["1/d (Å⁻¹)", "Q (Å⁻¹)"])
        self.basis = field(a, "basis", "Basis|基底", True)
        self.radius = field(a, "size", "r px", (4, 1, 20, 0.5))
        self.light = field(a, "light", "Gain|輝度", (1.5, 0.01, 50, 0.1))
        self.gamma = field(a, "gamma", "γ", (0.35, 0.01, 5, 0.05))
        self.labels = field(a, "labels", "hkl / N", (1, 0, 100, 1))
        self.labels.setDecimals(0)
        self.opacity = field(a, "opacity", "α", (0.95, 0, 1, 0.05))
        self.black = field(a, "black", "Black|黒点", (0, -1, 1, 0.01))
        self.contrast = field(a, "contrast", "Contrast|コントラスト", (1, 0.01, 50, 0.1))
        self.ig = field(a, "ig", "γ image", (1, 0.01, 5, 0.05))
        self.invert = field(a, "invert", "Invert|反転", False)
        self.box = QWidget()
        b = QVBoxLayout(self.box)
        b.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self.box)
        root.addStretch()
        self.info = label("SAED")
        self.info.setWordWrap(True)
        b.addWidget(self.info)
        b = section(b, "Calibration && indexing|校正と指数付け")
        self.known = field(b, "known", "hkl", "1 0 0")
        self.cx = field(b, "cx", "x₀ px", (511.5, -50000, 50000, 0.5))
        self.cy = field(b, "cy", "y₀ px", (511.5, -50000, 50000, 0.5))
        self.scale = field(b, "scale", "px / Å⁻¹", (380, 0.001, 100000, 0.001))
        self.angle = field(b, "angle", "θ °", (0, -360, 360, 0.001))
        self.pixel = field(b, "pixel", "Pitch µm", (15, 0.01, 1000, 0.1))
        b.addWidget(
            btn(
                "Use Lλ / pitch|装置値で校正",
                lambda: self.scale.setValue(
                    self.length.value() * el.wavelength(self.kv.value()) * 1000 / self.pixel.value()
                ),
            )
        )
        self.tol = field(b, "tol", "± Å⁻¹", (0.015, 0.00001, 1, 0.001))
        self.threshold = field(b, "threshold", "Peak fraction|検出閾値", (0.08, 0.001, 1, 0.001))
        b.addWidget(
            row(
                btn("Detect|検出", self.detect),
                btn("Rank zones|方位推定", self.rank),
                btn("Clear|消去", self.clear),
            )
        )
        self.tab = field(
            b,
            "tab",
            "",
            [
                "Reflections|反射",
                "Spots|実測点",
                "Indexing|指数付け",
                "Unassigned|未帰属",
                "Zones|方位",
                "Satellites|衛星反射",
                "q fit|q 推定",
            ],
        )
        self.tab.activated.connect(lambda *_: self.lab.show(9))
        self.table = Table(self.select)
        p.review.addTab(self.table, "SAED")
        self.results = []
        self.last_zone = None
        self.rank_key = None

    def activate_tab(self, index):
        if index == self.tab_index and self.lab.mode.currentIndex() not in (8, 9):
            self.switch(0)

    def switch(self, index):
        self.lab.mode.setCurrentIndex(8 + index)

    def active(self):
        on = self.lab.mode.currentIndex() in (8, 9)
        with QSignalBlocker(self.selector):
            self.selector.setCurrentIndex(self.lab.mode.currentIndex() - 8 if on else -1)
        self.selector.setPlaceholderText(t("Choose SAED view|SAED表示を選択"))
        self.screen.setVisible(on)
        self.p.review.setTabVisible(9, on)
        self.lab.dual.setSizes([400] * 4)

    def preset(self, i):
        if i:
            self.zone.setText(" ".join(["", "100", "010", "001", "110", "111"][i]))
            self.lab.changed()

    def center(self):
        return np.array([self.cx.value(), self.cy.value()])

    def setcenter(self, x):
        self.cx.setValue(x[0])
        self.cy.setValue(x[1])

    def measured(self):
        return (
            (np.array(self.points).reshape(-1, 2) - self.center())
            @ el.rotation(-self.angle.value())
            / self.scale.value()
        )

    def load(self):
        path, _ = QFileDialog.getOpenFileName(
            self.p, "SAED", "", "Images (*.png *.jpg *.jpeg *.tif *.tiff)"
        )
        if path:
            try:
                if Path(path).stat().st_size > 64000000:
                    raise ValueError("Image >64 MB")
                self.key = None
                self.restored = False
                self.raw = base64.b64encode(Path(path).read_bytes()).decode()
                self.points = []
                self.image = None
                self.display.setCurrentIndex(2)
                self.lab.changed()
            except Exception as exc:
                self.lab.warn(exc)

    def clear(self):
        self.points = []
        self.results = []
        self.update()

    def detect(self):
        if self.raw:
            self.lab.background(
                "detect",
                el.detect,
                self.detected,
                self.raw,
                self.threshold.value(),
                self.invert.isChecked(),
            )

    def detected(self, points):
        self.points = [a for a in points if np.linalg.norm(a - self.center()) > 4]
        self.tab.setCurrentIndex(2)
        self.update()

    def rank_input(self):
        return (self.p.c.text, self.measured().tolist(), self.tol.value())

    def rank(self):
        self.results = []
        self.lab.background(
            "rank", el.rank_zones, self.ranked, self.p.c.text, self.measured(), self.tol.value()
        )

    def ranked(self, data):
        self.rank_key = self.rank_input()
        self.results = data
        self.tab.setCurrentIndex(4)
        self.update()

    def update(self):
        self.lab.changed()
        self.screen.update()

    def show_image(self, key, data):
        h, w = data.shape
        self.image = QImage(data.data, w, h, w, QImage.Format.Format_Grayscale8).copy()
        if self.key is None and not getattr(self, "restored", False):
            self.setcenter([(w - 1) / 2, (h - 1) / 2])
        self.key = key
        self.screen.update()

    def refresh(self):
        uvw = vector(self.zone.text(), int)
        if not any(uvw):
            raise ValueError("Zone [000]")
        if not self.link.isChecked():
            self.last_zone = None
        if self.link.isChecked() and uvw != self.last_zone:
            self.lab.orient(np.array(uvw))
            self.last_zone = uvw
        key = (
            self.raw,
            self.black.value(),
            self.contrast.value(),
            self.ig.value(),
            self.invert.isChecked(),
        )
        if self.raw and key != self.key:
            self.lab.background("image", el.render, lambda data: self.show_image(key, data), *key)
        spec = (
            self.p.c.text,
            uvw,
            self.limit.value(),
            self.q,
            self.order,
            getattr(self, "thickness", 0),
        )
        if self.cache != spec:
            self.rows = []
            self.selected = None
            self.detail = ""
            self.table.fill([], [])
            self.screen.update()
            self.lab.background("saed", el.pattern, lambda data: self.receive(spec, data), *spec)
        else:
            self.fill()

    def receive(self, spec, data):
        self.cache = spec
        self.pattern, self.proj = data
        self.fill()

    def choose(self, i):
        key, _, d, power, _absent, z = self.rows[i]
        self.selected = key
        if not key[3]:
            self.known.setText(" ".join(map(str, key[:3])))
            self.p.canvas.planes.clear()
            self.p.toggle(key[:3])
            self.lab.factor_hkl.setText(self.known.text())
        normal = (
            (np.array(key[:3]) + key[3] * np.array(self.q)) @ np.linalg.inv(self.p.c.matrix).T / d
        )
        self.detail = f"{key} · d {1 / d:.5g} Å · g {d:.5g} Å⁻¹ · I {fmt(power)} · z {z:.4g} · n {normal.round(3)}"
        self.screen.update()
        self.table.highlight({i})
        self.info.setText(self.detail)

    def select(self, ids):
        if not ids:
            return
        values, links = self.table.data[ids[0]]
        if self.tab.currentIndex() == 4:
            self.zone.setText(" ".join(map(str, values[:3])))
            self.angle.setValue(values[3])
            self.lab.changed()
        elif self.tab.currentIndex() == 1 and len(ids) > 1:
            a, b = self.measured()[ids[:2]]
            self.info.setText(
                f"Δg {np.linalg.norm(a - b):.5f} Å⁻¹  ∠ {np.degrees(np.arctan2(abs(a[0] * b[1] - a[1] * b[0]), a @ b)):.4f}°"
            )
        elif links:
            self.choose(links[0])

    def fill(self):
        self.rows = [a for a in self.pattern if not a[4] or self.extinct.isChecked()]
        measured = self.measured()
        valid = [i for i, a in enumerate(self.rows) if not a[4] and (a[3] is None or a[3] > 1e-12)]
        candidates = [self.rows[i] for i in valid]
        if len(measured) > 30 or len(candidates) > 2000:
            self.table.fill([], [])
            self.lab.background(
                "index",
                el.match,
                lambda matches: self.matched(valid, measured, matches),
                candidates,
                measured,
                self.tol.value(),
            )
        else:
            self.matched(valid, measured, el.match(candidates, measured, self.tol.value()))

    def matched(self, valid, measured, matches):
        kind = self.tab.currentIndex()
        if kind == 4 and self.rank_key != self.rank_input():
            self.results = []
        lam = el.wavelength(self.kv.value())
        unit = 2 * np.pi if self.units.currentIndex() else 1
        approximation = (
            "Kinematic · C4322" if any(a[3] is not None for a in self.rows) else "Geometry only"
        )
        self.caption = f"[{self.zone.text()}] · {approximation} · λ {lam:.5f} Å"
        self.unassigned = {i for i, m in enumerate(matches) if not m}
        status = (
            f"{len(matches) - len(self.unassigned)} / {len(matches)} · ±{self.tol.value():g} Å⁻¹"
        )
        self.info.setText(getattr(self, "detail", "") + "\n" + status)
        rows = []
        if kind in (0, 5):
            head = [
                "h",
                "k",
                "l",
                "m",
                "d Å",
                self.units.currentText(),
                "I kin",
                "Absent",
                "g⊥ Å⁻¹",
                "R mm",
                "Friedel",
            ]
            for i, (key, _, d, power, absent, z) in enumerate(self.rows):
                if bool(key[3]) == (kind == 5):
                    rows.append(
                        (
                            [
                                *key,
                                1 / d,
                                d * unit,
                                power,
                                absent if not key[3] else None,
                                z,
                                d * lam * self.length.value(),
                                str(tuple(-n for n in key)),
                            ],
                            [i],
                        )
                    )
        elif kind == 6:
            head, rows = self.lab.waves.fit()
        elif kind == 4:
            head = ["u", "v", "w", "θ °", "Hits", "Used", "RMS Å⁻¹", "± Å⁻¹"]
            rows = self.results
        elif kind == 1:
            head = ["#", "x px", "y px", "gx Å⁻¹", "gy Å⁻¹"]
            rows = [([i + 1, *a, *measured[i]], []) for i, a in enumerate(self.points)]
        else:
            head = [
                "#",
                "x px",
                "y px",
                "h",
                "k",
                "l",
                "m",
                "Δ Å⁻¹",
                "Candidates",
                "± Å⁻¹",
                "Zone",
                "θ °",
                "px / Å⁻¹",
                "Model",
            ]
            for i, options in enumerate(matches):
                if kind == 3 and options:
                    continue
                for err, k in options or [(None, None)]:
                    j = valid[k] if k is not None else None
                    rows.append(
                        (
                            [
                                i + 1,
                                *self.points[i],
                                *(self.rows[j][0] if j is not None else [None] * 4),
                                err,
                                len(options),
                                self.tol.value(),
                                self.zone.text(),
                                self.angle.value(),
                                self.scale.value(),
                                self.p.uid,
                            ],
                            [] if j is None else [j],
                        )
                    )
        extra = [
            "CIF",
            "kV",
            "L mm",
            "x₀ px",
            "y₀ px",
            "Zone axis",
            "Approx.",
            "q fractional",
            "± g⊥ Å⁻¹",
        ]
        conditions = [
            self.p.name,
            self.kv.value(),
            self.length.value(),
            *self.center(),
            self.zone.text(),
            approximation,
            str(self.q),
            self.thickness,
        ]
        self.table.fill(head + extra, [([*r, *conditions], links) for r, links in rows], status)
        self.screen.update()

    def state(self):
        return dict(raw=self.raw, points=self.points)

    def restore(self, state):
        self.raw = state.get("raw", "")
        if not isinstance(self.raw, str):
            raise ValueError("Invalid image data")
        self.points = state.get("points", [])
        if self.points:
            a = np.asarray(self.points, float)
            if a.ndim != 2 or a.shape[1] != 2 or not np.isfinite(a).all() or len(a) > 5000:
                raise ValueError("Invalid detector coordinates")
        self.image = self.key = None
        self.results = []
        self.selected = None
        self.detail = ""
        self.last_zone = vector(self.zone.text(), int) if self.link.isChecked() else None
        self.restored = True
