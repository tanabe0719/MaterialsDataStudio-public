"""Classic single-pattern FullProf Le Bail PCR interchange.

Read numeric fields only. Never execute imported PCR instructions or follow
paths to data, user programs, resolution files or additional phases.
"""

import math
from copy import deepcopy

import numpy as np

from .engine_files import check_groups, initial, override
from .profile_options import AXES, PROFILES, stephens

WIDTH = 8 * math.log(2) / 10000


def render(doc, config):
    import gemmi

    from .fullprof import coefficients
    from .fullprof_profile import block
    from .gsas import selected_flag
    from .profile_options import key_of

    opt = doc["options"]
    npr = opt.get("npr", 7)
    p = coefficients(doc)
    p = {k: initial(doc, key_of(k), v) for k, v in p.items()}
    lo, hi = doc["range"]
    lam = p.get("Lam", doc["lam"])
    step = float(np.median(np.diff(config.x)))
    poly = opt.get("background_type") == "pcr"
    if poly and len(opt["Background"]) > 6:
        raise ValueError("Classic Nba=0 requires at most six background coefficients.")
    lines = [
        "COMM MDS",
        "! Job Npr Nph Nba Nex",
        f"0 {npr} {len(doc['models'])} 0 {len(doc['excluded'])} 0 0 1 0 0 1 0 0 0 0 0 0 0 0",
        "0 0 1 0 2 0 4 0 0 1 10 1 1 2 0 0 0",
        "! Lambda1 Lambda2 Ratio Bkpos Wdt Cthm muR AsyLim",
        f"{lam} {doc['lam2'] if doc['doublet'] else lam} {p.get('I(L2)/I(L1)', 0)} {opt.get('bkpos', 35)} 15 0.9 0 {opt.get('asym_limit', 90)} 0",
        "! Cycles Eps Relaxation(4) Min Step Max",
        f"{doc['cycles']} 0.01 1 1 1 1 {lo} {step} {hi} 0 0",
        *(f"{a} {b}" for a, b in doc["excluded"]),
    ]
    count = len(lines)
    index = 0

    def code(k):
        nonlocal index
        if not selected_flag(opt, k):
            return "0"
        index += 1
        return str(10 * index + 1)

    lines += [
        "0",
        "! Zero Code",
        f"{p['Zero']} {code('Zero')} 0 0 0 0 0 0 0",
        "! Background coefficients and codes (Bkpos)",
        " ".join(str(p.get(f"Background[{j}]", 0) if poly else 0) for j in range(6)),
        " ".join(code(f"Background[{j}]") if poly else "0" for j in range(6)),
    ]
    for i, m in enumerate(doc["models"]):
        prefix = f"P{i + 1}."
        cell = gemmi.UnitCell(*(p.get(prefix + k, v) for k, v in zip(AXES, m["cell"], strict=True)))
        rows = block(
            doc,
            i,
            p,
            gemmi.SpaceGroup(m["group"]),
            i + 1,
            False,
            cell,
            [p[k] * WIDTH for k in "UVW"],
            (p["Y"] / 100, p["X"] / 100, 0.0, 0.0),
        )
        offset = 1 if rows[1].split()[-1] == "1" else 0
        shape = 5 + offset
        cellrow = shape + (4 if npr == 11 else 2)
        if npr in (5, 6, 11):
            rows[shape - 1] = "0 " + code(prefix + "Eta0") + " 0 0 0 0"
        widths = [code(k) if i == 0 else "0" for k in "UVW"]
        if npr == 7:
            widths.extend([code(k) if i == 0 else "0" for k in ("Y", "X")])
            widths.extend([code(prefix + "IG"), "0"])
        else:
            widths.extend([code(prefix + "Eta slope") if npr in (5, 6, 11) else "0", "0", "0", "0"])
        rows[shape + 1] = " ".join(widths)
        if npr == 11:
            rows[shape + 3] = " ".join(
                code(prefix + k) for k in ("Ur", "Vr", "Wr", "EtaR", "SlopeR")
            )
        extra = cellrow + 4 + int(npr == 11)
        if offset:
            rows[extra + 1] = code(prefix + "SHF1") + " 0 0"
            extra += 3
        if int(rows[shape - 2].split()[-1]):
            _, names = stephens(m["group"])
            for j in range(extra, len(rows) - 1, 2):
                length = len(rows[j].split())
                rows[j + 1] = " ".join(code(prefix + k) for k in names[:length])
                names = names[length:]
            rows[-1] = rows[-1].split()[0] + " " + code(prefix + "Xi")
        rows[cellrow + 1] = " ".join(code(prefix + k) if prefix + k in p else "0" for k in AXES)
        rows[cellrow + 3] = "0 0 " + " ".join(
            code(prefix + k)
            for k in (["PA1", "PA2", "PA3", "PA4"] + (["S_L", "D_L"] if npr == 7 else []))
        )
        for j, r in enumerate(rows):
            label = {
                shape: "U V W X Y IG",
                cellrow: "a b c alpha beta gamma",
                cellrow + 2: "Pref1 Pref2 PA1 PA2 PA3 PA4 S_L D_L",
            }.get(j)
            if label:
                lines.append("! " + label)
            lines.append(r)
    lines[count] = str(index)
    return "\n".join(lines) + "\n"


def parse(text, doc, config):
    lines = iter(s for raw in text.splitlines() if (s := raw.partition("!")[0].strip()))

    def take():
        line = next(lines, None)
        if not line:
            raise ValueError("Incomplete PCR")
        return line

    def nums(n):
        v = [float(k.replace("D", "E")) for k in take().split()]
        if len(v) < n or not all(map(math.isfinite, v)):
            raise ValueError("Invalid PCR row")
        return v

    if not take().upper().startswith("COMM"):
        raise ValueError("Expected a classic COMM PCR")
    job = nums(12)
    npr = int(job[1])
    if job[0] or npr not in PROFILES or job[2] != len(doc["models"]) or job[3] or job[5] or job[11]:
        raise ValueError(
            "Expected one constant-wavelength Le Bail pattern, matching phases, Nba=0 and Res=0."
        )
    nums(3)
    wave = nums(8)
    cycles = nums(9)
    scan = dict(
        cycles=int(cycles[0]),
        range=[cycles[6], cycles[8]],
        excluded=[nums(2)[:2] for _ in range(int(job[4]))],
    )
    nums(1)
    zero = nums(8)
    bg = nums(6)
    bg_codes = nums(6)
    if any(zero[2:]):
        raise ValueError(
            "Set displacement in the corresponding MDS controls. Use zero PCR placeholders."
        )
    opt = deepcopy(doc["options"])
    opt.update(backend="FullProf", advanced=True, npr=npr, asym_limit=wave[7], file_scan=scan)
    if doc["doublet"]:
        if abs(wave[0] - doc["lam"]) > 1e-5 or abs(wave[1] - doc["lam2"]) > 1e-5:
            raise ValueError("Check doublet wavelengths.")
        override(opt, "I(L2)/I(L1)", wave[2])
    else:
        if wave[2]:
            raise ValueError("Select doublet radiation first.")
        override(opt, "Lam", wave[0])
    override(opt, "Zero", zero[0], bool(zero[1]))
    flags = set(opt["refine"]) - {"Cell", *AXES, "Zero", "U", "V", "W", "X", "Y", "SH/L"}
    if any(bg + bg_codes) or opt.get("background_type") == "pcr":
        if not 0 < wave[3] <= 180:
            raise ValueError("Check Bkpos")
        flags = {k for k in flags if not k.startswith("Background")}
        flags.update(f"Background[{j}]" for j, c in enumerate(bg_codes) if c)
        opt.update(background_type="pcr", Background=bg, bkpos=wave[3], background_seed=False)
    if zero[1]:
        flags.add("Zero")
    common = None
    groups = []
    for i in range(len(doc["models"])):
        take()
        phase = nums(15)
        if phase[0] or phase[6] != 2 or phase[13] not in (0, npr):
            raise ValueError("Expected Jbt=2 and matching Npr")
        if phase[14]:
            nums(4)
        group = take().split("<--")[0].strip()
        groups.append(group)
        prefix = f"P{i + 1}."
        local = opt.setdefault("phase_profiles", {}).setdefault(prefix[:-1], {})

        def term(name, val, ref, prefix=prefix):
            override(opt, prefix + name, val, bool(ref))

        shape = nums(7)
        codes = nums(6)
        if npr in (5, 6, 11):
            term("Eta0", shape[1], codes[1])
        widths = nums(7)
        codes = nums(7)
        if common is None:
            common = widths[: 5 if npr == 7 else 3]
            for j, k in enumerate(("U", "V", "W", "Y", "X")[: len(common)]):
                val = widths[j] / WIDTH if j < 3 else widths[j] * 100
                opt["values"][k] = val
                if codes[j]:
                    flags.add(k)
                if k in opt.get("rules", {}):
                    override(opt, k, val, bool(codes[j]))
        elif widths[: len(common)] != common:
            raise ValueError("Use shared instrument U,V,W,X,Y for all phases.")
        if npr == 7:
            term("IG", widths[5], codes[5])
        elif npr in (5, 6, 11):
            term("Eta slope", widths[3], codes[3])
        if npr == 11:
            r = nums(5)
            rc = nums(5)
            for j, k in enumerate(("Ur", "Vr", "Wr", "EtaR", "SlopeR")):
                term(k, r[j] / WIDTH if j < 3 else r[j], rc[j])
        cell = nums(6)
        cc = nums(6)
        for k, v, c in zip(AXES, cell[:6], cc[:6], strict=True):
            if (prefix + k).removeprefix("P1.") in config.parameters:
                term(k, v, c)
                if c:
                    flags.add(k)
        asym = nums(8 if npr == 7 else 6)
        ac = nums(len(asym))
        for j in range(4):
            term(f"PA{j + 1}", asym[2 + j], ac[2 + j])
        if npr == 7:
            opt["fcj"] = True
            opt["rules"].pop("SH/L", None)
            for j, k in enumerate(("S_L", "D_L")):
                term(k, asym[6 + j], ac[6 + j])
        if npr == 11 and any(nums(4)):
            raise ValueError("Unsupported additional split shape terms")
        if phase[14]:
            shift = nums(4)
            sc = nums(3)
            if shift[3] not in (-1, 1):
                raise ValueError("Unsupported ModS")
            local.update(shift_mode=int(shift[3]), shift_axis=nums(3))
            term("SHF1", shift[0], sc[0])
        if shape[6]:
            code, keys = stephens(group)
            if code != shape[6]:
                raise ValueError("Check Stephens symmetry")
            local["stephens"] = True
            while keys:
                n = 5 if len(keys) > 6 else len(keys)
                terms, keys = keys[:n], keys[n:]
                val = nums(len(terms))
                refs = nums(len(terms))
                for j, k in enumerate(terms):
                    term(k, val[j], refs[j])
            xi = nums(2)
            term("Xi", xi[0], xi[1])
    check_groups(doc, groups)
    from dataclasses import replace

    from .engine_files import apply_scan

    apply_scan(replace(config, gsas=opt))
    opt["refine"] = sorted(flags)
    return opt
