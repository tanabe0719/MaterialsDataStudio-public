"""Synthetic data only; exercise file/branch/session and registry boundaries."""

import numpy as np
import pytest

from materials_data_studio.core import sample_dashboard as dashboard
from materials_data_studio.core.measurement_branches import apply_branches, automatic_branches
from materials_data_studio.core.models import Dataset, ModuleType
from materials_data_studio.core.project_state import ProjectState
from materials_data_studio.core.quality_filter import set_cutoff
from materials_data_studio.core.session import load_session, save_session
from materials_data_studio.modules.mpms.parser import parse_mpms_dc
from materials_data_studio.modules.ppms.heat_capacity_parser import parse_heat_capacity_text
from materials_data_studio.modules.ppms.resistivity_parser import parse_resistivity_text


def test_mpms_optional_quality(tmp_path):
    path = tmp_path / "sim.dat"
    path.write_text(
        "INFO, WEIGHT, 1\n[Data]\nTime,Magnetic Field,Temperature,Long Moment,Long Reg Fit\n"
        "0,100,10,1,0.75\n1,100,11,2,\n2,100,12,3,0.99\n"
    )
    parsed = parse_mpms_dc(path)
    np.testing.assert_allclose(parsed.long_reg_fit, [0.75, np.nan, 0.99])
    assert parsed.valid_rows == 3


@pytest.mark.parametrize("kind", ["mpms", "heat_capacity", "resistivity"])
def test_cutoff_roundtrip(tmp_path, kind):
    raw = {"temperature_k": np.arange(6.0) + 1, "field_oe": np.full(6, 100.0)}
    meta = {}
    if kind == "mpms":
        raw.update(moment_emu=np.ones(6), long_reg_fit=np.arange(6.0))
    elif kind == "heat_capacity":
        text = "[Header]\n[Data]\nField,Sample Temp,Samp HC,Sample Coupling (%)\n" + "".join(
            f"100,{i + 1},1,{i}\n" for i in range(6)
        )
        parsed = parse_heat_capacity_text(text)
        raw.update(cp_raw_uj_k=parsed.heat_capacity_uj_k, sample_coupling=parsed.sample_coupling)
        meta["ppms_kind"] = kind
    else:
        text = (
            "[Header]\n[Data]\nTemperature,Magnetic Field,Bridge 1 Resistance (Ohms),Bridge 1 Excitation (uA),Bridge 2 Excitation (uA),Bridge 3 Excitation (uA)\n"
            + "".join(f"{i + 1},100,1,{i},{i + 1},{i + 2}\n" for i in range(6))
        )
        values = parse_resistivity_text(text).bridge_data
        for i in (1, 2, 3):
            np.testing.assert_equal(values[i]["excitation"], np.arange(6.0) + i - 1)
        raw.update(
            bridge_1_excitation=values[1]["excitation"], bridge_1_resistance=values[1]["resistance"]
        )
        meta.update(
            ppms_kind=kind,
            bridges={"1": {"available": True}},
            bridge_settings={"1": {"source": "resistance"}},
        )
    root = Dataset(
        "test", ModuleType.MPMS if kind == "mpms" else ModuleType.PPMS, raw, metadata=meta
    )
    state = ProjectState([root])
    apply_branches(state, root, automatic_branches(root))
    child = state.datasets[1]
    child.analysis_results["test"] = {"value": 1}
    child.metadata["manual_segment_bounds"] = {"0": [1, 4]}
    set_cutoff(state, child, 2)
    assert child.metadata["manual_segment_bounds"] == {}
    assert not child.analysis_results
    assert not child.raw_data["temperature_k"].flags.writeable
    np.testing.assert_equal(child.raw_data["temperature_k"], [4, 5, 6])
    with pytest.raises(ValueError):
        set_cutoff(state, child, 5)
    path = tmp_path / "session.mdss"
    save_session(state, path)
    restored = load_session(path)
    child = restored.datasets[1]
    np.testing.assert_equal(child.raw_data["temperature_k"], [4, 5, 6])
    set_cutoff(restored, child, None)
    assert child.metadata["manual_segment_bounds"] == {"0": [1, 4]}
    np.testing.assert_equal(child.raw_data["temperature_k"], raw["temperature_k"])


def test_sample_rename_and_stale(tmp_path):
    ds = Dataset(
        "measurement",
        ModuleType.MPMS,
        {"temperature_k": np.arange(4.0)},
        metadata={"sample_weight_mg": 2},
    )
    state = ProjectState([ds])
    dashboard.update(state, None, dict(id="a", mass_mg=4))
    dashboard.update(state, None, dict(id="b", parent="a"))
    uid = dashboard.registry(state)["a"]["uuid"]
    dashboard.link(state, {ds.dataset_id}, "a")
    assert ds.metadata["sample_weight_mg"] == 2
    dashboard.update(state, "a", dict(id="c"))
    assert dashboard.registry(state)["b"]["parent"] == "c"
    assert ds.metadata["sample_id"] == "c" and ds.metadata["sample_uuid"] == uid
    with pytest.raises(ValueError):
        dashboard.update(state, "c", dict(id="c", parent="b"))
    ds.analysis_results["test"] = {"value": 5, "converged": False}
    assert not any(p["eligible"] for p in dashboard.properties({}, [ds]))
    dashboard.propagate(state, "c", ["mass_mg"])
    assert ds.metadata["sample_weight_mg"] == 4 and not ds.analysis_results
    path = tmp_path / "sample.mdss"
    save_session(state, path)
    assert dashboard.registry(load_session(path))["c"]["uuid"] == uid

    restored = load_session(path)
    dashboard.remove_samples(restored, {"c"})
    assert dashboard.registry(restored)["b"]["parent"] == ""
    assert "sample_id" not in restored.datasets[0].metadata
    np.testing.assert_equal(restored.datasets[0].raw_data["temperature_k"], np.arange(4.0))
