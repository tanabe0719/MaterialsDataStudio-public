"""Validate and apply the sample registry used by the analysis workbench."""

from __future__ import annotations

import copy
import json
import math
from typing import Any

from materials_data_studio.core.models import Dataset, ModuleType
from materials_data_studio.core.processing import invalidate_results
from materials_data_studio.core.project_state import ProjectState
from materials_data_studio.modules.mpms.formula import calculate_molar_mass

DIMENSIONS = ("mass_mg", "width_mm", "thickness_mm", "contact_length_mm")
SAMPLE_FIELDS = ("id", "formula", *DIMENSIONS, "notes", "conditions")


def parse_registry(rows: list[dict[str, str]]) -> dict[str, dict[str, Any]]:
    registry: dict[str, dict[str, Any]] = {}
    for row in rows:
        values = {key: row[key].strip() for key in SAMPLE_FIELDS}
        sample_id = values["id"]
        if not sample_id or sample_id in registry:
            raise ValueError("Sample IDs must be nonempty and unique")
        conditions = json.loads(values["conditions"] or "{}")
        if not isinstance(conditions, dict) or any(not isinstance(v, (str, int, float, bool)) for v in conditions.values()):
            raise ValueError("Conditions must be a JSON object of scalar values")
        if any(isinstance(v, (int, float)) and not math.isfinite(v) for v in conditions.values()):
            raise ValueError("Numeric conditions must be finite")
        sample = {"formula": values["formula"], "notes": values["notes"], "conditions": conditions}
        for key in DIMENSIONS:
            if values[key]:
                number = float(values[key])
                if not math.isfinite(number) or number <= 0:
                    raise ValueError("Mass and dimensions must be positive")
                sample[key] = number
        if values["formula"]:
            sample["molar_mass_g_mol"] = calculate_molar_mass(values["formula"])
        registry[sample_id] = sample
    return registry


def apply_registry(state: ProjectState, datasets: list[Dataset], registry: dict[str, dict[str, Any]],
                   sample_id: str | None, *, override: bool = False) -> None:
    from uuid import uuid4
    existing = state.axis_settings.get("sample_registry", {})
    removed=existing.keys()-registry.keys()
    if any(key in removed and (item.get("history") or item.get("steps") or item.get("properties") or item.get("files")) for key,item in existing.items()):
        raise ValueError("Rename or delete managed samples in Sample Dashboard / 試料IDの変更・削除は試料ダッシュボードから行ってください")
    for dataset in state.datasets:
        if dataset.metadata.get("sample_id") in removed:
            for field in ("sample_id","sample_uuid","sample_defaults"):
                dataset.metadata.pop(field,None)
    for key, data in registry.items():
        previous = existing.get(key, {})
        for field, value in previous.items():
            if field not in SAMPLE_FIELDS and (field != "molar_mass_g_mol" or previous.get("formula") == data.get("formula")):
                data[field] = value
        data.setdefault("uuid",uuid4().hex)
    sample = registry[sample_id] if sample_id else None
    state.axis_settings["sample_registry"] = registry
    if sample is not None:
        from .sample_dashboard import family_id
        roots={family_id(d) for d in datasets}
        linked=[d for d in state.datasets if family_id(d) in roots]
        seen={d.dataset_id for d in linked}
        for dataset in [*linked, *(d for d in datasets if d.dataset_id not in seen)]:
            dataset.metadata["sample_id"] = sample_id
            if sample.get("uuid"):
                dataset.metadata["sample_uuid"] = sample["uuid"]
            dataset.metadata["sample_defaults"] = copy.deepcopy({k:v for k,v in sample.items() if k in (*SAMPLE_FIELDS, "molar_mass_g_mol")})
            dataset.metadata["measurement_conditions"] = copy.deepcopy(sample["conditions"])
            if override:
                invalidate_results(dataset, "Sample defaults explicitly applied")
                for key in ("formula", "molar_mass_g_mol"):
                    if key in sample:
                        dataset.metadata[key] = sample[key]
                if "mass_mg" in sample:
                    dataset.metadata.update(sample_mass_mg=sample["mass_mg"], sample_weight_mg=sample["mass_mg"])
                    if sample.get("molar_mass_g_mol"):
                        dataset.metadata["sample_moles"] = sample["mass_mg"] * 1e-3 / sample["molar_mass_g_mol"]
                for setting in dataset.metadata.get("bridge_settings", {}).values():
                    for source_key, target_key in (("width_mm", "width_cm"), ("thickness_mm", "thickness_cm"), ("contact_length_mm", "length_cm")):
                        if source_key in sample:
                            setting[target_key] = sample[source_key] / 10
                if dataset.module_type == ModuleType.MPMS or dataset.metadata.get("ppms_kind") == "heat_capacity":
                    from materials_data_studio.core.measurement_branches import share_sample
                    share_sample(state, dataset)
    state.modified = True
