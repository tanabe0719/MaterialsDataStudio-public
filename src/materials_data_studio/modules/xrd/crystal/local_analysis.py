"""Periodic images, angular fingerprint and auditable coordination results."""

from collections import Counter
from functools import lru_cache
from itertools import combinations, permutations

import numpy as np

from .geometry import environment, metrics, model, source, title


def identity(c, uid, i):
    j = int(c.indices[i])
    site, op, shift = source(c.text, j)
    return [
        uid,
        site.get("label", title(c, j)),
        op,
        (shift + np.rint(c.frac[i] - c.coords[j]).astype(int)).tolist(),
        j,
    ]


def resolve(c, uid, key):
    if key[0] != uid or not 0 <= key[4] < len(c.coords):
        return None
    j = key[4]
    _, _, shift = source(c.text, j)
    idx = np.flatnonzero(
        (c.indices == j)
        & np.all(
            np.isclose(c.frac, c.coords[j] + np.array(key[3]) - shift, atol=1e-7, rtol=0), axis=1
        )
    )
    if len(idx) and identity(c, uid, int(idx[0])) == key:
        return int(idx[0])
    return None


def chain(c, ids, minimum):
    x = c.frac[ids].copy()
    if minimum:
        for i in range(1, len(x)):
            x[i] += c.cell.get_distance_and_image(x[i - 1], x[i])[1]
    return x @ c.matrix


def classify(vectors):
    """Pair-angle RMS deviation in degrees. Invariant to rotation and permutation."""
    targets = {
        2: {"Linear": [180]},
        3: {"Trigonal planar": [120] * 3},
        4: {"Tetrahedral": [109.471220634] * 6, "Square planar": [90] * 4 + [180] * 2},
        5: {
            "Trigonal bipyramidal": [90] * 6 + [120] * 3 + [180],
            "Square pyramidal": [90] * 8 + [180] * 2,
        },
        6: {"Octahedral": [90] * 12 + [180] * 3},
    }
    if len(vectors) not in targets:
        return "—"
    v = np.array(vectors, float)
    if np.min(np.linalg.norm(v, axis=1)) < 1e-8:
        return "—"
    u = v / np.linalg.norm(v, axis=1)[:, None]
    angles = np.sort([np.degrees(np.arccos(np.clip(a @ b, -1, 1))) for a, b in combinations(u, 2)])
    rank = sorted((np.sqrt(np.mean((angles - a) ** 2)), k) for k, a in targets[len(v)].items())
    return " / ".join(
        f"{k} {err:.1f}°" + (" ?" if err > 15 else "") for err, k in rank if err - rank[0][0] <= 5
    )


def overrides(s):
    out = {}
    for token in s.split(";"):
        if not token.strip():
            continue
        pair, values = token.split("=")
        a, b = pair.strip().split("-")
        r, beta = map(float, values.replace(",", " ").split())
        if not 0 < r < 10 or not 0.02 <= beta < 10:
            raise ValueError("R₀ / B (Å)")
        out[(a.strip(), b.strip())] = (r, beta)
    return out


def brief(c, env):
    used = [e for e in env if e["use"]]
    m, _ = metrics(env)
    vectors = [e["xyz"] for e in used]
    comp = Counter(
        "/".join(c.styles[k]["element"] for k, _, _ in c.parts[e["index"]]) for e in used
    )
    part = sum(
        s["s"] for e in used if e.get("count_bv", True) for s in e["details"] if s["s"] is not None
    )
    distances = [e["d"] for e in used]
    outer = [e["d"] for e in env if distances and e["d"] > max(distances) + 1e-6]
    return [
        len(used),
        " ".join(f"{k}×{n}" for k, n in comp.items()),
        m.get("Mean Å"),
        classify(vectors),
        m.get("BVS"),
        part,
        min(outer) - max(distances) if outer else None,
    ]


def compare_methods(text, i, opt, stop):
    rows = []
    for method, name in enumerate(
        ("Cutoff", "Bond ranges", "Nearest N", "Voronoi", "CrystalNN", "Manual")
    ):
        if stop.is_set():
            break
        try:
            env = environment(
                text, i, {**opt, "method": method, "include": opt["include"] if method == 5 else {}}
            )
            rows.append(([name, *brief(model(text), env)], [method]))
        except Exception as exc:
            rows.append(([name, None, str(exc)[:80], None, None, None, None, None], [method]))
    return rows


def site_sums(models, opt, stop):
    rows = []
    for uid, name, text in models:
        c = model(text)
        for j in range(len(c.coords)):
            if stop.is_set():
                return []
            env = environment(text, j, {**opt, "include": {}})
            cn, _comp, d, _shape, total, part, _gap = brief(c, env)
            keys = [c.styles[k]["element"] for k, _, _ in c.parts[j]]
            charge = opt["oxid"].get(keys[0]) if len(keys) == 1 else None
            rows.append(
                (
                    [
                        name,
                        j + 1,
                        title(c, j),
                        cn,
                        d,
                        total,
                        part,
                        total - abs(charge) if total is not None and charge else None,
                        ", ".join(
                            sorted({s["status"] for e in env if e["use"] for s in e["details"]})
                        ),
                        uid,
                    ],
                    [j],
                )
            )
    return rows


@lru_cache(8)
def ideals(n):
    axis = np.eye(3)
    tri = np.array([[1, 0, 0], [-0.5, np.sqrt(0.75), 0], [-0.5, -np.sqrt(0.75), 0]])
    square = np.vstack((axis[:2], -axis[:2]))
    tetra = np.array([[1, 1, 1], [1, -1, -1], [-1, 1, -1], [-1, -1, 1]]) / np.sqrt(3)
    options = {
        2: [("linear", np.vstack((axis[2], -axis[2])))],
        3: [("trigonal", tri)],
        4: [("tetra", tetra), ("square", square)],
        5: [("TBP", np.vstack((tri, axis[2], -axis[2]))), ("SqP", np.vstack((square, axis[2])))],
        6: [("octa", np.vstack((axis, -axis)))],
    }
    return [(k, a[np.array(list(permutations(range(n))))]) for k, a in options.get(n, [])]


def shape_measure(vectors):
    """Center-fixed continuous shape distance: least squares over rotation, scale and permutations."""
    x = np.asarray(vectors, float)
    if len(x) not in range(2, 7) or not np.sum(x * x):
        return None
    results = []
    for name, templates in ideals(len(x)):
        cross = templates.transpose(0, 2, 1) @ x
        singular = np.linalg.svd(cross, compute_uv=False)
        singular[:, -1] *= np.where(np.linalg.det(cross) < 0, -1.0, 1.0)
        score = 100 * max(0.0, 1.0 - np.max(singular.sum(1)) ** 2 / (len(x) * np.sum(x * x)))
        results.append((score, name))
    return min(results)
