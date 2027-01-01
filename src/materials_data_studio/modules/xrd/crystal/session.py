"""Versioned crystal documents and local editing history, independent of MDSS."""

import json
from copy import deepcopy
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
from PySide6.QtCore import QSignalBlocker, QTimer
from PySide6.QtWidgets import QFileDialog, QMessageBox

from materials_data_studio.core.recent_documents import remember_document
from materials_data_studio.core.startup_routing import CRYSTAL_SUFFIX

FORMAT = "MDS.Crystal"
LIMIT = 256 * 1024 * 1024
UI_KEYS = {"sidebar", "split", "vertical", "review", "diffraction"}


def write_file(path, records, index, density):
    """Replace only after a complete archive has been written."""
    temp = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
            with ZipFile(stream, "w", compression=ZIP_DEFLATED, compresslevel=3) as archive:
                pages = []
                for i, (state, xy) in enumerate(records):
                    page = dict(state)
                    if xy is not None:
                        data = np.column_stack(xy).astype("<f8", copy=False)
                        page["observed"] = True
                        archive.writestr(f"{i}.xy", data.tobytes())
                    pages.append(page)
                payload = dict(format=FORMAT, version=1, pages=pages, active=index, density=density)
                archive.writestr(
                    "manifest.json",
                    json.dumps(payload, allow_nan=False, ensure_ascii=False).encode(),
                )
                if sum(entry.file_size for entry in archive.infolist()) > LIMIT:
                    raise ValueError("Session exceeds 256 MiB")
        temp.replace(path)
    finally:
        if temp:
            temp.unlink(missing_ok=True)


def read_file(path):
    with ZipFile(path) as archive:
        if sum(entry.file_size for entry in archive.infolist()) > LIMIT:
            raise ValueError("Session exceeds 256 MiB")
        payload = json.loads(archive.read("manifest.json"))
        if payload["format"] != FORMAT or payload["version"] != 1:
            raise ValueError("Unsupported crystal session")
        records = []
        for i, state in enumerate(payload["pages"]):
            xy = None
            if state.pop("observed", False):
                data = np.frombuffer(archive.read(f"{i}.xy"), dtype="<f8").reshape(-1, 2)
                xy = (data[:, 0], data[:, 1])
            if (
                not isinstance(state["text"], str)
                or not isinstance(state["name"], str)
                or not 0.01 <= state["wave"] <= 10
            ):
                raise ValueError("Invalid structure data")
            if not 0 <= state["mode"] < 4 or not 0 <= state["method"] < 2:
                raise ValueError("Invalid display mode")
            bounds = np.asarray(state["bounds"], dtype=float)
            if (
                bounds.shape != (2, 3)
                or not np.isfinite(bounds).all()
                or np.any(bounds[1] <= bounds[0])
            ):
                raise ValueError("Invalid display bounds")
            if any(
                len(h) != 3 or not all(type(v) is int for v in h) or not any(h)
                for h in state["planes"]
            ):
                raise ValueError("Invalid plane")
            if state.get("uid") and any(st.get("uid") == state["uid"] for st, _ in records):
                raise ValueError("Duplicate structure ID")
            records.append((state, xy))
        return records, int(payload["active"]), int(payload["density"])


def equivalent(left, right):
    if len(left) != len(right):
        return False
    for (a, x), (b, y) in zip(left, right, strict=True):
        if x is not y or any(a.get(k) != b.get(k) for k in (a.keys() | b.keys()) - UI_KEYS):
            return False
    return True


class Session:
    def __init__(self, viewer):
        self.viewer = viewer
        self.path = None
        self.busy = False
        self.timer = QTimer(viewer)
        self.timer.setSingleShot(True)
        self.timer.setInterval(240)
        self.timer.timeout.connect(self.checkpoint)
        self.reset()

    def capture(self):
        w = self.viewer
        return [(deepcopy(w.page(i).state()), w.page(i).observed) for i in range(w.pages.count())]

    def reset(self):
        self.timer.stop()
        self.current = self.capture()
        self.clean = self.current
        self.past = []
        self.future = []
        self.active = self.viewer.pages.currentIndex()
        self.update()

    def update(self):
        w = self.viewer
        w.undo_action.setEnabled(bool(self.past or self.timer.isActive()))
        w.redo_action.setEnabled(bool(self.future))
        name = (self.path.name + " — ") if self.path else ""
        w.setWindowTitle(name + "Crystal Structure Viewer[*]")
        w.setWindowModified(self.timer.isActive() or not equivalent(self.current, self.clean))

    def changed(self):
        if not self.busy:
            first = not self.timer.isActive()
            self.timer.start()
            if first:
                self.update()

    def checkpoint(self):
        if self.busy:
            return
        self.timer.stop()
        records = self.capture()
        if not equivalent(records, self.current):
            self.past.append((self.current, self.active))
            self.past = self.past[-50:]
            self.future.clear()
        self.current = records
        self.active = self.viewer.pages.currentIndex()
        self.update()

    def dirty(self):
        self.checkpoint()
        return not equivalent(self.current, self.clean)

    def step(self, redo=False):
        self.checkpoint()
        src, dst = (self.future, self.past) if redo else (self.past, self.future)
        if not src:
            return
        records, index = src[-1]
        self.apply(records, index, reuse=True)
        src.pop()
        dst.append((self.current, self.active))
        self.current = self.capture()
        self.active = index
        self.update()

    def apply(self, records, index, reuse=False):
        from .viewer import Page

        w = self.viewer
        self.busy = True
        created = []
        old = [w.page(i) for i in range(w.pages.count())]
        existing = {p.uid: p for p in old} if reuse else {}
        target = []
        sizes = w.split.session_sizes()
        try:
            for state, xy in records:
                page = existing.get(state.get("uid"))
                if page is None or page.c.text != state["text"] or page.observed is not xy:
                    page = Page(w, state["name"], state["text"], float(state["wave"]), xy)
                    created.append(page)
                    if state.get("uid"):
                        page.uid = state["uid"]
                    page.restore(deepcopy(state))
                elif not equivalent([(page.state(), xy)], [(state, xy)]):
                    page.restore(deepcopy(state))
                target.append(page)
        except Exception:
            for p in created:
                w.dispose_page(p)
            w.split.restore_session_sizes(sizes)
            raise
        finally:
            self.busy = False
        self.busy = True
        try:
            w.search.clear()
            with QSignalBlocker(w.pages), QSignalBlocker(w.datasets):
                w.datasets.clear()
                for p in old:
                    w.pages.removeWidget(p)
                    w.settings.removeWidget(p.right)
                    if p not in target:
                        w.dispose_page(p)
                for p in target:
                    w.attach_page(p)
                w.pages.setCurrentIndex(min(max(0, index), len(target) - 1))
            w.activate(w.pages.currentIndex())
        finally:
            self.busy = False

    def confirm(self):
        from .viewer import t

        if not self.dirty():
            return True
        b = QMessageBox.StandardButton
        answer = QMessageBox.question(
            self.viewer,
            "Crystal Structure Viewer",
            t("Save the crystal session?|結晶構造セッションを保存しますか？"),
            b.Save | b.Discard | b.Cancel,
            b.Save,
        )
        return answer == b.Discard or (answer == b.Save and self.save())

    def new(self):
        if self.confirm():
            self.apply([], -1)
            self.path = None
            self.reset()

    def save(self, path=None, *, save_as=False):
        from .viewer import t

        w = self.viewer
        if path is None and (self.path is None or save_as):
            name, _ = QFileDialog.getSaveFileName(
                w,
                t("Save crystal session|結晶構造セッションを保存"),
                str(self.path or "structure.mdsc"),
                "MDS Crystal (*.mdsc)",
            )
            if not name:
                return False
            path = Path(name)
        target = path or self.path
        if target is None:
            return False
        dest = Path(target)
        if dest.suffix.lower() != CRYSTAL_SUFFIX:
            dest = Path(str(dest) + CRYSTAL_SUFFIX)
        try:
            for i in range(w.pages.count()):
                page = w.page(i)
                if page.lab.slide.isActive() or "preview" in page.lab.pending:
                    raise ValueError(
                        t(
                            "Wait for the preview to finish before saving.|プレビューの完了後に保存してください。"
                        )
                    )
                if page.bounds_timer.isActive():
                    page.crop()
                if page.wave != page.wavelength.value():
                    page.recalculate()
            self.checkpoint()
            write_file(dest, self.current, self.active, w.density.currentIndex())
        except Exception as exc:
            QMessageBox.warning(w, "Crystal Structure Viewer", str(exc))
            return False
        self.path = dest
        self.clean = self.current
        self.update()
        remember_document(dest)
        return True

    def open(self, path=None, *, quiet=False):
        from .viewer import t

        w = self.viewer
        if path is None:
            name, _ = QFileDialog.getOpenFileName(
                w, t("Open crystal session|結晶構造セッションを開く"), "", "MDS Crystal (*.mdsc)"
            )
            if not name:
                return False
            path = Path(name)
        try:
            records, index, density = read_file(path)
            # Reconnect only to the exact phase in the same analysis project.
            from ..peak_fitting.configuration import phase_document

            project = getattr(w.analysis_host or w.parentWidget(), "state", None)
            phases = {
                d.dataset_id: d
                for d in getattr(project, "datasets", [])
                if d.metadata.get("is_simulated_phase")
            }
            for record, _ in records:
                phase = phases.get(record.get("key"))
                if phase is None or phase_document(phase).edited_text != record["text"]:
                    record["key"] = ""
            if not self.confirm():
                return False
            self.apply(records, index)
            w.density.setCurrentIndex(density)
        except Exception as exc:
            if not quiet:
                QMessageBox.warning(w, "Crystal Structure Viewer", str(exc))
            return False
        self.path = Path(path)
        self.reset()
        remember_document(self.path)
        return True
