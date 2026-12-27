"""FullProf.2k profile matching in an isolated batch directory.

FullProf extracts integrated intensities (Jbt=2) for each trial. MDS varies
the physical parameters outside the program to support coupled constraints
and terms without a one-to-one PCR codeword.
"""

import subprocess
import tempfile
import time
from pathlib import Path
from threading import Event
from typing import Any, cast

import numpy as np

from .gsas import (
    defaults,
    expanded_flags,
    flag_for,
    outer_step_limit,
    refinement_key,
    write_measurement,
)
from .le_bail_phases import AXES


def local_paths():
    from PySide6.QtCore import QSettings

    return [str(QSettings("MaterialsDataStudio", "FullProf").value("installation", ""))]


def installation(folder):
    if not folder:
        raise ValueError("Select the FullProf Suite installation folder.")
    path = Path(folder).expanduser()
    for name in ("fp2k.exe", "fp2k"):
        if (path / name).is_file():
            return (path / name).resolve()
    raise ValueError("fp2k not found in the selected folder.")


def probe(paths):
    x = np.linspace(10.0, 60.0, 2501)
    options = defaults()
    options["refine"] = []
    cfg = dict(
        options=options,
        lam=1.540598,
        zero=0.0,
        doublet=False,
        cycles=5,
        range=[10.0, 60.0],
        excluded=[],
        models=[dict(cell=[4.0, 4.0, 4.0, 90.0, 90.0, 90.0], group="P m -3 m", system="cubic")],
    )
    info, result = execute(
        paths, cfg, x, 100 * np.exp(-(((x - 22.21) / 0.07) ** 2)), np.ones_like(x), Event()
    )
    if result["y"].max() <= 0:
        raise ValueError("No calculated intensity")
    return info["version"]


def coefficients(cfg):
    import gemmi

    opt = cfg["options"]
    vals = opt["values"]
    if not isinstance(cfg["cycles"], int) or cfg["cycles"] < 1 or not vals["Radius"] > 0:
        raise ValueError("Invalid FullProf cycle count or radius")
    keys = (
        ("Shift", "Transparency")
        if opt["geometry"] == "Bragg-Brentano"
        else ("DisplaceX", "DisplaceY")
    )
    p = {key: vals[key] for key in (*keys, "U", "V", "W", "X", "Y", "Z", "SH/L")}
    p["Zero"] = cfg["zero"]
    if cfg["doublet"]:
        p["I(L2)/I(L1)"] = cfg["ratio"]
    else:
        p["Lam"] = cfg["lam"]
    for i, m in enumerate(cfg["models"]):
        sg = gemmi.SpaceGroup(m["group"])
        for k, v in zip(AXES, m["cell"], strict=True):
            if (
                sg.crystal_system_str() == "triclinic"
                or k == "a"
                or (k == "b" and m["system"] in ("monoclinic", "orthorhombic"))
                or (k == "c" and m["system"] != "cubic" and sg.ext != "R")
                or (k == "beta" and m["system"] == "monoclinic")
                or (k == "alpha" and sg.ext == "R")
            ):
                p[f"P{i + 1}.{k}"] = v
    for key in ("Background", "Size", "Mustrain", "HStrain"):
        vector = opt[key]
        if key == "HStrain":
            vector = vector or [0.0] * 6
            if len(vector) != 6:
                raise ValueError("FullProf HStrain: D11,D22,D33,D12,D13,D23")
        if key in ("Size", "Mustrain"):
            count = {"isotropic": 1, "uniaxial": 2, "ellipsoidal": 6, "generalized": 15}[
                opt[key + " model"]
            ]
            if key == "Mustrain" and count == 15 and not vector:
                vector = [1.0, 1.0, 1.0] + [0.0] * 12
            if len(vector) != count:
                raise ValueError(f"{key}: {count} components required")
        for j, value in enumerate(vector):
            p[f"{key}[{j}]"] = value
    for i, peak in enumerate(opt["peaks"], 1):
        p.update(
            {
                f"Peak {i} {k}": v
                for k, v in zip(("position", "intensity", "sigma²", "gamma"), peak, strict=True)
            }
        )
    if any(not isinstance(v, (float, int, np.number)) or not np.isfinite(v) for v in p.values()):
        raise ValueError("FullProf requires finite numeric parameters")
    from .fullprof_profile import additions
    return additions(cfg,p) if opt.get("advanced") else p


def corrected_cell(model, p, i):
    from dataclasses import astuple

    import gemmi

    from .cif_backend import UnitCell
    from .peak_fitting.optimizer import constrained_fit_cell

    values = {k: p[f"P{i + 1}.{k}"] for k in AXES if f"P{i + 1}.{k}" in p}
    cell = astuple(constrained_fit_cell(UnitCell(*model["cell"]), values, model["system"]))
    base = gemmi.UnitCell(*cell)
    d = [p[f"HStrain[{j}]"] for j in range(6)]
    if not any(d):
        return base, cell
    g = np.asarray(base.reciprocal_metric_tensor().as_mat33())
    a, b, c, u, v, w = d
    metric = g + np.array([[a, u / 2, v / 2], [u / 2, b, w / 2], [v / 2, w / 2, c]])
    symmetry = gemmi.SpaceGroup(model["group"]).operations()
    rotations = [np.array(op.rot) / op.DEN for op in symmetry.sym_ops]
    metric = np.mean([r @ metric @ r.T for r in rotations], axis=0)
    direct = np.linalg.inv(metric)
    lengths = np.sqrt(np.diag(direct))
    angles = [
        np.degrees(np.arccos(direct[j, k] / lengths[j] / lengths[k]))
        for j, k in ((1, 2), (0, 2), (0, 1))
    ]
    return gemmi.UnitCell(*lengths, *angles), cell


def width(key, p, options, cell, hkl):
    model = options[key + " model"]
    v = [value for name, value in p.items() if name.startswith(key + "[")]
    if model == "isotropic":
        return v[0]
    basis = np.asarray(cell.frac.mat).T
    n = basis @ hkl
    n /= np.linalg.norm(n)
    if model == "uniaxial":
        axis = basis @ options[key + " axis"]
        cos2 = (n @ axis) ** 2 / (axis @ axis)
        return (
            1 / np.sqrt((1 - cos2) / v[0] ** 2 + cos2 / v[1] ** 2)
            if key == "Size"
            else np.sqrt((1 - cos2) * v[0] ** 2 + cos2 * v[1] ** 2)
        )
    if model == "ellipsoidal":
        a, b, c, u, t, w = v
        return np.linalg.norm(np.array([[a, u, t], [u, b, w], [t, w, c]]) @ n)
    h, k, ell = n
    terms = [
        h**4,
        k**4,
        ell**4,
        h * h * k * k,
        h * h * ell * ell,
        k * k * ell * ell,
        h**3 * k,
        h**3 * ell,
        k**3 * h,
        k**3 * ell,
        ell**3 * h,
        ell**3 * k,
        h * h * k * ell,
        h * k * k * ell,
        h * k * ell * ell,
    ]
    return np.sqrt(max(0.0, np.dot(v, terms)))


def background(p, x, limits, options=None, wavelength=1.540598):
    coeff = [v for k, v in p.items() if k.startswith("Background[")]
    from .external_background import basis
    bg = basis(x,limits,wavelength,options or {"Background":coeff}) @ coeff
    for key in p:
        if key.endswith(" position"):
            from scipy.special import voigt_profile

            prefix = key.removesuffix("position")
            bg += p[prefix + "intensity"] * voigt_profile(
                x - p[key], np.sqrt(p[prefix + "sigma²"]) / 100, p[prefix + "gamma"] / 200
            )
    return bg


def batch(folder, exe, cfg, p, x, y, weights, cancel, deadline):
    import gemmi

    opt = cfg["options"]
    lam = p.get("Lam", cfg["lam"])
    ratio = p.get("I(L2)/I(L1)", 0.0)
    lam2 = cfg["lam2"] if cfg["doublet"] else lam
    const = 0.09 / (np.pi * opt["values"]["Radius"])

    def shift(xx):
        angle = np.radians(xx)
        if "Shift" in p:
            return p["Zero"] - const * (
                4 * p["Shift"] * np.cos(angle / 2) + 100 * p["Transparency"] * np.sin(angle)
            )
        return p["Zero"] - 2 * const * (
            p["DisplaceX"] * np.cos(angle) + p["DisplaceY"] * np.sin(angle)
        )

    grid = x - shift(x)
    if np.any(np.diff(grid) <= 0):
        raise ValueError("Invalid FullProf angular grid")
    bg = background(p, x, cfg["range"], opt, lam)
    if "BF mult" in p:
        bg += p["BF mult"]*cfg["_measured_bg"]
    # The PRF text format rounds small intensities. Use one fixed scale
    # throughout the Jacobian and restore the original units on every output.
    scale = cfg.get("_intensity_scale", 1.)
    write_measurement(
        folder / "fit.dat", grid, (y - bg) * scale, weights / scale**2, fmt="%.18e",
        header="XYDATA\nINTER 1 1 0 0\n!\n!\n!\n!",
    )
    lo, hi = np.interp(cfg["range"], x, grid)
    from .fullprof_profile import block, phase_values
    from .profile_options import phase_options
    parts = []
    cells = []
    lines = []
    for i, m in enumerate(cfg["models"]):
        phase = phase_options(opt,i)
        local = phase_values(p,i)
        split = bool(p["Z"] or "Z" in opt["refine"] or phase["Size model"]!="isotropic"
                     or phase["Mustrain model"]!="isotropic")
        cell, base = corrected_cell(m, local, i)
        cells.append(base)
        sg = gemmi.SpaceGroup(m["group"])
        limit = lam / (2 * np.sin(np.radians(hi / 2)))
        if not limit > 0 or cell.volume / limit**3 > 150000:
            raise ValueError("Check cell size and fit range")
        indices = gemmi.make_miller_array(cell, sg, limit, unique=True) if split else [(1, 0, 0)]
        for hkl in indices:
            theta = np.arcsin(lam / (2 * cell.calculate_d(hkl))) if split else 0.0
            if split and np.degrees(2 * theta) < lo - 1:
                continue
            parts.append(i)
            n = len(parts)
            if split:
                (folder / f"fit{n}.hkl").write_text(
                    "MDS\n 1 0 0\n" + " ".join(map(str, hkl)) + " 1 1.0\n", encoding="ascii"
                )
            size = width("Size", local, phase, cell, hkl)
            strain = width("Mustrain", local, phase, cell, hkl)
            if size <= 0 or strain < 0:
                raise ValueError("Check size and strain")
            u, v, w = [p[k] * 8 * np.log(2) / 10000 for k in "UVW"]
            components = (p["Y"]/100,(p["X"]+p["Z"]*np.cos(theta))/100,
                          np.degrees(4*strain*1e-6),np.degrees(.9*lam/(size*10000)))
            lines.extend(block(cfg,i,p,sg,n,split,cell,(u,v,w),components))
    if not parts or len(parts) > 99:
        raise ValueError(
            "FullProf requires 1–99 profile blocks. Narrow the range for directional widths or Z."
        )
    exclusions = [" ".join(map(str, np.interp(interval, x, grid))) for interval in cfg["excluded"]]
    filtering = opt.get("background_type") == "filter"
    if filtering:
        # The starting baseline is already subtracted from the observations.
        # FullProf updates the additive correction in this private BAC file.
        np.savetxt(folder / "fit.bac",np.column_stack((grid,np.zeros_like(grid))),
                   header="MDS background correction",comments="")
    header = [
        "COMM MDS",
        f"0 {opt.get('npr',7)} {len(parts)} {-2 if filtering else 0} {len(exclusions)} 0 0 1 0 0 1 0 0 0 0 0 0 0 0",
        "0 0 1 0 2 0 4 0 0 1 10 1 1 2 0 0 0",
        f"{lam} {lam2} {ratio} 35 15 0.9 0 {opt.get('asym_limit',90)} 0",
        f"{cfg['cycles']} 0.01 1 1 1 1 {lo} {np.median(np.diff(grid))} {hi} 0 0",
        *exclusions,
        "0",
        "0 0 0 0 0 0 0 0 0",
        "0 0 0 0 0 0",
        "0 0 0 0 0 0",
    ]
    if filtering:
        header[-2:] = [str(int(opt["filter_window"]))]
    if cfg.get("_native_cell"):
        # Conventional cubic cell: one shared parameter for a, b and c.
        header[5] = "1"
        lines[8] = "11 11 11 0 0 0"
    if irf:=opt.get("irf"):
        flags=header[1].split()
        flags[11]=str(int(irf["mode"]))
        header[1]=" ".join(flags)
        header.insert(2,"instrument.irf")
        rows = [" ".join(str(float(v)) for v in row) for row in irf["rows"]]
        if irf["mode"] == 4:
            rows[0] = str(len(rows)-1)
        (folder/"instrument.irf").write_text("! MDS\n"+"\n".join(rows)+"\n",encoding="ascii")
    (folder / "fit.pcr").write_text("\n".join(header + lines) + "\n", encoding="ascii")
    monitor = cfg.get("_monitor")
    if monitor:
        monitor.attach(folder / "fit.log")
    with (
        (folder / "console").open("wb") as log,
        subprocess.Popen(
            [str(exe), "fit", "fit", "y"],
            cwd=folder,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as proc,
    ):
        while proc.poll() is None:
            if monitor:
                monitor.poll(proc)
            if cancel.wait(0.04) or time.monotonic() > deadline:
                proc.kill()
                if cancel.is_set():
                    from .peak_fitting.optimizer import FitCancelledError

                    raise FitCancelledError("Fit cancelled by user.")
                raise TimeoutError("FullProf batch timeout")
    if monitor:
        monitor.poll()
    console = (folder / "console").read_text(errors="replace")
    log = (
        (folder / "fit.log").read_text(errors="replace")
        if (folder / "fit.log").exists()
        else console
    )
    if proc.returncode or "Normal end" not in log:
        raise ValueError("FullProf: " + log[-650:])
    if cfg.get("_native_cell"):
        import re
        report = (folder / "fit.out").read_text(errors="replace")
        match = re.findall(r"Cell_A_ph1_pat1\s+([-+.0-9Ee]+)\s*\(",report)
        if not match:
            raise ValueError("FullProf did not return a refined cubic cell")
        cfg["_native_cell"]["a"] = float(match[-1])
    version = next(
        (line.strip(" *=>") for line in console.splitlines() if "Version" in line), "FullProf"
    )
    profile = (folder / "fit.prf").read_text(errors="replace").splitlines()
    start = next(j for j, line in enumerate(profile) if "Yobs" in line) + 1
    points = np.array(
        [
            line.split()[:5 if filtering else 3]
            for line in profile[start:]
            if len(line.split()) >= 3 and "(" not in line[:20]
        ],
        float,
    )
    idx = np.searchsorted(grid, points[:, 0] - 0.0001)
    if (
        idx.max() >= len(x)
        or len(set(idx)) != len(idx)
        or not np.allclose(grid[idx], points[:, 0], atol=0.00011, rtol=0)
    ):
        raise ValueError("FullProf changed the 2θ grid")
    calculated = np.full_like(x, np.nan, dtype=float)
    calculated[idx] = points[:, 2] / scale + bg[idx]
    if filtering:
        if "Backg" not in profile[start-1].split():
            raise ValueError("FullProf did not report the filtered background")
        bg[idx] += points[:,4] / scale
    refs = []
    widths = []
    ids = []
    for j, i in enumerate(parts, 1):
        rows = (folder / f"fit{j}.hkl").read_text().splitlines()[2:]
        for line in rows:
            if not line.strip():
                continue
            h, k, ell, mult, area, err, pos, w = map(float, line.split()[:8])
            d = lam / (2 * np.sin(np.radians(pos / 2)))
            refs.append([h, k, ell, mult, d, pos + shift(pos), 0, 0, area / scale, err / scale])
            widths.append(w)
            ids.append(i)
    if set(ids) != set(range(len(cells))):
        raise ValueError("No FullProf reflections for one or more phases")
    from .engine_files import capture
    files = capture(folder, "FullProf") if monitor and not cfg.get("_native_cell") else {}
    return (
        version,
        cells,
        dict(files=files, y=calculated, bg=bg, refs=np.array(refs), widths=widths, phase_indices=ids,
             batch_cycles=monitor.cycle if monitor else 0, evaluation=monitor.trial if monitor else 0),
        "Convergence reached" in log,
    )


def _bounds(key, cfg):
    """Bounds on direct lengths and magnitudes, not signed tensor terms."""
    if key in cfg["options"].get("sequence_bounds",{}):
        low,high=cfg["options"]["sequence_bounds"][key]
        lo,hi=_bounds(key,{**cfg,"options":{**cfg["options"],"sequence_bounds":{}}})
        return max(low,lo),min(high,hi)
    if key in cfg.get("instrument_bounds", {}):
        return cfg["instrument_bounds"][key]
    if key.startswith("P") and "." in key:
        axis = key.split(".")[-1]
        if axis in AXES:
            return cfg.get("cell_bounds", {}).get(
                key, (1e-8, np.inf if axis in ("a", "b", "c") else 179.999999)
            )
    from .profile_options import phase_options
    prefix, _, key = key.rpartition(".")
    opt = phase_options(cfg["options"], int(prefix[1:])-1 if prefix else 0)
    if key.startswith("Mustrain[") and opt["Mustrain model"] != "generalized":
        return 0.0, np.inf
    if key == "SH/L":
        return 0.0, np.inf
    if (
        key in ("Lam", "W", "I(L2)/I(L1)")
        or key.endswith(("sigma²", "gamma"))
        or key in ("Size[0]", "Size[1]", "Size[2]")
    ):
        return 1e-10, np.inf
    from .profile_options import bounds
    return bounds(key)


def execute(paths, cfg, x, y, weights, cancel, progress=None) -> tuple[dict, dict]:
    from scipy.optimize import least_squares

    from .engine_monitor import EngineMonitor, correlations

    exe = installation(*paths)
    from .external_background import prepare

    opt = cfg["options"]
    base = 0.0
    if opt.get("advanced") and opt.get("background_table"):
        from .external_background import table_baseline

        m = (x >= cfg["range"][0]) & (x <= cfg["range"][1])
        for a, b in cfg["excluded"]:
            m &= (x < a) | (x > b)
        base = table_baseline(opt, x, m) * (
            opt.get("rules", {}).get("BF mult", {}).get("value", 1.0) or 0.0
        )
    cfg = prepare(cfg, x, y - base, weights)
    p = coefficients(cfg)
    flags = cfg["options"]["refine"]
    from .profile_options import key_of, plan

    aliases = {key_of(k): k for k in p}
    rules = cfg["options"].get("rules", {})
    compiled = plan(
        rules, {key_of(k): v for k, v in p.items()}, {key_of(k): _bounds(k, cfg) for k in p}
    )
    for key, row in compiled.items():
        p[aliases[key]] = row["value"]

    def active(key):
        if key_of(key) in compiled:
            return compiled[key_of(key)]["free"]
        return refinement_key(key) in expanded_flags(flags) or (
            key.startswith("Background[") and "Background" in flags
        )

    names = [k for k in p if active(k)]

    def unpack(vector):
        trial = {**p, **dict(zip(names, vector, strict=True))}
        for key, row in compiled.items():
            if row["ref"]:
                trial[aliases[key]] = trial[aliases[row["ref"]]] * row["factor"] + row["offset"]
        return trial

    def limits(key):
        row = compiled.get(key_of(key))
        return (row["lo"], row["hi"]) if row else _bounds(key, cfg)

    mask = (x >= cfg["range"][0]) & (x <= cfg["range"][1])
    for lo, hi in cfg["excluded"]:
        mask &= (x < lo) | (x > hi)
    if "BF mult" in p:
        from .external_background import table_baseline

        cfg = {**cfg, "_measured_bg": table_baseline(cfg["options"], x, mask)}
    deadline = cfg.get("_deadline", time.monotonic() + 3600)
    from concurrent.futures import ThreadPoolExecutor
    from os import cpu_count

    from .external_background import basis

    mode = cfg["options"].get("speed_mode", "Standard")
    outer_limit = outer_step_limit(cfg["options"], cfg["cycles"])
    count = 0
    monitor = EngineMonitor("FullProf", cfg["cycles"], progress, outer=bool(names))
    monitor.measured_rwp = True
    denominator = np.linalg.norm((y + cfg.get("_baseline", 0.))[mask]*np.sqrt(weights[mask]))
    maximum = float(np.max(np.abs(y[mask])))
    scale = 10000. / maximum if 0 < maximum < 1000 or maximum > 100000 else 1.
    cfg = {**cfg, "_monitor": monitor, "_intensity_scale": scale}
    cache = {}

    def launch(vector, context):
        if cancel.is_set():
            from .peak_fitting.optimizer import FitCancelledError
            raise FitCancelledError("Fit cancelled by user.")
        trial_params = unpack(vector)
        with tempfile.TemporaryDirectory(prefix="mds-fp-") as tmp:
            return batch(Path(tmp), exe, context, trial_params, x, y, weights, cancel, deadline)

    def evaluate(vector):
        nonlocal count
        p.update(unpack(vector))
        key = vector.tobytes()
        if key in cache:
            return cache[key]
        count += 1
        monitor.trial = count
        monitor.report("Starting batch")
        result = launch(vector, cfg)
        # Keep the base evaluation throughout finite differencing. The final
        # accepted vector often matches it, saving one entire process launch.
        if len(cache) >= 2:
            cache.pop(next(reversed(cache)))
        cache[key] = result
        return result

    observed, root_weights = y[mask], np.sqrt(weights[mask])

    def report_score(calc, stage):
        if denominator > 0:
            score = np.linalg.norm((calc[mask]-observed)*root_weights)/denominator
            monitor.report(f"{stage} · Rwp {100*score:.5g}%")

    def residual(vector):
        diff = evaluate(vector)[2]["y"][mask] - observed
        if not np.isfinite(diff).all():
            raise ValueError("FullProf did not return the measured points in range")
        return diff * root_weights

    initial = np.array([p[key] for key in names], float)

    bg_columns = [i for i,key in enumerate(names) if key.startswith("Background[")]
    linear = bool(bg_columns) and cfg["options"].get("background_type") != "filter"
    # A native Jbt=2 proposal is never used directly for reporting. Verify
    # it on the same objective with the cell locked before accepting it.
    if (mode == "Fast" and not cfg["options"].get("advanced") and "P1.a" in names and len(cfg["models"]) == 1
            and cfg["models"][0]["system"] == "cubic" and not cfg["excluded"]
            and not any(p[f"HStrain[{j}]"] for j in range(6))
            and not (p["Z"] or "Z" in flags or "HStrain" in flags)
            and all(cfg["options"][k+" model"]=="isotropic" for k in ("Size","Mustrain"))
            and cfg["options"].get("background_type") != "filter"
            and not cfg["options"].get("robust_profile")):
        proposal = {"a": p["P1.a"]}
        try:
            count += 1
            monitor.trial = count
            monitor.report("Native cell refinement")
            launch(initial, {**cfg, "_native_cell":proposal})
            candidate = initial.copy()
            j = names.index("P1.a")
            candidate[j] = proposal["a"]
            lower_cell,upper_cell = _bounds(names[j],cfg)
            if (lower_cell <= candidate[j] <= upper_cell
                    and 1e-5 < abs(candidate[j]/initial[j]-1) < .01
                    and np.linalg.norm(residual(candidate)) < np.linalg.norm(residual(initial))):
                initial = candidate
                monitor.report("Accepted native cell proposal")
        except (OSError,ValueError):
            monitor.report("Using initial cell")
    reuse = {}
    previous: tuple[np.ndarray, float] | None = None
    stable = 0

    def jac(vector):
        nonlocal count, previous, stable
        base = residual(vector)
        accepted = cache[vector.tobytes()]
        report_score(accepted[2]["y"], "Accepted step")
        cache.clear()
        cache[vector.tobytes()] = accepted
        # Check only accepted iterates, never derivative probes or rejected steps.
        if previous is not None and mode == "Fast" and not cfg["options"].get("robust_profile"):
            last, norm = previous
            change = abs(np.linalg.norm(base) - norm) / max(norm, 1e-30)
            step_norm = np.max(abs(vector-last) / np.maximum(1.,abs(last)))
            stable = stable + 1 if change < 1e-6 and step_norm < 1e-5 else 0
            if stable >= 2 and accepted[3]:
                raise _Plateau(vector.copy())
        previous = vector.copy(), float(np.linalg.norm(base))
        changes = np.empty((len(base),len(names)))
        probes = []
        if linear and mode == "Fast":
            matrix = basis(x[mask],cfg["range"],p.get("Lam",cfg["lam"]),cfg["options"])
            for i in bg_columns:
                changes[:,i] = matrix[:,int(names[i][11:-1])] * root_weights
        for i, key in enumerate(names):
            if linear and i in bg_columns and mode == "Fast" and i in reuse:
                origin, correction, age = reuse[i]
                drift = abs(vector-origin) / np.maximum(1.,abs(origin))
                if age < 2 and np.max(drift) < .02:
                    changes[:,i] += correction
                    reuse[i] = origin, correction, age + 1
                    continue
            trial = vector.copy()
            step = max(
                abs(trial[i]) * 1e-4,
                {
                    "Zero": 0.001,
                    "Shift": 1,
                    "DisplaceX": 1,
                    "DisplaceY": 1,
                    "Transparency": 0.01,
                    "Mustrain": 1,
                    "HStrain": 1e-6,
                    "SH/L": 0.0001,
                }.get(flag_for(key), 0.001),
            )
            if flag_for(key) in ("Cell", "Lam"):
                step = max(abs(trial[i]) * 1e-5, 1e-5)
            if trial[i] + step > upper[i]:
                left, right = trial[i]-lower[i], upper[i]-trial[i]
                step = -min(step, left) if left > right else right
            trial[i] += step
            probes.append((i,step,trial))

        def differentiate(probe):
            i, step, trial = probe
            # Separate files, parameters and monitors. Only the parent reports UI events.
            result = launch(trial, {**cfg, "_monitor": None})
            diff = (result[2]["y"][mask]-observed)*root_weights
            if not np.isfinite(diff).all():
                raise ValueError("FullProf returned non-finite derivatives")
            return i, (diff-base) / step

        if probes:
            workers = min(4, len(probes), max(1,(cpu_count() or 2)//2))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for i, column in pool.map(differentiate, probes):
                    count += 1
                    monitor.trial = count
                    monitor.report("Profile derivatives")
                    if linear and mode == "Fast" and i in bg_columns:
                        # Exact linear background plus the local response of
                        # extracted reflection intensities to that coefficient.
                        reuse[i] = vector.copy(), column-changes[:,i], 0
                    changes[:,i] = column
        return changes

    class _Plateau(Exception):
        pass

    robust = False
    solution = None
    if names:
        # A user-selected robust outer loss limits leverage from unmodelled
        # reflections. Keep the measured weights and reported Rwp unchanged.
        robust = cfg["options"].get("robust_profile", False)
        adjacent = np.diff(y)[mask[1:] & mask[:-1]]
        noise = float(np.median(np.abs(adjacent - np.median(adjacent)))) if len(adjacent) else 0.
        threshold = max(2.5*noise, maximum*1.e-4, np.finfo(float).eps) * np.median(root_weights)

        lower, upper = zip(*(limits(key) for key in names), strict=True)
        try:
            solution = least_squares(
                residual,
                initial,
                jac=cast(Any, jac),
                bounds=(lower, upper),
                x_scale="jac",
                loss="soft_l1" if robust else "linear",
                f_scale=threshold if robust else 1.,
                max_nfev=min(outer_limit,cfg.get("stage_limit",outer_limit)),
                ftol=cfg.get("stage_tol",1e-7 if mode == "High precision" else 1e-5),
                xtol=1e-8 if mode == "High precision" else 1e-6,
            )
        except _Plateau as stop:
            from scipy.optimize import OptimizeResult
            solution = OptimizeResult(x=stop.args[0], jac=None, success=True,
                                      message="Stable weighted residual and parameter steps")
    version, cells, data, ok = evaluate(solution.x if solution is not None else initial)
    if mode == "Fast" and names and (not ok or (solution is not None and not solution.success)):
        monitor.report("Verifying with full derivatives")
        options = {**cfg["options"], "speed_mode":"Standard"}
        retry, data = execute(paths,{**cfg,"options":options,"_deadline":deadline},x,y,weights,cancel,progress)
        retry["message"] = "Standard verification after Fast mode. " + retry["message"]
        retry["evaluations"] += count
        retry["trace"] = monitor.log()+"\n"+retry["trace"]
        return retry,data
    output = {k.removeprefix("P1."):v for k,v in p.items() if not (k.startswith("P1.") and k[3:] in AXES)}
    warnings = []
    covariance = None
    if solution is not None and solution.jac is not None and names:
        try:
            # Use the already evaluated weighted Jacobian, never rerun the fit.
            _, singular, vt = np.linalg.svd(solution.jac, full_matrices=False)
            if len(singular) == len(names) and singular[-1] > singular[0] * max(solution.jac.shape) * np.finfo(float).eps:
                covariance_root = vt.T / singular
                normal_inverse = covariance_root @ covariance_root.T
                warnings = correlations(names, normal_inverse)
                dof = mask.sum()-len(names)-len(data["refs"]) if "refs" in data else 0
                if dof>0 and not robust and solution.success:
                    covariance = (normal_inverse * (2*solution.cost/dof)).tolist()
            else:
                warnings = ["Parameter correlations unavailable: rank-deficient Jacobian."]
        except np.linalg.LinAlgError:
            warnings = ["Parameter correlations unavailable: Jacobian decomposition failed."]
    converged = ok and (solution is None or solution.success)
    monitor.trial = data.get("evaluation", count)
    report_score(data["y"], "Converged" if converged else "Not converged")
    return dict(
        version="FullProf · " + version,
        cell=cells[0],
        params=output,
        count=len(names),
        cycles=data.get("batch_cycles", 0),
        evaluations=count,
        trace=monitor.log(),
        warnings=warnings,
        message="Jbt=2 · " + ("" if ok else "FullProf intensity extraction did not converge. ")
                + (solution.message if solution is not None else "intensity extraction"),
        converged=converged, extraction_ok=bool(ok), optimization_ok=bool(solution is None or solution.success),
        cov_names=[k.removeprefix("P1.") for k in names], covariance=covariance,
    ), data
