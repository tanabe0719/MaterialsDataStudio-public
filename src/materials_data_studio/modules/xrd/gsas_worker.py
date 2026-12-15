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
phase = project.add_phase(phasename="phase", histograms=[hist], spacegroup=cfg["group"], cell=cfg["cell"])
phase.set_refinements({"LeBail": True})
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
    vector = options[key] or target[slot][:size]
    if model == "generalized" and len(vector) != size:
        raise ValueError("Mustrain components: " + ", ".join(GSASIIspc.MustrainNames(sg)))
    if len(vector) != size:
        raise ValueError(f"{key} requires {size} values for this symmetry and model.")
    target[slot][:size] = vector
    target[slot+1][:size] = [key in refine] * size
names = GSASIIspc.HStrainNames(sg)
strain = options["HStrain"] or [0.] * len(names)
if len(strain) != len(names):
    raise ValueError("HStrain components: " + ", ".join(names))
hap["HStrain"] = [strain, ["HStrain" in refine and key != "eA" for key in names]]
project.set_Controls("cycles", 0)
project.save()
# First build the reflection list from symmetry. GSASIIscriptable.refine
# alone assumes an existing Le Bail reflection list.
GSASIIstrMain.Refine(project.filename, newLeBail=True)
ok, outcome = GSASIIstrMain.DoLeBail(project.filename, cycles=cfg["cycles"])
if not ok:
    raise ValueError(outcome.get("msg","Le Bail extraction failed"))
project.reload()
phase.set_refinements({"Cell": "Cell" in refine})
if refine:
    project.set_Controls("cycles", cfg["cycles"])
    project.refine()
    if not project.data["Covariance"]["data"]["varyList"]:
        raise ValueError("GSAS-II could not refine any requested parameters. Check the fit range and correlations.")
cov = project.data["Covariance"]["data"]
results = cov["Rvals"]
refs = hist.reflections()["phase"]["RefList"]
if not len(refs):
    raise ValueError("No reflections in range")
info = phase.data["Histograms"][hist.name]
sample = hist.data["Sample Parameters"]
params = {key:float(hist.InstrumentParameters[key][1]) for key in instrument}
params.update({key:float(sample[key][0]) for key in positions})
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
if "Cell" in refine and cov.get("covMatrix") is not None:
    _, esd = phase.get_cell_and_esd()
    errors = {key.split("_")[-1]:float(value) for key,value in esd.items() if value and np.isfinite(value)}
summary = dict(cell_errors=errors,version=str(G.GSASIIpath.getG2VersionInfo()).strip(), cell=phase.data["General"]["Cell"][1:7],
               params=params, count=len(cov["varyList"]), message=results.get("msg",""),
               converged=not refine or bool(results.get("converged")), cycles=int(results.get("num cyc",0)))
Path("result.json").write_text(json.dumps(summary,allow_nan=False,default=float),encoding="utf-8")
np.savez("result.npz",x=hist.getdata("X").data,y=hist.getdata("Ycalc").data,
         bg=hist.getdata("Background").data,refs=refs[:,:10],
         widths=[GSASIIpwd.getgamFW(r[7],np.sqrt(max(0,r[6])))/100 for r in refs])
"""
