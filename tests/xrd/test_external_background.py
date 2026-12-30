"""External background model and shared inspector regressions."""

import numpy as np
import pytest

from materials_data_studio.modules.xrd import gsas
from materials_data_studio.modules.xrd.external_background import (
    FP_MODELS,
    MODELS,
    basis,
    free_indices,
    prepare,
    read_table,
    table_baseline,
)
from materials_data_studio.modules.xrd.gsas_controls import EngineDialog


@pytest.mark.parametrize("fp", [True, False])
def test_degree_flags_and_roundtrip(qtbot, fp):
    options = gsas.defaults()
    if fp:
        options["backend"] = "FullProf"
    dialog = EngineDialog(options, None)
    qtbot.addWidget(dialog)
    editor = dialog.background_editor
    editor.degree.setValue(5)
    assert len(editor.rows) == 6
    assert all(entry.text() == "0" for _, entry, _ in editor.rows)
    editor.check_all(True)
    editor.rows[2][1].setText("1.23")
    editor.rows[2][2].setChecked(False)
    assert dialog.collect()
    assert free_indices(dialog.options) == [0, 1, 3, 4, 5]
    editor.check_all(False)
    editor.load(dialog.options)
    assert not editor.rows[2][2].isChecked()
    assert float(editor.rows[2][1].text()) == 1.23
    editor.check_all(True)
    assert dialog.collect() and "Background" in dialog.options["refine"]
    editor.check_all(False)
    assert dialog.collect() and not free_indices(dialog.options)


@pytest.mark.parametrize("mode", list(MODELS) + list(FP_MODELS))
def test_basis_and_fixed_terms(mode):
    x = np.linspace(10.0, 80.0, 801)
    options = dict(
        Background=[0.0, 1.0, 0.0, 0.0],
        background_type=mode,
        refine=["Background[0]", "Background[2]"],
        background_nodes=[10.0, 25.0, 47.0, 80.0],
        background_radii=[1.5],
    )
    design = basis(x, (10, 80), 1.54, options)
    target = design @ np.array([4.0, 1.0, 2.0, 0.0])
    target[410:420] += 1000
    cfg = {"range": [10.0, 80.0], "lam": 1.54, "options": options, "excluded": [(45.0, 48.0)]}
    seeded = prepare(cfg, x, target, np.ones_like(x))
    np.testing.assert_allclose(seeded["options"]["Background"], [4.0, 1.0, 2.0, 0.0], atol=1e-7)
    assert options["Background"] == [0.0, 1.0, 0.0, 0.0]
    assert prepare(seeded, x, target, np.ones_like(x)) is seeded


def test_background_table():
    table = read_table("10 1 12\n2 3 4")
    assert table == read_table("header\n10,2\n11,3\n12,4")
    x = np.array([10.0, 10.5, 12.0])
    np.testing.assert_allclose(
        table_baseline({"background_table": table}, x, x > 0), [2.0, 2.5, 4.0]
    )
    with pytest.raises(ValueError):
        read_table("10 1\n10 2")
    with pytest.raises(ValueError):
        table_baseline({"background_table": table}, x + 1, x > 0)


@pytest.mark.parametrize("scale,noise", [(0.01, 0.5), (1.0, 5.0), (1000.0, 8.0)])
def test_initial_alignment_with_three_impurities(scale, noise):
    from types import SimpleNamespace

    x = np.linspace(10, 90, 4001)
    y = (
        40
        + 120 * np.exp(-(x - 10) / 14)
        + 25 * np.sin(x / 14) ** 2
        + 30 * np.exp(-(((x - 58) / 6) ** 2))
    )
    y += np.random.default_rng(11).normal(0, noise, x.size)
    wavelength = 1.540598
    for a in (4.0, 3.61, 5.17, 4.36):
        for k in (1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 12):
            position = np.degrees(2 * np.arcsin(wavelength * np.sqrt(k) / (2 * a)))
            y += (400 if a == 4 else 80) * np.exp(-(((x - position) / 0.072) ** 2))
    y *= scale
    model = dict(cell=[4.1] * 3 + [90.0] * 3, group="P m -3 m")
    cfg = dict(options={"refine": ["Cell"]}, models=[model], lam=wavelength, zero=0.0)
    p = {"a": SimpleNamespace(value=4.1, lower=3.9, upper=4.3)}
    mask = (x < 55) | (x > 57)
    assert gsas._initial_scale(cfg, p, x, y, mask) * 4.1 == pytest.approx(4.0, abs=0.002)
    assert gsas._initial_scale(cfg, p, x, y, x < 30) == 1.0
    p["a"].lower = 4.05
    assert gsas._initial_scale(cfg, p, x, y, mask) == 1.0
    p["a"].lower = 3.9
    assert gsas._initial_scale(dict(cfg, options={"refine": ["Zero"]}), p, x, y, mask) == 1.0
    assert gsas._initial_scale(dict(cfg, models=[model, model]), p, x, y, mask) == 1.0


def test_result_table_can_fix_one_term_after_refine_all():
    options = dict(Background=[0.0] * 4, refine=["Background", "Zero"])
    options["refine"] = gsas.changed_flags(options, "Background[1]", False)
    assert free_indices(options) == [0, 2, 3]
    options["refine"] = gsas.changed_flags(options, "Background[1]", True)
    assert options["refine"] == ["Background", "Zero"]
    assert "Background[1]" in gsas.parameter_flags(options)
