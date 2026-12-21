"""Self-contained script executed only by the user's GSAS-II interpreter."""

SCRIPT = r"""
import json
import sys
from pathlib import Path

import numpy as np

cfg = json.loads(Path("input.json").read_text(encoding="utf-8"))
if sys.argv[1]:
    sys.path.insert(0, sys.argv[1])
from GSASII import GSASIIscriptable as G, GSASIIstrMain, GSASIIspc, GSASIIpwd

options = cfg["options"]
values = options["values"]
refine = set(options["refine"])
def calculate():
    project = G.G2Project(newgpx="fit.gpx")
    instrument = {key: values[key] for key in ("U", "V", "W", "X", "Y", "Z", "SH/L")}
    instrument["Zero"] = cfg["zero"]
    if cfg["doublet"]:
        instrument.update({"Lam1":cfg["lam"], "Lam2":cfg["lam2"], "I(L2)/I(L1)":cfg["ratio"]})
    else:
        instrument["Lam"] = cfg["lam"]
    lines = ["#GSAS-II instrument parameter file", "Type:PXC;Polariz.:0.7;Azimuth:0"]
    lines.extend(f"{key}:{float(value)}" for key, value in instrument.items())
    Path("fit.instprm").write_text("\n".join(lines) + "\n", encoding="ascii")
    hist = project.add_powder_histogram("data.xye", "fit.instprm", fmthint="xye")
    models = cfg.get("models") or [cfg]
    phases = []
    for i,m in enumerate(models):
        phase = project.add_phase(phasename=f"phase{i}", histograms=[hist], spacegroup=m["group"], cell=m["cell"])
        phase.set_refinements({"LeBail": True})
        phases.append(phase)
    hist.data["Limits"][1:] = [cfg["range"], *cfg["excluded"]]
    sample = hist.data["Sample Parameters"]
    sample["Scale"][1] = False
    sample["Type"] = options["geometry"]
    sample["Gonio. radius"] = values["Radius"]
    sample["SurfRoughA"] = [1.,False]
    sample["SurfRoughB"] = [0.,False]
    positions = ("Shift","Transparency") if sample["Type"] == "Bragg-Brentano" else ("DisplaceX","DisplaceY")
    for key in positions:
        sample[key] = [values[key], key in refine]
    for key in instrument:
        hist.InstrumentParameters[key][2] = key in refine
    background = hist.data["Background"]
    coeff = options["Background"]
    background[0] = ["chebyschev-1", "Background" in refine, len(coeff), *coeff]
    for peak in options["peaks"]:
        background[1]["peaksList"].append([item for value in peak for item in (value, "Peaks" in refine)])
    background[1]["nPeaks"] = len(options["peaks"])
    for i,phase in enumerate(phases,1):
        prior = options.get("phase_seeds",{}).get(f"P{i}",{})
        hap = phase.data["Histograms"][hist.name]
        sg = phase.data["General"]["SGData"]
        for key in ("Size", "Mustrain"):
            model = options[key + " model"]
            target = hap[key]
            target[0] = model
            target[3] = options[key + " axis"]
            size = 1 if model == "isotropic" else 2
            slot = 1
            if model in ("ellipsoidal", "generalized"):
                slot = 4
                size = len(target[4])
            vector = prior.get(key,options[key]) or target[slot][:size]
            if model == "generalized" and len(vector) != size:
                raise ValueError("Mustrain components: " + ", ".join(GSASIIspc.MustrainNames(sg)))
            if len(vector) != size:
                raise ValueError(f"{key} requires {size} values for this symmetry and model.")
            target[slot][:size] = vector
            target[slot+1][:size] = [key in refine] * size
        names = GSASIIspc.HStrainNames(sg)
        strain = prior.get("HStrain",options["HStrain"]) or [0.] * len(names)
        if len(strain) != len(names):
            raise ValueError("HStrain components: " + ", ".join(names))
        hap["HStrain"] = [strain, ["HStrain" in refine and key != "eA" for key in names]]
    project.set_Controls("cycles", 0)
    project.save()
    # First build the reflection list from symmetry. GSASIIscriptable.refine
    # alone assumes an existing Le Bail reflection list.
    print("MDS: reflections",flush=True)
    GSASIIstrMain.Refine(project.filename, newLeBail=True)
    print("MDS: intensities",flush=True)
    ok, outcome = GSASIIstrMain.DoLeBail(project.filename, cycles=cfg["cycles"])
    if not ok:
        raise ValueError(outcome.get("msg","Le Bail extraction failed"))
    project.reload()
    for phase in phases:
        phase.set_refinements({"Cell": "Cell" in refine})
    if refine:
        project.set_Controls("cycles", cfg["cycles"])
        print("MDS: refinement",flush=True)
        project.refine()
        if not project.data["Covariance"]["data"]["varyList"]:
            raise ValueError("GSAS-II could not refine any requested parameters. Check the fit range and correlations.")
    cov = project.data["Covariance"]["data"]
    results = cov["Rvals"]
    parts = [hist.reflections()[f"phase{i}"]["RefList"] for i in range(len(phases))]
    if not all(len(part) for part in parts):
        raise ValueError("No reflections in range for one or more phases")
    refs = np.concatenate(parts)
    phase_indices = np.repeat(np.arange(len(parts)), list(map(len, parts)))
    sample = hist.data["Sample Parameters"]
    params = {key:float(hist.InstrumentParameters[key][1]) for key in instrument}
    params.update({key:float(sample[key][0]) for key in positions})
    info = phases[0].data["Histograms"][hist.name]
    sg = phases[0].data["General"]["SGData"]
    names = GSASIIspc.HStrainNames(sg)
    params.update(dict(zip(names,info["HStrain"][0])))
    for key in ("Size","Mustrain"):
        model = info[key][0]
        components = info[key][1][:1 if model=="isotropic" else 2]
        if model in ("ellipsoidal","generalized"):
            components = info[key][4]
        labels = GSASIIspc.MustrainNames(sg) if model=="generalized" else range(len(components))
        params.update({f"{key}[{label}]":float(value) for label,value in zip(labels,components)})
    params.update({f"Background[{i}]":float(c) for i,c in enumerate(hist.data["Background"][0][3:])})
    for i,peak in enumerate(hist.data["Background"][1]["peaksList"]):
        params.update({f"Peak {i+1} {k}":float(v) for k,v in zip(("position","intensity","sigma²","gamma"),peak[::2])})
    errors = {}
    phase = phases[0]
    if "Cell" in refine and cov.get("covMatrix") is not None:
        _, esd = phase.get_cell_and_esd()
        errors = {key.split("_")[-1]:float(value) for key,value in esd.items() if value and np.isfinite(value)}
    for i, other in enumerate(phases[1:], 2):
        info = other.data["Histograms"][hist.name]
        sg = other.data["General"]["SGData"]
        params.update({f"P{i}.{k}":float(v) for k,v in zip(GSASIIspc.HStrainNames(sg),info["HStrain"][0])})
        for key in ("Size","Mustrain"):
            model = info[key][0]
            components = info[key][4] if model in ("ellipsoidal","generalized") else info[key][1][:1 if model=="isotropic" else 2]
            params.update({f"P{i}.{key}[{j}]":float(value) for j,value in enumerate(components)})
        params.update({f"P{i}.{k}":float(v) for k,v in zip(("a","b","c","alpha","beta","gamma"),other.data["General"]["Cell"][1:7])})
    summary = dict(cell_errors=errors,version=str(G.GSASIIpath.getG2VersionInfo()).strip(), cell=phase.data["General"]["Cell"][1:7],
                   params=params, count=len(cov["varyList"]), message=results.get("msg",""),
                   converged=not refine or bool(results.get("converged")), cycles=int(results.get("num cyc",0)))
    return summary, hist, refs, phase_indices

free = cfg.get("free_axes", [])
if free:
    import os, tempfile, shutil
    from scipy.optimize import least_squares
    root = Path.cwd()
    xy = np.loadtxt("data.xye")
    use = (xy[:,0] >= cfg["range"][0]) & (xy[:,0] <= cfg["range"][1])
    for lo,hi in cfg["excluded"]:
        use &= (xy[:,0] < lo) | (xy[:,0] > hi)
    last = {}
    def trial(vector):
        for (i,indices),value in zip(free,vector):
            for j in indices:
                cfg["models"][i]["cell"][j] = float(value)
        key = vector.tobytes()
        if key in last:
            return last[key]
        with tempfile.TemporaryDirectory(dir=root) as temp:
            try:
                os.link(root/"data.xye", Path(temp)/"data.xye")
            except OSError:
                shutil.copyfile(root/"data.xye", Path(temp)/"data.xye")
            os.chdir(temp)
            try:
                result = calculate()
                last.clear()
                last[key] = result
                return result
            finally:
                os.chdir(root)
    def residual(vector):
        _, result, _, _ = trial(vector)
        return (result.getdata("Ycalc").data[use]-xy[use,1])/xy[use,2]
    initial = np.array([cfg["models"][i]["cell"][indices[0]] for i,indices in free])
    solution = least_squares(residual,initial,diff_step=1e-5,x_scale="jac",
        bounds=(1e-8,[179.999999 if ids[0]>=3 else np.inf for _,ids in free]),
        max_nfev=max(4,cfg["cycles"]))
    summary,hist,refs,phase_indices = trial(solution.x)
    summary["count"] += len(free)
    summary["converged"] = summary["converged"] and bool(solution.success)
    summary["message"] = "Selected cell axes (outer least squares): " + solution.message
else:
    summary,hist,refs,phase_indices = calculate()
Path("result.json").write_text(json.dumps(summary,allow_nan=False,default=float),encoding="utf-8")
np.savez("result.npz",x=hist.getdata("X").data,y=hist.getdata("Ycalc").data,
         bg=hist.getdata("Background").data,refs=refs[:,:10],phase_indices=phase_indices,
         widths=[GSASIIpwd.getgamFW(r[7],np.sqrt(max(0,r[6])))/100 for r in refs])
"""
