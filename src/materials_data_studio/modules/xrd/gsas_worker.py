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

import inspect
telemetry = Path("cycles.jsonl").resolve()
trial_number = 0

def notify(stage, number=0, rwp=None):
    try:
        with telemetry.open("a", encoding="ascii") as stream:
            print(json.dumps([trial_number, stage, number, rwp], allow_nan=False), file=stream)
    except (OSError, ValueError):
        pass

def observe(stage, counts):
    def update(histograms, index=None, *unused, **kwargs):
        if index is None or not isinstance(histograms, dict):
            return
        number = int(index) + 1
        counts[stage] = number
        value = None
        for key, hist in histograms.items():
            if str(key).startswith("PWDR") and isinstance(hist, dict):
                if stage=="Le Bail":
                    parts=[np.asarray(info["RefList"]) for info in hist.get("Reflection Lists",{}).values() if isinstance(info,dict) and "RefList" in info]
                    if parts and all(r.ndim==2 and r.shape[1]>8 and len(r) for r in parts):
                        current=np.concatenate([r[:,8] for r in parts])
                        previous=counts.get("last_intensities")
                        if previous is not None and current.shape==previous.shape:
                            scale=np.linalg.norm(previous)
                            if scale>0:
                                counts["stable"]=bool(np.linalg.norm(current-previous)<=scale*cfg.get("intensity_tol",1.e-5))
                        counts["last_intensities"]=current
                raw = hist.get("Residuals", {}).get("wR")
                if raw is not None and np.isfinite(raw):
                    value = float(raw)
                break
        notify(stage, number, value)
    return update

def with_progress(fn, stage, counts):
    # Older engines may not offer the optional plotting callback.
    if "refPlotUpdate" not in inspect.signature(fn).parameters:
        return fn
    def wrapped(*args, **kwargs):
        if kwargs.get("refPlotUpdate") is None:
            kwargs["refPlotUpdate"] = observe(stage, counts)
        return fn(*args, **kwargs)
    return wrapped

options = cfg["options"]
values = dict(options["values"])
rules=cfg.get("terms",{})
explicit={k:row["value"] for k,row in rules.items()}
custom=[k for k,row in rules.items() if row["free"]]
source=np.loadtxt("data.xye") if "measured_bg" in cfg else None
def apply_terms():
    for k,row in rules.items():
        if row["ref"]:explicit[k]=row["factor"]*explicit[row["ref"]]+row["offset"]
    for key,(index,axes) in cfg.get("cell_links",{}).items():
        for axis in axes:cfg["models"][index]["cell"][axis]=explicit[key]
def baseline():
    return np.asarray(cfg["measured_bg"])*explicit.get("BF mult",1.)
apply_terms()
refine = set(options["refine"])-set(explicit)
free_background = {i for i in range(len(options["Background"])) if f"Background[{i}]" in refine}
if free_background:
    # GSAS-II analytic derivatives assume one contiguous block beginning
    # at Back;0. Fit selected terms in the same outer solve as partial cells.
    refine = {key for key in refine if not key.startswith("Background[")}
def calculate():
    global trial_number
    trial_number += 1
    counts = {}
    if source is not None:
        obs=source.copy()
        obs[:,1]-=baseline()
        np.savetxt("data.xye",obs,fmt="%.17g")
    values.update({key:v for key,v in explicit.items() if key in values})
    project = G.G2Project(newgpx="fit.gpx")
    instrument = {key: values[key] for key in ("U", "V", "W", "X", "Y", "Z", "SH/L")}
    instrument["Zero"] = cfg["zero"]
    if cfg["doublet"]:
        instrument.update({"Lam1":cfg["lam"], "Lam2":cfg["lam2"], "I(L2)/I(L1)":cfg["ratio"]})
    else:
        instrument["Lam"] = cfg["lam"]
    instrument.update({k:v for k,v in explicit.items() if k in instrument})
    lines = ["#GSAS-II instrument parameter file", "Type:PXC;Polariz.:0.7;Azimuth:0"]
    lines.extend(f"{key}:{float(value)}" for key, value in instrument.items())
    Path("fit.instprm").write_text("\n".join(lines) + "\n", encoding="ascii")
    hist = project.add_powder_histogram("data.xye", "fit.instprm", fmthint="xye")
    models = cfg.get("models") or [cfg]
    native_groups=set()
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
    background[0] = [options.get("background_type","chebyschev-1"), "Background" in refine, len(coeff), *coeff]
    terms = options.get("debye",[])
    background[1]["nDebye"] = len(terms)
    background[1]["debyeTerms"] = [[item for value in row for item in (value,"Debye" in refine)] for row in terms]
    for peak in options["peaks"]:
        background[1]["peaksList"].append([item for value in peak for item in (value, "Peaks" in refine)])
    background[1]["nPeaks"] = len(options["peaks"])
    for i,phase in enumerate(phases,1):
        prefix=f"P{i}."
        local={**options,**options.get("phase_profiles",{}).get(f"P{i}",{})}
        prior = options.get("phase_seeds",{}).get(f"P{i}",{})
        hap = phase.data["Histograms"][hist.name]
        sg = phase.data["General"]["SGData"]
        for key in ("Size", "Mustrain"):
            model = local[key + " model"]
            target = hap[key]
            target[0] = model
            target[3] = local[key + " axis"]
            size = 1 if model == "isotropic" else 2
            slot = 1
            if model in ("ellipsoidal", "generalized"):
                slot = 4
                size = len(target[4])
            vector = prior.get(key,local[key]) or target[slot][:size]
            if model == "generalized" and len(vector) != size:
                raise ValueError("Mustrain components: " + ", ".join(GSASIIspc.MustrainNames(sg)))
            if len(vector) != size:
                raise ValueError(f"{key} requires {size} values for this symmetry and model.")
            labels=[prefix+f"{key}[{j}]" for j in range(size)]
            if any(k.startswith(prefix+key+"[") and k not in labels for k in explicit):
                raise ValueError("Invalid "+prefix+key+" component")
            if any(k not in explicit for k in labels): native_groups.add(key)
            target[slot][:size]=[explicit.get(k,v) for k,v in zip(labels,vector)]
            target[slot+1][:size]=[key in refine and k not in explicit for k in labels]
            if prefix+key+" mix" in explicit:
                target[1][2]=explicit[prefix+key+" mix"]
                target[2][2]=False
        names = GSASIIspc.HStrainNames(sg)
        strain = prior.get("HStrain",local["HStrain"]) or [0.] * len(names)
        if len(strain) != len(names):
            raise ValueError("HStrain components: " + ", ".join(names))
        labels=[prefix+f"HStrain[{j}]" for j in range(len(names))]
        if any(k.startswith(prefix+"HStrain[") and k not in labels for k in explicit):
            raise ValueError("Invalid "+prefix+"HStrain component")
        if any(k not in explicit and name!="eA" for k,name in zip(labels,names)):
            native_groups.add("HStrain")
        hap["HStrain"] = [[explicit.get(k,v) for k,v in zip(labels,strain)],
                          ["HStrain" in refine and key != "eA" and k not in explicit for k,key in zip(labels,names)]]
    refine.difference_update({"Size","Mustrain","HStrain"}-native_groups)
    project.set_Controls("cycles", 0)
    project.save()
    # First build the reflection list from symmetry. GSASIIscriptable.refine
    # alone assumes an existing Le Bail reflection list.
    notify("Generating reflections")
    GSASIIstrMain.Refine(project.filename, newLeBail=True)
    notify("Extracting intensities")
    extract = with_progress(GSASIIstrMain.DoLeBail, "Le Bail", counts)
    ok, outcome = extract(project.filename, cycles=cfg["cycles"])
    if not ok:
        raise ValueError(outcome.get("msg","Le Bail extraction failed"))
    project.reload()
    for phase in phases:
        phase.set_refinements({"Cell": "Cell" in refine})
    if refine:
        project.set_Controls("cycles", cfg["cycles"])
        notify("Refining parameters")
        # Keep G2Project's indexing, constraint checks and reload. This
        # temporary adapter exists only inside the isolated worker.
        original = GSASIIstrMain.Refine
        try:
            GSASIIstrMain.Refine = with_progress(original, "Refinement", counts)
            project.refine()
        finally:
            GSASIIstrMain.Refine = original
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
        labels = GSASIIspc.MustrainNames(sg) if model=="generalized" and not options.get("advanced") else range(len(components))
        params.update({f"{key}[{label}]":float(value) for label,value in zip(labels,components)})
    params.update({f"Background[{i}]":float(c) for i,c in enumerate(hist.data["Background"][0][3:])})
    for i,peak in enumerate(hist.data["Background"][1]["peaksList"]):
        params.update({f"Peak {i+1} {k}":float(v) for k,v in zip(("position","intensity","sigma²","gamma"),peak[::2])})
    for i,row in enumerate(hist.data["Background"][1]["debyeTerms"]):
        params.update({f"Debye {i+1} {k}":float(v) for k,v in zip(("A","R","U"),row[::2])})
    errors = {}
    phase = phases[0]
    if "Cell" in refine and cov.get("covMatrix") is not None:
        _, esd = phase.get_cell_and_esd()
        errors = {key.split("_")[-1]:float(value) for key,value in esd.items() if value and np.isfinite(value)}
    for i, other in enumerate(phases[1:], 2):
        if "Cell" in refine and cov.get("covMatrix") is not None:
            _, esd = other.get_cell_and_esd()
            errors.update({f"P{i}."+k.split("_")[-1]:float(v) for k,v in esd.items() if v and np.isfinite(v)})
        info = other.data["Histograms"][hist.name]
        sg = other.data["General"]["SGData"]
        params.update({f"P{i}.{k}":float(v) for k,v in zip(GSASIIspc.HStrainNames(sg),info["HStrain"][0])})
        for key in ("Size","Mustrain"):
            model = info[key][0]
            components = info[key][4] if model in ("ellipsoidal","generalized") else info[key][1][:1 if model=="isotropic" else 2]
            params.update({f"P{i}.{key}[{j}]":float(value) for j,value in enumerate(components)})
        params.update({f"P{i}.{k}":float(v) for k,v in zip(("a","b","c","alpha","beta","gamma"),other.data["General"]["Cell"][1:7])})
    if options.get("advanced"):
        for i,ph in enumerate(phases,1):
            hap=ph.data["Histograms"][hist.name]
            prefix=f"P{i}." if i>1 else ""
            for key in ("Size","Mustrain"):
                params[prefix+key+" mix"]=float(hap[key][1][2])
            for label in GSASIIspc.HStrainNames(ph.data["General"]["SGData"]):
                params.pop(prefix+label,None)
            for j,v in enumerate(hap["HStrain"][0]):
                params[prefix+f"HStrain[{j}]"]=float(v)
        if source is not None:params["BF mult"]=explicit.get("BF mult",1.)
    summary = dict(extraction_ok=counts.get("stable"),cell_errors=errors,version=str(G.GSASIIpath.getG2VersionInfo()).strip(), cell=phase.data["General"]["Cell"][1:7],
                   params=params, count=len(cov["varyList"]), message=results.get("msg",""),
                   converged=not refine or bool(results.get("converged")),
                   cycles=counts.get("Refinement", int(results.get("num cyc") or 0)) if refine else counts.get("Le Bail",cfg["cycles"]),
                   extracted=counts.get("Le Bail",cfg["cycles"]), refined=bool(refine))
    if refine:
        matrix = cov.get("covMatrix")
        names = cov.get("varyList", [])
        if matrix is not None and np.shape(matrix) == (len(names),len(names)) and np.isfinite(matrix).all():
            summary["cov_names"] = list(map(str,names))
            summary["covariance"] = np.asarray(matrix).tolist()
        notify("Optimizer finished" if summary["converged"] else "Not converged")
    return summary, hist, refs, phase_indices

free = cfg.get("free_axes", [])
terms = sorted(free_background)
if free or terms or custom:
    import os, tempfile, shutil
    from scipy.optimize import least_squares
    root = Path.cwd()
    xy = source if source is not None else np.loadtxt("data.xye")
    use = (xy[:,0] >= cfg["range"][0]) & (xy[:,0] <= cfg["range"][1])
    for lo,hi in cfg["excluded"]:
        use &= (xy[:,0] < lo) | (xy[:,0] > hi)
    last = {}
    best = [None, np.inf]
    def trial(vector):
        for (i,indices),value in zip(free,vector[:len(free)]):
            for j in indices:
                cfg["models"][i]["cell"][j] = float(value)
        for idx,value in zip(terms,vector[len(free):]):
            options["Background"][idx] = float(value)
        explicit.update(zip(custom,map(float,vector[len(free)+len(terms):])))
        apply_terms()
        key = vector.tobytes()
        if key in last:
            return last[key]
        with tempfile.TemporaryDirectory(dir=root) as temp:
            try:
                if source is None:os.link(root/"data.xye", Path(temp)/"data.xye")
            except OSError:
                shutil.copyfile(root/"data.xye", Path(temp)/"data.xye")
            os.chdir(temp)
            try:
                result = calculate()
                result[0]["_files"] = {name:Path(name).read_bytes()
                    for name in ("fit.gpx","fit.lst","fit.instprm","data.xye") if Path(name).is_file()}
                if len(last) >= 2:
                    last.pop(next(k for k in last if k != best[0]))
                last[key] = result
                return result
            finally:
                os.chdir(root)
    def residual(vector):
        _, result, _, _ = trial(vector)
        calc=result.getdata("Ycalc").data
        if source is not None:calc=calc+baseline()
        diff=(calc[use]-xy[use,1])/xy[use,2]
        cost = np.dot(diff,diff)
        if cost < best[1]:
            best[:] = [vector.tobytes(),cost]
        return diff
    initial = np.array([cfg["models"][i]["cell"][indices[0]] for i,indices in free] + [options["Background"][idx] for idx in terms] + [explicit[k] for k in custom], dtype=float)
    # Keep GSAS-II's complete response, including coupled intensity extraction.
    # Cache the base histogram for the final result as well as the latest probe.
    precise = options.get("speed_mode") == "High precision"
    bg_limits=[options.get("sequence_bounds",{}).get(f"Background[{j}]",(-np.inf,np.inf)) for j in terms]
    if custom == ["BF mult"] and not free and not terms and cfg["outer_limit"] >= 3:
        # Re-extraction of weak peaks can be noisy on a finite-difference
        # scale. Minimize the actual weighted cost without derivatives.
        from scipy.optimize import minimize_scalar, OptimizeResult
        low = rules["BF mult"]["lo"]
        high = rules["BF mult"]["hi"]
        upper = high if high is not None else max(2., initial[0]*2)
        tol = 1e-8 if precise else 1e-6
        def cost(value):
            delta = residual(np.array([value],dtype=float))
            return float(delta @ delta)
        cost(initial[0])
        while True:
            result = minimize_scalar(cost, bounds=(low,upper),method="bounded",
                options={"xatol":tol,"maxiter":max(2,cfg["outer_limit"]-trial_number)})
            if high is not None or result.x < upper - max(10*tol,upper*1e-7) or not result.success:
                break
            upper *= 2
            if trial_number + 2 > cfg["outer_limit"]:
                result.success=False
                result.message="Background scale evaluation limit reached"
                break
        solution=OptimizeResult(x=np.frombuffer(best[0],dtype=float),success=result.success,message=result.message)
    else:
        solution = least_squares(residual,initial,diff_step=1e-5,x_scale="jac",
        ftol=cfg.get("stage_tol",1e-10 if precise else 1e-8), xtol=1e-10 if precise else 1e-8,
        bounds=([cfg["cell_bounds"][f"P{i+1}."+("a","b","c","alpha","beta","gamma")[ids[0]]][0] for i,ids in free]+[pair[0] for pair in bg_limits]+[rules[k]["lo"] if rules[k]["lo"] is not None else -np.inf for k in custom],[cfg["cell_bounds"][f"P{i+1}."+("a","b","c","alpha","beta","gamma")[ids[0]]][1] for i,ids in free]+[pair[1] for pair in bg_limits]+[rules[k]["hi"] if rules[k]["hi"] is not None else np.inf for k in custom]),
        max_nfev=cfg["outer_limit"])
    summary,hist,refs,phase_indices = trial(solution.x)
    for filename, blob in summary.pop("_files",{}).items():
        Path(filename).write_bytes(blob)
    summary["count"] += len(initial)
    # Report outer sensitivities separately. Inner covariance is conditional;
    # independent fits do not supply cross-covariances between the two blocks.
    if solution.success and getattr(solution,"jac",None) is not None:
        axes=("a","b","c","alpha","beta","gamma")
        labels=[(f"P{i+1}." if i else "")+axes[ids[0]] for i,ids in free]
        labels.extend(f"Background[{i}]" for i in terms)
        labels.extend(k.removeprefix("P1.") for k in custom)
        dof=len(solution.fun)-summary["count"]-len(refs)
        if dof>0 and np.isfinite(solution.jac).all() and not np.any(solution.active_mask):
            try:
                _,sv,vt=np.linalg.svd(solution.jac,full_matrices=False)
                if len(sv)==len(labels) and sv[-1]>sv[0]*1.e-7:
                    basis=vt.T/sv
                    covariance=(basis@basis.T)*(2*solution.cost/dof)
                    if np.isfinite(covariance).all():
                        summary["outer_names"]=labels
                        summary["outer_cov"]=covariance.tolist()
            except np.linalg.LinAlgError:
                pass
    summary["converged"] = summary["converged"] and bool(solution.success)
    summary["message"] = ("Profile constraints: " if custom else "Selected background terms (outer least squares): " if terms else "Selected cell axes (outer least squares): ") + solution.message + " " + summary["message"]
else:
    summary,hist,refs,phase_indices = calculate()
summary["evaluations"] = trial_number
extra_bg=baseline() if source is not None else 0.
Path("result.json").write_text(json.dumps(summary,allow_nan=False,default=float),encoding="utf-8")
np.savez("result.npz",x=hist.getdata("X").data,y=hist.getdata("Ycalc").data+extra_bg,
         bg=hist.getdata("Background").data+extra_bg,refs=refs[:,:10],phase_indices=phase_indices,
         widths=[GSASIIpwd.getgamFW(r[7],np.sqrt(max(0,r[6])))/100 for r in refs])
"""
