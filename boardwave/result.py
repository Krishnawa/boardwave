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
    thin: bool = False      # many fine traces on top of each other, as in an eye diagram. nan ends a trace


@dataclass
class MapLayer:
    """A colour map in board coordinates."""
    title: str
    unit: str
    x: np.ndarray           # cell centres, mm
    y: np.ndarray
    values: np.ndarray      # [iy, ix], or [frames, iy, ix]; nan where there is nothing to show
    z: float = 0.0          # height in mm, for the 3D view
    cmap: str = "viridis"
    log: bool = False
    vmin: float | None = None
    vmax: float | None = None
    labels: list | None = None  # one per frame, for example "t = 2 min"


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
    labels: list | None = None


@dataclass
class PathMap:
    """Current paths in 3D: tracks, via barrels and parts, coloured by a value."""
    title: str
    unit: str
    points: np.ndarray      # [n, 2, 3] in mm
    values: np.ndarray      # [n], or [frames, n]
    radius: np.ndarray      # [n] mm
    labels: list | None = None
    cmap: str = "inferno"
    vmin: float | None = None
    vmax: float | None = None
    marks: list = field(default_factory=list)    # (x, y, text)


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
class SliceMap:
    """The field around a routed trace: a cut that can be moved along it."""
    title: str
    unit: str
    sections: list          # the different Section objects
    which: np.ndarray       # [frames] index into sections
    centre: np.ndarray      # [frames, 2] mm, where the cut crosses the trace
    across: np.ndarray      # [frames, 2] unit vector pointing across the trace
    labels: list
    start: int = 0          # frame to show first
    cmap: str = "inferno"


@dataclass
class Result:
    name: str
    summary: list = field(default_factory=list)  # (label, value) text pairs
    table: tuple | None = None                   # (header, rows)
    plots: list = field(default_factory=list)
    maps: list = field(default_factory=list)     # any of the map classes above
    warnings: list = field(default_factory=list)
    data: dict = field(default_factory=dict)     # raw values for scripts and tests
    files: dict = field(default_factory=dict)    # {name: text} saved beside the images


def frame_count(m):
    """How many steps a map can be played through. 1 for a still picture."""
    if isinstance(m, FieldMovie):
        return len(m.frames)
    if isinstance(m, SliceMap):
        return len(m.which)
    still = {MapLayer: 2, LineMap: 1, PathMap: 1}.get(type(m))
    return len(m.values) if still and m.values.ndim > still else 1


def frame_label(m, k):
    """What the step stands for: a time, a frequency or a place."""
    k = min(k, frame_count(m) - 1)
    if getattr(m, "labels", None):
        return m.labels[k]
    t = getattr(m, "times", None)
    return f"t = {t[k] * 1e12:.0f} ps" if t is not None and t[-1] > 0 else ""


def eng(v, unit="", digits=3):
    """12e-9, 's' -> '12 ns'."""
    if v == 0 or not np.isfinite(v):
        return f"{v:g} {unit}".strip()
    e = int(np.clip(np.floor(np.log10(abs(v)) / 3 + 1e-9), -5, 3))
    return f"{v / 10.0 ** (3 * e):.{digits}g} {['f', 'p', 'n', 'µ', 'm', '', 'k', 'M', 'G'][e + 5]}{unit}".strip()
