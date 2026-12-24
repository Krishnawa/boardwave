"""Draws results with matplotlib. The app, the command line and the manual all use these."""
from __future__ import annotations

import numpy as np
from matplotlib import colormaps
from matplotlib.collections import PolyCollection
from matplotlib.colors import LinearSegmentedColormap, LogNorm, Normalize, SymLogNorm
from matplotlib.patches import PathPatch, Rectangle
from matplotlib.path import Path as MPath
from matplotlib.ticker import EngFormatter

from .result import FieldMovie, LineMap, PathMap, Plot, Section, SliceMap, eng, frame_count, frame_label

THEMES = {
    "dark": {"surface": "#191919", "ink": "#efefef", "soft": "#9c9c9c", "grid": "#303030", "axis": "#474747",
             "series": ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"],
             "board": "#12281d", "mid": "#383838"},
    "light": {"surface": "#ffffff", "ink": "#191919", "soft": "#666666", "grid": "#e7e7e7", "axis": "#c2c2c2",
              "series": ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"],
              "board": "#e9f2ec", "mid": "#efefef"},
}
COPPER = {"F.Cu": "#c8553d", "B.Cu": "#4a7fc1"}
INNER = ["#b59b3a", "#4f9d69", "#8c6bb1", "#3f9aa6", "#a8577e", "#7d8c3a"]

for _name, _t in THEMES.items():
    _m = LinearSegmentedColormap.from_list(f"bluered_{_name}", ["#6aabf1", "#1757ac", _t["mid"], "#b8332f", "#f39a86"]
                                           if _name == "dark" else ["#0f4a96", "#84b9f3", _t["mid"], "#f29a8c", "#a31f1f"])
    if f"bluered_{_name}" not in colormaps:
        colormaps.register(_m)


def cmap_of(name, theme="dark"):
    return colormaps[f"bluered_{theme}" if name == "bluered" else name]


def layer_color(board, name):
    return COPPER.get(name) or INNER[(board.layer_index[name] - 1) % len(INNER)]


def norm_of(m):
    """Colour scale shared by all frames of a map."""
    if isinstance(m, SliceMap):
        top = max(float(np.percentile(q.values, 99)) for q in m.sections)
        return LogNorm(top / 100, top)
    if isinstance(m, Section):
        top = float(np.percentile(m.values, 99))
        return LogNorm(top / 100, top)
    if isinstance(m, FieldMovie):
        top = float(np.percentile(abs(m.frames), 99.9)) or 1.0
        return SymLogNorm(top / 30, vmin=-top, vmax=top)
    v = m.values[np.isfinite(m.values)]
    lo = m.vmin if m.vmin is not None else (float(v.min()) if v.size else 0.0)
    hi = m.vmax if m.vmax is not None else (float(v.max()) if v.size else 1.0)
    if hi <= lo:
        hi = lo + (abs(lo) * 1e-3 or 1e-9)
    if getattr(m, "log", False):
        return LogNorm(max(lo, hi / 1e4), hi)
    return Normalize(lo, hi)


def style(ax, t):
    ax.set_facecolor(t["surface"])
    ax.figure.set_facecolor(t["surface"])
    for k, s in ax.spines.items():
        s.set_visible(k in ("left", "bottom"))
        s.set_color(t["axis"])
    ax.tick_params(colors=t["soft"], labelsize=8.5, length=3, color=t["axis"])
    ax.xaxis.label.set(color=t["soft"], size=9)
    ax.yaxis.label.set(color=t["soft"], size=9)


def line_plot(ax, p: Plot, theme="dark"):
    t = THEMES[theme]
    ax.clear()
    style(ax, t)
    ax.grid(True, color=t["grid"], lw=0.8)
    ax.set_axisbelow(True)
    for i, (label, x, y) in enumerate(p.series[:8]):
        few = len(np.atleast_1d(x)) <= 15
        ax.plot(x, y, color=t["series"][i], lw=0.7 if p.thin else 2, alpha=0.45 if p.thin else 1.0, label=label, solid_capstyle="round",
                marker="o" if few else None, ms=6, mec=t["surface"], mew=1.5)
    if p.logx:
        ax.set_xscale("log")
    if p.logy:
        ax.set_yscale("log")
    if "(Hz)" in p.xlabel:
        ax.xaxis.set_major_formatter(EngFormatter())
    ax.autoscale(axis="x", tight=True)
    for label, y in p.hlines:
        ax.axhline(y, color=t["soft"], lw=1.5, ls=(0, (4, 3)), zorder=1.5)
        ax.annotate(label, (1, y), xycoords=("axes fraction", "data"), xytext=(-4, 3), textcoords="offset points",
                    ha="right", va="bottom", color=t["soft"], size=8.5)
    ax.set_xlabel(p.xlabel); ax.set_ylabel(p.ylabel)
    ax.set_title(p.title, loc="left", color=t["ink"], size=10.5, weight="bold")
    if len(p.series) > 1:
        ax.legend(frameon=False, fontsize=8.5, labelcolor=t["ink"], loc="best")


def _path(geom):
    verts, codes = [], []
    for p in getattr(geom, "geoms", [geom]):
        if p.geom_type != "Polygon" or p.is_empty:
            continue
        for ring in (p.exterior, *p.interiors):
            c = np.asarray(ring.coords)[:, :2]
            verts.append(c)
            codes += [MPath.MOVETO] + [MPath.LINETO] * (len(c) - 2) + [MPath.CLOSEPOLY]
    return MPath(np.concatenate(verts), codes) if verts else None


def board_base(ax, board, layers=None, theme="dark", alpha=0.85, cache=None):
    """Outline and copper. y is shown the way KiCad shows it, so coordinates match the PCB editor."""
    from shapely.ops import unary_union
    t = THEMES[theme]
    ax.clear()
    style(ax, t)
    ax.add_patch(PathPatch(_path(board.outline), fc=t["board"], ec=t["soft"], lw=1, zorder=0))
    cache = {} if cache is None else cache
    layers = [c.name for c in board.copper] if layers is None else layers
    for k, c in enumerate(reversed(board.copper)):
        if c.name not in layers:
            continue
        if c.name not in cache:
            cache[c.name] = _path(unary_union([board.net_copper(n, c.name) for n in {*board.nets, ""}]))
        if cache[c.name] is not None:
            plane = board.zone_copper[c.name].area > 0.25 * board.outline.area
            ax.add_patch(PathPatch(cache[c.name], fc=layer_color(board, c.name), ec="none",
                                   alpha=alpha * (0.35 if plane else 1), zorder=1 + k * 0.1))
    ax.set_aspect("equal")
    x0, y0, x1, y1 = board.outline.bounds
    m = 0.03 * max(x1 - x0, y1 - y0)
    ax.set_xlim(x0 - m, x1 + m); ax.set_ylim(y0 - m, y1 + m)
    ax.yaxis.set_major_formatter(lambda v, _: f"{-v + 0.0:g}")
    ax.set_xlabel("x (mm)"); ax.set_ylabel("y (mm)")
    return cache


def _quads(m: LineMap, least=0.0):
    d = m.segments[:, 1] - m.segments[:, 0]
    n = np.linalg.norm(d, axis=1)
    keep = n > 1e-9
    u = d[keep] / n[keep, None]
    w = np.maximum(m.width[keep], least) / 2
    side = np.c_[-u[:, 1], u[:, 0]] * w[:, None]
    a, b = m.segments[keep, 0], m.segments[keep, 1]
    return np.stack([a + side, b + side, b - side, a - side], 1), keep


def path_quads(m: PathMap, least=0.0):
    """Outlines of a PathMap seen from above. Via barrels and other upright pieces become small discs."""
    out = []
    for (a, b), r in zip(m.points, m.radius):
        d, r = (b - a)[:2], max(r, least / 2)
        n = np.linalg.norm(d)
        if n < 1e-6:
            t = np.linspace(0, 2 * np.pi, 16, endpoint=False)
            out.append(a[:2] + 1.6 * r * np.c_[np.cos(t), np.sin(t)])
        else:
            side = np.array([-d[1], d[0]]) / n * r
            out.append(np.array([a[:2] + side, b[:2] + side, b[:2] - side, a[:2] - side]))
    return out


def _title(m, k):
    label = frame_label(m, k)
    return f"{m.title}, {label}" if label else m.title


def overlay(ax, m, theme="dark", frame=0, colorbar=True):
    """Draws a map on an existing board view. Returns update(frame) for moving maps."""
    t = THEMES[theme]
    norm, cm = norm_of(m), cmap_of(m.cmap, theme)
    count = frame_count(m)
    if isinstance(m, (LineMap, PathMap)):
        pts = m.segments if isinstance(m, LineMap) else m.points[..., :2]
        span = np.ptp(pts.reshape(-1, 2), axis=0).max()
        if isinstance(m, LineMap):
            quads, keep = _quads(m, 0.012 * span)
        else:
            quads, keep = path_quads(m, 0.008 * span), slice(None)
        vals = np.atleast_2d(m.values)
        art = PolyCollection(quads, array=vals[min(frame, len(vals) - 1)][keep], cmap=cm, norm=norm, ec="face", lw=0.2, zorder=5)
        ax.add_collection(art)
        update = lambda k: art.set_array(vals[min(k, len(vals) - 1)][keep])
        for x, y, text in getattr(m, "marks", []):
            ax.plot([x], [y], "o", ms=7, mfc="none", mec=t["ink"], mew=1.5, zorder=6)
            ax.annotate(text, (x, y), xytext=(8, 8), textcoords="offset points", color=t["ink"], size=8.5, zorder=7,
                        bbox=dict(boxstyle="round,pad=0.25", fc=t["surface"], ec="none", alpha=0.75))
    else:
        movie = isinstance(m, FieldMovie)
        frames = m.frames if movie else m.values if m.values.ndim == 3 else m.values[None]
        art = ax.pcolormesh(m.x, m.y, frames[frame], cmap=cm, norm=norm, shading="gouraud" if movie else "nearest",
                            alpha=0.9 if movie else 0.95, zorder=5, rasterized=True)
        update = lambda k: art.set_array(frames[k])
    if colorbar:
        cb = ax.figure.colorbar(art, ax=ax, shrink=0.8, pad=0.02, aspect=28)
        cb.set_label(m.unit, color=t["soft"], size=9)
        cb.ax.tick_params(colors=t["soft"], labelsize=8)
        cb.outline.set_visible(False)
        if isinstance(m, FieldMovie):
            top = norm.vmax
            cb.set_ticks([-top, -top / 10, 0, top / 10, top])
            cb.set_ticklabels([eng(v, "", 3) for v in (-top, -top / 10, 0, top / 10, top)])
    text = ax.set_title(_title(m, frame), loc="left", color=t["ink"], size=10.5, weight="bold")
    if count < 2:
        return None

    def step(k):
        update(k)
        text.set_text(_title(m, k))
    return step


def section(ax, s: Section, theme="dark"):
    t = THEMES[theme]
    ax.clear()
    style(ax, t)
    traces = [c for c in s.conductors if c[4] > 0]
    c0 = np.mean([(c[0] + c[1]) / 2 for c in traces])
    z0, z1 = min(c[2] for c in traces), max(c[3] for c in traces)
    w = max(c[1] for c in traces) - min(c[0] for c in traces)
    grounds = [d for d in (s.z[0], s.z[-1])]
    h = max(0.6 * w, min(abs(z0 - grounds[0]), abs(grounds[1] - z1), 1.5 * w), 0.2)
    ax.set_xlim(c0 - w / 2 - 2.5 * h, c0 + w / 2 + 2.5 * h)
    ax.set_ylim(max(s.z[0], z0 - 1.6 * h) - 0.08 * h, min(s.z[-1], z1 + 1.8 * h) + 0.08 * h)
    v = np.maximum(s.values, 1e-3)
    see = (s.x > ax.get_xlim()[0]) & (s.x < ax.get_xlim()[1])
    top = np.percentile(v[:, see], 99)
    art = ax.pcolormesh(s.x, s.z, v, cmap="inferno", norm=LogNorm(top / 100, top), shading="gouraud", rasterized=True)
    for a, b, er in s.dielectrics:
        for q in (a, b):
            ax.axhline(q, color="#ffffff", lw=0.6, alpha=0.5)
    gx, gz = np.linspace(*ax.get_xlim(), 25), np.linspace(*ax.get_ylim(), 15)
    ix, iz = np.searchsorted(s.x, gx).clip(0, len(s.x) - 1), np.searchsorted(s.z, gz).clip(0, len(s.z) - 1)
    ex, ez = s.ex[np.ix_(iz, ix)], s.ez[np.ix_(iz, ix)]
    n = np.hypot(ex, ez) + 1e-9
    ax.quiver(s.x[ix], s.z[iz], ex / n, ez / n, color="white", alpha=0.65, scale=42, width=0.0022, pivot="mid")
    for x0, x1, a, b, k in s.conductors:
        ax.add_patch(Rectangle((x0, a), x1 - x0, b - a, fc="#e0a070" if k else "#9aa3ab", ec="none", zorder=4))
    for q, side in ((s.z[0], -1), (s.z[-1], 1)):
        ax.add_patch(Rectangle((s.x[0], q if side > 0 else q - h), np.ptp(s.x), h, fc="#9aa3ab", ec="none", zorder=4))
    cb = ax.figure.colorbar(art, ax=ax, shrink=0.8, pad=0.02, aspect=28)
    cb.set_label(s.unit, color=t["soft"], size=9)
    cb.ax.tick_params(colors=t["soft"], labelsize=8); cb.outline.set_visible(False)
    ax.set_aspect("equal")
    ax.set_xlabel("across the trace (mm)"); ax.set_ylabel("height (mm)")
    ax.set_title(s.title, loc="left", color=t["ink"], size=10.5, weight="bold")


def polar(fig, result, theme="dark"):
    """3D-pattern cuts for antennas."""
    t = THEMES[theme]
    p = next(p for p in result.plots if p.title == "Radiation pattern")
    ax = fig.add_subplot(111, projection="polar")
    ax.set_facecolor(t["surface"]); fig.set_facecolor(t["surface"])
    top = np.ceil(max(s[2].max() for s in p.series) / 5) * 5
    for i, (label, th, g) in enumerate(p.series):
        ax.plot(np.radians(th), np.maximum(g, top - 30), color=t["series"][i], lw=2, label=label)
    ax.set_theta_zero_location("N"); ax.set_theta_direction(-1)
    ax.set_rlim(top - 30, top)
    ax.tick_params(colors=t["soft"], labelsize=8); ax.grid(color=t["grid"]); ax.spines["polar"].set_color(t["axis"])
    ax.legend(frameon=False, fontsize=8.5, labelcolor=t["ink"], loc="lower right", bbox_to_anchor=(1.18, -0.08))
    ax.set_title("Radiation pattern (dBi)", color=t["ink"], size=10.5, weight="bold", loc="left")
    return ax


def still_frame(m):
    """The step worth showing in a still picture: a wave part of the way, a steady result at its end."""
    n = frame_count(m)
    if n < 2:
        return 0
    if isinstance(m, (FieldMovie, LineMap)):
        return n // 3
    v = m.values.reshape(n, -1)
    return int(np.argmax(np.nanmax(v, 1)))


def save_result(res, board, folder, theme="light", dpi=130):
    """Every plot and map as PNG, every curve and table as CSV."""
    import csv
    import re
    from pathlib import Path
    from matplotlib.figure import Figure
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    slug = lambda s: re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60]
    out = []
    for p in res.plots:
        fig = Figure((7.2, 3.8), layout="constrained")
        line_plot(fig.add_subplot(), p, theme)
        out.append(folder / f"{slug(p.title)}.png"); fig.savefig(out[-1], dpi=dpi)
        with open(folder / f"{slug(p.title)}.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["series", p.xlabel, p.ylabel])
            for label, x, y in p.series:
                w.writerows([label, a, b] for a, b in zip(np.atleast_1d(x), np.atleast_1d(y)))
    for m in res.maps:
        fig = Figure((8.6, 5.4), layout="constrained")
        ax = fig.add_subplot()
        if isinstance(m, (Section, SliceMap)):
            section(ax, m if isinstance(m, Section) else m.sections[m.which[m.start]], theme)
        else:
            if board is not None and not res.data.get("antenna"):
                board_base(ax, board, theme=theme, alpha=0.35)
            else:
                antenna_base(ax, res.data["antenna"], theme)
            overlay(ax, m, theme, still_frame(m))
        out.append(folder / f"{slug(m.title)}.png"); fig.savefig(out[-1], dpi=dpi)
    for name, text in res.files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")
    with open(folder / "summary.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerows(res.summary)
        if res.table:
            w.writerow([]); w.writerow(res.table[0]); w.writerows(res.table[1])
        w.writerows([["Note", n] for n in res.warnings])
    return out


def antenna_base(ax, a, theme="dark"):
    t = THEMES[theme]
    ax.clear()
    style(ax, t)
    x0, y0, x1, y1 = a.board
    ax.add_patch(Rectangle((x0, y0), x1 - x0, y1 - y0, fc=t["board"], ec=t["soft"], lw=1, zorder=0))
    for ps, c, al in ((a.bottom, COPPER["B.Cu"], 0.35), (a.top, COPPER["F.Cu"], 0.9)):
        for p in ps:
            ax.add_patch(PathPatch(_path(p), fc=c, ec="none", alpha=al, zorder=1))
    ax.set_aspect("equal")
    ax.set_xlim(x0 - 5, x1 + 5); ax.set_ylim(y0 - 5, y1 + 5)
    ax.set_xlabel("x (mm)"); ax.set_ylabel("y (mm)")


def save_movie(m, board, path, theme="dark", fps=15, antenna=None):
    """Animated GIF of a moving map."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from PIL import Image
    fig = Figure((8.4, 5.2), dpi=90, layout="constrained")
    canvas = FigureCanvasAgg(fig)
    ax = fig.add_subplot()
    antenna_base(ax, antenna, theme) if antenna else board_base(ax, board, theme=theme, alpha=0.35)
    step = overlay(ax, m, theme)
    frames = []
    for k in range(frame_count(m)):
        step(k)
        canvas.draw()
        frames.append(Image.fromarray(np.asarray(canvas.buffer_rgba())[..., :3]).quantize(128))
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=int(1000 / fps), loop=0)
