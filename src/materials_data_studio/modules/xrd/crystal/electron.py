"""Parallel-beam ZOLZ, reciprocal units Å⁻¹ (no 2π), screen y downward."""

from itertools import product
from math import gcd

import gemmi
import numpy as np
from scipy.constants import c, e, h, m_e
from scipy.spatial import KDTree

from .geometry import model, operations
from .scattering import atoms


def wavelength(kv):
    energy = e * 1000 * kv
    return 1e10 * h / np.sqrt(2 * m_e * energy * (1 + energy / (2 * m_e * c * c)))


def frame(matrix, uvw):
    z = np.asarray(uvw) @ matrix
    if np.linalg.norm(z) < 1e-10:
        raise ValueError("Zone [000]")
    z = z / np.linalg.norm(z)
    x = np.linalg.inv(matrix).T
    x = x - (x @ z)[:, None] * z
    u = x[np.argmax(np.linalg.norm(x, axis=1) > 1e-8)]
    u = u / np.linalg.norm(u)
    return np.array([u, np.cross(u, z), z]).T


def rotation(deg):
    a = np.deg2rad(deg)
    return np.array([[np.cos(a), np.sin(a)], [-np.sin(a), np.cos(a)]])


def indices(matrix, r):
    n = np.ceil(np.linalg.norm(matrix, axis=1) * r).astype(int)
    if np.prod(2 * n + 1, dtype=float) > 3000000:
        raise ValueError("Reduce reciprocal range")
    return np.indices(tuple(2 * n + 1), dtype=np.int32).reshape(3, -1).T - n


def intensity(text, hkl, g, stop):
    try:
        sites = atoms(text)
        sf = {el: gemmi.Element(el).c4322 for _, el, *_ in sites}
        if not all(sf.values()):
            return None
    except (ValueError, KeyError, AttributeError):
        return None
    u, inv = np.unique(np.round((g * g).sum(1) / 4, 13), return_inverse=True)
    ff = {el: np.array([coeff.calculate_sf(float(x)) for x in u])[inv] for el, coeff in sf.items()}
    coords = model(text).coords
    f = np.zeros(len(g), complex)
    for i, el, _, occ, b, *_ in sites:
        if stop.is_set():
            raise InterruptedError
        f += occ * ff[el] * np.exp(2j * np.pi * (hkl @ coords[i]) - b * u[inv])
    return abs(f) ** 2


def pattern(text, uvw, r, q, order, thickness, stop):
    mat = model(text).matrix
    proj = np.linalg.inv(mat).T @ frame(mat, uvw)
    pool = indices(mat, r)
    ops = operations(text)
    rows = []
    for m in range(-order, order + 1):
        if stop.is_set():
            raise InterruptedError
        k = pool - np.rint(np.array(q) * m).astype(int)
        k = k[
            np.abs(k @ uvw + m * np.dot(q, uvw))
            <= ((thickness * np.linalg.norm(np.array(uvw) @ mat)) if m else 0) + 1e-8
        ]
        coords = (k + m * np.array(q)) @ proj
        d = np.linalg.norm(coords, axis=1)
        ok = (d <= r + 1e-9) & (d > 1e-8)
        k, coords, d = k[ok], coords[ok], d[ok]
        if len(rows) + len(k) > 15000:
            raise ValueError("Reduce range or satellite order")
        powers = None if m else intensity(text, k, coords, stop)
        for i, key in enumerate(k.tolist()):
            absent = not m and ops.is_systematically_absent(key)
            rows.append(
                (
                    (*key, m),
                    coords[i, :2],
                    float(d[i]),
                    None if powers is None else float(powers[i]),
                    absent,
                    float(coords[i, 2]),
                )
            )
    return sorted(rows, key=lambda row: row[2]), proj


def calibrate(calc, measured):
    a, b = np.array(calc), np.array(measured)
    if min(np.linalg.norm(a), np.linalg.norm(b)) < 1e-8:
        raise ValueError("Select nonzero reflection")
    return float(np.linalg.norm(b) / np.linalg.norm(a)), float(
        np.degrees(np.arctan2(a[0] * b[1] - a[1] * b[0], a @ b))
    )


def match(rows, points, tol, stop=None):
    if not len(points):
        return []
    if not rows:
        return [[] for _ in points]
    xy = np.array([row[1] for row in rows])
    tree = KDTree(xy)
    result = []
    count = 0
    for p in points:
        if stop is not None and stop.is_set():
            raise InterruptedError
        hits = tree.query_ball_point(p, tol)
        count += len(hits)
        if count > 30000:
            raise ValueError("Reduce matching tolerance")
        result.append(sorted((float(np.linalg.norm(xy[i] - p)), int(i)) for i in hits))
    return result


def rank_zones(text, points, tol, stop):
    """Fixed calibration scale, unknown in-plane rotation. Rank by unique assignments."""
    points = np.asarray(points, float)
    if len(points) < 2 or np.linalg.matrix_rank(points) < 2:
        raise ValueError("Need non-collinear spots")
    points = points[np.argsort(np.linalg.norm(points, axis=1))][:80]
    mat = model(text).matrix
    pool = indices(mat, np.linalg.norm(points, axis=1).max() + tol)
    if len(pool) > 180000:
        raise ValueError("Reduce spot range")
    ops = operations(text)
    ans = []
    for zone in product(range(-2, 3), repeat=3):
        if stop.is_set():
            return []
        if gcd(*zone) != 1:
            continue
        keys = [
            i
            for i in pool[(pool @ zone == 0) & pool.any(1)].tolist()
            if not ops.is_systematically_absent(i)
        ]
        if len(keys) < 2:
            continue
        uv = (np.array(keys) @ np.linalg.inv(mat).T @ frame(mat, zone))[:, :2]
        tree = KDTree(uv)
        radii = np.linalg.norm(uv, axis=1)
        best = None
        for p in points[:6]:
            for a in uv[abs(radii - np.linalg.norm(p)) <= tol][:80]:
                _, theta = calibrate(a, p)
                d, ids = tree.query(points @ rotation(-theta))
                keep = np.unique(ids[d <= tol])
                if len(keep) < 2 or np.linalg.matrix_rank(uv[keep]) < 2:
                    continue
                score = (-len(keep), float(np.sqrt(np.mean(d[d <= tol] ** 2))), theta)
                if best is None or score < best:
                    best = score
        if best:
            ans.append((best, zone))
    return [
        ([*zone, theta, -n, len(points), rms, tol], []) for (n, rms, theta), zone in sorted(ans)
    ]


def decode(raw):
    import base64
    from io import BytesIO

    from PIL import Image

    with Image.open(BytesIO(base64.b64decode(raw)), formats=["PNG", "TIFF", "JPEG"]) as im:
        if im.width * im.height > 32000000:
            raise ValueError("Image >32 MP")
        data = np.array(
            im if im.mode.startswith(("I", "F", "L")) else im.convert("L"), dtype=np.float32
        )
        if data.ndim != 2 or not np.isfinite(data).all():
            raise ValueError("Use a finite grayscale image")
    return (data - data.min()) / max(float(np.ptp(data)), 1e-12)


def render(raw, black, contrast, gamma, invert, stop):
    data = decode(raw)
    if stop.is_set():
        raise InterruptedError
    data -= black
    data *= contrast
    np.clip(data, 0, 1, out=data)
    data **= 1 / gamma
    if invert:
        data = 1 - data
    return (255 * data).astype("uint8")


def detect(raw, threshold, invert, stop):
    from scipy.ndimage import gaussian_filter, maximum_filter

    a = decode(raw)
    a = gaussian_filter(1 - a if invert else a, 1)
    if stop.is_set():
        return []
    a -= gaussian_filter(a, 5)
    y, x = np.nonzero((a == maximum_filter(a, 7)) & (a > threshold * a.max()) & (a > 0))
    return np.column_stack([x, y])[np.argsort(-a[y, x])[:500]].tolist()
