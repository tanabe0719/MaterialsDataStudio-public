"""CIF derivatives for exploration, never write to the linked source."""

from dataclasses import astuple
from functools import lru_cache
from pathlib import Path

import gemmi
import numpy as np

from ..cif_backend import (
    CifDocument,
    UnitCell,
    constrain_unit_cell,
    extract_cif_symmetry,
    read_cif_structure,
)
from .geometry import model, operations, sites
from .scattering import atoms, terms
from .series import with_cell

KEYS = ("a", "b", "c", "alpha", "beta", "gamma")
TAGS = dict(
    x="fract_x",
    y="fract_y",
    z="fract_z",
    occ="occupancy",
    B="B_iso_or_equiv",
    U="U_iso_or_equiv",
    element="type_symbol",
)


def parameters(text):
    _, b = read_cif_structure(text)
    sym = extract_cif_symmetry(CifDocument(Path(), text, text), block=b)
    values = {
        k: v
        for k, v in zip(KEYS, model(text).cell.parameters, strict=False)
        if k in sym.independent_parameters()
    }
    for i, s in enumerate(sites(text)):
        for k, tag in TAGS.items():
            if k == "element":
                continue
            v = gemmi.cif.as_number(s[tag])
            if not np.isfinite(v):
                if k == "occ":
                    v = 1.0
                elif k in ("B", "U"):
                    other = gemmi.cif.as_number(s[TAGS["B" if k == "U" else "U"]])
                    v = (
                        other * (8 * np.pi**2 if k == "B" else 1 / (8 * np.pi**2))
                        if np.isfinite(other)
                        else 0.0
                    )
                else:
                    continue
            values[f"{i + 1}:{k}"] = v
    return values


def derivative(text, changes):
    if not changes:
        return text
    _, b = read_cif_structure(text)
    sym = extract_cif_symmetry(CifDocument(Path(), text, text), block=b)
    cell = UnitCell(*model(text).cell.parameters)
    for key, value in changes.items():
        if key in KEYS:
            if key not in sym.independent_parameters() or not 0 < float(value) < (
                180 if key in KEYS[3:] else 1e5
            ):
                raise ValueError(key)
            setattr(cell, key, float(value))
            cell = constrain_unit_cell(cell, sym, changed_parameter=key)
    if any(k in KEYS for k in changes):
        _, b = read_cif_structure(with_cell(text, astuple(cell)))
    loop = b.find_loop("_atom_site_label").get_loop()

    def set_value(i, k, v):
        tag = "_atom_site_" + TAGS[k]
        if not b.find_values(tag):
            if k == "element":
                raise ValueError("Missing type symbols")
            loop.add_columns([tag], "1" if k == "occ" else "?")
        b.find_values(tag)[i] = str(v)

    for key, v in changes.items():
        if key in KEYS:
            continue
        index, k = key.split(":")
        i = int(index) - 1
        if k == "element":
            from pymatgen.core import Element

            v = Element(v).symbol
        elif not np.isfinite(v) or (k == "occ" and not 0 <= v <= 1) or (k in ("B", "U") and v < 0):
            raise ValueError(key)
        if k in ("B", "U"):
            other = "B" if k == "U" else "U"
            if b.find_values("_atom_site_" + TAGS[other]):
                set_value(i, other, float(v) * (8 * np.pi**2) ** (1 if k == "U" else -1))
        set_value(i, k, v)
    result = b.as_string()
    sums = {}
    for before, after in zip(sites(text), sites(result), strict=True):
        x, y = ([gemmi.cif.as_number(s["fract_" + k]) for k in "xyz"] for s in (before, after))
        occ = gemmi.cif.as_number(after["occupancy"])
        orbit = set()
        for op in operations(text):

            def pos(v, op=op):
                return tuple(np.rint(np.array(op.apply_to_xyz(v)) * 1e6).astype(int) % 1000000)

            def fixed(v):
                return pos(v) == tuple(np.rint(np.array(v) * 1e6).astype(int) % 1000000)

            if fixed(x) != fixed(y):
                raise ValueError("Special position • use P1 / 特殊位置は P1 へ")
            orbit.add(pos(y))
        for p in orbit:
            sums[p] = sums.get(p, 0) + (occ if np.isfinite(occ) else 1)
            if sums[p] > 1.0000001:
                raise ValueError("Occupancy > 1")
    model(result)
    return result


def p1(text):
    c = model(text)
    out = [
        "data_derived",
        "_space_group_name_H-M_alt 'P 1'",
        "_space_group_IT_number 1",
        "loop_",
        "_space_group_symop_operation_xyz",
        "'x,y,z'",
        "loop_",
        "_atom_site_label",
        *["_atom_site_" + TAGS[k] for k in ("element", "x", "y", "z", "occ", "B")],
    ]
    for n, (i, el, _, occ, b, *_) in enumerate(atoms(text)):
        out.append(" ".join(map(str, [el + str(n + 1), el, *c.coords[i], occ, b])))
    return with_cell("\n".join(out) + "\n", c.cell.parameters)


@lru_cache(8)
def sensitivity(text, h):
    def intensity(changes):
        return abs(terms(derivative(text, changes), h).sum()) ** 2

    initial = intensity({})
    rows = []
    for k, v in parameters(text).items():
        step = 1e-4 * max(abs(v), 1)

        def attempt(sign, k=k, v=v, step=step):
            try:
                return intensity({k: v + sign * step})
            except (ValueError, RuntimeError):
                return None

        a, b = attempt(-1), attempt(1)
        deriv = (
            None
            if a is b is None
            else ((initial if b is None else b) - (initial if a is None else a))
            / (step * (1 if None in (a, b) else 2))
        )
        ids = [
            i
            for i in range(len(model(text).parts))
            if ":" in k
            and sites(text)[int(k.split(":")[0]) - 1]["label"]
            == model(text).parts[i][0][0].split(" · ")[0]
        ]
        rows.append(
            (
                [
                    k,
                    v,
                    step,
                    "±"
                    if None not in (a, b)
                    else "+"
                    if b is not None
                    else "−"
                    if a is not None
                    else "fixed",
                    deriv,
                    abs(deriv) * step / initial if initial > 1e-12 and deriv is not None else None,
                ],
                ids,
            )
        )
    return ["Parameter", "Value", "δ", "Side", "d|F|²/dp", "|ΔI|/I"], sorted(
        rows, key=lambda z: z[0][-1] or 0, reverse=True
    )
