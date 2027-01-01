"""Shared sortable, selectable analysis tables and exports."""

import csv
from pathlib import Path
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
from PySide6.QtCore import (
    QAbstractTableModel,
    QItemSelection,
    QItemSelectionModel,
    QModelIndex,
    QPersistentModelIndex,
    QSignalBlocker,
    QSortFilterProxyModel,
    Qt,
)
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHeaderView,
    QLineEdit,
    QMessageBox,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from .viewer import btn, combo, label, row, t


def fmt(v):
    if isinstance(v, float):
        return f"{v:.8g}"
    return "N/A" if v is None or v == "" else str(v)


def excel(path, rows):
    ns = "http://schemas.openxmlformats.org/"
    rel = ns + "officeDocument/2006/relationships"

    def relationships(kind, target):
        return f'<Relationships xmlns="{ns}package/2006/relationships"><Relationship Id="rId1" Type="{rel}/{kind}" Target="{target}"/></Relationships>'

    sheet = ns + "spreadsheetml/2006/main"
    with ZipFile(path, "w", ZIP_DEFLATED) as z:
        z.writestr(
            "[Content_Types].xml",
            f'<Types xmlns="{ns}package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>',
        )
        z.writestr("_rels/.rels", relationships("officeDocument", "xl/workbook.xml"))
        z.writestr(
            "xl/_rels/workbook.xml.rels", relationships("worksheet", "worksheets/sheet1.xml")
        )
        z.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{sheet}" xmlns:r="{rel}"><sheets><sheet name="Geometry" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )

        def cell(v):
            if isinstance(v, (float, int, np.number)):
                return f"<c><v>{v}</v></c>"
            return f'<c t="inlineStr"><is><t>{escape(fmt(v))}</t></is></c>'

        body = "".join("<row>" + "".join(map(cell, r)) + "</row>" for r in rows)
        z.writestr(
            "xl/worksheets/sheet1.xml",
            f'<worksheet xmlns="{sheet}"><sheetData>{body}</sheetData></worksheet>',
        )


_ROOT = QModelIndex()


class Records(QAbstractTableModel):
    def __init__(self, table):
        super().__init__(table)
        self.table = table

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = _ROOT) -> int:
        return 0 if parent.isValid() else len(self.table.data)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = _ROOT) -> int:
        return 0 if parent.isValid() else len(self.table.head)

    def headerData(self, section, orientation, role: int = Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole:
            return (
                self.table.head[section]
                if orientation == Qt.Orientation.Horizontal
                else section + 1
            )

    def data(self, index, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return
        value = self.table.data[index.row()][0][index.column()]
        if not index.column() and self.table.include:
            if role == Qt.ItemDataRole.CheckStateRole:
                return Qt.CheckState.Checked if value else Qt.CheckState.Unchecked
            if role == Qt.ItemDataRole.DisplayRole:
                return ""
        if role == Qt.ItemDataRole.DisplayRole:
            return fmt(value)
        if role == Qt.ItemDataRole.UserRole:
            return float(value) if isinstance(value, (int, float, np.number)) else fmt(value)
        if role == Qt.ItemDataRole.TextAlignmentRole and isinstance(value, (int, float)):
            return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter

    def flags(self, index):
        f = super().flags(index)
        if index.isValid() and not index.column() and self.table.include:
            f |= Qt.ItemFlag.ItemIsUserCheckable
        return f

    def setData(self, index, value, role: int = Qt.ItemDataRole.EditRole):
        if role != Qt.ItemDataRole.CheckStateRole or not self.table.include:
            return False
        checked = Qt.CheckState(value) == Qt.CheckState.Checked
        self.table.data[index.row()][0][0] = checked
        self.table.include(index.row(), checked)
        self.dataChanged.emit(index, index, [role])
        return True


class Table(QWidget):
    def __init__(self, select, include=None):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        self.search = QLineEdit()
        self.search.setPlaceholderText(t("Filter / site / element|検索・サイト・元素"))
        self.search.textChanged.connect(self.filter)
        self.format = combo(["CSV", "Excel", "LaTeX", "Graph Editor", "TSV"], lambda: None)
        self.bar = row(
            self.search, btn("Copy|コピー", self.copy), self.format, btn("Export|出力", self.export)
        )
        layout.addWidget(self.bar)
        self.note = label("")
        layout.addWidget(self.note)
        self.note.hide()
        self.include = include
        self.data = []
        self.head = []
        q = self.q = QTableView()
        layout.addWidget(q, 1)
        self.records = Records(self)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.records)
        self.proxy.setSortRole(Qt.ItemDataRole.UserRole)
        self.proxy.setFilterKeyColumn(-1)
        self.proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        q.setModel(self.proxy)
        q.setSortingEnabled(True)
        q.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
        q.setSelectionBehavior(q.SelectionBehavior.SelectRows)
        q.setEditTriggers(q.EditTrigger.NoEditTriggers)
        q.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        q.horizontalHeader().setResizeContentsPrecision(40)
        q.selectionModel().selectionChanged.connect(lambda: select(self.selected()))
        QShortcut(QKeySequence(QKeySequence.StandardKey.Copy), q).activated.connect(self.copy)

    def fill(self, head, data, note=""):
        self.records.beginResetModel()
        self.head = head
        self.data = data
        self.records.endResetModel()
        self.note.setText(note)
        self.note.setVisible(bool(note))
        self.q.resizeColumnsToContents()

    def filter(self):
        self.proxy.setFilterFixedString(self.search.text())

    def selected(self):
        return [self.proxy.mapToSource(idx).row() for idx in self.q.selectionModel().selectedRows()]

    def highlight(self, ids):
        selected = QItemSelection()
        for i, (_, atoms) in enumerate(self.data):
            if ids.intersection(atoms):
                index = self.proxy.mapFromSource(self.records.index(i, 0))
                if index.isValid():
                    selected.select(index, index)
        sm = self.q.selectionModel()
        with QSignalBlocker(sm):
            sm.select(
                selected,
                QItemSelectionModel.SelectionFlag.ClearAndSelect
                | QItemSelectionModel.SelectionFlag.Rows,
            )

    def rows(self):
        sm = self.q.selectionModel()
        indices = sorted(sm.selectedRows(), key=lambda v: v.row()) or [
            self.proxy.index(i, 0) for i in range(self.proxy.rowCount())
        ]
        return [self.head] + [self.data[self.proxy.mapToSource(idx).row()][0] for idx in indices]

    def copy(self):
        QApplication.clipboard().setText("\n".join("\t".join(map(fmt, r)) for r in self.rows()))

    def export(self):
        data = self.rows()
        kind = self.format.currentIndex()
        if len(data) < 2:
            return
        try:
            if kind == 3:
                from materials_data_studio.tools.graph_waves import empty_document, make_wave
                from materials_data_studio.ui.plot_transfer_dialog import send_plot_document

                doc = empty_document()
                doc.current.waves = tuple(
                    make_wave(
                        f"col{i + 1}_" + "".join(a for a in h if a.isalnum()),
                        [fmt(v) for v in col]
                        if any(isinstance(v, str) for v in col)
                        else np.array(col, float),
                    )
                    for i, (h, *col) in enumerate(zip(*data, strict=False))
                )
                send_plot_document(self, doc)
                return
            ext = ["csv", "xlsx", "tex", "", "tsv"][kind]
            dest = QFileDialog.getSaveFileName(self, "Export", "structure." + ext, "*." + ext)[0]
            if not dest:
                return
            if kind == 1:
                excel(dest, data)
            elif kind in (0, 4):
                with open(dest, "w", newline="", encoding="utf-8-sig") as f:
                    csv.writer(f, delimiter="\t" if kind == 4 else ",").writerows(
                        [
                            [
                                (
                                    "'" + v
                                    if isinstance(v, str) and v.startswith(("=", "+", "-", "@"))
                                    else v
                                )
                                for v in r
                            ]
                            for r in data
                        ]
                    )
            else:

                def tex(v):
                    return "".join(("\\" if a in "&%$#_{}" else "") + a for a in fmt(v))

                Path(dest).write_text(
                    "\\begin{tabular}{"
                    + "l" * len(self.head)
                    + "}\n"
                    + "".join(" & ".join(map(tex, r)) + " \\\\\n" for r in data)
                    + "\\end{tabular}",
                    encoding="utf8",
                )
        except Exception as e:
            QMessageBox.warning(self, "Export", str(e))
