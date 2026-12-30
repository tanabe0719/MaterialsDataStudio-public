"""Session-scoped sample operations. No GUI dependency or copied measurements."""

from __future__ import annotations

import math
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import numpy as np

from .analysis_workflows import result_rows
from .exceptions import CifValidationError
from .models import ModuleType
from .processing import invalidate_results
from .sample_registry import DIMENSIONS

FIELDS = (
    "id",
    "name",
    "formula",
    "nominal",
    "measured",
    "molar_mass_g_mol",
    "shape",
    *DIMENSIONS,
    "density_g_cm3",
    "orientation",
    "direction",
    "date",
    "tags",
    "batch",
    "series",
    "parent",
    "notes",
)
STEPS = ("method", "materials", "temperature_K", "hours", "atmosphere", "pressure_MPa", "annealing")
NUMBERS = (*DIMENSIONS, "density_g_cm3", "molar_mass_g_mol")
GEOMETRY = dict(zip(DIMENSIONS[1:], ("width_cm", "thickness_cm", "length_cm"), strict=True))


def registry(state):
    return state.axis_settings.get("sample_registry", {})


def record(sample, action):
    sample.setdefault("uuid", uuid4().hex)
    sample.setdefault("history", []).append(
        [datetime.now(UTC).isoformat(timespec="seconds"), action]
    )


def members(state, ids):
    return [d for d in state.datasets if d.metadata.get("sample_id") in ids]


def update(state, old, fields):
    from materials_data_studio.modules.mpms.formula import calculate_molar_mass

    items = state.axis_settings.setdefault("sample_registry", {})
    key = fields["id"].strip()
    if not key or (key != old and key in items):
        raise ValueError("Missing or duplicate ID / IDが空欄または重複しています")
    previous = items[old] if old else {"conditions": {}}
    data: dict[str, Any] = dict(previous)
    for k in FIELDS[1:]:
        if k not in fields:
            continue
        value = str(fields[k]).strip()
        if k in NUMBERS:
            if not value:
                data.pop(k, None)
                continue
            number = float(value)
            if not math.isfinite(number) or number <= 0:
                raise ValueError(k)
            data[k] = number
        else:
            data[k] = value
    if "molar_mass_g_mol" not in fields and previous.get("formula") != data.get("formula"):
        data.pop("molar_mass_g_mol", None)
    if data.get("formula") and not data.get("molar_mass_g_mol"):
        try:
            data["molar_mass_g_mol"] = calculate_molar_mass(data["formula"])
        except ValueError:
            # Non-stoichiometric compositions can still identify a sample.
            data.pop("molar_mass_g_mol", None)
    parent = data.get("parent")
    seen = {old, key}
    while parent:
        if parent in seen or parent not in items:
            raise ValueError("Invalid parent / 親試料の指定が不正です")
        seen.add(parent)
        parent = items[parent].get("parent")
    if old and old != key:
        del items[old]
        for child in items.values():
            if child.get("parent") == old:
                child["parent"] = key
        for d in members(state, {old}):
            d.metadata["sample_id"] = key
    changed = [k for k in FIELDS[1:] if previous.get(k) != data.get(k)]
    record(
        data,
        f"{old or '+'} → {key} "
        + ", ".join(f"{k}: {previous.get(k, '')} → {data.get(k, '')}" for k in changed),
    )
    items[key] = data
    for d in members(state, {key}):
        d.metadata["sample_uuid"] = data["uuid"]
    state.modified = True
    return key


def family_id(d):
    return d.metadata.get("measurement_parent") or d.metadata.get("phase_parent") or d.dataset_id


def link(state, roots, key):
    items = registry(state)
    if key and key not in items:
        raise ValueError(key)
    for d in state.datasets:
        if family_id(d) not in roots:
            continue
        old = d.metadata.get("sample_id")
        if old == key:
            continue
        if old in items:
            record(items[old], "− " + d.display_name)
        for k in ("sample_uuid", "sample_id", "sample_defaults", "registry_fields"):
            d.metadata.pop(k, None)
        if key:
            record(items[key], "+ " + d.display_name)
            d.metadata.update(sample_id=key, sample_uuid=items[key]["uuid"])
    state.modified = True


def remove_samples(state, keys):
    items = registry(state)
    if not keys or any(k not in items for k in keys):
        raise ValueError("Select a sample / 試料を選択してください")
    link(state, {family_id(d) for d in members(state, keys)}, None)
    for k in keys:
        del items[k]
    for sample in items.values():
        if sample.get("parent") in keys:
            record(sample, "− parent " + sample["parent"])
            sample["parent"] = ""


def suggest(dataset, items):
    names = [v.get("sample_name", "") for v in dataset.metadata.get("bridges", {}).values()]
    header = dataset.metadata.get("header") or {}
    names.append(str(header.get("title", "")))
    if dataset.source_bytes and dataset.module_type != ModuleType.XRD:
        import csv

        for line in dataset.source_bytes[:32768].decode("utf-8", "replace").splitlines():
            if line.strip().lower() == "[data]":
                break
            if "sample" in line.casefold() or "info, name" in line.casefold():
                cells = next(csv.reader([line]))
                if len(cells) > 2 and cells[1].strip().lower() in {
                    "sample",
                    "sample name",
                    "name",
                    "sampleid",
                    "sample_id",
                }:
                    names.append(cells[2])
    text = " ".join(
        (
            *names,
            dataset.display_name,
            str(dataset.metadata.get("sample_name", "")),
            str(dataset.metadata.get("sample_id", "")),
            str(dataset.source_filename).replace("\\", "/").split("/")[-1],
        )
    ).casefold()
    return [
        k
        for k, v in items.items()
        if any(s and s.casefold() in text for s in (k, v.get("name", "")))
    ]


def propagate(state, key, fields):
    sample = registry(state)[key]
    changes = []
    for d in members(state, {key}):
        m = d.metadata
        if m.get("fit_model"):
            continue
        changed = []
        for field in fields:
            if field not in sample:
                continue
            if field in GEOMETRY:
                for bridge in m.get("bridge_settings", {}).values():
                    if (
                        bridge.get("kind") == "resistance"
                        and bridge.get(GEOMETRY[field]) != sample[field] / 10
                    ):
                        bridge[GEOMETRY[field]] = sample[field] / 10
                        changed.append(field)
            elif d.module_type == ModuleType.MPMS or m.get("ppms_kind") == "heat_capacity":
                dest = (
                    ("sample_weight_mg" if d.module_type == ModuleType.MPMS else "sample_mass_mg")
                    if field == "mass_mg"
                    else field
                )
                if m.get(dest) != sample[field]:
                    m[dest] = sample[field]
                    changed.append(field)
        if changed:
            if m.get("sample_mass_mg") and m.get("molar_mass_g_mol"):
                m["sample_moles"] = m["sample_mass_mg"] * 0.001 / m["molar_mass_g_mol"]
            if "molar_mass_g_mol" in changed:
                m["molar_mass_confirmed"] = True
            m["registry_fields"] = list(dict.fromkeys([*m.get("registry_fields", []), *changed]))
            if "mass_mg" in changed:
                m["mass_source"] = "Sample Dashboard"
            if "molar_mass_g_mol" in changed:
                m["molar_mass_source"] = "Sample Dashboard"
            affected = {
                name: result
                for name, result in d.analysis_results.items()
                if not (
                    isinstance(result, dict)
                    and result.get("vertical_source") == "raw"
                    and set(changed) <= GEOMETRY.keys()
                )
            }
            if affected:
                retained = {k: v for k, v in d.analysis_results.items() if k not in affected}
                d.analysis_results = affected
                invalidate_results(d, "Sample " + ", ".join(set(changed)))
                d.analysis_results.update(retained)
                if not retained:
                    d.processed_data.clear()
                else:
                    for name in affected:
                        if "_bridge_" in name:
                            method, b = name.split("_bridge_")
                            d.processed_data.pop(f"bridge_{b}_{method}_fit", None)
                    d.processed_data.pop("transport_fit_residual", None)
                changes.append(d)
            record(sample, d.display_name + " ← " + ", ".join(set(changed)))
    state.modified = True
    return changes


def properties(sample, datasets) -> Iterator[dict[str, Any]]:
    for d in datasets:
        for row in result_rows([d], include_stale=True):
            value = row["value"]
            if type(value) not in (int, float) or not math.isfinite(value):
                continue
            result = d.analysis_results.get(row["method"], {})
            valid = (
                row["status"] == "Current"
                and not result.get("stale")
                and result.get("valid") is not False
                and result.get("converged") is not False
                and result.get("success") is not False
                and not result.get("invalid")
                and str(result.get("status", "")).lower()
                not in {"failed", "invalid", "review required", "stale"}
            )
            key = row["parameter"]
            if key.endswith(("_error", "_err")) or "_error_" in key:
                continue
            if "curie_weiss" in row["method"]:
                row["unit"] = {
                    "mu_eff_calc": "µB/f.u.",
                    "c": "emu K/mol/Oe",
                    "chi0": "emu/mol/Oe",
                }.get(key, row["unit"])
            if "debye_einstein" in row["method"]:
                if key.startswith("theta_"):
                    row["unit"] = "K"
                if key == "gamma":
                    row["unit"] = "J mol^-1 K^-2"
            if key == "prefactor" and "vertical_source" in result:
                row["unit"] = "Ω" if result["vertical_source"] == "raw" else "Ω cm"
            if key.startswith(("maximum_k", "minimum_k", "t_min", "t_max")):
                row["unit"] = "K"
            row["conditions"] += (
                " "
                + str(d.metadata.get("measurement_conditions", {}))
                + " "
                + str(d.metadata.get("measurement_branch", {}).get("name", ""))
            )
            yield dict(
                row,
                origin="Analysis",
                eligible=valid,
                ref=d.dataset_id + "/" + row["method"] + "/" + row["parameter"],
            )
        text = d.metadata.get("edited_cif")
        if text:
            from pathlib import Path

            from materials_data_studio.modules.xrd.cif_backend import CifDocument, extract_cell
            from materials_data_studio.modules.xrd.sequential import cell_volume

            try:
                cell = extract_cell(CifDocument(Path(), text, text))
                values = {k: getattr(cell, k) for k in ("a", "b", "c", "alpha", "beta", "gamma")}
                values["volume"] = cell_volume(values)
            except (ValueError, RuntimeError, AttributeError, CifValidationError):
                continue
            for k, v in values.items():
                if not math.isfinite(v):
                    continue
                yield dict(
                    parameter=k,
                    value=v,
                    unit="Å³" if k == "volume" else "Å" if len(k) == 1 else "°",
                    dataset=d.display_name,
                    method="CIF",
                    origin="CIF",
                    eligible=True,
                    ref=d.dataset_id + "/CIF/" + k,
                )
    yield from sample.get("properties", [])


def curve(d):
    a, m = d.raw_data, d.metadata
    branch = m.get("measurement_branch", {})
    if m.get("phase_parent"):
        return None
    if "intensity" in a and "x" in a:
        axis = m.get("source_axis", "two_theta")
        name = {
            "two_theta": "2θ (°)",
            "d_spacing": "d (Å)",
            "inverse_d": "1/d (Å⁻¹)",
            "q": "Q (Å⁻¹)",
            "tof": "TOF",
        }.get(axis, axis)
        return (
            str(name or axis),
            "Intensity (" + str(m.get("intensity_unit", "counts")) + ")",
            a["x"],
            a["intensity"],
        )
    if "temperature_k" not in a:
        return None
    field = branch.get("mode") in ("mh", "rho_h")
    x = a["field_oe" if field else "temperature_k"]
    xlabel = "H (Oe)" if field else "T (K)"
    if "moment_emu" in a:
        if (
            not field
            and np.any(a["field_oe"] != 0)
            and m.get("molar_mass_g_mol")
            and m.get("sample_weight_mg")
        ):
            from materials_data_studio.modules.mpms.mt_analysis import calculate_susceptibility

            chi, _ = calculate_susceptibility(
                a["moment_emu"],
                a["field_oe"],
                sample_weight_mg=m["sample_weight_mg"],
                molar_mass_g_mol=m["molar_mass_g_mol"],
            )
            return xlabel, "χ (emu/mol/Oe)", x, chi
        return xlabel, "M (emu)", x, a["moment_emu"]
    if "cp_raw_uj_k" in a:
        from materials_data_studio.modules.ppms.heat_capacity import (
            average_adjacent_heat_capacity,
            convert_to_molar_heat_capacity,
        )

        values = a
        if branch.get("average_pairs", True):
            if "averaged_temperature_k" in d.processed_data:
                values = {
                    k.removeprefix("averaged_"): v
                    for k, v in d.processed_data.items()
                    if k.startswith("averaged_")
                }
            else:
                values = average_adjacent_heat_capacity(
                    x, {k: v for k, v in a.items() if k != "temperature_k" and v.shape == x.shape}
                )
        cp = values["cp_raw_uj_k"]
        if m.get("sample_mass_mg") and m.get("molar_mass_g_mol"):
            cp, _ = convert_to_molar_heat_capacity(
                cp,
                values.get("cp_raw_error_uj_k", np.full_like(cp, np.nan)),
                sample_mass_mg=m["sample_mass_mg"],
                molar_mass_g_mol=m["molar_mass_g_mol"],
            )
            return xlabel, "Cp (J/mol/K)", values["temperature_k"], cp
        return xlabel, "Cp (µJ/K)", values["temperature_k"], cp
    b = branch.get("bridge")
    setting = m.get("bridge_settings", {}).get(str(b), {})
    data = a.get(f"bridge_{b}_{setting.get('source')}")
    if data is not None:
        from materials_data_studio.modules.ppms.resistivity import (
            geometry_factor,
            source_resistivity_to_ohm_cm,
        )

        if setting.get("kind") == "resistivity":
            data = source_resistivity_to_ohm_cm(data, setting["unit"])
        elif setting.get("kind") != "resistance":
            # A bridge without a known source unit cannot be converted safely.
            return None
        elif all(setting.get(k, 0) > 0 for k in GEOMETRY.values()):
            data = data * geometry_factor(
                "width_thickness_length", **{k: setting[k] for k in GEOMETRY.values()}
            )
        else:
            return xlabel, "R (Ω)", x, data
        return xlabel, "ρ (Ω cm)", x, data
    return None
