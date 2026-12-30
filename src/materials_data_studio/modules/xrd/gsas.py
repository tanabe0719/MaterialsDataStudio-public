"""Bridge to an independently installed GSAS-II, using numeric files only."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from dataclasses import astuple, replace
from pathlib import Path
from threading import Event
from time import monotonic

import numpy as np

from .gsas_worker import SCRIPT
from .peak_fitting.models import (
    FitParameter,
    FitStatistics,
    PeakFitResult,
    PeakReflection,
    ReflectionGroup,
)
from .radiation import CU_ALPHA1, CU_ALPHA2, DOUBLET

CELL = ("a", "b", "c", "alpha", "beta", "gamma")
DEFAULTS = {
    "Radius": 200.0,
    "Shift": 0.0,
    "Transparency": 0.0,
    "DisplaceX": 0.0,
    "DisplaceY": 0.0,
    "U": 1.0,
    "V": 0.0,
    "W": 20.0,
    "X": 0.0,
    "Y": 0.0,
    "Z": 0.0,
    "SH/L": 0.002,
}


def defaults():
    return {
        "geometry": "Debye-Scherrer",
        "values": dict(DEFAULTS),
        "refine": ["Cell"],
        "Background": [0.0],
        "peaks": [],
        "Size model": "isotropic",
        "Size": [10.0],
        "Mustrain model": "isotropic",
        "Mustrain": [1.0],
        "Size axis": [0, 0, 1],
        "Mustrain axis": [0, 0, 1],
        "HStrain": [],
    }


def installation(root="", python="", source=""):
    # Executables and module paths come only from local settings, never from a session.
    if not (python or root):
        raise ValueError("Select a GSAS-II installation or Python environment.")
    base = Path(python or root).expanduser().resolve()
    if base.is_file():
        executable = base
        base = base.parent.parent if base.parent.name in ("bin", "Scripts") else base.parent
    else:
        executable = base / ("python.exe" if os.name == "nt" else "bin/python")
    if not executable.is_file():
        raise ValueError("Python executable not found in the selected environment.")
    folder = Path(source or root or base).resolve()
    for parent in (
        folder,
        folder / "GSAS-II",
        folder.parent if folder.name == "GSASII" else folder,
    ):
        if (parent / "GSASII/GSASIIscriptable.py").is_file():
            return executable, base, str(parent)
    if source:
        raise ValueError("Select the folder containing the GSASII package.")
    return executable, base, ""


def local_paths():
    from PySide6.QtCore import QSettings

    settings = QSettings("MaterialsDataStudio", "GSASII")
    return [str(settings.value(key, "")) for key in ("installation", "python", "source")]


def check_installation(options):
    """Resolve the selected engine only from local settings."""
    backend = options.get("backend", "GSAS-II")
    if backend == "FullProf":
        from . import fullprof
        fullprof.installation(*fullprof.local_paths())
    elif backend == "GSAS-II":
        installation(*local_paths())
    else:
        raise ValueError("Unknown refinement engine.")


def write_measurement(path, x, y, weights, *, header="", fmt="%.17g"):
    """Stream the external engines' whitespace-delimited, float64 input."""
    from materials_data_studio.core.native_numeric_text import write_rows

    with path.open("w", encoding="ascii") as stream:
        if header:
            stream.write(header + "\n")
        for start in range(0, len(x), 32768):
            rows = slice(start, start+32768)
            matrix = np.column_stack((x[rows], y[rows], 1 / np.sqrt(weights[rows]))).astype(float, copy=False)
            if not write_rows(stream, matrix, " "):
                np.savetxt(stream, matrix, fmt=fmt)


def outer_step_limit(options, cycles):
    """Budget for accepted/trial vectors, independent of internal Le Bail cycles."""
    explicit = int(options.get("outer_limit", 0))
    if not 0 <= explicit <= 1000:
        raise ValueError("Invalid outer refinement limit")
    factor = 2 if options.get("speed_mode") == "High precision" else 1
    minimum = 18 if options.get("rules", {}).get("BF mult", {}).get("refine") else 4
    return explicit or max(minimum, cycles) * factor


def _scale_profile(options, factor):
    """Rescale only terms expressed in observed intensity units."""
    out = dict(options)
    out["Background"] = [v * factor for v in options["Background"]]
    if options.get("sequence_bounds"):
        out["sequence_bounds"] = {k: [v*factor for v in pair] if k.startswith("Background[") else pair
                                  for k,pair in options["sequence_bounds"].items()}
    out["peaks"] = [[pos, area * factor, sig, gam] for pos, area, sig, gam in options["peaks"]]
    out["debye"] = [[a * factor, r, u] for a, r, u in options.get("debye", [])]
    return out


def _restore_profile(summary, data, factor):
    for key in ("bg", "y"):
        data[key] /= factor
    data["refs"][:, 8:10] /= factor
    if summary.get("outer_cov"):
        scale=np.array([1/factor if k.startswith("Background[") else 1. for k in summary["outer_names"]])
        summary["outer_cov"]=(np.asarray(summary["outer_cov"])*np.outer(scale,scale)).tolist()
    for key in summary["params"]:
        if (
            key.startswith("Background[")
            or (key.startswith("Peak ") and key.endswith(" intensity"))
            or (key.startswith("Debye ") and key.endswith(" A"))
        ):
            summary["params"][key] /= factor


def _invalid_widths(params, options):
    invalid = set()
    for name, value in params.items():
        label = name.split(".")[-1]
        phase = name.split(".")[0] if "." in name else "P1"
        profile = options.get("phase_profiles", {}).get(phase, {})
        if label == "SH/L" and value < 0.002 and "SH/L" in options["refine"]:
            invalid.add("SH/L")
        if (
            label.startswith("Mustrain[")
            and profile.get("Mustrain model", options["Mustrain model"]) != "generalized"
            and value < 0
        ):
            invalid.add("Mustrain")
        if label.startswith("Size[") and profile.get("Size model", options["Size model"]) != "ellipsoidal" and value <= 0:
            invalid.add("Size")
    return invalid


def execute(paths, payload, x, y, weights, cancel, timeout=3600, progress=None):
    from .peak_fitting.optimizer import FitCancelledError

    if cancel.is_set():
        raise FitCancelledError("Fit cancelled by user.")
    from .external_background import prepare
    from .profile_options import compile_gsas
    payload = compile_gsas(payload)
    tab = 0.
    if payload["options"].get("advanced") and payload["options"].get("background_table"):
        from .external_background import table_baseline
        mask=(x>=payload["range"][0]) & (x<=payload["range"][1])
        for a,b in payload["excluded"]:
            mask &= (x<a)|(x>b)
        tab=table_baseline(payload["options"],x,mask)
        payload={**payload,"measured_bg":tab.tolist()}
    payload = prepare(payload, x, y-tab*payload.get("terms",{}).get("BF mult",{}).get("value",1.), weights)
    payload = {**payload, "outer_limit": min(payload.get("stage_limit",100000),outer_step_limit(payload["options"], payload["cycles"]))}
    options = payload["options"]
    lo, hi = payload["range"]
    use = (x >= lo) & (x <= hi)
    for a, b in payload["excluded"]:
        use &= (x < a) | (x > b)
    if not np.any(use):
        raise ValueError("No observations in the selected fit range")
    maximum = float(np.max(np.abs(y[use])))
    factor = 100.0 if 0 < maximum < 10 else 1.0
    if factor != 1.0:
        if "measured_bg" in payload:
            payload["measured_bg"]=(np.asarray(tab)*factor).tolist()
        options = _scale_profile(options, factor)
        y, weights = y * factor, weights / factor**2
    remaining = set(options["refine"])
    held = set()
    trace = []
    total = 0
    deadline = monotonic() + timeout
    while True:
        summary, data = _run_worker(
            paths,
            {**payload, "options": options},
            x,
            y,
            weights,
            cancel,
            deadline - monotonic(),
            progress,
        )
        total += summary.get("evaluations", 1)
        trace.append(summary.get("trace", ""))
        invalid = _invalid_widths(summary["params"], options)
        if not invalid:
            break
        if not invalid <= remaining:
            raise ValueError("Invalid fixed profile parameters: " + ", ".join(sorted(invalid)))
        # Never clip parameters on a finished fit: curves and reported values
        # must come from the same physical configuration.
        remaining -= invalid
        held.update(invalid)
        options = {**options, "refine": sorted(remaining)}
        if "SH/L" in invalid:
            options["values"] = {**options["values"], "SH/L": 0.002}
        if "Mustrain" in invalid and options["Mustrain model"] == "isotropic":
            options["Mustrain"] = [0.0] * len(options["Mustrain"])
            options["phase_seeds"] = {
                k: {**v, "Mustrain": options["Mustrain"]}
                for k, v in options.get("phase_seeds", {}).items()
            }
        trace.append("Retry with fixed profile terms: " + ", ".join(sorted(invalid)))
    if factor != 1.0:
        _restore_profile(summary, data, factor)
        trace.append(f"GSAS-II intensity scale {factor:g}; restored original units.")
    summary.update(evaluations=total, trace="\n".join(trace), held=sorted(held))
    if held:
        message = "Profile parameter outside usable range. Refit with fixed terms: " + ", ".join(
            sorted(held)
        )
        summary["warnings"].append(message)
        summary["message"] = message + ". " + summary.get("message", "")
    return summary, data


def _run_worker(paths,payload,x,y,weights,cancel,timeout,progress):
    from .peak_fitting.optimizer import FitCancelledError

    if cancel.is_set():
        raise FitCancelledError("Fit cancelled by user.")
    python, base, package = installation(*paths)
    env = os.environ.copy()
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    if "LD_LIBRARY_PATH_ORIG" in env:
        env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
    elif "_PYI_APPLICATION_HOME_DIR" in env:
        env.pop("LD_LIBRARY_PATH", None)
    env["CONDA_PREFIX"] = str(base)
    env["PATH"] = os.pathsep.join(
        [str(base / part) for part in (".", "Library/bin", "Scripts", "bin")]
        + [env.get("PATH", "")]
    )
    with tempfile.TemporaryDirectory(prefix="mds-gsas-") as tmp:
        folder = Path(tmp)
        (folder / "input.json").write_text(json.dumps(payload, allow_nan=False), encoding="utf-8")
        (folder / "fit.py").write_text(SCRIPT, encoding="utf-8")
        write_measurement(folder / "data.xye", x, y, weights)
        deadline = monotonic() + timeout
        with (
            (folder / "log").open("wb") as log,
            subprocess.Popen(
                [str(python), "-I", "-X", "utf8", "fit.py", package],
                cwd=tmp,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ) as process,
        ):
            from .engine_monitor import EngineMonitor

            monitor = EngineMonitor("GSAS-II", payload["cycles"], progress,
                                    outer=bool(payload.get("terms")) or bool(payload.get("free_axes")) or any(k.startswith("Background[") for k in payload["options"]["refine"]), refine=bool(payload["options"]["refine"]))
            monitor.attach(folder / "cycles.jsonl")
            while process.poll() is None:
                monitor.poll(process)
                if cancel.wait(0.1) or monotonic() > deadline:
                    process.kill()
                    if cancel.is_set():
                        raise FitCancelledError("Fit cancelled by user.")
                    raise TimeoutError("GSAS-II timed out.")
        monitor.poll()
        if process.returncode:
            raise ValueError(
                "GSAS-II: " + (folder / "log").read_text(encoding="utf-8", errors="replace")[-1300:]
            )
        summary = json.loads((folder / "result.json").read_text(encoding="utf-8"))
        from .engine_monitor import correlations
        summary["warnings"] = correlations(summary.get("cov_names", []), summary.get("covariance"))
        summary["trace"] = monitor.log()
        with np.load(folder / "result.npz", allow_pickle=False) as output:
            arrays = dict(output)
        if not np.allclose(arrays["x"], x, atol=1e-8, rtol=0) or not all(
            np.isfinite(a).all() for a in arrays.values()
        ):
            raise ValueError("GSAS-II returned invalid data or a different angular grid.")
        from .engine_files import capture
        summary["files"] = capture(folder, "GSAS-II")
        return summary, arrays


def probe(paths):
    x = np.linspace(10, 60, 2501)
    y = 100 * np.exp(-(((x - 22.21) / 0.07) ** 2))
    options = defaults()
    options["refine"] = []
    summary, arrays = execute(
        paths,
        dict(
            options=options,
            zero=0.0,
            lam=CU_ALPHA1,
            doublet=False,
            group="P m -3 m",
            cell=[4.0, 4.0, 4.0, 90.0, 90.0, 90.0],
            range=[10.0, 60.0],
            excluded=[],
            cycles=4,
        ),
        x,
        y,
        np.ones_like(y),
        Event(),
        120,
    )
    if not arrays["refs"].size or arrays["y"].max() <= 0:
        raise ValueError("GSAS-II did not calculate a diffraction peak.")
    return summary["version"]


def expanded_flags(flags):
    return (set(flags) - {"Cell"}) | (set(CELL) if "Cell" in flags else set())


def refinement_key(name):
    if name.startswith("Background["):
        return name
    return name.split(".")[-1] if flag_for(name) == "Cell" else flag_for(name)


def parameter_flags(options):
    flags = expanded_flags(options["refine"])
    if "Background" in flags:
        flags.remove("Background")
        flags.update(f"Background[{i}]" for i in range(len(options["Background"])))
    return flags


def changed_flags(options, key, active):
    flags = parameter_flags(options)
    (flags.add if active else flags.discard)(refinement_key(key))
    terms = {f"Background[{i}]" for i in range(len(options["Background"]))}
    if terms and terms <= flags:
        flags = (flags - terms) | {"Background"}
    return sorted(flags)


def parameter_label(key: str) -> str:
    from .profile_options import key_of

    return key_of("Zero" if key == "zero_shift" else "Lam" if key == "wavelength" else key)


def selected_flag(options, key):
    rule = options.get("rules", {}).get(parameter_label(key))
    if rule is not None:
        return bool(rule.get("refine") and not rule.get("link"))
    return refinement_key(key) in parameter_flags(options)


def changed_options(options, key, active):
    label = parameter_label(key)
    rules = options.get("rules", {})
    from .profile_options import FP_KEYS, MIX

    leaf = label.split(".")[-1]
    if (
        label in rules
        or leaf in (*FP_KEYS, *MIX, "BF mult")
        or (leaf.startswith("S") and leaf[1:].isdigit())
    ):
        row = {**rules.get(label, {}), "refine": active, "link": ""}
        return {**options, "advanced": True, "rules": {**rules, label: row}}
    return {**options, "refine": changed_flags(options, key, active)}


def flag_for(name: str) -> str:
    if name.startswith("P") and "." in name:
        name = name.split(".", 1)[1]
    if name in CELL:
        return "Cell"
    if name.startswith("D") and name[1:].isdigit():
        return "HStrain"
    if name.startswith("Debye "):
        return "Debye"
    if name.startswith("Peak "):
        return "Peaks"
    return {"zero_shift": "Zero", "wavelength": "Lam"}.get(name, name.split("[")[0])


def seed(options, parameters):
    from copy import deepcopy

    options = deepcopy(options)
    options["Background"] = list(options["Background"])
    seen = set()
    invalid = _invalid_widths({k:v.value for k,v in parameters.items() if "[" in k},options)
    options["phase_seeds"] = {}
    if options.get("rules"):
        for k,item in parameters.items():
            label=parameter_label(k)
            rule=options["rules"].get(label)
            if rule and rule.get("refine") and not rule.get("link"):
                rule["value"]=item.value
    for key, item in parameters.items():
        if key.startswith("P") and "." in key:
            prefix, label = key.split(".", 1)
            group = flag_for(label)
            if group in invalid:
                continue
            if group in ("Size", "Mustrain", "HStrain") or label == "eA":
                options["phase_seeds"].setdefault(prefix, {}).setdefault(
                    "HStrain" if label == "eA" else group, []
                ).append(item.value)
    for key, item in parameters.items():
        value = item.value
        if flag_for(key) in invalid or (key == "SH/L" and value < 0):
            continue
        group = flag_for(key)
        if key in options["values"]:
            options["values"][key] = value
        elif key.startswith("Background["):
            index = int(key[11:-1])
            if index < len(options["Background"]):
                options["Background"][index] = value
        elif group in ("Size", "Mustrain", "HStrain") and not key.startswith("P"):
            local = options.get("phase_profiles", {}).get("P1", {})
            target = local if group in local else options
            if group not in seen:
                target[group] = []
                seen.add(group)
            target[group].append(value)
        elif key.startswith("Debye "):
            _, i, k = key.split()
            if int(i)<=len(options.get("debye",[])):
                options["debye"][int(i)-1][("A","R","U").index(k)] = value
        elif key.startswith("Peak "):
            _, i, k = key.split()
            if int(i) <= len(options["peaks"]):
                options["peaks"][int(i) - 1][
                    ["position", "intensity", "sigma²", "gamma"].index(k)
                ] = value
    if options.get("backend") != "FullProf" and "eA" in parameters and options["HStrain"]:
        options["HStrain"].append(parameters["eA"].value)
    return options


def _initial_scale(payload, parameters, x, signal, mask):
    """Only move a free cell if multiple strong lines agree on a common scale."""
    flags = expanded_flags(payload["options"]["refine"])
    lengths = set(parameters) & {"a", "b", "c"}
    if (len(payload["models"]) != 1 or not lengths or not lengths <= flags
            or flags.intersection({"Lam", "HStrain"}) or mask.sum() < 20):
        return 1.
    import gemmi
    from scipy.signal import find_peaks

    model = payload["models"][0]
    group = gemmi.find_spacegroup_by_name(model["group"])
    if group is None:
        return 1.
    cell = gemmi.UnitCell(*model["cell"])
    angle = x - payload["zero"]
    if angle[mask].min() <= 0 or angle[mask].max() >= 180:
        return 1.
    noise = np.median(np.abs(np.diff(signal[mask])))
    peaks, props = find_peaks(signal, prominence=6 * noise)
    valid = mask[peaks] & mask[peaks-1] & mask[peaks+1]
    strength = props["prominences"][valid]
    if len(strength) < 5:
        return 1.
    strong = np.argsort(strength)[-24:]
    observed = angle[peaks[valid][strong[strength[strong] >= .25 * strength.max()]]]
    if len(observed) < 5:
        return 1.
    lam = payload["lam"]
    dmin = lam / (2.07 * np.sin(np.deg2rad(angle[mask].max()/2)))
    if cell.volume / dmin**3 > 20000 or max(model["cell"][:3])/dmin > 250:
        return 1.
    hkl = gemmi.make_miller_array(cell, group, dmin)
    lines = np.unique(np.round(lam / (2 * cell.calculate_d_array(hkl)), 9))
    if not len(lines) or len(lines) > 500:
        return 1.
    q = np.sin(np.deg2rad(observed/2))
    scales = (lines[:, None] / q).ravel()
    valid = np.abs(scales-1) <= .03
    for name in lengths:
        param = parameters[name]
        valid &= (param.lower <= param.value*scales) & (param.value*scales <= param.upper)
    scales = np.r_[1., scales[valid]]
    targets = scales[:, None] * q
    right = np.searchsorted(lines, targets)
    delta = np.minimum(abs(lines[right.clip(max=len(lines)-1)] - targets),
                       abs(lines[(right-1).clip(min=0)] - targets))
    tolerance = np.deg2rad(.05) * np.cos(np.deg2rad(observed/2))
    score = np.exp(-.5 * (delta / tolerance)**2).sum(axis=1)
    best = int(score.argmax())
    if score[best] < max(4.5, .8*len(q), score[0]+3):
        return 1.
    matches = delta[best] < tolerance * 2
    nearest = np.abs(targets[best, matches, None] - lines).argmin(axis=1)
    if len(np.unique(nearest)) < 5:
        return 1.
    return float(scales[best])


def _size_start(payload, x, signal, mask):
    """Estimate only the default free isotropic size for one monochromatic phase."""
    from .peak_fitting.optimizer import resolved_widths

    opt = payload["options"]
    if (
        payload["doublet"]
        or len(payload["models"]) != 1
        or "Size" not in opt["refine"]
        or opt["Size model"] != "isotropic"
        or opt.get("phase_seeds")
        or opt.get("phase_profiles") or "P1.Size[0]" in opt.get("rules", {})
        or list(opt["Size"]) != [10.0]
        or opt["Mustrain model"] != "isotropic"
    ):
        return None
    pos, widths = resolved_widths(x, signal, mask)
    if len(pos) < 5:
        return None
    theta = np.deg2rad((pos - payload["zero"]) / 2)
    t, c = np.tan(theta), np.cos(theta)
    v = opt["values"]
    variance = v["U"] * t * t + v["V"] * t + v["W"]
    if np.any(variance <= 0) or np.any(c <= 0):
        return None
    gaussian = np.sqrt(8 * np.log(2) * variance) / 100
    # Invert the approximate Voigt FWHM only to seed the native solver.
    ratio = gaussian / widths
    lorentz = widths * (1 - ratio**2) / (0.5346 + np.sqrt(0.2166 + (0.5346**2 - 0.2166) * ratio**2))
    instrument = (v["X"] / c + v["Y"] * t + v["Z"]) / 100
    strain = np.rad2deg(opt["Mustrain"][0] * 1e-6 * t)
    excess = (lorentz - instrument - strain) * c
    median = float(np.median(excess))
    if median < 0.015 or np.median(abs(excess - median)) > 0.25 * median:
        return None
    size = float(np.rad2deg(payload["lam"] * 1e-4) / median)
    return size if 0.002 < size < 1.0 else None


def fit(config, cancel, progress=None):
    from .engine_files import apply_scan, remember
    from .peak_fitting.optimizer import _fit_masks, _weights, constrained_fit_cell
    config = apply_scan(config)
    mask, excluded = _fit_masks(config)
    if mask.sum() < 4 or not np.all(np.diff(config.x) > 0) or not np.isfinite(config.y).all():
        raise ValueError("GSAS-II requires finite data and increasing 2θ.")
    weights = np.ones_like(config.x, dtype=float)
    weights[mask] = _weights(config.y, config, mask)
    p = config.parameters
    cell = constrained_fit_cell(
        config.initial_cell, {k: v.value for k, v in p.items() if k in CELL}, config.crystal_system
    )
    doublet = config.radiation == DOUBLET
    options = config.gsas
    flags = set(options["refine"])
    if options.get("backend")!="FullProf" and options.get("sequence_bounds"):
        bounds=options["sequence_bounds"]
        if "Background" in flags and any(name.startswith("Background[") for name in bounds):
            flags=parameter_flags(options)
        rules={**options.get("rules",{})}
        for key,(lo,hi) in bounds.items():
            if key not in flags or key not in options["values"]:
                continue
            rule=rules.get(key,{"refine":True})
            rules[key]={**rule,"min":max(lo,rule["min"]) if rule.get("min") is not None else lo,
                        "max":min(hi,rule["max"]) if rule.get("max") is not None else hi}
        options={**options,"rules":rules}
    for key,item in p.items():
        if (key in (*CELL,"wavelength","zero_shift") or key.split(".")[-1] in CELL) and not item.lower<=item.value<=item.upper:
            raise ValueError(f"{key} lies outside its displayed bounds.")
    if doublet:
        flags.discard("Lam")
    else:
        flags.discard("I(L2)/I(L1)")
    incompatible = (
        ("Shift", "Transparency")
        if options["geometry"] == "Debye-Scherrer"
        else ("DisplaceX", "DisplaceY")
    )
    flags.difference_update(incompatible)
    options = {**options, "refine": sorted(flags)}
    free_rules = {key.split(".")[-1] for key, rule in options.get("rules", {}).items()
                  if rule.get("refine") or rule.get("link")}
    if (expanded_flags(flags) | free_rules).intersection(CELL) and (
        "HStrain" in flags or any(k.startswith("HStrain[") for k in free_rules)
    ):
        raise ValueError("Refine Cell and HStrain separately for a single histogram.")
    baseline = (
        np.zeros_like(config.y) if config.current_background is None else config.current_background
    )
    if options.get("background_table") and not options.get("advanced"):
        from .external_background import table_baseline

        baseline = baseline + table_baseline(options, config.x, mask)
    payload: dict = dict(
        options=options,
        group=config.space_group,
        cell=astuple(cell),
        range=config.fit_range,
        excluded=config.excluded_ranges,
        cycles=config.le_bail_cycles,
        intensity_tol=config.le_bail_tolerance,
        doublet=doublet,
        lam=CU_ALPHA1 if doublet else p["wavelength"].value,
        lam2=CU_ALPHA2,
        ratio=config.alpha2_ratio,
        zero=p["zero_shift"].value,
    )
    from .le_bail_phases import current_models

    models = current_models(config, {key: item.value for key, item in p.items()})
    payload["models"] = [{k: m[k] for k in ("group", "system", "cell")} for m in models]
    fixed_start = any(k.split(".")[-1] in CELL or k == "Lam" for k in options.get("rules", {}))
    scale = 1.0 if fixed_start else _initial_scale(payload, p, config.x, config.y - baseline, mask)
    if scale != 1.0:
        start = payload["models"][0]["cell"]
        payload["cell"] = [v * scale if i < 3 else v for i, v in enumerate(start)]
        payload["models"][0]["cell"] = payload["cell"]
    fullprof = options.get("backend") == "FullProf"
    axes = set(CELL).intersection(flags)
    independent = {k.split(".")[-1] for k in p if k.split(".")[-1] in CELL}
    cell_rules = {k for k in options.get("rules", {}) if k.split(".")[-1] in CELL}
    if cell_rules and not fullprof:
        axes = expanded_flags(flags).intersection(CELL)
    if not cell_rules and axes and independent and independent <= axes:
        payload["options"] = {**options, "refine": sorted((flags - axes) | {"Cell"})}
        axes = set()
    if (axes or cell_rules) and not fullprof:
        # GSAS-II's native Cell switch refines every independent component.
        # Vary only selected direct-cell parameters outside its profile fit.
        free = []
        links = {}
        for i, model in enumerate(models):
            prefix = f"P{i + 1}." if i else ""
            for j, axis in enumerate(CELL):
                label = f"P{i + 1}.{axis}"
                if (axis in axes or label in cell_rules) and prefix + axis in p:
                    linked = [j]
                    if axis == "a" and model["system"] in (
                        "hexagonal",
                        "tetragonal",
                        "trigonal",
                        "cubic",
                        "rhombohedral",
                    ):
                        linked = (
                            [0, 1, 2]
                            if model["system"] in ("cubic", "rhombohedral") or prefix + "alpha" in p
                            else [0, 1]
                        )
                    if (
                        axis == "alpha"
                        and prefix + "beta" not in p
                        and model["system"] in ("trigonal", "rhombohedral")
                    ):
                        linked = [3, 4, 5]
                    if label in cell_rules:
                        links[label] = (i, linked)
                    else:
                        free.append((i, linked))
        payload["cell_links"] = links
        payload["free_axes"] = free
        payload["options"] = {**options, "refine": sorted(flags - axes - {"Cell"})}

    payload["instrument_bounds"] = {label: (p[key].lower,p[key].upper) for label,key in (("Zero","zero_shift"),("Lam","wavelength"))}
    if "stage_tol" in options:
        payload.update(stage_tol=options["stage_tol"], stage_limit=config.max_evaluations)
    if fullprof or cell_rules or axes or "Cell" in flags:
        payload["cell_bounds"] = {
            ("P1." + name if name in CELL else name): (item.lower, item.upper)
            for name, item in p.items() if name.split(".")[-1] in CELL
        }
    if fullprof:
        payload["_baseline"] = baseline
        from .fullprof import execute as run
        from .fullprof import local_paths as paths
    else:
        run, paths = execute, local_paths
    size_start = None if fullprof else _size_start(payload,config.x,config.y-baseline,mask)
    if size_start is not None:
        payload["options"] = {**payload["options"],"Size":[size_start]}
    kwargs = {"progress": progress} if progress else {}
    summary, data = run(
        paths(), payload, config.x, config.y - baseline, weights, cancel or Event(), **kwargs
    )
    # Native whole-cell refinement does not enforce direct-axis intervals.
    # Retry only escaped free terms through the constrained outer solver.
    if not fullprof:
        output = {**dict(zip(CELL,summary["cell"],strict=True)), **summary["params"]}
        rules = dict(options.get("rules",{}))
        retry = False
        for key,item in p.items():
            label = parameter_label(key)
            actual = output.get(key, output.get(label))
            if actual is not None and not item.lower<=actual<=item.upper and label not in rules and selected_flag(options,key):
                rules[label] = dict(refine=True,min=item.lower,max=item.upper,value=item.value)
                retry = True
        if retry:
            return fit(replace(config,gsas={**options,"rules":rules}),cancel,progress)
    params = {
        k: replace(v, refine=False, standard_error=None, status="Fixed")
        for k, v in p.items()
        if k in (*CELL, "wavelength", "zero_shift") or (k.startswith("P") and "." in k)
    }
    flags.difference_update(summary.get("held", ()))
    values = summary["params"]
    for key, value in zip(CELL, summary["cell"], strict=True):
        if key in params:
            params[key].value = value
            params[key].refine = key in expanded_flags(flags)
            if params[key].refine:
                params[key].standard_error = summary.get("cell_errors", {}).get(key)
    for name, value in values.items():
        key = str({"Zero": "zero_shift", "Lam": "wavelength", "Lam1": "wavelength"}.get(name, name))
        if (
            key.startswith("P")
            and "." in key
            and key.split(".", 1)[1] in CELL
            and key not in params
        ):
            continue
        if key not in params:
            params[key] = FitParameter(key, value, -1e15, 1e15)
        item = params[key]
        item.value = value
        if name.split(".")[-1].startswith("Size["):
            item.unit = "µm"
        item.refine = (
            refinement_key(name) in expanded_flags(flags)
            or (name.startswith("Background[") and "Background" in flags)
            or (name.startswith("D") and name[1:].isdigit() and "HStrain" in flags)
            or (name.startswith("Peak ") and "Peaks" in flags)
        )
    for name,item in params.items():
        label=parameter_label(name)
        rule=options.get("rules",{}).get(label)
        if rule:
            if rule.get("min") is not None:
                item.lower = max(item.lower, rule["min"])
            if rule.get("max") is not None:
                item.upper = min(item.upper, rule["max"])
            item.refine=bool(rule.get("refine")) and not rule.get("link")
            item.status="Linked" if rule.get("link") else "Fixed"
        if name in options.get("sequence_bounds",{}):
            lo,hi=options["sequence_bounds"][name]
            item.lower=max(lo,item.lower)
            item.upper=min(hi,item.upper)
        if item.refine:
            item.status = "Refined"
    groups = []
    for i, (row, width) in enumerate(zip(data["refs"], data["widths"], strict=True), 1):
        hkl = (int(row[0]), int(row[1]), int(row[2]))
        d, pos, intensity = map(float, row[[4, 5, 8]])
        model = models[int(data["phase_indices"][i - 1])] if "phase_indices" in data else models[0]
        reflection = PeakReflection(model["id"], model["name"], hkl, (hkl,), pos, d, intensity)
        groups.append(
            ReflectionGroup(
                i,
                model["id"],
                model["name"],
                (reflection,),
                pos,
                d,
                intensity,
                pos,
                d,
                intensity,
                float(width),
                status="FullProf intensity" if fullprof else "GSAS-II Fobs²",
            )
        )
    calculated = data["y"] + baseline
    if not np.isfinite(calculated[mask]).all():
        raise ValueError("Incomplete calculated intensities inside fit range")
    outside = ~(mask | excluded)
    calculated[outside] = np.nan
    from .peak_fitting.optimizer import profile_mismatch
    if mismatch := profile_mismatch(config.x,config.y-baseline-data["bg"],data["y"]-data["bg"],mask):
        summary.setdefault("warnings",[]).append(mismatch)
    residual = config.y - calculated
    weighted = residual * np.sqrt(weights)
    denom = np.linalg.norm(config.y[mask] * np.sqrt(weights[mask]))
    if not denom:
        raise ValueError("No observed intensity in range.")
    info = ", ".join(f"{k}={v:.7g}" for k, v in values.items())
    accounting = (f"FullProf cycles {summary['cycles'] or 'unavailable'} · Evaluations {summary.get('evaluations', 1)}"
                  if fullprof else f"Le Bail {summary.get('extracted', config.le_bail_cycles)}")
    if not fullprof and summary.get("refined"):
        accounting += f" · Refinement {summary['cycles'] or 'unavailable'}"
    if not fullprof and summary.get("evaluations",1)>1:
        accounting += f" · Evaluations {summary['evaluations']}"
    if fullprof or summary.get("evaluations",1)>1:
        accounting += f" · {options.get('speed_mode','Standard')} · Outer limit {outer_step_limit(options, config.le_bail_cycles)}"
    message = f"{summary['version']} · {accounting} · {summary['message']}\n{info}"
    if scale != 1.:
        message += f"\nInitial lattice scale from strong peaks: {scale:.8g}"
    if size_start is not None:
        message += f"\nInitial crystallite size from peak widths: {size_start:.6g} µm"
    trace = summary.get("trace", "")
    if trace:
        message += "\n" + trace
    stats = FitStatistics(
        summary.get("optimization_ok", summary["converged"]),
        message,
        int(mask.sum()),
        summary["count"],
        len(groups),
        len(groups),
        int(excluded.sum()),
        float(np.sum(residual[mask] ** 2)),
        float(np.sqrt(np.mean(residual[mask] ** 2))),
        float(np.abs(residual[mask]).sum() / np.abs(config.y[mask]).sum()),
        float(np.linalg.norm(weighted[mask]) / denom),
        None,
        summary.get("evaluations", summary["cycles"]),
        summary["cycles"],
    )
    result = PeakFitResult(
        params,
        groups,
        config.x,
        config.y,
        calculated,
        data["bg"] + baseline,
        residual,
        weighted,
        mask,
        excluded,
        stats,
        warnings=summary.get("warnings", []),
    )
    from .fit_quality import weighted_metrics

    weighted_metrics(stats, config, calculated, result.background, mask, weights[mask])
    stats.le_bail_converged = summary.get("extraction_ok")
    if stats.le_bail_converged is False:
        stats.message = "Le Bail intensity extraction not stabilized. " + stats.message
    for key, error in summary.get("cell_errors", {}).items():
        if key in params and params[key].refine and error and error > 0:
            params[key].standard_error = error
    if summary.get("covariance") is not None:
        cov = np.asarray(summary["covariance"], float)
        names = summary["cov_names"]
        if (
            cov.shape == (len(names), len(names))
            and np.isfinite(cov).all()
            and np.all(cov.diagonal() > 0)
        ):
            sd = np.sqrt(cov.diagonal())
            result.correlation_matrix = cov / np.outer(sd, sd)
            result.correlation_names = names
            for name, error in zip(names, sd, strict=True):
                term = name.rsplit(":", 1)[-1]
                term = {"Zero": "zero_shift", "Lam": "wavelength"}.get(term, term)
                if term in params and params[term].refine and (fullprof or term not in CELL):
                    params[term].standard_error = float(error)
    if summary.get("outer_cov"):
        cov = np.asarray(summary["outer_cov"])
        names = summary["outer_names"]
        sd = np.sqrt(np.maximum(cov.diagonal(), 0))
        if np.all(sd > 0):
            if result.correlation_matrix is None:
                result.correlation_names = names
                result.correlation_matrix = cov / np.outer(sd, sd)
            for name, error in zip(names, sd, strict=True):
                key = {"Zero": "zero_shift", "Lam": "wavelength"}.get(name, name)
                if key in params and params[key].refine:
                    params[key].standard_error = float(error)
    remember(result, summary.get("files") or data.get("files", {}))
    return result
