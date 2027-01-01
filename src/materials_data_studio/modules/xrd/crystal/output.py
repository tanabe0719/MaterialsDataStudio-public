"""Export projected geometry without changing analysis datasets."""

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QMarginsF, QPointF, QRect, QSize, QSizeF, Qt
from PySide6.QtGui import QColor, QImage, QPageLayout, QPageSize, QPainter, QPdfWriter
from PySide6.QtSvg import QSvgGenerator


def paint(canvas, target, size, transparent):
    with QPainter(target) as p:
        if not p.isActive():
            raise OSError("Image output")
        if not transparent:
            p.fillRect(
                QRect(0, 0, size.width(), size.height()),
                QColor(canvas.background) if canvas.background else canvas.palette().base(),
            )
        scale = min(size.width() / canvas.width(), size.height() / canvas.height())
        p.translate(
            (size.width() - canvas.width() * scale) / 2,
            (size.height() - canvas.height() * scale) / 2,
        )
        p.scale(scale, scale)
        canvas.draw(p, transparent if hasattr(canvas, "widget") else True)


def image(canvas, transparent=False, scale=3, *, size=None, dpi=None):
    size = size or canvas.size() * scale
    if size.width() * size.height() > 64000000:
        raise ValueError("Reduce size or DPI · 画像サイズまたは解像度を下げてください")
    target = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
    if target.isNull():
        raise MemoryError("Image size")
    if dpi:
        target.setDotsPerMeterX(round(dpi / 0.0254))
        target.setDotsPerMeterY(round(dpi / 0.0254))
    target.fill(Qt.GlobalColor.transparent)
    paint(canvas, target, size, transparent)
    return target


def save(canvas, path, transparent=False, *, cm=None, dpi=300):
    suffix = Path(path).suffix.lower()
    raster = suffix in (".png", ".jpg", ".tiff")
    resolution = dpi if raster else 96
    size = (
        QSize(*(max(1, round(x * resolution / 2.54)) for x in cm))
        if cm
        else canvas.size() * (3 if raster else 1)
    )
    if raster:
        if not image(canvas, transparent, size=size, dpi=dpi).save(str(path)):
            raise OSError(str(path))
        return
    if suffix == ".svg":
        target = QSvgGenerator()
        target.setResolution(resolution)
        target.setFileName(str(path))
        target.setSize(size)
        target.setViewBox(QRect(0, 0, size.width(), size.height()))
    elif suffix == ".pdf":
        target = QPdfWriter(str(path))
        target.setResolution(resolution)
        mm = QSizeF(cm[0] * 10, cm[1] * 10) if cm else QSizeF(size) * (25.4 / resolution)
        target.setPageSize(
            QPageSize(mm, QPageSize.Unit.Millimeter, "", QPageSize.SizeMatchPolicy.ExactMatch)
        )
        target.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Point)
        size = QSize(target.width(), target.height())
    else:
        raise ValueError(suffix)
    paint(canvas, target, size, transparent)


def export_dialog(parent, canvas):
    from PySide6.QtGui import QImageWriter

    from materials_data_studio.plotting.interactive_export import InteractiveExportDialog
    from materials_data_studio.plotting.plot_spec import PlotSpec

    from .viewer import t

    dialog = InteractiveExportDialog(
        PlotSpec(
            "", "", figure_width_cm=14, figure_height_cm=14 * canvas.height() / canvas.width()
        ),
        parent,
        images_only=True,
    )
    dialog.setWindowTitle(t("Export structure|構造図の出力"))
    supported = {bytes(ext.data()).decode() for ext in QImageWriter.supportedImageFormats()}
    for i in reversed(range(dialog.raster_format.count())):
        if dialog.raster_format.itemData(i) not in supported:
            dialog.raster_format.removeItem(i)
    dialog.tabs.setCurrentIndex(1)
    dialog.resize(480, 330)
    return dialog


class GraphRecorder:
    """Convert projected primitives to editable Graph Editor drawings."""

    def __init__(self, canvas):
        self.items = []
        self.size = canvas.size()
        self.stroke = QColor("#222222")
        self.fill = None
        self.width = 1.0

    def setRenderHint(self, *args):
        pass

    def setPen(self, p):
        self.stroke = p.color() if hasattr(p, "color") else p if isinstance(p, QColor) else None
        self.width = getattr(p, "widthF", lambda: 1.0)()

    def setBrush(self, b):
        self.fill = b.stops()[1][1] if hasattr(b, "stops") else b if isinstance(b, QColor) else None

    def add(self, kind, points, text=""):
        from materials_data_studio.tools.graph_workflows import rgb
        from materials_data_studio.tools.pxp_model import PxpDrawing

        coords = tuple(
            float(x) / (self.size.width() if i % 2 == 0 else self.size.height())
            for i, x in enumerate(points)
        )
        self.items.append(
            PxpDrawing(
                kind,
                coords,
                text=text,
                color=rgb((self.stroke or self.fill or QColor("black")).name()),
                line_width=self.width if self.stroke else 0,
                fill_mode=int(bool(self.fill)),
                fill_color=rgb((self.fill or QColor("white")).name()),
            )
        )

    def drawLine(self, a, b):
        self.add("DrawLine", [a.x(), a.y(), b.x(), b.y()])

    def drawPolygon(self, pts):
        self.add("DrawPoly", [v for p in [*pts, pts[0]] for v in (p.x(), p.y())])

    def drawEllipse(self, r, *args):
        if args:
            a, b = args
            self.add("DrawOval", [r.x() - a, r.y() - b, r.x() + a, r.y() + b])
        else:
            self.add("DrawOval", [r.left(), r.top(), r.right(), r.bottom()])

    def drawPie(self, r, start, angle):
        import numpy as np

        self.drawPolygon(
            [r.center()]
            + [
                r.center() + QPointF(float(np.cos(a)), float(-np.sin(a))) * r.width() / 2
                for a in np.linspace(np.radians(start / 16), np.radians((start + angle) / 16), 48)
            ]
        )

    def drawVacancy(self, r, start, angle):
        # Graph Editor polygons cannot encode alpha. Keep vacancy sectors hollow.
        self.fill = None
        if self.stroke is not None:
            self.drawPie(r, start, angle)

    def drawText(self, p, s):
        self.add("DrawText", [p.x(), p.y()], s)


def graph(canvas):
    from materials_data_studio.plotting.plot_spec import PlotSpec
    from materials_data_studio.tools.graph_workflows import from_plot_spec

    rec = GraphRecorder(canvas)
    canvas.draw(rec, True)
    doc = from_plot_spec(PlotSpec("", "", figure_height_cm=14 * canvas.height() / canvas.width()))
    g = doc.current.graphs[0]
    doc.current.graphs = (replace(g, drawings=tuple(rec.items)),)
    return doc
