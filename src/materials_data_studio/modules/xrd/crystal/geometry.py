"""Periodic coordination. All distances in Å; esds remain in the source strings."""

from functools import lru_cache
from itertools import combinations

import gemmi
import numpy as np

from ..cif_backend import read_cif_structure
from ..simulation import _parsed_structure
from .bonds import base_pair, pair_key
from .model import Crystal, polyhedron

# Selected oxygen pairs from Gagné & Hawthorne (2015), doi:10.1107/S2052520615016297
# CC BY • https://pmc.ncbi.nlm.nih.gov/articles/PMC4591556/ (subset, reformatted)
OXYGEN = {
    "Li1": (1.062, 0.642),
    "Na1": (1.695, 0.420),
    "Mg2": (1.608, 0.443),
    "Al3": (1.634, 0.390),
    "Si4": (1.624, 0.389),
    "K1": (2.047, 0.398),
    "Ca2": (1.907, 0.409),
    "Ti3": (1.654, 0.545),
    "Ti4": (1.819, 0.342),
    "Mn2": (1.740, 0.417),
    "Mn3": (1.823, 0.247),
    "Mn4": (1.750, 0.374),
    "Fe2": (1.658, 0.447),
    "Fe3": (1.766, 0.36),
    "Co2": (1.698, 0.376),
    "Ni2": (1.689, 0.347),
    "Cu1": (1.601, 0.335),
    "Cu2": (1.687, 0.355),
    "Zn2": (1.684, 0.383),
    "Sr2": (1.958, 0.479),
    "Ba2": (2.223, 0.406),
    "La3": (2.179, 0.359),
}


@lru_cache(8)
def model(text):
    return Crystal(text)


@lru_cache(12)
def sites(text):
    _, b = read_cif_structure(text)
    cols = {
        k: list(b.find_values("_atom_site_" + k))
        for k in (
            "label",
            "type_symbol",
            "fract_x",
            "fract_y",
            "fract_z",
            "occupancy",
            "U_iso_or_equiv",
            "B_iso_or_equiv",
        )
    }
    return [{k: v[i] if v else "" for k, v in cols.items()} for i, _ in enumerate(cols["label"])]


@lru_cache(12)
def operations(text):
    _, b = read_cif_structure(text)
    for tag in ("_space_group_symop_operation_xyz", "_symmetry_equiv_pos_as_xyz"):
        raw = list(b.find_values(tag))
        if raw:
            return gemmi.GroupOps([gemmi.Op(gemmi.cif.as_string(x)) for x in raw])
    sg = gemmi.find_spacegroup_by_name(model(text).group)
    if not sg:
        raise ValueError("Unknown space group")
    return sg.operations()


def title(c, i):
    return "/".join(k for k, _, _ in c.parts[i])


def elem(c, i):
    return [c.styles[k]["element"] for k, _, _ in c.parts[i]]


@lru_cache(2048)
def source(text, i, element=None):
    c = model(text)
    for s in sites(text):
        if element and s["type_symbol"] and s["type_symbol"].rstrip("0123456789+-") != element:
            continue
        pos = [gemmi.cif.as_number(s["fract_" + k]) for k in "xyz"]
        for op in operations(text):
            delta = c.coords[i] - op.apply_to_xyz(pos)
            if np.max(abs(delta - np.rint(delta))) < 1e-5:
                return s, op.triplet(), np.rint(delta).astype(int)
    return {}, "?", np.zeros(3, int)


@lru_cache(512)
def shell(text, i, r):
    c = model(text)
    if 4.2 * r**3 * len(c.coords) / c.cell.volume > 50000:
        raise ValueError("Reduce cutoff")
    return sorted(
        [
            (float(d), int(j), tuple(map(int, image)))
            for _, d, j, image in c.cell.get_points_in_sphere(c.coords, c.coords[i] @ c.matrix, r)
            if d > 1e-7
        ]
    )


@lru_cache(512)
def estimated_parameters(cation, anion):
    """O'Keeffe & Brese (1991), doi:10.1021/ja00009a002. Not oxidation-specific."""
    from pymatgen.core import Element
    from pymatgen.core.bond_valence import BV_PARAMS, ELECTRONEG

    a, b = Element(cation), Element(anion)
    if b not in ELECTRONEG or a not in BV_PARAMS or b not in BV_PARAMS:
        return None
    r1, r2 = BV_PARAMS[a]["r"], BV_PARAMS[b]["r"]
    c1, c2 = BV_PARAMS[a]["c"], BV_PARAMS[b]["c"]
    if min(r1, r2, c1, c2) <= 0:
        return None
    r = r1 + r2 - r1 * r2 * (np.sqrt(c1) - np.sqrt(c2)) ** 2 / (c1 * r1 + c2 * r2)
    return r, 0.31


def contributions(c, i, j, d, opt):
    oxid = opt["oxid"]
    central = sum(x[1] for x in c.parts[i])
    rows = []
    for a, (_, occ, _) in zip(elem(c, i), c.parts[i], strict=True):
        for b, (_, o, _) in zip(elem(c, j), c.parts[j], strict=True):
            key, anion = (a, b) if oxid.get(a, 0) > 0 else (b, a)
            mode = opt.get("parameter_set", 0)
            pair = None
            status = "Unavailable"
            ref = "—"
            if oxid.get(a, 0) * oxid.get(b, 0) < 0:
                if mode != 1:
                    pair = opt.get("custom", {}).get((key, anion))
                if pair:
                    ref = status = "User-defined"
                elif mode != 2:
                    if anion == "O" and oxid[anion] == -2:
                        pair = OXYGEN.get(key + str(oxid[key]))
                        if pair:
                            status, ref = "Published", "GH15"
                    elif anion != "O" and opt.get("estimated", True) and mode != 1:
                        pair = estimated_parameters(key, anion)
                        if pair:
                            status, ref = "Estimated", "OB91 ≈"
            weight = (
                occ
                / central
                * (o if opt.get("weighted", True) else o / sum(x[1] for x in c.parts[j]))
            )
            r, beta = pair or (None, None)
            value = float(np.exp((r - d) / beta) * weight) if pair else None
            rows.append(
                dict(
                    pair=f"{key}{oxid.get(key, '?')}–{anion}{oxid.get(anion, '?')}",
                    r=r,
                    b=beta,
                    weight=weight,
                    ref=ref,
                    status=status,
                    s=value,
                )
            )
    return rows


def valence_summary(rows):
    valid = all(s["s"] is not None for s in rows)
    return (
        sum(s["s"] for s in rows) if valid else None,
        ", ".join(
            f"{s['ref']} {s['pair']} {s['r']:.5g}/{s['b']:g}" if s["s"] is not None else "N/A"
            for s in rows
        ),
    )


def valence(c, i, j, d, oxid):
    return valence_summary(contributions(c, i, j, d, dict(oxid=oxid)))


def environment(text, i, opt):
    c = model(text)
    mode = opt["method"]
    cutoff = opt["cutoff"]
    r = max(cutoff, opt.get("scan", 0), opt.get("second", 0))
    n = int(opt["nearest"])
    rules = opt["rules"]
    chosen = set()
    if mode == 1:
        r = max([r] + [u for _, lower, u in rules])
    if mode == 2:
        while len(shell(text, i, r)) < n and r < 100:
            r *= 1.6
    if mode in (3, 4):
        from pymatgen.analysis.local_env import CrystalNN, VoronoiNN

        nn = VoronoiNN() if mode == 3 else CrystalNN()
        for a in nn.get_nn_info(_parsed_structure(text), i):
            j = a["site_index"]
            image = tuple(map(int, a["image"]))
            r = max(r, np.linalg.norm((c.coords[j] + image - c.coords[i]) @ c.matrix) + 1e-6)
            chosen.add((j, image))
    result = []
    for idx, (d, j, img) in enumerate(shell(text, i, r)):
        include = (
            (mode == 0 and d <= cutoff + 1e-8) or (mode == 2 and idx < n) or (j, img) in chosen
        )
        if mode == 1:
            include = any(
                base_pair(key) == pair_key(a, b) and lower <= d <= u
                for key, lower, u in rules
                for a in elem(c, i)
                for b in elem(c, j)
            )
        tag = f"{i}:{j}:{img}"
        secondary = mode == 0 and cutoff + 1e-8 < d <= opt.get("second", 0)
        details = contributions(c, i, j, d, opt)
        value, params = valence_summary(details)
        _, op, delta = source(text, j)
        result.append(
            dict(
                tag=tag,
                index=j,
                xyz=(c.coords[j] + img - c.coords[i]) @ c.matrix,
                d=d,
                image=img,
                op=f"{op} + {tuple((delta + img).tolist())}",
                bv=value,
                params=params,
                use=opt["include"].get(tag, include or secondary),
                count_bv=not secondary or opt.get("secondary_bvs", True),
                details=details,
                secondary=secondary,
            )
        )
    return result


def metrics(env):
    sel = [a for a in env if a["use"]]
    out: dict[str, object] = {"CN": len(sel)}
    if not sel:
        return out, {}
    if len(sel) > 256:
        raise ValueError("Reduce neighbours to ≤256")
    p = np.array([a["xyz"] for a in sel])
    d = np.linalg.norm(p, axis=1)
    u = p / d[:, None]
    angles = np.degrees(np.arccos(np.clip(u @ u.T, -1, 1)))
    pairs = {(i, j): angles[i, j] for i, j in combinations(range(len(sel)), 2)}
    mean = d.mean()
    w = np.exp(1 - (d / d.min()) ** 6)
    vol = polyhedron(p)[1]
    v = [a["bv"] for a in sel if a.get("count_bv", True)]
    out.update(
        {
            "Mean Å": mean,
            "Min Å": min(d),
            "Max Å": max(d),
            "σ Å": d.std(),
            "DI": np.mean(abs(d - mean)) / mean,
            "Volume Å³": vol,
            "BVS": None if not v or None in v else sum(v),
            "Off-center Å": np.linalg.norm(p.mean(0)),
            "Plane RMS Å": np.linalg.svd(p - p.mean(0), compute_uv=False)[-1] / np.sqrt(len(d))
            if len(d) >= 3
            else None,
            "ECoN (1 pass)": np.exp(1 - (d / np.average(d, weights=w)) ** 6).sum(),
            "QE": None,
            "Angle variance °²": None,
        }
    )
    if vol and len(d) in (4, 6):
        a = np.array(list(pairs.values()))
        if len(d) == 4 and np.max(abs(a - 109.47122)) < 30:
            # Regular tetrahedron inscribed in radius R has V = 8 R³ / (9√3).
            ideal = (vol * 9 * np.sqrt(3) / 8) ** (1 / 3)
            theta = np.degrees(np.arccos(-1 / 3))
            shape = "tetra"
        elif (
            len(d) == 6
            and np.all((angles > 150).sum(1) == 1)
            and np.max(abs(a[a <= 150] - 90)) < 30
        ):
            ideal = (vol * 3 / 4) ** (1 / 3)
            theta = 90
            shape = "octa"
            a = a[a <= 150]
        else:
            return out, pairs
        out.update(
            {
                "Shape": shape,
                "QE": np.mean((d / ideal) ** 2),
                "Angle variance °²": sum((a - theta) ** 2) / (len(a) - 1),
            }
        )
    return out, pairs


def orbit(c, points):
    # Canonicalize the full geometry, not just scalar distances.
    matrices, translations = transforms(c.text)
    p = np.asarray(points) @ matrices + translations
    p = np.rint((p - np.floor(p[:, :1] + 1e-7)) * 1e6).astype(int)
    if len(points) == 3:
        swap = p[:, 1] > p[:, 2]
        k = np.argmax(p[:, 1] != p[:, 2], axis=1)
        mask = swap[np.arange(len(p)), k]
        p[mask, 1:] = p[mask, 2:0:-1]
    flat = p.reshape(len(p), -1)
    return tuple(flat[np.lexsort(flat.T[::-1])[0]])


@lru_cache(12)
def transforms(text):
    ops = operations(text)
    return np.array([np.array(op.rot).T / op.DEN for op in ops]), np.array(
        [np.array(op.tran) / op.DEN for op in ops]
    )[:, None, :]


def geometry(text, opt, kind):
    c = model(text)
    head = [
        [
            "Site",
            "Element",
            "Wyckoff",
            "x",
            "y",
            "z",
            "Occ",
            "Mult",
            "Uiso",
            "Biso",
            "CIF xyz / occ (esd)",
        ],
        ["Center", "Atom", "d Å", "Mult", "Symmetry", "Image", "s (v.u.)"],
        ["Atom", "Center", "Atom", "Angle °", "Mult", "Symmetry", "d1 Å", "d2 Å"],
        ["Center", "CN", "Mean Å", "DI", "Volume Å³", "BVS"],
    ][kind]
    from collections import Counter

    multiplicities = Counter(k for part in c.parts for k, _, _ in part)
    rows = []
    seen = {}
    for i, parts in enumerate(c.parts):
        if kind == 0:
            for k, o, w in parts:
                s, _, _ = source(text, i, c.styles[k]["element"])
                rows.append(
                    (
                        [
                            s.get("label", k),
                            c.styles[k]["element"],
                            w,
                            *c.coords[i],
                            o,
                            multiplicities[k],
                            s.get("U_iso_or_equiv"),
                            s.get("B_iso_or_equiv"),
                            " ".join(
                                s.get(a, "") for a in ("fract_x", "fract_y", "fract_z", "occupancy")
                            ),
                        ],
                        [i],
                    )
                )
            continue
        env = [
            a for a in environment(text, i, opt) if a["use"] and opt["low"] <= a["d"] <= opt["high"]
        ]
        if kind == 3:
            m, _ = metrics(env)
            rows.append(([title(c, i), *[m.get(k) for k in head[1:]]], [i]))
            continue
        if len(env) > 256:
            raise ValueError("Reduce cutoff")
        pairs = metrics(env)[1] if kind == 2 else {}
        for ii, a in enumerate(env):
            j = a["index"]
            for jj in range(ii + 1, len(env)) if kind == 2 else [None]:
                ids = [i, j]
                points = [c.coords[i], c.coords[j] + a["image"]]
                if jj is None:
                    line = [title(c, i), title(c, j), a["d"], 1, a["op"], str(a["image"]), a["bv"]]
                else:
                    b = env[jj]
                    k = b["index"]
                    ids.append(k)
                    points.append(c.coords[k] + b["image"])
                    line = [
                        title(c, j),
                        title(c, i),
                        title(c, k),
                        pairs[ii, jj],
                        1,
                        a["op"] + " ; " + b["op"],
                        a["d"],
                        b["d"],
                    ]
                if opt["group"]:
                    key = orbit(c, points)
                    if key in seen:
                        seen[key][2 + kind] += 1
                        continue
                    seen[key] = line
                rows.append((line, ids))
                if len(rows) > 50000:
                    raise ValueError("Reduce cutoff")
    return head, rows
