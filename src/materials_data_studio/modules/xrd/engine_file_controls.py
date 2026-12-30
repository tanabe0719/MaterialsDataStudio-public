"""File interchange shared by both external refinement dialogs."""

from pathlib import Path

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from materials_data_studio.ui.localization import tr

from . import engine_files as files
from . import pcr_editor


class EngineFiles(QWidget):
    def __init__(self, dialog, selector):
        super().__init__()
        self.dialog = dialog
        self.selector = selector
        self.fp = dialog.fp
        self.suffix = "pcr" if self.fp else "instprm"
        self.editor = QPlainTextEdit()
        self.editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.editor.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.editor.setAccessibleName(tr("Engine file"))
        self.listing = QComboBox()
        self.listing.addItem(tr("Editable input") + " (." + self.suffix + ")")
        self.result = (getattr(selector, "file_result", None) or (lambda: None))()
        self.outputs = files.outputs(self.result)
        if ("fit.pcr" in self.outputs) != self.fp:
            self.outputs = {}
        self.listing.addItems(list(self.outputs))
        self.listing.currentIndexChanged.connect(self.select)
        layout = QVBoxLayout(self)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)

        def button(title, fn, bar):
            widget = QPushButton(tr(title))
            widget.setAutoDefault(False)
            widget.clicked.connect(lambda: self.run(fn))
            bar.addWidget(widget)
            return widget

        button("Open…", self.open, buttons)
        button("From controls", self.refresh, buttons)
        self.apply_button = button("Apply to controls", self.apply, buttons)
        button("Save as…", self.save, buttons)
        self.note = QLabel(
            tr(
                "Classic Jbt=2 PCR · shared widths. Use CHK for all MDS settings."
                if self.fp
                else "PXC instrument parameters · GPX projects are export only."
            )
        )
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        layout.addWidget(self.listing)
        layout.addWidget(self.editor, 1)
        self.scan = QLabel()
        self.scan.setWordWrap(True)
        layout.addWidget(self.scan)
        bottom = QHBoxLayout()
        layout.addLayout(bottom)
        button("Open checkpoint…", self.load_checkpoint, bottom)
        button("Save checkpoint…", self.save_checkpoint, bottom)
        button("Use window range and cycles", self.clear_scan, bottom)
        self.load_scan(dialog.options)
        self.draft = ""
        self.dirty = False
        self.editor.textChanged.connect(self.changed)

    def changed(self):
        if not self.listing.currentIndex():
            self.draft = self.editor.toPlainText()
            self.dirty = True

    def run(self, fn):
        try:
            fn()
        except (
            OSError,
            ValueError,
            TypeError,
            IndexError,
            KeyError,
            AttributeError,
            RuntimeError,
            AssertionError,
            OverflowError,
        ) as exc:
            QMessageBox.warning(self, self.dialog.backend, tr(str(exc)))

    def select(self, index):
        self.editor.setReadOnly(bool(index))
        self.apply_button.setEnabled(not index)
        self.editor.blockSignals(True)
        if index:
            name = self.listing.currentText()
            blob = self.outputs[name]
            if name.endswith(".gpx"):
                text = tr("Binary project · use Save as…")
            else:
                text = blob[:512000].decode("utf-8", "replace")
                if len(blob) > 512000:
                    text += "\n" + tr("Preview truncated. Save exports the complete file.")
        else:
            text = self.draft
        self.editor.setPlainText(text)
        self.editor.blockSignals(False)

    def load_scan(self, opt):
        self.file_scan = opt.get("file_scan")
        s = self.file_scan
        self.scan.setText(
            (
                tr("Imported overrides")
                + " · 2θ "
                + str(s["range"])
                + " · "
                + tr("Cycles")
                + " "
                + str(s["cycles"])
                + " · "
                + str(s["excluded"])
            )
            if s
            else tr("Range and cycles follow the window.")
        )

    def clear_scan(self):
        self.load_scan({})

    def context(self):
        if not self.dialog.collect():
            return None
        if not getattr(self.selector, "file_context", None):
            raise ValueError(tr("Select a pattern first."))
        config = self.selector.file_context()
        return config, files.document(config, self.dialog.options)

    def discard(self):
        return (
            not self.dirty
            or QMessageBox.question(
                self,
                self.dialog.backend,
                tr("Discard unapplied text changes?"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        )

    def refresh(self):
        if not self.discard():
            return
        if ctx := self.context():
            cfg, doc = ctx
            self.listing.setCurrentIndex(0)
            self.editor.setPlainText(
                pcr_editor.render(doc, cfg) if self.fp else files.instrument_text(doc)
            )
            self.dirty = False

    def read(self, suffix):
        path, _ = QFileDialog.getOpenFileName(self, tr("Open…"), "", "*." + suffix)
        if not path:
            return None
        if Path(path).stat().st_size > 8 * 1024**2:
            raise ValueError("File exceeds 8 MiB")
        return Path(path).read_text(encoding="utf-8-sig")

    def open(self):
        if self.discard() and (text := self.read(self.suffix)):
            self.listing.setCurrentIndex(0)
            self.editor.setPlainText(text)

    def install(self, opt):
        from dataclasses import replace

        files.apply_scan(replace(self.selector.file_context(), gsas=opt))
        old = self.dialog.options
        try:
            self.dialog.options = opt
            self.dialog.load_options(opt)
            if not self.dialog.collect():
                raise ValueError(tr("Check the imported settings."))
        except Exception:
            self.dialog.options = old
            self.dialog.load_options(old)
            raise
        self.dirty = False

    def apply(self):
        if ctx := self.context():
            cfg, doc = ctx
            self.install(
                pcr_editor.parse(self.draft, doc, cfg)
                if self.fp
                else files.load_instrument(self.draft, doc)
            )

    def write(self, name, data):
        path, _ = QFileDialog.getSaveFileName(self, tr("Save as…"), name, "*" + Path(name).suffix)
        if path:
            target = Path(path)
            if not target.suffix and Path(name).suffix:
                target = target.with_suffix(Path(name).suffix)
                if target.exists():
                    raise ValueError(tr("Select the existing file explicitly to replace it."))
            target.write_bytes(data)

    def save(self):
        if self.listing.currentIndex():
            name = self.listing.currentText()
            self.write(name, self.outputs[name])
        else:
            if not self.draft:
                self.refresh()
            if self.draft:
                self.write("fit." + self.suffix, self.draft.encode())

    def load_checkpoint(self):
        if self.discard() and (text := self.read("chk")) and (ctx := self.context()):
            cfg, doc = ctx
            self.install(files.restore(text, doc, cfg))
            self.refresh()

    def save_checkpoint(self):
        if self.dirty:
            raise ValueError(tr("Apply the text changes first."))
        if ctx := self.context():
            _, doc = ctx
            fit = self.result if self.outputs else None
            if (
                fit
                and QMessageBox.question(
                    self, self.dialog.backend, tr("Use the selected fit as the starting point?")
                )
                != QMessageBox.StandardButton.Yes
            ):
                fit = None
            self.write("fit.chk", files.checkpoint(doc, fit).encode())
