"""Drawings with dimensions, like an engineering drawing. One description is drawn in 2D with matplotlib and in 3D with VTK."""
from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np
from matplotlib import get_data_path
from matplotlib.colors import to_rgb
from matplotlib.patches import PathPatch, Rectangle
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry import box as area

MIL = 0.0254
COLOURS = {"signal": "#e08a5a", "second": "#5aa9f0", "ground": "#8f9aa6", "board": "#1f6b45", "chip": "#3a3e46", "part": "#54483f",
           "solder": "#cfd4da", "cap": "#b98f5a", "hole": "#101113"}
INK, DIM, SOFT = "#efefef", "#ffd166", "#a8a8a8"
SURFACE = "#191919"


def both(mm, first="mm"):
    """A length in both units: 0.300 mm (11.8 mil), or the other way round."""
    d = 4 if mm < 0.1 else 3 if mm < 10 else 2 if mm < 100 else 1
    m = mm / MIL
    a, b = f"{mm:.{d}f} mm", f"{m:.{2 if m < 10 else 1 if m < 1000 else 0}f} mil"
    return f"{a} ({b})" if first == "mm" else f"{b} ({a})"


@dataclass
class Solid:
    shape: object           # seen from above, mm. For a ribbon: seen from the front
    z0: float
    z1: float
    mat: str
    ghost: bool = False
    heat: float | None = None       # 0 to 1, from copper to red
    ribbon: tuple | None = None     # (y0, y1) when the shape stands upright

    @property
    def colour(self):
        if self.heat is None:
            return COLOURS[self.mat]
        cold, hot = np.array(to_rgb(COLOURS["signal"])), np.array(to_rgb("#ff2a12"))
        return tuple(cold + (hot - cold) * self.heat)


@dataclass
class Dim:
    """A dimension between p and q, drawn at the offset off."""
    p: tuple
    q: tuple
    off: tuple
    name: str
    value: float
    key: str = ""           # the field it belongs to
    unit: str = "mm"
    views: tuple | None = None      # where to show it. None: wherever it can be seen
    push: int = 0           # the text goes beside the line: 1 right, -1 left
    reach: tuple | None = None      # the line to the drawing starts from here
    along: str = ""         # "x": only the distance along x counts, drawn at the height at
    at: float = 0.0
    open: bool = False      # no value yet

    def text(self, first="mm"):
        val = "?" if self.open else both(self.value, first) if self.unit == "mm" else f"{self.value:.4g} {self.unit}"
        return f"{self.name}\n{val}"

    def ends(self, stretch=1.0):
        p, q, o = (np.array(v, float) for v in (self.p, self.q, self.off))
        p[2] *= stretch; q[2] *= stretch
        if self.along == "x":
            return p, q, np.array([p[0], p[1], self.at]), np.array([q[0], q[1], self.at])
        return p, q, p + o, q + o


@dataclass
class Sketch:
    front: bool = True      # has a cut seen from the front
    top: bool = True        # has a view from above
    swap: bool = True       # from above, tracks run from left to right
    grid: bool = True
    cut_note: str = "Cut across the track"
    front_name: str = ""
    solids: list = field(default_factory=list)
    dims: list = field(default_factory=list)
    labels: list = field(default_factory=list)      # (place, text, where, side to put it). Where: front (3D too), front only, top, both, 3d or top+3d
    arrows: list = field(default_factory=list)
    scale: list = field(default_factory=list)       # what is not drawn to scale
    half: bool = False      # 3D shows only the back half, cut open
    see: bool = False       # 3D shows the board clearer, to look inside

    @property
    def stretch(self):
        """Heights of flat things are drawn taller, or they could not be seen."""
        if not self.front or not self.grid:
            return 1.0
        x0, y0, x1, y1 = self.bounds
        z = [v for s in self.solids for v in (s.z0, s.z1)]
        flat = (max(z) - min(z)) / (x1 - x0)
        return 1.0 if flat > 0.13 else round(0.16 / flat, 1)

    @property
    def bounds(self):
        b = np.array([(s.shape.bounds[0], s.ribbon[0], s.shape.bounds[2], s.ribbon[1]) if s.ribbon else s.shape.bounds for s in self.solids])
        return b[:, 0].min(), b[:, 1].min(), b[:, 2].max(), b[:, 3].max()

    @property
    def heights(self):
        k = self.stretch
        z = [v for s in self.solids for v in ((s.shape.bounds[1], s.shape.bounds[3]) if s.ribbon else (s.z0 * k, s.z1 * k))]
        return min(z), max(z)

    def scale_text(self):
        out = list(dict.fromkeys(self.scale))
        if self.stretch > 1:
            out.append(f"heights are drawn {self.stretch:g} times taller")
        return "Not to scale: " + "; ".join(out) if out else "Drawn to scale"


def box(x0, x1, y0, y1, z0, z1, mat, holes=(), ghost=False, heat=None):
    """holes: (x, y, radius) or (x0, x1, y0, y1)."""
    shape = area(x0, y0, x1, y1)
    for h in holes:
        shape = shape.difference(Point(h[0], h[1]).buffer(h[2], 24) if len(h) == 3 else area(h[0], h[2], h[1], h[3]))
    return Solid(shape, z0, z1, mat, ghost, heat)


def cyl(x, y, r, z0, z1, mat, inside=0.0):
    c = Point(x, y).buffer(r, 24)
    return Solid(c.difference(Point(x, y).buffer(inside, 24)) if inside else c, z0, z1, mat)


def plate(shape, z0, z1, mat):
    return Solid(shape, z0, z1, mat)


def ribbon(points, y0, y1, thick, mat):
    """A curve in the x-z plane with a depth."""
    return Solid(LineString(points).buffer(thick / 2, cap_style="flat", join_style="mitre"), 0, 0, mat, ribbon=(y0, y1))


def _polygons(g):
    return [p for p in getattr(g, "geoms", [g]) if isinstance(p, Polygon) and not p.is_empty]


# ---- 2D ----------------------------------------------------------------

def _pixels(ax, a, b):
    return float(np.linalg.norm(ax.transData.transform(b) - ax.transData.transform(a)))


def _dim_2d(ax, a, b, a2, b2, d, first, size):
    """Lines from the drawing to the dimension line, then arrows and the text."""
    for s, e in ((a, a2), (b, b2)):
        if np.linalg.norm(e - s) > 0:
            ax.plot(*np.c_[s, e + (e - s) * 0.06], color=DIM, lw=0.8, alpha=0.75, zorder=20)
    way = (b2 - a2) / max(np.linalg.norm(b2 - a2), 1e-12)
    arrow = dict(arrowstyle="-|>", color=DIM, lw=1.2, shrinkA=0, shrinkB=0, mutation_scale=10)
    upright = abs(way[1]) > abs(way[0])
    span = _pixels(ax, a2, b2)
    mid = (a2 + b2) / 2
    if span > 26:
        ax.annotate("", b2, a2, arrowprops={**arrow, "arrowstyle": "<|-|>"}, zorder=21, annotation_clip=False)
    else:                       # too narrow for two arrows, so they point inwards from outside
        for tip, w in ((a2, -way), (b2, way)):
            ax.annotate("", tip, xytext=tuple(w * 20 * ax.figure.dpi / 96), textcoords="offset pixels", arrowprops=arrow, zorder=21, annotation_clip=False)
    text = d.text(first)
    boxed = dict(boxstyle="round,pad=0.2", fc=SURFACE, ec="none", alpha=0.85)
    if upright:
        right = (a2 - a)[0] >= 0
        ax.annotate(text, mid, xytext=(7 if right else -7, 0), textcoords="offset points", ha="left" if right else "right", va="center", color=INK, size=size, zorder=22, bbox=boxed, annotation_clip=False)
    elif d.push:
        ends = sorted((a2, b2), key=lambda v: v[0])
        ax.annotate(text, ends[(d.push + 1) // 2], xytext=(d.push * (21 if span <= 26 else 7), 0), textcoords="offset points", ha="left" if d.push > 0 else "right", va="center", color=INK, size=size, zorder=22, bbox=boxed, annotation_clip=False)
    else:
        up = (a2 - a)[1] >= 0
        ax.annotate(text, mid, xytext=(0, 5 if up else -5), textcoords="offset points", ha="center", va="bottom" if up else "top", color=INK, size=size, zorder=22, bbox=boxed, annotation_clip=False)


def _panel(ax, s: Sketch, kind, first, size):
    from .draw import _path
    k = s.stretch
    flat = (lambda p: np.array([p[0], p[2]])) if kind == "front" else (lambda p: np.array([p[1], -p[0]])) if s.swap else (lambda p: np.array([p[0], p[1]]))
    ax.set_facecolor(SURFACE); ax.set_aspect("equal"); ax.axis("off")
    x0, y0, x1, y1 = s.bounds
    z0, z1 = s.heights
    if kind == "front":
        frame = [x0, z0, x1, z1]
    else:
        c = np.array([flat((x, y, 0)) for x in (x0, x1) for y in (y0, y1)])
        frame = [*c.min(0), *c.max(0)]
    dims = []
    for d in s.dims:
        if d.views is not None and kind not in d.views:
            continue
        p, q, p2, q2 = (flat(v) for v in d.ends(k if kind == "front" else 1.0))
        moved = np.linalg.norm(np.array(d.off)) > 0 and not d.along
        if np.linalg.norm(q2 - p2) < 1e-9 or moved and np.linalg.norm(p2 - p) < 1e-9:
            continue            # seen end on
        if d.reach:
            r = flat((d.reach[0], d.reach[1], d.reach[2] * (k if kind == "front" else 1.0)))
            ax.plot(*np.c_[r, [p, q][int(np.linalg.norm(r - q) < np.linalg.norm(r - p))]], color=DIM, lw=0.8, alpha=0.75, ls=(0, (4, 3)), zorder=20)
        dims.append((p, q, p2, q2, d))
        for v in (p2, q2):
            frame = [min(frame[0], v[0]), min(frame[1], v[1]), max(frame[2], v[0]), max(frame[3], v[1])]
    if kind == "front":
        for q in s.solids:
            if q.ribbon:
                ax.add_patch(PathPatch(_path(q.shape), fc=q.colour, ec="none", zorder=3))
                continue
            line = q.shape.intersection(LineString([(x0 - 1, 0), (x1 + 1, 0)]))
            for g in getattr(line, "geoms", [line]):
                if g.is_empty or g.length < 1e-9:
                    continue
                a, _, b, _ = g.bounds
                ax.add_patch(Rectangle((a, q.z0 * k), b - a, (q.z1 - q.z0) * k, fc=q.colour, ec="#2f8a5c" if q.mat == "board" else "none", lw=0.6,
                                       hatch="///" if q.mat == "board" else None, alpha=0.8 if q.mat == "board" else 1, zorder=2 if q.mat == "board" else 3))
    else:
        turn = (lambda g: Polygon([(y, -x) for x, y in g.exterior.coords], [[(y, -x) for x, y in r.coords] for r in g.interiors])) if s.swap else (lambda g: g)
        for n, q in enumerate(sorted((q for q in s.solids if not q.ribbon), key=lambda q: q.z1)):
            for g in _polygons(q.shape):
                g = turn(g)
                ax.add_patch(PathPatch(_path(g), fc=q.colour, ec="none", alpha=0.55 if q.mat == "board" or q.ghost else 0.9, zorder=2 + n * 0.02))
                if q.mat == "ground" and s.see:         # a hole in a plane under other copper
                    for r in g.interiors:
                        ax.plot(*np.array(r.coords).T, color=INK, lw=1.2, ls=(0, (4, 3)), zorder=12)
    for a, b in s.arrows:
        a, b = flat(a), flat(b)
        if np.linalg.norm(b - a) > 1e-9:
            ax.annotate("", b, a, arrowprops=dict(arrowstyle="-|>", color=INK, lw=1.6, mutation_scale=13), zorder=14)
    wide, high = frame[2] - frame[0], frame[3] - frame[1]
    sides = [any(abs(q[3][1] - q[2][1]) > abs(q[3][0] - q[2][0]) and (q[2][0] - q[0][0] >= 0) == r for q in dims) for r in (False, True)]
    w, h = ax.get_position(True).width * ax.figure.bbox.width, ax.get_position(True).height * ax.figure.bbox.height
    room = min(142 * size / 9.5 * ax.figure.dpi / 96, (0.29 if all(sides) else 0.42) * w)          # pixels for text beside upright dimensions
    left, right = (room if r else 12 for r in sides)
    band = 40 * size / 9.5 * ax.figure.dpi / 96
    unit = max(wide / max(w - left - right, 50), high / max(h - 2 * band, 40))         # mm per pixel
    cx, cy = (frame[0] + frame[2]) / 2 + (right - left) / 2 * unit, (frame[1] + frame[3]) / 2
    ax.set_xlim(cx - w / 2 * unit, cx + w / 2 * unit); ax.set_ylim(cy - h / 2 * unit, cy + h / 2 * unit)
    for p, q, p2, q2, d in dims:
        _dim_2d(ax, p, q, p2, q2, d, first, size)
    for at, text, where, (dx, dy) in s.labels:
        if where != "both" and kind not in where:
            continue
        at = flat((at[0], at[1], at[2] * (k if kind == "front" else 1.0)))
        ax.annotate(text, at, xytext=(6 * dx, 6 * dy), textcoords="offset points", ha={0: "center", 1: "left", -1: "right"}[dx], va={0: "center", 1: "bottom", -1: "top"}[dy],
                    color="#ffffff", size=size, zorder=18, annotation_clip=False, bbox=dict(boxstyle="round,pad=0.15", fc=SURFACE, ec="none", alpha=0.55))
    name = (s.front_name or s.cut_note) if kind == "front" else "From above"
    ax.text(0.01, 0.99, name, transform=ax.transAxes, ha="left", va="top", color=INK, size=size + 1, weight="bold")


def draw_2d(fig, s: Sketch, headline="", first="mm", size=9.5):
    fig.clear()
    fig.set_facecolor(SURFACE)
    kinds = [k for k, on in (("front", s.front or not s.grid), ("top", s.top)) if on]
    n = len(kinds)
    tall = fig.bbox.height > 0.75 * fig.bbox.width
    split = 0.58 if any(d.views is None and s.front or d.views and "top" in d.views for d in s.dims if abs(d.off[0]) + abs(d.off[1]) > 0 and d.p[2] == d.q[2]) else 0.7
    for i, k in enumerate(kinds):
        spot = [0.01, 0.06, 0.98, 0.86] if n == 1 else [0.01, 0.06 + 0.44 * (1 - i), 0.98, 0.42] if tall else [[0.01, 0.06, split, 0.86], [split + 0.02, 0.06, 0.97 - split, 0.86]][i]
        _panel(fig.add_axes(spot), s, k, first, size)
    fig.text(0.012, 0.975, headline, color=INK, size=size + 4, weight="bold", va="top")
    fig.text(0.012, 0.018, s.scale_text(), color=SOFT, size=size - 1)


# ---- 3D ----------------------------------------------------------------

def _mesh(q: Solid, k, half):
    import pyvista as pv
    from .scene import slab
    if q.ribbon:
        m = slab(q.shape, *q.ribbon)
        p = m.points.copy()
        m.points = np.c_[p[:, 0], p[:, 2], p[:, 1]]
        return m
    shape = q.shape
    if half:
        x0, _, x1, y1 = shape.bounds
        shape = shape.intersection(area(x0 - 1, 0, x1 + 1, max(y1, 0) + 1))
    parts = _polygons(shape)
    if not parts:
        return None
    if len(parts) == 1 and not parts[0].interiors and abs(parts[0].envelope.area - parts[0].area) < 1e-9 * max(parts[0].area, 1e-9):
        x0, y0, x1, y1 = parts[0].bounds
        return pv.Box((x0, x1, y0, y1, q.z0 * k, q.z1 * k))
    return slab(shape, q.z0 * k, q.z1 * k)


def draw_3d(pl, s: Sketch, headline="", first="mm", size=12):
    """Adds the drawing to an empty plotter."""
    import pyvista as pv
    k = s.stretch
    x0, y0, x1, y1 = s.bounds
    z0, z1 = s.heights
    big = float(np.linalg.norm([x1 - x0, y1 - y0, z1 - z0]))
    for i, q in enumerate(s.solids):
        m = _mesh(q, k, s.half)
        if m is None or not m.n_points:
            continue
        alpha = 0.22 if q.ghost else (0.3 if s.see else 0.6) if q.mat == "board" and not s.half else 1.0
        pl.add_mesh(m, color=q.colour, opacity=alpha, name=f"solid{i}", specular=0.35 if q.mat != "board" else 0.1, smooth_shading=False, render=False)
    lines, cones, at, texts = [], [], [], []
    head = 0.016 * big
    for d in s.dims:
        if d.views is not None and "3d" not in d.views:
            continue
        p, q, p2, q2 = d.ends(k)
        lines += [(p, p2 + (p2 - p) * 0.06), (q, q2 + (q2 - q) * 0.06)]
        if d.reach:
            r = np.array(d.reach, float); r[2] *= k
            lines.append((r, q if np.linalg.norm(r - q) < np.linalg.norm(r - p) else p))
        n = np.linalg.norm(q2 - p2)
        way = (q2 - p2) / max(n, 1e-12)
        if n > 3.2 * head:
            lines.append((p2, q2))
            cones += [(q2, way), (p2, -way)]
        else:
            lines += [(p2 - way * 3.5 * head, p2), (q2, q2 + way * 3.5 * head)]
            cones += [(p2, way), (q2, -way)]
        out = p2 - p
        out = out / np.linalg.norm(out) if np.linalg.norm(out) > 0 else np.array([0, 0, 1.0])
        side = (q2 + way * 5 * head, None, p2 - way * 5 * head)[1 - d.push] if d.push else (p2 + q2) / 2 + out * 2.2 * head
        at.append(side); texts.append(d.text(first))
    for a, b in s.arrows:
        a, b = np.array(a, float) * (1, 1, k), np.array(b, float) * (1, 1, k)
        way = (b - a) / np.linalg.norm(b - a)
        pl.add_mesh(pv.Line(a, b), color=INK, line_width=3, name=f"go{a}", render=False)
        pl.add_mesh(pv.Cone(center=b - way * head, direction=way, height=2 * head, radius=0.6 * head, resolution=16), color=INK, lighting=False, render=False)
    lines = [(a, b) for a, b in lines if np.linalg.norm(np.subtract(b, a)) > 0]
    if lines:
        pts = np.array(lines, float).reshape(-1, 3)
        n = len(lines)
        pl.add_mesh(pv.PolyData(pts, lines=np.c_[np.full(n, 2), np.arange(2 * n).reshape(n, 2)].ravel()), color=DIM, line_width=2, name="dims", lighting=False, render=False)
    if cones:
        all_ = pv.merge([pv.Cone(center=tip - w * head * 0.8, direction=w, height=1.6 * head, radius=0.42 * head, resolution=14) for tip, w in cones])
        pl.add_mesh(all_, color=DIM, lighting=False, name="arrows", render=False)
    for i, (p, text) in enumerate(zip(at, texts)):
        _text_3d(pl, p, text, size, 0.8, f"size{i}")
    for i, (p, text, where, (dx, dy)) in enumerate(s.labels):
        if where not in ("top", "front only"):
            _text_3d(pl, np.array(p, float) * (1, 1, k) + np.array([0, 0, 1.2 * head * dy]), text, size, 0.4, f"name{i}")
    font = _font()
    if headline:
        pl.add_text(headline, position="upper_left", font_size=12, color=INK, name="headline", font_file=font, render=False)
    pl.add_text(s.scale_text(), position="lower_left", font_size=8, color=SOFT, name="scale", font_file=font, render=False)


def _font():
    """VTK's own fonts have no Ω."""
    return get_data_path() + "/fonts/ttf/DejaVuSans.ttf"


def _text_3d(pl, at, text, size, back, name):
    """A label that stays readable from every side and is never hidden."""
    import vtk
    a = vtk.vtkTextActor()
    a.SetInput(text)
    a.GetPositionCoordinate().SetCoordinateSystemToWorld()
    a.GetPositionCoordinate().SetValue(*map(float, at))
    t = a.GetTextProperty()
    t.SetFontFamily(vtk.VTK_FONT_FILE); t.SetFontFile(_font()); t.SetFontSize(size)
    t.SetColor(*to_rgb(INK)); t.SetBackgroundColor(*to_rgb("#26282b")); t.SetBackgroundOpacity(back)
    t.SetJustificationToCentered(); t.SetVerticalJustificationToCentered()
    pl.add_actor(a, name=name, pickable=False, reset_camera=False, render=False)


def middle(s: Sketch):
    """((x0, y0, x1, y1), lowest, highest) of the drawing with its dimensions, for the camera."""
    x0, y0, x1, y1 = s.bounds
    z0, z1 = s.heights
    if s.half:
        y0 = 0.0
    pts = [np.array([[x0, y0, z0], [x1, y1, z1]])]
    for d in s.dims:
        if d.views is None or "3d" in d.views:
            pts.append(np.array(d.ends(s.stretch)[2:]))
    pts = np.concatenate(pts)
    a, b = pts.min(0), pts.max(0)
    return (a[0], a[1], b[0], b[1]), float(a[2]), float(b[2])


def direction(s: Sketch):
    """Where the 3D view looks from: at the cut, or with the track running from left to right."""
    if not s.grid:
        return 0.25, -0.9, 0.3
    if s.front:
        return 0.42, -0.85, 0.42
    return (0.8, -0.22, 0.6) if s.swap else (0.0, -0.66, 0.75)


# ---- graphs ------------------------------------------------------------

def in_unit(g, first):
    """The same graph with lengths in mils when those are asked for."""
    if first == "mm" or "(mm)" not in g.xlabel:
        return g
    k = 1 / MIL
    return replace(g, xlabel=g.xlabel.replace("(mm)", "(mil)"), series=[(n, np.asarray(x) * k, y) for n, x, y in g.series],
                   marks=[(x * k, y, t) for x, y, t in g.marks], vlines=[(t, x * k) for t, x in g.vlines])


def graph(ax, g, theme="dark"):
    """A line plot with the present value, special points and limits marked."""
    from . import draw
    t = draw.THEMES[theme]
    draw.line_plot(ax, g, theme)
    lines = ax.get_lines()
    for i, line in enumerate(lines[:len(g.series)]):
        line.set_marker("None")
        if g.lead:
            line.set_linewidth(3 if i == 0 else 1.4); line.set_zorder(4 if i == 0 else 2)
    if g.stems:
        _, x, y = g.series[0]
        low = ax.get_ylim()[0]
        lines[0].set(linestyle="none", marker="o", markersize=4, markeredgewidth=0)
        ax.vlines(x, low, y, color=t["series"][0], lw=1.2, alpha=0.7)
        ax.set_ylim(low, None)
        if len(g.series) > 1:
            ax.legend(frameon=False, fontsize=8.5, labelcolor=t["ink"], loc="best")
    elif g.lead:
        ax.legend(frameon=False, fontsize=8.5, labelcolor=t["ink"], loc="center left", bbox_to_anchor=(1.0, 0.5))
    for text, x in g.vlines:
        ax.axvline(x, color=t["soft"], lw=1.5, ls=(0, (4, 3)), zorder=1.5)
        ax.annotate(text, (x, 1), xycoords=("data", "axes fraction"), xytext=(-4, -4), textcoords="offset points", rotation=90, ha="right", va="top", color=t["soft"], size=8.5)
    if g.marks:
        ax.margins(y=0.16)
        ax.autoscale(axis="y")
    for i, (x, y, text) in enumerate(sorted(g.marks)):
        ax.plot([x], [y], "o", ms=8, color=t["ink"], mec=t["surface"], mew=2, zorder=6, label="_now")
        lo, hi = ax.get_xlim()
        share = (np.log(x / lo) / np.log(hi / lo)) if g.logx else (x - lo) / (hi - lo)
        ax.annotate(text, (x, y), xytext=(-9 if share > 0.75 else 9, -17 if i % 2 else 7), textcoords="offset points", ha="right" if share > 0.75 else "left", color=t["ink"], size=9, zorder=5,
                    bbox=dict(boxstyle="round,pad=0.2", fc=t["surface"], ec="none", alpha=0.75))
