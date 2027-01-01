"""Single-q Fourier model. Row-vector convention; t in cycles at the origin."""

import json
from fractions import Fraction
from math import lcm

import numpy as np

from .electron import frame, rotation
from .geometry import contributions, environment, metrics, model, valence_summary


def approximate(q, den):
    rats = [Fraction(float(v)).limit_denominator(den) for v in q]
    a = np.array(list(map(float, rats)))
    return a, float(np.linalg.norm(q - a)), lcm(*(r.denominator for r in rats))


def coefficients(c, raw):
    data = json.loads(raw)
    if not isinstance(data, list) or len(data) > 256:
        raise ValueError("Expected a list of ≤256 harmonic terms")
    labels = {k.split(" · ")[0] for k in c.styles}
    for item in data:
        if (
            not isinstance(item, dict)
            or not set(item) <= set("ABCD") | {"site", "n", "offset"}
            or item.get("site") not in labels
        ):
            raise ValueError(f"Check site / harmonic keys: {sorted(labels)[:12]}")
        n = item.get("n", 1)
        if type(n) is not int or not 1 <= n <= 1000:
            raise ValueError("n = 1…1000")
        for k in ("A", "B", "C", "D", "offset"):
            a = np.asarray(item.get(k, [0] * 3 if k in "AB" else 0), float)
            if a.shape != ((3,) if k in "AB" else ()) or not np.isfinite(a).all():
                raise ValueError(k)
            if np.max(abs(a)) > 1000:
                raise ValueError("Excessive Fourier amplitude")
            item[k] = a.tolist()
    return data


def evaluate(c, ids, frac, q, t, terms, cart=False):
    """Vectorized phases. Mixed sites require a resolved occupational model."""
    ids = np.asarray(ids, dtype=int)
    frac = np.asarray(frac, float)
    phase = frac @ q + t
    delta = np.zeros_like(frac)
    base = np.array([sum(v[1] for v in p) for p in c.parts])
    occ = base[ids].copy()
    for a in terms:
        mask = np.array([any(k.split(" · ")[0] == a["site"] for k, _, _ in p) for p in c.parts])
        if not mask.any() or any(len(c.parts[j]) != 1 for j in np.flatnonzero(mask)):
            raise ValueError("Split mixed sites before modulation")
        use = mask[ids]
        arg = 2 * np.pi * a.get("n", 1) * (phase[use] + a.get("offset", 0))
        for wave, key, ok in [(np.sin(arg), "A", "C"), (np.cos(arg), "B", "D")]:
            delta[use] += wave[:, None] * a.get(key, [0] * 3)
            occ[use] += wave * a.get(ok, 0)
    if not np.isfinite(delta).all() or not np.isfinite(occ).all() or np.any((occ < 0) | (occ > 1)):
        raise ValueError(f"Invalid occupancy / amplitude at t={t:g} · 占有率または振幅が無効")
    return delta if cart else delta @ c.matrix, occ


def estimate(observations):
    """Each row contains a 3×2 projection and a signed-order detector offset."""
    design = np.vstack([np.asarray(proj).T * m for proj, m, xy in observations])
    y = np.concatenate([xy for proj, m, xy in observations])
    q, _, rank, _ = np.linalg.lstsq(design, y, rcond=None)
    residual = y - design @ q
    null = np.linalg.svd(design, full_matrices=len(y) < 3)[2][rank:]
    known = np.ones(3, bool) if rank == 3 else np.linalg.norm(null, axis=0) < 1e-8
    se = np.full(3, np.nan)
    if len(y) > rank:
        se = np.sqrt(
            np.maximum(
                0,
                np.diag(np.linalg.pinv(design.T @ design))
                * (residual @ residual)
                / (len(y) - rank),
            )
        )
    return (
        [float(x) if a else None for x, a in zip(q, known, strict=True)],
        [float(x) if a and np.isfinite(x) else None for x, a in zip(se, known, strict=True)],
        np.linalg.norm(residual.reshape(-1, 2), axis=1),
        q,
    )


def observation(matrix, zone, angle, scale, pair, m):
    proj = np.linalg.inv(matrix).T @ frame(matrix, zone)
    return (
        proj[:, :2].tolist(),
        m,
        ((np.subtract(pair[1], pair[0]) @ rotation(-angle)) / scale).tolist(),
    )


def satellites(keys, q, order):
    h = np.asarray(keys).reshape(-1, 3)
    if len(h) * order * 2 > 40000:
        raise ValueError("Reduce hkl range / m")
    return [(m, h + m * np.array(q)) for m in range(-order, order + 1) if m]


def series(text, ids, xyz, q, terms, cart, opt, stop):
    c = model(text)
    ids = list(ids)
    frac = np.array(xyz)
    radius = opt["cutoff"]
    bound = sum(
        np.linalg.norm(np.array(a.get(k, [0] * 3)) @ (np.eye(3) if cart else c.matrix))
        for a in terms
        for k in "AB"
    )
    env = environment(
        text,
        ids[0],
        {**opt, "method": 0, "scan": radius + 2 * bound + 1e-5, "second": 0.0, "include": {}},
    )
    if len(env) > 5000:
        raise ValueError("Reduce radius")
    extra = np.array([e["xyz"] for e in env]).reshape(-1, 3) @ np.linalg.inv(c.matrix) + frac[0]
    all_x = np.vstack([frac, extra])
    all_i = ids + [e["index"] for e in env]
    n = len(ids)
    rows = []
    head = (
        ["t"]
        + [f"|u{i + 1}| Å" for i in range(n)]
        + [f"occ{i + 1}" for i in range(n)]
        + [f"d1–{i + 1} Å" for i in range(1, n)]
        + ["∠123 °", "CN", "DI", "BVS"]
    )
    for t in np.linspace(0, 1, 101):
        if stop.is_set():
            raise InterruptedError
        shift, occ = evaluate(c, all_i, all_x, q, t, terms, cart)
        x = all_x @ c.matrix + shift
        selected = []
        for k, v in enumerate(x[n:] - x[0]):
            d = np.linalg.norm(v)
            if d > radius + 1e-8 or not occ[n + k] or not occ[0]:
                continue
            if d < 1e-8:
                raise ValueError("Coincident atoms")
            j = all_i[n + k]
            bv = valence_summary(contributions(c, ids[0], j, d, opt))[0]
            if bv is not None and opt["weighted"]:
                bv *= occ[n + k] / sum(p[1] for p in c.parts[j])
            selected.append(dict(use=True, xyz=v, bv=bv))
        m, _ = metrics(selected)
        angle = None
        if n >= 3:
            a, b = x[[0, 2]] - x[1]
            if min(np.linalg.norm(a), np.linalg.norm(b)) > 1e-8:
                angle = np.degrees(np.arctan2(np.linalg.norm(np.cross(a, b)), a @ b))
        rows.append(
            [
                t,
                *np.linalg.norm(shift[:n], axis=1),
                *occ[:n],
                *np.linalg.norm(x[1:n] - x[0], axis=1),
                angle,
                len(selected),
                m.get("DI"),
                m.get("BVS"),
            ]
        )
    return head, rows
