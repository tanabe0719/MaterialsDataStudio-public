"""Kinematic X-rays. Reciprocal basis excludes 2π. Powder and single hkl are distinct."""

from functools import lru_cache

import gemmi
import numpy as np

from .geometry import elem, model, operations, sites, source


@lru_cache(12)
def atoms(text):
    from pymatgen.analysis.diffraction.xrd import ATOMIC_SCATTERING_PARAMS
    from pymatgen.core import Element

    c = model(text)
    items = []
    for i, parts in enumerate(c.parts):
        for el, (name, occ, _) in zip(elem(c, i), parts, strict=False):
            s = next(
                (
                    s
                    for s in sites(text)
                    if s["label"] == name.split(" · ")[0]
                    and s["type_symbol"].rstrip("0123456789+-") in (el, "")
                ),
                None,
            )
            if s is None:
                s = source(text, i, el)[0]
            if s.get("label"):
                name = s["label"] + " · " + el
            b = gemmi.cif.as_number(s.get("B_iso_or_equiv", ""))
            if not np.isfinite(b):
                b = 8 * np.pi**2 * gemmi.cif.as_number(s.get("U_iso_or_equiv", ""))
            items.append(
                (
                    i,
                    el,
                    name,
                    occ,
                    b if np.isfinite(b) else 0,
                    Element(el).Z,
                    ATOMIC_SCATTERING_PARAMS[el],
                )
            )
    return items


def terms(text, h):
    c = model(text)
    h = np.atleast_2d(np.asarray(h, dtype=float))
    g = h @ np.linalg.inv(c.matrix).T
    s2 = np.asarray((g * g).sum(1)[:, None] / 4, dtype=float)
    ids, _, _, occ, b, z, f = zip(*atoms(text), strict=False)
    f = np.asarray(f)
    scattering = np.asarray(z) - 41.78214 * s2 * np.sum(
        f[:, :, 0] * np.exp(np.negative(f[:, :, 1]) * s2[:, :, None]), axis=-1
    )
    return scattering * occ * np.exp(-s2 * b + 2j * np.pi * (h @ c.coords[list(ids)].T))


def power(text, h, exclude=()):
    step = max(1, min(4096, 131072 // len(atoms(text))))
    use = [a[2].split(" · ")[0] not in exclude for a in atoms(text)]
    return (
        np.concatenate(
            [abs(terms(text, h[i : i + step])[:, use].sum(1)) ** 2 for i in range(0, len(h), step)]
        )
        if len(h)
        else np.empty(0)
    )


@lru_cache(6)
def spots(text, limits, zone, offset, thickness):
    lo, hi = np.asarray(limits, int).reshape(2, 3)
    if (hi < lo).any() or np.prod(hi - lo + 1, dtype=float) > 150000:
        raise ValueError("Reduce hkl range")
    h = np.indices(tuple(hi - lo + 1)).reshape(3, -1).T + lo
    h = h[np.any(h, axis=1) & (abs(h @ zone - offset) <= thickness + 1e-10)]
    if len(h) > 18000:
        raise ValueError("Reduce hkl range / use zone")
    ops = operations(text)
    return (
        h,
        h @ np.linalg.inv(model(text).matrix).T,
        power(text, h),
        np.array([ops.is_systematically_absent(x.tolist()) for x in h], bool),
    )


def factor(text, h, wave, group, groups):
    c = model(text)
    ops = operations(text)
    _, d, angle = c.reflection(h, wave)
    f = terms(text, h)[0]
    tot = f.sum()
    equiv = {tuple(op.apply_to_hkl(list(h))) for op in ops}
    mult = len(equiv | {tuple(-v for v in k) for k in equiv})
    data = {}
    for (i, el, name, *_), v in zip(atoms(text), f, strict=False):
        key = [
            el,
            name,
            f"{name} #{i + 1}",
            groups.get(str(i + 1), groups.get(name.split(" · ")[0], "Other")),
        ][group]
        value, ids = data.get(key, (0, []))
        ids.append(i)
        data[key] = (value + v, ids)

    def line(k, v):
        return [
            k,
            v.real,
            v.imag,
            abs(v),
            np.angle(v, deg=True) if abs(v) > 1e-9 else None,
            abs(v) ** 2,
        ]

    rows = [(line(k, v), ids) for k, (v, ids) in data.items()] + [(line("Σ", tot), [])]
    theta = np.radians(angle / 2) if angle else None
    intensity = (
        mult * abs(tot) ** 2 * (1 + np.cos(2 * theta) ** 2) / (np.sin(theta) ** 2 * np.cos(theta))
        if theta and theta < np.pi / 2
        else None
    )
    return (
        (["Group", "Re", "Im", "|F|", "φ °", "|F|²"], rows),
        np.array([v for v, _ in data.values()]),
        (d, angle, mult, intensity, ops.is_systematically_absent(list(h))),
    )


@lru_cache(6)
def powder(text, wave, limits, width, exclude=()):
    c = model(text)
    lo, hi = limits
    radius = 2 * np.sin(np.radians(hi / 2)) / wave
    if c.cell.volume * radius**3 > 80000:
        raise ValueError("Reduce diffraction range")
    points = c.cell.reciprocal_lattice_crystallographic.get_points_in_sphere(
        [[0, 0, 0]], [0, 0, 0], radius, zip_results=False
    )
    h, g = map(np.asarray, list(points)[:2])
    good = (g > 0) & (wave * g >= 2 * np.sin(np.radians(lo / 2)))
    h = np.rint(h[good]).astype(int)
    theta = np.arcsin(wave * g[good] / 2)
    y = (
        power(text, h, exclude)
        * (1 + np.cos(2 * theta) ** 2)
        / (np.sin(theta) ** 2 * np.cos(theta))
    )
    x, inv = np.unique(np.round(np.degrees(2 * theta), 7), return_inverse=True)
    y = np.bincount(inv, weights=y)
    grid = np.linspace(lo, hi, min(200001, int(np.ceil((hi - lo) / min(0.01, width / 8))) + 1))
    signal = np.zeros_like(grid)
    for pos, v in zip(x, y, strict=False):
        if v <= 1e-14:
            continue
        left, right = grid.searchsorted([pos - 4 * width, pos + 4 * width])
        signal[left:right] += v * np.exp(-4 * np.log(2) * ((grid[left:right] - pos) / width) ** 2)
    return x, y, grid, signal
