"""Background bases for external constant-wavelength Le Bail engines."""

import numpy as np

DEFAULT = "chebyschev-1"
MODELS = {
    DEFAULT: "Chebyshev",
    "chebyschev": "Polynomial",
    "cosine": "Cosine",
    "Q^2 power series": "Q² series",
    "Q^-2 power series": "Q⁻² series",
    "lin interpolate": "Linear interpolation",
    "inv interpolate": "Inverse interpolation",
    "log interpolate": "Log interpolation",
}
FP_MODELS = {
    "pcr": "FullProf polynomial (Bkpos)",
    "filter": "FullProf Fourier filter",
    "spline": "Cubic spline",
    "debye": "Polynomial + Debye",
    "points": "Background table",
    "fourier": "Fourier series",
}


def free_indices(options):
    flags = options["refine"]
    return [
        i
        for i in range(len(options["Background"]))
        if "Background" in flags or f"Background[{i}]" in flags
    ]


def basis(x, limits, wavelength, options):
    """Real-valued design matrix. FullProf receives observations minus this term."""
    from scipy.interpolate import CubicSpline, interp1d

    n = len(options["Background"])
    mode = options.get("background_type", DEFAULT)
    lo, hi = limits
    u = 2 * (x - lo) / (hi - lo) - 1
    if mode in (DEFAULT, "filter"):
        return np.polynomial.chebyshev.chebvander(u, n - 1)
    if mode == "pcr":
        return np.polynomial.polynomial.polyvander(x / options.get("bkpos",35.) - 1, n-1)
    if mode == "chebyschev":
        return np.polynomial.polynomial.polyvander(u, n - 1)
    if mode == "cosine":
        return np.cos(np.pi * x[:, None] / hi * np.arange(n))
    if mode == "fourier":
        phase = np.pi * (u + 1)
        return np.column_stack(
            [np.ones_like(u)]
            + [(np.cos if k % 2 else np.sin)(phase * ((k + 1) // 2)) for k in range(1, n)]
        )
    q = 4 * np.pi * np.sin(np.deg2rad(x / 2)) / wavelength
    if mode == "debye":
        radii = np.asarray(options["background_radii"], float)
        if not 0 < len(radii) < n or np.any(radii <= 0):
            raise ValueError("Provide positive Debye distances and at least one polynomial term.")
        return np.column_stack(
            (
                np.polynomial.polynomial.polyvander(u, n - len(radii) - 1),
                np.sinc(q[:, None] * radii / np.pi),
            )
        )
    if mode in ("Q^2 power series", "Q^-2 power series"):
        mat = np.ones((len(x), n))
        if mode.startswith("Q^-") and np.any(q == 0):
            raise ValueError("Inverse Q requires a positive diffraction angle")
        for i in range(1, n):
            mat[:, i] = mat[:, i - 1] * (i / q**2 if mode.startswith("Q^-") else q**2 / i)
        return mat
    if mode not in MODELS and mode not in FP_MODELS:
        raise ValueError("Unsupported background model")
    if n == 1:
        return np.ones((len(x), 1))
    nodes = np.linspace(lo, hi, n)
    if mode == "inv interpolate" and n > 2:
        nodes = (1 / np.linspace(1 / hi, 1 / lo, n))[::-1]
    elif mode == "log interpolate" and n > 2:
        nodes = np.geomspace(lo, hi, n)
    elif mode == "points" or (mode == "spline" and options.get("background_nodes")):
        nodes = np.asarray(options["background_nodes"], float)
        if len(nodes) != n or np.any(np.diff(nodes) <= 0):
            raise ValueError("Enter increasing 2θ positions, one per coefficient")
    if mode == "spline":
        return CubicSpline(nodes, np.eye(n), bc_type="natural")(np.clip(x, nodes[0], nodes[-1]))
    return interp1d(nodes, np.eye(n), axis=0)(np.clip(x, nodes[0], nodes[-1]))


def prepare(cfg, x, y, weights):
    """Seed only fresh, zero-valued free terms. Never change fixed or restored values."""
    from .peak_fitting.background import asymmetric_reweighted_linear_fit

    opt = cfg["options"]
    free = free_indices(opt)
    coeff = np.asarray(opt["Background"], float)
    if not free or np.any(coeff[free]) or not opt.get("background_seed", True):
        return cfg
    lo, hi = cfg["range"]
    mask = (x >= lo) & (x <= hi) & np.isfinite(y) & (weights > 0)
    for a, b in cfg["excluded"]:
        mask &= (x < a) | (x > b)
    if mask.sum() <= len(free):
        raise ValueError("Too few usable observations for background refinement")
    selected = np.flatnonzero(mask)
    selected = selected[:: max(1, len(selected) // 20000)]
    mat = basis(x[selected], (lo, hi), cfg["lam"], opt)
    target = y[selected] - mat @ coeff
    design = mat[:, free]
    norm = np.linalg.norm(design, axis=0)
    if not np.isfinite(norm).all() or np.any(norm == 0):
        raise ValueError(
            "Unconstrained background terms. Reduce the degree or change the fit range."
        )
    scaled = design / norm
    if np.linalg.matrix_rank(scaled) < len(free):
        raise ValueError("Background terms are dependent. Reduce the degree.")
    inf = np.full(len(free), np.inf)
    coeff = coeff.copy()
    coeff[free] = (
        asymmetric_reweighted_linear_fit(
            scaled, target, weights[selected], -inf, inf, peak_resistant=True
        )
        / norm
    )
    for i in free:
        if (bound:=opt.get("sequence_bounds",{}).get(f"Background[{i}]")):
            coeff[i]=np.clip(coeff[i],*bound)
    return {**cfg, "options": {**opt, "Background": coeff.tolist()}}


def read_table(text):
    """FullProf constant-step BAC or a two-column 2theta / intensity file."""
    lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith(("!", "#"))
    ]
    if len(lines) < 2:
        raise ValueError("Expected a background table")

    def numbers(row):
        return [float(field) for field in row.replace(",", " ").split()]

    try:
        first = numbers(" ".join(lines[0].split()[:3]))
    except ValueError:
        first = []
    if len(first) == 3:
        start, step, end = first
        values = np.array([v for row in lines[1:] for v in numbers(row)])
        coords = start + step * np.arange(len(values))
        if step <= 0 or not np.isclose(coords[-1], end, atol=step * 0.01):
            raise ValueError("Inconsistent BAC grid")
    else:
        rows = [numbers(line) for line in lines[int(not first) :]]
        if any(len(row) != 2 for row in rows):
            raise ValueError("Expected two columns")
        coords, values = np.asarray(rows).T
    if len(coords) < 2 or not np.isfinite([coords, values]).all() or np.any(np.diff(coords) <= 0):
        raise ValueError("Expected finite intensities and strictly increasing angles")
    return [coords.tolist(), values.tolist()]


def table_baseline(options, x, mask):
    nodes, values = map(lambda a: np.asarray(a, dtype=float), options["background_table"])
    if (
        nodes.ndim != 1
        or nodes.shape != values.shape
        or len(nodes) < 2
        or not np.isfinite([nodes, values]).all()
        or np.any(np.diff(nodes) <= 0)
        or x[mask].min() < nodes[0] - 1e-8
        or x[mask].max() > nodes[-1] + 1e-8
    ):
        raise ValueError("The background table must span the fit range.")
    return np.interp(x, nodes, values)
