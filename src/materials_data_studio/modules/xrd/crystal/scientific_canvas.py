"""QPainter projections shared with the viewer's vector exporter."""

from collections.abc import Callable, Sequence
from typing import Any

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSplitter, QWidget

from .canvas import Canvas
from .model import polyhedron


class PairView(QSplitter):
    @property
    def background(self):
        first = self.widget(0)
        return first.background if isinstance(first, Canvas) else None

    def draw(self, p, transparent=False):
        for i in range(self.count()):
            w: Any = self.widget(i)
            if w is not None and hasattr(w, "draw") and not w.isHidden():
                p.save()
                p.translate(w.pos())
                p.setClipRect(w.rect())
                w.draw(p, True if isinstance(w, Canvas) else transparent)
                p.restore()


def arrow(p, a, b):
    p.drawLine(QPointF(*a), QPointF(*b))
    vec = b - a
    if np.linalg.norm(vec) < 1:
        return
    d = vec / np.linalg.norm(vec) * min(7, np.linalg.norm(vec) / 2)
    normal = np.array([-d[1], d[0]]) * 0.5
    for side in (-1, 1):
        p.drawLine(QPointF(*b), QPointF(*(b - d + side * normal)))


class Reciprocal(Canvas):
    select: Callable
    maximum: float = 0.0
    data: tuple | None = None
    point_scale: float = 1.0
    min_fraction: float = 0.0
    key_visible = True
    zone_color = "#4691e6"
    face_opacity: float = 0.31
    edge_width: float = 1.6
    back = True
    gamma = True
    zone_mode = False
    zone_faces: Sequence[np.ndarray] | None = None
    labels_on = False
    extinct = False

    def draw(self, p, transparent=False, fast=False):
        if not transparent:
            p.fillRect(self.rect(), self.palette().base())
        self.hit = []
        if self.zone_mode:
            if self.zone_faces:
                self.draw_zone(p)
            return
        if self.data is None:
            return
        h, g, intensity, absent = self.data
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        mid = np.array([self.width(), self.height()]) / 2 + self.pan
        scale = (
            0.4
            * min(self.width(), self.height())
            * self.zoom
            / max(np.linalg.norm(g, axis=1), default=1)
        )
        trans = self.rotation.T[:, :2] * [scale, -scale]
        xy = g @ trans + mid
        waves: Any = getattr(self, "waves", None)
        if waves and waves.order:
            from .modulation import satellites

            basis = np.linalg.inv(self.c.matrix).T @ trans
            p.setPen(QPen(QColor("#f29936"), 1.5))
            arrow(p, mid, mid + waves.q @ basis)
            p.setBrush(Qt.BrushStyle.NoBrush)
            keys = np.vstack([np.zeros((1, 3), dtype=int), self.data[0]])
            drawn = []
            if len(keys) * waves.order * 2 <= 40000:
                for m, points in satellites(keys, waves.q, waves.order):
                    for key, pos in zip(keys, points @ basis + mid, strict=True):
                        p.drawEllipse(QPointF(*pos), 3.0, 3.0)
                        if waves.labels.isChecked() and len(keys) * waves.order <= 120:
                            text = "(" + ",".join(map(str, [*key, m])) + ")"
                            origin = QPointF(*pos) + QPointF(4, -10)
                            rect = (
                                p.fontMetrics()
                                .boundingRect(text)
                                .translated(origin.toPoint())
                                .adjusted(-6, -4, 6, 4)
                            )
                            if self.rect().contains(rect) and not any(
                                rect.intersects(r) for r in drawn
                            ):
                                drawn.append(rect)
                                p.drawText(origin, text)
            else:
                p.drawText(12, 40, "Reduce hkl range / m")
        for i in np.argsort(g @ self.rotation[2]):
            if absent[i] and not self.extinct:
                continue
            point = QPointF(*xy[i])
            if not self.rect().contains(point.toPoint()):
                continue
            hkl = tuple(map(int, h[i]))
            selected = hkl in self.planes
            if not selected and not absent[i] and intensity[i] < self.min_fraction * self.maximum:
                continue
            self.hit.append((xy[i], hkl))
            level = (intensity[i] / max(self.maximum, 1e-16)) ** 0.25
            r = self.point_scale * (
                1.6
                + min(5.0, max(1.0, scale / np.linalg.norm(self.c.matrix, axis=1).max() * 0.09))
                * level
            )
            color = QColor.fromHsvF(0.62 - 0.55 * level, 0.8, 0.88)
            p.setPen(
                QPen(
                    QColor("#e95335") if selected else self.palette().mid().color(),
                    2 if selected else 1,
                )
            )
            p.setBrush(color if intensity[i] > 1e-12 and not absent[i] else Qt.BrushStyle.NoBrush)
            if absent[i]:
                p.drawRect(QRectF(point.x() - 3, point.y() - 3, 6, 6))
            else:
                p.drawEllipse(point, r, r)
            if self.labels_on and not selected:
                p.setPen(self.palette().text().color())
                p.drawText(point + QPointF(5, -6), " ".join(map(str, hkl)))
        for xy_i, hkl in self.hit:
            if hkl in self.planes:
                point = QPointF(*xy_i)
                p.setBrush(Qt.BrushStyle.NoBrush)
                for hue, width in [(self.palette().base().color(), 5), (QColor("#ff673a"), 2)]:
                    p.setPen(QPen(hue, width))
                    p.drawEllipse(point, 10, 10)
                p.setPen(self.palette().text().color())
                width = p.fontMetrics().horizontalAdvance(str(hkl)) + 10
                left = (
                    point.x() + 11
                    if point.x() + 11 + width < self.width()
                    else max(0, point.x() - 11 - width)
                )
                rect = QRectF(left, max(1, point.y() - 22), width, 21)
                p.fillRect(rect, self.palette().base())
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(hkl))
        for axis, v, color in zip(
            "abc" if self.axes else "",
            np.linalg.inv(self.c.matrix).T @ trans,
            ["#df5144", "#26a268", "#397add"],
            strict=False,
        ):
            p.setPen(QPen(QColor(color), 2))
            arrow(p, mid, mid + v)
            p.drawText(QPointF(*(mid + v)), axis + "*")
        p.setPen(self.palette().text().color())
        if self.key_visible:
            p.drawText(8, 18, "XRD · g = 1/d (Å⁻¹) · Q = 2πg · □ extinct · ○ F ≈ 0")

    def draw_zone(self, p):
        if self.zone_faces is None:
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        mid = np.array([self.width() / 2, self.height() / 2]) + self.pan
        radius = np.linalg.norm(np.vstack(self.zone_faces), axis=1).max()
        scale = 0.39 * min(self.width(), self.height()) * self.zoom / radius
        transform = self.rotation.T[:, :2] * [scale, -scale]

        def depth(face):
            return face.mean(0) @ self.rotation[2]

        for face in sorted(self.zone_faces, key=depth):
            near = depth(face) >= 0
            if not near and not self.back:
                continue
            fill = QColor(self.zone_color)
            fill.setAlphaF(self.face_opacity * (1 if near else 1 / 3))
            p.setBrush(fill)
            p.setPen(
                QPen(
                    QColor("#4084d9"),
                    self.edge_width * (1 if near else 0.625),
                    Qt.PenStyle.SolidLine if near else Qt.PenStyle.DashLine,
                )
            )
            p.drawPolygon(QPolygonF([QPointF(*v) for v in face @ transform + mid]))
        for axis, g, col in zip(
            "abc", np.linalg.inv(self.c.matrix).T, ["#dc5848", "#21956c", "#488be4"], strict=True
        ):
            if not self.axes:
                break
            end = mid + 0.87 * radius * (g @ transform) / np.linalg.norm(g)
            if np.linalg.norm(end - mid) < 12:
                continue
            p.setPen(QPen(QColor(col), 2))
            arrow(p, mid, end)
            p.drawText(QPointF(*end), axis + "*")
        p.setPen(self.palette().text().color())
        if self.key_visible:
            p.drawText(8, 18, "1st B.Z. · g (Å⁻¹) · Q = 2πg")
        if not self.gamma:
            return
        p.drawText(QPointF(*(np.add(mid, [4, -5]))), "Γ")
        p.setBrush(self.palette().text())
        p.drawEllipse(QPointF(*mid), 3, 3)

    def mouseReleaseEvent(self, e):
        if (
            e.button() == Qt.MouseButton.LeftButton
            and (e.position() - self.start_at).manhattanLength() < 4
        ):
            pt = np.array(e.position().toTuple())
            hits = sorted((np.linalg.norm(pt - xy), h) for xy, h in self.hit)
            if hits and hits[0][0] < 10:
                from PySide6.QtWidgets import QInputDialog

                choices = [h for d, h in hits if d <= hits[0][0] + 1]
                h = choices[0]
                if len(choices) > 1:
                    s, ok = QInputDialog.getItem(
                        self, "hkl", "hkl", list(map(str, choices)), 0, False
                    )
                    if not ok:
                        return
                    h = next(k for k in choices if str(k) == s)
                self.select(h, bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier))

    def mousePressEvent(self, e):
        self.start_at = e.position()
        super().mousePressEvent(e)

    def mouseDoubleClickEvent(self, e):
        self.reset()


class Diagram(QWidget):
    values: np.ndarray[tuple[int], np.dtype[np.complex128]] | None = None
    names: Sequence[str] = ()
    heat = None

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setMinimumSize(266, 146)

    def mouseMoveEvent(self, event):
        if self.heat is None or self.values is None:
            return
        x, y, size = self.heat
        n = len(self.values)
        i, j = [
            int(np.floor(a * n / size))
            for a in (event.position().y() - y, event.position().x() - x)
        ]
        if 0 <= i < n and 0 <= j < n and i != j:
            val = 2 * (self.values[i] * self.values[j].conjugate()).real
            self.setToolTip(f"{self.names[i]} × {self.names[j]}   {val:+.6g}")
        else:
            self.setToolTip("Group i × j · 2 Re(Fᵢ Fⱼ*)")

    def paintEvent(self, event):
        self.heat = None
        if self.values is None or not len(self.values):
            return
        v = self.values
        n = len(v)
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            ink = self.palette().text().color()
            half = self.width() / 2
            size = min(half - 36, self.height() - 74)
            if size < 18:
                return
            mid = np.array([half / 2, self.height() / 2])
            x = 1.5 * half - size / 2 + 5
            y = (self.height() - size) / 2 + 4
            p.setPen(ink)
            p.drawText(QRectF(0, 0, half, 20), Qt.AlignmentFlag.AlignCenter, "F · Re / Im")
            p.drawText(QRectF(half, 0, half, 20), Qt.AlignmentFlag.AlignCenter, "2 Re(Fᵢ Fⱼ*)")
            p.setPen(QPen(self.palette().mid().color(), 1))
            p.drawLine(QPointF(*(mid - [size / 2, 0])), QPointF(*(np.add(mid, [size / 2, 0]))))
            p.drawLine(QPointF(*(mid - [0, size / 2])), QPointF(*(np.add(mid, [0, size / 2]))))
            p.setPen(ink)
            p.drawText(QPointF(*(np.add(mid, [size / 2 - 12, 28]))), "Re")
            p.drawText(QPointF(*(np.add(mid, [-10, -size / 2 - 5]))), "Im")
            scale = size * 0.46 / max(1e-12, max(abs(v)), abs(sum(v)))
            # Keep true directions and lengths. Separate parallel vectors into lanes.
            lanes = {}
            for i, z in enumerate([*v, sum(v)]):
                delta = np.array([z.real, -z.imag]) * scale
                if np.linalg.norm(delta) < 0.5:
                    continue
                angle = round(np.angle(z) * 24 / np.pi) % 24
                lanes.setdefault(angle, []).append((i, delta))
            for group in lanes.values():
                for order, (i, delta) in enumerate(group):
                    normal = np.array([-delta[1], delta[0]]) / np.linalg.norm(delta)
                    start = mid + normal * (order - (len(group) - 1) / 2) * min(
                        6, size * 0.45 / len(group)
                    )
                    p.setPen(
                        QPen(
                            ink if i == n else QColor.fromHsv(i * 103 % 360, 190, 211),
                            2.4 if i == n else 1.7,
                        )
                    )
                    arrow(p, start, start + delta)
            shown = min(n, max(1, int((half - 38) // 27)))
            for i in range(shown + 1):
                p.setPen(ink if i == shown else QColor.fromHsv(i * 103 % 360, 190, 211))
                p.drawText(
                    QRectF(i * half / (shown + 1), self.height() - 23, half / (shown + 1), 20),
                    Qt.AlignmentFlag.AlignCenter,
                    ("… Σ" if n > shown else "Σ") if i == shown else str(i + 1),
                )
            self.heat = (x, y, size)
            if n > 256:
                self.heat = None
                p.drawText(
                    QRectF(half, 28, half, self.height() - 42),
                    Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                    "Group atoms (≤256) / 原子をグループ化してください",
                )
                return
            step = size / n
            stride = max(1, int(np.ceil(p.fontMetrics().horizontalAdvance(str(n) + " ") / step)))
            p.setPen(ink)
            for i in range(0, n, stride):
                p.drawText(
                    QRectF(x + (i + 0.5) * step - 16, y - 21, 32, 20),
                    Qt.AlignmentFlag.AlignCenter,
                    str(i + 1),
                )
                p.drawText(
                    QRectF(x - 31, y + (i + 0.5) * step - 10, 28, 20),
                    Qt.AlignmentFlag.AlignCenter,
                    str(i + 1),
                )
            mat = 2 * (v[:, None] * v.conjugate()).real
            np.fill_diagonal(mat, 0)
            peak = max(1e-15, abs(mat).max())
            step = size / len(mat)
            for (i, j), u in np.ndenumerate(mat):
                color = (
                    self.palette().mid().color()
                    if i == j
                    else QColor.fromHsvF(
                        0.6 if u < 0 else 0.02, 0.85, 0.85, 0.08 + 0.92 * abs(u) / peak
                    )
                )
                p.fillRect(QRectF(x + j * step, y + i * step, step, step), color)
            p.setPen(QColor("#4385df"))
            p.drawText(
                QRectF(half, self.height() - 23, half / 2, 20),
                Qt.AlignmentFlag.AlignCenter,
                f"−{peak:.2g}",
            )
            p.setPen(QColor("#e46540"))
            p.drawText(
                QRectF(half * 1.5, self.height() - 23, half / 2, 20),
                Qt.AlignmentFlag.AlignCenter,
                f"+{peak:.2g}",
            )


def overlay(lab, p, project):
    c = lab.page.c
    lab.atoms.draw(p, project)
    p.save()
    p.setPen(QPen(QColor("#ed9137"), 2))
    p.setBrush(Qt.BrushStyle.NoBrush)
    for a in project(c.xyz[np.isin(c.indices, list(lab.highlights))])[0]:
        p.drawEllipse(QPointF(*a), 13, 13)
    if lab.local is not None:
        center, env = lab.local
        points = np.array([center + a["xyz"] for a in env if a["use"]])
        if len(points) and len(points) <= 256:
            p.setBrush(QColor(75, 140, 220, 40))
            for face in polyhedron(points)[0]:
                p.drawPolygon(QPolygonF([QPointF(*x) for x in project(face)[0]]))
        for i, a in enumerate(env):
            if i not in lab.marked and not a["use"]:
                continue
            p.setPen(
                QPen(
                    QColor("#ef6331" if i in lab.marked else "#4386da"), 4 if i in lab.marked else 1
                )
            )
            x, y = project(np.array([center, center + a["xyz"]]))[0]
            p.drawLine(QPointF(*x), QPointF(*y))
            p.drawEllipse(QPointF(*y), 6, 6)
    if lab.comparison and lab.mode.currentIndex() in (4, 5):
        _, mapping, vec, _coords, _matrix = lab.comparison
        col = QColor(lab.colors["Arrow"])
        p.setPen(QPen(col, 2))
        if lab.mode.currentIndex() == 4:
            col.setAlpha(85)
            p.setBrush(col)
            for xy in project(lab.other.c.xyz)[0]:
                p.drawEllipse(QPointF(*xy), 10, 10)
        else:
            for i, x in zip(c.indices, c.xyz, strict=False):
                if i in mapping:
                    arrow(p, *project(np.array([x, x + vec[i] * lab.scale.value()]))[0])
    p.restore()
