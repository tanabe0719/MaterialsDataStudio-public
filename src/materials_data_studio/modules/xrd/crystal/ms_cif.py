"""Deliberately narrow P1 (3+1)D reader. Never silently strip unsupported functions."""

import json
import re
from typing import Any

import gemmi
import numpy as np


def number(value):
    v = gemmi.cif.as_number(value)
    if not np.isfinite(v):
        raise ValueError("Missing modulation coefficient")
    return float(v)


def extract(text):
    if not re.search(
        r"(?im)^\s*_(?:cell[_.]wave_vector|atom_site_.*fourier|space_group_ssg|symmetry_ssg|cell_modulation_dimension\s+1)",
        text,
    ):
        return text, None
    b = gemmi.cif.read_string(text).sole_block()
    error = "Unsupported superspace CIF · require P1, one q, identity and fractional sin/cos · 未対応の超空間対称性または変調関数"
    tags = {}
    remove = []
    item: Any
    for item in b:
        names = [item.pair[0]] if item.pair else list(item.loop.tags) if item.loop else []
        special = False
        for tag in names:
            k = tag.lower().replace(".", "_")
            if re.search(
                "crenel|sawtooth|special_func|rigid_group|modulation_flag|axes_description", k
            ):
                raise ValueError(error)
            if re.search("fourier|wave_vector|ssg|modulation|subsystem|superspace", k):
                if not re.fullmatch(
                    r"_(cell_modulation_dimension|cell_wave_vector_(seq_id|[xyz])|(?:space_group|symmetry)_ssg_(?:name|symop_id|symop_algebraic|symop_operation_xyz)|atom_site_(?:displace|occ)_fourier_(?:atom_site_label|axis|wave_vector_seq_id|param_sin|param_cos))",
                    k,
                ):
                    raise ValueError(error + " · " + tag)
                special = True
                tags[k] = list(b.find_values(tag))
        if special:
            if any(k.lower().replace(".", "_") not in tags for k in names):
                raise ValueError(error)
            remove.append(item)
    if tags.get("_cell_modulation_dimension", ["1"]) != ["1"]:
        raise ValueError(error)
    for key, values in tags.items():
        if "ssg" not in key or key.endswith("_id"):
            continue
        for raw in values:
            op = gemmi.cif.as_string(raw).lower().replace(" ", "")
            if key.endswith("name"):
                if not re.fullmatch(r"p1(?:\([^)]*\))?0?", op):
                    raise ValueError(error)
            elif op not in ["x1,x2,x3,x4", "x,y,z,t", "x,y,z,x4"]:
                raise ValueError(error)
    axes = [tags.get("_cell_wave_vector_" + a, []) for a in "xyz"]
    if any(len(v) != 1 for v in axes):
        raise ValueError(error)
    q = [number(v[0]) for v in axes]
    seq = tags.get("_cell_wave_vector_seq_id", ["1"])[0]
    terms = {}
    seen = set()
    for kind in ("occ", "displace"):
        prefix = "_atom_site_" + kind + "_fourier_"
        labels = tags.get(prefix + "atom_site_label", [])
        if not labels and any(k.startswith(prefix) for k in tags):
            raise ValueError(error)
        for i, name in enumerate(labels):
            site = gemmi.cif.as_string(name)
            if tags.get(prefix + "wave_vector_seq_id", [seq] * len(labels))[i] != seq:
                raise ValueError(error)
            axis = gemmi.cif.as_string(tags.get(prefix + "axis", ["-"] * len(labels))[i]).lower()
            if (site, kind, axis) in seen:
                raise ValueError(error)
            seen.add((site, kind, axis))
            term = terms.setdefault(
                site, dict(site=site, n=1, A=[0.0] * 3, B=[0.0] * 3, C=0.0, D=0.0)
            )
            for k, a, d in [("sin", "A", "C"), ("cos", "B", "D")]:
                val = number(tags.get(prefix + "param_" + k, ["0"] * len(labels))[i])
                if kind == "occ":
                    term[d] = val
                else:
                    term[a][["x", "y", "z"].index(axis)] = val
    for item in remove:
        item.erase()
    if not b.find_value("_space_group_name_H-M_alt") and not b.find_value(
        "_symmetry_space_group_name_H-M"
    ):
        if b.find_value("_space_group_IT_number") not in (None, "1") or not any(
            "ssg" in k for k in tags
        ):
            raise ValueError(error)
        b.set_pair("_space_group_name_H-M_alt", "'P 1'")
    from .geometry import model, operations
    from .modulation import coefficients

    avg = b.as_string()
    if len(operations(avg)) != 1 or model(avg).group.replace(" ", "") != "P1":
        raise ValueError(error)
    raw = json.dumps(list(terms.values()), separators=(",", ":"))
    coefficients(model(avg), raw)
    return avg, (" ".join(map(str, q)), raw)
