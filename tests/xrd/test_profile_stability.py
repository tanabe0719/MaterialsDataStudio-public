"""Regression checks for angular broadening and constrained external fits."""

from threading import Event

import numpy as np
import pytest

from materials_data_studio.modules.xrd import fullprof, gsas
from materials_data_studio.modules.xrd.peak_fitting.optimizer import profile_mismatch


def test_fullprof_physical_bounds():
    cfg = dict(options=gsas.defaults(), cell_bounds={"P1.a": (3.9, 4.3)})
    assert fullprof._bounds("P1.a", cfg) == (3.9, 4.3)
    assert fullprof._bounds("Mustrain[0]", cfg)[0] == 0
    assert fullprof._bounds("SH/L", cfg)[0] == 0
    assert fullprof._bounds("HStrain[0]", cfg)[0] < 0
    cfg["options"]["Mustrain model"] = "generalized"
    assert fullprof._bounds("Mustrain[4]", cfg)[0] < 0


def test_low_signal_refit_at_physical_limit(monkeypatch):
    options = gsas.defaults()
    options.update(
        refine=["Cell", "SH/L"],
        peaks=[[25.0, 2.0, 0.1, 0.1]],
        debye=[[0.3, 2.0, 0.1]],
        Background=[0.5],
    )
    options["values"]["SH/L"] = 0.01
    x = np.arange(10.0, 90.0)
    y = np.full_like(x, 2.0)
    cfg = dict(options=options, cycles=10, range=[10.0, 89.0], excluded=[])
    calls = []

    def worker(paths, payload, x, y, weights, *args):
        opt = payload["options"]
        calls.append(opt)
        assert opt["peaks"][0][1] == 200.0
        assert opt["debye"][0][0] == 30.0
        assert opt["Background"] == [50.0]
        np.testing.assert_allclose(weights, 1e-4)
        value = -0.001 if "SH/L" in opt["refine"] else opt["values"]["SH/L"]
        return dict(
            params={
                "SH/L": value,
                "Peak 1 intensity": 200.0,
                "Debye 1 A": 30.0,
                "Background[0]": 50.0,
            },
            warnings=[],
        ), dict(y=y.copy(), bg=y / 4, refs=np.ones((1, 10)))

    monkeypatch.setattr(gsas, "_run_worker", worker)
    info, data = gsas.execute([], cfg, x, y, np.ones_like(x), Event())
    assert len(calls) == 2 and calls[-1]["refine"] == ["Cell"]
    assert info["held"] == ["SH/L"] and info["warnings"]
    assert info["params"] == {
        "SH/L": 0.002,
        "Peak 1 intensity": 2.0,
        "Debye 1 A": 0.3,
        "Background[0]": 0.5,
    }
    np.testing.assert_allclose(data["y"], y)
    np.testing.assert_allclose(data["bg"], 0.5)
    np.testing.assert_allclose(data["refs"][0, 8:], 0.01)
    assert options["values"]["SH/L"] == 0.01 and options["Background"] == [0.5]


def test_size_seed_and_width_diagnostics():
    x = np.linspace(10.0, 90.0, 8001)
    mask = x > 10.0
    pos = np.arange(20.0, 85.0, 10.0)

    def peaks(widths):
        return sum(
            np.exp(-4 * np.log(2) * ((x - a) / w) ** 2) for a, w in zip(pos, widths, strict=True)
        )

    y = peaks(np.full_like(pos, 0.35))
    broad = peaks(np.linspace(0.15, 0.6, len(pos)))
    assert profile_mismatch(x, broad, y, mask)
    assert not profile_mismatch(x, y, y, mask)
    assert not profile_mismatch(x, broad, y, x < 40)
    opt = gsas.defaults()
    opt["refine"] = ["Size"]
    payload = dict(options=opt, doublet=False, models=[{}], zero=0.0, lam=1.540598)
    from scipy.special import voigt_profile

    y = np.zeros_like(x)
    for angle in pos:
        theta = np.deg2rad(angle / 2)
        sigma = np.sqrt(20 + np.tan(theta) ** 2) / 100
        gamma = np.rad2deg(1.540598e-4 / (0.045 * np.cos(theta))) / 2
        y += voigt_profile(x - angle, sigma, gamma)
    assert gsas._size_start(payload, x, y, mask) == pytest.approx(0.045, abs=0.002)
    assert gsas._size_start(dict(payload, doublet=True), x, y, mask) is None
    opt["Size"] = [0.3]
    assert gsas._size_start(payload, x, y, mask) is None
    opt["Size"] = [10.0]
    opt["refine"] = []
    assert gsas._size_start(payload, x, y, mask) is None


def test_invalid_profile_seeds_do_not_propagate():
    from types import SimpleNamespace

    options = gsas.defaults()
    params = {
        name: SimpleNamespace(value=value)
        for name, value in {
            "SH/L": -0.003,
            "Mustrain[0]": -4.0,
            "P2.Size[0]": -1.0,
            "HStrain[0]": -1e-5,
        }.items()
    }
    seeded = gsas.seed(options, params)
    assert seeded["values"]["SH/L"] == options["values"]["SH/L"]
    assert seeded["Mustrain"] == options["Mustrain"]
    assert seeded["phase_seeds"] == {}
    assert seeded["HStrain"] == [-1e-5]
