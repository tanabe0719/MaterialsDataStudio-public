"""Scalable four-terminal bar diagram for the transport inspector."""

from math import atan2, degrees

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QSizePolicy, QWidget

from materials_data_studio.ui.localization import tr
from materials_data_studio.ui.theme import DARK, LIGHT


class BridgeDiagram(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        description = tr("w: sample width, t: thickness, L: distance between voltage contacts")
        self.setAccessibleName(description)
        self.setToolTip(description)

    def sizeHint(self):
        return QSize(260, 124)

    def minimumSizeHint(self):
        return QSize(0, 124)

    def paintEvent(self, event):
        app = QApplication.instance()
        theme = DARK if app and app.property("materialsTheme") == "dark" else LIGHT
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = min(self.width() / 260, self.height() / 124)
        painter.translate((self.width() - 260 * scale) / 2, (self.height() - 124 * scale) / 2)
        painter.scale(scale, scale)
        font = self.font()
        font.setPixelSize(13)
        font.setBold(True)
        painter.setFont(font)
        edge = QColor(theme.text_muted)
        blue = QColor(theme.accent_text)
        red = QColor(theme.danger).lighter(145 if theme is DARK else 100)

        def label(x, y, text, color):
            painter.setPen(color)
            painter.drawText(QRectF(x - 14, y - 10, 28, 20), Qt.AlignmentFlag.AlignCenter, text)

        def face(vertices, alpha):
            fill = QColor(edge)
            fill.setAlpha(alpha)
            painter.setBrush(fill)
            painter.setPen(QPen(edge, 1))
            painter.drawPolygon(QPolygonF([QPointF(*v) for v in vertices]))

        def dimension(x, y, dx, dy, color):
            painter.save()
            painter.translate(x, y)
            length = (dx**2 + dy**2) ** 0.5
            painter.rotate(degrees(atan2(dy, dx)))
            painter.setPen(QPen(color, 1.35))
            painter.drawLine(QPointF(), QPointF(length, 0))
            for end, offset in ((0, 5), (length, -5)):
                for height in (-3, 3):
                    painter.drawLine(QPointF(end, 0), QPointF(end + offset, height))
            painter.restore()

        face([(31, 55), (61, 25), (231, 25), (201, 55)], 38)
        face([(31, 55), (201, 55), (201, 82), (31, 82)], 88)
        face([(201, 55), (231, 25), (231, 52), (201, 82)], 145)
        dimension(19, 53, 30, -30, edge)
        label(22, 26, "w", edge)
        dimension(245, 25, 0, 27, edge)
        label(245, 64, "t", edge)
        for x, text, color in (
            (54, "I+", red),
            (92, "V+", blue),
            (170, "V−", blue),
            (208, "I−", red),
        ):
            label(x, 10, text, color)
            painter.setPen(QPen(color, 1.2))
            painter.drawLine(x, 19, x, 40)
            if text.startswith("V"):
                painter.drawLine(x, 40, x, 104)
            painter.setBrush(color)
            painter.setPen(QPen(QColor(theme.surface), 1.5))
            painter.drawEllipse(QPointF(x, 40), 4.5, 4.5)
        dimension(92, 99, 78, 0, blue)
        label(131, 112, "L", blue)
        painter.end()
