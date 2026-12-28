"""External file exchange without requiring either installed executable."""

import json
from types import SimpleNamespace

import numpy as np
import pytest
from tests.gui.test_xrd_peak_fitting_window import _state

from materials_data_studio.modules.xrd import engine_files as files
from materials_data_studio.modules.xrd import pcr_editor
from materials_data_studio.modules.xrd.engine_monitor import EngineMonitor
from materials_data_studio.modules.xrd.gsas_controls import EngineDialog
from materials_data_studio.modules.xrd.peak_fitting.fitting_window import XrdPeakFittingWindow
from materials_data_studio.modules.xrd.profile_options import PROFILES


@pytest.fixture
def window(qtbot):
    w = XrdPeakFittingWindow(_state(), apply_callback=lambda *_: None)
    qtbot.addWidget(w)
    w.engine.engine.setCurrentIndex(2)
    return w


@pytest.mark.parametrize("npr", PROFILES)
def test_pcr_roundtrip(window, npr):
    cfg = window.engine.file_context()
    opt = window.engine.value()
    opt.update(
        npr=npr,
        advanced=True,
        refine=["Cell", "U", "Zero"],
        background_type="pcr",
        bkpos=27,
        Background=[3.0, 2.0],
    )
    if npr == 7:
        opt.update(
            phase_profiles={"P1": {"stephens": True, "shift_mode": 1, "shift_axis": [1, 0, 0]}},
            rules={"P1.S400": {"value": 0.014, "refine": True}},
        )
    doc = files.document(cfg, opt)
    text = pcr_editor.render(doc, cfg)
    loaded = pcr_editor.parse(text, doc, cfg)
    assert loaded["values"]["U"] == pytest.approx(opt["values"]["U"])
    assert loaded["npr"] == npr
    assert loaded["bkpos"] == 27
    assert loaded["Background"][:2] == [3.0, 2.0]
    assert "U" in loaded["refine"]
    if npr == 7:
        assert loaded["rules"]["P1.S400"]["refine"]
        assert loaded["rules"]["P1.S400"]["value"] == 0.014
    with pytest.raises(ValueError):
        pcr_editor.parse(text[:100], doc, cfg)


@pytest.mark.parametrize("index", [1, 2])
def test_live_controls_and_checkpoint(window, qtbot, index):
    window.engine.engine.setCurrentIndex(index)
    dlg = EngineDialog(window.engine.value(), window.engine)
    qtbot.addWidget(dlg)
    assert "&&" in dlg.tabs.tabText(
        dlg.tabs.indexOf(dlg.profile_controls.parentWidget().parentWidget())
    )
    editor = dlg.files
    dlg.tabs.setCurrentWidget(editor)
    assert editor.draft
    if index == 2:
        text = editor.draft.replace("20 0.01", "13 0.01")
    else:
        text = editor.draft.replace("U:1.0", "U:2.7")
    editor.editor.setPlainText(text)
    editor.apply()
    assert not editor.dirty
    if index == 2:
        assert dlg.options["file_scan"]["cycles"] == 13
    else:
        assert float(dlg.entries["U"].text()) == 2.7
    context = editor.context()
    assert context is not None
    cfg, doc = context
    chk = files.checkpoint(doc)
    state = files.restore(chk, doc, cfg)
    assert state["file_scan"]["cycles"] == doc["cycles"]
    legacy = json.loads(chk)
    legacy.pop("phase_ids", None)
    assert files.restore(json.dumps(legacy), doc, cfg)["file_scan"] == state["file_scan"]
    bad = json.loads(chk)
    bad["groups"] = []
    with pytest.raises(ValueError):
        files.restore(json.dumps(bad), doc, cfg)


def test_output_cache(tmp_path):
    (tmp_path / "fit.out").write_bytes(b"FullProf")
    (tmp_path / "private.txt").write_bytes(b"never exported")
    data = files.capture(tmp_path, "FullProf")
    assert data == {"fit.out": b"FullProf"}
    fit = SimpleNamespace(
        x=np.arange(5),
        observed=np.arange(5),
        calculated=np.arange(5),
        statistics=SimpleNamespace(message="synthetic"),
    )
    files.remember(fit, data)
    assert files.outputs(fit) == data
    fit.observed[0] = 2
    assert not files.outputs(fit)


def test_internal_score_distinct():
    events = []
    reader = EngineMonitor("FullProf", 2, lambda _, m: events.append(m))
    reader.measured_rwp = True
    reader.iteration("Cycle", 1, 1200.0)
    assert "1200%" not in events[0]
    assert "internal Rwp 1200%" in reader.log()


@pytest.mark.parametrize("backend", ["GSAS-II", "FullProf"])
def test_sequential_checkpoint_requires_ordered_phase_identity(backend):
    from threading import Event

    from tests.xrd.test_sequential_le_bail import synthetic_series

    from materials_data_studio.modules.xrd.le_bail_phases import geometry, model_dataset
    from materials_data_studio.modules.xrd.sequential import configuration

    _, datasets, sequence = synthetic_series()
    phases = [geometry("Same label", "P m -3 m", [a, a, a, 90, 90, 90]) for a in (4.1, 4.3)]

    def context(models):
        options = sequence.strategy
        options.models = models
        options.gsas = {"backend": backend, "refine": [], "rules": {"P2.a": {"refine": True}}}
        cfg, _ = configuration(
            datasets[0], model_dataset(models[0]), options, sequence.patterns[0], [], Event()
        )
        return files.document(cfg, options.gsas), cfg

    doc, cfg = context(phases)
    saved = files.checkpoint(doc)
    assert files.restore(saved, doc, cfg)["rules"]["P2.a"]["value"] == pytest.approx(4.3)
    with pytest.raises(ValueError, match="phase"):
        files.restore(saved, *context(phases[::-1]))
    incomplete = json.loads(saved)
    incomplete.pop("phase_ids")
    with pytest.raises(ValueError, match="phase"):
        files.restore(json.dumps(incomplete), doc, cfg)
    with pytest.raises(ValueError, match="unique ID"):
        files.checkpoint(dict(doc, models=[phases[0], phases[0]]))
    legacy = json.loads(saved)
    legacy["format"] = "MDS-LeBail-1"
    legacy.pop("phase_ids", None)
    with pytest.raises(ValueError, match="phase"):
        files.restore(json.dumps(legacy), doc, cfg)
