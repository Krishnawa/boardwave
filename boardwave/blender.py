"""Export of the board and one result to Blender: a folder with a script that builds two animated scenes.

Realistic looks like the finished board, Futuristic is a dark board with a glowing field. Both use the
numbers of the simulation for colour, brightness and timing. blender_scene.py is the script itself.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import shapely
from scipy.interpolate import RegularGridInterpolator

from . import kicadfile
from .draw import cmap_of, norm_of
from .parts import detect
from .result import FieldMovie, LineMap, MapLayer, PathMap, Section, SliceMap, frame_count, frame_label
from .scene import board_meshes, map_frames, slab, slice_grid

SCRIPT = Path(__file__).with_name("blender_scene.py")
MIN_BLENDER = (4, 2)
SECONDS = 24.0                  # length of the animation
APP = "org.blender.Blender"


def find_blender():
    """The start of a Blender command line, or None."""
    if shutil.which("blender"):
        return ["blender"]
    if shutil.which("flatpak") and subprocess.run(["flatpak", "info", APP], capture_output=True).returncode == 0:
        return ["flatpak", "run", APP]
    return None


# ---- the board as KiCad draws it --------------------------------------------

def kicad_glb(board, out, say=lambda s: None):
    """The board with its real 3D models as a .glb file. Returns the references KiCad had no model for, or None if it failed."""
    if not kicadfile.kicad_cli():
        return None
    say("KiCad is writing the 3D board…")
    with kicadfile.board_copy(board.file or board.path, Path(board.path).parent) as (copy, folders):
        glb = copy.with_suffix(".glb")
        try:
            _, log = kicadfile.run_cli("pcb", "export", "glb", "--force", "--subst-models", "--include-tracks", "--include-pads", "--include-zones",
                                       "--include-silkscreen", "--include-soldermask", "-o", glb, copy, folders=folders)
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            return None
        if not glb.exists():
            return None
        shutil.copy(glb, out)
    return re.findall(r"Could not add 3D model for (\S+?)\.?\s", log + " ")


# ---- bodies for parts without a model -----------------------------------------

BODY = {"R": "#15161a", "C": "#b08a5a", "L": "#3a3b40", "FB": "#3d3f45", "CMC": "#2c2d33", "D": "#141518", "LED": "#e8e6d8", "FUSE": "#2f6b3c",
        "CONN": "#101114", "XTAL": "#b9bcc2", "XFMR": "#2c2d33"}


def _box(x0, x1, y0, y1, z0, z1):
    p = np.array([[x, y, z] for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)], float)
    f = [[0, 2, 3, 1], [4, 5, 7, 6], [0, 1, 5, 4], [2, 6, 7, 3], [0, 4, 6, 2], [1, 3, 7, 5]]
    return p, np.array([t for a, b, c, d in f for t in ((a, b, c), (a, c, d))])


def _joined(boxes):
    pts, tris, n = [], [], 0
    for p, t in boxes:
        pts.append(p); tris.append(t + n); n += len(p)
    return np.concatenate(pts), np.concatenate(tris)


def body(board, c):
    """[(name, vertices, triangles, colour, metal)]: a simple body with its pins, drawn from the pads."""
    if not c.pads:
        return []
    kind = detect(c)[0]
    if kind == "NONE":
        return []
    b = np.array([p.shape.bounds for p in c.pads])
    x0, y0, x1, y1 = b[:, 0].min(), b[:, 1].min(), b[:, 2].max(), b[:, 3].max()
    w, d = x1 - x0, y1 - y0
    top = c.layer == board.copper[0].name
    base, up = (board.thickness, 1) if top else (0.0, -1)
    z = lambda a, h: sorted((base + up * a, base + up * h))
    through = any(p.drill for p in c.pads)
    dark = BODY.get(kind, "#17181b")
    metal = []
    if through:
        size = max(p.drill for p in c.pads)
        h = 2.5 if kind == "CONN" else float(np.clip(0.5 * min(w, d), 2, 8))
        x0, x1, y0, y1 = x0 - 0.2, x1 + 0.2, y0 - 0.2, y1 + 0.2
        for p in c.pads:                            # square pins through the board, standing up from a header
            r = min(p.drill, size) * 0.36 or 0.3
            lo, hi = sorted((base - up * (board.thickness + 1.5), base + up * (8.5 if kind == "CONN" else 0.5)))
            metal.append(_box(p.x - r, p.x + r, p.y - r, p.y + r, lo, hi))
        main = [_box(x0, x1, y0, y1, *z(0.02, h))]
    elif len(c.pads) <= 2 or kind in ("R", "C", "L", "FB", "FUSE"):
        h = float(np.clip(0.45 * min(w, d), 0.3, 4.0))
        s = 0.1 * min(w, d)
        x0, x1, y0, y1 = x0 + s, x1 - s, y0 + s, y1 - s
        long, cap = w >= d, 0.2 * max(w, d)
        inner = (x0 + cap, x1 - cap, y0, y1) if long else (x0, x1, y0 + cap, y1 - cap)
        ends = ([(x0, x0 + cap, y0, y1), (x1 - cap, x1, y0, y1)] if long else [(x0, x1, y0, y0 + cap), (x0, x1, y1 - cap, y1)])
        main = [_box(*inner, *z(0.02, h))]
        metal = [_box(*e, *z(0.02, h * 0.98)) for e in ends]
    else:                                           # chip with pins on two or four sides
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        edge = [p.shape.bounds for p in c.pads]
        long = np.median([q[2] - q[0] for q in edge]), np.median([q[3] - q[1] for q in edge])
        sides = {("x" if q[2] - q[0] >= q[3] - q[1] else "y") for q in edge}
        ix = long[0] * 1.05 if "x" in sides else 0.05 * w
        iy = long[1] * 1.05 if "y" in sides else 0.05 * d
        bx0, bx1, by0, by1 = x0 + ix, x1 - ix, y0 + iy, y1 - iy
        if bx1 - bx0 < 0.3 * w or by1 - by0 < 0.3 * d:
            bx0, bx1, by0, by1 = x0 + 0.2 * w, x1 - 0.2 * w, y0 + 0.1 * d, y1 - 0.1 * d
        h = float(np.clip(0.3 * min(bx1 - bx0, by1 - by0), 0.6, 2.0))
        main = [_box(bx0, bx1, by0, by1, *z(0.1, h))]
        for q in edge:
            mx, my = (q[0] + q[2]) / 2, (q[1] + q[3]) / 2
            if bx0 < mx < bx1 and by0 < my < by1:
                continue
            if q[2] - q[0] >= q[3] - q[1]:
                r = 0.38 * (q[3] - q[1])
                a, m, e = (q[0] + 0.15, mx, bx0 + 0.02) if mx < cx else (q[2] - 0.15, mx, bx1 - 0.02)
                metal += [_box(min(a, m), max(a, m), my - r, my + r, *z(0.02, 0.2)), _box(m - 0.1, m + 0.1, my - r, my + r, *z(0.02, h * 0.55)),
                          _box(min(m, e), max(m, e), my - r, my + r, *z(h * 0.42, h * 0.55))]
            else:
                r = 0.38 * (q[2] - q[0])
                a, m, e = (q[1] + 0.15, my, by0 + 0.02) if my < cy else (q[3] - 0.15, my, by1 - 0.02)
                metal += [_box(mx - r, mx + r, min(a, m), max(a, m), *z(0.02, 0.2)), _box(mx - r, mx + r, m - 0.1, m + 0.1, *z(0.02, h * 0.55)),
                          _box(mx - r, mx + r, min(m, e), max(m, e), *z(h * 0.42, h * 0.55))]
    out = [(c.ref, *_joined(main), dark, 0.0)]
    if metal:
        out.append((c.ref + " pins", *_joined(metal), "#d8b04a" if through and kind == "CONN" else "#c9ccd2", 1.0))
    return out


def solder(c, top):
    """(vertices, triangles) of the solder joints of one part: it rises from the edge of a pad to its pin."""
    pts, tris, n, sides = [], [], 0, 28
    turn = np.linspace(0, 2 * np.pi, sides, endpoint=False)
    for p in c.pads:
        if p.shape.is_empty or p.shape.geom_type != "Polygon":
            continue
        ring = np.array([p.shape.exterior.interpolate(t, normalized=True).coords[0] for t in np.arange(sides) / sides])
        if not p.shape.exterior.is_ccw:
            ring = ring[::-1]
        mid = np.array(p.shape.centroid.coords[0])
        small = min(np.ptp(ring[:, 0]), np.ptp(ring[:, 1])) / 2
        if p.drill:
            a = np.arctan2(*(ring - (p.x, p.y)).T[::-1])
            inner, high = np.c_[np.cos(a), np.sin(a)] * p.drill * 0.3 + (p.x, p.y), min(0.5 * p.drill, 0.7)
            faces = (True, False)
        else:
            inner, high = mid + (ring - mid) * 0.05, float(np.clip(0.4 * small, 0.04, 0.16))
            faces = (p.layers[0] == "F.Cu",)
        for up in faces:
            levels = [np.c_[ring + (inner - ring) * t, np.full(sides, (top + 0.01 + high * t ** 1.4) if up else (-0.04 - high * t ** 1.4))] for t in (0, 0.2, 0.4, 0.6, 0.8, 1)]
            s = np.arange(sides); q = (s + 1) % sides
            t = [np.r_[np.c_[s, q, q + sides], np.c_[s, q + sides, s + sides]] + k * sides for k in range(len(levels) - 1)]
            t.append(np.c_[np.zeros(sides - 2, int), s[1:-1], s[2:]] + (len(levels) - 1) * sides)
            t = np.concatenate(t)
            pts.append(np.concatenate(levels)); tris.append((t if up else t[:, ::-1]) + n); n += len(pts[-1])
    return (np.concatenate(pts), np.concatenate(tris)) if pts else None


# ---- the result as pictures over time -------------------------------------------

def _grid(m, limit=26000):
    """Coarser copy of a grid map when it has more points than Blender needs."""
    frames = map_frames(m)
    k = max(1, int(np.ceil(np.sqrt(frames[0].size / limit))))
    return m.x[::k], m.y[::k], frames[:, ::k, ::k]


def _even(x, y, frames):
    """openEMS grids have uneven steps; pictures need even ones."""
    dx = np.diff(x)
    if dx.max() < 1.2 * dx.min() and np.diff(y).max() < 1.2 * np.diff(y).min():
        return x, y, frames
    n = int(np.clip((x[-1] - x[0]) / np.median(dx), 60, 240))
    r = int(np.clip(n * (y[-1] - y[0]) / (x[-1] - x[0]), 20, 240))
    nx, ny = np.linspace(x[0], x[-1], n), np.linspace(y[0], y[-1], r)
    pts = np.stack(np.meshgrid(ny, nx, indexing="ij"), -1)
    return nx, ny, np.array([RegularGridInterpolator((y, x), f)(pts) for f in frames])


def _atlas(level, mask=None):
    """[frames, ny, nx] of 0..1 tiled into one picture. Returns (picture, columns, rows)."""
    n, h, w = level.shape
    cols = int(np.ceil(np.sqrt(n * h / w)))
    cols = max(1, min(cols, 8192 // w))
    rows = int(np.ceil(n / cols))
    out = np.zeros((rows * h, cols * w), np.float32)
    for k in range(n):
        r, c = divmod(k, cols)
        out[r * h:(r + 1) * h, c * w:(c + 1) * w] = level[k]
    return out, cols, rows


def _zero(norm):
    """Where 0 lies on the colour scale (0..1), when there is a real negative and a real positive side."""
    lo, hi = float(norm.vmin), float(norm.vmax)
    return float(norm(0.0)) if lo < 0 < hi and min(-lo, hi) > 0.1 * max(-lo, hi) else None


def field_data(m, top):
    """(arrays, description) of one map for the script. Values become 0..1 with the same scale as in the app."""
    norm = norm_of(m)
    cmap = getattr(m, "cmap", "inferno")
    ramp = [[round(float(q), 4) for q in cmap_of(cmap)(v)[:3]] for v in np.linspace(0, 1, 17)]
    n = frame_count(m)
    info = {"title": m.title, "unit": m.unit, "frames": n, "labels": [frame_label(m, k) for k in range(n)], "ramp": ramp,
            "lo": float(norm.vmin), "hi": float(norm.vmax), "signed": isinstance(m, FieldMovie),
            "mid": float(norm.inverse(0.5)), "zero": _zero(norm)}
    scale = lambda v: np.clip(np.nan_to_num(np.ma.filled(norm(np.ma.masked_invalid(np.ravel(v))), 0.0).reshape(np.shape(v)).astype(float)), 0, 1).astype(np.float32)
    if isinstance(m, (LineMap, PathMap)):
        if isinstance(m, LineMap):
            z = np.repeat(np.stack([m.z, m.z], 1)[..., None], 1, 2)
            pts = np.concatenate([m.segments, z + (0.12 if np.mean(m.z) > 0.1 else -0.12)], -1)
            rad = np.maximum(m.width / 2, 0.1)
        else:
            pts, rad = m.points, np.maximum(m.radius, 0.08)
        vals = scale(map_frames(m))
        keep = np.linalg.norm(pts[:, 1] - pts[:, 0], axis=1) > 1e-6
        pts, rad, vals = pts[keep], np.asarray(rad)[keep], vals[:, keep]
        if len(pts) > 8000:
            pick = np.linspace(0, len(pts) - 1, 8000).astype(int)
            pts, rad, vals = pts[pick], rad[pick], vals[:, pick]
        info |= {"kind": "tubes", "flat": isinstance(m, LineMap), "inside": bool(not isinstance(m, LineMap) or np.min(m.z) < top - 0.2), "marks": [[float(x), float(y), t] for x, y, t in getattr(m, "marks", [])]}
        return {"points": pts.astype(np.float32), "radius": rad.astype(np.float32), "values": vals.astype(np.float32)}, info
    if isinstance(m, SliceMap):
        w, h = 140, 90
        cuts = []
        for s in range(len(m.sections)):
            g, v = slice_grid(m, int(np.argmax(m.which == s)) if (m.which == s).any() else 0)
            u, z = g.points.reshape(-1, 3), v
            zs = np.unique(np.round(u[:, 2], 7))
            across = np.unique(np.round((u[:, :2] - m.centre[int(np.argmax(m.which == s))]) @ m.across[int(np.argmax(m.which == s))], 7))
            grid = RegularGridInterpolator((zs, across), z, bounds_error=False, fill_value=None)
            a, b = np.linspace(across[0], across[-1], w), np.linspace(zs[0], zs[-1], h)
            cuts.append((grid(np.stack(np.meshgrid(b, a, indexing="ij"), -1)), (a[0], a[-1], b[0], b[-1])))
        level = np.array([scale(np.maximum(cuts[k][0], 1e-3)) for k in m.which])
        pic, cols, rows = _atlas(level)
        info |= {"kind": "slice", "cols": cols, "rows": rows, "size": [float(q) for q in cuts[0][1]]}
        return {"atlas": pic, "centre": m.centre.astype(np.float32), "across": m.across.astype(np.float32)}, info
    if isinstance(m, Section):
        w, h = 260, 150
        traces = [c for c in m.conductors if c[4] > 0]
        c0, wide = np.mean([(c[0] + c[1]) / 2 for c in traces]), max(c[1] for c in traces) - min(c[0] for c in traces)
        zt = np.mean([c[2] for c in traces])
        half = 2.5 * max(wide, 0.2)
        a = np.linspace(max(c0 - half, m.x[0]), min(c0 + half, m.x[-1]), w)
        b = np.linspace(max(zt - half * 0.6, m.z[0]), min(zt + half * 0.6, m.z[-1]), h)
        v = RegularGridInterpolator((m.z, m.x), m.values)(np.stack(np.meshgrid(b, a, indexing="ij"), -1))
        from matplotlib.colors import LogNorm
        t = np.percentile(v, 99)
        level = np.asarray(LogNorm(t / 100, t)(np.maximum(v, 1e-6)), float).clip(0, 1).astype(np.float32)
        rects = [[float((q - a[0]) / (a[-1] - a[0])) for q in c[:2]] + [float((q - b[0]) / (b[-1] - b[0])) for q in c[2:4]] for c in traces]
        info |= {"kind": "poster", "cols": 1, "rows": 1, "aspect": float((a[-1] - a[0]) / (b[-1] - b[0])), "metal": rects}
        return {"atlas": level}, info
    x, y, frames = _even(*_grid(m))
    pic, cols, rows = _atlas(scale(frames))
    movie = isinstance(m, FieldMovie)
    zmap = top + 0.25 if movie else max(m.z, top) + 0.12       # hidden layers are shown on top, or nobody would see them
    info |= {"kind": "grid", "cols": cols, "rows": rows, "x": [float(x[0]), float(x[-1])], "y": [float(y[0]), float(y[-1])], "z": float(zmap),
             "nx": len(x), "ny": len(y)}
    out = {"atlas": pic, "mask": np.isfinite(frames[0]).astype(np.float32)}
    if movie:                                       # the surface rises and falls with the field
        lift = np.clip(frames / norm.vmax, -1, 1)
        out["lift"] = (np.sign(lift) * np.abs(lift) ** 0.7).astype(np.float32)
    return out, info


def _pace(res, m):
    """(plot index or None, its x value at each step, what the video's clock means)."""
    n = frame_count(m)
    given = res.data.get("cursor", {}).get(m.title)
    clock = "steady"
    if isinstance(m, SliceMap):
        clock = "travel"
    elif given and res.plots and "(Hz)" in res.plots[given[0]].xlabel:
        clock = "sweep"
    elif n > 1:
        clock = "time"
    if given:
        return given[0], np.asarray(given[1], float), clock
    times = getattr(m, "times", None)
    if times is not None and times[-1] > 0:
        for i, p in enumerate(res.plots):
            if "Time (ns)" in p.xlabel:
                return i, np.asarray(times) * 1e9, clock
    return (0 if res.plots else None), None, clock


def _duration(m):
    """Seconds of real time in the map, when it is a movie in time."""
    t = getattr(m, "times", None)
    if t is not None and t[-1] > 0:
        return float(t[-1] - t[0])
    return None


def plot_data(p, xs, n):
    """Curves scaled to a 0..1 panel, each point with the step at which it is drawn."""
    from matplotlib.ticker import EngFormatter, LogLocator, MaxNLocator
    fx, fy = (np.log10 if p.logx else np.asarray), (np.log10 if p.logy else np.asarray)
    series = []
    for label, x, y in p.series[:4]:
        x, y = np.asarray(x, float), np.asarray(y, float)
        ok = np.isfinite(x) & np.isfinite(y) & ((x > 0) if p.logx else True) & ((y > 0) if p.logy else True)
        if ok.sum() > 1:
            pick = np.unique(np.linspace(0, ok.sum() - 1, 400).astype(int))
            series.append((label, x[ok][pick], y[ok][pick]))
    if not series:
        return None
    lo, hi = min(s[1].min() for s in series), max(s[1].max() for s in series)
    if xs is not None and len(xs) > 1 and "Time" in p.xlabel:          # stop where the movie stops
        hi = min(hi, float(xs[-1])); lo = max(lo, min(float(xs[0]), 0.0))
        series = [(l, x[x <= hi * 1.0001], y[x <= hi * 1.0001]) for l, x, y in series]
        series = [s for s in series if len(s[1]) > 1]
    ys = np.concatenate([s[2] for s in series] + [np.array([h[1] for h in p.hlines], float)])
    y0, y1 = float(ys.min()), float(ys.max())
    if p.logy:
        y0 = max(y0, y1 / 1e5)
        ticks_y = [t for t in LogLocator(numticks=5).tick_values(y0, y1) if y0 <= t <= y1]
    else:
        pad = 0.06 * (y1 - y0 or 1)
        y0, y1 = y0 - pad, y1 + pad
        ticks_y = [t for t in MaxNLocator(4).tick_values(y0, y1) if y0 <= t <= y1]
    ticks_x = [t for t in (LogLocator(numticks=6) if p.logx else MaxNLocator(5)).tick_values(lo, hi) if lo <= t <= hi]
    ux = lambda v: (fx(v) - fx(lo)) / max(float(fx(hi) - fx(lo)), 1e-12)
    uy = lambda v: (fy(np.maximum(v, y0) if p.logy else v) - fy(y0)) / max(float(fy(y1) - fy(y0)), 1e-12)
    when = (lambda x: np.interp(x, xs, np.arange(len(xs)))) if xs is not None and len(xs) > 1 else (lambda x: ux(x) * max(n - 1, 1))
    eng = EngFormatter()
    name = lambda t, log: eng(t).replace(" ", "") if log or abs(t) >= 1e4 else f"{t:g}"
    limit = next((h[1] for h in p.hlines if h[0].startswith("target")), None) if p.logy else None
    return {"title": p.title, "xlabel": p.xlabel, "ylabel": p.ylabel,
            "series": [{"label": l, "x": ux(x).tolist(), "y": uy(y).tolist(), "at": np.asarray(when(x), float).tolist(),
                        "over": (y > limit).tolist() if limit and i == 0 else None} for i, (l, x, y) in enumerate(series)],
            "lines": [[t, float(uy(np.array(v, float)))] for t, v in p.hlines],
            "xticks": [[float(ux(t)), name(t, p.logx)] for t in ticks_x], "yticks": [[float(uy(t)), name(t, p.logy)] for t in ticks_y]}


# ---- writing the folder ------------------------------------------------------------

FINISH = {"gold": "#d9a93a", "silver": "#c4c7cc"}
MASKS = {"green": "#0d4a25", "red": "#7a1210", "blue": "#0d2f7a", "purple": "#35124f", "black": "#0b0c0d", "white": "#dfe3e2", "yellow": "#c9a60f"}


def _finish(board):
    f = board.finish or {}
    colour = lambda v, table, default: (v[:7] if str(v).startswith("#") else table.get(str(v).lower().split()[0] if v else "", default))
    pads = str(f.get("pads") or "")
    gold = re.search("enig|gold|enepig", pads, re.I)
    return {"mask": colour(f.get("mask"), MASKS, MASKS["green"]), "silk": colour(f.get("silk"), {"black": "#101010", "white": "#f2f2f0"}, "#f2f2f0"),
            "pads": FINISH["gold" if gold else "silver"], "gold": bool(gold)}


def contents(board, res=None, m=None, videos=False, style="both"):
    """[(file, what it is)] for the export window, before anything is written."""
    out = [("open_in_blender.py", "Builds the scenes. Run it with Blender, or open the .blend file if one is listed")]
    out += [("board.glb", "Board with KiCad's real 3D models" if kicadfile.kicad_cli() else "Not written: KiCad's command line was not found, so plain parts are used")]
    out += [("scene.json, data.npz", f"Result: {m.title}" if m is not None else "Board only, no result")]
    if find_blender():
        out.append((f"{_stem(board)}.blend", "Ready to open in Blender, with " + {"both": "a Realistic and a Futuristic scene"}.get(style, f"a {style} scene")))
        if videos:
            out += [(f"{_stem(board)}-{s}.mp4", f"{s.capitalize()} video") for s in (("realistic", "futuristic") if style == "both" else (style.lower(),))]
    return out


def _stem(board):
    return re.sub(r"[^\w.-]+", "_", Path(board.path).stem) if board else "antenna"


def export(board, folder, res=None, m=None, seconds=SECONDS, style="both", say=lambda s: None):
    """Writes the export folder. Returns the path of the script."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    arrays, meshes = {}, []

    def add(name, pts, tris, colour, metal, role):
        k = len(meshes)
        arrays[f"v{k}"], arrays[f"f{k}"] = np.asarray(pts, np.float32), np.asarray(tris, np.int32)
        meshes.append({"name": name, "color": colour, "metal": metal, "role": role})

    ant = res.data.get("antenna") if res is not None else None
    missing = None
    if ant is not None:
        x0, y0, x1, y1 = ant.board
        add("Board", *_box(x0, x1, y0, y1, 0, ant.h), "#1c5b3a", 0.0, "board")
        for ps, z in ((ant.top, ant.h), (ant.bottom, -0.035)):
            for p in ps:
                q = slab(p, z, z + 0.035)
                if q.n_points:
                    add("Antenna copper", q.points, q.faces.reshape(-1, 4)[:, 1:], "#c8794a", 1.0, "copper")
        bounds, top, finish = (x0, y0, x1, y1), ant.h, {"mask": MASKS["green"], "silk": "#ffffff", "pads": FINISH["gold"], "gold": True}
    else:
        glb = folder / "board.glb"
        glb.unlink(missing_ok=True)
        missing = kicad_glb(board, glb, say)
        if missing is None:                         # no KiCad: draw the board ourselves
            for name, q, colour, _ in board_meshes(board):
                if q.n_points:
                    q = q.extract_surface(algorithm="dataset_surface").triangulate()
                    role = "board" if name == "Board" else "copper"
                    add(name, q.points, q.faces.reshape(-1, 4)[:, 1:], {"board": "#1c5b3a"}.get(role, "#c8794a"), 0.0 if role == "board" else 1.0, role)
        for c in board.components:
            if missing is None or c.ref in missing or _no_model(board, c):
                for name, p, t, colour, metal in body(board, c):
                    add(name, p, t, colour, metal, "part")
        joints = [q for q in (solder(c, board.thickness) for c in board.components if detect(c)[0] != "NONE") if q]
        if joints:
            add("Solder", *_joined(joints), "#d5d8dc", 1.0, "solder")
        bounds, top, finish = board.outline.bounds, board.thickness, _finish(board)
    info = {"min_blender": MIN_BLENDER, "name": _stem(board), "bounds": [float(v) for v in bounds], "top": float(top), "meshes": meshes,
            "glb": "board.glb" if ant is None and missing is not None else None, "glb_z": float(board.copper[-1].thickness) if ant is None else 0.0,
            "finish": finish, "seconds": float(seconds), "styles": ["Realistic", "Futuristic"] if style == "both" else [style.capitalize()],
            "tool": res.name if res is not None else "", "summary": [list(map(str, q)) for q in (res.summary[:4] if res is not None else [])]}
    if m is not None:
        say("Writing the result…")
        data, field = field_data(m, top)
        arrays |= {"field_" + k: v for k, v in data.items()}
        which, xs, clock = _pace(res, m) if res is not None else (None, None, "steady")
        field |= {"clock": clock, "duration": _duration(m)}
        info["field"] = field
        if which is not None:
            info["plot"] = plot_data(res.plots[which], xs, frame_count(m))
    np.savez_compressed(folder / "data.npz", **arrays)
    (folder / "scene.json").write_text(json.dumps(info), encoding="utf-8")
    shutil.copy(SCRIPT, folder / "open_in_blender.py")
    return folder / "open_in_blender.py"


_models = {}


def _no_model(board, c):
    """Footprints that name no 3D model at all."""
    if board.path not in _models:
        found = set()
        text = Path(board.file or board.path).read_text(encoding="utf-8")
        for a, b in kicadfile.blocks(text):
            if kicadfile._head(text, a) in ("footprint", "module") and "(model " in text[a:b]:
                r = re.search(r'\(property\s+"Reference"\s+"([^"]*)"|\(fp_text\s+reference\s+"?([^"\s)]*)', text[a:b])
                if r:
                    found.add(r[1] or r[2])
        _models.clear()
        _models[board.path] = found
    return c.ref not in _models[board.path]


def run_blender(folder, args=(), say=lambda s: None, stop=lambda: False):
    """Runs the exported script without a window. Raises RuntimeError with Blender's own words when it fails."""
    cmd = find_blender()
    if not cmd:
        raise RuntimeError("Blender was not found")
    folder = Path(folder).resolve()
    if cmd[0] == "flatpak":
        cmd = [*cmd[:2], f"--filesystem={folder}", *cmd[2:]]
    p = subprocess.Popen([*cmd, "-b", "--python-exit-code", "3", "--python", str(folder / "open_in_blender.py"), "--", *map(str, args)],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    tail = []
    for line in p.stdout:
        line = line.rstrip()
        tail = (tail + [line])[-25:]
        if line.startswith("BOARDWAVE"):
            say(line[10:])
        if stop():
            p.terminate()
    if p.wait() and not stop():
        told = [q[10:] for q in tail if q.startswith("BOARDWAVE ")]
        raise RuntimeError(told[-1] if told and "needs Blender" in told[-1] else "Blender stopped with an error:\n" + "\n".join(tail[-8:]))
