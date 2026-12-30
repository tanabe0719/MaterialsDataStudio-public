"""Regression tests for shared external Le Bail controls and numerical constraints."""

from types import SimpleNamespace

import pytest

from materials_data_studio.modules.xrd import fullprof, gsas
from materials_data_studio.modules.xrd.fullprof_profile import phase_values
from materials_data_studio.modules.xrd.profile_options import (
    PROFILES,
    compile_gsas,
    key_of,
    plan,
    read_resolution,
    stephens,
)


def payload() -> dict:
    model = dict(group="P m -3 m", system="cubic", cell=[4.0, 4.0, 4.0, 90.0, 90.0, 90.0])
    return dict(
        models=[model], options=gsas.defaults(), lam=1.54, zero=0.0, doublet=False, cycles=8
    )


def test_ties_and_intersection():
    rows = {
        "x": {"value": 2, "min": 0, "refine": True},
        "y": {"link": "x", "factor": -2, "offset": 6, "min": 1, "max": 4},
    }
    values = {"x": 0, "y": 0}
    result = plan(rows, values, {})
    assert (result["x"]["lo"], result["x"]["hi"]) == (1.0, 2.5)
    assert result["y"]["value"] == 2
    assert not result["y"]["free"]
    for bad in [
        {"link": "x"},
        {"link": "y"},
        {"link": "z"},
        {"value": 12},
        {"value": float("nan")},
    ]:
        with pytest.raises(ValueError):
            plan({**rows, "x": bad}, values, {})


def test_resolution():
    assert read_resolution("Type:PXC;U:1;V:-2;W:3;Lam:1.54", False)["V"] == -2
    assert read_resolution("! IRESO=2\n1 2 3 0 0 0", True)["mode"] == 2
    assert read_resolution("2\n10 1 2\n20 3 4", True)["mode"] == 4
    for text, fp in [
        ("Type:PXC;U:0;U:1;V:1;W:1", False),
        ("2\n20 1 2\n10 3 4", True),
        ("1 2 nan 0 0 0", True),
    ]:
        with pytest.raises(ValueError):
            read_resolution(text, fp)


def test_phase_widths_and_seeds():
    cfg = payload()
    cfg["models"] *= 2
    o = cfg["options"]
    o.update(
        advanced=True,
        phase_profiles={"P1": {"Size model": "uniaxial", "Size": [1.0, 2.0]}},
        phase_seeds={"P2": {"Size": [0.25]}},
        rules={"P2.Size[0]": {"refine": True}, "P1.Size[1]": {"value": 1.5}},
    )
    p = fullprof.coefficients(cfg)
    assert p["Size[1]"] == 2.0
    assert phase_values(p, 1)["Size[0]"] == 0.25
    assert "Size[1]" not in phase_values(p, 1)
    assert compile_gsas(cfg)["terms"]["P1.Size[1]"]["value"] == 1.5
    updated = gsas.seed(
        o,
        {
            k: SimpleNamespace(value=v)
            for k, v in {"Size[0]": 1.2, "Size[1]": 1.5, "P2.Size[0]": 0.35}.items()
        },
    )
    assert updated["Size"] == [10.0]
    assert updated["phase_profiles"]["P1"]["Size"] == [1.2, 1.5]
    assert updated["rules"]["P2.Size[0]"]["value"] == 0.35
    assert o["rules"]["P2.Size[0]"] == {"refine": True}


def test_phase_selection():
    cfg = payload()
    opt = cfg["options"]
    opt.update(advanced=True, refine=["Mustrain"], rules={"P1.Mustrain[0]": {"refine": False}})
    assert not gsas.selected_flag(opt, "Mustrain[0]")
    assert gsas.selected_flag(opt, "P2.Mustrain[0]")
    assert gsas.changed_options(opt, "PA1", True)["rules"]["P1.PA1"]["refine"]
    assert key_of("S400") == "P1.S400"
    opt["rules"]["P1.HStrain[0]"] = {"value": 0.001}
    assert compile_gsas(cfg)["terms"]["P1.HStrain[0]"]["value"] == 0.001
    opt["phase_profiles"] = {"P2": {}}
    for func in (fullprof.coefficients, compile_gsas):
        with pytest.raises(ValueError, match="phase numbers"):
            func(cfg)


@pytest.mark.parametrize("code", PROFILES)
def test_function_parameters(code):
    cfg = payload()
    cfg["options"].update(advanced=True, npr=code)
    terms = fullprof.coefficients(cfg)
    assert ("P1.EtaR" in terms) == (code == 11)
    assert ("P1.Size mix" in terms) == (code == 7)
    assert ("P1.Eta0" in terms) == (code in (5, 6, 11))


def test_native_coefficients():
    cfg = payload()
    cfg["options"].update(
        advanced=True, phase_profiles={"P1": {"shift_mode": 1, "stephens": True}}, fcj=True
    )
    assert {
        "P1." + k for k in ("PA4", "S_L", "D_L", "S400", "S220", "Xi", "SHF1")
    } <= fullprof.coefficients(cfg).keys()
    assert stephens("P m -3 m") == (14, ["S400", "S220"])
    assert len(stephens("P 1")[1]) == 15


@pytest.mark.parametrize("backend", ["FullProf", "GSAS-II"])
def test_editor_roundtrip(qtbot, backend):
    from materials_data_studio.modules.xrd.gsas_controls import EngineDialog

    opt = gsas.defaults()
    opt.update(
        backend=backend,
        advanced=True,
        rules={
            "P1.Size mix": {"refine": True, "value": 0.4},
            "P1.Mustrain mix": {"link": "P1.Size mix"},
        },
    )
    dlg = EngineDialog(opt, None)
    qtbot.addWidget(dlg)
    editor = dlg.profile_controls
    editor.size_model.setCurrentText("uniaxial")
    editor.size_values.setText("0.4, 0.3")
    editor.phase.setValue(2)
    editor.phase.setValue(1)
    assert dlg.collect()
    assert dlg.options["rules"]["P1.Mustrain mix"]["link"] == "P1.Size mix"
    assert dlg.options["phase_profiles"]["P1"]["Size"] == [0.4, 0.3]
    editor.load(dlg.options)
    assert editor.size_model.currentText() == "uniaxial"
