"""Depth-ordered Qt projection shared by screen, print and vector export."""

from typing import Any

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF, QRadialGradient
from PySide6.QtWidgets import QWidget
from scipy.spatial.transform import Rotation

from .model import CORNERS, EDGES


def point(p):
    return QPointF(float(p[0]), float(p[1]))


class Canvas(QWidget):
    waves: Any
    tools: Any
    changed = Signal()
    edited = Signal()
    edit_finished = Signal()
    camera_changed = Signal(str)

    def invalidate(self):
        self.edited.emit()
        self.update()

    def __init__(self, c):
        super().__init__()
        self.c = c
        self.setMinimumSize(180, 150)
        self.picks = []
        self.hover_atom = None
        self.isolated = None
        self.atom_colors = {}
        self.setMouseTracking(True)
        self.hit = []
        self.planes = {}
        self.faces = []
        self.edges = []
        self.labels = False
        self.axes = self.unit_cell = self.shading = self.outline = True
        self.background: str | None = None
        self.thickness = 2.0
        self.rules = {}
        self.centers = {}
        self.sectors = True
        self.light = dict(
            azimuth=130.0,
            elevation=45.0,
            ambient=0.50,
            diffuse=0.65,
            gloss=0.55,
            sharpness=0.55,
            fade=0.0,
        )
        self.alpha = 90
        self.mode = 0
        self.perspective = False
        from PySide6.QtCore import QTimer

        self.settle = QTimer(self)
        self.settle.setSingleShot(True)
        self.settle.timeout.connect(self.update)
        self.reset()

    def reset(self):
        self.rotation = Rotation.from_euler("xy", [-24, 32], degrees=True).as_matrix()
        self.zoom = 1.0
        self.pan = np.zeros(2)
        self.invalidate()

    def look(self, uvw):
        self.look_vector(np.array(uvw) @ self.c.matrix)

    def look_vector(self, z):
        z = np.asarray(z, dtype=float).copy()
        if not np.isfinite(z).all() or np.linalg.norm(z) < 1e-9:
            raise ValueError("[uvw]")
        z /= np.linalg.norm(z)
        y = np.array([0.0, 0.0, 1.0]) if abs(z[2]) < 0.99 else np.array([0.0, 1.0, 0.0])
        x = np.cross(y, z)
        x /= np.linalg.norm(x)
        self.rotation = np.array([x, np.cross(z, x), z])
        self.invalidate()

    def mousePressEvent(self, e):
        self.right_drag = e.button() == Qt.MouseButton.RightButton
        self.start = self.last = e.position()
        self.dragging = False

    def mouseMoveEvent(self, e):
        if not e.buttons() and hasattr(self, "tools"):
            hovered = self.atom_at(e.position())
            if self.hover_atom != hovered:
                self.hover_atom = hovered
                self.update()
        if not e.buttons() or not hasattr(self, "last"):
            return
        if not getattr(self, "dragging", False) and hasattr(self, "start"):
            if (e.position() - self.start).manhattanLength() < 4:
                return
            self.dragging = True
        d = e.position() - self.last
        self.last = e.position()
        self.settle.start(110)
        if (
            e.buttons() == Qt.MouseButton.LeftButton
            and not e.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self.rotation = (
                Rotation.from_rotvec([d.y() * 0.01, d.x() * 0.01, 0]).as_matrix() @ self.rotation
            )
        else:
            self.pan += [d.x(), d.y()]
        self.camera_changed.emit(
            "rotation"
            if e.buttons() == Qt.MouseButton.LeftButton
            and not e.modifiers() & Qt.KeyboardModifier.ShiftModifier
            else "pan"
        )
        self.invalidate()

    def atom_at(self, pos):
        for i, p, r in reversed(self.hit):
            if (p - pos).manhattanLength() <= 2 * r and (p.x() - pos.x()) ** 2 + (
                p.y() - pos.y()
            ) ** 2 <= r * r:
                return i
        return None

    def leaveEvent(self, e):
        self.hover_atom = None
        self.update()
        super().leaveEvent(e)

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            if hasattr(self, "start"):
                del self.start
            hit = self.atom_at(e.position())
            if hit is not None and hasattr(self, "tools"):
                self.picks = [hit]
                self.tools.focus()
            else:
                self.picks.clear()
            self.changed.emit()
            self.invalidate()
            e.accept()
        else:
            super().mouseDoubleClickEvent(e)

    def mouseReleaseEvent(self, e):
        if (
            e.button() == Qt.MouseButton.LeftButton
            and hasattr(self, "start")
            and not getattr(self, "dragging", False)
            and (self.start - e.position()).manhattanLength() < 4
        ):
            for i, p, r in reversed(self.hit):
                if (p - e.position()).manhattanLength() <= 2 * r and (
                    p.x() - e.position().x()
                ) ** 2 + (p.y() - e.position().y()) ** 2 <= r * r:
                    if not e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                        self.picks = [i]
                    elif i in self.picks:
                        self.picks.remove(i)
                    else:
                        self.picks = ([*self.picks, i])[-4:]
                    self.changed.emit()
                    self.invalidate()
                    break
        self.edit_finished.emit()

    def wheelEvent(self, e):
        self.settle.start(110)
        self.zoom = float(np.clip(self.zoom * np.exp(e.angleDelta().y() * 0.001), 0.05, 50))
        self.camera_changed.emit("zoom")
        self.invalidate()

    def paintEvent(self, event):
        with QPainter(self) as p:
            self.draw(p, fast=self.settle.isActive())

    def draw(self, p, transparent=False, fast=False):
        c = self.c
        w, h = self.width(), self.height()
        if not transparent:
            p.fillRect(
                self.rect(), QColor(self.background) if self.background else self.palette().base()
            )
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        radius_factor = (0.32, 0.22, 1.0, 0.07)[self.mode]
        margin = 2 * radius_factor * max(s["radius"] for s in c.styles.values())
        scale = min(w, h) * 0.94 * self.zoom / max(0.1, c.span + margin)

        def project(x):
            a = (x - c.center) @ self.rotation.T
            f = (
                scale / np.maximum(0.2, 1 - a[:, 2] / (2 * c.span))
                if self.perspective
                else np.full(len(a), scale)
            )
            return a[:, :2] * f[:, None] * [1, -1] + [w / 2, h / 2] + self.pan, a[:, 2], f

        ink = self.palette().text().color()
        if self.background:
            ink = QColor("#243040" if QColor(self.background).lightness() > 128 else "white")
        if self.unit_cell:
            box = project(CORNERS @ c.matrix)[0]
            p.setPen(QPen(QColor("#8595aa"), 1.2))
            for i, j in EDGES:
                p.drawLine(point(box[i]), point(box[j]))
        self.project = project
        waves: Any = getattr(self, "waves", None)
        moving = getattr(waves, "shifts", None) is not None and len(waves.shifts) == len(c.xyz)
        xyz = c.xyz + waves.shifts * waves.gain.value() if moving else c.xyz
        xy, z, f = project(xyz)
        parts = [
            [(k, occ, c.styles[k]) for k, occ, _ in site if c.styles[k]["visible"] and occ > 0]
            for site in c.parts
        ]
        visible = np.array([bool(a) for a in parts])[c.indices]
        if self.isolated is not None:
            visible &= np.isin(np.arange(len(xy)), list(self.isolated))
        if fast and len(xy) > 2000 and self.isolated is None:
            # A preview during interaction only. Keep every projected atom.
            self.hit = []
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            for index, site in enumerate(parts):
                if not site:
                    continue
                selected = xy[c.indices == index]
                if not len(selected):
                    continue
                from pyqtgraph.functions import arrayToQPolygonF

                points = arrayToQPolygonF(selected[:, 0], selected[:, 1])
                s = site[0][2]
                if not s["opacity"]:
                    continue
                p.setPen(
                    QPen(
                        QColor(s["color"]),
                        max(2.0, s["radius"] * scale * 0.55),
                        Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap,
                    )
                )
                p.drawPoints(points)
            return
        from .styles import STROKES

        light = self.light

        def fade(depth):
            return 1 - light["fade"] * min(1.0, max(0.0, 0.5 - depth / max(0.001, c.span)))

        az = np.deg2rad(light["azimuth"])
        source = QPointF(np.cos(az), -np.sin(az)) * (0.78 * np.cos(np.deg2rad(light["elevation"])))
        # A mixed site can have several matching pairs at one location.
        from .bonds import base_pair, pair_key

        active = [{s["element"] for _, _, s in site} for site in parts]
        if moving:
            if waves.display.currentIndex() in (2, 3):
                from .scientific_canvas import arrow

                p.save()
                p.setBrush(QColor(128, 155, 185, 70))
                for idx, origin in enumerate(project(c.xyz)[0]):
                    if not visible[idx]:
                        continue
                    p.setPen(QPen(QColor(128, 155, 185, 140), 1))
                    p.drawEllipse(point(origin), 9.0, 9.0)
                    if waves.display.currentIndex() == 3:
                        p.setPen(QPen(QColor("#e58038"), 2))
                        arrow(p, origin, xy[idx])
                p.restore()
            visible &= waves.occ > 0
        for i, j, keys in self.edges:
            if visible[i] and visible[j]:
                a, b = c.indices[i], c.indices[j]
                if len(c.parts[a]) > 1 or len(c.parts[b]) > 1:
                    eligible = {pair_key(lft, rgt) for lft in active[a] for rgt in active[b]}
                    keys = [k for k in keys if base_pair(k) in eligible]
                rule = next((self.rules[k] for k in keys if self.rules[k]["visible"]), None)
                if not rule:
                    continue
                color = QColor(rule["color"])
                color.setAlphaF(rule["opacity"] * fade((z[i] + z[j]) / 2))
                p.setPen(QPen(color, rule["size"], STROKES[rule["style"]]))
                p.drawLine(point(xy[i]), point(xy[j]))
        polys = []
        for vertices, color in [
            *([] if moving or self.isolated is not None else self.faces),
            *self.planes.values(),
        ]:
            pts, depth, _ = project(vertices)
            polys.append((depth.mean(), pts, color))
        polys.sort(key=lambda item: -item[0])
        self.hit = []
        for i in [*np.argsort(z), None]:
            while polys and (i is None or polys[-1][0] <= z[i]):
                depth, pts, col = polys.pop()
                face = (
                    col
                    if isinstance(col, dict)
                    else dict(color=col, size=1.0, style=0, opacity=self.alpha / 255)
                )
                color = QColor(face["color"])
                color.setAlphaF(fade(depth) * (face["opacity"] if face["style"] == 2 else 1.0))
                p.setPen(QPen(color, face["size"]) if face["style"] != 1 else Qt.PenStyle.NoPen)
                color.setAlphaF(face["opacity"] * fade(depth))
                p.setBrush(color if face["style"] != 2 else Qt.BrushStyle.NoBrush)
                p.drawPolygon(QPolygonF([point(v) for v in pts]))
            if i is None or not visible[i]:
                continue
            center = point(xy[i])
            site = parts[c.indices[i]]
            r = max(
                2.0,
                max(s["radius"] for _, _, s in site) * f[i] * radius_factor,
            )
            rect = QRectF(center.x() - r, center.y() - r, 2 * r, 2 * r)
            if not rect.intersects(self.rect()):
                continue
            self.hit.append((i, center, max(4.0, r)))
            max_radius = r
            start = 0
            components = c.parts[c.indices[i]]
            for key, occ, _ in components:
                if moving and len(components) == 1:
                    occ = waves.occ[i]
                s = c.styles[key]
                angle = min(5760 - start, round(5760 * occ))
                offset = 1440 + start  # Start at the top and sweep through the left side.
                start += angle
                if not s["visible"] or occ <= 0:
                    continue
                sector = len(components) > 1 or (self.sectors and occ < 1)
                color = QColor(self.atom_colors.get(c.indices[i], s["color"]))
                if moving and waves.display.currentIndex() == 4:
                    color = QColor.fromHsvF(0.66 * occ, 0.75, 0.9)
                color.setAlphaF(s["opacity"] * fade(z[i]) * (1.0 if sector else min(1.0, occ)))
                if len(components) > 1:
                    r = max(2.0, s["radius"] * f[i] * radius_factor)
                    rect = QRectF(center.x() - r, center.y() - r, 2 * r, 2 * r)
                mode = s.get("style", 0)
                p.setPen(
                    QPen(color.darker(135), 0.8) if self.outline or mode == 2 else Qt.PenStyle.NoPen
                )
                if self.shading and r >= 3 and mode == 0:
                    g = QRadialGradient(center, r * 1.12, center + source * r)

                    def lit(level, spec=0.0, base=color):
                        return QColor.fromRgbF(
                            min(1.0, base.redF() * level + spec),
                            min(1.0, base.greenF() * level + spec),
                            min(1.0, base.blueF() * level + spec),
                            base.alphaF(),
                        )

                    g.setColorAt(0, lit(light["ambient"] + light["diffuse"], light["gloss"]))
                    g.setColorAt(
                        0.5 - 0.4 * light["sharpness"],
                        lit(light["ambient"] + light["diffuse"] * 0.85),
                    )
                    g.setColorAt(1, lit(light["ambient"]))
                    p.setBrush(g)
                else:
                    p.setBrush(Qt.BrushStyle.NoBrush if mode == 2 else color)
                if sector:
                    p.drawPie(rect, offset, angle)
                else:
                    p.drawEllipse(rect)
            if start < 5760 and (self.sectors or len(components) > 1):
                # Only the true vacancy is translucent. Hidden species still occupy their sectors.
                ref = max(site, key=lambda part: part[2]["radius"])[2]
                vacant = QColor(ref["color"])
                opacity = ref["opacity"] * fade(z[i])
                vacant.setAlphaF(0.42 * opacity)
                p.setPen(QPen(vacant, 0.8) if self.outline else Qt.PenStyle.NoPen)
                vacant.setAlphaF(0.14 * opacity)
                if self.shading and ref.get("style", 0) == 0:
                    ghost = QRadialGradient(center, max_radius * 1.1, center + source * max_radius)
                    ghost.setColorAt(0, vacant.lighter(170))
                    ghost.setColorAt(0.55, vacant)
                    ghost.setColorAt(1, vacant.darker(145))
                    p.setBrush(ghost)
                else:
                    p.setBrush(vacant)
                r = max_radius
                draw_vacancy = getattr(p, "drawVacancy", p.drawPie)
                draw_vacancy(
                    QRectF(center.x() - r, center.y() - r, 2 * r, 2 * r), 1440 + start, 5760 - start
                )
            r = max_radius
            if i == self.hover_atom:
                p.setPen(QPen(QColor("#ee982c"), 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(center, r + 6, r + 6)
            if i in self.picks:
                p.setPen(QPen(QColor("#418afa"), 2.5))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(center, r + 3, r + 3)
            if self.labels or i in self.picks:
                p.setPen(ink)
                p.drawText(
                    center + QPointF(r + 3, 0), "/".join(k.split(" · ")[0] for k, _, _ in site)
                )
        overlay = getattr(self, "overlay", None)
        if overlay and isinstance(p, QPainter) and not moving:
            overlay(p, project)
        if self.axes:
            origin = QPointF(56, h - 55)
            for v, k, col in zip(
                c.matrix @ self.rotation.T, "abc", ["#df5144", "#26a268", "#397add"], strict=False
            ):
                end = origin + point(v / np.linalg.norm(v) * [34, -34, 0])
                p.setPen(QPen(QColor(col), 2))
                p.drawLine(origin, end)
                p.drawText(end + QPointF(3, -3), k)
