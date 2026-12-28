"""Quality cuts are reversible branch views over the complete file."""

import math

import numpy as np

from .measurement_branches import root_dataset
from .processing import invalidate_results


def channel(dataset):
    branch = dataset.metadata.get("measurement_branch", {})
    if not branch or dataset.metadata.get("fit_model"):
        return "", ""
    if "bridge" in branch:
        b = branch["bridge"]
        return f"bridge_{b}_excitation", f"Bridge {b} Excitation (µA)"
    if dataset.metadata.get("ppms_kind") == "heat_capacity":
        return "sample_coupling", "Sample Coupling (%)"
    return "long_reg_fit", "Long Reg Fit"


def set_cutoff(state, dataset, limit):
    key, _ = channel(dataset)
    parent = root_dataset(state, dataset)
    if not key or key not in parent.raw_data or parent is dataset:
        raise ValueError("Quality channel unavailable")
    branch = dataset.metadata["measurement_branch"]
    selected = slice(int(branch["start"]), int(branch["stop"]) + 1)
    quality = parent.raw_data[key][selected]
    if limit is not None and not math.isfinite(limit):
        raise ValueError("Invalid threshold")
    mask = None if limit is None else np.isfinite(quality) & (quality > limit)
    if mask is not None and not mask.any():
        raise ValueError("No points remain / 有効な測定点が残りません")
    arrays = {}
    for name, data in parent.raw_data.items():
        if data.ndim and len(data) == len(parent.raw_data[key]):
            data = data[selected]
            if mask is not None:
                data = data[mask]
                data.setflags(write=False)
        arrays[name] = data
    if dataset.analysis_results:
        invalidate_results(dataset, "Quality cutoff changed")
    from .processing import record_operation

    record_operation(dataset, "quality_cutoff", {"column": key, "minimum_exclusive": limit})
    dataset.raw_data = arrays
    dataset.processed_data.clear()
    dataset.metadata["quality_cutoff"] = limit
    dataset.metadata.pop("averaging_revision", None)
    # Index overrides refer to the unfiltered sample order. Preserve them
    # separately until the original rows are restored.
    if limit is not None:
        dataset.metadata.setdefault(
            "pre_cutoff_bounds", dataset.metadata.get("manual_segment_bounds", {})
        )
        dataset.metadata["manual_segment_bounds"] = {}
    elif "pre_cutoff_bounds" in dataset.metadata:
        dataset.metadata["manual_segment_bounds"] = dataset.metadata.pop("pre_cutoff_bounds")
    state.modified = True
