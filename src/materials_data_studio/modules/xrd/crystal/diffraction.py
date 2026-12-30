"""Read-only adapter to the cached MDS powder calculation."""

from pathlib import Path

import numpy as np

from ..cif_backend import CifDocument
from ..simulation import _stick_pattern, parse_hkl_label, simulate_cif


def calculate(text, wave):
    from ..simulation import _parsed_structure

    # Bound the reciprocal sphere before asking the shared engine to enumerate it.
    cell = _parsed_structure(text).lattice
    limits = (1.0, 120.0)
    if (
        not np.isfinite(wave)
        or wave <= 0
        or 4 * np.pi / 3 * cell.volume * (2 * np.sin(np.radians(limits[1] / 2)) / wave) ** 3
        > 1_500_000
    ):
        raise ValueError(
            "Too many reflections. Increase wavelength. / 反射数過多。波長を大きくしてください。"
        )
    sticks = _stick_pattern(text, wave, limits)
    profile = simulate_cif(
        CifDocument(Path(), text, text),
        wavelength_a=wave,
        two_theta_range=limits,
        fwhm_deg=0.13,
        occupancy_preview=False,
    )
    rows = []
    for x, y, families, label in zip(
        sticks.x, sticks.y, sticks.hkls, profile.hkl_labels or [], strict=False
    ):
        for hkl, family in zip(parse_hkl_label(label), families, strict=False):
            rows.append((float(x), hkl, float(y), int(family["multiplicity"])))
    return rows, profile


def render(page):
    from materials_data_studio.core.models import PlotStyle
    from materials_data_studio.plotting.plot_spec import CurveSpec, PlotSpec
    from materials_data_studio.plotting.pyqtgraph_backend import render_plot

    rows, p = page.result
    spec = PlotSpec("2θ (°)", "I (relative)", legend_enabled=False)
    if page.observed is not None:
        x, y = page.observed
        if len(y) and np.nanmax(y) > 0:
            spec.curves.append(
                CurveSpec(
                    x, 100 * y / np.nanmax(y), "Observed", PlotStyle(color="#8896a5", line_width=1)
                )
            )
    if p.profile_y is not None and len(p.profile_y):
        spec.curves.append(
            CurveSpec(
                p.profile_x,
                100 * p.profile_y / max(1.0e-16, max(p.profile_y)),
                "Calculated",
                PlotStyle(color="#427ae2", line_width=1.2),
            )
        )
    if rows:
        x = np.array([r[0] for r in rows])
        spec.curves.append(
            CurveSpec(
                x,
                np.full(len(x), -6.0),
                "Bragg",
                PlotStyle(color="#498b85", line_style="none", marker="|", marker_size=8),
            )
        )
    grouped = {}
    for hkl, (_, color) in page.canvas.planes.items():
        angle = page.c.reflection(hkl, page.wave)[2]
        if angle is not None:
            grouped.setdefault(round(angle, 7), []).append((hkl, color))
    for angle, peaks in grouped.items():
        hkl, color = peaks[0]
        caption = " / ".join(str(i) for i, _ in peaks)
        angle = page.c.reflection(hkl, page.wave)[2]
        if angle is not None:
            spec.curves.append(
                CurveSpec(
                    np.array([angle, angle]),
                    np.array([-10.0, 104.0]),
                    str(hkl),
                    PlotStyle(color=color, line_width=1.4),
                    point_labels=("", caption),
                    label_angle=0,
                    label_color=color,
                )
            )
    render_plot(page.plot, spec)
