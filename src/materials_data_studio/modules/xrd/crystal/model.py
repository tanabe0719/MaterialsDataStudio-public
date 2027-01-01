"""Crystallographic geometry. Fractional coordinates are row vectors."""

import re
from itertools import product
from pathlib import Path

import numpy as np

from ..cif_backend import CifDocument, extract_cif_symmetry, read_cif_structure
from ..simulation import _parsed_structure

CORNERS = np.array(list(product([0.0, 1.0], repeat=3)))
EDGES = np.array([(i, j) for i in range(8) for j in range(i) if (i ^ j) in (1, 2, 4)])
COLORS = {
    "O": "#d84649",
    "N": "#3566dd",
    "C": "#414951",
    "Fe": "#cc6a38",
    "H": "#ebeff5",
    "S": "#e3bf22",
    "Cu": "#3e96bc",
    "Ti": "#8c80be",
    "Cl": "#42ae62",
    "Si": "#dd9d60",
    "Sr": "#629ac6",
    "Ca": "#6caf86",
}


class Crystal:
    def __init__(self, text):
        _, block = read_cif_structure(text)
        if re.search(
            r"(?im)^\s*_(?:atom_site_.*(?:_modulation|_fourier|_crenel)|space_group_ssg|symmetry_ssg|cell_modulation_dimension\s+[1-9]|cell_wave_vector)",
            text,
        ):
            raise ValueError("Modulation / superspace not supported · 変調構造は未対応")
        self.text = text
        self.group = extract_cif_symmetry(CifDocument(Path(), text, text), block=block).name
        s = _parsed_structure(text)
        self.cell = s.lattice
        self.matrix = self.cell.matrix.copy()
        self.formula = s.composition.formula
        self.coords = np.mod(s.frac_coords, 1)
        self.coords[np.isclose(self.coords, 1, rtol=0, atol=1e-8)] = 0
        labels = list(block.find_values("_atom_site_label"))
        wyck = dict(zip(labels, block.find_values("_atom_site_Wyckoff_symbol"), strict=False))
        if len(s) <= 512 and not wyck:
            from pymatgen.symmetry.analyzer import SpacegroupAnalyzer

            try:
                data = SpacegroupAnalyzer(s, symprec=1e-4).get_symmetry_dataset()
                if (
                    data
                    and data.number
                    == extract_cif_symmetry(CifDocument(Path(), text, text), block=block).number
                ):
                    wyck = {
                        site.label: letter for site, letter in zip(s, data.wyckoffs, strict=True)
                    }
            except (ValueError, RuntimeError, TypeError):
                pass
        self.parts = []
        self.styles = {}
        for site in s:
            parts = []
            for el, occ in site.species.items():
                sym = el.symbol
                name = f"{site.label} · {sym}"
                parts.append((name, float(occ), wyck.get(site.label, "—")))
                self.styles.setdefault(
                    name,
                    dict(
                        element=sym,
                        color=COLORS.get(sym, f"#{(el.Z * 173803 % 0xAAAAAA) + 0x383838:06x}"),
                        radius=float(el.atomic_radius or 1.2),
                        opacity=1.0,
                        style=0,
                        visible=True,
                    ),
                )
            self.parts.append(parts)
        if (
            not self.parts
            or not np.isfinite(self.coords).all()
            or not np.isfinite(self.matrix).all()
            or self.cell.volume < 1e-7
        ):
            raise ValueError("Invalid structure")
        self.crop([0] * 3, [1] * 3)

    def crop(self, lo, hi):
        lo, hi = np.array(lo, float), np.array(hi, float)
        if (
            lo.shape != (3,)
            or hi.shape != (3,)
            or not np.all(np.isfinite([lo, hi]))
            or np.any(hi <= lo)
            or np.max(np.abs([lo, hi])) > 1000
        ):
            raise ValueError("Invalid fractional bounds")
        ranges = [
            range(int(np.floor(a)), int(np.floor(b)) + 1) for a, b in zip(lo, hi, strict=False)
        ]
        if np.prod(list(map(len, ranges))) * len(self.parts) > 250000:
            raise ValueError("Reduce supercell · 表示範囲を小さくしてください")
        xyz = (self.coords[None, :, :] + np.array(list(product(*ranges)))[:, None, :]).reshape(
            -1, 3
        )
        keep = ((xyz >= lo - 1e-8) & (xyz <= hi + 1e-8)).all(axis=1)
        self.indices = np.flatnonzero(keep) % len(self.parts)
        self.frac = xyz[keep]
        self.xyz = self.frac @ self.matrix
        self.bounds = np.array([lo, hi])
        self.box = (lo + CORNERS * (hi - lo)) @ self.matrix
        self.center = self.box.mean(0)
        self.span = np.linalg.norm(self.box - self.center, axis=1).max() * 2

    def reflection(self, hkl, wave):
        g = np.linalg.solve(self.matrix, hkl)
        if not np.linalg.norm(g):
            raise ValueError("000")
        d = 1 / np.linalg.norm(g)
        return g, d, float(np.degrees(2 * np.arcsin(wave / (2 * d)))) if wave <= 2 * d else None


def measure(points):
    if len(points) == 2:
        return f"{np.linalg.norm(points[1] - points[0]):.5f} Å"
    a, b = points[0] - points[1], points[2] - points[1]
    if len(points) == 3:
        if np.linalg.norm(a) * np.linalg.norm(b) < 1e-10:
            return "—"
        return f"{np.degrees(np.arctan2(np.linalg.norm(np.cross(a, b)), a @ b)):.4f}°"
    if np.linalg.norm(b) < 1e-10:
        return "—"
    u = b / np.linalg.norm(b)
    d = points[3] - points[2]
    v, w = a - u * (u @ a), d - u * (u @ d)
    if min(np.linalg.norm(v), np.linalg.norm(w)) < 1e-10:
        return "—"
    return f"{np.degrees(np.arctan2(np.cross(u, v) @ w, v @ w)):.4f}°"


def coordination(c, index, cutoff, n=0):
    """Enumerate periodic images independently of the visible supercell."""
    radius = cutoff if not n else min(c.cell.abc)
    while True:
        extent = np.ceil(np.linalg.norm(np.linalg.inv(c.matrix), axis=0) * radius + 1)
        if np.prod(2 * extent + 1) * len(c.parts) > 2000000:
            raise ValueError("Reduce radius / N")
        sites = c.cell.get_points_in_sphere(c.coords, c.xyz[index], radius)
        result = sorted(
            [(float(d), int(i), np.array(f)) for f, d, i, _ in sites if d > 1e-6],
            key=lambda x: x[0],
        )
        if not n or len(result) >= n:
            return result[:n] if n else result
        radius *= 1.6


def polyhedron(points):
    from scipy.spatial import ConvexHull

    if len(points) < 4 or np.linalg.matrix_rank(points - points[0]) < 3:
        return [], None
    hull = ConvexHull(points)
    return [points[i] for i in hull.simplices], hull.volume


def polygon(c, hkl):
    g, d, _angle = c.reflection(hkl, 1)
    level = np.round(c.center @ g)
    if not min(c.box @ g) + 1e-7 < level < max(c.box @ g) - 1e-7:
        level = c.center @ g
    vertices = []
    for i, j in EDGES:
        a, b = c.box[[i, j]]
        delta = (b - a) @ g
        if abs(delta) < 1e-10:
            continue
        s = (level - a @ g) / delta
        if -1e-8 <= s <= 1 + 1e-8:
            vertices.append(a + s * (b - a))
    vertices = np.unique(np.round(vertices, 10), axis=0)
    v = vertices - vertices.mean(0)
    return vertices[np.argsort(np.arctan2(v @ np.cross(g * d, v[0]), v @ v[0]))]
