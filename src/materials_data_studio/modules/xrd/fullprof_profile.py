"""FullProf constant wavelength profile and native PCR extensions."""

import numpy as np

from .profile_options import MIX, PROFILES, phase_options, stephens


def additions(cfg, p):
    opt = cfg["options"]
    from .profile_options import validate_phases

    validate_phases(opt, len(cfg["models"]))
    npr = opt.get("npr", 7)
    if not 0 <= float(opt.get("asym_limit", 90)) <= 180:
        raise ValueError("Invalid asymmetry limit")
    if npr not in PROFILES:
        raise ValueError("Unsupported FullProf profile")
    if npr != 7 and (
        opt.get("irf")
        or opt.get("fcj")
        or set(opt["refine"]) & {"SH/L", "Size", "Mustrain", "X", "Y", "Z"}
    ):
        raise ValueError("Use TCH for IRF, axial divergence or microstructural broadening")
    if npr != 7 and any(
        k.split(".")[-1].startswith(("Size", "Mustrain", "SH/L", "X", "Y", "Z"))
        for k in opt.get("rules", {})
    ):
        raise ValueError("This profile requires TCH for microstructural broadening")
    if opt.get("fcj") and ("SH/L" in opt["refine"] or "SH/L" in opt.get("rules", {})):
        raise ValueError("Fix SH/L before separating S_L and D_L")
    for i, model in enumerate(cfg["models"]):
        pref = f"P{i + 1}."
        o = phase_options(opt, i)
        if i or opt.get("phase_profiles"):
            for key in ("Size", "Mustrain", "HStrain"):
                vector = opt.get("phase_seeds", {}).get(pref[:-1], {}).get(key, o[key])
                if not vector and key == "HStrain":
                    vector = [0.0] * 6
                if not vector and key == "Mustrain" and o["Mustrain model"] == "generalized":
                    vector = [1.0] * 3 + [0.0] * 12
                count = (
                    6
                    if key == "HStrain"
                    else {"isotropic": 1, "uniaxial": 2, "ellipsoidal": 6, "generalized": 15}[
                        o[key + " model"]
                    ]
                )
                if len(vector) != count or not np.isfinite(vector).all():
                    raise ValueError(f"{pref}{key} requires {count} components")
                if not i:
                    for k in list(p):
                        if k.startswith(key + "["):
                            del p[k]
                for j, val in enumerate(vector):
                    if i:
                        p[pref + key + f"[{j}]"] = val
                    else:
                        p[key + f"[{j}]"] = val
        if npr == 7:
            for name in MIX:
                p[pref + name] = 1.0
            p[pref + "IG"] = 0.0
            if opt.get("fcj"):
                p[pref + "S_L"] = p[pref + "D_L"] = p["SH/L"] / 2
        elif npr in (5, 6, 11):
            p[pref + "Eta0"] = 2.0 if npr == 6 else 0.5
            p[pref + "Eta slope"] = 0.0
            if npr == 11:
                for k in "UVW":
                    p[pref + k + "r"] = p[k]
                p[pref + "EtaR"] = 0.5
                p[pref + "SlopeR"] = 0.0
        for k in range(1, 5):
            p[pref + f"PA{k}"] = 0.0
        if o.get("stephens"):
            if npr != 7 or "Mustrain" in opt["refine"]:
                raise ValueError("Stephens requires TCH and fixed ordinary microstrain")
            for k in stephens(model["group"])[1]:
                p[pref + k] = 0.0
            p[pref + "Xi"] = 0.5
        if o.get("shift_mode"):
            p[pref + "SHF1"] = 0.0
    if opt.get("background_table"):
        p["BF mult"] = opt.get("background_factor", 1.0)
    return p


def phase_values(p, i):
    if not i:
        return p
    pref = f"P{i + 1}."
    local = {k[len(pref) :]: v for k, v in p.items() if k.startswith(pref) and "[" in k}
    if not local:
        return p
    return {
        **{k: v for k, v in p.items() if not k.startswith(("Size[", "Mustrain[", "HStrain["))},
        **local,
    }


def block(cfg, i, p, sg, n, split, cell, uvw, components):
    o = phase_options(cfg["options"], i)
    npr = o.get("npr", 7)

    def term(k, default=0.0):
        return p.get(f"P{i + 1}." + k, default)

    ms, ds = term("Mustrain mix", 1.0), term("Size mix", 1.0)
    lx, ly, strain, size = components
    u, v, w = uvw
    u += ((1 - ms) * strain) ** 2
    ig = term("IG") + ((1 - ds) * size) ** 2
    lx += ms * strain
    ly += ds * size
    code, terms = stephens(sg.hm) if o.get("stephens") else (0, [])
    mode = o.get("shift_mode", 0)
    extra = []
    if mode:
        axis = list(map(float, o["shift_axis"]))
        if (
            mode not in (1, -1)
            or len(axis) != 3
            or not any(axis)
            or not all(v.is_integer() for v in axis)
        ):
            raise ValueError("Invalid FullProf shift axis")
        extra = [f"{term('SHF1')} 0 0 {mode}", "0 0 0", " ".join(str(int(v)) for v in axis)]
    if npr == 11:
        extra.insert(0, "0 0 0 0")
    if code:
        for start in range(0, len(terms), 5 if len(terms) > 6 else 6):
            subset = terms[start : start + (5 if len(terms) > 6 else 6)]
            extra.extend([" ".join(str(term(k)) for k in subset), " ".join("0" for _ in subset)])
        extra.append(f"{term('Xi')} 0")
    if npr != 7:
        lx, ly = term("Eta slope"), 0.0
    shape = [f"{u} {v} {w} {lx} {ly} {ig} 0 0", "0 0 0 0 0 0 0"]
    if npr == 11:
        ur, vr, wr = [term(k + "r") * 8 * np.log(2) / 10000 for k in "UVW"]
        shape.extend([f"{ur} {vr} {wr} {term('EtaR')} {term('SlopeR')}", "0 0 0 0 0"])
    asym = [0, 0] + [term("PA" + str(j)) for j in range(1, 5)]
    if npr == 7:
        asym.extend([term("S_L", p["SH/L"] / 2), term("D_L", p["SH/L"] / 2)])
    return [
        f"Phase{n}",
        f"0 0 0 0 0 1 2 {2 if split else 0} 0 {int(bool(code))} 0 0 0 {npr} {int(bool(mode))}",
        *(["0 0 0 1 0 0 0 0 0 0 0"] if mode else []),
        sg.hm,
        f"1 {term('Eta0')} 0 0 0 0 {code}",
        "0 0 0 0 0 0",
        *shape,
        " ".join(map(str, cell.parameters)),
        "0 0 0 0 0 0",
        " ".join(map(str, asym)),
        " ".join("0" for _ in asym),
        *extra,
    ]
