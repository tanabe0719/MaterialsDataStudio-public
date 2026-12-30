"""Shared external profile configuration. Phase numbers follow the ordered phase list."""

import math
import re

import numpy as np

PROFILES = {
    7: "TCH pseudo-Voigt",
    0: "Gaussian",
    1: "Lorentzian",
    2: "Modified Lorentzian 1",
    3: "Modified Lorentzian 2",
    5: "Pseudo-Voigt",
    6: "Pearson VII",
    11: "Split pseudo-Voigt",
}
AXES = ("a", "b", "c", "alpha", "beta", "gamma")
MIX = ("Size mix", "Mustrain mix")
FP_KEYS = (
    "PA1",
    "PA2",
    "PA3",
    "PA4",
    "S_L",
    "D_L",
    "IG",
    "Eta0",
    "Eta slope",
    "Ur",
    "Vr",
    "Wr",
    "EtaR",
    "SlopeR",
    "SHF1",
    "Xi",
)
STEPS = {
    "triclinic": (1, "400 040 004 220 202 022 211 121 112 301 310 130 103 013 031"),
    "monoclinic": (2, "400 040 004 220 202 022 121 301 103"),
    "orthorhombic": (3, "400 040 004 220 202 022"),
    "tetragonal": (5, "400 004 220 202"),
    "hexagonal": (12, "400 004 112"),
    "trigonal": (9, "400 004 112"),
    "cubic": (14, "400 220"),
}


def stephens(group):
    import gemmi

    sg = gemmi.SpaceGroup(group)
    if sg.ext == "R":
        return (6 if sg.point_group_hm() in ("3", "-3") else 7), ["S400", "S004", "S112", "S211"]
    code, terms = STEPS[sg.crystal_system_str()]
    if sg.point_group_hm() in ("4", "-4", "4/m", "6", "-6", "6/m", "23", "m-3"):
        code -= 1
    if code == 9:
        if sg.point_group_hm() in ("3", "-3"):
            code = 8
        elif sg.number in (149, 151, 153, 157, 159, 162, 163):
            code = 10
    if code == 2:
        if sg.monoclinic_unique_axis() == "c":
            code, terms = -2, "400 040 004 220 202 022 112 310 130"
        elif sg.monoclinic_unique_axis() != "b":
            raise ValueError("Use unique axis b or c for FullProf Stephens strain")
    return code, ["S" + s for s in terms.split()]


def phase_options(opt, i):
    return {**opt, **opt.get("phase_profiles", {}).get(f"P{i + 1}", {})}


def key_of(name: str) -> str:
    return (
        name
        if name.startswith("P") and "." in name
        else (
            "P1." + name
            if name in AXES
            or name in MIX
            or name in FP_KEYS
            or re.fullmatch(r"S[0-4]{3}", name)
            or name.startswith(("Size[", "Mustrain[", "HStrain["))
            else name
        )
    )


def bounds(name):
    label = name.split(".")[-1]
    if label in MIX or label in ("Xi", "EtaR"):
        return 0.0, 1.0
    if label in ("S_L", "D_L", "IG", "SH/L", "BF mult"):
        return 0.0, np.inf
    if label in ("a", "b", "c", "Lam", "W", "Wr", "I(L2)/I(L1)"):
        return 1.0e-10, np.inf
    if label in AXES:
        return 1.0e-8, 179.999999
    return -np.inf, np.inf


def plan(rules, initial, limits):
    """Compile validated equality/affine constraints; no expression evaluation."""
    params = {}
    for key, row in rules.items():
        if key not in initial:
            raise ValueError(f"Unavailable profile term: {key}")
        start = row.get("value")
        value = float(initial[key] if start is None else start)
        lo, hi = limits.get(key, bounds(key))
        if row.get("min") is not None:
            lo = max(lo, float(row["min"]))
        if row.get("max") is not None:
            hi = min(hi, float(row["max"]))
        ref = row.get("link", "")
        if not math.isfinite(value) or not lo < hi or (not ref and not lo <= value <= hi):
            raise ValueError(f"Check starting value and bounds for {key}")
        params[key] = dict(
            value=value,
            lo=lo,
            hi=hi,
            ref=ref,
            free=bool(row.get("refine")) and not ref,
            factor=float(row.get("factor", 1)),
            offset=float(row.get("offset", 0)),
        )
    for key, row in params.items():
        if ref := row["ref"]:
            base = params.get(ref)
            a, b = row["factor"], row["offset"]
            if not base or base["ref"] or not a or not np.isfinite([a, b]).all():
                raise ValueError(f"Link {key} to an independent parameter")
            lo, hi = sorted(((row["lo"] - b) / a, (row["hi"] - b) / a))
            base["lo"] = max(base["lo"], lo)
            base["hi"] = min(base["hi"], hi)
            if base["lo"] >= base["hi"] or not base["lo"] <= base["value"] <= base["hi"]:
                raise ValueError(f"Incompatible bounds on {key} and {ref}")
            row["value"] = base["value"] * a + b
    return params


def read_resolution(text, fp):
    if not fp:
        fields = {}
        for line in text.splitlines():
            line = line.split("#")[0]
            for part in line.split(";"):
                k, sep, v = part.strip().partition(":")
                if sep and k in (
                    "Type",
                    "U",
                    "V",
                    "W",
                    "X",
                    "Y",
                    "Z",
                    "SH/L",
                    "Zero",
                    "Lam",
                    "Lam1",
                    "Lam2",
                    "I(L2)/I(L1)",
                ):
                    if k in fields:
                        raise ValueError("Select a single instrument bank")
                    fields[k] = v.strip() if k == "Type" else float(v)
        if (
            fields.pop("Type", "") != "PXC"
            or not {"U", "V", "W"} <= fields.keys()
            or not all(map(math.isfinite, fields.values()))
        ):
            raise ValueError("Expected one PXC .instprm bank with U, V, W")
        return fields
    rows = [
        [float(v) for v in line.split("!")[0].split()]
        for line in text.splitlines()
        if line.split("!")[0].strip()
    ]
    if not rows or not all(math.isfinite(v) for row in rows for v in row):
        raise ValueError("Invalid IRF")
    if len(rows) == 1 and len(rows[0]) == 6:
        m = re.search(r"I?RESO?\s*=\s*(\d+)", text, re.I)
        typ = int(m[1]) if m else 1
        if typ in (1, 2, 3):
            return dict(mode=typ, rows=rows)
    if (
        len(rows) > 2
        and rows[0] == [len(rows) - 1]
        and all(len(row) == 3 for row in rows[1:])
        and np.all(np.diff(np.array(rows[1:])[:, 0]) > 0)
        and np.min(np.array(rows[1:])[:, 1:]) >= 0
    ):
        return dict(mode=4, rows=rows)
    raise ValueError("Expected a six-coefficient or tabulated 2θ IRF")


def validate_phases(options, count):
    available = {f"P{i + 1}" for i in range(count)}
    if set(options.get("phase_profiles", {})) - available:
        raise ValueError("Check the phase numbers in Profiles & constraints")


def compile_gsas(payload):
    """Map advanced rows to independent variables in the isolated GSAS-II worker."""
    opt = payload["options"]
    validate_phases(opt, len(payload.get("models", [payload])))
    rules = opt.get("rules", {})
    if not rules:
        return payload
    values = dict(opt["values"])
    for key in (
        ("DisplaceX", "DisplaceY")
        if opt["geometry"] == "Bragg-Brentano"
        else ("Shift", "Transparency")
    ):
        values.pop(key, None)
    values["Zero"] = payload["zero"]
    if payload.get("doublet"):
        values["I(L2)/I(L1)"] = payload["ratio"]
    else:
        values["Lam"] = payload["lam"]
    if opt.get("background_table"):
        values["BF mult"] = opt.get("background_factor", 1.0)
    lim = {}
    for i, model in enumerate(payload["models"]):
        prefix = f"P{i + 1}."
        o = phase_options(opt, i)
        for name, v in zip(AXES, model["cell"], strict=True):
            k = prefix + name
            if k in payload.get("cell_bounds", {}):
                values[k] = v
                lim[k] = payload["cell_bounds"][k]
        for name in MIX:
            values[prefix + name] = 1.0
        for name in ("Size", "Mustrain", "HStrain"):
            vector = opt.get("phase_seeds", {}).get(prefix[:-1], {}).get(name, o[name])
            if not vector and (
                name == "HStrain" or (name == "Mustrain" and o["Mustrain model"] == "generalized")
            ):
                # GSAS-II determines the actual component count from its Laue class.
                for k in rules:
                    if k.startswith(prefix + name + "["):
                        values[k] = 0.0
            for j, v in enumerate(vector):
                k = f"{prefix}{name}[{j}]"
                values[k] = v
                if name == "Size" and j < 3:
                    lim[k] = (0.001, 10.0)
                if name == "Mustrain" and o["Mustrain model"] != "generalized":
                    lim[k] = (0.0, np.inf)
    lim.update(payload.get("instrument_bounds", {}))
    lim["SH/L"] = (0.002, np.inf)
    compiled = plan(rules, values, lim)
    for item in compiled.values():
        for k in ("lo", "hi"):
            if not math.isfinite(item[k]):
                item[k] = None
    return {**payload, "terms": compiled}
