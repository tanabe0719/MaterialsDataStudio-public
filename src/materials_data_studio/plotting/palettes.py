"""Ordered color-gradient palettes for dataset comparison plots."""

from __future__ import annotations

import numpy as np
from PySide6.QtGui import QColor

from materials_data_studio.plotting.colors import color_code, qt_color, rgb_channels

PALETTE_STOPS: dict[str, tuple[str, ...]] = {
    "Viridis": ("#440154", "#3B528B", "#21918C", "#5EC962", "#FDE725"),
    "Plasma": ("#0D0887", "#7E03A8", "#CC4778", "#F89540", "#F0F921"),
    "Ocean": ("#081D58", "#225EA8", "#1D91C0", "#41B6C4", "#C7E9B4"),
    "Blue–Red": ("#2166AC", "#67A9CF", "#F7F7F7", "#EF8A62", "#B2182B"),
    "Warm": ("#7F0000", "#D7301F", "#FC8D59", "#FEC44F", "#FFF7BC"),
}


def gradient_colors(stops: tuple[str, ...], count: int) -> list[str]:
    """Interpolate RGBA stops into exactly ``count`` ordered colors."""
    if count < 0:
        raise ValueError("Color count must not be negative.")
    if count == 0:
        return []
    if not stops:
        raise ValueError("At least one gradient stop is required.")
    if count == 1:
        return [color_code(qt_color(stops[0]))]
    positions = np.linspace(0.0, len(stops) - 1, count)
    result: list[str] = []
    parsed = [qt_color(value) for value in stops]
    if not all(color.isValid() for color in parsed):
        raise ValueError("Gradient stops must be valid colors.")
    colors = [(*rgb_channels(color), color.alpha()) for color in parsed]
    for position in positions:
        lower = min(int(position), len(colors) - 1)
        upper = min(lower + 1, len(colors) - 1)
        fraction = position - lower
        red, green, blue, alpha = (
            round(start * (1 - fraction) + end * fraction)
            for start, end in zip(colors[lower], colors[upper], strict=True)
        )
        result.append(color_code(QColor(red, green, blue, alpha)))
    return result
