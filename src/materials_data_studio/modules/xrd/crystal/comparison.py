"""Align fractional bases before comparing periodic structures."""

import numpy as np
from pymatgen.core import Lattice

from .geometry import elem, environment, metrics, model, read_cif_structure, title


def compare(text, other, opt, transform, origin, manual, absolute, substitution, limit):
    a, b = model(text), model(other)
    matrix = np.array(transform, float).reshape(3, 3)
    if abs(abs(np.linalg.det(matrix)) - 1) > 1e-7 or not np.allclose(matrix, np.round(matrix)):
        raise ValueError("Use a unimodular integer B→A basis")
    cell = Lattice(np.linalg.solve(matrix, b.matrix))
    # Orient the transformed basis in the frame of A (remove rigid rotation).
    target = Lattice.from_parameters(*cell.parameters).matrix
    ref = Lattice.from_parameters(*a.cell.parameters).matrix
    target = target @ np.linalg.solve(ref, a.matrix)
    coords = b.coords @ matrix + origin
    rows = []
    mapping = {}
    vectors = {}

    def record(key, x, y, ids=(), notes=""):
        delta = y - x if x is not None and y is not None else None
        rows.append(
            (
                [key, x, y, delta, 100 * delta / x if x and delta is not None else None, notes],
                list(ids),
            )
        )

    for k, x, y in zip(
        ["a", "b", "c", "α", "β", "γ", "V"],
        (*a.cell.parameters, a.cell.volume),
        (*cell.parameters, cell.volume),
        strict=False,
    ):
        record(k, x, y)
    za, zb = [read_cif_structure(s)[1].find_value("_cell_formula_units_Z") for s in (text, other)]
    allow = (
        a.group == b.group
        and len(a.coords) == len(coords)
        and za == zb
        and np.allclose(a.cell.parameters, cell.parameters, rtol=0.15)
    )
    if len(a.coords) * len(coords) > 2e6:
        raise ValueError("Too many site pairs")
    if any(not 0 <= i < len(a.coords) for i in manual):
        raise ValueError("Invalid A index")
    used = set(manual.values())
    distances = a.cell.get_all_distances(a.coords, coords)
    for i, x in enumerate(a.coords):
        js = [
            int(j)
            for j in distances[i].argsort()
            if substitution or sorted(elem(a, i)) == sorted(elem(b, j))
        ]
        note = " ; ".join(f"{j + 1} {title(b, j)} {distances[i, j]:.4f} Å" for j in js[:3])
        j = manual.get(i)
        if (
            j is None
            and allow
            and js
            and distances[i, js[0]] <= limit
            and (len(js) == 1 or distances[i, js[1]] - distances[i, js[0]] > 0.02)
        ):
            candidate = js[0]
            if (
                candidate not in used
                and (distances[:, candidate] <= distances[i, candidate] + 0.02).sum() == 1
            ):
                j = candidate
        key = f"{i + 1} {title(a, i)}"
        if j is None:
            record(key + " ?", None, None, [i], note)
            continue
        if not 0 <= j < len(coords):
            raise ValueError("Invalid B index")
        mapping[i] = j
        y = coords[j] + a.cell.get_distance_and_image(x, coords[j])[1]
        vectors[i] = y @ (target if absolute else a.matrix) - x @ a.matrix
        record(key + f" → {j + 1} Δr Å", 0, np.linalg.norm(vectors[i]), [i], note)
        for name, v, w in zip("xyz", x, y, strict=False):
            record(key + " " + name, v, w, [i])
    local = {**opt, "include": {}}
    for i, j in mapping.items():
        envs = [
            [e for e in environment(t, k, local) if e["use"]] for t, k in ((text, i), (other, j))
        ]
        (m, angles), (n, angles2) = map(metrics, envs)
        for k in ("CN", "Mean Å", "Volume Å³", "DI", "BVS"):
            record(f"{i + 1} {k}", m.get(k), n.get(k), [i])
        for name, u, v in [
            ("d Å", [x["d"] for x in envs[0]], [x["d"] for x in envs[1]]),
            ("θ °", sorted(angles.values()), sorted(angles2.values())),
        ]:
            for rank, (x, y) in enumerate(zip(u, v, strict=False), 1):
                record(f"{i + 1} {name} rank {rank}", x, y, [i])
    return (
        (["Site / metric", "A", "B", "Δ", "Δ %", "Candidates (B)"], rows),
        mapping,
        vectors,
        coords,
        (target if absolute else a.matrix),
    )
