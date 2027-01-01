"""Read-only adapter to the cached MDS powder calculation."""

from pathlib import Path

import numpy as np

from ..cif_backend import CifDocument
from ..simulation import _stick_pattern, parse_hkl_label, simulate_cif


def calculate(text, wave, limits=(1.0, 120.0), width=0.13, compare=None, exclude=()):
    from ..simulation import _parsed_structure

    # Bound the reciprocal sphere before asking the shared engine to enumerate it.
    cell = _parsed_structure(text).lattice
    if not 0 <= limits[0] < limits[1] < 180:
        raise ValueError("2θ range")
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
        fwhm_deg=width,
        profile_step_deg=max((limits[1] - limits[0]) / 200000, min(0.01, width / 8)),
        occupancy_preview=False,
    )
    rows = []
    for x, y, families, label in zip(
        sticks.x, sticks.y, sticks.hkls, profile.hkl_labels or [], strict=False
    ):
        for hkl, family in zip(parse_hkl_label(label), families, strict=False):
            rows.append((float(x), hkl, float(y), int(family["multiplicity"])))
    from .scattering import atoms, powder

    extra = {}
    if compare or exclude or (("iso_or_equiv" in text.lower()) and any(a[4] for a in atoms(text))):
        extra["Modified"] = powder(text, wave, limits, width)
        if compare:
            extra["Original"] = powder(compare, wave, limits, width)
        if exclude:
            extra["Excluded"] = powder(text, wave, limits, width, exclude)
        x, y, *_ = extra["Modified"]
        if len(y):
            peak = max(float(y.max()), 1e-14)
            nearest = np.searchsorted(x, [pos for pos, *_ in rows]).clip(0, len(x) - 1)
            for i, (pos, h, _, m) in enumerate(rows):
                j = int(nearest[i])
                if j and abs(x[j - 1] - pos) < abs(x[j] - pos):
                    j -= 1
                rows[i] = (pos, h, 100 * y[j] / peak if abs(x[j] - pos) < 1e-5 else 0.0, m)
    return rows, profile, extra


def axis(x, wave, index):
    if index == 0:
        return np.asarray(x)
    g = 2 * np.sin(np.radians(np.asarray(x) / 2)) / wave
    return (
        2 * np.pi * g if index == 2 else np.divide(1.0, g, out=np.full_like(g, np.nan), where=g > 0)
    )


def candidates(rows, x, pixel, wave, index, width, step):
    positions = axis([r[0] for r in rows], wave, index)
    if not len(rows):
        return [], 0.0
    i = np.argmin(abs(positions - x))
    a = rows[i][0]
    unit = abs(float(axis(a + 0.0001, wave, index) - axis(a, wave, index))) * 10000
    tolerance = max(4 * abs(pixel), unit * max(step / 2, width * 0.03))
    hits = sorted(
        (r for p, r in zip(positions, rows, strict=False) if abs(p - x) <= tolerance),
        key=lambda r: abs(axis(r[0], wave, index) - x),
    )
    return hits, tolerance / max(unit, 1e-12)


def render(page):
    from materials_data_studio.core.models import PlotStyle
    from materials_data_studio.plotting.plot_spec import CurveSpec, PlotSpec
    from materials_data_studio.plotting.pyqtgraph_backend import render_plot

    rows, p, extra = page.result
    lab = page.lab
    spec = PlotSpec(
        ["2θ (°)", "d (Å)", "Q (Å⁻¹)"][lab.axis.currentIndex()],
        "I (relative)",
        legend_enabled=False,
    )

    def curve(x, y, key, stick=False):
        if not lab.lines[key].isChecked():
            return
        if stick:
            x = np.repeat(x, 3)
            y = np.column_stack((np.zeros(len(y)), y, np.full(len(y), np.nan))).ravel()
        spec.curves.append(CurveSpec(x, y, key, PlotStyle(color=lab.colors[key], line_width=1.2)))

    sticks = lab.style.currentIndex() == 1
    if page.observed is not None:
        xo, yo = page.observed
        yo = 100 * yo / max(np.nanmax(yo), 1e-16) * lab.gain.value()
        curve(xo, yo, "Observed")
    if extra:
        base = extra.get("Original", extra["Modified"])
        norm = 100 / max(np.max(base[1 if sticks else 3], initial=0), 1e-16)
        for name, (pos, val, x, y) in extra.items():
            if sticks:
                curve(pos, val * norm, name, True)
            else:
                curve(x, y * norm, name)
        _, _, x, y = extra["Modified"]
        y = y * norm
        for name, key in (("Original", "Difference"), ("Excluded", "Δ site")):
            if name not in extra:
                continue
            if sticks:
                xx, yy = extra["Modified"][:2]
                other, weight = extra[name][:2]
                positions, indices = np.unique(np.r_[xx, other], return_inverse=True)
                curve(positions, np.bincount(indices, weights=np.r_[yy, -weight]) * norm, key, True)
            else:
                curve(x, y - extra[name][3] * norm, key)
    else:
        x, y = p.profile_x, p.profile_y
        if sticks:
            curve(p.two_theta_deg, p.intensity, "Modified", True)
        else:
            curve(x, y, "Modified")
    if page.observed is not None and not sticks and lab.compatible():
        xo, yo = page.observed
        curve(xo, yo - np.interp(xo, x, y, left=np.nan, right=np.nan), "Obs − calc")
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
    for line in spec.curves:
        line.x = axis(line.x, page.wave, lab.axis.currentIndex())
    spec.legend_enabled = bool(extra)
    render_plot(page.plot, spec)
