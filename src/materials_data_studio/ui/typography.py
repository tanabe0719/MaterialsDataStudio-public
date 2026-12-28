"""UI text roles. Plot and publication fonts are owned by their renderers."""
from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QStyledItemDelegate,
    QTableView,
    QTableWidgetItem,
    QWidget,
)

if TYPE_CHECKING:
    from .theme import ThemeTokens


@dataclass(frozen=True, slots=True)
class TypographyStyle:
    size_pt: float
    weight: int = 400
    color_role: str = "text"
    tabular: bool = False


TYPOGRAPHY = {
    "display": TypographyStyle(20, 600),
    "windowTitle": TypographyStyle(14, 600),
    "sectionTitle": TypographyStyle(10, 600),
    "subsectionTitle": TypographyStyle(9.5, 600),
    "body": TypographyStyle(10),
    "fieldLabel": TypographyStyle(9.5, 400, "text_secondary"),
    "fieldValue": TypographyStyle(10),
    "numericValue": TypographyStyle(10, tabular=True),
    "button": TypographyStyle(9.5, 400, "text_secondary"),
    "primaryButton": TypographyStyle(10, 600, "on_primary"),
    "stop": TypographyStyle(9.5, 600, "danger"),
    "delete": TypographyStyle(9.5, 400, "danger"),
    "toolbar": TypographyStyle(9.5, 400, "text_secondary"),
    "tab": TypographyStyle(9.5, 400, "text_secondary"),
    "tabSelected": TypographyStyle(9.5, 600),
    "listItem": TypographyStyle(10),
    "tableHeader": TypographyStyle(9.5, 600),
    "tableCell": TypographyStyle(9.5),
    "tableNumber": TypographyStyle(9.5, tabular=True),
    "caption": TypographyStyle(9, 400, "text_muted"),
    "status": TypographyStyle(9, 400, "text_muted", True),
    "code": TypographyStyle(9.5),
}

_TNUM = QFont.Tag.fromString("tnum")


def role_font(base: QFont, role: str) -> QFont:
    style = TYPOGRAPHY[role]
    font = QFont(base)
    font.setPointSizeF(style.size_pt)
    font.setWeight(QFont.Weight(style.weight))
    if style.tabular and _TNUM is not None:
        font.setFeature(_TNUM, 1)
    return font


def apply_typography(widget: QWidget, role: str) -> None:
    """Set the semantic role before polish. Reuse the theme on subsequent changes."""
    if role not in TYPOGRAPHY:
        raise ValueError(role)
    widget.setProperty("textRole", role)
    if widget.testAttribute(Qt.WidgetAttribute.WA_WState_Polished):
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        polish_text(widget)
        widget.updateGeometry()


def polish_text(widget: QWidget) -> None:
    if not isinstance(widget, (QLabel, QTableView, QLineEdit, QAbstractSpinBox, QProgressBar)):
        return
    role = widget.property("textRole")
    if isinstance(widget, QLabel) and not role:
        parent = widget.parentWidget()
        form = parent.layout() if parent else None
        if isinstance(form, QFormLayout):
            location = form.getWidgetPosition(widget)
            if isinstance(location, tuple) and location[0] >= 0 and location[1] == QFormLayout.ItemRole.LabelRole:
                widget.setProperty("textRole", "fieldLabel")
        return
    if isinstance(widget, QAbstractSpinBox) or (
        isinstance(widget, QLineEdit) and (isinstance(widget.parentWidget(), QAbstractSpinBox) or role == "numericValue")
    ):
        widget.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        role = "numericValue"
    if isinstance(widget, (QTableView, QAbstractSpinBox, QProgressBar)) or (
        role in TYPOGRAPHY and TYPOGRAPHY[role].tabular
    ):
        font = widget.font()
        if _TNUM is not None and not font.isFeatureSet(_TNUM):
            font.setFeature(_TNUM, 1)
            widget.setFont(font)


def text_rules(t: ThemeTokens, density: str) -> str:
    """Build once per theme. Leave colors owned by application states intact."""
    families = 'font-family: "Segoe UI Variable", "Segoe UI", "Yu Gothic UI";' if sys.platform == "win32" else ""
    mono = ('"Cascadia Mono", "Consolas", monospace' if sys.platform == "win32"
            else '"SF Mono", "Menlo", monospace' if sys.platform == "darwin"
            else '"DejaVu Sans Mono", monospace')
    height = {"compact": 26, "standard": 30, "comfortable": 34}[density]

    def css(role: str, *, color: bool = True) -> str:
        spec = TYPOGRAPHY[role]
        ink = f"color: {getattr(t, spec.color_role)};" if color else ""
        fixed = f"font-family: {mono};" if role == "code" else ""
        return f"font-size: {spec.size_pt:g}pt; font-weight: {spec.weight}; {ink} {fixed}"

    explicit = "\n".join(f'QWidget[textRole="{role}"] {{ {css(role)} }}' for role in TYPOGRAPHY)
    return f"""
    * {{ {families} font-size: {TYPOGRAPHY['body'].size_pt}pt; color: {t.text}; }}
    QLineEdit, QComboBox, QAbstractSpinBox {{ {css('fieldValue', color=False)} }}
    QCheckBox, QRadioButton {{ {css('fieldLabel')} }}
    QPushButton, QToolButton {{ {css('button')} }}
    QToolBar QToolButton, QMenuBar, QMenu {{ {css('toolbar')} }}
    QPushButton[primary="true"], QToolButton[primary="true"] {{ {css('primaryButton')} }}
    QPushButton[actionKind="stop"]:enabled {{ {css('stop')} }}
    QPushButton[actionKind="delete"]:enabled {{ {css('delete')} }}
    QListView, QTreeView {{ {css('listItem')} }}
    QTableView {{ {css('tableCell')} }}
    QHeaderView, QHeaderView::section {{ {css('tableHeader')} }}
    QStatusBar, QStatusBar QLabel {{ {css('status')} }}
    QProgressBar {{ {css('status', color=False)} }}
    QTextBrowser#CommandOutput, QLineEdit#CommandInput {{ {css('code')} }}
    QTabBar, QTabBar::tab {{ {css('tab')} }}
    QTabBar::tab:selected {{ {css('tabSelected')} }}
    QLabel[inspectorHeader="true"], QLabel[sectionHeading="true"], QLabel[role="sectionTitle"],
    QToolButton[disclosureHeading="true"], QGroupBox::title {{ {css('sectionTitle')} }}
    QToolButton[disclosureHeading="true"] {{ min-height: {height - 5}px; padding: 0; }}
    #WelcomeContent QLabel[welcomeRole="product"] {{ {css('display')} }}
    #WelcomeContent QLabel[welcomeRole="workspace"] {{ {css('windowTitle')} }}
    #WelcomeContent QLabel[welcomeRole="section"] {{ {css('sectionTitle')} }}
    #WelcomeContent QLabel[welcomeRole="version"], #WelcomeContent QLabel[welcomeRole="muted"],
    QLabel[scopeBadge="true"] {{ {css('caption')} }}
    {explicit}
    """


class SecondaryCell(QStyledItemDelegate):
    """Use current theme ink even when switching themes with results on screen."""
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        from .theme import DARK, LIGHT, current_theme
        ink = DARK if current_theme() == "dark" else LIGHT
        option.palette.setColor(QPalette.ColorRole.Text, QColor(ink.text_muted))


def result_cell(item: QTableWidgetItem, numeric: bool | None = None) -> None:
    text = item.text()
    if text:
        item.setToolTip(text)
    if numeric is None:
        try:
            float(text.rstrip("%"))
        except ValueError:
            return
        numeric = True
    if numeric:
        item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
