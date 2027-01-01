"""First Brillouin zone in crystallographic reciprocal coordinates (no 2π)."""

from functools import lru_cache
from itertools import combinations, product

import numpy as np
from pymatgen.core import Lattice
from scipy.spatial import ConvexHull, Voronoi

from .geometry import model, operations


def reciprocal_basis(matrix, centers):
    """Only translations constrain the reciprocal lattice, not screw/glide absences."""
    # For a centered cell the allowed hkl form a sublattice of index n.
    g = np.linalg.inv(matrix).T
    n = len(centers)
    if n == 1:
        return g
    for radius in (1, 2, 3):
        h = np.array(list(product(range(-radius, radius + 1), repeat=3)))
        phases = h @ np.array(centers).T
        allowed = h[np.all(abs(phases - np.rint(phases)) < 1e-8, axis=1) & np.any(h, axis=1)]
        for indices in combinations(allowed, 3):
            if round(abs(np.linalg.det(indices))) == n:
                return np.array(indices) @ g
    raise ValueError("Cannot identify primitive reciprocal lattice")


def zone_faces(basis):
    lattice = Lattice(basis).get_lll_reduced_lattice()
    for extent in (1, 2, 3, 4):
        grid = np.array(list(product(range(-extent, extent + 1), repeat=3)))
        origin = len(grid) // 2
        vor = Voronoi(grid @ lattice.matrix)
        faces = [
            vor.vertices[ids]
            for pair, ids in zip(vor.ridge_points, vor.ridge_vertices, strict=True)
            if origin in pair and -1 not in ids
        ]
        # A finite subset of bisectors bounds a superset of the true zone.
        # Verify its volume against the primitive reciprocal cell.
        if faces and np.isclose(
            ConvexHull(np.vstack(faces)).volume, lattice.volume, atol=0, rtol=1e-7
        ):
            return faces
    raise ValueError("Brillouin zone volume mismatch")


@lru_cache(8)
def zone(text):
    import gemmi

    centers = np.asarray(operations(text).cen_ops, float) / gemmi.Op.DEN
    return zone_faces(reciprocal_basis(model(text).matrix, centers))
