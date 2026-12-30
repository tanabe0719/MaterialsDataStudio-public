"""Shared fit checks. Never clip a result without recalculating its pattern."""

import math

import numpy as np


def weighted_metrics(stats, config, calculated, background, mask, weights):
    observed = config.y[mask]
    root = np.sqrt(weights)
    errors = (observed - calculated[mask]) * root
    scale = np.linalg.norm((observed - background[mask]) * root)
    if scale > 0:
        stats.net_rwp = float(np.linalg.norm(errors) / scale)
    if config.weighting == "custom":
        stats.max_standardized = float(np.max(abs(errors)))
        # Only known independent observation errors and identifiable linear
        # parameter counts justify an expected profile residual.
        n = len(errors) - stats.linear_parameters - stats.nonlinear_parameters
        denom = np.linalg.norm(observed * root)
        if (
            n > 0
            and denom
            and config.loss == "linear"
            and config.current_background is None
            and not config.gsas
            and config.intensity_mode != "independent"
        ):
            stats.rexp = float(np.sqrt(n) / denom)


def bound_issues(fit):
    issues = []
    for key, p in fit.parameters.items():
        if not math.isfinite(p.value) or not p.lower <= p.value <= p.upper:
            issues.append(f"{key} outside bounds: {p.value:g} [{p.lower:g}, {p.upper:g}]")
        elif p.refine and min(p.value - p.lower, p.upper - p.value) <= min(
            1e-4 * (p.upper - p.lower), 1e-6 * max(1.0, abs(p.value))
        ):
            issues.append(f"{key} reached a refinement bound.")
    return issues


def assess(fit, limit=0.25, require=True):
    s = fit.statistics
    issues = bound_issues(fit)
    for warning in fit.warnings:
        if warning.startswith(
            (
                "Le Bail intensity errors are local linearized",
                "Parameter uncertainties from a robust-loss",
                "Strong correlation:",
                "Parameter correlations unavailable:",
            )
        ):
            continue
        issues.append(warning)
    # Relative extracted areas are a screening aid, never quantitative phase fractions.
    totals: dict[str, float] = {}
    for group in fit.groups:
        if group.enabled:
            totals[group.phase_id] = totals.get(group.phase_id, 0.0) + max(0.0, group.fitted_area)
    if len(totals) > 1:
        for phase, total in totals.items():
            if total <= 1.0e-3 * sum(totals.values()):
                label = next(g.phase_name for g in fit.groups if g.phase_id == phase)
                issues.append(
                    f"{label}: very weak extracted intensities. Check independent reflections."
                )
    if not s.success:
        issues.append(f"Optimizer did not converge: {s.message.partition(chr(10))[0]}")
    if require and s.le_bail_converged is False:
        issues.append(f"Le Bail did not stabilize within {s.cycles} cycles.")
    if not math.isfinite(s.r_wp):
        issues.append("Rwp is undefined for this pattern.")
    elif s.r_wp > limit:
        issues.append(f"Rwp {s.r_wp:.2%} exceeds the quality threshold of {limit:.2%}.")
    return issues


def trend_checks(values, previous, change, condition):
    warnings = []
    for key, value in values.items():
        short = key.split(".")[-1]
        if short == "Volume" and not (value > 0 and math.isfinite(value)):
            warnings.append(f"{key}: invalid cell volume.")
        if not previous or short not in (
            "a",
            "b",
            "c",
            "alpha",
            "beta",
            "gamma",
            "Volume",
            "fwhm",
            "Rwp",
            "Width",
            "AreaFraction",
        ):
            continue
        last = previous[0]["values"].get(key)
        if not last:
            continue
        if short == "AreaFraction":
            if last > 0.05 and value < 0.1 * last:
                warnings.append(
                    f"{key}: possible phase disappearance. Check overlap and intensity scale."
                )
            continue
        if short in ("Rwp", "Width", "fwhm"):
            if value > max(last * 1.7, 0.05 if short == "Rwp" else 0):
                warnings.append(f"{key}: possible fit anomaly. Check background and peak width.")
            continue
        jump = abs(value / last - 1)
        if jump > change:
            warnings.append(
                f"{key}: Lattice parameters or cell volume changed abruptly. Review the fit."
            )
        if len(previous) >= 3 and condition is not None:
            history = previous[:5]
            xs = np.array([r.get("condition") for r in history], float)
            ys = np.array([r["values"].get(key) for r in history], float)
            if not np.isfinite(xs + ys).all() or not np.all(np.diff(xs) * (xs[0] - condition) > 0):
                continue
            slope = np.median(np.diff(ys) / np.diff(xs))
            delta = ys - slope * (xs - xs[0])
            if abs(condition - xs[0]) <= 2 * abs(xs[1] - xs[0]) and abs(
                value - last - slope * (condition - xs[0])
            ) > max(abs(last) * change * 0.5, 6 * np.ptp(delta)):
                warnings.append(
                    f"{key}: possible phase transition or indexing error. Compare adjacent patterns."
                )
    return warnings


def screen_residual(fit):
    fit.statistics.residual_candidates, fit.statistics.lag_one = residual_peaks(fit)
    return fit


def residual_peaks(fit):
    """Robust local candidate screen, not a statistical identification."""
    if fit.statistics.residual_candidates is not None:
        return fit.statistics.residual_candidates, fit.statistics.lag_one
    from scipy.signal import find_peaks

    x, y = fit.x, fit.residual
    valid = fit.fit_mask & np.isfinite(y) & np.isfinite(x)
    centers = np.array(
        [g.fitted_two_theta_deg for g in fit.groups if g.enabled and g.fitted_area > 0]
    )
    widths = [
        g.fwhm_deg for g in fit.groups if g.enabled and g.fwhm_deg > 0 and math.isfinite(g.fwhm_deg)
    ]
    hits = []
    adjacent = []
    for chunk in np.split(
        np.flatnonzero(valid), np.flatnonzero(np.diff(np.flatnonzero(valid)) != 1) + 1
    ):
        if len(chunk) < 9:
            continue
        xx, yy = x[chunk], y[chunk]
        adjacent.append(np.stack((yy[:-1], yy[1:])))
        step = np.median(abs(np.diff(xx)))
        if not step:
            continue
        width = max(2 * step, np.median(widths) if widths else 3 * step)
        diff = np.diff(yy)
        noise = max(
            1.4826 * np.median(abs(diff - np.median(diff))) / np.sqrt(2),
            np.max(abs(fit.observed[chunk])) * 1e-10,
            1e-30,
        )
        peaks, props = find_peaks(
            yy,
            height=5 * noise,
            prominence=5 * noise,
            width=max(1.5, 0.45 * width / step),
            distance=max(1, width / step),
        )
        for j, i in enumerate(peaks):
            if props["widths"][j] * step > 5 * width:
                continue
            radius = max(15, int(8 * width / step))
            local = diff[max(0, i - radius) : i + radius]
            if len(local) > 10 and props["prominences"][j] < 5 * 1.4826 * np.median(
                abs(local - np.median(local))
            ) / np.sqrt(2):
                continue
            if np.any(abs(centers - xx[i]) < width):
                continue
            window = max(2, int(2 * width / step))
            if yy[max(0, i - window) : i + window + 1].min() < -0.6 * yy[i]:
                continue
            hits.append((float(xx[i]), float(yy[i]), float(props["widths"][j] * step)))
    rho = None
    if adjacent:
        pairs = np.concatenate(adjacent, axis=1)
        if np.all(np.std(pairs, axis=1) > 0):
            rho = float(np.corrcoef(pairs)[0, 1])
    return hits, rho
