"""Shared outer-refinement policy for single and sequential fits."""

from threading import Event, get_ident

import numpy as np
import pytest

from materials_data_studio.modules.xrd import fullprof, gsas
from materials_data_studio.modules.xrd.gsas_controls import EngineDialog
from materials_data_studio.modules.xrd.peak_fitting.optimizer import FitCancelledError


@pytest.mark.parametrize("backend", ["FullProf", "GSAS-II"])
def test_outer_options_round_trip(qtbot, backend):
    options = dict(gsas.defaults(), backend=backend)
    dialog = EngineDialog(options, None)
    qtbot.addWidget(dialog)
    assert dialog.speed_mode.currentData() == "Standard"
    assert dialog.outer_limit.value() == 0
    dialog.outer_limit.setValue(21)
    dialog.speed_mode.setCurrentIndex(dialog.speed_mode.findData("High precision"))
    assert dialog.collect()
    assert dialog.options["speed_mode"] == "High precision"
    assert dialog.options["outer_limit"] == 21
    dialog.load_solver(options)
    assert dialog.speed_mode.currentData() == "Standard"
    assert dialog.outer_limit.value() == 0


@pytest.mark.parametrize("mode", ["Fast", "Standard", "High precision"])
def test_independent_probes_preserve_fixed_terms_and_output(monkeypatch, mode):
    x = np.linspace(10.0, 80.0, 201)
    u = (x - 45) / 35
    y = 3 + 2 * u + 0.5 * (2 * u * u - 1)
    options = dict(
        gsas.defaults(),
        Background=[0.0, 2.0, 0.0],
        background_seed=False,
        refine=["Background[0]", "Background[2]"],
        speed_mode=mode,
        outer_limit=15,
    )
    model = dict(cell=[4.0, 4.0, 4.0, 90.0, 90.0, 90.0], group="P m -3 m", system="cubic")
    cfg = dict(
        options=options,
        lam=1.54,
        zero=0.0,
        doublet=False,
        cycles=2,
        range=[10.0, 80.0],
        excluded=[],
        models=[model],
    )
    cfg["range"] = [10.0, 80.0]
    calls = []
    events = []
    owner = get_ident()

    def batch(folder, exe, context, p, x, y, weights, cancel, deadline):
        assert p["Background[1]"] == 2
        assert context["cycles"] == 2
        assert folder.is_dir()
        calls.append(folder)
        bg = fullprof.background(p, x, context["range"], options)
        return "test", [model["cell"]], dict(y=bg, bg=bg), True

    monkeypatch.setattr(fullprof, "batch", batch)
    monkeypatch.setattr(fullprof, "installation", lambda *_: None)
    summary, data = fullprof.execute(
        [], cfg, x, y, np.ones_like(x), Event(), lambda *_: events.append(get_ident())
    )
    assert summary["converged"]
    assert set(events) == {owner}
    assert summary["evaluations"] == len(set(calls)) == len(calls)
    assert all(not path.exists() for path in calls)
    np.testing.assert_allclose(data["y"], y, atol=1e-8)
    assert options["Background"] == [0.0, 2.0, 0.0]
    stop = Event()
    stop.set()
    with pytest.raises(FitCancelledError):
        fullprof.execute([], cfg, x, y, np.ones_like(x), stop)


def test_outer_budget():
    assert gsas.outer_step_limit({}, 20) == 20
    assert gsas.outer_step_limit({"speed_mode": "High precision"}, 20) == 40
    assert gsas.outer_step_limit({"speed_mode": "High precision", "outer_limit": 6}, 20) == 6
    with pytest.raises(ValueError):
        gsas.outer_step_limit({"outer_limit": -1}, 20)
