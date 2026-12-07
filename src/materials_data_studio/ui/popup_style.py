"""Theme-native popup styling shared by Qt choice controls."""

from __future__ import annotations

from PySide6.QtCore import (
    QEvent,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QRectF,
    QSize,
    Qt,
    QTimer,
)
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPalette, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QWidget,
)


class _ChoiceDelegate(QStyledItemDelegate):
    def __init__(self, combo: QComboBox, view: QAbstractItemView) -> None:
        super().__init__(view)
        self.combo = combo

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex) -> QSize:
        size = super().sizeHint(option, index)
        return QSize(size.width() + 24, size.height())

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex) -> None:
        from materials_data_studio.ui.theme import DARK, LIGHT, current_theme

        state = QStyle.StateFlag
        selected = bool(option.state & (state.State_Selected | state.State_MouseOver))
        enabled = bool(option.state & state.State_Enabled)
        tokens = DARK if current_theme() == "dark" else LIGHT
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        if selected and enabled:
            painter.setBrush(QColor(tokens.selection))
            painter.drawRoundedRect(QRectF(option.rect.adjusted(2, 1, -2, -1)), 5, 5)
        if index.row() == self.combo.currentIndex() and index.parent() == self.combo.rootModelIndex():
            painter.setBrush(QColor(tokens.text_muted))
            painter.drawEllipse(QRectF(option.rect.left() + 9, option.rect.center().y() - 2, 4, 4))
        painter.restore()
        text = QStyleOptionViewItem(option)
        text.state &= ~(state.State_Selected | state.State_MouseOver | state.State_HasFocus)
        text.rect.adjust(19, 0, -3, 0)
        super().paint(painter, text, index)


class _PopupBackground(QWidget):
    def __init__(self, frame: QWidget) -> None:
        super().__init__(frame)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setGeometry(frame.rect())
        self.lower()
        self.show()

    def paintEvent(self, event: QPaintEvent) -> None:
        from materials_data_studio.ui.theme import DARK, LIGHT, current_theme

        tokens = DARK if current_theme() == "dark" else LIGHT
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(QColor(tokens.background))
        painter.setPen(QPen(QColor(tokens.border), 1))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 9, 9)


class _PopupStyle(QObject):
    """Polish Qt's lazy choice popup when its private frame is first shown."""

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() not in {QEvent.Type.Polish, QEvent.Type.Show, QEvent.Type.Resize} or not isinstance(watched, QWidget):
            return False
        if watched.metaObject().className() != "QComboBoxPrivateContainer":
            return False
        if event.type() == QEvent.Type.Resize:
            background = watched.findChild(_PopupBackground)
            if background is not None:
                background.setGeometry(watched.rect())
            return False
        combo = watched.parentWidget()
        view = watched.findChild(QAbstractItemView)
        if not isinstance(combo, QComboBox) or view is None:
            return False
        if not watched.property("mdsChoicePopup"):
            watched.setProperty("mdsChoicePopup", True)
            watched.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
            watched.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            layout = watched.layout()
            if layout is not None:
                layout.setContentsMargins(5, 5, 5, 5)
            delegate = view.itemDelegate()
            if delegate is not None and delegate.metaObject().className() in {"QComboBoxDelegate", "QComboMenuDelegate"}:
                view.setItemDelegate(_ChoiceDelegate(combo, view))
                view.setMouseTracking(True)
            _PopupBackground(watched)
        if event.type() == QEvent.Type.Show:
            palette = watched.palette()
            fill = QApplication.palette().color(QPalette.ColorRole.Window)
            palette.setColor(QPalette.ColorRole.Window, fill)
            palette.setColor(QPalette.ColorRole.Base, fill)
            watched.setPalette(palette)
            QTimer.singleShot(0, watched, lambda: self._fit_height(watched, combo, view))
        return False

    @staticmethod
    def _fit_height(frame: QWidget, combo: QComboBox, view: QAbstractItemView) -> None:
        if not frame.isVisible():
            return
        viewport = view.viewport()
        visible_rows = min(combo.count(), combo.maxVisibleItems())
        required = frame.height() - viewport.height() + sum(
            max(0, view.sizeHintForRow(row)) for row in range(visible_rows)
        )
        screen = frame.screen()
        if required <= frame.height() or screen is None:
            return
        available = screen.availableGeometry()
        height = min(required, available.height())
        y = max(available.top(), min(frame.y(), available.bottom() + 1 - height))
        frame.setGeometry(frame.x(), y, frame.width(), height)


def install_popup_style(app: QApplication) -> None:
    if app.findChild(_PopupStyle, "MdsPopupStyle") is None:
        style = _PopupStyle(app)
        style.setObjectName("MdsPopupStyle")
        app.installEventFilter(style)
