"""Select a destination only when transferring to an existing Graph Editor."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QFormLayout, QWidget

from materials_data_studio.ui.localization import translate_tree

if TYPE_CHECKING:
    from materials_data_studio.tools.graph_window import GraphEditorWindow


class PlotTransferDialog(QDialog):
    def __init__(
        self, targets: list[GraphEditorWindow], parent: QWidget, *, has_graph: bool = True, has_traces: bool = True
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Send to Graph Editor")
        self.targets = targets
        form = QFormLayout(self)
        self.mode = QComboBox()
        self.mode.setProperty("mdsTranslateItems", True)
        self.mode.addItem("New Graph Document", "new")
        if has_graph:
            self.mode.addItem("Add graph and waves to document", "graph")
        if has_traces:
            self.mode.addItem("Append traces to existing graph", "traces")
        self.mode.addItem("Add waves only", "waves")
        form.addRow("Destination", self.mode)
        self.target = QComboBox()
        for window in targets:
            self.target.addItem(window.windowTitle())
        form.addRow("Graph Document", self.target)
        self.graph = QComboBox()
        form.addRow("Graph", self.graph)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self.mode.currentIndexChanged.connect(self._sync)
        self.target.currentIndexChanged.connect(self._sync)
        self._sync()
        translate_tree(self)

    def _sync(self) -> None:
        mode = self.mode.currentData()
        self.target.setEnabled(mode != "new")
        self.graph.setEnabled(mode == "traces")
        self.graph.clear()
        window = self.targets[self.target.currentIndex()]
        if window.editor is not None:
            self.graph.addItems([graph.name for graph in window.editor.document.current.graphs
                                 if graph.window_kind == "Graph" and not graph.swap_xy])
        ok = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok is not None:
            ok.setEnabled(mode != "traces" or self.graph.count() > 0)


def send_plot_document(parent: QWidget, document: Any, open_graph: Any = None) -> None:
    from shiboken6 import isValid

    from materials_data_studio.ui.workspace_controller import workspace_controller
    manager = workspace_controller()
    targets: list[Any] = manager.live("graph") if manager is not None else []
    if open_graph is None:
        if manager is None:
            raise ValueError("Graph Editor workspace is unavailable.")

        def new_graph(doc):
            target = manager.open_workspace("graph", new=True)
            target.bind_graph_document(doc)

        open_graph = new_graph

    if not targets:
        open_graph(document)
        return

    from materials_data_studio.tools.workspace_transfer import merge_plot
    graphs = document.current.graphs
    dialog = PlotTransferDialog(
        targets, parent,
        has_graph=any(graph.traces or graph.images or graph.contours or graph.drawings for graph in graphs),
        has_traces=bool(graphs and graphs[0].traces),
    )
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    mode = str(dialog.mode.currentData())
    target = targets[dialog.target.currentIndex()]
    graph = dialog.graph.currentText()
    dialog.deleteLater()
    if not accepted:
        return
    if mode == "new":
        open_graph(document)
    elif isValid(target) and target.isVisible():
        if target.command_workspace.is_running():
            raise ValueError("Wait for the target Graph Editor procedure to finish.")
        target.command_workspace.flush()
        if target.editor is None:
            from materials_data_studio.tools.graph_waves import empty_document
            blank = empty_document()
            after = merge_plot(blank, document, mode=mode, graph_name=graph)
            target.bind_graph_document(blank)
        else:
            after = merge_plot(target.editor.document, document, mode=mode, graph_name=graph)
        editor = target.editor
        if editor is None:
            raise ValueError("The selected graph document is no longer open.")
        editor.commit(editor.document.current, after, "Import plot from Materials Analysis")
        target._state_changed()
        if manager is not None:
            manager.bring_forward(target)
    else:
        raise ValueError("The selected graph document is no longer open.")
