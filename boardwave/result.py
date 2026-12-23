"""The one format every analysis returns, so the GUI, CLI and manual can all draw it."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass
class Plot:
    title: str
    xlabel: str
    ylabel: str
    series: list            # (label, x, y) triples
    logx: bool = False
    logy: bool = False
    hlines: list = field(default_factory=list)   # (label, y)


@dataclass
class MapLayer:
    """A colour map in board coordinates."""
    title: str
    unit: str
    x: np.ndarray           # cell centres, mm
    y: np.ndarray
    values: np.ndarray      # [iy, ix], nan where there is nothing to show
    z: float = 0.0          # height in mm, for the 3D view
    cmap: str = "viridis"
    log: bool = False
    vmin: float | None = None
    vmax: float | None = None


@dataclass
class LineMap:
    """Track segments coloured by a value."""
    title: str
    unit: str
    segments: np.ndarray    # [n, 2, 2] in mm
    z: np.ndarray           # [n]
    values: np.ndarray      # [n], or [frames, n] for a moving picture
    width: np.ndarray       # [n] mm
    times: np.ndarray | None = None              # seconds, one per frame
    cmap: str = "viridis"
    vmin: float | None = None
    vmax: float | None = None


@dataclass
class FieldMovie:
    """Field on a horizontal plane over time."""
    title: str
    unit: str
    x: np.ndarray
    y: np.ndarray
    z: float
    frames: np.ndarray      # [frame, iy, ix]
    times: np.ndarray       # seconds
    cmap: str = "bluered"


@dataclass
class Section:
    """Field in a vertical cut through a trace."""
    title: str
    unit: str
    x: np.ndarray
    z: np.ndarray
    values: np.ndarray      # [iz, ix]
    ex: np.ndarray
    ez: np.ndarray
    conductors: list        # (x0, x1, z0, z1, id)
    dielectrics: list       # (z0, z1, er)


@dataclass
class Result:
    name: str
    summary: list = field(default_factory=list)  # (label, value) text pairs
    table: tuple | None = None                   # (header, rows)
    plots: list = field(default_factory=list)
    maps: list = field(default_factory=list)     # MapLayer, LineMap, FieldMovie, Section
    warnings: list = field(default_factory=list)
    data: dict = field(default_factory=dict)     # raw values for scripts and tests


def eng(v, unit="", digits=3):
    """12e-9, 's' -> '12 ns'."""
    if v == 0 or not np.isfinite(v):
        return f"{v:g} {unit}".strip()
    e = int(np.clip(np.floor(np.log10(abs(v)) / 3 + 1e-9), -5, 3))
    return f"{v / 10.0 ** (3 * e):.{digits}g} {['f', 'p', 'n', 'µ', 'm', '', 'k', 'M', 'G'][e + 5]}{unit}".strip()
