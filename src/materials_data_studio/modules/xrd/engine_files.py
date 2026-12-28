"""Local, bounded output cache and portable external Le Bail inputs."""

import json
import math
from collections import OrderedDict
from dataclasses import replace
from hashlib import sha256
from threading import Lock

import numpy as np

from .profile_options import AXES, read_resolution

_cache: OrderedDict[bytes, dict[str, bytes]] = OrderedDict()
_lock = Lock()
_LIMIT = 96 * 1024**2


def capture(folder, backend):
    names = (
        [
            "fit." + ext
            for ext in ("pcr", "out", "prf", "sum", "new", "log", "rpa", "sym", "dat", "bac", "hkl")
        ]
        + ["instrument.irf"]
        + [f.name for f in folder.glob("fit[0-9]*.hkl")]
        if backend == "FullProf"
        else ["fit.instprm", "fit.lst", "fit.gpx", "data.xye", "log"]
    )
    files = {}
    remaining = _LIMIT
    for name in names:
        path = folder / name
        try:
            if path.is_file() and not path.is_symlink() and path.stat().st_size <= remaining:
                files[name] = path.read_bytes()
                remaining -= len(files[name])
        except OSError:
            continue
    return files


def identity(result):
    digest = sha256(result.statistics.message.encode())
    for array in (result.x, result.observed, result.calculated):
        digest.update(np.ascontiguousarray(array, dtype="<f8").view(np.uint8))
    return digest.digest()


def remember(result, files):
    if not files:
        return
    key = identity(result)
    with _lock:
        _cache[key] = files
        while (
            len(_cache) > 128
            or sum(len(blob) for item in _cache.values() for blob in item.values()) > _LIMIT
        ):
            _cache.popitem(last=False)


def outputs(result):
    if result is None:
        return {}
    key = identity(result)
    with _lock:
        return _cache.get(key, {}).copy()


def apply_scan(config):
    scan = config.gsas.get("file_scan")
    if not scan:
        return config
    lo, hi = map(float, scan["range"])
    cycles = int(scan["cycles"])
    intervals = tuple((float(a), float(b)) for a, b in scan["excluded"])
    if not (
        config.x.min() - 1e-7 <= lo < hi <= config.x.max() + 1e-7
        and 1 <= cycles <= 500
        and all(math.isfinite(a) and math.isfinite(b) and a < b for a, b in intervals)
    ):
        raise ValueError("Check the imported range, exclusions and cycles.")
    return replace(config, fit_range=(lo, hi), excluded_ranges=intervals, le_bail_cycles=cycles)


def document(config, options):
    from .le_bail_phases import current_models
    from .radiation import CU_ALPHA1, CU_ALPHA2, DOUBLET

    config = apply_scan(replace(config, gsas=options))
    vals = {k: v.value for k, v in config.parameters.items()}
    models = current_models(config, vals)
    double = config.radiation == DOUBLET
    scan = dict(
        range=list(config.fit_range),
        cycles=config.le_bail_cycles,
        excluded=list(config.excluded_ranges),
    )
    lam = CU_ALPHA1 if double else vals["wavelength"]
    return dict(
        options=options,
        models=models,
        lam=lam,
        lam2=CU_ALPHA2 if double else lam,
        doublet=double,
        ratio=config.alpha2_ratio if double else 0.0,
        zero=vals["zero_shift"],
        **scan,
    )


def initial(doc, key, value):
    return doc["options"].get("rules", {}).get(key, {}).get("value", value)


def instrument_text(doc):
    fields = {
        k: initial(doc, k, doc["options"]["values"][k])
        for k in ("U", "V", "W", "X", "Y", "Z", "SH/L")
    }
    fields["Zero"] = initial(doc, "Zero", doc["zero"])
    if doc["doublet"]:
        fields.update(
            {
                "Lam1": doc["lam"],
                "Lam2": doc["lam2"],
                "I(L2)/I(L1)": initial(doc, "I(L2)/I(L1)", doc["ratio"]),
            }
        )
    else:
        fields["Lam"] = initial(doc, "Lam", doc["lam"])
    return "#GSAS-II instrument parameter file\nType:PXC;Polariz.:0.7;Azimuth:0\n" + "".join(
        f"{k}:{v}\n" for k, v in fields.items()
    )


def _phase_ids(doc):
    # Names may repeat and fitted cells can differ from the input geometry.
    ids = [model.get("id") for model in doc["models"]]
    if (
        not ids
        or any(not isinstance(key, str) or not key.strip() for key in ids)
        or len(set(ids)) != len(ids)
    ):
        raise ValueError("A unique ID is required for each checkpoint phase.")
    return ids


def checkpoint(doc, fit=None):
    from .gsas import seed

    options = doc["options"]
    start = {
        k: initial(doc, k, v)
        for k, v in [
            ("Zero", doc["zero"]),
            (
                "I(L2)/I(L1)" if doc["doublet"] else "Lam",
                doc["ratio"] if doc["doublet"] else doc["lam"],
            ),
        ]
    }
    for i, m in enumerate(doc["models"], 1):
        for k, v in zip(AXES, m["cell"], strict=True):
            key = f"P{i}.{k}"
            start[key] = initial(doc, key, v)
    if fit is not None:
        options = seed(options, fit.parameters)
        from .gsas import parameter_label

        for k, p in fit.parameters.items():
            if parameter_label(k) in start:
                start[parameter_label(k)] = p.value
    return json.dumps(
        dict(
            # Older readers must not silently ignore the identity check for multiple phases.
            format="MDS-LeBail-2" if len(doc["models"]) > 1 else "MDS-LeBail-1",
            **({"phase_ids": _phase_ids(doc)} if len(doc["models"]) > 1 else {}),
            backend=options.get("backend", "GSAS-II"),
            groups=[m["group"] for m in doc["models"]],
            doublet=doc["doublet"],
            start=start,
            options=options,
            scan={k: doc[k] for k in ("range", "cycles", "excluded")},
        ),
        allow_nan=False,
        ensure_ascii=False,
        indent=2,
    )


def check_groups(doc, groups):
    import gemmi

    canonical = [gemmi.SpaceGroup(g).xhm() for g in groups]
    if canonical != [gemmi.SpaceGroup(m["group"]).xhm() for m in doc["models"]]:
        raise ValueError("Select the same phases and space-group settings in the same order.")
    return canonical


def restore(text, doc, config):
    saved = json.loads(text)
    if (
        saved["format"] not in ("MDS-LeBail-1", "MDS-LeBail-2")
        or saved["backend"] != doc["options"].get("backend", "GSAS-II")
        or saved["doublet"] != doc["doublet"]
    ):
        raise ValueError("Use the same engine and radiation mode as the checkpoint.")
    groups = check_groups(doc, saved["groups"])
    if saved["format"] == "MDS-LeBail-2" or (len(groups) > 1 and "phase_ids" in saved):
        if saved.get("phase_ids") != _phase_ids(doc):
            raise ValueError("Select the original checkpoint phases in the same order.")
    elif len(set(groups)) != len(groups):
        # Legacy starts and rules are positional, not evidence of phase identity.
        raise ValueError(
            "This old checkpoint cannot distinguish phases with the same space group. Save a new checkpoint from the original project."
        )
    options = saved["options"]
    if options.get("backend", "GSAS-II") != saved["backend"]:
        raise ValueError("Invalid checkpoint")
    options["file_scan"] = saved["scan"]
    apply_scan(replace(config, gsas=options))
    for k, v in saved["start"].items():
        if k in ("Lam", "Zero", "I(L2)/I(L1)") or (
            k.startswith("P")
            and k.split(".")[-1] in AXES
            and k.removeprefix("P1.") in config.parameters
        ):
            override(options, k, v)
    return options


def override(options, key, value, active=None):
    from .gsas import selected_flag

    if not math.isfinite(value):
        raise ValueError(key)
    rule = options.setdefault("rules", {}).setdefault(key, {})
    rule.update(
        value=float(value),
        refine=selected_flag(options, key)
        if active is None and "refine" in rule
        else (active if active is not None else selected_flag({**options, "rules": {}}, key)),
    )
    options["advanced"] = True


def load_instrument(text, doc):
    from copy import deepcopy

    data = read_resolution(text, False)
    opt = deepcopy(doc["options"])
    for k, v in data.items():
        if k in ("Lam1", "Lam2"):
            if not doc["doublet"] or abs(doc[k.lower()] - v) > 1e-5:
                raise ValueError("Check the selected doublet.")
        elif k in opt["values"] and k not in opt.get("rules", {}):
            opt["values"][k] = v
        else:
            if k == "Lam" and doc["doublet"]:
                raise ValueError("Select single wavelength.")
            override(opt, k, v)
    return opt
